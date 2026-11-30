"""Helpers for the ch15 team tests: a lead agent in a temporary git repository with an
in-process TeamManager, scripted by a RouteProvider."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from mycoder.agent.agent_tool import AgentTool
from mycoder.agent.loop import Agent
from mycoder.context.session import SessionRuntime
from mycoder.conversation import Conversation
from mycoder.providers.base import SystemPrompt
from mycoder.task import TaskManager, task_tools
from mycoder.task.names import AgentNameRegistry
from mycoder.team import BackendType, TeamManager, team_admin_tools, team_task_tools
from mycoder.tools import ToolContext, default_registry
from tests.conftest import engine_for
from tests.subagent_support import ENV, MAIN, RouteProvider, catalog_for
from tests.worktree_support import make_repo


class Lab:
    """A lead (``agent``), its provider, the TaskManager and the TeamManager."""

    def __init__(self, tmp_path: Path, route, *, backend: BackendType = BackendType.IN_PROCESS,
                 backend_factory: Any = None, fork_teammate: bool = False,
                 root: Path | None = None, home: Path | None = None) -> None:
        from mycoder.worktree import WorktreeManager

        self.root = root or make_repo(tmp_path / "repo")
        self.home = home or tmp_path / "home"
        self.provider = RouteProvider(route)
        names = AgentNameRegistry()
        self.tasks = TaskManager(names=names)
        self.worktrees = WorktreeManager(self.root)
        extra: dict[str, Any] = {}
        if backend_factory is not None:
            extra["backend_factory"] = backend_factory
        self.teams = TeamManager(self.home / "teams", self.root, worktrees=self.worktrees,
                                 tasks=self.tasks, names=names, detect=lambda: backend,
                                 fork_teammate=fork_teammate, **extra)
        self.catalog = catalog_for(self.root)
        self.teams.catalog = self.catalog
        self.teams.environment_for = lambda path: f"ENV:{Path(path).name}"
        registry = default_registry()
        registry.register(AgentTool(self.catalog, self.tasks, worktrees=self.worktrees,
                                    teams=self.teams))
        for tool in [*task_tools(self.tasks, self.teams), *team_admin_tools(self.teams),
                     *team_task_tools(self.teams)]:
            registry.register(tool)
        self.agent = Agent(self.provider, registry, ToolContext(self.root),
                           system=SystemPrompt(MAIN, ENV),
                           permissions=engine_for(self.root), conversation=Conversation(),
                           runtime=SessionRuntime(self.root))
        self.teams.lead = self.agent
        self.teams.provider_name = "fake"

    async def idle(self, timeout: float = 10.0) -> None:
        """Wait until no teammate task runs and every listener has finished."""
        async def done() -> None:
            while True:
                await asyncio.sleep(0.02)
                if not self.tasks.running and not self.tasks._watchers:
                    await asyncio.sleep(0.05)
                    if not self.tasks.running and not self.tasks._watchers:
                        return

        await asyncio.wait_for(done(), timeout)

    async def lead_mail(self) -> list:
        return await self.teams.poll_lead_mail()


def call(tool: str, call_id: str = "c1", /, **args) -> tuple[str, str, str]:
    return (call_id, tool, json.dumps(args, ensure_ascii=False))


def is_member(req, name: str) -> bool:
    """A request of teammate ``name`` (its first user message names it)."""
    return any(m.role == "user" and f"你的成员名: {name}" in m.content for m in req.messages)


def last_user(req) -> str:
    users = [m for m in req.messages if m.role == "user"]
    return users[-1].content if users else ""
