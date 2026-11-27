"""Matchers shared by permission rules and Hook conditions (ch12 F1 / F15).

Four kinds: exact (``=v``), regex (``~re``, searched), negation (``!inner``) and the glob
of ch06 (no prefix). A leading ``\\=`` / ``\\~`` / ``\\!`` is a glob starting with that
character literally.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from mycoder.permission.globbing import has_wildcard, match_command, match_path

GlobKind = Literal["command", "path", "hook"]
PREFIXES = "=~!"


class MatcherError(ValueError):
    """An invalid pattern; the message is shown to the user."""


class Matcher(Protocol):
    def match(self, text: str) -> bool: ...


@dataclass(frozen=True)
class ExactMatcher:
    value: str

    def match(self, text: str) -> bool:
        return text == self.value

    def __str__(self) -> str:
        return f"={self.value}"


@dataclass(frozen=True)
class RegexMatcher:
    source: str
    regex: re.Pattern[str]

    def match(self, text: str) -> bool:
        return self.regex.search(text) is not None

    def __str__(self) -> str:
        return f"~{self.source}"


@dataclass(frozen=True)
class GlobMatcher:
    pattern: str
    kind: GlobKind

    def match(self, text: str) -> bool:
        if self.kind == "command":
            return match_command(self.pattern, text)
        if self.kind == "hook":
            text = text.replace("\\", "/")
        return match_path(self.pattern, text)

    def __str__(self) -> str:
        return self.pattern


@dataclass(frozen=True)
class NotMatcher:
    inner: Matcher

    def match(self, text: str) -> bool:
        return not self.inner.match(text)

    def __str__(self) -> str:
        return f"!{self.inner}"


def _regex(source: str) -> RegexMatcher:
    if not source:
        raise MatcherError("正则为空")
    try:
        return RegexMatcher(source, re.compile(source))
    except re.error as e:
        raise MatcherError(f"正则错误：{e}") from None


def compile_pattern(pattern: str, kind: GlobKind) -> Matcher:
    """A matcher from the text inside ``Tool(...)``. Raises MatcherError."""
    if not pattern:
        raise MatcherError("模式为空")
    head, rest = pattern[0], pattern[1:]
    if head == "=":
        return ExactMatcher(rest)
    if head == "~":
        return _regex(rest)
    if head == "!":
        if not rest:
            raise MatcherError("! 后面缺少内容")
        return NotMatcher(compile_pattern(rest, kind))
    if head == "\\" and rest[:1] in tuple(PREFIXES):
        return GlobMatcher(rest, kind)
    return GlobMatcher(pattern, kind)


def scalar_text(value: object) -> str | None:
    """bool -> true/false, numbers -> decimal text, str as is; None for anything else."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    return None


MATCH_TYPES = ("exact", "glob", "regex", "not")


def compile_spec(spec: object, kind: GlobKind = "hook") -> Matcher:
    """A matcher from a Hook ``match`` mapping ``{type, value}`` / ``{type: not, inner}``."""
    if not isinstance(spec, dict):
        raise MatcherError("match 必须是映射")
    kind_name = spec.get("type")
    if kind_name not in MATCH_TYPES:
        raise MatcherError(f"match.type 必须是 {' / '.join(MATCH_TYPES)} 之一")
    if kind_name == "not":
        extra = set(spec) - {"type", "inner"}
        if extra:
            raise MatcherError(f"not 不接受字段 {', '.join(sorted(map(str, extra)))}")
        if "inner" not in spec:
            raise MatcherError("not 缺少 inner")
        return NotMatcher(compile_spec(spec["inner"], kind))
    extra = set(spec) - {"type", "value"}
    if extra:
        raise MatcherError(f"{kind_name} 不接受字段 {', '.join(sorted(map(str, extra)))}")
    value = scalar_text(spec.get("value"))
    if value is None:
        raise MatcherError(f"{kind_name} 缺少 value（字符串、数字或布尔）")
    if kind_name == "exact":
        return ExactMatcher(value)
    if kind_name == "regex":
        return _regex(value)
    if not value:
        raise MatcherError("glob 为空")
    return GlobMatcher(value, kind)


def is_whole_safe(m: Matcher) -> bool:
    """May this matcher, as an allow rule, cover a whole command at once? Only when it
    cannot swallow a trailing ``; other-command``: exact, or a glob without wildcards."""
    if isinstance(m, ExactMatcher):
        return True
    return isinstance(m, GlobMatcher) and not has_wildcard(m.pattern)
