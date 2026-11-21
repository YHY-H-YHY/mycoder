from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers.base import Provider

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect ~/.mycoder to a temporary directory."""
    root = tmp_path / ".mycoder"
    monkeypatch.setattr("mycoder.paths.mycoder_home", lambda: root)
    return root


# ---- HTTP mocking helpers ----

def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def sse_response(text: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status,
        content=text.encode("utf-8"),
        headers={"content-type": "text/event-stream"},
    )


def load_sse(name: str) -> str:
    return (FIXTURES / "sse" / f"{name}.txt").read_text(encoding="utf-8")


# ---- Fakes for conversation / app tests ----

HANG = object()  # FakeProvider script item: block until cancelled


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakeView:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def start(self, *, thinking: bool) -> None:
        self.calls.append(("start", thinking))

    def thinking(self, text: str) -> None:
        self.calls.append(("thinking", text))

    def thinking_done(self, seconds: float) -> None:
        self.calls.append(("thinking_done", seconds))

    def text(self, text: str) -> None:
        self.calls.append(("text", text))

    def finish(self, *, interrupted: bool) -> None:
        self.calls.append(("finish", interrupted))

    def fail(self, error) -> None:
        self.calls.append(("fail", error))

    def kinds(self) -> list[str]:
        return [c[0] for c in self.calls]


class FakeProvider(Provider):
    """Plays back a script: events are yielded, exceptions raised, callables called,
    HANG blocks forever. Records every request it receives."""

    def __init__(self, config: ProviderConfig, client: Any = None,
                 script: list[Any] | None = None) -> None:
        super().__init__(config, client)
        self.script = list(script or [])
        self.requests: list[tuple[list, bool]] = []

    async def stream_chat(self, messages, *, thinking):
        self.requests.append((list(messages), thinking))
        for item in self.script:
            if item is HANG:
                await asyncio.Event().wait()
            elif isinstance(item, BaseException):
                raise item
            elif callable(item):
                item()
            else:
                yield item
            await asyncio.sleep(0)


def provider_cfg(name: str = "fake", thinking: bool = False, protocol: str = "fake",
                 key: str = "sk-fake-1234567890") -> ProviderConfig:
    return ProviderConfig(name, protocol, f"{name}-model", "http://fake.test", key, thinking)
