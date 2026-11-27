"""Hook data: events, conditions, actions, rules and per-session state (ch12 F7-F15)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from mycoder.permission.matcher import Matcher, scalar_text

Payload = dict[str, Any]
DEFAULT_TIMEOUT = 30.0
TOOL_RESULT_MAX = 2000  # characters of a tool result in the PostToolUse payload
REASON_MAX = 1000  # characters of a block reason
DEFAULT_REASON = "被 Hook 拦截"


class Event(Enum):
    SESSION_START = "SessionStart"
    SESSION_RESUME = "SessionResume"
    SESSION_END = "SessionEnd"
    USER_PROMPT_SUBMIT = "UserPromptSubmit"
    STOP = "Stop"
    PRE_USER_MESSAGE = "PreUserMessage"
    PRE_TOOL_USE = "PreToolUse"
    POST_TOOL_USE = "PostToolUse"
    PRE_COMPACT = "PreCompact"
    POST_COMPACT = "PostCompact"
    NOTIFICATION = "Notification"

    @property
    def blocking(self) -> bool:
        """Can a hook on this event block what is about to happen (F9)?"""
        return self in (Event.PRE_TOOL_USE, Event.USER_PROMPT_SUBMIT)


class Combine(Enum):
    ALL_OF = "all_of"
    ANY_OF = "any_of"


@dataclass(frozen=True)
class Atom:
    field: str
    matcher: Matcher


@dataclass(frozen=True)
class Condition:
    combine: Combine
    atoms: tuple[Atom, ...]


@dataclass(frozen=True)
class ShellAction:
    command: str
    type: ClassVar[str] = "shell"


@dataclass(frozen=True)
class PromptAction:
    text: str
    type: ClassVar[str] = "prompt"


@dataclass(frozen=True)
class HttpAction:
    url: str
    method: str = "POST"
    headers: tuple[tuple[str, str], ...] = ()
    body: str | None = None
    type: ClassVar[str] = "http"


@dataclass(frozen=True)
class SubagentAction:
    agent_name: str
    prompt: str
    type: ClassVar[str] = "subagent"


Action = ShellAction | PromptAction | HttpAction | SubagentAction


@dataclass(frozen=True)
class HookRule:
    name: str
    event: Event
    action: Action
    source: Path
    condition: Condition | None = None
    only_once: bool = False
    is_async: bool = False
    timeout: float = DEFAULT_TIMEOUT

    @property
    def flags(self) -> list[str]:
        return [f for f, on in (("[once]", self.only_once), ("[async]", self.is_async)) if on]


@dataclass
class HookState:
    """One per session (on SessionRuntime): the only_once record and the prompt queue."""

    fired: set[str] = field(default_factory=set)
    prompts: list[str] = field(default_factory=list)
    ended: bool = False  # SessionEnd already dispatched

    def take_prompts(self) -> list[str]:
        out, self.prompts = self.prompts, []
        return out

    def child(self) -> HookState:
        """For a fork sub-conversation: the same only_once record, its own prompts."""
        return HookState(fired=self.fired)


@dataclass
class DispatchResult:
    blocked_by: str = ""
    reason: str = ""

    @property
    def blocked(self) -> bool:
        return bool(self.blocked_by)

    @property
    def message(self) -> str:
        """What the model / the user sees (F28 / F29)."""
        return f"[hook {self.blocked_by}] {self.reason}"


def _text(value: Any) -> str:
    scalar = scalar_text(value)
    if scalar is not None:
        return scalar
    if value is None:
        return ""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      default=str)


def field_text(payload: Mapping[str, Any], path: str) -> str:
    """The text of a dotted field (F14); a missing path is the empty string."""
    value: Any = payload
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return ""
        value = value[part]
    return _text(value)


def evaluate(cond: Condition | None, payload: Mapping[str, Any]) -> bool:
    if cond is None:
        return True
    hits = (atom.matcher.match(field_text(payload, atom.field)) for atom in cond.atoms)
    return all(hits) if cond.combine is Combine.ALL_OF else any(hits)


def payload_json(payload: Mapping[str, Any]) -> str:
    """Stable single-line JSON (F11)."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      default=str)
