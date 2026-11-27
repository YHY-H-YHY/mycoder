"""ch12 F24-F27: dispatch order, blocking, only_once, async rules and background tasks."""

import asyncio
from pathlib import Path

import pytest

from mycoder.hook import (
    Atom,
    Combine,
    Condition,
    Event,
    HookEngine,
    HookRule,
    HookState,
    Outcome,
    PromptAction,
    ShellAction,
)
from mycoder.permission.matcher import compile_spec


def rule(name, event=Event.PRE_TOOL_USE, *, cond=None, once=False, is_async=False):
    return HookRule(name, event, ShellAction(name), Path("h.yaml"), cond, once, is_async)


def tool_is(name):
    return Condition(Combine.ALL_OF, (Atom("tool_name", compile_spec(
        {"type": "exact", "value": name})),))


class FakeRunner:
    def __init__(self, outcomes=None, delay=0.0, crash=()):
        self.calls = []
        self.outcomes = outcomes or {}
        self.delay = delay
        self.crash = set(crash)

    async def __call__(self, rule, payload, state, *, cwd, blocking):
        self.calls.append((rule.name, payload, blocking))
        if rule.name in self.crash:
            raise RuntimeError("boom")
        if self.delay:
            await asyncio.sleep(self.delay)
        return Outcome(*self.outcomes.get(rule.name, ("ok",)))


def engine(rules, runner):
    return HookEngine(rules, [Path("h.yaml")], cwd=Path("."), runner=runner)


async def test_order_and_event_filter():
    runner = FakeRunner()
    e = engine([rule("a"), rule("s", Event.STOP), rule("b")], runner)
    result = await e.dispatch(Event.PRE_TOOL_USE, {"tool_name": "bash"}, HookState())
    assert not result.blocked
    assert [c[0] for c in runner.calls] == ["a", "b"]
    assert runner.calls[0][1] == {"event": "PreToolUse", "tool_name": "bash"}
    assert runner.calls[0][2] is True  # blocking event


async def test_first_block_wins():
    runner = FakeRunner({"b": ("blocked", "no")})
    e = engine([rule("a"), rule("b"), rule("c")], runner)
    result = await e.dispatch(Event.PRE_TOOL_USE, {}, HookState())
    assert (result.blocked_by, result.reason) == ("b", "no")
    assert result.message == "[hook b] no"
    assert [c[0] for c in runner.calls] == ["a", "b"]


async def test_block_ignored_on_non_blocking_event():
    runner = FakeRunner({"a": ("blocked", "x")})
    e = engine([rule("a", Event.STOP), rule("b", Event.STOP)], runner)
    result = await e.dispatch(Event.STOP, {}, HookState())
    assert not result.blocked and len(runner.calls) == 2
    assert runner.calls[0][2] is False


async def test_condition_filters():
    runner = FakeRunner()
    e = engine([rule("w", cond=tool_is("write_file")), rule("b", cond=tool_is("bash"))], runner)
    await e.dispatch(Event.PRE_TOOL_USE, {"tool_name": "bash"}, HookState())
    assert [c[0] for c in runner.calls] == ["b"]


async def test_only_once_per_state():
    runner = FakeRunner({"once": ("failed", "x")})
    e = engine([rule("once", Event.PRE_USER_MESSAGE, once=True)], runner)
    state = HookState()
    for _ in range(3):
        await e.dispatch(Event.PRE_USER_MESSAGE, {}, state)
    assert len(runner.calls) == 1  # a failure counts as run
    await e.dispatch(Event.PRE_USER_MESSAGE, {}, HookState())  # a new session
    assert len(runner.calls) == 2
    child = state.child()
    await e.dispatch(Event.PRE_USER_MESSAGE, {}, child)
    assert len(runner.calls) == 2  # a fork shares the record


async def test_only_once_needs_condition_hit():
    runner = FakeRunner()
    e = engine([rule("w", cond=tool_is("write_file"), once=True)], runner)
    state = HookState()
    await e.dispatch(Event.PRE_TOOL_USE, {"tool_name": "bash"}, state)
    assert state.fired == set()
    await e.dispatch(Event.PRE_TOOL_USE, {"tool_name": "write_file"}, state)
    assert state.fired == {"w"}


async def test_async_rule_does_not_wait_or_block():
    runner = FakeRunner({"bg": ("blocked", "x")}, delay=0.3)
    e = engine([rule("bg", Event.STOP, is_async=True), rule("after", Event.STOP)], runner)
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    result = await e.dispatch(Event.STOP, {}, HookState())
    assert not result.blocked
    assert e.pending == 1
    await e.drain(2)
    assert e.pending == 0 and loop.time() - t0 < 1.5
    assert sorted(c[0] for c in runner.calls) == ["after", "bg"]
    assert all(c[2] is False for c in runner.calls)


async def test_drain_cancels_leftovers():
    runner = FakeRunner(delay=10)
    e = engine([rule("slow", Event.STOP, is_async=True)], runner)
    await e.dispatch(Event.STOP, {}, HookState())
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    await e.drain(0.2)
    assert loop.time() - t0 < 2 and e.pending == 0


async def test_crashing_runner_is_skipped():
    runner = FakeRunner(crash={"a"})
    e = engine([rule("a"), rule("b")], runner)
    result = await e.dispatch(Event.PRE_TOOL_USE, {}, HookState())
    assert not result.blocked and [c[0] for c in runner.calls] == ["a", "b"]


async def test_cancel_propagates():
    runner = FakeRunner(delay=5)
    e = engine([rule("a")], runner)
    task = asyncio.create_task(e.dispatch(Event.PRE_TOOL_USE, {}, HookState()))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_background_runs_in_order():
    order = []

    class Slow(FakeRunner):
        async def __call__(self, rule, payload, state, *, cwd, blocking):
            await asyncio.sleep(0.2 if rule.name == "end" else 0)
            order.append(rule.name)
            return Outcome("ok")

    e = engine([rule("end", Event.SESSION_END), rule("start", Event.SESSION_START)], Slow())
    e.background(Event.SESSION_END, {}, HookState())
    task = e.background(Event.SESSION_START, {}, HookState())
    await task
    assert order == ["end", "start"]
    assert e.background(Event.STOP, {}, HookState()) is None  # no rule: no task


async def test_no_rules_no_work():
    runner = FakeRunner()
    e = engine([], runner)
    assert not e and not e.has(Event.STOP)
    assert not (await e.dispatch(Event.STOP, {}, HookState())).blocked
    assert runner.calls == []


async def test_real_prompt_action_through_engine():
    e = HookEngine([HookRule("p", Event.SESSION_START, PromptAction("hi"), Path("h"))],
                   [], cwd=Path("."))
    state = HookState()
    await e.dispatch(Event.SESSION_START, {}, state)
    assert state.prompts == ["hi"]
