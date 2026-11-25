"""Slash commands in the app: ch08 /compact and notices, ch10 built-ins and busy rules."""

import json

from mycoder.command import HELP_HEADER, REVIEW_DIRECTIVE, WAIT_FOR_TURN
from mycoder.permission import Mode
from mycoder.prompt import EXECUTE_DIRECTIVE
from mycoder.providers.base import ChatMessage, TextDelta, ToolCall, UsageEvent
from mycoder.tui.widgets import (
    AUTO_DISABLED,
    READY_TEXT,
    AssistantMessage,
    Banner,
    ModeNotice,
    ReadyLine,
    StopNotice,
    UserMessage,
)
from tests.conftest import HANG
from tests.test_tui import SIZE, make_app, plain, submit, wait_for, wait_idle

SUMMARY = [TextDelta("<analysis>x</analysis><summary>之前的工作</summary>"), UsageEvent(700, 60)]
COMMAND_NAMES = ["/clear", "/compact", "/do", "/exit", "/help", "/memory", "/permission",
                 "/plan", "/resume", "/review", "/session", "/status"]


def long_history(n=4, size=20_000):
    out = []
    for i in range(n):
        out += [ChatMessage("user", "q" * size),
                ChatMessage("assistant", "", tool_calls=(ToolCall(f"h{i}", "glob", "{}"),)),
                ChatMessage("tool", "r" * size, tool_call_id=f"h{i}"),
                ChatMessage("assistant", f"done {i}")]
    return out


def notices(app) -> list[str]:
    return [plain(n) for n in app.query(ModeNotice)]


def test_ready_text_only_mentions_help():
    assert "/help" in READY_TEXT
    assert not any(name in READY_TEXT for name in COMMAND_NAMES if name != "/help")


# ---- parsing and errors ----

