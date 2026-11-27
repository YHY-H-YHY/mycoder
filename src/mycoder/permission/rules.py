"""Permission rules ``Tool(pattern)``: parsing, matching and merged evaluation (spec F3/F4).

All rules from every settings layer plus the session rules form one set. Evaluation is
deny > ask > allow, whichever layer a rule came from. Since ch12 a pattern may be exact
(``=v``), a regex (``~re``), a negation (``!inner``) or the ch06 glob (no prefix).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from mycoder.permission.globbing import (  # noqa: F401  (re-exported for ch06 callers)
    exact_pattern,
    has_wildcard,
    match_command,
    match_path,
)
from mycoder.permission.matcher import (
    GlobMatcher,
    Matcher,
    MatcherError,
    compile_pattern,
    is_whole_safe,
)
from mycoder.permission.types import Effect

RULE_TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep")
_RULE_RE = re.compile(rf"^({'|'.join(RULE_TOOLS)})(?:\((.*)\))?$", re.DOTALL)
# MCP tools (ch07) are matched by name: "mcp__github__create_issue" or "mcp__github__*".
MCP_RULE = "mcp"
_MCP_RULE_RE = re.compile(r"^mcp__[A-Za-z0-9_*-]+$")


@dataclass(frozen=True)
class Rule:
    tool: str
    pattern: str | None  # None matches every call to the tool
    effect: Effect
    origin: str = "session"  # "user" / "project" / "local" / "session"
    matcher: Matcher | None = field(default=None, compare=False)  # compiled ``pattern``

    def __post_init__(self) -> None:
        if self.matcher is None and self.pattern is not None:
            kind = "command" if self.tool in ("Bash", MCP_RULE) else "path"
            m: Matcher = (GlobMatcher(self.pattern, "command") if self.tool == MCP_RULE
                          else compile_pattern(self.pattern, kind))
            object.__setattr__(self, "matcher", m)

    def hits(self, text: str) -> bool:
        return self.matcher is None or self.matcher.match(text)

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


def parse_rule_checked(text: object, effect: Effect,
                       origin: str) -> tuple[Rule | None, str | None]:
    """A rule from its text, or None and the reason it is invalid."""
    if not isinstance(text, str):
        return None, "规则必须是字符串"
    match = _RULE_RE.match(text.strip())
    if match is None:
        if _MCP_RULE_RE.match(text.strip()):
            return Rule(MCP_RULE, text.strip(), effect, origin), None
        return None, "格式应为 工具名(模式)，工具名为 " + "/".join(RULE_TOOLS) + " 或 mcp__…"
    tool, pattern = match.group(1), match.group(2)
    if pattern is not None and not pattern.strip():
        return None, "模式为空"
    try:
        return Rule(tool, pattern, effect, origin), None
    except MatcherError as e:
        return None, str(e)


def parse_rule(text: object, effect: Effect, origin: str) -> Rule | None:
    """A rule from its text, or None when the text is not a valid rule."""
    return parse_rule_checked(text, effect, origin)[0]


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
        if rule.matcher is None:
            return True
        if target.kind == "command":
            return rule.hits(target.command) or any(rule.hits(s) for s in target.segments)
        if target.kind == "path":
            return rule.hits(target.rel)
        if target.kind == "name":
            return rule.hits(target.name)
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
        # whole, or every segment is covered. A wildcard, a regex or a negation must not
        # swallow "; other-cmd" (ch12 F2).
        for rule in allows:
            if rule.matcher is None or (is_whole_safe(rule.matcher)
                                        and rule.hits(target.command)):
                return Effect.ALLOW, rule
        if not target.segments:
            return None
        first: Rule | None = None
        for segment in target.segments:
            hit = next((r for r in allows if r.matcher is not None and r.hits(segment)),
                       None)
            if hit is None:
                return None
            first = first or hit
        assert first is not None
        return Effect.ALLOW, first
