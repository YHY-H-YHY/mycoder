"""ch09: the session archive in the app, /resume list, filtering, restore and redraw."""

import json
import time
from pathlib import Path

from textual.widgets import OptionList

from mycoder.config import AppConfig
from mycoder.providers.base import TextDelta, UsageEvent
from mycoder.session import ARCHIVE_NAME, INTERRUPTED_NOTE
from mycoder.tui.app import MyCoderApp
from mycoder.tui.resume import ResumeScreen
from mycoder.tui.widgets import AssistantMessage, HistoryAssistant, ModeNotice, UserMessage
from tests.conftest import HANG, bypass_engine, calls_event, provider_cfg
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_for, wait_idle


def make_app(cwd: Path) -> MyCoderApp:
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=cwd,
                      permissions=bypass_engine(cwd), persist_sessions=True)


def sessions_dir(cwd: Path) -> Path:
    return cwd / ".mycoder" / "sessions"


def write_session(cwd: Path, sid: str, lines: list, mtime: float | None = None) -> Path:
    d = sessions_dir(cwd) / sid
    d.mkdir(parents=True)
    path = d / ARCHIVE_NAME
    path.write_text("".join((x if isinstance(x, str) else json.dumps(x, ensure_ascii=False))
                            + "\n" for x in lines), encoding="utf-8")
    if mtime is not None:
        import os
        os.utime(path, (mtime, mtime))
    return path


def simple(title: str, ts: int | None = None, model: str = "old-model") -> list:
    ts = ts or int(time.time()) - 60
    return [{"role": "user", "content": title, "ts": ts, "model": model},
            {"role": "assistant", "content": f"回答 {title}", "ts": ts}]


def read_lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def notices(app) -> list[str]:
    return [plain(n) for n in app.query(ModeNotice)]


def current_archive(app) -> Path:
    return app.agent.runtime.session_dir / ARCHIVE_NAME


# ---- archive ----

async def test_turn_is_archived(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("你好！")]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        sid = app.agent.runtime.session_id
        assert not sessions_dir(tmp_path).exists()  # nothing said yet
        await submit(pilot, "你好")
        await wait_idle(pilot)
        lines = read_lines(sessions_dir(tmp_path) / sid / ARCHIVE_NAME)
    assert [x["role"] for x in lines] == ["user", "assistant"]
    assert lines[0]["model"] == "fake-model" and "model" not in lines[1]
    assert lines[0]["content"] == "你好" and lines[1]["content"] == "你好！"
    assert all(isinstance(x["ts"], int) for x in lines)


async def test_tool_turn_is_archived_in_order(fake_protocol, tmp_path):
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        fake_protocol.providers[0].per_request = True
        fake_protocol.script[:] = [[calls_event(("c1", "glob", '{"pattern":"*.txt"}'))],
                                   [TextDelta("找到 a.txt")]]
        await submit(pilot, "列出文件")
        await wait_idle(pilot)
        lines = read_lines(current_archive(app))
    assert [x["role"] for x in lines] == ["user", "assistant", "tool", "assistant"]
    assert lines[1]["tool_calls"][0]["name"] == "glob"
    assert lines[2]["tool_results"][0]["tool_call_id"] == "c1"
    assert "a.txt" in lines[2]["tool_results"][0]["content"]


async def test_compaction_writes_marker(fake_protocol, tmp_path):
    from tests.test_tui_commands import SUMMARY, long_history

    fake_protocol.script[:] = SUMMARY
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.agent.conversation.commit(long_history())
        await submit(pilot, "/compact")
        await wait_idle(pilot)
        lines = read_lines(current_archive(app))
    marker = next(i for i, x in enumerate(lines) if x.get("type") == "compact")
    assert lines[marker + 1]["role"] == "user" and "之前的工作" in lines[marker + 1]["content"]


# ---- the list ----

async def test_resume_list_filter_and_escape(fake_protocol, tmp_path):
    now = time.time()
    write_session(tmp_path, "20261101-100000-aaaa", simple("alpha task"), mtime=now - 3000)
    write_session(tmp_path, "20261102-100000-bbbb", simple("beta job", model="m-b"),
                  mtime=now - 100)
    write_session(tmp_path, "20261103-100000-cccc", simple("gamma task"), mtime=now - 7200)
    write_session(tmp_path, "1717000000-abc12345", simple("old format"))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        sid = app.agent.runtime.session_id
        await submit(pilot, "/resume")
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, ResumeScreen)
        options = screen.query_one(OptionList)
        prompts = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        assert len(prompts) == 3
        assert prompts[0].startswith("beta job · ") and "m-b" in prompts[0]
        assert "分钟前" in prompts[0] and prompts[0].endswith(" B")
        assert prompts[1].startswith("alpha task") and prompts[2].startswith("gamma task")
        assert options.highlighted == 0
        await pilot.press("down")
        assert options.highlighted == 1
        await pilot.press("up")
        assert options.highlighted == 0
        for key in "task":
            await pilot.press(key)
        await pilot.pause()
        assert [s.title for s in screen.shown] == ["alpha task", "gamma task"]
        assert options.option_count == 2
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, ResumeScreen)
        assert app.agent.runtime.session_id == sid and app.agent.history == []
        assert fake_protocol.requests == []


async def test_no_sessions(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/resume")
        assert notices(app)[-1] == "没有可恢复的历史会话"
        assert not isinstance(app.screen, ResumeScreen)


async def test_busy_resume_shows_notice(fake_protocol, tmp_path):
    write_session(tmp_path, "20261101-100000-aaaa", simple("alpha"))
    fake_protocol.script[:] = [HANG]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "长任务")
        assert app.busy
        await submit(pilot, "/resume")
        assert notices(app)[-1] == "请等待当前任务完成"
        assert not isinstance(app.screen, ResumeScreen)
        assert app.prompt.text == ""
        await submit(pilot, "普通消息")
        assert app.prompt.text == "普通消息"  # other input is still handed back
        await pilot.press("escape")
        await wait_idle(pilot)


