import asyncio
from pathlib import Path

import pytest
from rich.text import Text
from textual.app import App
from textual.widgets import OptionList

from mycoder.config import AppConfig
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta
from mycoder.providers.errors import (
    AuthError,
    RateLimitError,
    ServerError,
    StreamInterruptedError,
)
from mycoder.tui.app import MyCoderApp
from mycoder.tui.banner import YHY_ART
from mycoder.tui.select_provider import ProviderSelectScreen
from mycoder.tui.widgets import (
    PLACEHOLDER,
    AssistantMessage,
    Banner,
    PromptInput,
    ReadyLine,
    StatusBar,
    UserMessage,
)
from tests.conftest import HANG, provider_cfg

SIZE = (100, 40)
CWD = Path("D:/work/demo")


class DummyClient:
    closed = False

    async def aclose(self):
        self.closed = True


def make_app(*names: str) -> MyCoderApp:
    config = AppConfig([provider_cfg(n) for n in (names or ("fake",))])
    return MyCoderApp(config, client_factory=DummyClient, cwd=CWD)


def plain(widget) -> str:
    content = widget.content
    return content.plain if isinstance(content, Text) else str(content)


async def wait_for(pilot, predicate, timeout=3.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached")
        await pilot.pause(0.01)


async def submit(pilot, text: str):
    app = pilot.app
    app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause()


async def wait_idle(pilot):
    await wait_for(pilot, lambda: not pilot.app.busy)
    await pilot.pause()


# ---- R12: provider select screen ----

class SelectHarness(App):
    def __init__(self, providers):
        super().__init__()
        self.providers = providers
        self.chosen = []

    def on_mount(self):
        self.push_screen(ProviderSelectScreen(self.providers), callback=self.chosen.append)


async def test_select_second():
    providers = [provider_cfg("a"), provider_cfg("b")]
    app = SelectHarness(providers)
    async with app.run_test() as pilot:
        options = app.screen.query_one(OptionList)
        assert options.option_count == 2
        first = str(options.get_option_at_index(0).prompt)
        assert "a" in first and "a-model" in first
        await pilot.press("down", "enter")
        await pilot.pause()
        assert app.chosen == [providers[1]]


async def test_select_escape_quits():
    app = SelectHarness([provider_cfg("a"), provider_cfg("b")])
    async with app.run_test() as pilot:
        await pilot.press("escape")
        await pilot.pause()
    assert app.chosen == []
    assert not app.is_running


# ---- R13: layout and activation ----

async def test_single_provider_starts_directly(fake_protocol):
    app = make_app("solo")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert not isinstance(app.screen, ProviderSelectScreen)
        assert app.conversation is not None
        bar = app.query_one(StatusBar)
        assert plain(bar.query_one("#status-provider")) == "solo"
        assert plain(bar.query_one("#status-model")) == "solo-model"
        assert app.focused is app.prompt
    assert app._client.closed


async def test_multiple_providers_pick(fake_protocol):
    app = make_app("a", "b")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        assert app.conversation is None
        await pilot.press("down", "enter")
        await pilot.pause()
        assert not isinstance(app.screen, ProviderSelectScreen)
        assert app.provider_config.name == "b"
        assert plain(app.query_one("#status-provider")) == "b"


async def test_layout(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        banner = plain(app.query_one(Banner))
        assert YHY_ART.splitlines()[0] in banner
        assert "mycoder v" in banner
        assert str(CWD) in banner
        assert "Enter 发送" in plain(app.query_one(ReadyLine))
        assert str(app.query_one(PromptInput).placeholder) == PLACEHOLDER
        assert app.query_one(StatusBar)


# ---- R14: submit, busy, exit, scrolling ----

async def test_submit_streams_and_renders(fake_protocol):
    fake_protocol.script[:] = [TextDelta("**你好**"), TextDelta("，我是 mycoder")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "你好")
        await wait_idle(pilot)
        users = app.query(UserMessage)
        assert [u.text for u in users] == ["你好"]
        view = app.query_one(AssistantMessage)
        assert view.buffer == "**你好**，我是 mycoder"
        assert view.rendered_markdown
        assert not app.busy
        assert app.prompt.text == ""


async def test_busy_blocks_submit(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "第一条")
        assert app.busy
        await submit(pilot, "第二条")
        assert len(app.query(UserMessage)) == 1
        assert app.prompt.text == "第二条"
        assert len(fake_protocol.requests) == 1


async def test_exit_command(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "/exit")
    assert not app.is_running
    assert fake_protocol.requests == []


@pytest.mark.parametrize("script", [[TextDelta("x")], [HANG], [TextDelta("流式中"), HANG]],
                         ids=["idle", "waiting", "streaming"])
async def test_ctrl_c_quits(fake_protocol, script):
    fake_protocol.script[:] = script
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "hi")
        if script == [TextDelta("x")]:
            await wait_idle(pilot)
        await pilot.press("ctrl+c")
        await pilot.pause()
    assert not app.is_running


async def test_other_slash_is_message(fake_protocol):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "/help")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[0]
        assert messages == [ChatMessage("user", "/help")]


