"""One conversation: orchestrates turns, history and persistence."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Protocol

from mycoder.providers.base import ChatMessage, Provider, TextDelta, ThinkingDelta
from mycoder.providers.errors import ProviderError
from mycoder.session import Session, SessionMessage, SessionStore, now

log = logging.getLogger("mycoder.conversation")


class TurnView(Protocol):
    def start(self, *, thinking: bool) -> None: ...
    def thinking(self, text: str) -> None: ...
    def thinking_done(self, seconds: float) -> None: ...
    def text(self, text: str) -> None: ...
    def finish(self, *, interrupted: bool) -> None: ...
    def fail(self, error: ProviderError) -> None: ...


class Conversation:
    def __init__(
        self,
        session: Session,
        provider: Provider,
        store: SessionStore,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.session = session
        self.provider = provider
        self.store = store
        self.thinking = provider.config.thinking
        self.last_save_error: str | None = None
        self._clock = clock

    def switch_provider(self, provider: Provider) -> None:
        self.provider = provider
        self.thinking = provider.config.thinking

    def set_thinking(self, on: bool) -> None:
        self.thinking = on

    def reset(self) -> None:
        self.session = self.store.new_session(self.provider.config.name)

    async def run_turn(self, user_text: str, view: TurnView) -> None:
        messages = self.session.to_chat_messages() + [ChatMessage("user", user_text)]
        thinking = self.thinking
        cfg = self.provider.config
        log.info("request start provider=%s model=%s thinking=%s", cfg.name, cfg.model, thinking)

        text_parts: list[str] = []
        thinking_seconds: float | None = None
        view.start(thinking=thinking)
        t0 = self._clock()
        try:
            async for event in self.provider.stream_chat(messages, thinking=thinking):
                if isinstance(event, ThinkingDelta):
                    view.thinking(event.text)
                elif isinstance(event, TextDelta):
                    if thinking and thinking_seconds is None:
                        thinking_seconds = self._clock() - t0
                        view.thinking_done(thinking_seconds)
                    text_parts.append(event.text)
                    view.text(event.text)
            if thinking and thinking_seconds is None:
                thinking_seconds = self._clock() - t0
        except asyncio.CancelledError:
            if text_parts:
                self._commit(user_text, "".join(text_parts), thinking_seconds, interrupted=True)
            log.info("request interrupted (kept=%s)", bool(text_parts))
            view.finish(interrupted=True)
            raise
        except ProviderError as e:
            log.warning("request failed: %s (status=%s)", e, e.status)
            view.fail(e)
            return

        self._commit(user_text, "".join(text_parts), thinking_seconds, interrupted=False)
        log.info("request done in %.2fs", self._clock() - t0)
        view.finish(interrupted=False)

    def _commit(
        self, user_text: str, reply: str, thinking_seconds: float | None, *, interrupted: bool
    ) -> None:
        if thinking_seconds is not None:
            thinking_seconds = round(thinking_seconds, 1)
        self.session.messages.append(SessionMessage("user", user_text))
        self.session.messages.append(
            SessionMessage("assistant", reply, thinking_seconds, interrupted)
        )
        self.session.updated_at = now()
        self.session.provider = self.provider.config.name
        try:
            self.store.save(self.session)
        except OSError as e:
            log.error("failed to save session: %s", e)
            self.last_save_error = str(e)
