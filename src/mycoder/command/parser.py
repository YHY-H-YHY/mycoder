"""Slash input parsing (ch10 F4, F5)."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NAME = re.compile(r"/([A-Za-z][A-Za-z0-9_-]*)")


@dataclass(frozen=True)
class ParsedCommand:
    name: str  # lowercase
    args: str


def parse(text: str) -> ParsedCommand | None:
    """A command when the first word is ``/name`` (letter first; letters, digits, ``-``,
    ``_``); the rest is the argument. Anything else, e.g. ``/home/a.py 是什么``, is a
    normal message."""
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return None
    match = _NAME.fullmatch(parts[0])
    if match is None:
        return None
    args = parts[1].strip() if len(parts) > 1 else ""
    return ParsedCommand(match.group(1).lower(), args)
