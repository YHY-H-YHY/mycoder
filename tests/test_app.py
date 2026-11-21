import asyncio
import io
import signal

import pytest
from rich.console import Console

from mycoder.app import App
from mycoder.config import AppConfig
from mycoder.providers import registry as proto_registry
from mycoder.providers.base import TextDelta
from mycoder.session import SessionStore
from tests.conftest import HANG, FakeProvider, provider_cfg


class ScriptedInput:
    def __init__(self, *lines):
        self.lines = list(lines)

    async def read(self):
        await asyncio.sleep(0)
        return self.lines.pop(0) if self.lines else None


SCRIPT: list = []


class ScriptedProvider(FakeProvider):
    def __init__(self, config, client=None):
        super().__init__(config, client, script=SCRIPT)


@pytest.fixture
def setup(tmp_path):
    proto_registry.register_protocol("fake", ScriptedProvider)
    cfg = provider_cfg("fake")
    config = AppConfig(default="fake", providers={"fake": cfg})
    store = SessionStore(tmp_path)
    console = Console(file=io.StringIO(), force_terminal=False, width=100, color_system=None)
    yield config, store, console
    proto_registry._REGISTRY.pop("fake", None)
    SCRIPT.clear()


def make_app(setup, *lines):
    config, store, console = setup
    return App(config, store.new_session("fake"), "fake", store, console, ["注意事项"],
               input_reader=ScriptedInput(*lines))


async def test_chat_then_exit(setup, tmp_path):
    SCRIPT[:] = [TextDelta("你好！")]
    app = make_app(setup, "你好", "/exit")
    assert await app.run() == 0
    items, _ = setup[1].list_recent()
    assert len(items) == 1
    assert len(items[0].session.messages) == 2
    out = setup[2].file.getvalue()
    assert "注意事项" in out
    assert "你好！" in out


async def test_ctrl_d_exits(setup):
    app = make_app(setup)  # reader returns None immediately
    assert await app.run() == 0


async def test_sigint_interrupts_turn(setup):
    def fire():
        signal.raise_signal(signal.SIGINT)

    SCRIPT[:] = [TextDelta("partial"), fire, HANG]
    before = signal.getsignal(signal.SIGINT)
    app = make_app(setup, "长问题", "/exit")
    assert await asyncio.wait_for(app.run(), timeout=10) == 0
    items, _ = setup[1].list_recent()
    last = items[0].session.messages[-1]
    assert last.content == "partial"
    assert last.interrupted is True
    assert signal.getsignal(signal.SIGINT) is before
    assert "（已中断）" in setup[2].file.getvalue()
