"""Reading an archive back: bad lines, compaction markers, orphaned tool calls and the
time-gap reminder (ch09 F20-1..3)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mycoder.providers.base import ChatMessage
from mycoder.session.codec import COMPACT_TYPE, decode_line
from mycoder.session.writer import ARCHIVE_NAME

log = logging.getLogger("mycoder.session")

GAP_SECONDS = 6 * 3600
INTERRUPTED_NOTE = "（上次会话在工具调用完成前中断，未完成的调用已丢弃。）"
GAP_REMINDER = ("[系统提示] 本会话已暂停 {duration}。部分上下文可能已过时，"
                "如需最新信息请重新读取相关文件。")
GAP_ACK = "好的，我会注意之前的上下文可能已过时，需要时重新读取文件。"


@dataclass
class LoadedSession:
    session_id: str
    messages: list[ChatMessage]
    last_ts: int | None
    bad_lines: int
    repaired: bool


def read_entries(path: Path) -> tuple[list[dict[str, Any]], int]:
    """The lines after the last compaction marker and the number of unparsable lines."""
    entries: list[dict[str, Any]] = []
    bad = 0
    with open(path, "rb") as f:
        for raw in f:
            if not raw.strip():
                continue
            try:
                line = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                bad += 1
                continue
            if not isinstance(line, dict):
                bad += 1
            elif line.get("type") == COMPACT_TYPE:
                entries = []
            else:
                entries.append(line)
    return entries, bad


def repair(messages: list[ChatMessage]) -> tuple[list[ChatMessage], bool]:
    """Cut at the first assistant whose tool calls are not all answered right after it, or
    at a tool result with no call before it; a history left ending with a user message
    gets a short assistant note, keeping user/assistant alternation."""
    cut: int | None = None
    i = 0
    while i < len(messages):
        m = messages[i]
        if m.role == "tool":
            cut = i
            break
        if m.role == "assistant" and m.tool_calls:
            j = i + 1
            answered: set[str] = set()
            while j < len(messages) and messages[j].role == "tool":
                answered.add(messages[j].tool_call_id or "")
                j += 1
            if not {c.id for c in m.tool_calls} <= answered:
                cut = i
                break
            i = j
            continue
        i += 1
    if cut is None:
        return messages, False
    fixed = messages[:cut]
    if fixed and fixed[-1].role == "user":
        fixed.append(ChatMessage("assistant", INTERRUPTED_NOTE))
    return fixed, True


def load_session(session_dir: Path) -> LoadedSession:
    """Raises OSError when the archive cannot be read."""
    entries, bad = read_entries(session_dir / ARCHIVE_NAME)
    messages: list[ChatMessage] = []
    last_ts: int | None = None
    for line in entries:
        decoded = decode_line(line)
        if not decoded:
            bad += 1
            continue
        messages.extend(decoded)
        ts = line.get("ts")
        if isinstance(ts, int) and not isinstance(ts, bool):
            last_ts = ts
    messages, repaired = repair(messages)
    log.info("session loaded: %s, %d message(s), %d bad line(s)%s", session_dir.name,
             len(messages), bad, ", repaired" if repaired else "")
    return LoadedSession(session_dir.name, messages, last_ts, bad, repaired)


def format_duration(seconds: float) -> str:
    minutes = int(max(0, seconds) // 60)
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    if hours:
        return f"{hours} 小时 {mins} 分钟" if mins else f"{hours} 小时"
    return f"{mins} 分钟"


def gap_messages(last_ts: int | None, now: float) -> list[ChatMessage]:
    """A reminder (and an acknowledgement) when the session was paused for over 6 hours."""
    if last_ts is None or now - last_ts <= GAP_SECONDS:
        return []
    text = GAP_REMINDER.format(duration=format_duration(now - last_ts))
    return [ChatMessage("user", text), ChatMessage("assistant", GAP_ACK)]
