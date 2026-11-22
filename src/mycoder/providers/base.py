"""The unified provider interface every backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, Literal

import httpx

from mycoder.config import ProviderConfig


@dataclass(frozen=True)
class ToolCall:
    """One tool call requested by the model, fully assembled from the stream."""

    id: str  # protocol-side call id, pairs the call with its result
    name: str  # tool name, e.g. "read_file"
    arguments: str  # raw JSON text as streamed (may be invalid; the tool registry validates)


@dataclass(frozen=True)
class ToolSpec:
    """Protocol-neutral tool definition exported by the tool registry."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema: type/properties/required


@dataclass(frozen=True)
class SystemPrompt:
    """The two system sections of every request (ch05 spec F2/F3)."""

    stable: str  # stable modules: part of the cached fixed prefix, identical every request
    environment: str = ""  # session snapshot, sent right after ``stable``; empty = not sent


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()  # assistant only
    tool_call_id: str | None = None  # tool only
    reasoning: str | None = None  # assistant only: thinking text; sent back, never shown


@dataclass(frozen=True)
class ThinkingDelta:
    text: str


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCallsEvent:
    """All tool calls of one reply, emitted once when the stream completes."""

    calls: tuple[ToolCall, ...]


@dataclass(frozen=True)
class UsageEvent:
    """Token usage of one request, emitted at most once, just before the stream completes."""

    input_tokens: int
    output_tokens: int
    cache_hit_tokens: int = 0  # input tokens served from the server's prefix cache


StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent | UsageEvent


class Provider(ABC):
    DEFAULT_BASE_URL: ClassVar[str] = ""

    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None:
        self._config = config
        self._client = client

    @property
    def config(self) -> ProviderConfig:
        return self._config

    @property
    def base_url(self) -> str:
        return (self._config.base_url or self.DEFAULT_BASE_URL).rstrip("/")

    @abstractmethod
    def stream_chat(
        self,
        system: SystemPrompt,
        messages: Sequence[ChatMessage],
        *,
        thinking: bool,
        tools: Sequence[ToolSpec] = (),
        reminder: str = "",
    ) -> AsyncIterator[StreamEvent]:
        """Send one streaming request and yield events as they arrive.

        Wire order: tools, ``system.stable``, ``system.environment``, ``messages``, then
        ``reminder`` (a tagged supplementary message, sent last and never stored) if any.

        An empty ``tools`` sends no tool definitions. If the model requests tools, a single
        ToolCallsEvent is yielded after the last text event, when the stream completes.
        If the server reports token usage, one UsageEvent is yielded when the stream
        completes, before the ToolCallsEvent.
        Raises a ProviderError subclass on failure. Cancelling the consuming task
        closes the connection.
        """
