import asyncio
from pathlib import Path

import pytest
from rich.text import Text
from textual.app import App
from textual.widgets import OptionList

from mycoder import __version__
from mycoder.agent.loop import CANCELLED_RESULT, Mode
from mycoder.config import AppConfig
from mycoder.prompt import EXECUTE_DIRECTIVE, build_system_prompt, plan_reminder
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta, UsageEvent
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
    ModeNotice,
    PromptInput,
    ReadyLine,
    StatusBar,
    StopNotice,
    UserMessage,
)
from tests.conftest import HANG, bypass_engine, calls_event, provider_cfg

SIZE = (100, 40)
CWD = Path("D:/work/demo")


class DummyClient:
    closed = False

    async def aclose(self):
        self.closed = True


def make_app(*names: str) -> MyCoderApp:
    config = AppConfig([provider_cfg(n) for n in (names or ("fake",))])
    return MyCoderApp(config, client_factory=DummyClient, cwd=CWD,
                     permissions=bypass_engine(CWD))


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
        assert app.agent is not None
        bar = app.query_one(StatusBar)
        assert not bar.query("#status-provider")
        assert plain(bar.query_one("#status-model")) == "solo-model"
        assert app.focused is app.prompt
    assert app._client.closed


async def test_multiple_providers_pick(fake_protocol):
    app = make_app("a", "b")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        assert app.agent is None
        await pilot.press("down", "enter")
        await pilot.pause()
        assert not isinstance(app.screen, ProviderSelectScreen)
        assert app.provider_config.name == "b"
        assert plain(app.query_one("#status-model")) == "b-model"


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


async def test_ctrl_c_quits_when_idle(fake_protocol):
    fake_protocol.script[:] = [TextDelta("x")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "hi")
        await wait_idle(pilot)
        await pilot.press("ctrl+c")
        await pilot.pause()
    assert not app.is_running


async def test_other_slash_is_message(fake_protocol):
    # ch08 F8-3: an unknown /name is a command error; slash text that is not /name is sent.
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "/nope")
        await pilot.pause()
        assert fake_protocol.requests == []
        assert plain(app.query(ModeNotice).last()).startswith("未知命令 /nope")
        await submit(pilot, "/etc/hosts 是什么")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[0]
        assert messages == [ChatMessage("user", "/etc/hosts 是什么")]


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
        async def stream_chat(self, system, messages, *, thinking, tools=(), reminder=""):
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
        app.agent.provider = GatedProvider(app.agent.provider.config)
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


# ---- ch04 T17: Esc / Ctrl+C ----

def scripted(app, *requests):
    provider = app.agent.provider
    provider.per_request = True
    provider.script = list(requests)
    return provider


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_key_cancels_running_turn(fake_protocol, key):
    fake_protocol.script[:] = [TextDelta("流式中"), HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "hi")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: "流式中" in view.buffer)
        await pilot.press(key)
        await wait_for(pilot, lambda: not app.busy, timeout=1.0)
        await pilot.pause()
        [notice] = view.query(StopNotice)
        assert plain(notice) == "⚠ 已取消"
        assert app.is_running
        assert app.agent.history == []  # the half reply of the first iteration is dropped

        fake_protocol.script[:] = [TextDelta("好的")]
        await submit(pilot, "继续")
        await wait_idle(pilot)
        assert app.query(AssistantMessage).last().buffer == "好的"
        assert fake_protocol.requests[-1][1] == [ChatMessage("user", "继续")]


async def test_escape_when_idle_does_nothing(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert app.is_running
        assert not app.query(StopNotice)


async def test_escape_still_closes_provider_select(fake_protocol):
    app = make_app("a", "b")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        await pilot.press("escape")
        await pilot.pause()
    assert not app.is_running


async def test_escape_stops_a_long_command(fake_protocol, tmp_path):
    import sys
    import time

    command = "Start-Sleep 30" if sys.platform == "win32" else "sleep 30"
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=tmp_path,
                     permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [calls_event(("b1", "bash", f'{{"command": "{command}"}}'))],
                 [TextDelta("不会到这里")])
        await submit(pilot, "睡一会")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.tool_lines) == 1)
        await pilot.pause(0.5)  # let the shell start
        t0 = time.monotonic()
        await pilot.press("escape")
        await wait_for(pilot, lambda: not app.busy, timeout=2.0)
        assert time.monotonic() - t0 < 1.5
        await pilot.pause()
        [line] = view.tool_lines
        assert line.result is not None and line.result.is_error
        assert "已取消" in line.plain
        assert [m.content for m in app.agent.history if m.role == "tool"] == [CANCELLED_RESULT]


# ---- ch04 T18: /plan and /do ----

async def test_plan_without_task_only_switches(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "/plan")
        await pilot.pause()
        assert app.mode is Mode.PLAN
        assert "PLAN" in plain(app.query_one("#status-mode"))
        [notice] = app.query(ModeNotice)
        assert "计划模式" in plain(notice)
        assert fake_protocol.requests == []
        assert not app.query(UserMessage)


