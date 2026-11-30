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


@pytest.fixture(autouse=True)
def _isolated_teams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ch15: an app built by a test never touches the real ~/.mycoder/teams."""
    monkeypatch.setattr("mycoder.team.manager.default_teams_dir",
                        lambda: tmp_path / ".mycoder-teams")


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


class FakeProvider(Provider):
    """Plays back a script: events are yielded, exceptions raised, callables called,
    HANG blocks forever. Records every request it receives as (system, messages, thinking),
    the tool names offered with it in ``tool_names`` and its reminder in ``reminders``.
    A script item that is a list is used as the script of one request (request i plays
    ``script[i]``) when ``per_request``."""

    def __init__(self, config: ProviderConfig, client: Any = None,
                 script: list[Any] | None = None,
                 script_fn: Callable[[int], list[Any]] | None = None) -> None:
        super().__init__(config, client)
        self.script = list(script or [])
        self.per_request = False
        self.script_fn = script_fn  # when set, request i plays script_fn(i)
        self.requests: list[tuple[str, list, bool]] = []
        self.tool_names: list[list[str]] = []
        self.reminders: list[str] = []

    async def stream_chat(self, system, messages, *, thinking, tools=(), reminder=""):
        index = len(self.requests)
        self.requests.append((system, list(messages), thinking))
        self.tool_names.append([t.name for t in tools])
        self.reminders.append(reminder)
        script = self.script
        if self.script_fn is not None:
            script = self.script_fn(index)
        elif self.per_request:
            script = script[index] if index < len(script) else []
        for item in script:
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


# ---- agent helpers ----

def calls_event(*items: tuple[str, str, str]):
    """ToolCallsEvent from (id, name, arguments) triples."""
    from mycoder.providers.base import ToolCall, ToolCallsEvent

    return ToolCallsEvent(tuple(ToolCall(i, n, a) for i, n, a in items))


async def run_events(turn, answer=None, timeout: float = 10.0) -> list:
    """All events of a turn. ``answer`` (a Choice, or a callable taking the event and
    returning one) answers approval prompts; an unexpected prompt fails the test instead
    of hanging it."""
    from mycoder.agent import ApprovalRequested

    async def collect() -> list:
        out = []
        async for ev in turn.events():
            out.append(ev)
            if isinstance(ev, ApprovalRequested):
                if answer is None:
                    turn.cancel()
                    raise AssertionError(f"unexpected approval for {ev.display_name}")
                choice = answer(ev) if callable(answer) else answer
                ev.future.set_result(choice)
        return out

    return await asyncio.wait_for(collect(), timeout)


def engine_for(root: Path, home: Path | None = None):
    """A permission engine for project ``root`` that ignores the real ~/.mycoder."""
    from mycoder.permission import PermissionEngine

    return PermissionEngine.load(root, home=home or (root.parent / f"{root.name}-home"))


def bypass_engine(root: Path):
    """An engine with no settings files that starts in bypassPermissions mode: for the
    ch02-ch05 app tests, which are not about permissions."""
    from mycoder.permission import Mode, PermissionEngine
    from mycoder.permission.settings import LoadedSettings

    return PermissionEngine(root, [LoadedSettings("local", root / "none.yaml",
                                                  default_mode=Mode.BYPASS)])


def kinds(events) -> list[str]:
    return [type(e).__name__ for e in events]


# ---- Fake tool for registry / agent tests ----

class FakeTool:
    """Factory for Tool subclasses with scripted behaviour. ``result`` may be a ToolResult,
    an exception instance (raised) or a float (sleep that many seconds, then succeed)."""

    @staticmethod
    def make(name: str = "fake", display: str = "Fake", key: str = "path",
             required: tuple[str, ...] = (), props: dict | None = None,
             result: Any = None, timeout: float = 30.0, read_only: bool = False):
        from mycoder.tools.base import Tool, ToolResult

        class _Fake(Tool):
            description = f"fake tool {name}"
            parameters = {
                "type": "object",
                "properties": props if props is not None else {key: {"type": "string"}},
                "required": list(required),
            }
            key_param = key

            def __init__(self) -> None:
                self.calls: list[dict] = []

            async def run(self, args, ctx):
                self.calls.append(dict(args))
                if isinstance(result, BaseException):
                    raise result
                if isinstance(result, (int, float)):
                    await asyncio.sleep(result)
                    return ToolResult("slept", summary="slept")
                return result or ToolResult(f"{name} ok", summary=f"{name} ok")

        _Fake.name = name
        _Fake.display_name = display
        _Fake.timeout = timeout
        _Fake.read_only = read_only
        return _Fake()


@pytest.fixture
def fake_protocol():
    from mycoder.providers import registry

    backend = FakeBackend()
    registry.register_protocol("fake", backend.factory)
    yield backend
    registry._REGISTRY.pop("fake", None)
