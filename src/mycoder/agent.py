"""Single-round tool orchestration: ask, run the requested tools once, ask again, stop."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from mycoder.conversation import Conversation
from mycoder.providers.base import (
    ChatMessage,
    Provider,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
)
from mycoder.providers.errors import ProviderError
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.registry import ToolRegistry

log = logging.getLogger("mycoder.agent")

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


def _assistant(reply: Reply) -> ChatMessage:
    return ChatMessage("assistant", reply.text, tool_calls=reply.calls, reasoning=reply.reasoning)
