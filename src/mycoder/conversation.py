"""The in-memory conversation history of one run."""

from __future__ import annotations

from collections.abc import Sequence

from mycoder.providers.base import ChatMessage


class Conversation:
    """Messages in wire order: user, assistant (optionally with tool calls), tool results.

    Only complete, well-formed segments are committed, so the history can always be sent
    as-is in the next request.
    """

    def __init__(self) -> None:
        self.history: list[ChatMessage] = []

    def snapshot(self) -> list[ChatMessage]:
        return list(self.history)

    def commit(self, messages: Sequence[ChatMessage]) -> None:
        self.history.extend(messages)

    def replace(self, messages: Sequence[ChatMessage]) -> None:
        """Swap in a compacted history in one step (ch08 N2)."""
        self.history = list(messages)
