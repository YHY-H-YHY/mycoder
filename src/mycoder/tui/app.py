"""The mycoder full-screen application."""

from __future__ import annotations

import logging
import time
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
from mycoder.context.compact import Trigger
from mycoder.context.session import SessionRuntime, sessions_root
from mycoder.conversation import Conversation
from mycoder.memory import MemoryManager
from mycoder.permission import PermissionEngine
from mycoder.prompt import EXECUTE_DIRECTIVE, build_system_prompt, gather_environment
from mycoder.providers.base import ChatMessage, SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.session import (
    ARCHIVE_NAME,
    SessionInfo,
    SessionWriter,
    gap_messages,
    list_sessions,
    load_session,
)
from mycoder.tools import Tool, ToolContext, default_registry
from mycoder.tui.commands import NO_ARGS, UNKNOWN_COMMAND, help_text, parse_command
from mycoder.tui.resume import ResumeScreen, render_history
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
NO_SESSIONS = "没有可恢复的历史会话"
RESUMED = "已恢复会话 {id}，共 {n} 条消息"
RESUME_FAILED = "恢复失败：{reason}"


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
        instructions: str = "",
        memory: MemoryManager | None = None,
        persist_sessions: bool = False,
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
        self.instructions = instructions  # MYCODER.md layers (ch09 F8)
        self.memory = memory  # automatic notes (ch09 F29)
        self._persist = persist_sessions  # write conversation.jsonl (ch09 F10)
        self.writer: SessionWriter | None = None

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
        memory_text = self.memory.render_index() if self.memory is not None else ""
        stable = build_system_prompt(instructions=self.instructions, memory=memory_text)
        self.agent = Agent(
            provider, registry, ToolContext(self.cwd),
            system=SystemPrompt(stable, env.render()),
            permissions=self.permissions, runtime=runtime,
            conversation=self._new_conversation(runtime, cfg.model),
            memory=self.memory, instructions=self.instructions,
        )
        self.status.set_model(cfg.model)
        self.prompt.focus()
        log.info("provider active: %s (%s, %s)", cfg.name, cfg.protocol, cfg.model)

    def _new_conversation(self, runtime: SessionRuntime, model: str,
                          history: Sequence[ChatMessage] = ()) -> Conversation:
        """A conversation archived to the session's conversation.jsonl (when enabled)."""
        if self.writer is not None:
            self.writer.close()
            self.writer = None
        if not self._persist:
            return Conversation(history)
        self.writer = SessionWriter(runtime.session_dir / ARCHIVE_NAME, model)
        return Conversation(history, on_commit=self.writer.append,
                            on_replace=self.writer.compacted)

    async def on_unmount(self) -> None:
        if self.writer is not None:
            self.writer.close()
        if self._client is not None and hasattr(self._client, "aclose"):
            await self._client.aclose()

    @property
    def has_background(self) -> bool:
        return self.agent is not None and bool(self.agent.memory_tasks)

    async def wait_background(self, timeout: float) -> None:
        """On exit: let running memory updates finish (ch09)."""
        if self.agent is not None:
            await self.agent.wait_memory(timeout)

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
            parsed = parse_command(text) if self.busy else None
            if parsed is not None and parsed.command is not None and not parsed.args \
                    and parsed.command.busy_message:
                self._notice(parsed.command.busy_message)  # e.g. /resume (ch09 F16)
                return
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

    def run_resume(self) -> None:
        """/resume: list the earlier sessions of this project (ch09 F16/F17)."""
        assert self.agent is not None
        sessions = list_sessions(sessions_root(self.cwd), exclude=self.agent.runtime.session_id)
        if not sessions:
            self._notice(NO_SESSIONS)
            return
        self.push_screen(ResumeScreen(sessions), callback=self._on_resume_chosen)

    def _on_resume_chosen(self, info: SessionInfo | None) -> None:
        if info is not None:
            self.resume_session(info)
        self.prompt.focus()

    def resume_session(self, info: SessionInfo) -> None:
        """Continue ``info``'s session: load and repair its history, archive to its file,
        redraw the chat and compact right away when the history is over the threshold
        (ch09 F20-F22). A failed load leaves the current session as it was."""
        agent, cfg = self.agent, self.provider_config
        assert agent is not None and cfg is not None
        if self.busy:
            return
        try:
            loaded = load_session(info.directory)
        except OSError as e:
            log.warning("resume failed: %s (%s)", info.session_id, type(e).__name__)
            self._notice(RESUME_FAILED.format(reason=f"无法读取会话存档（{type(e).__name__}）"))
            return
        runtime = SessionRuntime(self.cwd, info.session_id)
        conversation = self._new_conversation(runtime, cfg.model, loaded.messages)
        if loaded.repaired and self.writer is not None:
            self.writer.compacted(loaded.messages)  # file and memory agree again (F20-2)
        conversation.append_unsaved(gap_messages(loaded.last_ts, time.time()))
        agent.switch_session(conversation, runtime)
        self._redraw(loaded.messages)
        self._notice(RESUMED.format(id=info.session_id, n=len(loaded.messages)))
        log.info("session resumed: %s (%d messages)", info.session_id, len(loaded.messages))
        if agent.needs_compaction(self.mode):
            mode = self.mode
            self._launch(None, lambda: agent.start_compact(mode, Trigger.AUTO))

    def _redraw(self, messages: Sequence[ChatMessage]) -> None:
        """Clear the chat (keeping the banner) and draw the resumed history."""
        assert self.agent is not None
        chat = self.chat
        for child in list(chat.children):
            if not isinstance(child, (Banner, ReadyLine)):
                child.remove()
        chat.mount_all(render_history(messages, self.agent.registry))
        self.call_after_refresh(chat.scroll_end, animate=False)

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

    def _launch(self, shown_text: str | None, start: Callable[[], Turn]) -> None:
        """Show ``shown_text`` (if any) as the user message and render the turn ``start``
        returns."""
        chat = self.chat
        follow = self._at_bottom()
        view = AssistantMessage(on_change=self._maybe_scroll)
        if shown_text is not None:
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
