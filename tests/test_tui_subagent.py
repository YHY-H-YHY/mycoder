"""ch13 in the app: tool wiring, labelled approvals, Esc to background, notifications."""

import asyncio

from mycoder.config import AppConfig
from mycoder.providers.base import TextDelta
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.task import TaskStatus
from mycoder.tui.app import MOVED_TO_BACKGROUND, MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice
from tests.conftest import HANG, calls_event, engine_for, provider_cfg
from tests.subagent_support import RouteProvider, agent_call, catalog_for
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_for, wait_idle


def make_app(tmp_path, background=True):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    empty = tmp_path / "no-skills"
    empty.mkdir(exist_ok=True)
    skills = Catalog(SkillRoots(empty, empty, BUILTIN_DIR))
    skills.load()
    config = AppConfig([provider_cfg("fake")], subagent_background=background)
    return MyCoderApp(config, client_factory=DummyClient, cwd=tmp_path,
                      permissions=engine_for(tmp_path), skills=skills,
                      agents=catalog_for(tmp_path))


def is_main(req):
    return "Agent" in req.tools and not req.is_fork  # children never get Agent


def use(app, main, child):
    provider = RouteProvider(lambda req: main(req) if is_main(req) else child(req))
    app.agent.provider = provider
    return provider


def main_then(call, final="主回复"):
    return lambda req: [calls_event(call)] if req.tool_results == 0 else [TextDelta(final)]


def notices(app):
    return [plain(n) for n in app.query(ModeNotice)]


async def test_tools_registered(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        names = app.agent.registry.names()
        assert names[-12:] == ["Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage",
                               "TeamCreate", "TeamDelete", "TeamTaskCreate", "TeamTaskGet",
                               "TeamTaskList", "TeamTaskUpdate", "load_skill"]
        assert app.team_manager is not None
        assert app.tasks is not None


async def test_no_catalog_no_tools(fake_protocol, tmp_path):
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                     cwd=tmp_path, permissions=engine_for(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert "Agent" not in app.agent.registry.names() and app.tasks is None


async def test_foreground_approval_in_turn(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()

        def child(req):
            if req.tool_results == 0:
                return [calls_event(("b1", "bash", '{"command": "echo hi"}'))]
            return [TextDelta("子完成")]

        use(app, main_then(agent_call(subagent_type="general-purpose")), child)
        await submit(pilot, "派个子 Agent")
        view = app.query(AssistantMessage).last()
        await wait_for(pilot, lambda: bool(view.approvals))
        prompt = view.approvals[0]
        assert "[来自 SubAgent general-purpose] Bash" in prompt.plain
        await pilot.press("enter")  # allow once
        await wait_idle(pilot)
        assert app.agent.history[2].content == "子完成"
        assert app.agent.history[-1].content == "主回复"


async def test_esc_moves_foreground_to_background(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        gate = asyncio.Event()
        use(app, main_then(agent_call(subagent_type="Explore")),
            lambda req: [gate, TextDelta("后台完成")])
        await submit(pilot, "查一下")
        await wait_for(pilot, lambda: bool(app.agent.foreground))
        await pilot.press("escape")
        await wait_idle(pilot)
        assert MOVED_TO_BACKGROUND.format(n=1) in notices(app)
        assert '"moved_to_background"' in app.agent.history[2].content
        assert app.agent.history[-1].content == "主回复"  # the turn was not cancelled
        [task] = app.tasks.list()
        assert task.status is TaskStatus.RUNNING
        gate.set()
        await wait_for(pilot, lambda: task.status is TaskStatus.COMPLETED)
        await pilot.pause()
        assert any(n.startswith(f"⚑ 后台任务 {task.id}") for n in notices(app))
        assert "Result: 后台完成" in app.agent.runtime.notifications[0]


async def test_esc_without_subagent_cancels(fake_protocol, tmp_path):
    fake_protocol.script[:] = [HANG]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "长任务")
        assert app.busy
        await pilot.press("escape")
        await wait_idle(pilot)
        assert not any("转入后台" in n for n in notices(app))


async def test_background_approval_and_notification(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()

        def child(req):
            if req.tool_results == 0:
                return [calls_event(("b1", "bash", '{"command": "echo bg"}'))]
            return [TextDelta("后台跑完了")]

        provider = use(app, main_then(agent_call(subagent_type="general-purpose",
                                                 run_in_background=True, name="w")), child)
        await submit(pilot, "后台跑")
        await wait_idle(pilot)
        await wait_for(pilot, lambda: bool(app.chat.query(ApprovalPrompt)))
        prompt = [p for p in app.chat.query(ApprovalPrompt)][-1]
        assert "[来自 SubAgent general-purpose] Bash" in prompt.plain
        prompt.focus()
        await pilot.press("enter")
        [task] = app.tasks.list()
        await wait_for(pilot, lambda: task.status is TaskStatus.COMPLETED)
        await pilot.pause()
        assert task.result == "后台跑完了"
        # the next message carries the notification once, outside the history
        provider.route = lambda req: [TextDelta("知道了")]
        await submit(pilot, "结果呢")
        await wait_idle(pilot)
        assert "<task-notification>" in provider.log[-1].reminder
        assert app.agent.runtime.notifications == []
        assert all("Result: 后台跑完了" not in m.content for m in app.agent.history)


async def test_exit_cancels_background(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        use(app, main_then(agent_call(subagent_type="Explore", run_in_background=True)),
            lambda req: [HANG])
        await submit(pilot, "x")
        await wait_idle(pilot)
        [task] = app.tasks.list()
        assert task.status is TaskStatus.RUNNING
    assert task.status is TaskStatus.CANCELLED


async def test_background_disabled_esc_cancels(fake_protocol, tmp_path):
    app = make_app(tmp_path, background=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        use(app, main_then(agent_call(subagent_type="Explore")), lambda req: [HANG])
        await submit(pilot, "x")
        await wait_for(pilot, lambda: bool(app.agent.foreground))
        await pilot.press("escape")
        await wait_idle(pilot)
        assert app.tasks.list() == []
        assert app.agent.history[-1].content == "（用户已取消本次任务。）"
