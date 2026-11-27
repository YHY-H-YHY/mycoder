"""ch12 in the agent loop: where each event fires, blocking, prompts and fork Skills."""

import asyncio
import dataclasses
import json
from pathlib import Path

import pytest

from mycoder.agent import StopReason, ToolFinished, TurnEnded
from mycoder.agent.events import (
    ApprovalRequested,
    IterationStarted,
    PromptBlocked,
    PromptChecking,
    TurnFailed,
)
from mycoder.agent.loop import Agent, Mode
from mycoder.context.compact import Trigger
from mycoder.context.session import SessionRuntime
from mycoder.conversation import Conversation
from mycoder.hook import (
    Atom,
    Combine,
    Condition,
    Event,
    HookEngine,
    HookRule,
    Outcome,
    PromptAction,
    ShellAction,
    run_action,
)
from mycoder.permission import Choice
from mycoder.permission.matcher import compile_spec
from mycoder.prompt import build_system_prompt
from mycoder.providers.base import SystemPrompt, TextDelta, UsageEvent
from mycoder.providers.errors import ServerError
from mycoder.skills import Catalog, SkillRoots, catalog_section
from mycoder.tools import ToolContext, default_registry
from tests.conftest import HANG, FakeProvider, calls_event, engine_for, provider_cfg, run_events
from tests.test_loop_context import SUMMARY_REPLY, long_history

SRC = Path("hooks.yaml")


class Recorder:
    """A hook runner: records (rule, payload); prompt actions really queue their text;
    ``outcomes`` maps a rule name to (status, reason)."""

    def __init__(self, outcomes=None):
        self.calls: list[tuple[str, dict]] = []
        self.outcomes = outcomes or {}

    async def __call__(self, rule, payload, state, *, cwd, blocking):
        self.calls.append((rule.name, payload))
        if isinstance(rule.action, PromptAction):
            return await run_action(rule, payload, state, cwd=cwd, blocking=blocking)
        return Outcome(*self.outcomes.get(rule.name, ("ok",)))

    def names(self):
        return [name for name, _ in self.calls]

    def payloads(self, name):
        return [p for n, p in self.calls if n == name]


def shell(name, event, cond=None, **kw):
    return HookRule(name, event, ShellAction(name), SRC, cond, **kw)


def prompt(name, event, text, **kw):
    return HookRule(name, event, PromptAction(text), SRC, **kw)


def tool_is(name):
    return Condition(Combine.ALL_OF, (Atom("tool_name", compile_spec(
        {"type": "exact", "value": name})),))


def make(tmp_path, rules=(), outcomes=None, script=None, script_fn=None, history=(),
         catalog=None, window=None):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    runner = Recorder(outcomes)
    hooks = HookEngine(rules, [SRC], cwd=tmp_path, runner=runner)
    cfg = dataclasses.replace(provider_cfg(), context_window=window)
    provider = FakeProvider(cfg, script=script or [], script_fn=script_fn)
    text = catalog_section(catalog.skills()) if catalog is not None else ""
    agent = Agent(provider, default_registry(), ToolContext(tmp_path),
                  system=SystemPrompt(build_system_prompt(skills=text), "环境"),
                  permissions=engine_for(tmp_path), conversation=Conversation(history),
                  runtime=SessionRuntime(tmp_path), catalog=catalog, skills_text=text,
                  hooks=hooks)
    return agent, provider, runner


def reading(call_id="r1", path="a.txt"):
    return calls_event((call_id, "read_file", json.dumps({"path": path})))


def two_step(first):
    """Request 0 plays ``first``, every later request answers with text."""
    return lambda i: first if i == 0 else [TextDelta("好"), UsageEvent(10, 2)]


# ---- no hooks: nothing changes (N2) ----

async def test_no_hooks_changes_nothing(tmp_path):
    agent, provider, _ = make(tmp_path, script=[TextDelta("好")])
    assert agent.hooks is None  # an empty engine counts as none
    events = await run_events(agent.start_turn("你好", check_prompt=True))
    assert not any(isinstance(e, (PromptChecking, PromptBlocked)) for e in events)
    assert events[-1].reason is StopReason.COMPLETED
    assert provider.reminders == [""]
    agent.session_event(Event.SESSION_START)
    await agent.end_session()


# ---- session events and prompt injection (F9 / F19) ----

