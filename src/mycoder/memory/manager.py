"""Both memory levels: the index injected into the system prompt and one background update
(ch09 F29-F35)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from mycoder.memory.prompts import MEMORY_SYSTEM, MemoryParseError, build_request, parse_actions
from mycoder.memory.store import MemoryStore
from mycoder.memory.types import Level
from mycoder.providers.base import ChatMessage, Provider, SystemPrompt, TextDelta
from mycoder.providers.errors import ProviderError

log = logging.getLogger("mycoder.memory")

INDEX_MAX_BYTES = 25 * 1024
INDEX_MAX_LINES = 200
TRUNCATED = "(index truncated)"
INTRO = (
    "# 长期记忆\n"
    "以下是你在之前的会话中自动记下的笔记索引，每行一条：类型、标题（括号里是笔记文件名）、摘要。"
    "需要细节时用 read_file 读取对应目录下的笔记文件。用户偏好与纠正反馈要遵守；"
    "记忆可能已过时，与当前代码或用户最新的说法冲突时以后者为准。"
)
TITLES = {Level.PROJECT: "项目记忆", Level.USER: "用户记忆"}


def truncate_index(text: str, max_bytes: int = INDEX_MAX_BYTES,
                   max_lines: int = INDEX_MAX_LINES) -> str:
    """Cut at a line boundary so the result stays within both limits, marker included."""
    lines = text.splitlines()
    if len(text.encode("utf-8")) <= max_bytes and len(lines) <= max_lines:
        return text
    budget = max_bytes - len(TRUNCATED.encode("utf-8")) - 1
    kept: list[str] = []
    used = 0
    for line in lines[:max_lines - 1]:
        size = len(line.encode("utf-8")) + 1
        if used + size > budget:
            break
        kept.append(line)
        used += size
    return "\n".join([*kept, TRUNCATED])


class MemoryManager:
    def __init__(self, project_dir: Path, user_dir: Path) -> None:
        self.stores = {Level.PROJECT: MemoryStore(project_dir), Level.USER: MemoryStore(user_dir)}
        self._lock = asyncio.Lock()

    def render_index(self) -> str:
        """The long-term-memory slot: project index first, then the user index; "" when
        both are empty."""
        sections = []
        for level, store in self.stores.items():
            index = store.load_index()
            if index:
                sections.append(f"## {TITLES[level]}（{store.directory}）\n{index}")
        if not sections:
            return ""
        return truncate_index(INTRO + "\n\n" + "\n\n".join(sections))

    def note_files(self) -> dict[Level, list[str]]:
        """/memory (ch10 F12): the Markdown files of each level, MEMORY.md included."""
        files: dict[Level, list[str]] = {}
        for level, store in self.stores.items():
            try:
                files[level] = sorted(p.name for p in store.directory.glob("*.md") if p.is_file())
            except OSError:
                files[level] = []
        return files

    def entry_count(self) -> int:
        """/status (ch10 F11): notes listed in both indexes."""
        return sum(1 for index in self._indexes().values() for line in index.splitlines()
                   if line.startswith("- ["))

    def _indexes(self) -> dict[Level, str]:
        return {level: store.load_index() for level, store in self.stores.items()}

    async def update(self, provider: Provider, messages: Sequence[ChatMessage]) -> bool:
        """Ask the model which notes to create / update / delete and apply its answer.
        Updates run one at a time. True when an index changed; every failure is logged
        (kind only, never content) and gives False."""
        if not messages:
            return False
        async with self._lock:
            t0 = time.monotonic()
            try:
                before = self._indexes()
                text = await self._ask(provider, build_request(before, messages))
                actions = parse_actions(text)
                now = datetime.now().astimezone()
                applied = 0
                for level, store in self.stores.items():
                    mine = [a for a in actions if a.level is level]
                    if mine:
                        applied += await asyncio.to_thread(store.apply, mine, now)
                changed = self._indexes() != before
                log.info("memory update: %d action(s), %d applied, changed=%s, %.1fs",
                         len(actions), applied, changed, time.monotonic() - t0)
                return changed
            except asyncio.CancelledError:
                raise
            except ProviderError as e:
                log.warning("memory update failed: request error (%s)", type(e).__name__)
            except MemoryParseError as e:
                log.warning("memory update failed: unparsable reply (%s)", e)
            except Exception as e:  # never disturb the main session (F34)
                log.warning("memory update failed (%s)", type(e).__name__)
            return False

    @staticmethod
    async def _ask(provider: Provider, request: str) -> str:
        parts: list[str] = []
        async for event in provider.stream_chat(SystemPrompt(MEMORY_SYSTEM),
                                                [ChatMessage("user", request)],
                                                thinking=False, tools=()):
            if isinstance(event, TextDelta):
                parts.append(event.text)
        return "".join(parts)
