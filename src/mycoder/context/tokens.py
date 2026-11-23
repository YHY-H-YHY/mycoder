"""Token estimate: the server's last count as an anchor plus characters / 3.5 (ch08 F3)."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence

from mycoder.context.limits import CHARS_PER_TOKEN
from mycoder.providers.base import ChatMessage, SystemPrompt, ToolSpec


def tokens_of(text: str) -> int:
    return chars_to_tokens(len(text))


def chars_to_tokens(chars: int) -> int:
    return math.ceil(max(0, chars) / CHARS_PER_TOKEN)


def message_chars(m: ChatMessage) -> int:
    """Everything of a message that goes on the wire: text, thinking and tool calls."""
    n = len(m.content) + len(m.reasoning or "")
    for call in m.tool_calls:
        n += len(call.id) + len(call.name) + len(call.arguments)
    return n


def tool_chars(tools: Sequence[ToolSpec]) -> int:
    return sum(len(t.name) + len(t.description)
               + len(json.dumps(t.parameters, ensure_ascii=False)) for t in tools)


def request_chars(system: SystemPrompt, tools: Sequence[ToolSpec],
                  messages: Sequence[ChatMessage]) -> int:
    return (len(system.stable) + len(system.environment) + tool_chars(tools)
            + sum(message_chars(m) for m in messages))


class TokenEstimator:
    """``anchor`` records the server's input-token count of a request and that request's
    size in characters; later requests add only their extra characters, converted."""

    def __init__(self) -> None:
        self._tokens: int | None = None
        self._chars = 0

    @property
    def has_anchor(self) -> bool:
        return self._tokens is not None

    def anchor(self, input_tokens: int, request_chars: int) -> None:
        if input_tokens > 0:  # a server that reports 0 gives no information
            self._tokens = input_tokens
            self._chars = request_chars

    def reset(self) -> None:
        self._tokens = None
        self._chars = 0

    def tokens_per_char(self) -> float | None:
        """The server-measured ratio at the anchor, or None without one."""
        if self._tokens is None or self._chars <= 0:
            return None
        return self._tokens / self._chars

    def estimate(self, request_chars: int) -> int:
        if self._tokens is None:
            return chars_to_tokens(request_chars)
        return self._tokens + chars_to_tokens(request_chars - self._chars)
