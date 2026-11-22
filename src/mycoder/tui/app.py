"""The mycoder full-screen application."""

from __future__ import annotations

import logging
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static

from mycoder import __version__
from mycoder.agent import Agent
from mycoder.config import AppConfig, ProviderConfig
from mycoder.prompts import build_system_prompt
from mycoder.providers.registry import create_provider
from mycoder.tools import ToolContext, default_registry
from mycoder.tui.select_provider import ProviderSelectScreen
from mycoder.tui.widgets import (
    AssistantMessage,
    Banner,
    PromptInput,
    ReadyLine,
    StatusBar,
    UserMessage,
)

log = logging.getLogger("mycoder.tui")

EXIT_COMMAND = "/exit"


class MyCoderApp(App[None]):
    CSS_PATH = "app.tcss"
    TITLE = "mycoder"
    BINDINGS = [Binding("ctrl+c", "quit", "退出", priority=True, show=False)]
    ENABLE_COMMAND_PALETTE = False

    def __init__(
        self,
        config: AppConfig,
        *,
        client_factory: Callable[[], Any] = httpx.AsyncClient,
        cwd: Path | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self._client_factory = client_factory
        self._client: Any = None
        self.cwd = cwd or Path.cwd()
        self.provider_config: ProviderConfig | None = None
        self.agent: Agent | None = None
        self.busy = False

    # ---- layout ----

    def compose(self):
        with VerticalScroll(id="chat"):
            yield Banner(__version__, self.cwd)
            yield ReadyLine()
        with Horizontal(id="prompt-row"):
            yield Static("❯", id="caret")
            yield PromptInput(id="prompt")
        yield StatusBar()

    @property
    def chat(self) -> VerticalScroll:
        return self.query_one("#chat", VerticalScroll)

    @property
    def prompt(self) -> PromptInput:
        return self.query_one("#prompt", PromptInput)

    # ---- provider activation ----

    def on_mount(self) -> None:
        providers = self.config.providers
        if len(providers) == 1:
            self._activate(providers[0])
        else:
            self.push_screen(ProviderSelectScreen(providers), callback=self._activate)

    def _activate(self, cfg: ProviderConfig | None) -> None:
        if cfg is None:
            return
        self._client = self._client_factory()
        provider = create_provider(cfg, self._client)
        self.provider_config = cfg
        self.agent = Agent(
            provider, default_registry(), ToolContext(self.cwd),
            system_prompt=build_system_prompt(self.cwd, platform.system()),
        )
        self.query_one(StatusBar).set_provider(cfg.name, cfg.model)
        self.prompt.focus()
        log.info("provider active: %s (%s, %s)", cfg.name, cfg.protocol, cfg.model)

    async def on_unmount(self) -> None:
        if self._client is not None and hasattr(self._client, "aclose"):
            await self._client.aclose()

    # ---- turns ----

    def on_prompt_input_submitted(self, message: PromptInput.Submitted) -> None:
        message.stop()
        text = message.text
        if self.busy or self.agent is None:
            self.prompt.text = text  # the box cleared itself; give the text back
            self.prompt.move_cursor(self.prompt.document.end)
            return
        if text.strip() == EXIT_COMMAND:
            self.exit()
            return

        chat = self.chat
        follow = self._at_bottom()
        view = AssistantMessage(on_change=self._maybe_scroll)
        chat.mount(UserMessage(text))
        mounting = chat.mount(view)
        self.busy = True
        self.run_worker(self._turn(text, view, mounting), exclusive=True, group="turn")
        if follow:
            self.call_after_refresh(chat.scroll_end, animate=False)

    async def _turn(self, text: str, view: AssistantMessage, mounting: Any) -> None:
        try:
            await mounting  # the view mounts tool lines before its timer, so it must exist
            assert self.agent is not None
            await self.agent.run_turn(text, view)
        finally:
            self.busy = False

    def _at_bottom(self) -> bool:
        chat = self.chat
        return chat.scroll_y >= chat.max_scroll_y - 1

    def _maybe_scroll(self) -> None:
        # Called before the new content is laid out, so this reflects where the user was.
        if self._at_bottom():
            self.call_after_refresh(self.chat.scroll_end, animate=False)
