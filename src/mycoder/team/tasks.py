"""The shared task list of a team (ch15 F21): ``tasks.json`` under a lock file."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from mycoder.team.filelock import file_lock
from mycoder.team.model import TeamError
from mycoder.team.store import atomic_write_json


class TaskBoardError(TeamError):
    pass


class TaskStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    BLOCKED = "blocked"


def parse_status(value: Any) -> TaskStatus:
    try:
        return TaskStatus(str(value).strip().lower())
    except ValueError:
        names = "、".join(s.value for s in TaskStatus)
        raise TaskBoardError(f"非法状态：{value}（可选 {names}）") from None


@dataclass
class TeamTask:
    id: str
    title: str
    description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    assignee: str = ""
    blocked_by: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    created_at: int = 0
    updated_at: int = 0

    def to_dict(self, ready: bool | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id, "title": self.title, "description": self.description,
            "status": self.status.value, "assignee": self.assignee,
            "blocked_by": list(self.blocked_by), "blocks": list(self.blocks),
            "created_at": self.created_at, "updated_at": self.updated_at}
        if ready is not None:
            out["is_ready"] = ready
        return out

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> TeamTask:
        try:
            status = TaskStatus(d.get("status") or "pending")
        except ValueError:
            status = TaskStatus.PENDING
        return cls(id=str(d["id"]), title=str(d.get("title") or ""),
                   description=str(d.get("description") or ""), status=status,
                   assignee=str(d.get("assignee") or ""),
                   blocked_by=[str(x) for x in d.get("blocked_by") or []],
                   blocks=[str(x) for x in d.get("blocks") or []],
                   created_at=int(d.get("created_at") or 0),
                   updated_at=int(d.get("updated_at") or 0))


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _discard(items: list[str], value: str) -> None:
    if value in items:
        items.remove(value)


class TaskBoard:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock_path = self.path.with_name(self.path.name + ".lock")

    def _load(self) -> dict[str, TeamTask]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise TaskBoardError(f"任务清单无法读取：{type(e).__name__}") from None
        items = raw.get("tasks", []) if isinstance(raw, dict) else []
        out: dict[str, TeamTask] = {}
        for d in items:
            if isinstance(d, dict) and d.get("id"):
                task = TeamTask.from_dict(d)
                out[task.id] = task
        return out

    def _save(self, tasks: dict[str, TeamTask]) -> None:
        atomic_write_json(self.path, {"tasks": [t.to_dict() for t in tasks.values()]})

    @staticmethod
    def _ready(task: TeamTask, tasks: dict[str, TeamTask]) -> bool:
        return all(tasks[b].status is TaskStatus.COMPLETED
                   for b in task.blocked_by if b in tasks)

    @staticmethod
    def _check_refs(task_id: str, ids: Iterable[str], tasks: dict[str, TeamTask]) -> None:
        for other in ids:
            if other == task_id:
                raise TaskBoardError(f"任务 {task_id} 不能依赖自己")
            if other not in tasks:
                raise TaskBoardError(f"未知任务：{other}")

    async def create(self, title: str, description: str = "", assignee: str = "",
                     blocked_by: Iterable[str] = ()) -> TeamTask:
        title = title.strip()
        if not title:
            raise TaskBoardError("title 不能为空")
        async with file_lock(self._lock_path):
            tasks = self._load()
            task_id = ""
            while not task_id or task_id in tasks:
                task_id = f"task_{secrets.token_hex(3)}"
            deps = list(dict.fromkeys(blocked_by))
            self._check_refs(task_id, deps, tasks)
            now = int(time.time())
            task = TeamTask(task_id, title, description, assignee=assignee.strip(),
                            blocked_by=deps, created_at=now, updated_at=now)
            for dep in deps:
                _add(tasks[dep].blocks, task_id)
            tasks[task_id] = task
            self._save(tasks)
            return task

    async def get(self, task_id: str) -> tuple[TeamTask, bool]:
        async with file_lock(self._lock_path):
            tasks = self._load()
        task = tasks.get(task_id.strip())
        if task is None:
            raise TaskBoardError(f"未知任务：{task_id}")
        return task, self._ready(task, tasks)

    async def list(self, status: TaskStatus | None = None) -> list[tuple[TeamTask, bool]]:
        async with file_lock(self._lock_path):
            tasks = self._load()
        return [(t, self._ready(t, tasks)) for t in tasks.values()
                if status is None or t.status is status]

    async def update(self, task_id: str, *, title: str | None = None,
                     description: str | None = None, status: Any = None,
                     assignee: str | None = None, add_blocks: Iterable[str] = (),
                     add_blocked_by: Iterable[str] = (), remove_blocks: Iterable[str] = (),
                     remove_blocked_by: Iterable[str] = ()) -> tuple[TeamTask, bool]:
        new_status = parse_status(status) if status not in (None, "") else None
        async with file_lock(self._lock_path):
            tasks = self._load()
            task = tasks.get(task_id.strip())
            if task is None:
                raise TaskBoardError(f"未知任务：{task_id}")
            add_blocks, add_blocked_by = list(add_blocks), list(add_blocked_by)
            self._check_refs(task.id, [*add_blocks, *add_blocked_by], tasks)
            if title is not None:
                if not title.strip():
                    raise TaskBoardError("title 不能为空")
                task.title = title.strip()
            if description is not None:
                task.description = description
            if new_status is not None:
                task.status = new_status
            if assignee is not None:
                task.assignee = assignee.strip()
            for other in add_blocks:  # task blocks other
                _add(task.blocks, other)
                _add(tasks[other].blocked_by, task.id)
            for other in add_blocked_by:  # other blocks task
                _add(task.blocked_by, other)
                _add(tasks[other].blocks, task.id)
            for other in remove_blocks:
                _discard(task.blocks, other)
                if other in tasks:
                    _discard(tasks[other].blocked_by, task.id)
            for other in remove_blocked_by:
                _discard(task.blocked_by, other)
                if other in tasks:
                    _discard(tasks[other].blocks, task.id)
            task.updated_at = int(time.time())
            self._save(tasks)
            return task, self._ready(task, tasks)
