"""The ReAct loop: iterations, stop conditions, history consistency, cancel, Plan Mode."""

import asyncio
import time

from mycoder.agent import (
    IterationStarted,
    StopReason,
    TextChunk,
    ToolFinished,
    TurnEnded,
    TurnFailed,
    UsageReport,
)
from mycoder.agent.loop import (
    CANCELLED_RESULT,
    HISTORY_NOTES,
    MAX_ITERATIONS,
    MAX_UNKNOWN_STREAK,
    Agent,
    Mode,
)
from mycoder.prompt import plan_reminder
from mycoder.providers.base import (
    ChatMessage,
    SystemPrompt,
    TextDelta,
    ThinkingDelta,
    UsageEvent,
)
from mycoder.providers.errors import InternalError, ServerError, StreamInterruptedError
from mycoder.tools import ToolContext, ToolRegistry, default_registry
from tests.conftest import (
    HANG,
    FakeProvider,
    FakeTool,
    calls_event,
    engine_for,
    kinds,
    provider_cfg,
    run_events,
)

SYSTEM = SystemPrompt("系统提示", "环境信息")


class BypassAgent(Agent):
    """The ch04/ch05 loop tests are not about permissions: run them in bypass mode."""

    def start_turn(self, user_text, mode=Mode.BYPASS):
        return super().start_turn(user_text, mode)


def read_call(id="r1", path="a.txt"):
    return calls_event((id, "read_file", f'{{"path": "{path}"}}'))


def make_agent(tmp_path, script=None, script_fn=None, registry=None, thinking=False):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    provider = FakeProvider(provider_cfg(thinking=thinking), script=script or [],
                            script_fn=script_fn)
    if script and isinstance(script[0], list):
        provider.per_request = True
    agent = BypassAgent(provider, registry or default_registry(), ToolContext(tmp_path),
                        system=SYSTEM, permissions=engine_for(tmp_path))
    return agent, provider


def roles(messages):
    return [m.role for m in messages]


def assert_well_formed(messages):
    """Every assistant tool call is answered by exactly one following tool message."""
    i = 0
    while i < len(messages):
        m = messages[i]
        if m.role == "assistant" and m.tool_calls:
            ids = [c.id for c in m.tool_calls]
            answers = messages[i + 1:i + 1 + len(ids)]
            assert [a.role for a in answers] == ["tool"] * len(ids), messages
            assert [a.tool_call_id for a in answers] == ids
            i += 1 + len(ids)
        else:
            assert m.role in ("user", "assistant"), messages
            i += 1


# ---- T10: natural completion and multiple iterations ----

async def test_plain_reply_completes_in_one_request(tmp_path):
    agent, provider = make_agent(tmp_path, [TextDelta("你"), TextDelta("好")])
    events = await run_events(agent.start_turn("hi"))
    assert len(provider.requests) == 1
    assert kinds(events) == ["IterationStarted", "TextChunk", "TextChunk", "TurnEnded"]
    assert events[-1].reason is StopReason.COMPLETED
    assert roles(agent.history) == ["user", "assistant"]
    assert agent.history[1].content == "你好"


async def test_three_iterations(tmp_path):
    script = [
        [TextDelta("先读"), read_call("r1")],
        [calls_event(("g1", "glob", '{"pattern": "*.txt"}'))],
        [TextDelta("完成")],
    ]
    agent, provider = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q"))
    assert len(provider.requests) == 3
    assert [e.n for e in events if isinstance(e, IterationStarted)] == [1, 2, 3]
    assert events[-1] == TurnEnded(StopReason.COMPLETED, events[-1].elapsed)
    assert roles(agent.history) == ["user", "assistant", "tool", "assistant", "tool",
                                    "assistant"]
    assert agent.history[1].content == "先读"
    third_request = provider.requests[2][1]
    assert "hello" in third_request[2].content  # read_file result fed back
    assert "a.txt" in third_request[4].content  # glob result fed back
    assert not any("单轮" in m.content for m in agent.history)
    assert_well_formed(agent.history)


async def test_tool_events_in_order(tmp_path):
    agent, _ = make_agent(tmp_path, [[read_call()], [TextDelta("ok")]])
    events = await run_events(agent.start_turn("q"))
    assert kinds(events) == ["IterationStarted", "ToolStarted", "ToolFinished",
                             "IterationStarted", "TextChunk", "TurnEnded"]
    assert events[1].display_name == "Read" and events[1].key_arg == "a.txt"
    assert not events[2].result.is_error


