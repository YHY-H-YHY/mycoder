"""The ReAct loop (spec F1/F2/F6/F7/F10).

A turn runs in a background task: request -> run the requested tools -> feed the results
back -> next request, until the model stops asking for tools or a stop condition hits.
Events go through a queue to ``Turn.events()``; ``Turn.cancel()`` cancels the task.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from mycoder.agent import collector
from mycoder.agent.events import (
    AgentEvent,
    IterationStarted,
    StopReason,
    ToolFinished,
    TurnEnded,
    TurnFailed,
    UsageReport,
)
from mycoder.agent.executor import execute_batched
from mycoder.conversation import Conversation
from mycoder.prompts import PLAN_MODE_REMINDER
from mycoder.providers.base import (
    ChatMessage,
    Provider,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
)
from mycoder.providers.errors import InternalError, ProviderError
from mycoder.tools.base import ToolContext, ToolResult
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


class Mode(Enum):
    NORMAL = "normal"
    PLAN = "plan"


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

LIMIT_NOTICE = "（单轮工具调用已达上限，以下工具未执行：{labels}）"


class TurnView(Protocol):
    def started(self) -> None: ...
    def text(self, delta: str) -> None: ...
    def tool_started(self, call_id: str, display_name: str, key_arg: str) -> None: ...
    def tool_finished(self, call_id: str, result: ToolResult) -> None: ...
    def tools_skipped(self, labels: list[str]) -> None: ...
    def finished(self, elapsed: float) -> None: ...
    def failed(self, error: ProviderError, elapsed: float) -> None: ...


@dataclass
class Reply:
    text: str
    reasoning: str | None
    calls: tuple[ToolCall, ...]


class Agent:
    def __init__(self, provider: Provider, registry: ToolRegistry, ctx: ToolContext, *,
                 system_prompt: str, conversation: Conversation | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.provider = provider
        self.registry = registry
        self.ctx = ctx
        self.system_prompt = system_prompt
        self.conversation = conversation or Conversation()
        self._clock = clock

    @property
    def history(self) -> list[ChatMessage]:
        return self.conversation.history

    # ---- ch04: the agent loop ----

    def start_turn(self, user_text: str, mode: Mode = Mode.NORMAL) -> Turn:
        """Start the loop in a background task and return its handle."""
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        task = asyncio.create_task(self._run(user_text, mode, queue.put_nowait))
        return Turn(task, queue)

    async def _run(self, user_text: str, mode: Mode,
                   emit: Callable[[AgentEvent], None]) -> None:
        t0 = self._clock()
        pending: list[ChatMessage] = [ChatMessage("user", user_text)]
        committed = False  # has any segment of this turn reached the history?
        unknown_streak = 0
        iterations = 0
        running: tuple[list[PreparedCall], list[ToolResult | None]] | None = None  # tools in flight
        tools = self.registry.specs(read_only=mode is Mode.PLAN)
        system = self.system_prompt
        if mode is Mode.PLAN:
            system += "\n\n" + PLAN_MODE_REMINDER

        def end(reason: StopReason) -> None:
            if committed and reason is not StopReason.COMPLETED:
                self.conversation.commit([ChatMessage("assistant", HISTORY_NOTES[reason])])
            emit(TurnEnded(reason, self._clock() - t0))
            log.info("turn ended: %s after %d iteration(s)", reason.value, iterations)

        try:
            for n in range(1, MAX_ITERATIONS + 1):
                iterations = n
                emit(IterationStarted(n))
                reply = await collector.collect(
                    self.provider.stream_chat(
                        system, self.conversation.snapshot() + pending,
                        thinking=self.provider.config.thinking, tools=tools,
                    ),
                    emit,
                )
                if reply.usage is not None:
                    emit(UsageReport(reply.usage.input_tokens, reply.usage.output_tokens))
                    log.info("iteration %d usage: in=%d out=%d", n,
                             reply.usage.input_tokens, reply.usage.output_tokens)
                assistant = ChatMessage("assistant", reply.text, tool_calls=reply.calls,
                                        reasoning=reply.reasoning)
                if not reply.calls:
                    self.conversation.commit(pending + [assistant])
                    end(StopReason.COMPLETED)
                    return

                prepared = [self._prepare(call, mode) for call in reply.calls]
                pending.append(assistant)
                results: list[ToolResult | None] = [None] * len(prepared)
                running = (prepared, results)
                await execute_batched(prepared, self.registry, self.ctx, emit, results)
                running = None
                self.conversation.commit(pending + _tool_messages(prepared, results))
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
                self.conversation.commit(pending + _tool_messages(prepared, results))
                committed = True
            # Otherwise the cancel hit a half-streamed reply: drop it.
            end(StopReason.CANCELLED)
        except ProviderError as e:
            emit(TurnFailed(e))
            end(StopReason.ERROR)
        except Exception as e:  # a bug must not kill the session
            log.exception("agent loop crashed")
            emit(TurnFailed(InternalError(f"{type(e).__name__}: {e}")))
            end(StopReason.ERROR)

    def _prepare(self, call: ToolCall, mode: Mode) -> PreparedCall:
        prepared = self.registry.prepare(call)
        tool = prepared.tool
        if mode is Mode.PLAN and prepared.error is None and tool is not None \
                and not tool.read_only:
            # The model may still name a write tool it saw earlier; never run it.
            blocked = ToolResult.error(PLAN_BLOCKED.format(name=call.name))
            return dataclasses.replace(prepared, error=blocked)
        return prepared

    async def run_turn(self, user_text: str, view: TurnView) -> None:
        pending = [ChatMessage("user", user_text)]
        view.started()
        t0 = self._clock()

        # Request #1. A failure here leaves the history untouched.
        try:
            reply = await self._request(self.conversation.snapshot() + pending, view)
        except ProviderError as e:
            view.failed(e, self._clock() - t0)
            return

        if not reply.calls:
            self.conversation.commit(pending + [_assistant(reply)])
            view.finished(self._clock() - t0)
            return

        # Run every requested tool once, in order.
        pending.append(_assistant(reply))
        for call in reply.calls:
            prepared = self.registry.prepare(call)
            view.tool_started(call.id, prepared.display_name, prepared.key_arg)
            started = self._clock()
            result = await self.registry.execute(prepared, self.ctx)
            view.tool_finished(call.id, result)
            pending.append(ChatMessage("tool", result.content, tool_call_id=call.id))
            log.info("tool %s(%s) %.2fs %s", call.name, prepared.key_arg,
                     self._clock() - started, "error" if result.is_error else "ok")
        # The side effects have happened: keep them even if the follow-up fails.
        self.conversation.commit(pending)

        # Request #2: one follow-up reply, tools still offered so the wire format stays valid.
        try:
            follow = await self._request(self.conversation.snapshot(), view)
        except ProviderError as e:
            view.failed(e, self._clock() - t0)
            return

        text = follow.text
        if follow.calls:
            labels = [self.registry.prepare(c).label for c in follow.calls]
            view.tools_skipped(labels)
            notice = LIMIT_NOTICE.format(labels="、".join(labels))
            text = f"{text}\n\n{notice}" if text else notice
            log.info("follow-up requested tools, skipped: %s", labels)
        self.conversation.commit([ChatMessage("assistant", text, reasoning=follow.reasoning)])
        view.finished(self._clock() - t0)

    async def _request(self, messages: list[ChatMessage], view: TurnView) -> Reply:
        text: list[str] = []
        thinking: list[str] = []
        calls: tuple[ToolCall, ...] = ()
        async for event in self.provider.stream_chat(
            self.system_prompt, messages,
            thinking=self.provider.config.thinking, tools=self.registry.specs(),
        ):
            if isinstance(event, TextDelta):
                text.append(event.text)
                view.text(event.text)
            elif isinstance(event, ThinkingDelta):
                thinking.append(event.text)  # kept for the API, never shown
            elif isinstance(event, ToolCallsEvent):
                calls += event.calls
        return Reply("".join(text), "".join(thinking) or None, calls)


def _tool_messages(prepared: list[PreparedCall],
                   results: list[ToolResult | None]) -> list[ChatMessage]:
    return [
        ChatMessage("tool", (result or ToolResult.error(CANCELLED_RESULT)).content,
                    tool_call_id=p.call.id)
        for p, result in zip(prepared, results, strict=True)
    ]


def _assistant(reply: Reply) -> ChatMessage:
    return ChatMessage("assistant", reply.text, tool_calls=reply.calls, reasoning=reply.reasoning)
