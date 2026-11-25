"""The in-memory conversation history of one run."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from mycoder.providers.base import ChatMessage

log = logging.getLogger("mycoder.conversation")

Callback = Callable[[list[ChatMessage]], None]


class Conversation:
    """Messages in wire order: user, assistant (optionally with tool calls), tool results.

    Only complete, well-formed segments are committed, so the history can always be sent
    as-is in the next request.

    ``on_commit`` is called with every committed segment and ``on_replace`` with the whole
    new history after a replacement (ch09 F12/F13: the session archive hooks in here). A
    failing callback is logged and never affects the history. The initial ``history`` (a
    resumed session) does not trigger callbacks.
    """

    def __init__(self, history: Sequence[ChatMessage] = (), *,
                 on_commit: Callback | None = None,
                 on_replace: Callback | None = None) -> None:
        self.history: list[ChatMessage] = list(history)
        self._on_commit = on_commit
        self._on_replace = on_replace

    def snapshot(self) -> list[ChatMessage]:
        return list(self.history)

    def commit(self, messages: Sequence[ChatMessage]) -> None:
        self.history.extend(messages)
        if self._on_commit is not None and messages:
            self._notify(self._on_commit, list(messages))

    def replace(self, messages: Sequence[ChatMessage]) -> None:
        """Swap in a compacted history in one step (ch08 N2)."""
        self.history = list(messages)
        if self._on_replace is not None:
            self._notify(self._on_replace, list(self.history))

    def append_unsaved(self, messages: Sequence[ChatMessage]) -> None:
        """Add messages that only live in memory (e.g. the resume time-gap reminder)."""
        self.history.extend(messages)

    @staticmethod
    def _notify(callback: Callback, messages: list[ChatMessage]) -> None:
        try:
            callback(messages)
        except Exception:
            log.exception("conversation callback failed")