async def test_usage_reported_per_request(tmp_path):
    agent, _ = make_agent(tmp_path, [[read_call(), UsageEvent(10, 1)],
                                     [TextDelta("ok"), UsageEvent(20, 2)]])
    events = await run_events(agent.start_turn("q"))
    assert [e for e in events if isinstance(e, UsageReport)] == [UsageReport(10, 1),
                                                                 UsageReport(20, 2)]


async def test_missing_usage_is_fine(tmp_path):
    agent, _ = make_agent(tmp_path, [TextDelta("ok")])
    events = await run_events(agent.start_turn("q"))
    assert not [e for e in events if isinstance(e, UsageReport)]


async def test_next_turn_carries_history(tmp_path):
    agent, provider = make_agent(tmp_path, [[read_call()], [TextDelta("一")],
                                            [TextDelta("二")]])
    await run_events(agent.start_turn("第一问"))
    await run_events(agent.start_turn("第二问"))
    sent = provider.requests[2][1]
    assert roles(sent) == ["user", "assistant", "tool", "assistant", "user"]
    assert sent[-1].content == "第二问"
    assert provider.requests[0][0] == SYSTEM


async def test_reasoning_and_thinking_flag_are_passed_back(tmp_path):
    agent, provider = make_agent(
        tmp_path, [[ThinkingDelta("想"), read_call()], [TextDelta("ok")]], thinking=True)
    events = await run_events(agent.start_turn("q"))
    assert not any(isinstance(e, TextChunk) and "想" in e.text for e in events)
    assert agent.history[1].reasoning == "想"
    assert provider.requests[1][1][1].reasoning == "想"
    assert provider.requests[0][2] is True


async def test_concurrent_batch_inside_the_loop(tmp_path):
    reg = ToolRegistry()
    reg.register(FakeTool.make("slow_read", "SlowRead", result=0.3, read_only=True))
    reg.register(FakeTool.make("quick_read", "QuickRead", result=0.3, read_only=True))
    script = [[calls_event(("a", "slow_read", "{}"), ("b", "quick_read", "{}"))],
              [TextDelta("ok")]]
    agent, _ = make_agent(tmp_path, script, registry=reg)
    t0 = time.monotonic()
    await run_events(agent.start_turn("q"))
    assert time.monotonic() - t0 < 0.5
    assert [m.tool_call_id for m in agent.history if m.role == "tool"] == ["a", "b"]


# ---- T11: stop conditions ----

async def test_iteration_limit(tmp_path):
    agent, provider = make_agent(
        tmp_path, script_fn=lambda i: [read_call(f"r{i}")])
    events = await run_events(agent.start_turn("loop forever"))
    assert len(provider.requests) == MAX_ITERATIONS == 50
    assert events[-1].reason is StopReason.MAX_ITERATIONS
    tool_messages = [m for m in agent.history if m.role == "tool"]
    assert len(tool_messages) == 50
    assert tool_messages[-1].tool_call_id == "r49"
    assert agent.history[-1] == ChatMessage("assistant", HISTORY_NOTES[StopReason.MAX_ITERATIONS])
    assert_well_formed(agent.history)


async def test_unknown_tool_streak_stops(tmp_path):
    agent, provider = make_agent(
        tmp_path, script_fn=lambda i: [calls_event((f"x{i}", "nope", "{}"))])
    events = await run_events(agent.start_turn("q"))
    assert len(provider.requests) == MAX_UNKNOWN_STREAK == 3
    assert events[-1].reason is StopReason.UNKNOWN_TOOLS
    errors = [m.content for m in agent.history if m.role == "tool"]
    assert len(errors) == 3 and all("未知工具" in e for e in errors)
    assert agent.history[-1].content == HISTORY_NOTES[StopReason.UNKNOWN_TOOLS]


async def test_known_tool_resets_unknown_streak(tmp_path):
    nope = [calls_event(("x", "nope", "{}"))]
    script = [nope, nope, [read_call()], nope, nope, [TextDelta("done")]]
    agent, provider = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q"))
    assert len(provider.requests) == 6
    assert events[-1].reason is StopReason.COMPLETED


async def test_first_request_failure_leaves_history_untouched(tmp_path):
    agent, _ = make_agent(tmp_path, [ServerError("HTTP 500：oops", 500)])
    events = await run_events(agent.start_turn("q"))
    assert kinds(events) == ["IterationStarted", "TurnFailed", "TurnEnded"]
    assert isinstance(events[1].error, ServerError)
    assert events[-1].reason is StopReason.ERROR
    assert agent.history == []


