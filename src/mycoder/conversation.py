"""One in-memory conversation: history, system prompt and turn orchestration."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Protocol

from mycoder.prompts import SYSTEM_PROMPT
from mycoder.providers.base import ChatMessage, Provider, TextDelta
from mycoder.providers.errors import ProviderError

log = logging.getLogger("mycoder.conversation")


class TurnView(Protocol):
    def started(self) -> None: ...
    def text(self, delta: str) -> None: ...
    def finished(self, elapsed: float) -> None: ...
    def failed(self, error: ProviderError, elapsed: float) -> None: ...


class Conversation:
    def __init__(
        self,
        provider: Provider,
        *,
        system_prompt: str = SYSTEM_PROMPT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.system_prompt = system_prompt
        self.history: list[ChatMessage] = []
        self._clock = clock

    async def run_turn(self, user_text: str, view: TurnView) -> None:
        """Run one turn. Success appends the user/assistant pair to history; failure
        leaves history untouched. Cancellation (app exit) propagates unchanged."""
        cfg = self.provider.config
        messages = [*self.history, ChatMessage("user", user_text)]
        log.info("request start provider=%s model=%s thinking=%s turns=%d",
                 cfg.name, cfg.model, cfg.thinking, len(self.history) // 2)

        reply: list[str] = []
        view.started()
        t0 = self._clock()
        try:
            async for event in self.provider.stream_chat(
                self.system_prompt, messages, thinking=cfg.thinking
            ):
                if isinstance(event, TextDelta):
                    reply.append(event.text)
                    view.text(event.text)
                # ThinkingDelta: recognised and dropped (never shown, never stored)
        except ProviderError as e:
            elapsed = self._clock() - t0
            log.warning("request failed after %.1fs: %s (status=%s)", elapsed, e, e.status)
            view.failed(e, elapsed)
            return

        elapsed = self._clock() - t0
        self.history.append(ChatMessage("user", user_text))
        self.history.append(ChatMessage("assistant", "".join(reply)))
        log.info("request done in %.1fs", elapsed)
        view.finished(elapsed)
