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


def provider_cfg(name: str = "fake", thinking: bool = False, protocol: str = "fake",
                 key: str = "sk-fake-1234567890", base_url: str | None = None,
                 model: str | None = None) -> ProviderConfig:
    return ProviderConfig(name, protocol, model or f"{name}-model", key, base_url, thinking)


# ---- Fakes for conversation / TUI tests ----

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

    def started(self) -> None:
        self.calls.append(("started",))

    def text(self, delta: str) -> None:
        self.calls.append(("text", delta))

    def finished(self, elapsed: float) -> None:
        self.calls.append(("finished", elapsed))

    def failed(self, error, elapsed: float) -> None:
        self.calls.append(("failed", error, elapsed))

    def kinds(self) -> list[str]:
        return [c[0] for c in self.calls]


class FakeProvider(Provider):
    """Plays back a script: events are yielded, exceptions raised, callables called,
    HANG blocks forever. Records every request it receives as (system, messages, thinking)."""

    def __init__(self, config: ProviderConfig, client: Any = None,
                 script: list[Any] | None = None) -> None:
        super().__init__(config, client)
        self.script = list(script or [])
        self.requests: list[tuple[str, list, bool]] = []

    async def stream_chat(self, system, messages, *, thinking, tools=()):
        self.requests.append((system, list(messages), thinking))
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


class FakeBackend:
    """Shared state for the 'fake' protocol: tests set .script; every created provider
    is recorded in .providers."""

    def __init__(self) -> None:
        self.script: list[Any] = []
        self.providers: list[FakeProvider] = []

    def factory(self, config: ProviderConfig, client: Any) -> FakeProvider:
        provider = FakeProvider(config, client, script=self.script)
        provider.script = self.script  # share the list so tests can change it later
        self.providers.append(provider)
        return provider

    @property
    def requests(self) -> list[tuple[str, list, bool]]:
        return [r for p in self.providers for r in p.requests]


@pytest.fixture
def fake_protocol():
    from mycoder.providers import registry

    backend = FakeBackend()
    registry.register_protocol("fake", backend.factory)
    yield backend
    registry._REGISTRY.pop("fake", None)
