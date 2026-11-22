"""Checklist scenarios run offline: MyCoderApp + fake provider + the real six tools."""

import pytest

from mycoder.agent.events import StopReason
from mycoder.agent.loop import HISTORY_NOTES
from mycoder.config import AppConfig
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta, ToolCall, ToolCallsEvent
from mycoder.providers.errors import ServerError
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import AssistantMessage, StopNotice
from tests.conftest import bypass_engine, provider_cfg
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_idle


def calls(*items):
    return ToolCallsEvent(tuple(ToolCall(i, n, a) for i, n, a in items))


@pytest.fixture
def project(tmp_path):
    (tmp_path / "README.md").write_text("# demo\n项目代号是青鸟。\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("TODO: fix\nkeep\nTODO: fix\n", encoding="utf-8")
    (tmp_path / "src" / "sub").mkdir(parents=True)
    (tmp_path / "src" / "a.py").write_text("print('a')\n", encoding="utf-8")
    (tmp_path / "src" / "sub" / "b.py").write_text("# TODO: b\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "x.py").write_text("# TODO: hidden\n", encoding="utf-8")
    return tmp_path


def make_app(cwd):
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=cwd,
                     permissions=bypass_engine(cwd))


async def start(pilot, script):
    await pilot.pause()
    provider = pilot.app.agent.provider
    provider.per_request = True
    provider.script = script
    return provider


async def test_read_and_answer(fake_protocol, project):
    app = make_app(project)
    async with app.run_test(size=SIZE) as pilot:
        provider = await start(pilot, [
            [ThinkingDelta("要读文件"), TextDelta("我先看看。"),
             calls(("c1", "read_file", '{"path": "README.md"}'),
                   ("c2", "grep", '{"pattern": "TODO", "glob": "*.py"}'))],
            [TextDelta("项目代号是**青鸟**。")],
        ])
        await submit(pilot, "这个项目的代号是什么")
        await wait_idle(pilot)

        view = app.query_one(AssistantMessage)
        assert [line.plain for line in view.tool_lines] == [
            "● Read(README.md)\n  ⎿ 读取 2 行",
            "● Grep(TODO)\n  ⎿ 1 处命中",
        ]
        assert view.rendered_markdown
        screen = app.export_screenshot()
        assert "要读文件" not in screen and "青鸟" in screen

        # the follow-up request carried both results, in call order
        _, messages, _ = provider.requests[1]
        tools = [m for m in messages if m.role == "tool"]
        assert [m.tool_call_id for m in tools] == ["c1", "c2"]
        assert "项目代号是青鸟" in tools[0].content
        assert "b.py:1:# TODO: b" in tools[1].content and ".git" not in tools[1].content
        assert provider.tool_names[0] == ["read_file", "write_file", "edit_file", "bash",
                                          "glob", "grep"]
        assert "- 工作目录：" + str(project) in provider.requests[0][0].environment


async def test_edit_ambiguous_then_retry_in_the_same_turn(fake_protocol, project):
    app = make_app(project)
    async with app.run_test(size=SIZE) as pilot:
        provider = await start(pilot, [
            [calls(("e1", "edit_file",
                    '{"path": "notes.txt", "old_string": "TODO: fix", "new_string": "DONE"}'))],
            [TextDelta("匹配不唯一，我再试一次。"),
             calls(("e2", "edit_file", '{"path": "notes.txt", "old_string": "keep", '
                                       '"new_string": "kept"}'))],
            [TextDelta("改好了。")],
        ])
        await submit(pilot, "把 keep 改成 kept")
        await wait_idle(pilot)

        view = app.query_one(AssistantMessage)
        first, second = view.tool_lines
        assert "匹配到 2 处" in first.plain
        assert second.plain.startswith("● Edit(notes.txt)")
        assert not view.query(StopNotice)
        # the ambiguous edit changed nothing; the retry ran without the user asking again
        assert (project / "notes.txt").read_text(encoding="utf-8") == "TODO: fix\nkept\nTODO: fix\n"
        assert len(provider.requests) == 3
        assert app.agent.history[-1].content == "改好了。"
        assert "单轮" not in app.export_screenshot()


async def test_read_then_write_chain(fake_protocol, project):
    app = make_app(project)
    async with app.run_test(size=SIZE) as pilot:
        provider = await start(pilot, [
            [calls(("r1", "read_file", '{"path": "README.md"}'))],
            [calls(("w1", "write_file", '{"path": "summary.txt", "content": "代号青鸟"}'))],
            [TextDelta("摘要已写入 summary.txt。")],
        ])
        await submit(pilot, "读 README.md，再写一个摘要文件")
        await wait_idle(pilot)
        assert (project / "summary.txt").read_text(encoding="utf-8") == "代号青鸟"
        view = app.query_one(AssistantMessage)
        assert [line.plain.split("\n")[0] for line in view.tool_lines] == [
            "● Read(README.md)", "● Write(summary.txt)"]
        kinds = [type(w).__name__ for w in view.children]
        assert kinds == ["ToolCallLine", "ToolCallLine", "TextSegment", "TurnTimer", "Static"]
        assert "项目代号是青鸟" in provider.requests[1][1][2].content


async def test_write_then_follow_up_fails_then_next_turn(fake_protocol, project):
    app = make_app(project)
    async with app.run_test(size=SIZE) as pilot:
        provider = await start(pilot, [
            [calls(("w1", "write_file", '{"path": "out/hello.txt", "content": "你好"}'))],
            [ServerError("HTTP 500")],
            [TextDelta("文件已经写好了。")],
        ])
        await submit(pilot, "写一个 hello 文件")
        await wait_idle(pilot)
        assert (project / "out" / "hello.txt").read_text(encoding="utf-8") == "你好"
        view = app.query(AssistantMessage).last()
        assert view.error.has_class("visible") and "服务端错误" in plain(view.error)
        assert view.tool_lines[0].plain.startswith("● Write(out/hello.txt)\n  ⎿ 已写入 1 行")

        await submit(pilot, "写好了吗")
        await wait_idle(pilot)
        _, messages, _ = provider.requests[2]
        assert [m.role for m in messages] == ["user", "assistant", "tool", "assistant", "user"]
        assert messages[3].content == HISTORY_NOTES[StopReason.ERROR]
        assert messages[-1] == ChatMessage("user", "写好了吗")
        assert "文件已经写好了" in app.export_screenshot()


async def test_bash_runs_in_project_dir(fake_protocol, project):
    import sys
    command = "(Get-Location).Path" if sys.platform == "win32" else "pwd"
    app = make_app(project)
    async with app.run_test(size=SIZE) as pilot:
        provider = await start(pilot, [
            [calls(("b1", "bash", f'{{"command": "{command}"}}'))],
            [TextDelta("好了")],
        ])
        await submit(pilot, "当前目录是哪里")
        await wait_idle(pilot)
        [line] = app.query_one(AssistantMessage).tool_lines
        assert "⎿ 退出码 0" in line.plain
        tool_msg = provider.requests[1][1][-1]
        assert str(project) in tool_msg.content