async def test_unknown_command(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/foo 参数")
        assert notices(app)[-1] == "未知命令 /foo，输入 /help 查看可用命令"
        assert fake_protocol.requests == []
        assert not app.busy and len(app.query(UserMessage)) == 0


async def test_no_args_command_with_args(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        for name in ("do", "exit", "resume", "status", "clear"):
            await submit(pilot, f"/{name} x")
            assert notices(app)[-1] == f"/{name} 不接受参数"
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


# ---- local commands ----

async def test_help_and_aliases(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        outputs = []
        for text in ("/help", "/h", "/HELP"):
            await submit(pilot, text)
            outputs.append(notices(app)[-1])
        lines = outputs[0].splitlines()
        assert lines[0] == HELP_HEADER
        assert [x.split()[0] for x in lines[1:]] == COMMAND_NAMES
        assert outputs[0] == outputs[1] == outputs[2]
        assert fake_protocol.requests == [] and app.agent.history == []


async def test_status_matches_the_app(fake_protocol):
    fake_protocol.script[:] = [TextDelta("好"), UsageEvent(120, 7)]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "你好")
        await wait_idle(pilot)
        requests = len(fake_protocol.requests)
        await submit(pilot, "/status")
        lines = notices(app)[-1].splitlines()
        assert [x.split()[0] for x in lines] == ["模式", "Token", "工具", "记忆", "模型", "目录"]
        assert lines[0].endswith(app.mode.value)
        assert lines[1].endswith("输入 120 · 输出 7")
        assert lines[2].split()[-1] == str(len(app.agent.registry.names()))
        assert lines[3].endswith("0 条")
        assert lines[4].endswith("fake-model") and lines[5].endswith(str(app.cwd))
        assert len(fake_protocol.requests) == requests
        assert len(app.agent.history) == 2


async def test_permission_follows_mode(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/permission")
        first = notices(app)[-1]
        await pilot.press("shift+tab")
        await submit(pilot, "/permission")
        assert first == f"当前权限模式：{Mode.BYPASS.value}"  # make_app uses bypass
        assert notices(app)[-1] == f"当前权限模式：{Mode.BYPASS.next().value}"


async def test_memory_without_files(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/memory")
        assert notices(app)[-1] == "没有已加载的记忆文件"


async def test_memory_lists_files(fake_protocol, tmp_path):
    from datetime import datetime

    from mycoder.config import AppConfig
    from mycoder.memory import Level, MemoryManager
    from mycoder.tui.app import MyCoderApp
    from tests.conftest import bypass_engine, provider_cfg
    from tests.test_memory import create
    from tests.test_tui import DummyClient

    (tmp_path / "MYCODER.md").write_text("规则", encoding="utf-8")
    memory = MemoryManager(tmp_path / "p", tmp_path / "u")
    memory.stores[Level.USER].apply([create()], datetime.now().astimezone())
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                     cwd=tmp_path, permissions=bypass_engine(tmp_path), memory=memory,
                     instruction_files=[tmp_path / "MYCODER.md", tmp_path / "missing.md"])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/memory")
        lines = notices(app)[-1].splitlines()
        assert lines[:2] == ["项目指令：", f"  {tmp_path / 'MYCODER.md'}"]
        assert lines[2].startswith("用户笔记（")
        assert lines[3:] == ["  MEMORY.md", "  user_preference_terse.md"]
        await submit(pilot, "/status")
        assert notices(app)[-1].splitlines()[3].endswith("1 条")


# ---- UI and prompt commands ----

async def test_plan_and_do_unchanged(fake_protocol):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/plan")
        assert app.mode is Mode.PLAN
        assert notices(app)[-1] == "已进入计划模式：只开放只读工具，输入 /do 开始执行"
        assert fake_protocol.requests == []
        await submit(pilot, "/do")
        await wait_idle(pilot)
        assert app.mode is Mode.DEFAULT and "已切回 default 模式" in notices(app)
        assert app.query(UserMessage).last().text == "/do"
        assert fake_protocol.requests[-1][1][-1].content == EXECUTE_DIRECTIVE
        await submit(pilot, "/plan 给项目加日志")
        await wait_idle(pilot)
        assert app.mode is Mode.PLAN
        assert fake_protocol.requests[-1][1][-1].content == "给项目加日志"


async def test_review(fake_protocol, tmp_path):
    from tests.test_tui_resume import make_app as persistent_app

    fake_protocol.script[:] = [TextDelta("看起来不错")]
    app = persistent_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/review")
        await wait_idle(pilot)
        assert app.query(UserMessage).last().text == "/review"
        sent = fake_protocol.requests[-1][1][-1].content
        assert sent == REVIEW_DIRECTIVE and "审查" in sent
        path = app.agent.runtime.session_dir / "conversation.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["role"] == "user" and "审查" in rows[0]["content"]


async def test_clear_starts_a_new_session(fake_protocol, tmp_path):
    from mycoder.tui.resume import ResumeScreen
    from tests.test_tui_resume import make_app as persistent_app

    app = persistent_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        fake_protocol.script[:] = [TextDelta("第一次回答"), UsageEvent(100, 10)]
        await submit(pilot, "第一个问题")
        await wait_idle(pilot)
        old_id = app.agent.runtime.session_id
        old_path = app.agent.runtime.session_dir / "conversation.jsonl"
        old_text = old_path.read_text(encoding="utf-8")
        await submit(pilot, "/clear")
        new_id = app.agent.runtime.session_id
        assert new_id != old_id and app.agent.history == []
        assert notices(app)[-1] == f"已开始新会话 {new_id}"
        assert app.status.input_tokens == app.status.output_tokens == 0
        assert [type(w) for w in app.chat.children][:2] == [Banner, ReadyLine]
        assert not app.query(UserMessage) and not app.query(AssistantMessage)
        assert old_path.read_text(encoding="utf-8") == old_text
        assert not app.agent.runtime.session_dir.exists()  # created lazily
        fake_protocol.script[:] = [TextDelta("第二次回答")]
        await submit(pilot, "第二个问题")
        await wait_idle(pilot)
        assert [m.content for m in fake_protocol.requests[-1][1]] == ["第二个问题"]
        await submit(pilot, "/resume")
        await pilot.pause()
        assert isinstance(app.screen, ResumeScreen)
        assert [s.session_id for s in app.screen.shown] == [old_id]
        await pilot.press("escape")
        await submit(pilot, "/new")
        assert app.agent.runtime.session_id not in (old_id, new_id)


async def test_session_command(fake_protocol, tmp_path):
    from tests.test_tui_resume import make_app as persistent_app

    app = persistent_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/session")
        first = notices(app)[-1]
        assert app.agent.runtime.session_id in first and first.endswith("（尚未写入）")
        fake_protocol.script[:] = [TextDelta("hi")]
        await submit(pilot, "你好")
        await wait_idle(pilot)
        await submit(pilot, "/session")
        assert notices(app)[-1].endswith("conversation.jsonl")


async def test_exit_and_quit(fake_protocol):
    for text in ("/exit", "/quit"):
        app = make_app()
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await submit(pilot, text)
            await pilot.pause()
            assert not app.is_running


# ---- busy ----

async def test_busy_rules(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "hi")
        assert app.busy
        await submit(pilot, "/status")
        assert notices(app)[-1].startswith("模式")
        for text in ("/clear", "/review", "/resume", "/compact", "/plan", "/do"):
            await submit(pilot, text)
            assert notices(app)[-1] == WAIT_FOR_TURN
            assert app.prompt.text == ""
        assert len(app.query(UserMessage)) == 1 and app.busy
        await submit(pilot, "普通消息")
        assert app.prompt.text == "普通消息"  # handed back, as before
        app.prompt.text = ""
        await pilot.press("escape")
        await wait_idle(pilot)


async def test_exit_while_busy(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "hi")
        turn = app.turn
        assert turn is not None
        await submit(pilot, "/exit")
        await pilot.pause()
        assert not app.is_running


# ---- /compact (ch08) ----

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
