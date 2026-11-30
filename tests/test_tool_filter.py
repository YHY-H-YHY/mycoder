"""ch13 F27: the layered sub-agent tool filter."""

import pytest

from mycoder.tools.filter import (
    ALL_AGENT_DISALLOWED_TOOLS,
    ASYNC_AGENT_ALLOWED_TOOLS,
    apply_agent_tool_filter,
    is_async_allowed,
)

ALL = ["read_file", "write_file", "edit_file", "bash", "glob", "grep", "mcp__fs__read",
       "Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage", "load_skill"]


BANNED = ("Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage", "TeamTaskCreate",
          "TeamTaskGet", "TeamTaskList", "TeamTaskUpdate", "TeamCreate", "TeamDelete")


def test_constants():
    assert ALL_AGENT_DISALLOWED_TOOLS == BANNED
    assert "Agent" not in ASYNC_AGENT_ALLOWED_TOOLS and "TaskStop" not in ASYNC_AGENT_ALLOWED_TOOLS


@pytest.mark.parametrize(("kwargs", "expected"), [
    ({}, [n for n in ALL if n not in BANNED]),
    ({"background": True},
     ["read_file", "write_file", "edit_file", "bash", "glob", "grep", "mcp__fs__read",
      "load_skill"]),
    ({"disallowed": ["bash"]}, [n for n in ALL if n not in ("bash", *BANNED)]),
    ({"allowed": ["grep", "read_file", "Agent"]}, ["read_file", "grep"]),
    ({"allowed": ["read_file", "grep", "bash"], "disallowed": ["bash"]}, ["read_file", "grep"]),
    ({"background": True, "allowed": ["TaskList", "mcp__fs__read"]}, ["mcp__fs__read"]),
    ({"allowed": []}, []),
    ({"custom": True}, [n for n in ALL if n not in BANNED]),
])
def test_filter(kwargs, expected):
    assert apply_agent_tool_filter(ALL, **kwargs) == expected


@pytest.mark.parametrize(("name", "ok"), [
    ("bash", True), ("mcp__x__y", True), ("mcp_x", False), ("TaskGet", False), ("Agent", False),
])
def test_is_async_allowed(name, ok):
    assert is_async_allowed(name) is ok
