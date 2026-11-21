"""Main interactive loop."""

from __future__ import annotations

import asyncio
import logging
import signal

import httpx
from rich.console import Console
from rich.text import Text

from mycoder.commands import CommandContext, Outcome, build_default_registry
from mycoder.config import AppConfig
from mycoder.conversation import Conversation
from mycoder.providers.registry import create_provider
from mycoder.session import Session, SessionStore
from mycoder.ui.input import InputReader
from mycoder.ui.stream_view import StreamView
from mycoder.ui.transcript import print_history, print_welcome

log = logging.getLogger("mycoder.app")


class App:
    def __init__(
        self,
        config: AppConfig,
        session: Session,
        provider_name: str,
        store: SessionStore,
        console: Console,
        notices: list[str],
        *,
        input_reader: InputReader | None = None,
    ) -> None:
        self.config = config
        self.session = session
        self.provider_name = provider_name
        self.store = store
        self.console = console
        self.notices = notices
        self._input_reader = input_reader

    async def run(self) -> int:
        cfg = self.config.get(self.provider_name)
        if cfg is None:  # guarded by cli; defensive
            raise ValueError(f"unknown provider {self.provider_name}")
        registry = build_default_registry()
        reader = self._input_reader or InputReader()

        async with httpx.AsyncClient() as client:
            conversation = Conversation(self.session, create_provider(cfg, client), self.store)
            for notice in self.notices:
                self.console.print(Text(notice, style="yellow"))
            print_welcome(self.console, cfg, conversation.thinking)
            if self.session.messages:
                print_history(self.console, self.session.messages)
            ctx = CommandContext(conversation, self.config, client, self.console)

            while True:
                text = await reader.read()
                if text is None:
                    break
                if registry.is_command(text):
                    if registry.dispatch(ctx, text) is Outcome.EXIT:
                        break
                    continue
                await self._run_turn(conversation, text)
                if conversation.last_save_error:
                    self.console.print(Text(
                        f"会话保存失败：{conversation.last_save_error}", style="yellow"))
                    conversation.last_save_error = None
        log.info("exit")
        return 0

    async def _run_turn(self, conversation: Conversation, text: str) -> None:
        loop = asyncio.get_running_loop()
        task = asyncio.ensure_future(conversation.run_turn(text, StreamView(self.console)))

        def on_sigint(signum: int, frame: object) -> None:
            loop.call_soon_threadsafe(task.cancel)

        previous = signal.getsignal(signal.SIGINT)
        signal.signal(signal.SIGINT, on_sigint)
        try:
            await task
        except asyncio.CancelledError:
            if not task.cancelled():
                raise
        finally:
            signal.signal(signal.SIGINT, previous)
