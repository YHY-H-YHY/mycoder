"""Team and member records (ch15 F1/F2/F4)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from mycoder.team.store import atomic_write_json, read_json

log = logging.getLogger("mycoder.team")

LEAD = "lead"  # the lead's member name and agent id
CONFIG_NAME = "config.json"
TASKS_NAME = "tasks.json"
MAILBOX_DIR = "mailbox"


class TeamError(Exception):
    """A team operation that cannot be done; the message is shown to the model / user."""


class TeamNotFoundError(TeamError):
    pass


class TeamHasActiveMembersError(TeamError):
    pass


class MemberExistsError(TeamError):
    pass


class MemberNotFoundError(TeamError):
    pass


class TeammateSpawnError(TeamError):
    pass


class BackendType(StrEnum):
    TMUX = "tmux"
    WINDOWS_TERMINAL = "windows-terminal"
    IN_PROCESS = "in-process"

    @property
    def is_pane(self) -> bool:
        return self is not BackendType.IN_PROCESS


def _backend(value: Any) -> BackendType:
    try:
        return BackendType(value)
    except ValueError:
        return BackendType.IN_PROCESS


@dataclass
class Member:
    name: str
    agent_id: str
    agent_type: str = ""  # role name; "" = fork
    model: str = ""  # "" = inherit
    worktree_path: str = ""
    branch: str = ""
    backend_type: BackendType = BackendType.IN_PROCESS
    pane_id: str = ""
    is_active: bool | None = None  # None / True: active; False: idle
    plan_mode_required: bool = False
    session_dir: str = ""

    @property
    def idle(self) -> bool:
        return self.is_active is False

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "agent_id": self.agent_id, "agent_type": self.agent_type,
                "model": self.model, "worktree_path": self.worktree_path,
                "branch": self.branch, "backend_type": self.backend_type.value,
                "pane_id": self.pane_id, "is_active": self.is_active,
                "plan_mode_required": self.plan_mode_required,
                "session_dir": self.session_dir}

    @classmethod
    def from_dict(cls, d: Any) -> Member:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str) \
                or not isinstance(d.get("agent_id"), str):
            raise ValueError("成员记录缺少 name / agent_id")
        active = d.get("is_active")
        return cls(
            name=d["name"], agent_id=d["agent_id"],
            agent_type=str(d.get("agent_type") or ""), model=str(d.get("model") or ""),
            worktree_path=str(d.get("worktree_path") or ""),
            branch=str(d.get("branch") or ""),
            backend_type=_backend(d.get("backend_type")),
            pane_id=str(d.get("pane_id") or ""),
            is_active=active if isinstance(active, bool) else None,
            plan_mode_required=d.get("plan_mode_required") is True,
            session_dir=str(d.get("session_dir") or ""))


@dataclass(eq=False)
class Team:
    name: str
    sanitized_name: str
    backend: BackendType
    dir: Path
    project_root: str = ""
    description: str = ""
    lead_agent_id: str = LEAD
    created_at: float = field(default_factory=time.time)
    members: list[Member] = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def config_path(self) -> Path:
        return self.dir / CONFIG_NAME

    @property
    def tasks_path(self) -> Path:
        return self.dir / TASKS_NAME

    @property
    def mailbox_dir(self) -> Path:
        return self.dir / MAILBOX_DIR

    @property
    def teammates(self) -> list[Member]:
        return [m for m in self.members if m.agent_id != self.lead_agent_id]

    def member(self, name_or_id: str) -> Member | None:
        key = name_or_id.strip()
        for m in self.members:
            if m.name == key or m.agent_id == key:
                return m
        return None

    # ---- persistence ----

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "sanitized_name": self.sanitized_name,
                "lead_agent_id": self.lead_agent_id, "backend": self.backend.value,
                "description": self.description, "project_root": self.project_root,
                "created_at": self.created_at,
                "members": [m.to_dict() for m in self.members]}

    @classmethod
    def from_dict(cls, d: Any, directory: Path) -> Team:
        if not isinstance(d, dict):
            raise ValueError("配置不是 JSON 对象")
        for key in ("name", "sanitized_name"):
            if not isinstance(d.get(key), str) or not d[key]:
                raise ValueError(f"缺少 {key}")
        members = d.get("members", [])
        if not isinstance(members, list):
            raise ValueError("members 不是数组")
        created = d.get("created_at")
        return cls(name=d["name"], sanitized_name=d["sanitized_name"],
                   backend=_backend(d.get("backend")), dir=directory,
                   project_root=str(d.get("project_root") or ""),
                   description=str(d.get("description") or ""),
                   lead_agent_id=str(d.get("lead_agent_id") or LEAD),
                   created_at=float(created) if isinstance(created, (int, float)) else 0.0,
                   members=[Member.from_dict(m) for m in members])

    def save_locked(self) -> None:
        atomic_write_json(self.config_path, self.to_dict())

    def reload_members_locked(self) -> None:
        """F4: take the members from disk before changing them, so another process's
        update (a pane teammate marking itself idle) is not overwritten. A missing or
        unreadable file keeps the in-memory list."""
        try:
            data = read_json(self.config_path)
            members = [Member.from_dict(m) for m in data.get("members", [])]
        except (OSError, ValueError, AttributeError) as e:
            log.debug("team %s: reload skipped (%s)", self.sanitized_name, type(e).__name__)
            return
        self.members = members

    async def add_member(self, member: Member) -> None:
        async with self.lock:
            self.reload_members_locked()
            if self.member(member.name) is not None:
                raise MemberExistsError(f"Team {self.sanitized_name} 已有成员 {member.name}")
            self.members.append(member)
            self.save_locked()

    async def set_member_active(self, name: str, active: bool) -> bool:
        """False when the member is not (or no longer) in the team."""
        async with self.lock:
            self.reload_members_locked()
            m = self.member(name)
            if m is None:
                return False
            m.is_active = active
            self.save_locked()
            return True

    async def remove_member(self, name: str) -> Member | None:
        async with self.lock:
            self.reload_members_locked()
            m = self.member(name)
            if m is None:
                return None
            self.members.remove(m)
            self.save_locked()
            return m

    async def update_member(self, name: str, **fields: Any) -> None:
        async with self.lock:
            self.reload_members_locked()
            m = self.member(name)
            if m is None:
                return
            for key, value in fields.items():
                setattr(m, key, value)
            self.save_locked()