async def test_session_start_prompt_reaches_first_request_once(tmp_path):
    rules = [prompt("ctx", Event.SESSION_START, "今天是周五")]
    agent, provider, runner = make(tmp_path, rules, script=[TextDelta("好")])
    agent.session_event(Event.SESSION_START, Mode.PLAN)
    await run_events(agent.start_turn("你好"))
    await run_events(agent.start_turn("再来"))
    assert "今天是周五" in provider.reminders[0] and "<system-reminder>" in provider.reminders[0]
    assert provider.reminders[1] == ""
    assert all("今天是周五" not in m.content for m in agent.history)  # never stored
    [payload] = runner.payloads("ctx")
    assert payload["event"] == "SessionStart" and payload["mode"] == "plan"
    assert payload["session_id"] == agent.runtime.session_id
    assert payload["cwd"] == str(tmp_path)


async def test_plan_reminder_then_hook_prompts(tmp_path):
    rules = [prompt("p1", Event.PRE_USER_MESSAGE, "第一条"),
             prompt("p2", Event.PRE_USER_MESSAGE, "第二条")]
    agent, provider, _ = make(tmp_path, rules, script=[TextDelta("好")])
    await run_events(agent.start_turn("计划一下", Mode.PLAN))
    reminder = provider.reminders[0]
    assert reminder.index("计划模式") < reminder.index("第一条") < reminder.index("第二条")


async def test_session_end_at_most_once(tmp_path):
    agent, _, runner = make(tmp_path, [shell("bye", Event.SESSION_END)])
    agent.session_event(Event.SESSION_END)
    agent.session_event(Event.SESSION_END)
    await agent.end_session()
    await agent.hooks.drain(1)
    assert runner.names() == ["bye"]
    agent.switch_session(Conversation(), SessionRuntime(tmp_path))  # a new session
    await agent.end_session()
    assert runner.names() == ["bye", "bye"]


# ---- UserPromptSubmit (F29) ----

async def test_prompt_blocked_sends_nothing(tmp_path):
    rules = [shell("no-secrets", Event.USER_PROMPT_SUBMIT),
             shell("later", Event.USER_PROMPT_SUBMIT)]
    agent, provider, runner = make(tmp_path, rules, {"no-secrets": ("blocked", "含有密钥")},
                                   script=[TextDelta("好")])
    events = await run_events(agent.start_turn("key=sk-123", check_prompt=True))
    assert [type(e).__name__ for e in events] == ["PromptChecking", "PromptBlocked", "TurnEnded"]
    assert events[1].message == "[hook no-secrets] 含有密钥"
    assert events[-1].reason is StopReason.BLOCKED
    assert provider.requests == [] and agent.history == []
    assert runner.names() == ["no-secrets"]  # the first block stops the rest
    assert runner.payloads("no-secrets")[0]["prompt"] == "key=sk-123"


async def test_prompt_allowed_and_unchecked(tmp_path):
    agent, provider, runner = make(tmp_path, [shell("check", Event.USER_PROMPT_SUBMIT)],
                                   script=[TextDelta("好")])
    events = await run_events(agent.start_turn("你好", check_prompt=True))
    assert isinstance(events[0], PromptChecking) and isinstance(events[1], IterationStarted)
    assert events[-1].reason is StopReason.COMPLETED
    await run_events(agent.start_turn("/do 指令", check_prompt=False))  # not typed text
    assert runner.names() == ["check"] and len(provider.requests) == 2


async def test_cancel_during_prompt_check(tmp_path):
    rules = [shell("slow", Event.USER_PROMPT_SUBMIT)]
    agent, provider, runner = make(tmp_path, rules, script=[TextDelta("好")])
    started = asyncio.Event()

    async def hang(*a, **kw):
        started.set()
        await asyncio.Event().wait()

    agent.hooks._runner = hang
    turn = agent.start_turn("你好", check_prompt=True)
    await asyncio.wait_for(started.wait(), 2)
    turn.cancel()
    events = await run_events(turn)
    assert isinstance(events[0], PromptChecking)
    assert events[-1].reason is StopReason.CANCELLED
    assert provider.requests == [] and agent.history == []


# ---- PreToolUse / PostToolUse (F9 / F28) ----

async def test_pre_tool_use_block_becomes_tool_result(tmp_path):
    rules = [shell("guard", Event.PRE_TOOL_USE, tool_is("write_file"))]
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})))
    agent, provider, runner = make(tmp_path, rules, {"guard": ("blocked", "禁止写文件")},
                                   script_fn=two_step([write]))
    # write_file would ask for approval; the hook runs first, so no prompt appears
    events = await run_events(agent.start_turn("写个文件"))
    assert events[-1].reason is StopReason.COMPLETED
    [finished] = [e for e in events if isinstance(e, ToolFinished)]
    assert finished.result.is_error and finished.result.content == "[hook guard] 禁止写文件"
    assert not (tmp_path / "b.txt").exists()
    tool_msg = agent.history[2]
    assert tool_msg.role == "tool" and tool_msg.content == "[hook guard] 禁止写文件"
    assert len(provider.requests) == 2  # the model saw the reason and answered
    [payload] = runner.payloads("guard")
    assert payload["tool_name"] == "write_file"
    assert payload["tool_input"] == {"path": "b.txt", "content": "x"}


