"""Project instruction files: three MYCODER.md layers and ``@include`` (ch09 F1-F8).

Loaded once at start-up into the "custom instructions" slot of the system prompt. Nothing
here raises: unreadable files degrade to a warning comment, missing ones to nothing.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from mycoder.paths import INSTRUCTIONS_FILE

log = logging.getLogger("mycoder.instructions")

MAX_INCLUDE_DEPTH = 5
BINARY_SNIFF_BYTES = 512
HEADER = "以下是项目与用户的自定义指令，排在前面的优先级更高，冲突时以前面的为准。"

TOO_DEEP = "<!-- @include 超过最大嵌套深度 {depth}，已跳过: {path} -->"
CYCLE = "<!-- @include 检测到环路，已跳过: {path} -->"
OUT_OF_BOUNDS = "<!-- @include 路径超出允许范围，已跳过: {path} -->"
BINARY = "<!-- @include 二进制文件，已跳过: {path} -->"
UNREADABLE = "<!-- @include 无法读取，已跳过: {path} -->"

_INCLUDE = re.compile(r"^\s*@include\s+(.+?)\s*$")


def instruction_sources(root: Path, home: Path) -> list[tuple[Path, Path]]:
    """(file, boundary) pairs, highest priority first. ``home`` is ``~/.mycoder``."""
    return [
        (root / INSTRUCTIONS_FILE, root),
        (root / ".mycoder" / INSTRUCTIONS_FILE, root),
        (home / INSTRUCTIONS_FILE, home),
    ]


def _key(path: Path | str) -> str:
    """Comparable real path (symlinks resolved, case folded on Windows)."""
    return os.path.normcase(os.path.realpath(path))


def _inside(path: Path, boundary: Path) -> bool:
    p, b = _key(path), _key(boundary)
    try:
        return os.path.commonpath([p, b]) == b
    except ValueError:  # different drives on Windows
        return False


class _Unreadable(Exception):
    def __init__(self, template: str) -> None:
        super().__init__(template)
        self.template = template


def _read_text(path: Path) -> str:
    try:
        data = path.read_bytes()
    except OSError as e:
        log.warning("instruction file unreadable: %s", type(e).__name__)
        raise _Unreadable(UNREADABLE) from None
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        raise _Unreadable(BINARY)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _Unreadable(UNREADABLE) from None


def _strip_quotes(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    return raw


def expand_file(path: Path, boundary: Path, depth: int = 0,
                chain: frozenset[str] = frozenset()) -> str:
    """The file's text with every ``@include`` line replaced by the included file's
    (recursively expanded) text, or by a warning comment. ``chain`` holds the real paths
    of the files that include this one, so only true cycles are cut; the same file
    included from two branches is expanded twice. Raises _Unreadable for this file."""
    text = _read_text(path)
    chain = chain | {_key(path)}
    out: list[str] = []
    for line in text.splitlines():
        match = _INCLUDE.match(line)
        if match is None:
            out.append(line)
            continue
        written = _strip_quotes(match.group(1))
        target = path.parent / written
        if depth + 1 > MAX_INCLUDE_DEPTH:
            out.append(TOO_DEEP.format(depth=MAX_INCLUDE_DEPTH, path=written))
        elif _key(target) in chain:
            out.append(CYCLE.format(path=written))
        elif not _inside(target, boundary):
            out.append(OUT_OF_BOUNDS.format(path=written))
        elif not target.is_file():
            continue  # missing: silently nothing (F7)
        else:
            try:
                out.append(expand_file(target, boundary, depth + 1, chain))
            except _Unreadable as e:
                out.append(e.template.format(path=written))
    return "\n".join(out)


def load_instructions(root: Path, home: Path) -> str:
    """The custom-instructions slot: every existing layer, highest priority first, under a
    one-line header; "" when there is nothing to say."""
    parts: list[str] = []
    for path, boundary in instruction_sources(root, home):
        if not path.is_file():
            continue
        try:
            text = expand_file(path, boundary).strip()
        except _Unreadable as e:
            log.warning("instruction layer skipped (%s): %s",
                        "binary" if e.template is BINARY else "unreadable", path.name)
            continue
        except Exception:  # never block start-up (N5)
            log.exception("instruction layer failed")
            continue
        if text:
            parts.append(text)
    log.info("instructions loaded: %d layer(s), %d chars", len(parts),
             sum(len(p) for p in parts))
    if not parts:
        return ""
    return HEADER + "\n\n" + "\n\n".join(parts)
