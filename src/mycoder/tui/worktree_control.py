"""The app side of /worktree (ch14 F24-F29): the manager plus switching the main agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mycoder.command.ui import WorktreeSummary
from mycoder.worktree import ExitAction, ExitOptions, WorktreeManager


class AppWorktreeControl:
    def __init__(self, manager: WorktreeManager, app: Any) -> None:
        self.manager = manager
        self.app = app  # MyCoderApp: use_workspace(path), cwd

    async def create(self, name: str) -> tuple[Path, str]:
        wt = await self.manager.create(name, "HEAD", manual=True)
        return wt.path, wt.branch

    def current(self) -> str | None:
        session = self.manager.current_session
        return session.worktree_name if session is not None else None

    def list(self) -> list[WorktreeSummary]:
        current = self.current()
        return [WorktreeSummary(w.name, w.path, w.branch, w.name == current, w.manual)
                for w in self.manager.list()]

    async def enter(self, name: str) -> Path:
        session = await self.manager.enter(name)
        path = Path(session.worktree_path)
        self.app.use_workspace(path)
        return path

    async def exit(self, remove: bool, discard: bool) -> tuple[str, bool]:
        action = ExitAction.REMOVE if remove else ExitAction.KEEP
        report = await self.manager.exit(action, ExitOptions(discard_changes=discard))
        self.app.use_workspace(self.app.cwd)
        return report.name, report.removed

    async def remove(self, name: str, discard: bool) -> None:
        await self.manager.remove(name, ExitOptions(discard_changes=discard))