async def test_pre_tool_use_condition_and_invalid_calls(tmp_path):
    rules = [shell("guard", Event.PRE_TOOL_USE, tool_is("write_file"))]
    bad = calls_event(("x1", "read_file", "{not json"), ("r1", "read_file", '{"path": "a.txt"}'))
    agent, _, runner = make(tmp_path, rules, {"guard": ("blocked", "x")},
                            script_fn=two_step([bad]))
    events = await run_events(agent.start_turn("读"))
    results = [e.result for e in events if isinstance(e, ToolFinished)]
    assert results[0].is_error and not results[1].is_error  # read_file is not matched
    assert runner.names() == []  # the condition filtered it; the invalid call never got here


async def test_pre_tool_use_skips_plan_mode_rejections(tmp_path):
    rules = [shell("audit", Event.PRE_TOOL_USE)]
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})),
                        ("r1", "read_file", '{"path": "a.txt"}'))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([write]))
    events = await run_events(agent.start_turn("计划", Mode.PLAN))
    results = [e.result for e in events if isinstance(e, ToolFinished)]
    assert results[0].is_error and not results[1].is_error  # write_file: plan-mode refusal
    assert [p["tool_name"] for p in runner.payloads("audit")] == ["read_file"]


async def test_pre_tool_use_skips_skill_whitelist_rejections(tmp_path, forker):
    rules = [shell("audit", Event.PRE_TOOL_USE)]
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})),
                        ("r1", "read_file", '{"path": "a.txt"}'))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([write]), catalog=forker)
    agent.activate_skill(forker.get("reader"))  # whitelist: read_file only
    events = await run_events(agent.start_turn("读"))
    results = [e.result for e in events if isinstance(e, ToolFinished)]
    assert results[0].is_error and "未开放工具 write_file" in results[0].content
    assert [p["tool_name"] for p in runner.payloads("audit")] == ["read_file"]


async def test_pre_tool_use_before_permission(tmp_path):
    rules = [shell("audit", Event.PRE_TOOL_USE)]
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([write]))
    order = []

    def answer(event):
        order.append(("approval", list(runner.names())))
        return Choice.ALLOW_ONCE

    events = await run_events(agent.start_turn("写"), answer=answer)
    assert any(isinstance(e, ApprovalRequested) for e in events)
    assert order == [("approval", ["audit"])]  # the hook ran before the user was asked
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "x"


async def test_post_tool_use_payload(tmp_path):
    rules = [shell("after", Event.POST_TOOL_USE)]
    calls = calls_event(("r1", "read_file", '{"path": "a.txt"}'),
                        ("r2", "read_file", '{"path": "missing.txt"}'))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([calls]))
    await run_events(agent.start_turn("读"))
    payloads = sorted(runner.payloads("after"), key=lambda p: p["tool_input"]["path"])
    ok, missing = payloads
    assert ok["tool_name"] == "read_file" and "hello" in ok["tool_result"]
    assert ok["is_error"] is False and missing["is_error"] is True


async def test_post_tool_use_after_denied_and_long_result(tmp_path):
    rules = [shell("after", Event.POST_TOOL_USE)]
    (tmp_path / "big.txt").write_text("y" * 10_000, encoding="utf-8")
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})),
                        ("r1", "read_file", '{"path": "big.txt"}'))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([write]))
    await run_events(agent.start_turn("写"), answer=Choice.DENY)
    payloads = {p["tool_name"]: p for p in runner.payloads("after")}
    assert payloads["write_file"]["is_error"] is True  # denied by the user: still reported
    assert len(payloads["read_file"]["tool_result"]) == 2000


# ---- PreUserMessage and Stop ----

async def test_pre_user_message_each_request_and_stop_once(tmp_path):
    rules = [shell("each", Event.PRE_USER_MESSAGE), shell("done", Event.STOP)]
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([reading()]))
    await run_events(agent.start_turn("读一下"))
    each = runner.payloads("each")
    assert [p["iteration"] for p in each] == [1, 2]
    assert each[0]["prompt"] == "读一下"
    [stop] = runner.payloads("done")
    assert stop["iterations"] == 2
    assert runner.names()[-1] == "done"