async def test_failure_in_second_iteration_keeps_first(tmp_path):
    script = [[read_call()], [TextDelta("半截"), StreamInterruptedError("断了")]]
    agent, _ = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q"))
    assert events[-1].reason is StopReason.ERROR
    assert roles(agent.history) == ["user", "assistant", "tool", "assistant"]
    assert agent.history[-1].content == HISTORY_NOTES[StopReason.ERROR]
    assert not any("半截" in m.content for m in agent.history)
    assert_well_formed(agent.history)


async def test_next_turn_after_failure_is_well_formed(tmp_path):
    script = [[read_call()], [StreamInterruptedError("断了")], [TextDelta("好了")]]
    agent, provider = make_agent(tmp_path, script)
    await run_events(agent.start_turn("q"))
    events = await run_events(agent.start_turn("再试"))
    assert events[-1].reason is StopReason.COMPLETED
    assert_well_formed(provider.requests[2][1])


async def test_unexpected_exception_becomes_internal_error(tmp_path):
    agent, _ = make_agent(tmp_path, [RuntimeError("boom")])
    events = await run_events(agent.start_turn("q"))
    failed = [e for e in events if isinstance(e, TurnFailed)]
    assert isinstance(failed[0].error, InternalError)
    assert "boom" in failed[0].error.detail
    assert isinstance(events[-1], TurnEnded)


# ---- T12: cancel and history consistency ----

async def next_event(it, kind):
    """Advance the event iterator until an event of ``kind`` arrives."""
    async for ev in it:
        if isinstance(ev, kind):
            return ev
    raise AssertionError(f"no {kind.__name__}")


async def test_cancel_while_streaming_first_iteration(tmp_path):
    agent, _ = make_agent(tmp_path, [TextDelta("半"), HANG])
    turn = agent.start_turn("q")
    it = turn.events()
    await next_event(it, TextChunk)
    turn.cancel()
    rest = [ev async for ev in it]
    assert rest[-1].reason is StopReason.CANCELLED
    assert agent.history == []


async def test_cancel_while_streaming_later_iteration(tmp_path):
    agent, _ = make_agent(tmp_path, [[read_call()], [TextDelta("半"), HANG]])
    turn = agent.start_turn("q")
    it = turn.events()
    await next_event(it, TextChunk)
    turn.cancel()
    rest = [ev async for ev in it]
    assert rest[-1].reason is StopReason.CANCELLED
    assert roles(agent.history) == ["user", "assistant", "tool", "assistant"]
    assert agent.history[-1].content == HISTORY_NOTES[StopReason.CANCELLED]
    assert_well_formed(agent.history)


def slow_registry():
    reg = ToolRegistry()
    reg.register(FakeTool.make("fast_read", "FastRead", result=0.01, read_only=True))
    reg.register(FakeTool.make("slow_read", "SlowRead", result=5.0, read_only=True))
    return reg


SLOW_SCRIPT = [[calls_event(("f", "fast_read", "{}"), ("s", "slow_read", "{}"))],
               [TextDelta("继续好了")]]


async def test_cancel_while_tools_run(tmp_path):
    agent, _ = make_agent(tmp_path, SLOW_SCRIPT, registry=slow_registry())
    t0 = time.monotonic()
    turn = agent.start_turn("q")
    it = turn.events()
    first = await next_event(it, ToolFinished)
    assert first.call_id == "f"
    turn.cancel()
    rest = [ev async for ev in it]
    assert time.monotonic() - t0 < 1.0
    cancelled = [ev for ev in rest if isinstance(ev, ToolFinished)]
    assert [ev.call_id for ev in cancelled] == ["s"]
    assert cancelled[0].result.is_error and cancelled[0].result.content == CANCELLED_RESULT
    assert rest[-1].reason is StopReason.CANCELLED
    tools = [m for m in agent.history if m.role == "tool"]
    assert [(m.tool_call_id, m.content) for m in tools] == [("f", "slept"),
                                                             ("s", CANCELLED_RESULT)]
    assert agent.history[-1].content == HISTORY_NOTES[StopReason.CANCELLED]
    assert_well_formed(agent.history)


