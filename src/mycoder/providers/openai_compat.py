"""Shared implementation of the OpenAI Chat Completions streaming protocol."""

from __future__ import annotations

import json
import logging
from abc import abstractmethod
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx

from mycoder.providers.base import ChatMessage, Provider, StreamEvent, TextDelta, ThinkingDelta
from mycoder.providers.errors import (
    NetworkError,
    StreamInterruptedError,
    map_http_error,
    redact,
)
from mycoder.providers.sse import iter_sse

log = logging.getLogger("mycoder.providers")

TIMEOUT = httpx.Timeout(300.0, connect=10.0)


class OpenAICompatProvider(Provider):
    @abstractmethod
    def thinking_params(self) -> dict[str, Any]:
        """Extra request body fields that switch thinking mode on."""

    def _build_request(
        self, system: str, messages: Sequence[ChatMessage], thinking: bool
    ) -> tuple[str, dict[str, str], dict[str, Any]]:
        cfg = self.config
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {cfg.api_key}",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }
        wire_messages: list[dict[str, str]] = []
        if system:
            wire_messages.append({"role": "system", "content": system})
        wire_messages.extend({"role": m.role, "content": m.content} for m in messages)
        body: dict[str, Any] = {
            "model": cfg.model,
            "messages": wire_messages,
            "stream": True,
        }
        if thinking:
            body.update(self.thinking_params())
        return url, headers, body

    async def stream_chat(
        self, system: str, messages: Sequence[ChatMessage], *, thinking: bool
    ) -> AsyncIterator[StreamEvent]:
        url, headers, body = self._build_request(system, messages, thinking)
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
        async for sse in iter_sse(resp.aiter_lines()):
            if sse.data == "[DONE]":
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
        raise StreamInterruptedError("连接在回复完成前关闭")


def _describe(exc: Exception, secrets: list[str]) -> str:
    text = str(exc) or type(exc).__name__
    return redact(text, secrets)
