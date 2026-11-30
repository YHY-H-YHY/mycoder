"""Background sub-agent tasks (ch13 F14-F19)."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from mycoder.agent.events import AgentEvent, ApprovalRequested, ToolStarted, UsageReport
from mycoder.agent.subagent import MaxTurnsReached, SubAgentFailed
from mycoder.permission import Choice, Mode
from mycoder.task.names import AgentNameRegistry

log = logging.getLogger("mycoder.task")

SHUTDOWN_WAIT = 2.0  # seconds the cancelled tasks get to clean up on exit


class TaskStatus(Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self is not TaskStatus.RUNNING


class TaskError(Exception):
    """A task operation that cannot be done; the message is shown to the model."""


class EventSink:
    """Where a sub-agent's events go. Counts tools and usage, remembers unanswered
    approvals, and routes approvals: to ``forward`` (the parent turn's emit) while the
    sub-agent runs in the foreground, to ``on_approval`` once it is in the background,
    and with neither, the approval is denied (F13)."""

    def __init__(self, forward: Callable[[AgentEvent], None] | None = None) -> None:
        self.forward = forward
        self.on_approval: Callable[[ApprovalRequested], None] | None = None
        self.tool_count = 0
        self.last_activity = ""
        self.input_tokens = 0
        self.output_tokens = 0
        self._approvals: list[ApprovalRequested] = []

    def __call__(self, event: AgentEvent) -> None:
        if isinstance(event, ToolStarted):
            self.tool_count += 1
            self.last_activity = event.display_name
        elif isinstance(event, UsageReport):
            self.input_tokens += event.input_tokens
            self.output_tokens += event.output_tokens
        elif isinstance(event, ApprovalRequested):
            self._approvals = [a for a in self._approvals if not a.future.done()]
            self._approvals.append(event)
            self._route(event)

    def _route(self, event: ApprovalRequested) -> None:
        if self.forward is not None:
            self.forward(event)
        elif self.on_approval is not None:
            self.on_approval(event)
        elif not event.future.done():
            event.future.set_result(Choice.DENY)

    @property
    def pending_approvals(self) -> int:
        return sum(not a.future.done() for a in self._approvals)

    def to_background(self, on_approval: Callable[[ApprovalRequested], None]) -> None:
        """Stop forwarding to the parent turn; approvals still waiting are handed to
        ``on_approval`` as well (whichever prompt is answered first wins)."""
        self.forward = None
        self.on_approval = on_approval
        for event in self._approvals:
            if not event.future.done():
                on_approval(event)


@dataclass(eq=False)
class BackgroundTask:
    id: str
    name: str
    description: str
    agent: Any  # the sub-agent (mycoder.agent.Agent); kept so SendMessage can resume it
    mode: Mode
    sink: EventSink
    status: TaskStatus = TaskStatus.RUNNING
    result: str = ""
    error: str = ""
    start_time: float = field(default_factory=time.monotonic)
    end_time: float = 0.0
    handle: asyncio.Task[str] | None = None
    team: str = ""  # ch15: the team (sanitized name) of a teammate task

    @property
    def tool_count(self) -> int:
        return self.sink.tool_count

    @property
    def last_activity(self) -> str:
        return self.sink.last_activity

    @property
    def usage(self) -> tuple[int, int]:
        return self.sink.input_tokens, self.sink.output_tokens

    def elapsed(self, now: float | None = None) -> float:
        end = self.end_time if self.status.terminal else (now or time.monotonic())
        return max(0.0, end - self.start_time)


class TaskManager:
    def __init__(self, *, on_done: Callable[[BackgroundTask], None] | None = None,
                 on_approval: Callable[[ApprovalRequested, BackgroundTask], None]
                 | None = None, names: AgentNameRegistry | None = None) -> None:
        self.on_done = on_done
        self.on_approval = on_approval
        self._tasks: dict[str, BackgroundTask] = {}
        # name -> id; a later launch takes the name (ch15: shared with team members)
        self.names = names if names is not None else AgentNameRegistry()
        self._watchers: set[asyncio.Task[None]] = set()
        self._listeners: list[Callable[[BackgroundTask], Any]] = []

    # ---- queries ----

    def get(self, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(task_id.strip())

    def list(self) -> list[BackgroundTask]:
        return sorted(self._tasks.values(), key=lambda t: t.start_time)

    def find(self, name: str) -> BackgroundTask | None:
        task_id = self.names.resolve(name)
        return self._tasks.get(task_id) if task_id is not None else None

    @property
    def running(self) -> list[BackgroundTask]:
        return [t for t in self._tasks.values() if t.status is TaskStatus.RUNNING]

    # ---- starting ----

    def _new_id(self) -> str:
        while True:
            task_id = f"task_{secrets.token_hex(4)}"
            if task_id not in self._tasks:
                return task_id

    def _register(self, agent: Any, sink: EventSink, mode: Mode, name: str,
                  description: str, start_time: float | None,
                  task_id: str | None = None, team: str = "") -> BackgroundTask:
        if task_id is not None and task_id in self._tasks:
            raise TaskError(f"任务 id 已存在：{task_id}")
        task = BackgroundTask(task_id or self._new_id(), name.strip(), description, agent,
                              mode, sink, team=team)
        if start_time is not None:
            task.start_time = start_time
        self._tasks[task.id] = task
        if task.name:
            self.names.register(task.name, task.id)
        sink.to_background(lambda event: self._approval(event, task))
        return task

    def add_listener(self, listener: Callable[[BackgroundTask], Any]) -> None:
        """ch15: called after ``on_done`` for every finished task; a coroutine result runs
        as a tracked task. Failures are logged."""
        self._listeners.append(listener)

    def launch(self, agent: Any, task_text: str, *, mode: Mode = Mode.DEFAULT,
               name: str = "", description: str = "", task_id: str | None = None,
               team: str = "") -> BackgroundTask:
        """Start ``agent.run_to_completion(task_text)`` in the background (F16-1)."""
        sink = EventSink()
        task = self._register(agent, sink, mode, name, description, None, task_id, team)
        task.handle = asyncio.create_task(agent.run_to_completion(task_text, mode, sink))
        self._watch(task)
        log.info("task %s launched (%s)", task.id, agent.label)
        return task

    def adopt(self, agent: Any, handle: asyncio.Task[str], sink: EventSink, *,
              mode: Mode = Mode.DEFAULT, name: str = "", description: str = "",
              start_time: float | None = None) -> BackgroundTask:
        """Take over a sub-agent that is already running in the foreground (F16-2/3):
        the same task keeps running, its counters are kept."""
        task = self._register(agent, sink, mode, name, description, start_time)
        task.handle = handle
        self._watch(task)
        log.info("task %s adopted from the foreground (%s)", task.id, agent.label)
        return task

    def _approval(self, event: ApprovalRequested, task: BackgroundTask) -> None:
        if self.on_approval is not None:
            self.on_approval(event, task)
        elif not event.future.done():
            event.future.set_result(Choice.DENY)

    def _watch(self, task: BackgroundTask) -> None:
        assert task.handle is not None
        watcher = asyncio.create_task(self._finish(task, task.handle))
        self._watchers.add(watcher)
        watcher.add_done_callback(self._watchers.discard)

    async def _finish(self, task: BackgroundTask, handle: asyncio.Task[str]) -> None:
        await asyncio.wait({handle})
        if handle.cancelled():
            task.status = TaskStatus.CANCELLED
        else:
            error = handle.exception()
            if error is None:
                task.result = handle.result()
                task.status = TaskStatus.COMPLETED
            elif isinstance(error, MaxTurnsReached):
                task.result = error.text
                task.error = str(error)
                task.status = TaskStatus.FAILED
            else:
                if not isinstance(error, SubAgentFailed):  # a bug, not a request error
                    log.error("task %s crashed: %s", task.id, type(error).__name__)
                task.error = str(error) or type(error).__name__
                task.status = TaskStatus.FAILED
        task.end_time = time.monotonic()
        log.info("task %s %s after %.1fs, %d tool call(s)", task.id, task.status.value,
                 task.elapsed(), task.tool_count)
        if self.on_done is not None:
            try:
                self.on_done(task)
            except Exception:
                log.exception("task done callback failed")
        for listener in list(self._listeners):
            try:
                result = listener(task)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("task listener failed")

    # ---- control ----

    def stop(self, task_id: str) -> bool:
        """Request cancellation; False when unknown or already finished."""
        task = self.get(task_id)
        if task is None or task.status.terminal or task.handle is None or task.handle.done():
            return False
        task.handle.cancel()
        log.info("task %s: stop requested", task.id)
        return True

    def send_message(self, name: str, message: str) -> BackgroundTask:
        """Resume a finished background agent with a new user message (F20)."""
        task = self.find(name)
        if task is None:
            raise TaskError(f"没有名为 {name} 的后台 Agent")
        if task.status is TaskStatus.RUNNING:
            raise TaskError(f"后台 Agent {name}（{task.id}）仍在运行，请等它完成后再发送")
        if task.status is not TaskStatus.COMPLETED:
            raise TaskError(f"后台 Agent {name}（{task.id}）已{_STATUS_TEXT[task.status]}，"
                            "不能继续")
        self.resume(task, message)
        log.info("task %s resumed by SendMessage", task.id)
        return task

    def resume(self, task: BackgroundTask, message: str, mode: Mode | None = None) -> None:
        """Run a finished task's agent again on ``message`` (its conversation is kept)."""
        if task.status is TaskStatus.RUNNING:
            raise TaskError(f"任务 {task.id} 仍在运行")
        if mode is not None:
            task.mode = mode
        task.status = TaskStatus.RUNNING
        task.result = ""
        task.error = ""
        task.end_time = 0.0
        task.handle = asyncio.create_task(
            task.agent.run_to_completion(message, task.mode, task.sink))
        self._watch(task)

    async def shutdown(self, timeout: float = SHUTDOWN_WAIT) -> None:
        """On exit: cancel every running task (no persistence, F19)."""
        for task in self.running:
            if task.handle is not None:
                task.handle.cancel()
        if self._watchers:
            with contextlib.suppress(Exception):
                await asyncio.wait(set(self._watchers), timeout=timeout)


_STATUS_TEXT = {TaskStatus.FAILED: "失败", TaskStatus.CANCELLED: "取消",
                TaskStatus.COMPLETED: "完成", TaskStatus.RUNNING: "在运行"}