async def test_continue_after_cancel(tmp_path):
    agent, provider = make_agent(tmp_path, SLOW_SCRIPT, registry=slow_registry())
    turn = agent.start_turn("q")
    it = turn.events()
    await next_event(it, ToolFinished)
    turn.cancel()
    [ev async for ev in it]
    events = await run_events(agent.start_turn("继续"))
    assert events[-1].reason is StopReason.COMPLETED
    assert_well_formed(provider.requests[-1][1])
    assert provider.requests[-1][1][-1].content == "继续"


async def test_cancel_is_idempotent_and_safe_after_end(tmp_path):
    agent, _ = make_agent(tmp_path, [TextDelta("半"), HANG])
    turn = agent.start_turn("q")
    it = turn.events()
    await next_event(it, TextChunk)
    turn.cancel()
    turn.cancel()
    rest = [ev async for ev in it]
    assert [type(e).__name__ for e in rest].count("TurnEnded") == 1
    turn.cancel()
    assert turn.done


async def test_cancel_before_the_task_runs(tmp_path):
    agent, provider = make_agent(tmp_path, [TextDelta("x")])
    turn = agent.start_turn("q")
    turn.cancel()
    events = await asyncio.wait_for(run_events(turn), 1.0)
    assert kinds(events) == ["TurnEnded"]
    assert events[0].reason is StopReason.CANCELLED
    assert agent.history == [] and provider.requests == []


async def test_consumer_leaving_early_cancels_the_task(tmp_path):
    agent, _ = make_agent(tmp_path, [TextDelta("半"), HANG])
    turn = agent.start_turn("q")
    it = turn.events()
    async for ev in it:
        if isinstance(ev, TextChunk):
            break
    await it.aclose()
    assert turn.done

# ---- T13: Plan Mode ----

async def test_plan_mode_offers_read_only_tools_and_reminder(tmp_path):
    agent, provider = make_agent(tmp_path, [TextDelta("计划：…")])
    await run_events(agent.start_turn("给项目加日志", Mode.PLAN))
    assert provider.tool_names[0] == ["read_file", "glob", "grep"]
    assert provider.requests[0][0] is SYSTEM  # the system prompt no longer changes with mode
    assert provider.reminders[0] == plan_reminder(1)
    assert "<system-reminder>" in provider.reminders[0]


async def test_plan_mode_blocks_side_effects(tmp_path):
    write = [calls_event(("w", "write_file", '{"path": "new.txt", "content": "x"}'))]
    agent, provider = make_agent(tmp_path, [write, write, write, [TextDelta("计划")]])
    events = await run_events(agent.start_turn("q", Mode.PLAN))
    assert not (tmp_path / "new.txt").exists()
    results = [m.content for m in agent.history if m.role == "tool"]
    assert len(results) == 3 and all("计划模式下不可用" in r for r in results)
    finished = [e for e in events if isinstance(e, ToolFinished)]
    assert all(e.result.is_error for e in finished)
    assert events[-1].reason is StopReason.COMPLETED  # blocked calls are not unknown tools
    assert len(provider.requests) == 4


async def test_normal_mode_offers_all_tools(tmp_path):
    agent, provider = make_agent(tmp_path, [[read_call()], [TextDelta("ok")]])
    await run_events(agent.start_turn("q"))
    assert len(provider.tool_names[0]) == 6
    assert provider.reminders == ["", ""]
    assert provider.requests[0][0] is SYSTEM


# ---- ch05: reminders, system sections, cache hits ----

async def test_plan_reminder_cadence(tmp_path):
    script = [[read_call(f"r{i}")] for i in range(5)] + [[TextDelta("计划")]]
    agent, provider = make_agent(tmp_path, script)
    await run_events(agent.start_turn("q", Mode.PLAN))
    assert len(provider.requests) == 6
    full, brief = plan_reminder(1), plan_reminder(2)
    assert full != brief
    assert provider.reminders == [full, brief, brief, brief, full, brief]


async def test_reminder_never_reaches_history(tmp_path):
    agent, provider = make_agent(tmp_path, [[read_call()], [TextDelta("计划")]])
    await run_events(agent.start_turn("q", Mode.PLAN))
    assert not any("system-reminder" in m.content for m in agent.history)
    for _, messages, _ in provider.requests:
        assert not any("system-reminder" in m.content for m in messages)
    assert_well_formed(agent.history)


async def test_same_system_and_tools_every_request(tmp_path):
    script = [[read_call("r1")], [read_call("r2")], [TextDelta("ok")]]
    agent, provider = make_agent(tmp_path, script)
    await run_events(agent.start_turn("q"))
    provider.script, provider.per_request = [TextDelta("plan")], False
    await run_events(agent.start_turn("q2", Mode.PLAN))
    assert all(r[0] is SYSTEM for r in provider.requests)
    assert provider.tool_names[0] == provider.tool_names[1] == provider.tool_names[2]


