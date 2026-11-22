"""Dual-path stream collection (spec F4): forward text live, accumulate the whole reply."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

from mycoder.agent.events import AgentEvent, TextChunk
from mycoder.providers.base import (
    StreamEvent,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
    UsageEvent,
)


@dataclass
class Reply:
    """One complete model reply."""

    text: str
    reasoning: str | None  # thinking text: sent back to the API, never shown
    calls: tuple[ToolCall, ...]
    usage: UsageEvent | None


async def collect(stream: AsyncIterator[StreamEvent],
                  emit: Callable[[AgentEvent], None]) -> Reply:
    """Forward each text delta as a TextChunk immediately and accumulate the full reply.

    ProviderError and CancelledError propagate to the caller.
    """
    text: list[str] = []
    thinking: list[str] = []
    calls: tuple[ToolCall, ...] = ()
    usage: UsageEvent | None = None
    async for event in stream:
        if isinstance(event, TextDelta):
            text.append(event.text)
            emit(TextChunk(event.text))
        elif isinstance(event, ThinkingDelta):
            thinking.append(event.text)
        elif isinstance(event, ToolCallsEvent):
            calls += event.calls
        elif isinstance(event, UsageEvent):
            usage = event
    return Reply("".join(text), "".join(thinking) or None, calls, usage)
