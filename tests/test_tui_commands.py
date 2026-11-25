"""ch08 F8 / F10: the command table, /compact in the app, compaction notices."""

import pytest

from mycoder.providers.base import ChatMessage, TextDelta, ToolCall, UsageEvent
from mycoder.tui.commands import BUILTIN_COMMANDS, help_text, parse_command
from mycoder.tui.widgets import (
    AUTO_DISABLED,
    READY_TEXT,
    AssistantMessage,
    ModeNotice,
    StopNotice,
    UserMessage,
)
from tests.conftest import HANG
from tests.test_tui import SIZE, make_app, plain, submit, wait_for, wait_idle

SUMMARY = [TextDelta("<analysis>x</analysis><summary>之前的工作</summary>"), UsageEvent(700, 60)]


def long_history(n=4, size=20_000):
    out = []
    for i in range(n):
        out += [ChatMessage("user", "q" * size),
                ChatMessage("assistant", "", tool_calls=(ToolCall(f"h{i}", "glob", "{}"),)),
                ChatMessage("tool", "r" * size, tool_call_id=f"h{i}"),
                ChatMessage("assistant", f"done {i}")]
    return out


# ---- parser and table ----

@pytest.mark.parametrize(("text", "name", "args"), [
    ("/plan", "plan", ""),
    ("  /plan   给项目加日志  ", "plan", "给项目加日志"),
    ("/compact", "compact", ""),
    ("/foo bar", "foo", "bar"),
    ("/Foo", "Foo", ""),
    ("/do-it_2", "do-it_2", ""),
])
def test_parse_command(text, name, args):
    parsed = parse_command(text)
    assert parsed is not None and (parsed.name, parsed.args) == (name, args)


@pytest.mark.parametrize("text", ["hello", "/", "/home/a.py 是什么", "/1abc", " ", "a /plan",
                                  "/中文"])
def test_not_a_command(text):
    assert parse_command(text) is None


def test_table_and_help():
    names = [c.name for c in BUILTIN_COMMANDS]
    assert names == sorted(names) == ["compact", "do", "exit", "plan", "resume"]
    assert parse_command("/compact").command is BUILTIN_COMMANDS[0]
    assert parse_command("/foo").command is None
    text = help_text()
    for c in BUILTIN_COMMANDS:
        assert f"/{c.name}" in text and c.description in text
    assert [c.name for c in BUILTIN_COMMANDS if c.takes_args] == ["plan"]


def test_ready_text_mentions_compact():
    assert "/compact" in READY_TEXT
    assert "/resume" in READY_TEXT


def test_resume_is_allowed_while_busy_only_as_a_notice():
    assert [c.name for c in BUILTIN_COMMANDS if c.busy_message] == ["resume"]
    assert parse_command("/resume").command.busy_message == "请等待当前任务完成"


# ---- app ----

def notices(app) -> list[str]:
    return [plain(n) for n in app.query(ModeNotice)]


async def test_unknown_command_shows_help(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/foo 参数")
        text = notices(app)[-1]
        assert text.startswith("未知命令 /foo")
        for c in BUILTIN_COMMANDS:
            assert f"/{c.name}" in text
        assert fake_protocol.requests == []
        assert not app.busy and len(app.query(UserMessage)) == 0


async def test_no_args_command_with_args(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/do x")
        assert notices(app)[-1] == "/do 不接受参数"
        await submit(pilot, "/exit now")
        assert notices(app)[-1] == "/exit 不接受参数"
        await submit(pilot, "/resume abc")
        assert notices(app)[-1] == "/resume 不接受参数"
        assert app.is_running
        assert fake_protocol.requests == []


async def test_path_is_a_normal_message(fake_protocol):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/home/a.py 是什么")
        await wait_idle(pilot)
        assert fake_protocol.requests[0][1][-1].content == "/home/a.py 是什么"


async def test_compact_command(fake_protocol):
    fake_protocol.script[:] = SUMMARY
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.agent.conversation.commit(long_history())
        await submit(pilot, "/compact")
        await wait_idle(pilot)
        assert app.query(UserMessage).last().text == "/compact"
        view = app.query(AssistantMessage).last()
        texts = [n.text for n in view.context_notices]
        assert texts[0] == "正在压缩上下文..."
        assert texts[1].startswith("已压缩，token 从 ")
        before, after = (int(x) for x in texts[1].removeprefix("已压缩，token 从 ")
                         .split(" 降至 "))
        assert before > after
        assert app.status.input_tokens == 700 and app.status.output_tokens == 60
        assert fake_protocol.providers[0].tool_names == [[]]
        assert app.agent.history[0].content.startswith("（之前的对话已被压缩")


async def test_compact_short_history(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/compact")
        await wait_idle(pilot)
        view = app.query(AssistantMessage).last()
        assert [n.text for n in view.context_notices] == ["上下文较短，无需压缩"]
        assert fake_protocol.requests == []


async def test_compact_cancel_with_esc(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        history = long_history()
        app.agent.conversation.commit(history)
        await submit(pilot, "/compact")
        view = app.query(AssistantMessage).last()
        await wait_for(pilot, lambda: len(view.context_notices) == 1)
        await pilot.press("escape")
        await wait_idle(pilot)
        assert len(view.query(StopNotice)) == 1
        assert app.agent.history == history
        fake_protocol.script[:] = [TextDelta("继续好了")]
        await submit(pilot, "继续")
        await wait_idle(pilot)
        assert app.query(AssistantMessage).last().buffer == "继续好了"


async def test_busy_rejects_commands(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "hi")
        assert app.busy
        await submit(pilot, "/compact")
        assert app.prompt.text == "/compact"
        assert len(app.query(UserMessage)) == 1
        await pilot.press("escape")
        await wait_idle(pilot)


async def test_failure_and_breaker_notices(fake_protocol):
    from mycoder.agent import CompactFailed, CompactStarted
    from mycoder.context.compact import Trigger

    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        view = AssistantMessage()
        await app.chat.mount(view)
        view.apply(CompactStarted(Trigger.EMERGENCY))
        view.apply(CompactFailed(Trigger.AUTO, "服务端错误：down", disabled=True))
        await pilot.pause()
        assert [n.text for n in view.context_notices] == [
            "上下文撞墙，自动压缩中...", "压缩失败：服务端错误：down", AUTO_DISABLED]
