"""The ch06 glob syntax: ``*`` / ``**`` wildcards with ``\\*`` / ``\\\\`` escapes."""

from __future__ import annotations

import os
import re
from functools import lru_cache

_CASE_INSENSITIVE_PATHS = os.name == "nt"


def _tokens(pattern: str) -> list[str]:
    """Pattern tokens: "\\*" / "\\\\" escapes, "**", "*" and single literal characters."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern[i] == "\\" and i + 1 < len(pattern) and pattern[i + 1] in "*\\":
            out.append(pattern[i:i + 2])
            i += 2
        elif pattern.startswith("**", i):
            out.append("**")
            i += 2
        else:
            out.append(pattern[i])
            i += 1
    return out


@lru_cache(maxsize=512)
def _command_regex(pattern: str) -> re.Pattern[str]:
    parts = []
    for tok in _tokens(pattern):
        if tok in ("*", "**"):
            parts.append(".*")
        elif tok.startswith("\\") and len(tok) == 2:
            parts.append(re.escape(tok[1]))
        else:
            parts.append(re.escape(tok))
    return re.compile("".join(parts), re.DOTALL)


@lru_cache(maxsize=512)
def _path_regex(pattern: str) -> re.Pattern[str]:
    if pattern.startswith("./"):
        pattern = pattern[2:]
    toks = _tokens(pattern)
    parts = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        if tok == "**":
            if i + 1 < len(toks) and toks[i + 1] == "/":
                parts.append("(?:.*/)?")  # zero or more whole directories
                i += 1
            else:
                parts.append(".*")
        elif tok == "*":
            parts.append("[^/]*")
        elif tok.startswith("\\") and len(tok) == 2:
            parts.append(re.escape(tok[1]))
        else:
            parts.append(re.escape(tok))
        i += 1
    flags = re.DOTALL | (re.IGNORECASE if _CASE_INSENSITIVE_PATHS else 0)
    return re.compile("".join(parts), flags)


def match_command(pattern: str, segment: str) -> bool:
    return _command_regex(pattern).fullmatch(segment) is not None


def match_path(pattern: str, rel: str) -> bool:
    return _path_regex(pattern).fullmatch(rel) is not None


def has_wildcard(pattern: str) -> bool:
    return any(tok in ("*", "**") for tok in _tokens(pattern))


def exact_pattern(literal: str) -> str:
    """A pattern that matches ``literal`` and nothing else."""
    escaped = literal.replace("\\", "\\\\").replace("*", "\\*")
    # ch12: a leading = ~ ! would now select another matcher type.
    return "\\" + escaped if escaped[:1] in ("=", "~", "!") else escaped