async def test_plan_then_do(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = scripted(app, [TextDelta("计划：1. …")], [TextDelta("开始执行")])
        await submit(pilot, "/plan 给项目加日志")
        await wait_idle(pilot)
        plan_system, messages, _ = provider.requests[0]
        assert provider.tool_names[0] == ["read_file", "glob", "grep"]
        assert provider.reminders[0] == plan_reminder(1)
        assert messages[-1] == ChatMessage("user", "给项目加日志")
        assert app.query(UserMessage).last().text == "给项目加日志"

        await submit(pilot, "/do")
        await wait_idle(pilot)
        assert app.mode is Mode.DEFAULT
        assert "PLAN" not in plain(app.query_one("#status-mode"))
        system, messages, _ = provider.requests[1]
        assert len(provider.tool_names[1]) == 6
        assert system == plan_system  # same system prompt in both modes (cache prefix kept)
        assert provider.reminders[1] == ""
        assert messages[-1] == ChatMessage("user", EXECUTE_DIRECTIVE)
        assert app.query(UserMessage).last().text == "/do"
        assert [plain(n) for n in app.query(ModeNotice)][-1] == "已切回 default 模式"


async def test_system_prompt_and_environment_snapshot(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=tmp_path,
                     permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "第一条")
        await wait_idle(pilot)
        (tmp_path / "changed.txt").write_text("x", encoding="utf-8")
        await submit(pilot, "第二条")
        await wait_idle(pilot)
        first, second = (r[0] for r in fake_protocol.providers[0].requests)
        assert first == second  # gathered once per session, byte-identical afterwards
        assert first.stable == build_system_prompt()
        env = first.environment
        assert f"- 工作目录：{tmp_path}" in env
        assert f"- 模型：{provider_cfg('fake').model}" in env
        assert f"- mycoder 版本：{__version__}" in env
        assert "git：" not in env  # tmp_path is not a git repository


async def test_cache_hits_not_shown_in_status_bar(fake_protocol):
    fake_protocol.script[:] = [TextDelta("ok"), UsageEvent(100, 10, 90)]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        await wait_idle(pilot)
        assert plain(app.query_one("#status-usage")).strip() == "↑100 ↓10"


async def test_plan_mode_persists_across_turns(fake_protocol):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "/plan")
        await submit(pilot, "第一条")
        await wait_idle(pilot)
        await submit(pilot, "第二条")
        await wait_idle(pilot)
        names = fake_protocol.providers[0].tool_names
        assert names == [["read_file", "glob", "grep"]] * 2


async def test_plan_rejected_while_busy(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        assert app.busy
        await submit(pilot, "/plan")
        assert app.mode is Mode.BYPASS
        # ch10 F9: a UI command while busy is refused with a notice, not handed back.
        assert app.prompt.text == ""
        assert [plain(n) for n in app.query(ModeNotice)] == ["请等待当前任务完成"]


# ---- ch04 T19: usage, progress, tool line order ----

async def test_usage_accumulates_in_status_bar(fake_protocol, tmp_path):
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=tmp_path,
                     permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [calls_event(("r", "read_file", '{"path": "a.txt"}')), UsageEvent(100, 10)],
                 [TextDelta("完成"), UsageEvent(150, 20)],
                 [TextDelta("再来"), UsageEvent(300, 5)])
        await submit(pilot, "q")
        await wait_idle(pilot)
        assert plain(app.query_one("#status-usage")).strip() == "↑250 ↓30"
        await submit(pilot, "q2")
        await wait_idle(pilot)
        assert plain(app.query_one("#status-usage")).strip() == "↑550 ↓35"


async def test_timer_shows_iteration_number(fake_protocol, tmp_path):
    (tmp_path / "a.txt").write_text("x\n", encoding="utf-8")
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=tmp_path,
                     permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = scripted(app, [calls_event(("r", "read_file", '{"path": "a.txt"}'))],
                            [TextDelta("第二轮"), HANG])
        await submit(pilot, "q")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: "第 2 轮" in plain(view.timer))
        provider.script[1] = [TextDelta("x")]
        app.turn.cancel()
        await wait_idle(pilot)
        assert "轮" not in plain(view.timer)


async def test_concurrent_tool_lines_keep_call_order(fake_protocol, tmp_path):
    from mycoder.tools import ToolRegistry
    from tests.conftest import FakeTool

    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=tmp_path,
                     permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        reg = ToolRegistry()
        reg.register(FakeTool.make("slow", "Slow", result=0.3, read_only=True))
        reg.register(FakeTool.make("fast", "Fast", result=0.01, read_only=True))
        app.agent.registry = reg
        scripted(app, [calls_event(("s", "slow", "{}"), ("f", "fast", "{}"))], [TextDelta("ok")])
        await submit(pilot, "q")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.tool_lines) == 2)
        await wait_for(pilot, lambda: view.tool_lines[1].result is not None)
        assert view.tool_lines[0].result is None  # fast finished first, slow still running
        await wait_idle(pilot)
        assert [line.plain.split("\n")[0] for line in view.tool_lines] == ["● Slow()", "● Fast()"]