async def test_cache_hits_passed_through(tmp_path):
    agent, _ = make_agent(tmp_path, [[read_call(), UsageEvent(10, 1, 7)],
                                     [TextDelta("ok"), UsageEvent(20, 2)]])
    events = await run_events(agent.start_turn("q"))
    assert [e for e in events if isinstance(e, UsageReport)] == [UsageReport(10, 1, 7),
                                                                  UsageReport(20, 2, 0)]


async def test_cancel_then_new_turn_restarts_cadence(tmp_path):
    agent, provider = make_agent(tmp_path, script_fn=lambda i: (
        [read_call(f"r{i}")] if i == 0 else [HANG] if i == 1 else [TextDelta("ok")]))
    turn = agent.start_turn("q", Mode.PLAN)
    async for ev in turn.events():
        if isinstance(ev, IterationStarted) and ev.n == 2:
            await asyncio.sleep(0.01)
            turn.cancel()
    await run_events(agent.start_turn("继续", Mode.PLAN))
    assert provider.reminders == [plan_reminder(1), plan_reminder(2), plan_reminder(1)]
    last_messages = provider.requests[-1][1]
    assert last_messages[-1] == ChatMessage("user", "继续")
    assert_well_formed(last_messages)


async def test_accept_edits_mode_runs_writes(tmp_path):
    write = [calls_event(("w", "write_file", '{"path": "new.txt", "content": "x"}'))]
    agent, _ = make_agent(tmp_path, [write, [TextDelta("done")]])
    await run_events(agent.start_turn("q", Mode.ACCEPT_EDITS))
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "x"


# ---- carried over from the ch03 agent tests ----

async def test_elapsed_reported(tmp_path):
    from tests.conftest import FakeClock

    clock = FakeClock()
    agent, _ = make_agent(tmp_path, [TextDelta("a"), lambda: clock.advance(2.5)])
    agent._clock = clock
    events = await run_events(agent.start_turn("q"))
    assert events[-1].elapsed == 2.5


async def test_tool_specs_offered_on_every_request(tmp_path):
    agent, provider = make_agent(tmp_path, [[read_call()], [read_call("r2")], [TextDelta("ok")]])
    await run_events(agent.start_turn("q"))
    assert all(len(names) == 6 for names in provider.tool_names)
    assert len(provider.tool_names) == 3


async def test_errors_are_results_and_the_loop_goes_on(tmp_path):
    script = [[calls_event(("a", "read_file", '{"path": "missing.txt"}'),
                           ("b", "nope", "{}"),
                           ("c", "read_file", "{bad json"),
                           ("d", "read_file", '{"path": "a.txt"}'))],
              [TextDelta("看完了")]]
    agent, provider = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q"))
    finished = {e.call_id: e.result for e in events if isinstance(e, ToolFinished)}
    assert [finished[k].is_error for k in "abcd"] == [True, True, True, False]
    assert events[-1].reason is StopReason.COMPLETED
    sent = [m.tool_call_id for m in provider.requests[1][1] if m.role == "tool"]
    assert sent == ["a", "b", "c", "d"]


async def test_tool_crash_does_not_end_turn(tmp_path):
    reg = ToolRegistry()
    reg.register(FakeTool.make("boom", "Boom", result=RuntimeError("kaboom")))
    agent, _ = make_agent(tmp_path, [[calls_event(("x", "boom", "{}"))], [TextDelta("ok")]],
                          registry=reg)
    events = await run_events(agent.start_turn("q"))
    [finished] = [e for e in events if isinstance(e, ToolFinished)]
    assert finished.result.is_error and "kaboom" in finished.result.content
    assert events[-1].reason is StopReason.COMPLETED


async def test_logs_have_tool_name_and_key_arg_but_not_content(tmp_path, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="mycoder")
    agent, _ = make_agent(tmp_path, [[read_call(), UsageEvent(7, 3)], [TextDelta("ok")]])
    await run_events(agent.start_turn("q"))
    text = caplog.text
    assert "read_file(a.txt)" in text
    assert "in=7 out=3" in text
    assert "turn ended: completed after 2 iteration(s)" in text
    assert "hello" not in text  # file content never logged
    assert "sk-fake" not in text