async def test_timer_shows_imagining(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: "Imagining…" in plain(view.timer))


# ---- R15: errors, context, thinking, scrolling ----

async def test_error_then_recover(fake_protocol):
    fake_protocol.script[:] = [TextDelta("半截"), AuthError("HTTP 401：bad key", 401)]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "first")
        await wait_idle(pilot)
        view = app.query_one(AssistantMessage)
        assert view.error.has_class("visible")
        assert "认证失败" in plain(view.error)
        fake_protocol.script[:] = [TextDelta("ok")]
        await submit(pilot, "second")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[-1]
        assert messages == [ChatMessage("user", "second")]
        last = app.query(AssistantMessage).last()
        assert not last.error.has_class("visible")


@pytest.mark.parametrize(("error", "title"), [
    (RateLimitError("HTTP 429"), "请求被限流"),
    (ServerError("HTTP 500"), "服务端错误"),
    (StreamInterruptedError("连接断开"), "回复中途断开"),
])
async def test_error_titles(fake_protocol, error, title):
    fake_protocol.script[:] = [error]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        await wait_idle(pilot)
        assert title in plain(app.query_one(AssistantMessage).error)


async def test_multi_turn_context(fake_protocol):
    fake_protocol.script[:] = [TextDelta("记住了")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "我叫小明")
        await wait_idle(pilot)
        await submit(pilot, "我叫什么")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[1]
        assert messages == [
            ChatMessage("user", "我叫小明"),
            ChatMessage("assistant", "记住了"),
            ChatMessage("user", "我叫什么"),
        ]


async def test_thinking_hidden(fake_protocol):
    fake_protocol.script[:] = [ThinkingDelta("秘密思考"), TextDelta("公开答案")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        await wait_idle(pilot)
        view = app.query_one(AssistantMessage)
        assert view.buffer == "公开答案"
        screen_text = app.export_screenshot()
        assert "秘密思考" not in screen_text
        assert "公开答案" in screen_text


async def test_scroll_not_forced_when_reading_up(fake_protocol):
    gate = asyncio.Event()
    first = [TextDelta(f"第 {i} 行\n\n") for i in range(60)]
    more = [TextDelta(f"后续 {i}\n\n") for i in range(30)]

    from tests.conftest import FakeProvider

    class GatedProvider(FakeProvider):
        async def stream_chat(self, system, messages, *, thinking, tools=()):
            for item in first:
                yield item
                await asyncio.sleep(0)
            await gate.wait()
            for item in more:
                yield item
                await asyncio.sleep(0)

    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.conversation.provider = GatedProvider(app.conversation.provider.config)
        await submit(pilot, "长回复")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: view.buffer.count("第") == 60)
        await pilot.pause(0.1)
        assert app.chat.max_scroll_y > 0
        assert app.chat.scroll_y > 0  # it followed while at the bottom
        app.chat.scroll_home(animate=False)
        await pilot.pause(0.1)
        assert app.chat.scroll_y == 0
        gate.set()
        await wait_idle(pilot)
        await pilot.pause(0.1)
        assert app.chat.scroll_y == 0
