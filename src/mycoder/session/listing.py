"""Sessions that ``/resume`` can offer (ch09 F17/F18). Nothing is stored besides the
archives: titles and models are read from the first lines of each JSONL."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from mycoder.context.session import parse_session_time
from mycoder.session.writer import ARCHIVE_NAME

log = logging.getLogger("mycoder.session")

TITLE_MAX = 50


@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    directory: Path
    title: str
    model: str
    size: int
    modified: float


def make_title(text: str, limit: int = TITLE_MAX) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= limit else one_line[:limit - 1] + "…"


def relative_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟前"
    if seconds < 86400:
        return f"{int(seconds // 3600)} 小时前"
    return f"{int(seconds // 86400)} 天前"


def format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _head(path: Path) -> tuple[str, str] | None:
    """(title source, model) from the first lines; None without a user message."""
    model = ""
    seen_valid = False
    with open(path, "rb") as f:
        for raw in f:
            try:
                line = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            if not isinstance(line, dict):
                continue
            if not seen_valid:
                seen_valid = True
                value = line.get("model")
                model = value if isinstance(value, str) else ""
            content = line.get("content")
            if line.get("role") == "user" and isinstance(content, str) and content.strip():
                return content, model
    return None


def list_sessions(sessions_dir: Path, exclude: str | None = None) -> list[SessionInfo]:
    """New-format sessions with an archive and at least one user message, newest first."""
    out: list[SessionInfo] = []
    try:
        children = list(sessions_dir.iterdir())
    except OSError:
        return []
    for child in children:
        if child.name == exclude or parse_session_time(child.name) is None:
            continue
        archive = child / ARCHIVE_NAME
        try:
            if not archive.is_file():
                continue
            head = _head(archive)
            stat = archive.stat()
        except OSError:
            continue
        if head is None:
            continue
        out.append(SessionInfo(child.name, child, make_title(head[0]), head[1],
                               stat.st_size, stat.st_mtime))
    out.sort(key=lambda s: s.modified, reverse=True)
    return out
