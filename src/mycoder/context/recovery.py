"""What the model gets back after a compaction (ch08 F6)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from mycoder.context.limits import CHARS_PER_TOKEN, RECENT_FILE_MAX_TOKENS

BOUNDARY_NOTICE = "（之前的对话已被压缩成以下摘要。请基于摘要继续工作，不要向用户复述摘要。）"
TRUNCATED = "(content truncated)"
FILE_MAX_CHARS = math.floor(RECENT_FILE_MAX_TOKENS * CHARS_PER_TOKEN)


def _read(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _shown(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


def build_recovery(files: Sequence[Path], tool_names: Sequence[str], root: Path) -> str:
    """Current contents of the recently touched files (each cut to ~5000 tokens) and the
    names of the tools the model can call. Missing or non-text files are skipped."""
    parts: list[str] = []
    blocks: list[str] = []
    for path in files:
        text = _read(path)
        if text is None:
            continue
        if len(text) > FILE_MAX_CHARS:
            text = text[:FILE_MAX_CHARS] + f"\n{TRUNCATED}"
        blocks.append(f"### {_shown(path, root)}\n```\n{text}\n```")
    if blocks:
        parts.append("## 最近操作的文件（当前内容）\n\n" + "\n\n".join(blocks))
    parts.append("## 当前可用工具\n\n" + (", ".join(tool_names) if tool_names else "（无）"))
    return "\n\n".join(parts)
