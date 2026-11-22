"""Events the agent emits during a turn. The UI renders a turn from these alone (spec F3)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from mycoder.providers.errors import ProviderError
from mycoder.tools.base import ToolResult


class StopReason(Enum):
    COMPLETED = "completed"  # the model replied without tool calls
    MAX_ITERATIONS = "max_iterations"
    CANCELLED = "cancelled"
    UNKNOWN_TOOLS = "unknown_tools"
    ERROR = "error"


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


@dataclass(frozen=True)
class UsageReport:
    input_tokens: int  # usage of one request; the UI keeps the running total
    output_tokens: int
    cache_hit_tokens: int = 0  # logged and printed by scripts/cache_check.py; not shown in the UI


@dataclass(frozen=True)
class TurnFailed:
    error: ProviderError  # always followed by TurnEnded(ERROR)


@dataclass(frozen=True)
class TurnEnded:
    reason: StopReason
    elapsed: float  # seconds; always the last event of a turn


AgentEvent = (
    IterationStarted | TextChunk | ToolStarted | ToolFinished | UsageReport | TurnFailed
    | TurnEnded
)
