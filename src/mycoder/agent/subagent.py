"""Sub-agent helpers shared by the Agent tool and fork Skills (ch13 F8/F31)."""

from __future__ import annotations

from collections.abc import Collection

from mycoder.skills.tool import SYSTEM_TOOLS
from mycoder.tools.registry import ToolRegistry

FORK_NESTED = "Fork 子 Agent 不能再启动 Agent（检测到 fork boilerplate）"
SUB_NESTED = "子 Agent 不能再启动 Agent"
GUARD_BLOCKED = "子 Agent 不能使用工具 {name}。可用工具：{tools}"


class MaxTurnsReached(Exception):
    """The sub-agent hit its turn limit; ``text`` is its last reply (may be empty)."""

    def __init__(self, turns: int, text: str) -> None:
        super().__init__(f"达到最大轮次 {turns}")
        self.turns = turns
        self.text = text


class SubAgentFailed(Exception):
    """A request error, or repeated unknown tools; the message is shown to the model."""


def child_registry(parent: ToolRegistry, names: Collection[str]) -> ToolRegistry:
    """The tools in ``names``, in the parent's order. System tools (load_skill) are left
    out: the child registers its own copy bound to its own runtime, at the end."""
    registry = ToolRegistry()
    for name in parent.names():
        tool = parent.get(name)
        if tool is not None and name in names and name not in SYSTEM_TOOLS:
            registry.register(tool)
    return registry
