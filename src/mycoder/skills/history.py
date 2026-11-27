"""How much of the main history a fork sub-conversation starts with (ch11 F12)."""

from __future__ import annotations

from collections.abc import Sequence

from mycoder.providers.base import ChatMessage
from mycoder.skills.model import ForkContext

RECENT_TURNS = 3  # ``recent``: the last 3 turns, each starting at a user message


def fork_history(history: Sequence[ChatMessage], context: ForkContext) -> list[ChatMessage]:
    if context is ForkContext.NONE:
        return []
    if context is ForkContext.FULL:
        return list(history)
    starts = [i for i, m in enumerate(history) if m.role == "user"]
    if not starts:
        return []
    return list(history[starts[-RECENT_TURNS] if len(starts) >= RECENT_TURNS else starts[0]:])
