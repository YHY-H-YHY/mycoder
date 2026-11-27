"""Events the agent emits during a turn. The UI renders a turn from these alone (spec F3)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum

from mycoder.context.compact import Trigger
from mycoder.permission import Choice
from mycoder.providers.errors import ProviderError
from mycoder.tools.base import ToolResult


class StopReason(Enum):
    COMPLETED = "completed"  # the model replied without tool calls
    MAX_ITERATIONS = "max_iterations"
    CANCELLED = "cancelled"
    UNKNOWN_TOOLS = "unknown_tools"
    ERROR = "error"
    BLOCKED = "blocked"  # ch12: a UserPromptSubmit hook stopped the message


@dataclass(frozen=True)
class IterationStarted:
    n: int  # 1-based iteration (request) number within the turn


@dataclass(frozen=True)
class TextChunk:
    text: str  # model text delta, forwarded as it streams


@dataclass(frozen=True)
class ToolStarted:
    call_id: str
    display_name: str
    key_arg: str


@dataclass(frozen=True)
class ToolFinished:
    call_id: str
    result: ToolResult


@dataclass(frozen=True, eq=False)
class ApprovalRequested:
    """A call needs the user's decision (ch06 layer 5). The UI answers by setting
    ``future``; cancelling the turn cancels the wait. Emitted after the call's ToolStarted."""

    call_id: str
    display_name: str
    detail: str  # full command for Bash, the path for file tools
    reason: str
    choices: tuple[Choice, ...]
    future: asyncio.Future[Choice]


@dataclass(frozen=True)
class UsageReport:
    input_tokens: int  # usage of one request; the UI keeps the running total
    output_tokens: int
    cache_hit_tokens: int = 0  # logged and printed by scripts/cache_check.py; not shown in the UI


@dataclass(frozen=True)
class CompactStarted:
    trigger: Trigger  # ch08: a summary compaction began


@dataclass(frozen=True)
class CompactFinished:
    trigger: Trigger
    before: int  # estimated context tokens before / after
    after: int


@dataclass(frozen=True)
class CompactFailed:
    trigger: Trigger
    reason: str  # shown to the user; never contains a secret
    disabled: bool = False  # this failure tripped the automatic-compaction breaker


@dataclass(frozen=True)
class CompactSkipped:
    reason: str  # /compact with nothing to compact


@dataclass(frozen=True)
class TurnFailed:
    error: ProviderError  # always followed by TurnEnded(ERROR)


@dataclass(frozen=True)
class PromptChecking:
    """ch12 F29: UserPromptSubmit hooks are checking the message; nothing is in the
    history yet. Until IterationStarted, a TurnEnded means the message was not sent."""


@dataclass(frozen=True)
class PromptBlocked:
    message: str  # "[hook name] reason"; followed by TurnEnded(BLOCKED)


@dataclass(frozen=True)
class TurnEnded:
    reason: StopReason
    elapsed: float  # seconds; always the last event of a turn


AgentEvent = (
    IterationStarted | TextChunk | ToolStarted | ToolFinished | ApprovalRequested
    | UsageReport | TurnFailed | TurnEnded
    | CompactStarted | CompactFinished | CompactFailed | CompactSkipped
    | PromptChecking | PromptBlocked
)
