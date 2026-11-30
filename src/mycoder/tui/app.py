"""The mycoder full-screen application."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Callable, Coroutine, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Static

from mycoder import __version__, coordinator
from mycoder.agent import Agent, Mode, Turn, UsageReport
from mycoder.agent.events import IterationStarted, PromptBlocked, PromptChecking, TurnEnded
from mycoder.command import PLAN_NOTICE, Registry, build_registry, dispatch, sync_skill_commands
from mycoder.config import AppConfig, ProviderConfig
from mycoder.context.compact import Trigger
from mycoder.context.session import SessionRuntime, sessions_root
from mycoder.context.workspace import Workspace, WorkspaceCache
from mycoder.conversation import Conversation
from mycoder.hook import EXIT_WAIT, Event, HookEngine, HookRule
from mycoder.memory import Level, MemoryManager
from mycoder.permission import PermissionEngine
from mycoder.prompt import build_system_prompt, gather_environment
from mycoder.providers.base import ChatMessage, Provider, SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.session import (
    ARCHIVE_NAME,
    SessionInfo,
    SessionWriter,
    gap_messages,
    list_sessions,
    load_session,
)
from mycoder.skills import INLINE_TRIGGER, Catalog, ExecMode, Skill, catalog_section
from mycoder.subagent import INHERIT, AgentCatalog
from mycoder.tools import Tool, ToolContext, default_registry
from mycoder.tui.complete import CompletionMenu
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

COMPACT_COMMAND = "/compact"
BYPASS_WARNING = "：除黑名单和项目目录限制外，不再询问"
NO_SESSIONS = "没有可恢复的历史会话"
RESUMED = "已恢复会话 {id}，共 {n} 条消息"
RESUME_FAILED = "恢复失败：{reason}"
SKILL_GONE = "Skill {name} 已不存在"
MOVED_TO_BACKGROUND = "已把 {n} 个前台子 Agent 转入后台，完成后会通知主 Agent"
WORKTREE_RESTORED = ("已恢复上次的 Worktree 会话 {name}，工作目录：{path}"
                     "（/worktree exit 回到项目目录）")
TEAM_MAIL_NOTICE = "⚑ 收到 {n} 条队员消息（{who}）"
COORDINATOR_NOTICE = "Coordinator 模式已开启：主 Agent 只负责派人、决策和合并，不能写文件"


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
        commands: Registry | None = None,
        instruction_files: Sequence[Path] = (),
        skills: Catalog | None = None,
        hooks: HookEngine | None = None,
        agents: AgentCatalog | None = None,
        worktrees: Any = None,
        coordinator: bool = False,
        config_path: Path | None = None,
        team_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self._client_factory = client_factory
        self._client: Any = None
        self.cwd = cwd or Path.cwd()
        self.provider_config: ProviderConfig | None = None
        self.agent: Agent | None = None
        self.turn: Turn | None = None  # the running turn, if any
        # ch15 F44: the production engine may also use the system temp directories.
        self.permissions = permissions or PermissionEngine.load(self.cwd).allow_temp_dirs()
        self.mode = self.permissions.start_mode
        self._extra_tools = tuple(extra_tools)  # e.g. MCP tools (ch07)
        self._notices = tuple(notices)
        self.instructions = instructions  # MYCODER.md layers (ch09 F8)
        self.memory = memory  # automatic notes (ch09 F29)
        self._persist = persist_sessions  # write conversation.jsonl (ch09 F10)
        self.writer: SessionWriter | None = None
        self.commands = commands if commands is not None else build_registry()  # ch10
        self.instruction_files = tuple(instruction_files)  # shown by /memory
        self.skill_catalog = skills  # ch11; its commands are already in ``commands``
        self.hooks = hooks  # ch12: lifecycle hooks (None or empty: nothing changes)
        # ch13: Agent roles; None = no sub-agent tools (the pre-ch13 tool set).
        self.agent_catalog = agents
        self.tasks: Any = None  # mycoder.task.TaskManager, created with the agent
        self._closing = False
        # ch14: Worktrees (None outside a git repository root) and per-directory context.
        self.worktree_manager = worktrees
        self._worktree_control: Any = None
        self.workspaces: WorkspaceCache | None = None
        self.workspace_dir = self.cwd  # where the main agent works now
        self._sweep: asyncio.Task[None] | None = None
        # ch15: teams (created with the sub-agent tools), Coordinator mode, lead mail.
        self.coordinator = coordinator
        self.config_path = config_path
        self._team_dir = team_dir
        self.team_manager: Any = None
        self._lead_mail: asyncio.Task[None] | None = None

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
        yield CompletionMenu(self.commands, id="completion")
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

    @property
    def completion(self) -> CompletionMenu:
        return self.query_one("#completion", CompletionMenu)

    # ---- provider activation ----

    def on_mount(self) -> None:
        self.prompt.completion = self.completion
        if self.coordinator:
            self.status.set_badge(coordinator.BADGE)
            self.chat.mount(ModeNotice(COORDINATOR_NOTICE))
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
        self.workspaces = WorkspaceCache(version=__version__, model=lambda: cfg.model,
                                         memory=self.memory is not None)
        self.workspaces.put(Workspace(self.cwd, env.render(), self.instructions,
                                      self.instruction_files, self.memory))
        registry = default_registry()
        for tool in self._extra_tools:
            try:
                registry.register(tool)
            except ValueError:
                log.warning("tool %s already registered, skipped", tool.name)
        if self.agent_catalog is not None:  # before the Agent: load_skill stays last
            self._register_subagent_tools(registry)
        runtime = SessionRuntime(self.cwd)  # one per session (ch08 F1 / F9)
        log.info("session: %s (context window %d)", runtime.session_id, cfg.window)
        memory_text = self.memory.render_index() if self.memory is not None else ""
        catalog = self.skill_catalog
        skills_text = catalog_section(catalog.skills()) if catalog is not None else ""
        stable = build_system_prompt(instructions=self.instructions, memory=memory_text,
                                     skills=skills_text)
        self.agent = Agent(
            provider, registry, ToolContext(self.cwd),
            system=SystemPrompt(stable, env.render()),
            permissions=self.permissions, runtime=runtime,
            conversation=self._new_conversation(runtime, cfg.model),
            memory=self.memory, instructions=self.instructions,
            catalog=catalog, skills_text=skills_text, hooks=self.hooks,
        )
        if catalog is not None:  # hot updates check whitelists against these (ch11 F16)
            catalog.set_known_tools(self.agent.registry.names())
        self._setup_lead(cfg)
        self.agent.session_event(Event.SESSION_START, self.mode)  # ch12 F9
        self._start_worktrees()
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

    # ---- sub-agents (ch13) ----

    def _register_subagent_tools(self, registry: Any) -> None:
        from mycoder.agent.agent_tool import AgentTool
        from mycoder.task import TaskManager, task_tools
        from mycoder.task.names import AgentNameRegistry
        from mycoder.team import TeamManager, team_admin_tools, team_task_tools

        assert self.agent_catalog is not None
        names = AgentNameRegistry()
        self.tasks = TaskManager(on_done=self._on_task_done,
                                 on_approval=self._on_task_approval, names=names)
        from mycoder.team import manager as team_manager

        teams = TeamManager(self._team_dir or team_manager.default_teams_dir(), self.cwd,
                            worktrees=self.worktree_manager, tasks=self.tasks, names=names,
                            config_path=self.config_path,
                            fork_teammate=self.config.fork_teammate)
        teams.catalog = self.agent_catalog
        teams.resolve_provider = self._provider_for_model
        teams.environment_for = self._environment_for
        self.team_manager = teams
        for warning in teams.warnings:
            self.chat.mount(ModeNotice(f"⚠ {warning}"))
        registry.register(AgentTool(self.agent_catalog, self.tasks,
                                    background_enabled=self.config.subagent_background,
                                    resolve_provider=self._provider_for_model,
                                    worktrees=self.worktree_manager,
                                    environment_for=self._environment_for, teams=teams))
        for tool in [*task_tools(self.tasks, teams), *team_admin_tools(teams),
                     *team_task_tools(teams)]:
            registry.register(tool)

    # ---- teams (ch15) ----

    LEAD_MAIL_INTERVAL = 1.0  # F32: seconds between two looks at the lead's mailboxes

    def _setup_lead(self, cfg: ProviderConfig) -> None:
        """The main agent as a lead: team tool visibility, Coordinator mode, lead mail."""
        agent = self.agent
        assert agent is not None
        if self.team_manager is not None or self.coordinator:
            agent.tool_filter = self._lead_tool_filter
        if self.coordinator:  # F37: fixed for the whole run
            agent.extra_prompt = coordinator.system_prompt_suffix()
            agent._rebuild_stable()
            log.info("coordinator mode on")
        teams = self.team_manager
        if teams is None:
            return
        teams.lead = agent
        teams.provider_name = cfg.name
        if self._lead_mail is None:
            self._lead_mail = asyncio.create_task(self._lead_mail_loop())

    def _lead_tool_filter(self, name: str) -> bool:
        from mycoder.tools.filter import TEAM_TASK_TOOLS

        if name in TEAM_TASK_TOOLS and (self.team_manager is None
                                        or not self.team_manager.has_teams()):
            return False
        return not self.coordinator or coordinator.allowed(name)

    async def _lead_mail_loop(self) -> None:
        teams = self.team_manager
        try:
            await teams.refresh_liveness()
        except Exception as e:
            log.warning("team liveness check failed: %s", type(e).__name__)
        while True:
            await asyncio.sleep(self.LEAD_MAIL_INTERVAL)
            try:
                items = await teams.poll_lead_mail()
                if items and not self._closing:
                    self.deliver_team_mail(items)
            except Exception as e:  # N6: never take the app down
                log.warning("lead mail poll failed: %s", type(e).__name__)

    def deliver_team_mail(self, items: Sequence[Any]) -> None:
        """F32: the next request carries a <team-update>; an idle lead starts a turn."""
        from mycoder.team import TEAM_UPDATE_PROMPT, team_update

        agent = self.agent
        if agent is None:
            return
        agent.runtime.notifications.append(team_update(items))
        who = "、".join(dict.fromkeys(m.from_ for _, m in items))
        self._notice(TEAM_MAIL_NOTICE.format(n=len(items), who=who))
        log.info("lead mail: %d message(s)", len(items))
        if not self.busy:
            self._start_turn(TEAM_UPDATE_PROMPT, TEAM_UPDATE_PROMPT)

    def teams(self) -> Any:
        return self.team_manager

    def _on_task_done(self, task: Any) -> None:
        """F18: the notification goes to the next request; the user gets a notice."""
        from mycoder.task import build_task_notification, done_notice

        if self._closing or self.agent is None:
            return
        if getattr(task, "team", ""):  # ch15 F33: teammates report through the mailbox
            return
        self.agent.runtime.notifications.append(build_task_notification(task))
        self._notice(done_notice(task))

    def _on_task_approval(self, request: Any, task: Any) -> None:
        """F13: a background sub-agent needs a decision: a prompt of its own in the chat."""
        if self._closing:
            if not request.future.done():
                from mycoder.permission import Choice

                request.future.set_result(Choice.DENY)
            return
        follow = self._at_bottom()
        prompt = ApprovalPrompt(request)
        self.chat.mount(prompt)
        prompt.focus()
        if follow:
            self.call_after_refresh(self.chat.scroll_end, animate=False)

    def move_foreground_to_background(self) -> int:
        """Esc while foreground sub-agents run (F16-3): detach them all."""
        agent = self.agent
        if agent is None or not agent.foreground or not self.config.subagent_background:
            return 0
        foreground = list(agent.foreground)
        for fg in foreground:
            fg.detach.set()
        self._notice(MOVED_TO_BACKGROUND.format(n=len(foreground)))
        log.info("esc: %d foreground sub-agent(s) moved to background", len(foreground))
        return len(foreground)

    # ---- Worktrees (ch14) ----

    SWEEP_INTERVAL = 3600.0  # F32: at start-up, then every hour...
    SWEEP_AGE = timedelta(hours=24)  # ...removing sub-agent Worktrees older than this

    def _environment_for(self, path: Path) -> str:
        assert self.workspaces is not None
        return self.workspaces.get(path).environment

    def _start_worktrees(self) -> None:
        manager = self.worktree_manager
        if manager is None:
            return
        session = manager.current_session
        if session is not None:  # F30: back where the last run left off
            self.use_workspace(Path(session.worktree_path))
            self._notice(WORKTREE_RESTORED.format(name=session.worktree_name,
                                                  path=session.worktree_path))
        if self._sweep is None:
            self._sweep = asyncio.create_task(self._sweep_loop())

    async def _sweep_loop(self) -> None:
        manager = self.worktree_manager
        while True:
            try:
                await manager.sweep_stale(datetime.now() - self.SWEEP_AGE)
            except Exception as e:  # never let the sweep take the app down
                log.warning("worktree sweep failed: %s", type(e).__name__)
            await asyncio.sleep(self.SWEEP_INTERVAL)

    def use_workspace(self, path: Path) -> None:
        """Point the main agent at ``path`` (F15/F20): tools, sandbox and the system
        prompt all follow; the context comes from the per-directory cache."""
        agent, cache = self.agent, self.workspaces
        if agent is None or cache is None:
            return
        ws = cache.get(path)
        home = ws.cwd == cache.get(self.cwd).cwd
        permissions = self.permissions if home else self.permissions.scoped(ws.cwd)
        agent.switch_workspace(ws.cwd, permissions, ws.environment, ws.instructions,
                               ws.memory)
        self.workspace_dir = self.cwd if home else ws.cwd
        self.memory = ws.memory
        self.instruction_files = ws.instruction_files
        log.info("main agent workspace: %s", "project" if home else "worktree")

    def worktrees(self) -> Any:
        if self.worktree_manager is None:
            return None
        if self._worktree_control is None:
            from mycoder.tui.worktree_control import AppWorktreeControl

            self._worktree_control = AppWorktreeControl(self.worktree_manager, self)
        return self._worktree_control

    def run_async(self, coro: Coroutine[Any, Any, None]) -> None:
        self.run_worker(coro, group="worktree", exit_on_error=False)

    async def on_unmount(self) -> None:
        self._closing = True
        if self._sweep is not None:
            self._sweep.cancel()
        if self._lead_mail is not None:
            self._lead_mail.cancel()
        if self.tasks is not None:
            await self.tasks.shutdown()
        if self.team_manager is not None:
            await self.team_manager.shutdown()
        if self.writer is not None:
            self.writer.close()
        if self._client is not None and hasattr(self._client, "aclose"):
            await self._client.aclose()

    @property
    def has_background(self) -> bool:
        return self.agent is not None and bool(self.agent.memory_tasks)

    async def finish_hooks(self, timeout: float = EXIT_WAIT) -> None:
        """After the app closed (called by the cli): SessionEnd for the current session,
        then up to ``timeout`` s for background hooks (ch12 F9 / F26)."""
        if self.agent is not None:
            await self.agent.end_session()
        if self.hooks is not None:
            await self.hooks.drain(timeout)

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
            # An open completion menu takes Esc first (ch10 F24).
            return self.turn is not None and not self.completion.active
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
        """Esc: move foreground sub-agents to the background (ch13 F16-3); otherwise
        cancel the running turn; nothing when idle."""
        if self.move_foreground_to_background():
            return
        if self.turn is not None:
            self.turn.cancel()

    # ---- input ----

    def on_prompt_input_submitted(self, message: PromptInput.Submitted) -> None:
        message.stop()
        text = message.text
        self.refresh_skills()  # ch11 F20: pick up added / changed / removed Skill files
        if self.agent is None:
            self._give_back(text)
            return
        if dispatch(self.commands, self, text):  # slash commands never reach the model
            return
        if self.busy:
            self._give_back(text)
            return
        self._start_turn(text, text, check_prompt=True)  # ch12: UserPromptSubmit

    def _give_back(self, text: str) -> None:
        # The box cleared itself; give the text back, ahead of anything typed since.
        current = self.prompt.text
        self.prompt.text = f"{text}\n{current}" if current.strip() else text
        self.prompt.move_cursor(self.prompt.document.end)

    def on_text_area_changed(self, event: PromptInput.Changed) -> None:
        if event.text_area is self.prompt:
            if self.prompt.text == "/":  # the menu is about to open
                self.refresh_skills()
            self.completion.sync(self.prompt.text)

    # ---- the command UI (mycoder.command.UI, ch10 F28) ----

    def notice(self, text: str) -> None:
        self._notice(text)

    def is_busy(self) -> bool:
        return self.busy

    def current_mode(self) -> Mode:
        return self.mode

    def set_permission_mode(self, mode: Mode, notice: str | None = None) -> None:
        self._set_mode(mode, notice if notice is not None else mode_notice(mode))

    def send_prompt(self, shown: str, text: str) -> None:
        self._start_turn(text, shown)

    def usage(self) -> tuple[int, int]:
        return self.status.input_tokens, self.status.output_tokens

    def model_name(self) -> str:
        return self.provider_config.model if self.provider_config is not None else ""

    def work_dir(self) -> Path:
        return self.workspace_dir

    def tool_count(self) -> int:
        return len(self.agent.registry.names()) if self.agent is not None else 0

    def memory_files(self) -> list[tuple[str, list[str]]]:
        groups: list[tuple[str, list[str]]] = [
            ("项目指令", [str(p) for p in self.instruction_files if p.is_file()])]
        if self.memory is not None:
            files = self.memory.note_files()
            for level, title in ((Level.PROJECT, "项目笔记"), (Level.USER, "用户笔记")):
                directory = self.memory.stores[level].directory
                groups.append((f"{title}（{directory}）", files[level]))
        return groups

    def memory_count(self) -> int:
        return self.memory.entry_count() if self.memory is not None else 0

    def session_id(self) -> str:
        return self.agent.runtime.session_id if self.agent is not None else ""

    def session_path(self) -> Path:
        assert self.agent is not None
        return self.agent.runtime.session_dir / ARCHIVE_NAME

    def exit_app(self) -> None:
        if self.turn is not None:
            self.turn.cancel()
        self.exit()

    def compact(self) -> None:
        self.run_compact()

    def open_resume(self) -> None:
        self.run_resume()

    def new_session(self) -> str:
        """/clear (ch10 F19): a fresh session; the old archive stays for /resume."""
        agent, cfg = self.agent, self.provider_config
        assert agent is not None and cfg is not None
        agent.session_event(Event.SESSION_END, self.mode)  # the old session (ch12 F9)
        runtime = SessionRuntime(self.cwd)
        agent.switch_session(self._new_conversation(runtime, cfg.model), runtime)
        agent.session_event(Event.SESSION_START, self.mode)
        self._redraw([])
        self.status.reset_usage()
        log.info("session cleared, new session: %s", runtime.session_id)
        return runtime.session_id

    # ---- Skills (ch11) ----

    def run_skill(self, name: str, args: str) -> None:
        """Inline: pin the SOP and send the trigger (F11). Fork: sub-conversation (F12)."""
        agent, catalog = self.agent, self.skill_catalog
        assert agent is not None and catalog is not None
        skill, warning = catalog.fresh(name)  # F20: edits take effect right away
        if warning:
            self._notice(f"⚠ {warning}")
        if skill is None:
            self._notice(SKILL_GONE.format(name=name))
            return
        shown = f"/{name} {args}".strip()
        log.info("skill command: %s (%s, %s)", name, skill.mode.value, skill.tier.value)
        if skill.mode is ExecMode.FORK:
            provider = self._provider_for(skill)
            mode = self.mode
            self._launch(shown, lambda: agent.start_fork(skill, args, mode, provider))
            return
        agent.activate_skill(skill, args)
        self._start_turn(INLINE_TRIGGER.format(name=name), shown)

    def _provider_for(self, skill: Skill) -> Provider | None:
        """F13: ``model`` names a configured provider, or a model of the current one."""
        return self._provider_for_model(skill.model or "")

    def _provider_for_model(self, model: str) -> Provider | None:
        """A configured provider's name, or a model of the current provider; None (keep
        the current provider) for an empty value or ``inherit`` (ch11 F13 / ch13 F4)."""
        if not model or model == INHERIT or self.provider_config is None:
            return None
        cfg = next((p for p in self.config.providers if p.name == model), None)
        if cfg is None:
            cfg = dataclasses.replace(self.provider_config, model=model)
        return create_provider(cfg, self._client)

    def skills(self) -> list[Skill]:
        return self.skill_catalog.skills() if self.skill_catalog is not None else []

    def active_skills(self) -> list[str]:
        return self.agent.runtime.active_skills.names() if self.agent is not None else []

    # ---- hooks (ch12) ----

    def hook_rules(self) -> list[HookRule]:
        return list(self.hooks.rules) if self.hooks is not None else []

    def hook_sources(self) -> list[Path]:
        return list(self.hooks.sources) if self.hooks is not None else []

    def refresh_skills(self) -> None:
        """Rescan the Skill directories when they changed (F20): the catalog in the system
        prompt, the slash commands and a notice follow."""
        catalog = self.skill_catalog
        if catalog is None or not catalog.changed():
            return
        diff, warnings = catalog.reload()
        warnings += sync_skill_commands(self.commands, catalog.skills())
        if self.agent is not None:
            self.agent.set_skill_catalog(catalog_section(catalog.skills()))
        if diff:
            self._notice(diff.describe())
        for warning in warnings:
            self._notice(f"⚠ {warning}")

    # ---- command handlers ----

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
        agent.session_event(Event.SESSION_END, self.mode)  # the old session (ch12 F9)
        runtime = SessionRuntime(self.cwd, info.session_id)
        conversation = self._new_conversation(runtime, cfg.model, loaded.messages)
        if loaded.repaired and self.writer is not None:
            self.writer.compacted(loaded.messages)  # file and memory agree again (F20-2)
        conversation.append_unsaved(gap_messages(loaded.last_ts, time.time()))
        agent.switch_session(conversation, runtime)
        agent.session_event(Event.SESSION_RESUME, self.mode)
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

    def _start_turn(self, agent_text: str, shown_text: str, check_prompt: bool = False) -> None:
        """Show ``shown_text`` as the user message and send ``agent_text`` to the agent.
        ``check_prompt``: a typed message that UserPromptSubmit hooks may stop (ch12)."""
        assert self.agent is not None
        agent = self.agent
        self._launch(shown_text, lambda: agent.start_turn(agent_text, self.mode,
                                                          check_prompt=check_prompt))

    def _launch(self, shown_text: str | None, start: Callable[[], Turn]) -> None:
        """Show ``shown_text`` (if any) as the user message and render the turn ``start``
        returns."""
        chat = self.chat
        follow = self._at_bottom()
        view = AssistantMessage(on_change=self._maybe_scroll)
        user = UserMessage(shown_text) if shown_text is not None else None
        if user is not None:
            chat.mount(user)
        mounting = chat.mount(view)
        # Set synchronously so a second Enter in the same tick is rejected.
        self.turn = start()
        self.run_worker(self._consume(self.turn, view, mounting, user), exclusive=True,
                        group="turn")
        if follow:
            self.call_after_refresh(chat.scroll_end, animate=False)

    def _withdraw(self, view: AssistantMessage, user: UserMessage | None,
                  blocked: str | None) -> None:
        """ch12 F29: the message was stopped (or the check cancelled) before it was sent:
        take it off the chat and give it back to the input box."""
        view.remove()
        if user is not None:
            user.remove()
            self._give_back(user.text)
        if blocked:
            self._notice(blocked)

    async def _consume(self, turn: Turn, view: AssistantMessage, mounting: Any,
                       user: UserMessage | None = None) -> None:
        checking = False  # UserPromptSubmit hooks are deciding; nothing was sent yet
        blocked: str | None = None
        try:
            await mounting  # the view mounts tool lines before its timer, so it must exist
            view.started()
            async for event in turn.events():
                if isinstance(event, PromptChecking):
                    checking = True
                    continue
                if isinstance(event, PromptBlocked):
                    blocked = event.message
                    continue
                if isinstance(event, IterationStarted):
                    checking = False
                if isinstance(event, TurnEnded) and (checking or blocked is not None):
                    self._withdraw(view, user, blocked)
                    continue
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
