import io

import httpx
import pytest
from rich.console import Console

from mycoder.commands import CommandContext, Outcome, build_default_registry
from mycoder.config import AppConfig
from mycoder.conversation import Conversation
from mycoder.providers import registry as proto_registry
from mycoder.session import SessionStore
from tests.conftest import FakeProvider, provider_cfg

KEY_A = "sk-aaaa-1234567890"
KEY_B = "sk-bbbb-0987654321"


@pytest.fixture
def fake_protocol():
    proto_registry.register_protocol("fake", FakeProvider)
    yield
    proto_registry._REGISTRY.pop("fake", None)


@pytest.fixture
def ctx(tmp_path, fake_protocol):
    a = provider_cfg("a", thinking=False, key=KEY_A)
    b = provider_cfg("b", thinking=True, key=KEY_B)
    config = AppConfig(default="a", providers={"a": a, "b": b})
    store = SessionStore(tmp_path)
    conv = Conversation(store.new_session("a"), FakeProvider(a), store)
    console = Console(file=io.StringIO(), force_terminal=False, width=100, color_system=None)
    return CommandContext(conv, config, httpx.AsyncClient(), console)


def out(ctx):
    return ctx.console.file.getvalue()


REG = build_default_registry()


def test_is_command():
    assert REG.is_command("  /x")
    assert REG.is_command("/help")
    assert not REG.is_command("x/")
    assert not REG.is_command("hello")


# ---- T26 ----

def test_help(ctx):
    assert REG.dispatch(ctx, "/help") is Outcome.CONTINUE
    text = out(ctx)
    for name in ("/provider", "/thinking", "/clear", "/help", "/exit", "Alt+Enter"):
        assert name in text


def test_exit(ctx):
    assert REG.dispatch(ctx, "/exit") is Outcome.EXIT


def test_unknown(ctx):
    assert REG.dispatch(ctx, "/foo") is Outcome.CONTINUE
    assert "未知命令 /foo" in out(ctx)
    assert "/help" in out(ctx)


# ---- T27 ----

def test_provider_list(ctx):
    REG.dispatch(ctx, "/provider")
    text = out(ctx)
    assert "a-model" in text and "b-model" in text
    assert "sk-****7890" in text
    assert KEY_A not in text and KEY_B not in text
    assert "●" in text


def test_provider_switch(ctx):
    REG.dispatch(ctx, "/provider b")
    assert ctx.conversation.provider.config.name == "b"
    assert ctx.conversation.thinking is True
    assert "已切换到 b" in out(ctx)


def test_provider_unknown(ctx):
    REG.dispatch(ctx, "/provider nope")
    assert "a, b" in out(ctx)
    assert ctx.conversation.provider.config.name == "a"


def test_thinking_toggle(ctx, home):
    cfg_file = home / "config.yaml"
    home.mkdir(parents=True)
    cfg_file.write_text("unchanged", encoding="utf-8")
    REG.dispatch(ctx, "/thinking on")
    assert ctx.conversation.thinking is True
    REG.dispatch(ctx, "/thinking off")
    assert ctx.conversation.thinking is False
    assert cfg_file.read_text(encoding="utf-8") == "unchanged"


def test_thinking_status_and_usage(ctx):
    REG.dispatch(ctx, "/thinking")
    assert "thinking：关" in out(ctx)
    REG.dispatch(ctx, "/thinking maybe")
    assert "/thinking on|off" in out(ctx)


def test_clear(ctx):
    old = ctx.conversation.session.id
    REG.dispatch(ctx, "/clear")
    assert ctx.conversation.session.id != old
    assert "新会话" in out(ctx)
