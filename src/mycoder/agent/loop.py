"""The ReAct loop (spec F1/F2/F6/F7/F10).

A turn runs in a background task: request -> run the requested tools -> feed the results
back -> next request, until the model stops asking for tools or a stop condition hits.
Events go through a queue to ``Turn.events()``; ``Turn.cancel()`` cancels the task.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import logging
import math
import secrets
import time
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

from mycoder.agent import collector
from mycoder.agent.collector import Reply
from mycoder.agent.events import (
    AgentEvent,
    ApprovalRequested,
    CompactFailed,
    CompactFinished,
    CompactSkipped,
    CompactStarted,
    IterationStarted,
    PromptBlocked,
    PromptChecking,
    StopReason,
    ToolFinished,
    TurnEnded,
    TurnFailed,
    UsageReport,
)
from mycoder.agent.executor import execute_batched
from mycoder.agent.subagent import (
    GUARD_BLOCKED,
    MaxTurnsReached,
    SubAgentFailed,
    child_registry,
)
from mycoder.context.compact import CompactError, Trigger, assemble, split_history, summarize
from mycoder.context.limits import RECENT_FILES_MAX
from mycoder.context.offload import OffloadOutcome, offload_results
from mycoder.context.recovery import build_recovery, files_budget
from mycoder.context.session import SessionRuntime
from mycoder.context.tokens import request_chars
from mycoder.conversation import Conversation
from mycoder.hook import TOOL_RESULT_MAX, DispatchResult, Event, HookEngine
from mycoder.memory import MemoryManager, has_memory_signal
from mycoder.permission import Choice, Decision, Mode, PermissionEngine, Source, Verdict
from mycoder.prompt import build_system_prompt, plan_reminder, system_reminder
from mycoder.providers.base import ChatMessage, Provider, SystemPrompt, ToolCall, ToolSpec
from mycoder.providers.errors import ContextTooLongError, InternalError, ProviderError
from mycoder.skills import (
    FORK_FAILED,
    FORK_SUFFIX,
    LOAD_SKILL,
    SYSTEM_TOOLS,
    Catalog,
    LoadSkillTool,
    Skill,
    active_entry,
    active_section,
    fork_history,
    fork_request,
    render_body,
)
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.filter import AGENT_TOOL, apply_agent_tool_filter
from mycoder.tools.registry import PreparedCall, ToolRegistry

log = logging.getLogger("mycoder.agent")

MAX_ITERATIONS = 50  # requests per turn (spec F2-2)
MAX_UNKNOWN_STREAK = 3  # consecutive iterations that asked only for unknown tools (F2-4)

# Written to the history (for the model's next turn) when a turn stops early.
HISTORY_NOTES = {
    StopReason.MAX_ITERATIONS:
        f"（已达迭代上限 {MAX_ITERATIONS} 次，自动停止。用户可以让我继续。）",
    StopReason.UNKNOWN_TOOLS: "（连续多次请求了不存在的工具，自动停止。）",
    StopReason.CANCELLED: "（用户已取消本次任务。）",
    StopReason.ERROR: "（请求出错，本次任务已中断。）",
}
CANCELLED_RESULT = "已取消：用户在工具完成前取消了本次任务"
PLAN_BLOCKED = ("计划模式下不可用：{name} 会产生副作用。请只用只读工具调研并给出计划，"
                "用户输入 /do 后再执行。")
DETAIL_MAX = 500  # characters of a command shown in the approval prompt
FILE_TOOLS = frozenset({"read_file", "write_file", "edit_file"})  # tracked for recovery (F6)
NOTHING_TO_COMPACT = "上下文较短，无需压缩"
MEMORY_EVERY_TURNS = 5  # ch09 F30: a memory update after every 5th completed turn...
MEMORY_BUFFER_TURNS = 5  # ...looking at (at most) the turns since the last update
SKILL_BLOCKED = "当前激活的 Skill 未开放工具 {name}，本次调用未执行。可用工具：{tools}"
NOTIFY_DETAIL_MAX = 200  # characters of an error summary in a Notification payload
SUBAGENT_LABEL = "[来自 SubAgent {label}] "  # prefix of a sub-agent's approval (ch13 F12)
TOOL_HIDDEN = "工具 {name} 当前不可用，本次调用未执行。"  # ch15: hidden by tool_filter
# Why a fork Skill left no result (ch11 F12).
FORK_REASONS = {
    StopReason.COMPLETED: "子对话没有输出",
    StopReason.CANCELLED: "用户已取消",
    StopReason.ERROR: "请求出错",
    StopReason.MAX_ITERATIONS: f"达到迭代上限 {MAX_ITERATIONS} 次",
    StopReason.UNKNOWN_TOOLS: "连续请求了不存在的工具",
}


class Turn:
    """Handle of one running turn."""

    def __init__(self, task: asyncio.Task[None], queue: asyncio.Queue[AgentEvent]) -> None:
        self._task = task
        self._queue = queue

    async def events(self) -> AsyncIterator[AgentEvent]:
        """Events in order, up to and including TurnEnded. If the consumer stops early
        (e.g. the app exits), the background task is cancelled and awaited."""
        try:
            while True:
                if self._queue.empty() and self._task.done():
                    # Cancelled before the task ever ran, so nothing was emitted.
                    yield TurnEnded(StopReason.CANCELLED, 0.0)
                    break
                getter = asyncio.ensure_future(self._queue.get())
                try:
                    await asyncio.wait({getter, self._task},
                                       return_when=asyncio.FIRST_COMPLETED)
                except BaseException:
                    getter.cancel()
                    raise
                if not getter.done():  # the task ended; re-check the queue
                    getter.cancel()  # a cancelled Queue.get never loses an item
                    continue
                event = getter.result()
                yield event
                if isinstance(event, TurnEnded):
                    break
        finally:
            if not self._task.done():
                self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    def cancel(self) -> None:
        """User cancel. Idempotent; a no-op once the turn has ended."""
        if not self._task.done():
            self._task.cancel()

    @property
    def done(self) -> bool:
        return self._task.done()


class Agent:
    def __init__(self, provider: Provider, registry: ToolRegistry, ctx: ToolContext, *,
                 system: SystemPrompt, permissions: PermissionEngine,
                 conversation: Conversation | None = None,
                 runtime: SessionRuntime | None = None,
                 memory: MemoryManager | None = None, instructions: str = "",
                 catalog: Catalog | None = None, skills_text: str = "",
                 hooks: HookEngine | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 max_turns: int = 0, label: str = "", is_fork: bool = False,
                 dont_ask: bool = False,
                 tool_guard: frozenset[str] | None = None,
                 isolation: Any = None,
                 tool_filter: Callable[[str], bool] | None = None,
                 extra_prompt: str = "") -> None:
        self.provider = provider
        self.registry = registry
        self.ctx = ctx
        self.permissions = permissions
        self.system = system  # the same in every mode and request (ch05 F3)
        self.conversation = conversation or Conversation()
        self.runtime = runtime or SessionRuntime(ctx.cwd)  # lives across turns (ch08 F9)
        self.memory = memory  # ch09: automatic notes, updated in the background
        self.instructions = instructions  # to rebuild the system prompt after an update
        self.memory_tasks: set[asyncio.Task[None]] = set()
        self._memory_buffer: list[list[ChatMessage]] = []
        self._clock = clock
        # ch11: the Skill catalog (its text sits in the stable prompt) and load_skill.
        self.catalog = catalog
        self.skills_text = skills_text
        if catalog is not None and registry.get(LOAD_SKILL) is None:
            registry.register(LoadSkillTool(catalog, self.activate_skill))
        # ch12: lifecycle hooks. Without an engine (or without rules) nothing changes (N2).
        self.hooks = hooks if hooks else None
        self._mode = Mode.DEFAULT  # the mode of the running turn, for hook payloads
        self._session_tasks: list[asyncio.Task[None]] = []  # SessionStart / Resume dispatches
        # ch13: sub-agent settings. ``label`` is non-empty for every sub-agent.
        self.max_turns = max_turns  # 0 = MAX_ITERATIONS
        self.label = label
        self.is_fork = is_fork
        self.dont_ask = dont_ask  # permissionMode: dontAsk (F12-2)
        self.tool_guard = tool_guard  # tools a fork child may run (F26); None = any
        self.foreground: set[Any] = set()  # foreground sub-agents of the running turn
        self._inflight: list[ChatMessage] = []  # this turn's uncommitted messages
        # ch14: the Worktree lease of an isolated sub-agent (agent.worktree_run).
        self.isolation = isolation
        # ch15: which tools are offered right now (None = all; checked per request and
        # enforced again before a call runs), text appended to the stable prompt (the
        # Coordinator discipline), and a teammate's binding (mycoder.team.member).
        self.tool_filter = tool_filter
        self.extra_prompt = extra_prompt
        self.team: Any = None

    @property
    def is_subagent(self) -> bool:
        return bool(self.label)

    @property
    def turn_mode(self) -> Mode:
        """The mode of the running (or last) turn."""
        return self._mode

    def fork_prefix(self) -> list[ChatMessage]:
        """Everything the next request of this turn would start with (ch13 F22)."""
        return [*self.conversation.history, *self._inflight]

    def build_child(self, *, registry: ToolRegistry, system: SystemPrompt,
                    history: Sequence[ChatMessage] = (), provider: Provider | None = None,
                    label: str, kind: str = "agent", max_turns: int = 0,
                    dont_ask: bool = False, is_fork: bool = False,
                    tool_guard: frozenset[str] | None = None, cwd: Path | None = None,
                    permissions: PermissionEngine | None = None,
                    isolation: Any = None,
                    conversation: Conversation | None = None) -> Agent:
        """A sub-agent sharing this agent's infrastructure (provider, permission engine,
        hooks, Skill catalog, tools) with its own conversation and runtime (ch13 F10).
        Used by the Agent tool and by fork Skills (F31). ch14: an isolated child gets its
        own ``cwd``, a scoped permission view and the Worktree ``isolation`` lease."""
        runtime = SessionRuntime(
            self.runtime.root, f"{self.runtime.session_id}/{kind}-{secrets.token_hex(2)}")
        runtime.hooks = self.runtime.hooks.child()  # same only_once record (ch12)
        ctx = self.ctx if cwd is None else dataclasses.replace(self.ctx, cwd=cwd)
        return Agent(
            provider or self.provider, registry, ctx, system=system,
            permissions=permissions or self.permissions,
            conversation=conversation if conversation is not None else Conversation(history),
            runtime=runtime, memory=None, instructions=self.instructions,
            catalog=self.catalog, skills_text=self.skills_text, hooks=self.hooks,
            clock=self._clock, max_turns=max_turns, label=label, is_fork=is_fork,
            dont_ask=dont_ask, tool_guard=tool_guard, isolation=isolation)

    def switch_workspace(self, cwd: Path, permissions: PermissionEngine, environment: str,
                         instructions: str, memory: MemoryManager | None) -> None:
        """Move the main agent to another directory (ch14 F15/F20): tools run there, the
        sandbox is ``permissions``' root, and the system prompt is rebuilt from that
        directory's (cached) context. Nothing is cleared, so switching back is exact."""
        self.ctx = dataclasses.replace(self.ctx, cwd=cwd)
        self.permissions = permissions
        self.instructions = instructions
        self.memory = memory
        self.system = dataclasses.replace(self.system, environment=environment)
        self._rebuild_stable()
        log.info("workspace switched")

    async def run_to_completion(self, task: str, mode: Mode = Mode.DEFAULT,
                                emit: Callable[[AgentEvent], None] | None = None) -> str:
        """Run ``task`` until the model stops calling tools and return its last reply
        (ch13 F8). Raises MaxTurnsReached, SubAgentFailed or CancelledError. Without
        ``emit`` nobody can answer an approval, so every approval is denied.

        ch14: with a Worktree lease the Worktree is (re)created first and cleaned up at
        the end however the run ends; a kept Worktree is noted in the result."""
        lease = self.isolation
        if lease is None:
            return await self._complete(task, mode, emit)
        await lease.ensure()
        try:
            text = await self._complete(task, mode, emit)
        except MaxTurnsReached as e:
            e.text += await lease.release()
            raise
        except SubAgentFailed as e:
            raise SubAgentFailed(str(e) + await lease.release()) from None
        except BaseException:
            with contextlib.suppress(Exception):
                await asyncio.shield(lease.release())
            raise
        return text + await lease.release()

    async def _complete(self, task: str, mode: Mode,
                        emit: Callable[[AgentEvent], None] | None) -> str:
        ended: list[TurnEnded] = []
        failures: list[str] = []

        def sink(event: AgentEvent) -> None:
            if isinstance(event, TurnEnded):
                ended.append(event)
                return
            if isinstance(event, TurnFailed):
                failures.append(f"{event.error.title}：{event.error.detail}")
            if emit is not None:
                emit(event)
            elif isinstance(event, ApprovalRequested) and not event.future.done():
                event.future.set_result(Choice.DENY)

        await self._run(task, mode, sink, fire_stop=False)
        reason = ended[-1].reason if ended else StopReason.ERROR
        text = self._last_reply()
        if reason is StopReason.COMPLETED:
            return text
        if reason is StopReason.CANCELLED:
            raise asyncio.CancelledError
        if reason is StopReason.MAX_ITERATIONS:
            raise MaxTurnsReached(self.max_turns or MAX_ITERATIONS, text)
        if reason is StopReason.UNKNOWN_TOOLS:
            raise SubAgentFailed("连续请求了不存在的工具")
        raise SubAgentFailed(failures[-1] if failures else "请求出错")

    def _last_reply(self) -> str:
        notes = set(HISTORY_NOTES.values())
        for m in reversed(self.history):
            if m.role == "user":
                break
            if m.role == "assistant" and m.content.strip() and m.content not in notes:
                return m.content.strip()
        return ""

    # ---- hooks (ch12) ----

    def _payload(self, **fields: object) -> dict[str, object]:
        rt = self.runtime
        return {"session_id": rt.session_id, "cwd": str(self.ctx.cwd),
                "mode": self._mode.value, **fields}

    def _has_hook(self, event: Event) -> bool:
        return self.hooks is not None and self.hooks.has(event)

    async def _hook(self, event: Event, **fields: object) -> DispatchResult:
        """Dispatch and wait. Never raises except on cancel (F30)."""
        if self.hooks is None or not self.hooks.has(event):
            return DispatchResult()
        return await self.hooks.dispatch(event, self._payload(**fields), self.runtime.hooks)

    def _hook_later(self, event: Event, **fields: object) -> asyncio.Task[None] | None:
        """Dispatch in the background, after earlier background dispatches."""
        if self.hooks is None:
            return None
        return self.hooks.background(event, self._payload(**fields), self.runtime.hooks)

    def session_event(self, event: Event, mode: Mode | None = None) -> None:
        """SessionStart / SessionResume / SessionEnd, sent by the app (F9). Runs in the
        background; the next turn waits for a pending start so its prompts make it into
        the first request. SessionEnd fires at most once per session."""
        if mode is not None:
            self._mode = mode
        if event is Event.SESSION_END:
            if self.runtime.hooks.ended:
                return
            self.runtime.hooks.ended = True
        task = self._hook_later(event)
        if task is not None and event is not Event.SESSION_END:
            self._session_tasks.append(task)

    async def end_session(self) -> None:
        """On exit: SessionEnd for the current session, awaited (unless already sent)."""
        if self.runtime.hooks.ended:
            return
        self.runtime.hooks.ended = True
        await self._hook(Event.SESSION_END)

    async def _wait_session_tasks(self) -> None:
        self._session_tasks = [t for t in self._session_tasks if not t.done()]
        if self._session_tasks:
            await asyncio.wait(set(self._session_tasks))

    def _reminder(self, mode: Mode, n: int) -> str:
        """The supplementary message of request ``n``: the Plan Mode reminder, then the
        prompts hooks queued since the last request (F19). Never stored."""
        parts = [plan_reminder(n)] if mode is Mode.PLAN else []
        prompts = self.runtime.hooks.take_prompts()
        if prompts:
            parts.append(system_reminder("\n\n".join(prompts)))
        notes, self.runtime.notifications = self.runtime.notifications, []
        parts.extend(notes)  # ch13 F18: finished background tasks
        return "\n\n".join(parts)

    async def _hook_gate(self, prepared: list[PreparedCall]) -> list[PreparedCall]:
        """PreToolUse for every call that passed validation, Plan Mode and the Skill
        whitelist, before the permission check (F9 / F28). One at a time, in order."""
        if not self._has_hook(Event.PRE_TOOL_USE):
            return prepared
        out: list[PreparedCall] = []
        for p in prepared:
            if p.error is None and p.tool is not None:
                result = await self._hook(Event.PRE_TOOL_USE, tool_name=p.call.name,
                                          tool_input=dict(p.args))
                if result.blocked:
                    log.info("tool %s blocked by hook %s", p.call.name, result.blocked_by)
                    p = dataclasses.replace(p, error=ToolResult.error(result.message))
            out.append(p)
        return out

    async def _stop_hook(self, iterations: int) -> None:
        """Stop (F9): the turn is already complete and committed, so a cancel here only
        stops the hooks."""
        with contextlib.suppress(asyncio.CancelledError):
            await self._hook(Event.STOP, iterations=iterations)

    @property
    def window(self) -> int:
        return self.provider.config.window

    @property
    def history(self) -> list[ChatMessage]:
        return self.conversation.history

    # ---- Skills (ch11) ----

    def activate_skill(self, skill: Skill, args: str = "") -> None:
        """Pin a Skill's rendered SOP to the environment section (F9)."""
        self.runtime.active_skills.activate(active_entry(skill, args))
        log.info("skill activated: %s (%s)", skill.name, skill.tier.value)

    def set_skill_catalog(self, text: str) -> None:
        """A new catalog after a hot update (F20): rebuild the stable prompt."""
        self.skills_text = text
        self._rebuild_stable()

    def allowed_tools(self) -> frozenset[str] | None:
        return self.runtime.active_skills.allowed_tools()

    def _rebuild_stable(self) -> None:
        memory = self.memory.render_index() if self.memory is not None else ""
        stable = build_system_prompt(instructions=self.instructions, memory=memory,
                                     skills=self.skills_text)
        if self.extra_prompt:
            stable = f"{stable}\n\n{self.extra_prompt}"
        self.system = dataclasses.replace(self.system, stable=stable)

    def _system(self) -> SystemPrompt:
        """The system sections of the next request: the active Skills follow the
        environment snapshot, rebuilt for every request (F9)."""
        block = active_section(self.runtime.active_skills.entries())
        if not block:
            return self.system
        env = f"{self.system.environment}\n\n{block}" if self.system.environment else block
        return dataclasses.replace(self.system, environment=env)

    def _tools(self, mode: Mode) -> list[ToolSpec]:
        """Tools offered now: the mode filter, narrowed by the active whitelists (F15)."""
        specs = self.registry.specs(read_only=mode is Mode.PLAN, allowed=self.allowed_tools(),
                                    always=SYSTEM_TOOLS)
        visible = self.tool_filter
        return specs if visible is None else [s for s in specs if visible(s.name)]

    def start_fork(self, skill: Skill, args: str = "", mode: Mode = Mode.DEFAULT,
                   provider: Provider | None = None) -> Turn:
        """Run a fork Skill in an independent sub-conversation (F12)."""
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        task = asyncio.create_task(self._run_fork(skill, args, mode, provider,
                                                  queue.put_nowait))
        return Turn(task, queue)

    async def _run_fork(self, skill: Skill, args: str, mode: Mode, provider: Provider | None,
                        emit: Callable[[AgentEvent], None]) -> None:
        t0 = self._clock()
        self._mode = mode
        try:
            await self._wait_session_tasks()
            # ch13 F31: the same filter and constructor as the Agent tool.
            names = apply_agent_tool_filter(self.registry.names(), allowed=skill.tools)
            child = self.build_child(
                registry=child_registry(self.registry, names), system=self.system,
                history=fork_history(self.history, skill.context), provider=provider,
                label=f"skill:{skill.name}", kind="fork")
            registry = child.registry
            log.info("skill fork %s: context=%s tools=%d model=%s", skill.name,
                     skill.context.value, len(registry.names()), child.provider.config.model)
            ended: list[TurnEnded] = []
            iterations = 0

            def forward(event: AgentEvent) -> None:
                nonlocal iterations
                if isinstance(event, TurnEnded):
                    ended.append(event)
                else:
                    iterations += isinstance(event, IterationStarted)
                    emit(event)

            # A user cancel lands inside the child's loop, which cleans up and returns.
            await child._run(render_body(skill, args) + FORK_SUFFIX, mode, forward,
                             fire_stop=False)
            reason = ended[-1].reason if ended else StopReason.ERROR
            last = child.history[-1] if child.history else None
            final = last.content.strip() if reason is StopReason.COMPLETED and last is not None \
                and last.role == "assistant" else ""
            text = final or FORK_FAILED.format(name=skill.name, reason=FORK_REASONS[reason])
            # N3: the main history changes once, at the very end.
            self.conversation.commit([ChatMessage("user", fork_request(skill.name, args)),
                                      ChatMessage("assistant", text)])
            log.info("skill fork %s ended: %s", skill.name, reason.value)
            if reason is StopReason.COMPLETED:
                await self._stop_hook(iterations)  # once for the whole fork (F9)
        except asyncio.CancelledError:
            reason = StopReason.CANCELLED  # cancelled before the child started
        except Exception as e:  # a bug must not kill the session
            log.exception("skill fork crashed")
            emit(TurnFailed(InternalError(f"{type(e).__name__}: {e}")))
            reason = StopReason.ERROR
        emit(TurnEnded(reason, self._clock() - t0))

    def start_turn(self, user_text: str, mode: Mode = Mode.DEFAULT, *,
                   check_prompt: bool = False) -> Turn:
        """Start the loop in a background task and return its handle. ``check_prompt``:
        a message the user typed, checked by UserPromptSubmit hooks first (ch12 F29)."""
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        task = asyncio.create_task(self._run(user_text, mode, queue.put_nowait,
                                             check_prompt=check_prompt))
        return Turn(task, queue)

    def start_compact(self, mode: Mode = Mode.DEFAULT,
                      trigger: Trigger = Trigger.MANUAL) -> Turn:
        """/compact (ch08 F8-2), or the compaction right after a resume (ch09 F20-4,
        ``Trigger.AUTO``): compact the history now, in a background task."""
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        task = asyncio.create_task(self._run_compact(mode, trigger, queue.put_nowait))
        return Turn(task, queue)

    def needs_compaction(self, mode: Mode = Mode.DEFAULT) -> bool:
        """Whether the current history already reaches the automatic threshold."""
        tools = self._tools(mode)
        return self.runtime.should_auto_compact(self._estimate(tools, []), self.window)

    def switch_session(self, conversation: Conversation, runtime: SessionRuntime) -> None:
        """/resume (ch09 F21): continue another session's history with fresh runtime
        state; turns buffered for memory belong to the old session and are dropped."""
        self.conversation = conversation
        self.runtime = runtime
        self._memory_buffer.clear()

    async def wait_memory(self, timeout: float) -> None:
        """Give running memory updates up to ``timeout`` seconds (on exit)."""
        if self.memory_tasks:
            await asyncio.wait(set(self.memory_tasks), timeout=timeout)

    async def _run_compact(self, mode: Mode, trigger: Trigger,
                           emit: Callable[[AgentEvent], None]) -> None:
        t0 = self._clock()
        self._mode = mode
        tools = self._tools(mode)
        try:
            await self._compact(trigger, emit, tools, [])
            reason = StopReason.COMPLETED
        except asyncio.CancelledError:
            reason = StopReason.CANCELLED  # the history was not touched (N2)
        except Exception as e:  # a bug must not kill the session
            log.exception("compaction crashed")
            emit(TurnFailed(InternalError(f"{type(e).__name__}: {e}")))
            reason = StopReason.ERROR
        emit(TurnEnded(reason, self._clock() - t0))

    async def _run(self, user_text: str, mode: Mode, emit: Callable[[AgentEvent], None], *,
                   check_prompt: bool = False, fire_stop: bool = True) -> None:
        t0 = self._clock()
        self._mode = mode
        pending: list[ChatMessage] = [ChatMessage("user", user_text)]
        committed = False  # has any segment of this turn reached the history?
        unknown_streak = 0
        iterations = 0
        running: tuple[list[PreparedCall], list[ToolResult | None]] | None = None  # tools in flight
        turn_msgs: list[ChatMessage] = []  # everything this turn committed (for memory)
        limit = self.max_turns or MAX_ITERATIONS
        tool_ctx = dataclasses.replace(self.ctx, agent=self, emit=emit)  # ch13: the caller

        def commit(messages: list[ChatMessage]) -> None:
            self.conversation.commit(messages)
            turn_msgs.extend(messages)

        def end(reason: StopReason) -> None:
            if committed and reason is not StopReason.COMPLETED:
                self.conversation.commit([ChatMessage("assistant", HISTORY_NOTES[reason])])
            emit(TurnEnded(reason, self._clock() - t0))
            log.info("turn ended: %s after %d iteration(s)", reason.value, iterations)

        try:
            await self._wait_session_tasks()  # SessionStart prompts reach request 1
            if check_prompt and self._has_hook(Event.USER_PROMPT_SUBMIT):
                emit(PromptChecking())
                checked = await self._hook(Event.USER_PROMPT_SUBMIT, prompt=user_text)
                if checked.blocked:  # nothing was committed or sent (F29)
                    log.info("prompt blocked by hook %s", checked.blocked_by)
                    emit(PromptBlocked(checked.message))
                    emit(TurnEnded(StopReason.BLOCKED, self._clock() - t0))
                    return
            for n in range(1, limit + 1):
                iterations = n
                emit(IterationStarted(n))
                # Every iteration: a Skill activated mid-turn narrows the next request (F15).
                tools = self._tools(mode)
                if self.runtime.should_auto_compact(self._estimate(tools, pending), self.window):
                    await self._compact(Trigger.AUTO, emit, tools, pending)  # failure: go on
                await self._hook(Event.PRE_USER_MESSAGE, prompt=user_text, iteration=n)
                # Per-request supplementary message; never added to pending or the history.
                reminder = self._reminder(mode, n)
                reply = await self._request(tools, pending, reminder, emit)
                if reply.usage is not None:
                    u = reply.usage
                    emit(UsageReport(u.input_tokens, u.output_tokens, u.cache_hit_tokens))
                    log.info("iteration %d usage: in=%d out=%d cache_hit=%d", n,
                             u.input_tokens, u.output_tokens, u.cache_hit_tokens)
                assistant = ChatMessage("assistant", reply.text, tool_calls=reply.calls,
                                        reasoning=reply.reasoning)
                if not reply.calls:
                    commit(pending + [assistant])
                    self._after_turn(user_text, turn_msgs)
                    if fire_stop:
                        await self._stop_hook(n)
                    end(StopReason.COMPLETED)
                    return

                checked_calls = await self._hook_gate(
                    [self._prepare(call, mode) for call in reply.calls])
                prepared, asks = self._gate(checked_calls, mode)
                pending.append(assistant)
                results: list[ToolResult | None] = [None] * len(prepared)
                running = (prepared, results)

                async def approve(index: int, verdict: Verdict,
                                  batch: list[PreparedCall] = prepared) -> Choice:
                    return await self._approve(batch[index], verdict, emit)

                async def post(index: int, result: ToolResult,
                               batch: list[PreparedCall] = prepared) -> None:
                    p = batch[index]
                    await self._hook(Event.POST_TOOL_USE, tool_name=p.call.name,
                                     tool_input=dict(p.args),
                                     tool_result=result.content[:TOOL_RESULT_MAX],
                                     is_error=result.is_error)

                self._inflight = pending  # a fork started by these tools sees them (F22)
                try:
                    await execute_batched(
                        prepared, self.registry, tool_ctx, emit, results, asks=asks,
                        approve=approve,
                        after=post if self._has_hook(Event.POST_TOOL_USE) else None)
                finally:
                    self._inflight = []
                # Layer 1 (ch08 F4): oversized results leave the context before the commit.
                outcome = await asyncio.to_thread(
                    offload_results, _tool_messages(prepared, results),
                    self.runtime.tool_results_dir)
                running = None
                self._after_tools(prepared, results, outcome)
                commit(pending + outcome.messages)
                pending = []
                committed = True

                unknown_streak = unknown_streak + 1 if all(p.tool is None for p in prepared) \
                    else 0
                if unknown_streak >= MAX_UNKNOWN_STREAK:
                    end(StopReason.UNKNOWN_TOOLS)
                    return
            end(StopReason.MAX_ITERATIONS)
        except asyncio.CancelledError:
            # Only Turn cancels this task. No awaits below, so cleanup cannot be interrupted.
            if running is not None:
                # Side effects may have happened: keep the reply, answer every call.
                prepared, results = running
                for p, result in zip(prepared, results, strict=True):
                    if result is None:
                        emit(ToolFinished(p.call.id, ToolResult.error(CANCELLED_RESULT)))
                outcome = offload_results(_tool_messages(prepared, results),
                                          self.runtime.tool_results_dir)  # sync: no awaits here
                self._after_tools(prepared, results, outcome)
                self.conversation.commit(pending + outcome.messages)
                committed = True
            # Otherwise the cancel hit a half-streamed reply: drop it.
            end(StopReason.CANCELLED)
        except ProviderError as e:
            emit(TurnFailed(e))
            self._hook_later(Event.NOTIFICATION, kind="error",
                             detail=_clip(str(e), NOTIFY_DETAIL_MAX))
            end(StopReason.ERROR)
        except Exception as e:  # a bug must not kill the session
            log.exception("agent loop crashed")
            emit(TurnFailed(InternalError(f"{type(e).__name__}: {e}")))
            end(StopReason.ERROR)

    # ---- automatic notes (ch09 F30-F35) ----

    def _after_turn(self, user_text: str, turn_msgs: list[ChatMessage]) -> None:
        """A turn ended normally: count it and, every 5th turn or when the user asked to
        remember something, update the notes in the background."""
        self.runtime.turns_completed += 1
        if self.memory is None:
            return
        self._memory_buffer.append(list(turn_msgs))
        del self._memory_buffer[:-MEMORY_BUFFER_TURNS]
        if self.runtime.turns_completed % MEMORY_EVERY_TURNS and not has_memory_signal(
                user_text):
            return
        messages = [m for turn in self._memory_buffer for m in turn]
        self._memory_buffer.clear()
        task = asyncio.create_task(self._remember(messages))
        self.memory_tasks.add(task)
        task.add_done_callback(self.memory_tasks.discard)
        log.info("memory update started after turn %d", self.runtime.turns_completed)

    async def _remember(self, messages: list[ChatMessage]) -> None:
        memory = self.memory
        if memory is None:
            return
        try:
            if await memory.update(self.provider, messages):
                # New index: later requests carry it. Unchanged indexes leave the system
                # prompt (and so the cached prefix) alone.
                self._rebuild_stable()
        except Exception:  # the update itself never raises; this guards the rebuild
            log.exception("memory refresh failed")

    # ---- context management (ch08) ----

    def _estimate(self, tools: Sequence[ToolSpec], pending: Sequence[ChatMessage]) -> int:
        chars = request_chars(self._system(), tools, [*self.conversation.history, *pending])
        return self.runtime.estimator.estimate(chars)

    async def _request(self, tools: Sequence[ToolSpec], pending: list[ChatMessage],
                       reminder: str, emit: Callable[[AgentEvent], None]) -> Reply:
        """One model request. "Context too long" gets one emergency compaction and one
        retry (F7); a second overflow, or a failed compaction, raises the error."""
        retried = False
        while True:
            messages = self.conversation.snapshot() + pending
            system = self._system()
            try:
                reply = await collector.collect(
                    self.provider.stream_chat(
                        system, messages, thinking=self.provider.config.thinking,
                        tools=tools, reminder=reminder,
                    ),
                    emit,
                )
            except ContextTooLongError:
                if retried or not await self._compact(Trigger.EMERGENCY, emit, tools, pending):
                    raise
                retried = True
                continue
            if reply.usage is not None:
                sent = request_chars(system, tools, messages) + len(reminder)
                self.runtime.estimator.anchor(reply.usage.input_tokens, sent)
            return reply

    async def _compact(self, trigger: Trigger, emit: Callable[[AgentEvent], None],
                       tools: Sequence[ToolSpec], pending: Sequence[ChatMessage]) -> bool:
        """Summarize the old history and keep the recent tail (F5). The history is replaced
        in one step at the very end, so a failure or a cancel leaves it untouched (N2)."""
        rt = self.runtime
        split = split_history(self.conversation.history)
        if split is None:
            if trigger is Trigger.MANUAL:
                emit(CompactSkipped(NOTHING_TO_COMPACT))
            elif trigger is Trigger.EMERGENCY:
                emit(CompactStarted(trigger))
                emit(CompactFailed(trigger, NOTHING_TO_COMPACT))
            log.info("compact %s skipped: nothing to compact", trigger.value)
            return False
        old, tail = split
        await self._hook(Event.PRE_COMPACT, trigger=trigger.value)
        before = self._estimate(tools, pending)
        emit(CompactStarted(trigger))
        t0 = self._clock()
        try:
            summary, usages = await summarize(self.provider, old)
        except CompactError as e:
            tripped = rt.record_auto_failure() if trigger is Trigger.AUTO else False
            emit(CompactFailed(trigger, str(e), tripped))
            log.warning("compact %s failed after %.1fs (auto failures: %d%s)", trigger.value,
                        self._clock() - t0, rt.auto_failures,
                        ", auto compaction disabled" if tripped else "")
            return False
        for u in usages:  # counted in the status bar, never used as the anchor
            emit(UsageReport(u.input_tokens, u.output_tokens, u.cache_hit_tokens))
        # Files whose reads or edits stay verbatim in the tail are not attached twice.
        in_tail = self._paths_in(tail)
        files = [p for p in rt.recent_files(limit=len(in_tail) + RECENT_FILES_MAX)
                 if p not in in_tail][:RECENT_FILES_MAX]
        recovery = await asyncio.to_thread(build_recovery, files,
                                           [t.name for t in tools], self.ctx.cwd,
                                           files_budget(self.window))
        ratio = rt.estimator.tokens_per_char()  # measured by the server, before the reset
        self.conversation.replace(assemble(summary, recovery, tail))
        rt.estimator.reset()
        rt.record_success(manual=trigger is Trigger.MANUAL)
        after = self._estimate(tools, pending)
        if ratio is not None:  # report "after" on the same scale as "before"
            chars = request_chars(self._system(), tools,
                                  [*self.conversation.history, *pending])
            after = math.ceil(chars * ratio)
        emit(CompactFinished(trigger, before, after))
        log.info("compact %s ok: %d -> %d tokens, %d -> %d messages, %.1fs", trigger.value,
                 before, after, len(old) + len(tail), len(self.conversation.history),
                 self._clock() - t0)
        await self._hook(Event.POST_COMPACT, trigger=trigger.value, before_tokens=before,
                         after_tokens=after)
        return True

    def _resolve(self, raw: str) -> Path:
        path = self.ctx.resolve(raw)
        with contextlib.suppress(OSError):
            path = path.resolve()
        return path

    def _paths_in(self, messages: Sequence[ChatMessage]) -> set[Path]:
        """Files named by the file-tool calls among ``messages``."""
        out: set[Path] = set()
        for m in messages:
            for call in m.tool_calls:
                if call.name not in FILE_TOOLS:
                    continue
                try:
                    args = json.loads(call.arguments or "{}")
                except ValueError:
                    continue
                raw = args.get("path") if isinstance(args, dict) else None
                if isinstance(raw, str) and raw:
                    out.add(self._resolve(raw))
        return out

    def _after_tools(self, prepared: list[PreparedCall], results: list[ToolResult | None],
                     outcome: OffloadOutcome) -> None:
        if outcome.offloaded:
            log.info("offloaded %d tool result(s), %d bytes", outcome.offloaded, outcome.bytes)
        for p, result in zip(prepared, results, strict=True):
            if p.call.name not in FILE_TOOLS or p.error is not None or p.tool is None \
                    or result is None or result.is_error:
                continue
            raw = p.args.get("path")
            if isinstance(raw, str) and raw:
                self.runtime.touch_file(self._resolve(raw))

    def _prepare(self, call: ToolCall, mode: Mode) -> PreparedCall:
        prepared = self.registry.prepare(call)
        tool = prepared.tool
        if self.tool_filter is not None and prepared.error is None and tool is not None \
                and not self.tool_filter(call.name):
            blocked = ToolResult.error(TOOL_HIDDEN.format(name=call.name))
            return dataclasses.replace(prepared, error=blocked)
        if mode is Mode.PLAN and prepared.error is None and tool is not None \
                and not tool.read_only:
            # The model may still name a write tool it saw earlier; never run it.
            blocked = ToolResult.error(PLAN_BLOCKED.format(name=call.name))
            return dataclasses.replace(prepared, error=blocked)
        guard = self.tool_guard
        if guard is not None and prepared.error is None and tool is not None \
                and call.name not in guard and call.name not in SYSTEM_TOOLS \
                and call.name != AGENT_TOOL:  # the Agent tool refuses nesting itself
            # ch13 F26: a fork child sees the parent's tools but may not run all of them.
            names = "、".join(sorted(guard | SYSTEM_TOOLS))
            blocked = ToolResult.error(GUARD_BLOCKED.format(name=call.name, tools=names))
            return dataclasses.replace(prepared, error=blocked)
        allowed = self.allowed_tools()
        if allowed is not None and prepared.error is None and tool is not None \
                and call.name not in allowed and call.name not in SYSTEM_TOOLS:
            # Outside the active whitelists (ch11 F15): never run it.
            names = "、".join(sorted(allowed | SYSTEM_TOOLS))
            blocked = ToolResult.error(SKILL_BLOCKED.format(name=call.name, tools=names))
            return dataclasses.replace(prepared, error=blocked)
        return prepared

    def _gate(self, prepared: list[PreparedCall], mode: Mode
              ) -> tuple[list[PreparedCall], list[Verdict | None]]:
        """Permission layers 1-4 for every call that would run (ch06 F6).

        A denied call becomes a failed preparation, so it is reported, kept in order and
        answered in the history exactly like other calls that never run.
        """
        gated: list[PreparedCall] = []
        asks: list[Verdict | None] = []
        for p in prepared:
            verdict: Verdict | None = None
            if p.error is None and p.tool is not None:
                checked = self.permissions.check(p.call.name, p.args, p.tool.read_only, mode,
                                                 cwd=self.ctx.cwd)
                if checked.decision is Decision.DENY:
                    p = dataclasses.replace(p, error=ToolResult.error(checked.reason))
                elif checked.decision is Decision.ASK and self.dont_ask \
                        and checked.source is Source.MODE:
                    log.info("permission %s -> allow (dontAsk)", p.call.name)  # ch13 F12-2
                elif checked.decision is Decision.ASK:
                    verdict = checked
            gated.append(p)
            asks.append(verdict)
        return gated, asks

    async def _approve(self, p: PreparedCall, verdict: Verdict,
                       emit: Callable[[AgentEvent], None]) -> Choice:
        """Layer 5: ask the user and wait. A turn cancel cancels the wait."""
        future: asyncio.Future[Choice] = asyncio.get_running_loop().create_future()
        self._hook_later(Event.NOTIFICATION, kind="approval", detail=p.call.name)
        name = p.display_name
        if self.label:  # ch13 F12-3: say which sub-agent is asking
            name = SUBAGENT_LABEL.format(label=self.label) + name
        emit(ApprovalRequested(p.call.id, name, _detail(p), verdict.reason,
                               verdict.choices, future))
        choice = await future
        log.info("approval %s -> %s", p.call.name, choice.name.lower())
        if choice in (Choice.ALLOW_SESSION, Choice.ALLOW_ALWAYS):
            try:
                self.permissions.remember(p.call.name, p.args, choice, cwd=self.ctx.cwd)
            except OSError as e:
                log.warning("could not save permanent rule: %s", type(e).__name__)
        return choice


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _detail(p: PreparedCall) -> str:
    """What the user is asked about: the full command for bash, else the path / key arg."""
    if p.call.name == "bash":
        command = p.args.get("command")
        text = command if isinstance(command, str) else ""
        text = text.strip()
        return text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX] + "…"
    raw = p.args.get("path")
    if isinstance(raw, str) and raw:
        return raw
    if not p.key_arg and p.args:  # e.g. MCP tools: show the arguments (never logged)
        text = json.dumps(p.args, ensure_ascii=False, separators=(",", ":"), default=str)
        return text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX] + "…"
    return p.key_arg


def _tool_messages(prepared: list[PreparedCall],
                   results: list[ToolResult | None]) -> list[ChatMessage]:
    return [
        ChatMessage("tool", (result or ToolResult.error(CANCELLED_RESULT)).content,
                    tool_call_id=p.call.id)
        for p, result in zip(prepared, results, strict=True)
    ]
