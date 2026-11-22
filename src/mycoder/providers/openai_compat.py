"""Shared implementation of the OpenAI Chat Completions streaming protocol."""

from __future__ import annotations

import json
import logging
from abc import abstractmethod
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from mycoder.providers.base import (
    ChatMessage,
    Provider,
    StreamEvent,
    SystemPrompt,
    TextDelta,
    ThinkingDelta,
    ToolCallsEvent,
    ToolSpec,
    UsageEvent,
)
from mycoder.providers.errors import (
    NetworkError,
    StreamInterruptedError,
    map_http_error,
    redact,
)
from mycoder.providers.sse import iter_sse
from mycoder.providers.tool_calls import ToolCallAccumulator

log = logging.getLogger("mycoder.providers")

TIMEOUT = httpx.Timeout(300.0, connect=10.0)


class OpenAICompatProvider(Provider):
    @abstractmethod
    def thinking_params(self) -> dict[str, Any]:
        """Extra request body fields that switch thinking mode on."""

    def _build_request(
        self,
        system: SystemPrompt,
        messages: Sequence[ChatMessage],
        thinking: bool,
        tools: Sequence[ToolSpec] = (),
        reminder: str = "",
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        cfg = self.config
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        wire_messages: list[dict[str, Any]] = []
        # Stable section first so the prefix is byte-identical across requests (N1).
        if system.stable:
            wire_messages.append({"role": "system", "content": system.stable})
        if system.environment:
            wire_messages.append({"role": "system", "content": system.environment})
        wire_messages.extend(_wire_message(m) for m in messages)
        if reminder:
            wire_messages.append({"role": "user", "content": reminder})
        body: dict[str, Any] = {
            "model": cfg.model,
            "messages": wire_messages,
            "stream": True,
            "stream_options": {"include_usage": True},  # usage arrives in a final chunk
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if thinking:
            body.update(self.thinking_params())
        return url, headers, body

    async def stream_chat(
        self,
        system: SystemPrompt,
        messages: Sequence[ChatMessage],
        *,
        thinking: bool,
        tools: Sequence[ToolSpec] = (),
        reminder: str = "",
    ) -> AsyncIterator[StreamEvent]:
        url, headers, body = self._build_request(system, messages, thinking, tools, reminder)
        secrets = [self.config.api_key]
        started = False
        try:
            async with self._client.stream(
                "POST", url, headers=headers, json=body, timeout=TIMEOUT
            ) as resp:
                started = True
                if resp.status_code != 200:
                    await resp.aread()
                    raise map_http_error(resp.status_code, resp.text, secrets)
                async for event in self._iter_events(resp, secrets):
                    yield event
        except httpx.ReadTimeout as e:
            if started:
                raise StreamInterruptedError(_describe(e, secrets)) from None
            raise NetworkError(_describe(e, secrets)) from None
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise NetworkError(_describe(e, secrets)) from None
        except (httpx.ReadError, httpx.RemoteProtocolError) as e:
            if started:
                raise StreamInterruptedError(_describe(e, secrets)) from None
            raise NetworkError(_describe(e, secrets)) from None
        except httpx.TransportError as e:
            raise NetworkError(_describe(e, secrets)) from None

    async def _iter_events(
        self, resp: httpx.Response, secrets: list[str]
    ) -> AsyncIterator[StreamEvent]:
        tool_calls = ToolCallAccumulator()
        usage: UsageEvent | None = None
        async for sse in iter_sse(resp.aiter_lines()):
            if sse.data == "[DONE]":
                if usage is not None:
                    yield usage
                if tool_calls.has_calls():
                    yield ToolCallsEvent(tool_calls.result())
                return
            try:
                chunk = json.loads(sse.data)
            except ValueError:
                log.warning("ignoring non-JSON SSE data")
                continue
            if not isinstance(chunk, dict):
                continue
            error = chunk.get("error")
            if error:
                message = error.get("message") if isinstance(error, dict) else str(error)
                raise StreamInterruptedError(redact(str(message), secrets))
            raw_usage = chunk.get("usage")
            if isinstance(raw_usage, dict):  # some servers send "usage": null in every chunk
                usage = UsageEvent(_int(raw_usage.get("prompt_tokens")),
                                   _int(raw_usage.get("completion_tokens")),
                                   _cache_hit(raw_usage))
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            reasoning = delta.get("reasoning_content")
            if reasoning:
                yield ThinkingDelta(reasoning)
            content = delta.get("content")
            if content:
                yield TextDelta(content)
            tool_calls.feed(delta.get("tool_calls"))
        raise StreamInterruptedError("连接在回复完成前关闭")


def _wire_message(m: ChatMessage) -> dict[str, Any]:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    if m.role != "assistant":
        return {"role": m.role, "content": m.content}
    msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
    if m.tool_calls:
        msg["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": c.arguments or "{}"},
            }
            for c in m.tool_calls
        ]
    elif msg["content"] is None:
        msg["content"] = ""
    if m.reasoning:
        # DeepSeek requires the reasoning to be sent back whenever tools are in play.
        msg["reasoning_content"] = m.reasoning
    return msg


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _cache_hit(raw_usage: dict[str, Any]) -> int:
    """Prompt-cache hits: DeepSeek's prompt_cache_hit_tokens, else OpenAI's
    prompt_tokens_details.cached_tokens; 0 when absent or malformed (N6)."""
    hit = raw_usage.get("prompt_cache_hit_tokens")
    if isinstance(hit, int) and not isinstance(hit, bool):
        return hit
    details = raw_usage.get("prompt_tokens_details")
    if isinstance(details, dict):
        return _int(details.get("cached_tokens"))
    return 0


def _describe(exc: Exception, secrets: list[str]) -> str:
    text = str(exc) or type(exc).__name__
    return redact(text, secrets)
