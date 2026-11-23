"""Permission rules ``Tool(pattern)``: parsing, matching and merged evaluation (spec F3/F4).

All rules from every settings layer plus the session rules form one set. Evaluation is
deny > ask > allow, whichever layer a rule came from.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

from mycoder.permission.types import Effect

RULE_TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep")
_RULE_RE = re.compile(rf"^({'|'.join(RULE_TOOLS)})(?:\((.*)\))?$", re.DOTALL)
# MCP tools (ch07) are matched by name: "mcp__github__create_issue" or "mcp__github__*".
MCP_RULE = "mcp"
_MCP_RULE_RE = re.compile(r"^mcp__[A-Za-z0-9_*-]+$")
_CASE_INSENSITIVE_PATHS = os.name == "nt"


@dataclass(frozen=True)
class Rule:
    tool: str
    pattern: str | None  # None matches every call to the tool
    effect: Effect
    origin: str = "session"  # "user" / "project" / "local" / "session"

    @property
    def text(self) -> str:
        if self.tool == MCP_RULE:
            return self.pattern or ""
        return self.tool if self.pattern is None else f"{self.tool}({self.pattern})"


@dataclass(frozen=True)
class Target:
    """What rules match a call against."""

    kind: Literal["command", "path", "name", "none"]
    command: str = ""  # command: the full command
    segments: tuple[str, ...] = ()  # command: the split command segments
    path: Path | None = None  # path: the resolved real path
    rel: str = ""  # path: project-relative, "/"-separated, "." for the root
    raw: str = field(default="", compare=False)  # path: the argument as the model gave it
    name: str = ""  # name: the MCP tool's full name


def parse_rule(text: object, effect: Effect, origin: str) -> Rule | None:
    """A rule from its text, or None when the text is not a valid rule."""
    if not isinstance(text, str):
        return None
    match = _RULE_RE.match(text.strip())
    if match is None:
        if _MCP_RULE_RE.match(text.strip()):
            return Rule(MCP_RULE, text.strip(), effect, origin)
        return None
    tool, pattern = match.group(1), match.group(2)
    if pattern is not None and not pattern.strip():
        return None
    return Rule(tool, pattern, effect, origin)


def split_command(command: str) -> list[str]:
    """Split on ; && || | and newlines, except inside single or double quotes."""
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            current.append(ch)
        elif command[i:i + 2] in ("&&", "||"):
            segments.append("".join(current))
            current = []
            i += 1
        elif ch in ";|\n\r":
            segments.append("".join(current))
            current = []
        else:  # a lone & (background / PowerShell call operator) stays in the segment
            current.append(ch)
        i += 1
    segments.append("".join(current))
    return [s.strip() for s in segments if s.strip()]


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
    return literal.replace("\\", "\\\\").replace("*", "\\*")


class RuleSet:
    def __init__(self, rules: Iterable[Rule] = ()) -> None:
        self._rules: list[Rule] = []
        for rule in rules:
            self.add(rule)

    def __len__(self) -> int:
        return len(self._rules)

    def add(self, rule: Rule) -> None:
        if not any(r.tool == rule.tool and r.pattern == rule.pattern and r.effect is rule.effect
                   for r in self._rules):
            self._rules.append(rule)

    def _hits_whole(self, rule: Rule, target: Target) -> bool:
        """Does the rule match the call as a whole (any segment, for commands)?"""
        if rule.pattern is None:
            return True
        if target.kind == "command":
            return (match_command(rule.pattern, target.command)
                    or any(match_command(rule.pattern, s) for s in target.segments))
        if target.kind == "path":
            return match_path(rule.pattern, target.rel)
        if target.kind == "name":
            return match_command(rule.pattern, target.name)
        return False

    def evaluate(self, tool: str, target: Target) -> tuple[Effect, Rule] | None:
        rules = [r for r in self._rules if r.tool == tool]
        for effect in (Effect.DENY, Effect.ASK):
            for rule in rules:
                if rule.effect is effect and self._hits_whole(rule, target):
                    return effect, rule
        allows = [r for r in rules if r.effect is Effect.ALLOW]
        if not allows:
            return None
        if target.kind != "command":
            for rule in allows:
                if self._hits_whole(rule, target):
                    return Effect.ALLOW, rule
            return None
        # A command is allowed when a bare rule or an exact (wildcard-free) rule covers it
        # whole, or every segment is covered. A wildcard must not swallow "; other-cmd".
        for rule in allows:
            if rule.pattern is None or (not has_wildcard(rule.pattern)
                                        and match_command(rule.pattern, target.command)):
                return Effect.ALLOW, rule
        if not target.segments:
            return None
        first: Rule | None = None
        for segment in target.segments:
            hit = next((r for r in allows if match_command(r.pattern or "", segment)), None)
            if hit is None:
                return None
            first = first or hit
        assert first is not None
        return Effect.ALLOW, first
