"""ch06 T11: modes, Shift+Tab and the approval flow in the full app."""

import pytest

from mycoder.agent.executor import USER_DENIED
from mycoder.config import AppConfig
from mycoder.permission import Choice, Mode
from mycoder.prompt import plan_reminder
from mycoder.providers.base import TextDelta
from mycoder.tui.app import PLAN_NOTICE, MyCoderApp
from mycoder.tui.widgets import AssistantMessage, ModeNotice
from tests.conftest import HANG, calls_event, engine_for, provider_cfg
from tests.test_tui import SIZE, DummyClient, plain, scripted, submit, wait_for, wait_idle


def perm_app(root, engine=None) -> MyCoderApp:
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=root,
                      permissions=engine or engine_for(root))


def write_call(path="a.txt", content="hi"):
    return calls_event(("w1", "write_file", f'{{"path": "{path}", "content": "{content}"}}'))


def notices(app) -> list[str]:
    return [plain(n) for n in app.query(ModeNotice)]


async def test_shift_tab_cycles_modes(fake_protocol, tmp_path):
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert app.mode is Mode.DEFAULT
        assert plain(app.query_one("#status-mode")).startswith(" DEFAULT ")
        expected = [
            (Mode.ACCEPT_EDITS, " ACCEPT EDITS ", "已切换到 acceptEdits 模式"),
            (Mode.PLAN, " PLAN ", PLAN_NOTICE),
            (Mode.BYPASS, " BYPASS ",
             "已切换到 bypassPermissions 模式：除黑名单和项目目录限制外，不再询问"),
            (Mode.DEFAULT, " DEFAULT ", "已切换到 default 模式"),
        ]
        for mode, badge, notice in expected:
            await pilot.press("shift+tab")
            await pilot.pause()
            assert app.mode is mode
            assert plain(app.query_one("#status-mode")).startswith(badge)
            assert notices(app)[-1] == notice
        assert fake_protocol.requests == []
        assert app.focused is app.prompt


async def test_shift_tab_ignored_while_busy(fake_protocol, tmp_path):
    fake_protocol.script[:] = [HANG]
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await submit(pilot, "q")
        assert app.busy
        await pilot.press("shift+tab")
        await pilot.pause()
        assert app.mode is Mode.DEFAULT
        assert not app.query(ModeNotice)
        await pilot.press("escape")
        await wait_idle(pilot)


async def test_accept_edits_persists_across_turns(fake_protocol, tmp_path):
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("shift+tab")
        scripted(app, [TextDelta("ok")], [write_call()], [TextDelta("写好了")])
        await submit(pilot, "第一条")
        await wait_idle(pilot)
        await submit(pilot, "写文件")
        await wait_idle(pilot)
        assert app.mode is Mode.ACCEPT_EDITS
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hi"
        assert all(not v.approvals for v in app.query(AssistantMessage))


async def test_approval_allow_once(fake_protocol, tmp_path):
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [write_call()], [TextDelta("写好了")])
        await submit(pilot, "写文件")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.approvals) == 1)
        await pilot.pause()
        [prompt] = view.approvals
        assert app.focused is prompt
        assert "需要确认：Write" in prompt.plain and "a.txt" in prompt.plain
        assert not (tmp_path / "a.txt").exists()
        await pilot.press("shift+tab")  # busy while waiting: no mode change
        await pilot.pause()
        assert app.mode is Mode.DEFAULT and not app.query(ModeNotice)
        assert prompt.pending
        await pilot.press("tab")  # focus stays on the prompt
        await pilot.pause()
        assert app.focused is prompt
        await pilot.press("1")
        await wait_idle(pilot)
        assert prompt.resolved is Choice.ALLOW_ONCE
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hi"
        assert app.focused is app.prompt
        assert "写好了" in view.buffer


async def test_approval_deny_feeds_back(fake_protocol, tmp_path):
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [write_call()], [TextDelta("好的，不写了")])
        await submit(pilot, "写文件")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.approvals) == 1)
        await pilot.pause()
        await pilot.press("4")
        await wait_idle(pilot)
        assert not (tmp_path / "a.txt").exists()
        tool_msgs = [m.content for m in app.agent.history if m.role == "tool"]
        assert tool_msgs == [USER_DENIED]
        assert "好的，不写了" in view.buffer
        assert app.focused is app.prompt


@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
async def test_cancel_while_waiting_for_approval(fake_protocol, tmp_path, key):
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [write_call()], [TextDelta("第二轮")])
        await submit(pilot, "写文件")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.approvals) == 1)
        await pilot.pause()
        await pilot.press(key)
        await wait_idle(pilot)
        assert app.is_running
        [prompt] = view.approvals
        assert prompt.cancelled and "已取消" in prompt.plain
        assert not (tmp_path / "a.txt").exists()
        assert app.focused is app.prompt
        await submit(pilot, "继续")
        await wait_idle(pilot)
        assert "第二轮" in app.query(AssistantMessage).last().buffer


async def test_start_mode_from_local_settings(fake_protocol, tmp_path):
    (tmp_path / ".mycoder").mkdir()
    (tmp_path / ".mycoder" / "settings.local.yaml").write_text("default_mode: plan\n",
                                                               encoding="utf-8")
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert app.mode is Mode.PLAN
        assert plain(app.query_one("#status-mode")).startswith(" PLAN ")
        fake_protocol.script[:] = [TextDelta("计划")]
        await submit(pilot, "看看项目")
        await wait_idle(pilot)
        provider = fake_protocol.providers[0]
        assert provider.tool_names[0] == ["read_file", "glob", "grep"]
        assert provider.reminders[0] == plan_reminder(1)


async def test_bad_project_settings_warns(fake_protocol, tmp_path):
    (tmp_path / ".mycoder").mkdir()
    (tmp_path / ".mycoder" / "settings.yaml").write_text("permissions: [oops\n  secret: x\n",
                                                         encoding="utf-8")
    app = perm_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        [warning] = notices(app)
        assert warning.startswith("⚠ 项目级权限配置")
        assert "settings.yaml" in warning and "secret" not in warning
        assert app.mode is Mode.DEFAULT
        assert app.agent is not None
