"""ch12 in the app: session events, a blocked message going back to the input box, /hooks."""

import asyncio
import json
import time

from mycoder.config import AppConfig
from mycoder.hook import Event, HookEngine
from mycoder.providers.base import TextDelta, UsageEvent
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import AssistantMessage, ModeNotice, StopNotice, UserMessage
from tests.conftest import bypass_engine, provider_cfg
from tests.test_loop_hooks import Recorder, prompt, shell
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_for, wait_idle


def make_app(tmp_path, rules, outcomes=None, persist=False):
    runner = Recorder(outcomes)
    hooks = HookEngine(rules, [tmp_path / ".mycoder" / "hooks.yaml"], cwd=tmp_path,
                       runner=runner)
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                     cwd=tmp_path, permissions=bypass_engine(tmp_path), hooks=hooks,
                     persist_sessions=persist)
    return app, runner


def notices(app):
    return [plain(n) for n in app.query(ModeNotice)]


async def test_session_events_on_start_and_clear(fake_protocol, tmp_path):
    rules = [shell("start", Event.SESSION_START), shell("end", Event.SESSION_END)]
    app, runner = make_app(tmp_path, rules)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await wait_for(pilot, lambda: runner.names() == ["start"])
        first = app.agent.runtime.session_id
        await submit(pilot, "/clear")
        await wait_for(pilot, lambda: len(runner.names()) == 3)
        assert runner.names() == ["start", "end", "start"]
        assert runner.payloads("end")[0]["session_id"] == first
        assert runner.payloads("start")[1]["session_id"] == app.agent.runtime.session_id != first
    await app.finish_hooks(1)
    assert runner.names() == ["start", "end", "start", "end"]
    await app.finish_hooks(1)  # SessionEnd at most once per session
    assert runner.names().count("end") == 2


async def test_session_start_prompt_in_first_request(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("好"), UsageEvent(5, 1)]
    app, _ = make_app(tmp_path, [prompt("ctx", Event.SESSION_START, "项目约定：用中文")])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "你好")
        await wait_idle(pilot)
        assert "项目约定：用中文" in fake_protocol.providers[0].reminders[0]


async def test_blocked_message_goes_back_to_input(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("好"), UsageEvent(5, 1)]
    rules = [shell("no-secrets", Event.USER_PROMPT_SUBMIT)]
    app, runner = make_app(tmp_path, rules, {"no-secrets": ("blocked", "不要发送密钥")})
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "key=sk-123")
        await wait_idle(pilot)
        assert fake_protocol.requests == []
        assert list(app.query(UserMessage)) == [] and list(app.query(AssistantMessage)) == []
        assert app.prompt.text == "key=sk-123"
        assert notices(app)[-1] == "[hook no-secrets] 不要发送密钥"
        assert app.agent.history == []
        # an allowed message afterwards works as usual
        runner.outcomes.clear()
        await submit(pilot, "你好")
        await wait_idle(pilot)
        assert [m.text for m in app.query(UserMessage)] == ["你好"]
        assert len(fake_protocol.requests) == 1


async def test_escape_during_check_gives_text_back(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("好"), UsageEvent(5, 1)]
    app, runner = make_app(tmp_path, [shell("slow", Event.USER_PROMPT_SUBMIT)])
    started = asyncio.Event()

    async def hang(*a, **kw):
        started.set()
        await asyncio.Event().wait()

    app.hooks._runner = hang
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "等一下")
        await wait_for(pilot, started.is_set)
        assert app.busy
        await pilot.press("escape")
        await wait_idle(pilot)
        assert app.prompt.text == "等一下"
        assert list(app.query(UserMessage)) == [] and list(app.query(StopNotice)) == []
        assert fake_protocol.requests == [] and app.agent.history == []


async def test_resume_fires_end_then_resume(fake_protocol, tmp_path):
    from tests.test_tui_resume import simple, write_session

    write_session(tmp_path, "20261101-100000-aaaa", simple("alpha"), mtime=time.time() - 60)
    rules = [shell(e.value, e) for e in (Event.SESSION_START, Event.SESSION_RESUME,
                                         Event.SESSION_END)]
    app, runner = make_app(tmp_path, rules, persist=True)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        first = app.agent.runtime.session_id
        await submit(pilot, "/resume")
        await pilot.pause()
        await pilot.press("enter")
        await wait_for(pilot, lambda: len(runner.names()) == 3)
        assert runner.names() == ["SessionStart", "SessionEnd", "SessionResume"]
        assert runner.payloads("SessionEnd")[0]["session_id"] == first
        assert runner.payloads("SessionResume")[0]["session_id"] == "20261101-100000-aaaa"
    await app.finish_hooks(1)
    assert runner.names()[-1] == "SessionEnd"
    assert json.dumps(runner.payloads("SessionEnd")[-1]["session_id"]) == '"20261101-100000-aaaa"'


async def test_commands_are_not_checked(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("好"), UsageEvent(5, 1)]
    rules = [shell("gate", Event.USER_PROMPT_SUBMIT)]
    app, runner = make_app(tmp_path, rules, {"gate": ("blocked", "x")})
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/do")
        await wait_idle(pilot)
        assert runner.names() == [] and len(fake_protocol.requests) == 1


async def test_hooks_command(fake_protocol, tmp_path):
    rules = [shell("guard", Event.PRE_TOOL_USE), prompt("ctx", Event.SESSION_START, "x",
                                                         only_once=True)]
    app, _ = make_app(tmp_path, rules)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/hooks")
        lines = notices(app)[-1].splitlines()
        assert lines[1] == "SessionStart" and lines[2].split()[-1] == "[once]"
        assert lines[3] == "PreToolUse" and lines[4].split() == ["guard", "PreToolUse", "shell"]
        assert lines[-1].startswith("来源：") and "hooks.yaml" in lines[-1]


async def test_no_hooks_command(fake_protocol, tmp_path):
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                     cwd=tmp_path, permissions=bypass_engine(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/hooks")
        assert notices(app)[-1] == "没有已加载的 Hook"
    await app.finish_hooks(1)  # harmless without hooks
