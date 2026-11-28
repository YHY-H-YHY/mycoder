"""Helpers for the ch13 sub-agent tests: a provider that routes each request to a script
by looking at it, and a main agent wired with the Agent tool and the task tools."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from mycoder.agent.agent_tool import AgentTool
from mycoder.agent.loop import Agent
from mycoder.context.session import SessionRuntime
from mycoder.conversation import Conversation
from mycoder.providers.base import SystemPrompt
from mycoder.subagent import FORK_TAG, AgentCatalog, AgentRoots
from mycoder.task import TaskManager, task_tools
from mycoder.tools import ToolContext, default_registry
from tests.conftest import HANG, FakeProvider, engine_for, provider_cfg

MAIN = "MAIN-STABLE"
ENV = "环境信息"


class Request:
    def __init__(self, system, messages, tools, reminder):
        self.system = system
        self.messages = messages
        self.tools = tools
        self.reminder = reminder

    @property
    def is_main(self) -> bool:
        return self.system.stable == MAIN and not self.is_fork

    @property
    def is_fork(self) -> bool:
        return any(m.role == "user" and FORK_TAG in m.content for m in self.messages)

    @property
    def tool_results(self) -> int:
        """Tool messages after the last user message: which step of the turn this is."""
        n = 0
        for m in reversed(self.messages):
            if m.role == "user":
                break
            n += m.role == "tool"
        return n

    @property
    def last_tool(self) -> str:
        tools = [m for m in self.messages if m.role == "tool"]
        return tools[-1].content if tools else ""


class RouteProvider(FakeProvider):
    """``route(request) -> script``. Script items as in FakeProvider, plus asyncio.Event
    (wait for it)."""

    def __init__(self, route: Callable[[Request], list[Any]], name: str = "fake") -> None:
        super().__init__(provider_cfg(name))
        self.route = route
        self.log: list[Request] = []

    async def stream_chat(self, system, messages, *, thinking, tools=(), reminder=""):
        req = Request(system, list(messages), [t.name for t in tools], reminder)
        self.log.append(req)
        self.requests.append((system, list(messages), thinking))
        self.tool_names.append(req.tools)
        self.reminders.append(reminder)
        for item in self.route(req):
            if item is HANG:
                await asyncio.Event().wait()
            elif isinstance(item, asyncio.Event):
                await item.wait()
            elif isinstance(item, BaseException):
                raise item
            elif callable(item):
                item()
            else:
                yield item
            await asyncio.sleep(0)

    def where(self, pred) -> list[Request]:
        return [r for r in self.log if pred(r)]


def catalog_for(tmp_path) -> AgentCatalog:
    c = AgentCatalog(AgentRoots(tmp_path / ".mycoder" / "agents", tmp_path / "uhome" / "agents"))
    c.load()
    return c


def make_main(tmp_path, route, *, catalog=None, engine=None, background=True,
              auto=120.0, resolve=None, history=()) -> tuple[Agent, RouteProvider, TaskManager]:
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    provider = RouteProvider(route)
    registry = default_registry()
    manager = TaskManager()
    registry.register(AgentTool(catalog or catalog_for(tmp_path), manager,
                                background_enabled=background, auto_background=auto,
                                resolve_provider=resolve))
    for tool in task_tools(manager):
        registry.register(tool)
    agent = Agent(provider, registry, ToolContext(tmp_path),
                  system=SystemPrompt(MAIN, ENV),
                  permissions=engine or engine_for(tmp_path),
                  conversation=Conversation(history), runtime=SessionRuntime(tmp_path))
    return agent, provider, manager


def agent_call(call_id="g1", **args) -> tuple[str, str, str]:
    args.setdefault("description", "子任务")
    args.setdefault("prompt", "做点事")
    return (call_id, "Agent", json.dumps(args, ensure_ascii=False))


async def wait_tasks(manager: TaskManager, timeout: float = 5.0) -> None:
    async def done() -> None:
        while manager.running:
            await asyncio.sleep(0.01)
        while manager._watchers:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(done(), timeout)


def tool_messages(agent) -> list:
    return [m for m in agent.history if m.role == "tool"]
