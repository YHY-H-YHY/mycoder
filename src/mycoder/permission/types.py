"""Basic permission types: modes, categories, rule effects, verdicts and user choices."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Mode(Enum):
    """Permission mode; also selects Plan Mode behaviour in the agent (spec F5/F7)."""

    DEFAULT = "default"
    ACCEPT_EDITS = "acceptEdits"
    PLAN = "plan"
    BYPASS = "bypassPermissions"

    @property
    def label(self) -> str:
        """Status bar text."""
        return _LABELS[self]

    def next(self) -> Mode:
        """Shift+Tab order: default -> acceptEdits -> plan -> bypassPermissions -> default."""
        members = list(Mode)
        return members[(members.index(self) + 1) % len(members)]


_LABELS = {
    Mode.DEFAULT: "DEFAULT",
    Mode.ACCEPT_EDITS: "ACCEPT EDITS",
    Mode.PLAN: "PLAN",
    Mode.BYPASS: "BYPASS",
}


def parse_mode(value: object) -> Mode | None:
    """A ``default_mode`` value from a settings file; case-insensitive, None if invalid."""
    if not isinstance(value, str):
        return None
    wanted = value.strip().lower()
    for mode in Mode:
        if mode.value.lower() == wanted:
            return mode
    return None


class Category(Enum):
    READ = "只读操作"
    WRITE = "文件写操作"
    EXEC = "命令执行"


class Effect(Enum):
    """The result a rule declares."""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class Decision(Enum):
    """Outcome of the first four layers."""

    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


class Source(Enum):
    """Which layer produced a verdict."""

    BLACKLIST = "黑名单"
    SANDBOX = "沙箱"
    RULE = "规则"
    MODE = "模式"


class Choice(Enum):
    """The user's answer to an approval prompt (spec F8)."""

    ALLOW_ONCE = "允许本次"
    ALLOW_SESSION = "本会话允许"
    ALLOW_ALWAYS = "永久允许"
    DENY = "拒绝本次"


ALL_CHOICES = (Choice.ALLOW_ONCE, Choice.ALLOW_SESSION, Choice.ALLOW_ALWAYS, Choice.DENY)
ONCE_CHOICES = (Choice.ALLOW_ONCE, Choice.DENY)


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    source: Source
    reason: str = ""  # fed back to the model on DENY, shown to the user on ASK
    rule: str | None = None  # the matching rule's text, e.g. "Bash(git *)"

    @property
    def choices(self) -> tuple[Choice, ...]:
        """An ask rule outranks any allow rule, so remembering an approval would be useless."""
        if self.decision is Decision.ASK and self.source is Source.RULE:
            return ONCE_CHOICES
        return ALL_CHOICES