# ---- restoring ----

def tool_session(ts: int) -> list:
    return [
        {"role": "user", "content": "读一下 a.txt", "ts": ts, "model": "old-model"},
        {"role": "assistant", "content": "", "ts": ts,
         "tool_calls": [{"id": "c1", "name": "read_file", "arguments": '{"path":"a.txt"}'}]},
        {"role": "tool", "tool_results": [{"tool_call_id": "c1", "content": "第一行\n第二行"}],
         "ts": ts},
        {"role": "assistant", "content": "**读完了**，有两行", "ts": ts},
    ]


async def choose_first(pilot):
    await submit(pilot, "/resume")
    await pilot.pause()
    assert isinstance(pilot.app.screen, ResumeScreen)
    await pilot.press("enter")
    await pilot.pause()
    await wait_idle(pilot)


async def test_resume_restores_redraws_and_appends(fake_protocol, tmp_path):
    target = write_session(tmp_path, "20261101-100000-aaaa", tool_session(int(time.time()) - 60))
    fake_protocol.script[:] = [TextDelta("好的")]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "先说一句")
        await wait_idle(pilot)
        first_archive = current_archive(app)
        first_lines = first_archive.read_text(encoding="utf-8")
        await choose_first(pilot)
        agent = app.agent
        assert agent.runtime.session_id == "20261101-100000-aaaa"
        assert [m.role for m in agent.history] == ["user", "assistant", "tool", "assistant"]
        assert not app.query(AssistantMessage)  # the old chat was cleared
        assert [u.text for u in app.query(UserMessage)] == ["读一下 a.txt"]
        [reply] = app.query(HistoryAssistant)
        assert [p[0] for p in reply.parts] == ["tool", "text"]
        assert reply.parts[0][1] == "Read" and reply.parts[0][2] == "a.txt"
        assert notices(app)[-1] == "已恢复会话 20261101-100000-aaaa，共 4 条消息"
        before = len(read_lines(target))
        await submit(pilot, "继续")
        await wait_idle(pilot)
        sent = fake_protocol.requests[-1][1]
        assert [m.content for m in sent][:1] == ["读一下 a.txt"]
        assert sent[-1].content == "继续"
    lines = read_lines(target)
    assert len(lines) == before + 2 and lines[-2]["content"] == "继续"
    assert "model" not in lines[-2]
    assert first_archive.read_text(encoding="utf-8") == first_lines  # old session untouched


async def test_resume_skips_bad_lines(fake_protocol, tmp_path):
    lines = tool_session(int(time.time()) - 60)
    lines.insert(2, "{invalid json")
    lines.append('{"role":"user","cont')
    write_session(tmp_path, "20261101-100000-aaaa", lines)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await choose_first(pilot)
        assert len(app.agent.history) == 4
        assert notices(app)[-1].endswith("共 4 条消息")


async def test_resume_repairs_orphaned_call(fake_protocol, tmp_path):
    lines = tool_session(int(time.time()) - 60)[:2]  # ends with an unanswered tool call
    path = write_session(tmp_path, "20261101-100000-aaaa", lines)
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await choose_first(pilot)
        history = app.agent.history
        assert history[-1].role == "assistant" and history[-1].content == INTERRUPTED_NOTE
        assert not any(m.tool_calls for m in history)
    saved = read_lines(path)
    marker = max(i for i, x in enumerate(saved) if x.get("type") == "compact")
    assert [x["content"] for x in saved[marker + 1:]] == ["读一下 a.txt", INTERRUPTED_NOTE]


async def test_resume_adds_gap_reminder_in_memory_only(fake_protocol, tmp_path):
    path = write_session(tmp_path, "20261101-100000-aaaa",
                         simple("很久以前", ts=int(time.time()) - 7 * 3600))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await choose_first(pilot)
        history = app.agent.history
        assert len(history) == 4
        assert "暂停 7 小时" in history[-2].content and history[-2].role == "user"
        assert history[-1].role == "assistant"
        assert notices(app)[-1].endswith("共 2 条消息")
    assert "暂停" not in path.read_text(encoding="utf-8")


async def test_resume_compacts_large_history(fake_protocol, tmp_path):
    ts = int(time.time()) - 60
    lines = []
    for i in range(6):
        lines += [{"role": "user", "content": "q" * 60_000, "ts": ts},
                  {"role": "assistant", "content": f"done {i} " + "a" * 60_000, "ts": ts}]
    lines[0]["model"] = "old-model"
    path = write_session(tmp_path, "20261101-100000-aaaa", lines)
    fake_protocol.script[:] = [TextDelta("<summary>之前的大量工作</summary>"), UsageEvent(500, 20)]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await choose_first(pilot)
        await wait_for(pilot, lambda: len(app.agent.history) < 12)
        await wait_idle(pilot)
        view = app.query(AssistantMessage).last()
        assert [n.text for n in view.context_notices][0] == "正在压缩上下文..."
        assert len(app.agent.history) < 12
    assert any(x.get("type") == "compact" for x in read_lines(path))


async def test_resume_failure_keeps_session(fake_protocol, tmp_path):
    path = write_session(tmp_path, "20261101-100000-aaaa", simple("会被删掉"))
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        sid = app.agent.runtime.session_id
        await submit(pilot, "/resume")
        await pilot.pause()
        path.unlink()
        await pilot.press("enter")
        await pilot.pause()
        assert notices(app)[-1].startswith("恢复失败：")
        assert app.agent.runtime.session_id == sid