async def test_stop_not_on_error_or_cancel(tmp_path):
    rules = [shell("done", Event.STOP), shell("note", Event.NOTIFICATION)]
    agent, provider, runner = make(tmp_path, rules, script=[ServerError("坏了 sk-secret")])
    events = await run_events(agent.start_turn("你好"))
    assert any(isinstance(e, TurnFailed) for e in events)
    await agent.hooks.drain(1)
    [note] = runner.payloads("note")
    assert note["kind"] == "error" and len(note["detail"]) <= 201
    provider.script[:] = [HANG]
    turn = agent.start_turn("再来")
    await asyncio.sleep(0.05)
    turn.cancel()
    events = await run_events(turn)
    assert events[-1].reason is StopReason.CANCELLED
    assert runner.payloads("done") == []


async def test_notification_on_approval(tmp_path):
    rules = [shell("note", Event.NOTIFICATION)]
    write = calls_event(("w1", "write_file", json.dumps({"path": "b.txt", "content": "x"})))
    agent, _, runner = make(tmp_path, rules, script_fn=two_step([write]))
    await run_events(agent.start_turn("写"), answer=Choice.ALLOW_ONCE)
    await agent.hooks.drain(1)
    [note] = runner.payloads("note")
    assert note["kind"] == "approval" and note["detail"] == "write_file"


# ---- compaction (F9) ----

async def test_compact_events(tmp_path):
    rules = [shell("pre", Event.PRE_COMPACT), shell("post", Event.POST_COMPACT)]
    agent, _, runner = make(tmp_path, rules, script=SUMMARY_REPLY, history=long_history())
    await run_events(agent.start_compact(Mode.DEFAULT, Trigger.MANUAL))
    assert runner.names() == ["pre", "post"]
    pre, post = runner.payloads("pre")[0], runner.payloads("post")[0]
    assert pre["trigger"] == "manual" and post["trigger"] == "manual"
    assert post["before_tokens"] > post["after_tokens"]


async def test_auto_compact_events(tmp_path):
    rules = [shell("pre", Event.PRE_COMPACT), shell("post", Event.POST_COMPACT)]
    script = lambda i: SUMMARY_REPLY if i == 0 else [TextDelta("好")]  # noqa: E731
    agent, _, runner = make(tmp_path, rules, script_fn=script, history=long_history(),
                            window=40_000)
    events = await run_events(agent.start_turn("继续", Mode.BYPASS))
    assert events[-1].reason is StopReason.COMPLETED
    assert runner.names() == ["pre", "post"]
    assert runner.payloads("pre")[0]["trigger"] == "auto"
    assert runner.payloads("post")[0]["mode"] == "bypassPermissions"


async def test_compact_nothing_to_do_fires_nothing(tmp_path):
    rules = [shell("pre", Event.PRE_COMPACT), shell("post", Event.POST_COMPACT)]
    agent, _, runner = make(tmp_path, rules, script=SUMMARY_REPLY)
    await run_events(agent.start_compact(Mode.DEFAULT, Trigger.MANUAL))
    assert runner.names() == []


async def test_compact_failure_skips_post(tmp_path):
    rules = [shell("pre", Event.PRE_COMPACT), shell("post", Event.POST_COMPACT)]
    agent, _, runner = make(tmp_path, rules, script=[ServerError("x")], history=long_history())
    await run_events(agent.start_compact(Mode.DEFAULT, Trigger.MANUAL))
    assert runner.names() == ["pre"]


# ---- fork Skills ----

@pytest.fixture
def forker(tmp_path):
    root = tmp_path / "skills"
    root.mkdir()
    (root / "forker.md").write_text(
        "---\nname: forker\ndescription: 分叉\nmode: fork\n---\nFORK-SOP", encoding="utf-8")
    (root / "reader.md").write_text(
        "---\nname: reader\ndescription: 只读\ntools: [read_file]\n---\nREAD-SOP",
        encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    catalog = Catalog(SkillRoots(root, tmp_path / "user", empty))
    assert catalog.load() == []
    return catalog


async def test_fork_fires_stop_once_and_shares_only_once(tmp_path, forker):
    rules = [shell("done", Event.STOP), shell("first", Event.PRE_USER_MESSAGE, only_once=True),
             prompt("hint", Event.PRE_USER_MESSAGE, "子对话提示")]
    agent, provider, runner = make(tmp_path, rules, script_fn=two_step([reading()]),
                                   catalog=forker)
    events = await run_events(agent.start_fork(forker.get("forker")))
    assert isinstance(events[-1], TurnEnded) and events[-1].reason is StopReason.COMPLETED
    [stop] = runner.payloads("done")
    assert stop["iterations"] == 2 and stop["session_id"] == agent.runtime.session_id
    assert "子对话提示" in provider.reminders[0]
    assert agent.runtime.hooks.prompts == []  # the child's prompts stay in the child
    await run_events(agent.start_turn("主对话"))
    assert runner.names().count("first") == 1  # fired inside the fork, not again here
