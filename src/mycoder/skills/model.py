"""What a Skill is (ch11 F1/F2/F5). Independent of the UI framework."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

# Same rule as slash command names (a Skill becomes /name); a test keeps them equal.
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

ENTRY_NAME = "SKILL.md"  # the entry file of a directory Skill
RESOURCES_MAX = 50  # attached files listed for a directory Skill
RESOURCES_DEPTH = 3  # directory levels below the Skill directory


class ExecMode(str, Enum):
    INLINE = "inline"  # shares the current conversation
    FORK = "fork"  # runs in an independent sub-conversation, the result flows back


class ForkContext(str, Enum):
    NONE = "none"  # no history
    RECENT = "recent"  # the last few turns
    FULL = "full"  # the whole history


class Tier(str, Enum):
    """Where a Skill comes from; earlier members win on a name clash."""

    PROJECT = "project"
    USER = "user"
    BUILTIN = "builtin"

    @property
    def label(self) -> str:
        return {"project": "项目", "user": "用户", "builtin": "内置"}[self.value]


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str  # the SOP after the frontmatter, not yet rendered
    path: Path  # the entry file: <x>.md or <dir>/SKILL.md
    tier: Tier
    tools: tuple[str, ...] | None = None  # None: no restriction
    mode: ExecMode = ExecMode.INLINE
    context: ForkContext = ForkContext.NONE
    model: str | None = None
    is_directory: bool = False

    @property
    def directory(self) -> Path:
        return self.path.parent

    def resources(self) -> list[str]:
        """Attached files of a directory Skill, as sorted posix paths relative to it."""
        if not self.is_directory:
            return []
        root = self.directory
        out: list[str] = []
        for current, dirs, files in os.walk(root):
            rel = Path(current).relative_to(root)
            depth = len(rel.parts)
            dirs[:] = sorted(d for d in dirs
                             if not d.startswith(".") and d != "__pycache__"
                             and depth + 1 < RESOURCES_DEPTH)
            for name in sorted(files):
                if name.startswith(".") or (depth == 0 and name == ENTRY_NAME):
                    continue
                out.append((rel / name).as_posix())
        out.sort()
        return out[:RESOURCES_MAX]
