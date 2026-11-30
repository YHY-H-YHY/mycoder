"""Agent role definitions (ch13 F4/F5/F7)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from mycoder.permission import Mode

FORK_NAME = "__fork__"
INHERIT = "inherit"
WORKTREE = "worktree"  # isolation: run in a temporary git Worktree (ch14 F21)


class Source(IntEnum):
    """Where a definition came from; a larger value wins a name clash (F5)."""

    PLUGIN = 0  # placeholder: never loaded in ch13 (F7)
    BUILTIN = 1
    USER = 2
    PROJECT = 3

    def __str__(self) -> str:
        return self.name.lower()


@dataclass(frozen=True)
class Definition:
    """One role, parsed from Markdown + YAML frontmatter."""

    name: str
    description: str
    system_prompt: str = ""  # the Markdown body
    tools: tuple[str, ...] | None = None  # whitelist; None = no narrowing
    disallowed_tools: tuple[str, ...] = ()
    model: str = INHERIT  # inherit, a provider name, or a model of the current provider
    max_turns: int = 0  # 0 = the global MAX_ITERATIONS
    permission_mode: Mode | None = None  # None = the main session's mode (F11)
    dont_ask: bool = False  # permissionMode: dontAsk
    background: bool = False  # always run in the background
    isolation: str = ""  # "" or WORKTREE (ch14)
    path: Path | None = None
    source: Source = Source.BUILTIN

    @property
    def is_fork(self) -> bool:
        return self.name == FORK_NAME

    @property
    def is_custom(self) -> bool:
        """User / project / plugin roles (F27 step 3)."""
        return self.source is not Source.BUILTIN and not self.is_fork

    @property
    def key(self) -> str:
        return self.name.lower()


def fork_definition() -> Definition:
    """The base of the fork path: inherits everything from the parent (F22)."""
    return Definition(name=FORK_NAME, description="Fork 子 Agent：继承父对话", background=True)
