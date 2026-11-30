"""The layered tool filter of sub-agents (ch13 F27)."""

from __future__ import annotations

from collections.abc import Collection, Sequence

AGENT_TOOL = "Agent"
MCP_PREFIX = "mcp__"

TASK_TOOLS = ("TaskList", "TaskGet", "TaskStop", "SendMessage")
SEND_MESSAGE = "SendMessage"
# ch15: the shared task list of a team, the team administration tools, and what a
# teammate gets on top of the ordinary sub-agent tools.
TEAM_TASK_TOOLS = ("TeamTaskCreate", "TeamTaskGet", "TeamTaskList", "TeamTaskUpdate")
TEAM_ADMIN_TOOLS = ("TeamCreate", "TeamDelete")
TEAMMATE_TOOLS: tuple[str, ...] = (*TEAM_TASK_TOOLS, SEND_MESSAGE)
# No sub-agent may ever use these: Agent (nesting stops here), the task tools, which
# steer the main agent's background tasks, and the team tools (teammates get some back).
ALL_AGENT_DISALLOWED_TOOLS: tuple[str, ...] = (AGENT_TOOL, *TASK_TOOLS, *TEAM_TASK_TOOLS,
                                               *TEAM_ADMIN_TOOLS)
# User / project roles lose these as well. Empty in ch13; kept as an extension point.
CUSTOM_AGENT_DISALLOWED_TOOLS: tuple[str, ...] = ()
# Background sub-agents only get the basic tools (plus every MCP tool).
ASYNC_AGENT_ALLOWED_TOOLS: tuple[str, ...] = (
    "read_file", "write_file", "edit_file", "glob", "grep", "bash", "load_skill",
)


def is_async_allowed(name: str) -> bool:
    return name in ASYNC_AGENT_ALLOWED_TOOLS or name.startswith(MCP_PREFIX)


def apply_agent_tool_filter(all_names: Sequence[str], *, background: bool = False,
                            custom: bool = False,
                            allowed: Collection[str] | None = None,
                            disallowed: Collection[str] = (),
                            teammate: bool = False) -> list[str]:
    """The tools a sub-agent may use, in registration order:
    all - global ban - custom ban - (background: whitelist) - role blacklist,
    then narrowed by the role whitelist (None = no narrowing). ch15: a ``teammate``
    keeps the team task tools and SendMessage whatever the role says."""
    out = [n for n in all_names if n not in ALL_AGENT_DISALLOWED_TOOLS]
    if custom:
        out = [n for n in out if n not in CUSTOM_AGENT_DISALLOWED_TOOLS]
    if background:
        out = [n for n in out if is_async_allowed(n)]
    out = [n for n in out if n not in disallowed]
    if allowed is not None:
        out = [n for n in out if n in allowed]
    if teammate:
        keep = set(out) | set(TEAMMATE_TOOLS)
        out = [n for n in all_names if n in keep]
    return out
