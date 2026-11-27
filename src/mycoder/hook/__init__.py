"""Hooks (ch12): automatic actions at fixed moments of the agent lifecycle."""

from mycoder.hook.actions import SUBAGENT_PLACEHOLDER, Outcome, run_action
from mycoder.hook.engine import EXIT_WAIT, HookEngine
from mycoder.hook.loader import HOOKS_FILE, hook_paths, load_hooks, parse_duration
from mycoder.hook.model import (
    TOOL_RESULT_MAX,
    Action,
    Atom,
    Combine,
    Condition,
    DispatchResult,
    Event,
    HookRule,
    HookState,
    HttpAction,
    Payload,
    PromptAction,
    ShellAction,
    SubagentAction,
    evaluate,
    field_text,
    payload_json,
)

__all__ = [
    "EXIT_WAIT",
    "HOOKS_FILE",
    "SUBAGENT_PLACEHOLDER",
    "TOOL_RESULT_MAX",
    "Action",
    "Atom",
    "Combine",
    "Condition",
    "DispatchResult",
    "Event",
    "HookEngine",
    "HookRule",
    "HookState",
    "HttpAction",
    "Outcome",
    "Payload",
    "PromptAction",
    "ShellAction",
    "SubagentAction",
    "evaluate",
    "field_text",
    "hook_paths",
    "load_hooks",
    "parse_duration",
    "payload_json",
    "run_action",
]
