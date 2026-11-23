"""The mycoder full-screen application."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static

from mycoder import __version__
from mycoder.agent import Agent, Mode, Turn, UsageReport
from mycoder.config import AppConfig, ProviderConfig
from mycoder.context.session import SessionRuntime
from mycoder.permission import PermissionEngine
from mycoder.prompt import EXECUTE_DIRECTIVE, build_system_prompt, gather_environment
from mycoder.providers.base import SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.tools import Tool, ToolContext, default_registry
from mycoder.tui.commands import NO_ARGS, UNKNOWN_COMMAND, help_text, parse_command
from mycoder.tui.select_provider import ProviderSelectScreen
from mycoder.tui.widgets import (
    ApprovalPrompt,
    AssistantMessage,
    Banner,
    ModeNotice,
    PromptInput,
    ReadyLine,
    StatusBar,
    UserMessage,
)

log = logging.getLogger("mycoder.tui")

DO_COMMAND = "/do"
COMPACT_COMMAND = "/compact"
PLAN_NOTICE = "已进入计划模式：只开放只读工具，输入 /do 开始执行"
DO_NOTICE = "已切回 default 模式"
BYPASS_WARNING = "：除黑名单和项目目录限制外，不再询问"


def mode_notice(mode: Mode) -> str:
    if mode is Mode.PLAN:
        return PLAN_NOTICE
    text = f"已切换到 {mode.value} 模式"
    return text + BYPASS_WARNING if mode is Mode.BYPASS else text


class MyCoderApp(App[None]):
    CSS_PATH = "app.tcss"
    TITLE = "mycoder"
    BINDINGS = [
        Binding("ctrl+c", "interrupt", "取消/退出", priority=True, show=False),
        Binding("escape", "cancel_turn", "取消", priority=True, show=False),
        Binding("shift+tab", "cycle_mode", "切换模式", priority=True, show=False),
    ]
    ENABLE_COMMAND_PALETTE = False

    def __init__(
        self,
        config: AppConfig,
        *,
        client_factory: Callable[[], Any] = httpx.AsyncClient,
        cwd: Path | None = None,
        permissions: PermissionEngine | None = None,
        extra_tools: Sequence[Tool] = (),
        notices: Sequence[str] = (),
    ) -> None:
        super().__init__()
        self.config = config
        self._client_factory = client_factory
        self._client: Any = None
        self.cwd = cwd or Path.cwd()
        self.provider_config: ProviderConfig | None = None
        self.agent: Agent | None = None
        self.turn: Turn | None = None  # the running turn, if any
        self.permissions = permissions or PermissionEngine.load(self.cwd)
        self.mode = self.permissions.start_mode
        self._extra_tools = tuple(extra_tools)  # e.g. MCP tools (ch07)
        self._notices = tuple(notices)

    @property
    def busy(self) -> bool:
        return self.turn is not None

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

    @property
    def status(self) -> StatusBar:
        return self.query_one(StatusBar)

    # ---- provider activation ----

    def on_mount(self) -> None:
        self.status.set_mode(self.mode)
        for warning in self.permissions.warnings:
            self.chat.mount(ModeNotice(f"⚠ {warning}"))
        for notice in self._notices:
            self.chat.mount(ModeNotice(notice))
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
        # Gathered once per session: the environment section never changes afterwards, so
        # it and the whole history after it keep hitting the prompt cache (ch05 F2).
        env = gather_environment(self.cwd, __version__, cfg.model)
        log.info("environment gathered: git=%s", env.git is not None)
        registry = default_registry()
        for tool in self._extra_tools:
            try:
                registry.register(tool)
            except ValueError:
                log.warning("tool %s already registered, skipped", tool.name)
        runtime = SessionRuntime(self.cwd)  # one per session (ch08 F1 / F9)
        log.info("session: %s (context window %d)", runtime.session_id, cfg.window)
        self.agent = Agent(
            provider, registry, ToolContext(self.cwd),
            system=SystemPrompt(build_system_prompt(), env.render()),
            permissions=self.permissions, runtime=runtime,
        )
        self.status.set_model(cfg.model)
        self.prompt.focus()
        log.info("provider active: %s (%s, %s)", cfg.name, cfg.protocol, cfg.model)

    async def on_unmount(self) -> None:
        if self._client is not None and hasattr(self._client, "aclose"):
            await self._client.aclose()

    # ---- keys ----

    def action_interrupt(self) -> None:
        """Ctrl+C: cancel the running turn, or quit when idle."""
        if self.turn is not None:
            self.turn.cancel()
        else:
            self.exit()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # When idle, Esc falls through (e.g. to the provider select screen).
        if action == "cancel_turn":
            return self.turn is not None
        if action == "cycle_mode":
            # Still consumed while busy (a no-op), so Shift+Tab never falls through to
            # focus switching and pulls focus off a pending approval prompt.
            return self.agent is not None
        return True

    def action_cycle_mode(self) -> None:
        """Shift+Tab: default -> acceptEdits -> plan -> bypassPermissions -> default."""
        if self.agent is None or self.busy:
            return
        mode = self.mode.next()
        self._set_mode(mode, mode_notice(mode))

    def on_approval_prompt_resolved(self, message: ApprovalPrompt.Resolved) -> None:
        message.stop()
        self.prompt.focus()

    def action_cancel_turn(self) -> None:
        """Esc: cancel the running turn; nothing when idle."""
        if self.turn is not None:
            self.turn.cancel()

    # ---- input ----

    def on_prompt_input_submitted(self, message: PromptInput.Submitted) -> None:
        message.stop()
        text = message.text
        if self.busy or self.agent is None:
            self.prompt.text = text  # the box cleared itself; give the text back
            self.prompt.move_cursor(self.prompt.document.end)
            return
        parsed = parse_command(text)
        if parsed is None:
            self._start_turn(text, text)
        elif parsed.command is None:
            self._notice(UNKNOWN_COMMAND.format(name=parsed.name) + "\n" + help_text())
        elif parsed.args and not parsed.command.takes_args:
            self._notice(NO_ARGS.format(name=parsed.name))
        else:
            parsed.command.run(self, parsed.args)

    # ---- command handlers (see tui.commands) ----

    def run_plan(self, task: str) -> None:
        self._set_mode(Mode.PLAN, PLAN_NOTICE)
        if task:
            self._start_turn(task, task)

    def run_do(self) -> None:
        self._set_mode(Mode.DEFAULT, DO_NOTICE)
        self._start_turn(EXECUTE_DIRECTIVE, DO_COMMAND)

    def run_compact(self) -> None:
        assert self.agent is not None
        agent = self.agent
        self._launch(COMPACT_COMMAND, lambda: agent.start_compact(self.mode))

    def _notice(self, text: str) -> None:
        follow = self._at_bottom()
        self.chat.mount(ModeNotice(text))
        if follow:
            self.call_after_refresh(self.chat.scroll_end, animate=False)

    def _set_mode(self, mode: Mode, notice: str) -> None:
        self.mode = mode
        self.status.set_mode(mode)
        self._notice(notice)
        log.info("mode: %s", mode.value)

    # ---- turns ----

    def _start_turn(self, agent_text: str, shown_text: str) -> None:
        """Show ``shown_text`` as the user message and send ``agent_text`` to the agent."""
        assert self.agent is not None
        agent = self.agent
        self._launch(shown_text, lambda: agent.start_turn(agent_text, self.mode))

    def _launch(self, shown_text: str, start: Callable[[], Turn]) -> None:
        """Show ``shown_text`` as the user message and render the turn ``start`` returns."""
        chat = self.chat
        follow = self._at_bottom()
        view = AssistantMessage(on_change=self._maybe_scroll)
        chat.mount(UserMessage(shown_text))
        mounting = chat.mount(view)
        # Set synchronously so a second Enter in the same tick is rejected.
        self.turn = start()
        self.run_worker(self._consume(self.turn, view, mounting), exclusive=True, group="turn")
        if follow:
            self.call_after_refresh(chat.scroll_end, animate=False)

    async def _consume(self, turn: Turn, view: AssistantMessage, mounting: Any) -> None:
        try:
            await mounting  # the view mounts tool lines before its timer, so it must exist
            view.started()
            async for event in turn.events():
                view.apply(event)
                if isinstance(event, UsageReport):
                    self.status.add_usage(event.input_tokens, event.output_tokens)
        finally:
            if self.turn is turn:
                self.turn = None
            if self.focused is None or isinstance(self.focused, ApprovalPrompt):
                self.prompt.focus()

    def _at_bottom(self) -> bool:
        chat = self.chat
        return chat.scroll_y >= chat.max_scroll_y - 1

    def _maybe_scroll(self) -> None:
        # Called before the new content is laid out, so this reflects where the user was.
        if self._at_bottom():
            self.call_after_refresh(self.chat.scroll_end, animate=False)
