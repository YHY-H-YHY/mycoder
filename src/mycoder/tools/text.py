"""Small text helpers shared by the tools."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from mycoder.tools.limits import BINARY_SNIFF_BYTES

_WS = re.compile(r"\s+")


def one_line(value: object, max_len: int) -> str:
    """Collapse all whitespace (newlines, tabs) into single spaces and cut to ``max_len``."""
    text = _WS.sub(" ", str(value)).strip()
    if len(text) > max_len:
        return text[: max(0, max_len - 1)] + "…"
    return text


def truncate_chars(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def truncation_note(detail: str) -> str:
    return f"\n[已截断：{detail}]"


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a glob (``**`` = any number of directories) for matching '/'-separated
    relative paths. Case-insensitive on Windows, like the file system."""
    pattern = pattern.replace("\\", "/")
    out, i, n = [], 0, len(pattern)
    while i < n:
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                out.append(re.escape(c))
                i += 1
            else:
                body = pattern[i + 1:end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = end + 1
        else:
            out.append(re.escape(c))
            i += 1
    flags = re.IGNORECASE if sys.platform == "win32" else 0
    return re.compile("".join(out) + r"\Z", flags)


def display_path(path: Path, cwd: Path) -> str:
    """Path relative to the working directory when inside it, absolute otherwise."""
    try:
        return str(path.relative_to(cwd))
    except ValueError:
        return str(path)


def walk_files(root: Path, skip_dirs: frozenset[str]):
    """Yield (path, '/'-separated path relative to root) for files under root, pruning
    ``skip_dirs`` in place so they are never descended into. ``.mycoder/worktrees`` (other
    copies of the project, ch14 F21) is always skipped."""
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        in_mycoder = base.name == ".mycoder"
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs
                             and not (in_mycoder and d == "worktrees"))
        rel_dir = base.relative_to(root).as_posix()
        for name in sorted(filenames):
            yield base / name, name if rel_dir == "." else f"{rel_dir}/{name}"


def looks_binary(head: bytes) -> bool:
    return b"\x00" in head[:BINARY_SNIFF_BYTES]


def is_binary_file(path: Path) -> bool:
    with open(path, "rb") as f:
        return looks_binary(f.read(BINARY_SNIFF_BYTES))
