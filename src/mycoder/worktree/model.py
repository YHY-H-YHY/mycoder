"""Worktree data structures and errors (ch14 F5/F14-F16)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

BRANCH_PREFIX = "worktree-"


class WorktreeError(Exception):
    """A Worktree operation that cannot be done; the message is shown as is."""


class WorktreeHasChangesError(WorktreeError):
    """The Worktree has uncommitted changes or new commits."""


@dataclass(frozen=True)
class Worktree:
    name: str  # the original name (may contain "/")
    path: Path  # absolute: <repo>/.mycoder/worktrees/<flat>
    branch: str  # worktree-<flat>
    based_on: str  # the base ref it was created from (HEAD, a SHA, ...)
    head_commit: str  # the commit it was created at: the base for "new commits"
    created: datetime
    manual: bool  # created by /worktree create: never cleaned up automatically

    def to_meta(self) -> dict[str, Any]:
        return {"name": self.name, "branch": self.branch, "based_on": self.based_on,
                "head_commit": self.head_commit, "created": self.created.isoformat(),
                "manual": self.manual}

    @classmethod
    def from_meta(cls, data: Any, path: Path) -> Worktree | None:
        try:
            return cls(name=str(data["name"]), path=path, branch=str(data["branch"]),
                       based_on=str(data["based_on"]), head_commit=str(data["head_commit"]),
                       created=datetime.fromisoformat(str(data["created"])),
                       manual=bool(data["manual"]))
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class WorktreeSession:
    original_cwd: str
    worktree_path: str
    worktree_name: str
    original_branch: str
    original_head_commit: str
    session_id: str
    hook_based: bool = False  # reserved

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> WorktreeSession:
        if not isinstance(data, dict):
            raise ValueError("会话文件格式错误")
        names = {f.name for f in fields(cls)}
        missing = names - set(data) - {"hook_based"}
        if missing:
            raise ValueError(f"会话文件缺少字段：{', '.join(sorted(missing))}")
        return cls(**{k: v for k, v in data.items() if k in names})


class ExitAction(str, Enum):
    KEEP = "keep"
    REMOVE = "remove"


@dataclass(frozen=True)
class ExitOptions:
    discard_changes: bool = False


@dataclass(frozen=True)
class ExitReport:
    name: str
    removed: bool
    path: Path
    branch: str


@dataclass(frozen=True)
class CleanupReport:
    kept: bool
    path: Path | None = None
    branch: str = ""
