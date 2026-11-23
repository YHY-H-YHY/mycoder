"""ch08: context management inside the agent loop (offload, auto / emergency / manual
compaction, circuit breaker, cancel)."""

import asyncio

from mycoder.agent import (
    CompactFailed,
    CompactFinished,
    CompactSkipped,
    CompactStarted,
    StopReason,
    TextChunk,
    ToolFinished,
    TurnEnded,
    TurnFailed,
    UsageReport,
)
from mycoder.agent.loop import NOTHING_TO_COMPACT, Agent, Mode
from mycoder.config import ProviderConfig
from mycoder.context.compact import SUMMARY_SYSTEM, Trigger
from mycoder.context.recovery import BOUNDARY_NOTICE
from mycoder.providers.base import ChatMessage, SystemPrompt, TextDelta, ToolCall, UsageEvent
from mycoder.providers.errors import ContextTooLongError, ServerError
from mycoder.tools import ToolContext, ToolResult, default_registry
from tests.conftest import HANG, FakeProvider, FakeTool, calls_event, engine_for, run_events

SYSTEM = SystemPrompt("系统提示", "环境信息")
KEY = "sk-fake-1234567890"
SUMMARY_REPLY = [TextDelta("<analysis>秘密分析</analysis>\n<summary>之前在改 a.txt</summary>"),
                 UsageEvent(900, 80)]
NORMAL_REPLY = [TextDelta("好的"), UsageEvent(3000, 5)]


def long_history(n=4, size=20_000):
    out = []
    for i in range(n):
        out += [ChatMessage("user", "q" * size),
                ChatMessage("assistant", "", tool_calls=(ToolCall(f"h{i}", "glob", "{}"),)),
                ChatMessage("tool", "r" * size, tool_call_id=f"h{i}"),
                ChatMessage("assistant", f"done {i}")]
    return out


def make(tmp_path, *, summary=None, normal=None, window=None, registry=None, history=()):
    """``summary(i)`` / ``normal(i)`` give the script of the i-th summary / normal request."""
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    cfg = ProviderConfig("fake", "fake", "m", KEY, None, False, window)
    provider = FakeProvider(cfg)
    counts = {"summary": 0, "normal": 0}

    def script_fn(i):
        kind = "summary" if provider.requests[i][0].stable == SUMMARY_SYSTEM else "normal"
        n = counts[kind]
        counts[kind] += 1
        fn = (summary or (lambda _: SUMMARY_REPLY)) if kind == "summary" \
            else (normal or (lambda _: NORMAL_REPLY))
        return fn(n)

    provider.script_fn = script_fn
    agent = Agent(provider, registry or default_registry(), ToolContext(tmp_path),
                  system=SYSTEM, permissions=engine_for(tmp_path))
    agent.conversation.commit(list(history))
    return agent, provider


def summary_requests(provider):
    return [i for i, r in enumerate(provider.requests) if r[0].stable == SUMMARY_SYSTEM]


def check_pairs(history):
    """Every tool result directly follows the assistant message that called it."""
    open_ids: set[str] = set()
    for m in history:
        if m.role == "tool":
            assert m.tool_call_id in open_ids
        else:
            open_ids = {c.id for c in m.tool_calls}


# ---- layer 1: offload ----

async def test_large_tool_result_offloaded(tmp_path):
    reg = default_registry()
    big = "\n".join(f"line {i} " + "x" * 90 for i in range(700))  # ~67 KB
    reg.register(FakeTool.make("dump", read_only=True,
                               result=ToolResult(big, summary="dumped")))
    agent, provider = make(tmp_path, registry=reg, normal=lambda n: [
        calls_event(("call_9", "dump", "{}"))] if n == 0 else NORMAL_REPLY)
    events = await run_events(agent.start_turn("go", Mode.BYPASS))
    finished = [e for e in events if isinstance(e, ToolFinished)]
    assert finished[0].result.content == big  # the UI still gets the full result
    saved = agent.runtime.tool_results_dir / "call_9"
    assert saved.read_text(encoding="utf-8") == big
    tool_msg = next(m for m in agent.history if m.role == "tool")
    assert len(tool_msg.content) < 3000 and str(saved) in tool_msg.content
    sent = next(m for m in provider.requests[1][1] if m.role == "tool")
    assert sent.content == tool_msg.content
    # A later turn sends exactly the same bytes (frozen preview).
    await run_events(agent.start_turn("again", Mode.BYPASS))
    again = next(m for m in provider.requests[-1][1] if m.role == "tool")
    assert again.content == tool_msg.content


async def test_no_offload_no_session_dir(tmp_path):
    agent, _ = make(tmp_path)
    await run_events(agent.start_turn("hi", Mode.BYPASS))
    assert not (tmp_path / ".mycoder" / "sessions").exists()


async def test_read_file_is_tracked(tmp_path):
    agent, _ = make(tmp_path, normal=lambda n: [
        calls_event(("r1", "read_file", '{"path": "a.txt"}'))] if n == 0 else NORMAL_REPLY)
    await run_events(agent.start_turn("read", Mode.BYPASS))
    assert agent.runtime.recent_files() == [(tmp_path / "a.txt").resolve()]


async def test_failed_read_is_not_tracked(tmp_path):
    agent, _ = make(tmp_path, normal=lambda n: [
        calls_event(("r1", "read_file", '{"path": "nope.txt"}'))] if n == 0 else NORMAL_REPLY)
    await run_events(agent.start_turn("read", Mode.BYPASS))
    assert agent.runtime.recent_files() == []


# ---- layer 2: automatic compaction ----

async def test_auto_compaction_before_request(tmp_path):
    history = long_history()
    agent, provider = make(tmp_path, window=40_000, history=history)
    events = await run_events(agent.start_turn("继续", Mode.BYPASS))
    assert summary_requests(provider) == [0]
    assert provider.tool_names[0] == [] and provider.tool_names[1] != []
    names = [type(e).__name__ for e in events]
    i = names.index("CompactStarted")
    assert names[i:i + 3] == ["CompactStarted", "UsageReport", "CompactFinished"]
    assert names.index("CompactFinished") < names.index("TextChunk")
    started = events[i]
    finished = next(e for e in events if isinstance(e, CompactFinished))
    assert started.trigger is Trigger.AUTO and finished.trigger is Trigger.AUTO
    assert finished.before > finished.after
    hist = agent.history
    assert hist[0].role == "user" and hist[0].content.startswith(BOUNDARY_NOTICE)
    assert "之前在改 a.txt" in hist[0].content and "秘密分析" not in hist[0].content
    assert hist[-1].content == "好的"
    check_pairs(hist)
    assert all(not (a.role == b.role == "user") for a, b in zip(hist, hist[1:], strict=False))
    # The normal request went out with the compacted history and anchored the estimate.
    assert provider.requests[1][1][0].content.startswith(BOUNDARY_NOTICE)
    assert agent.runtime.estimator.has_anchor
    assert events[-1] == TurnEnded(StopReason.COMPLETED, events[-1].elapsed)


async def test_tail_kept_verbatim(tmp_path):
    history = long_history()
    agent, _ = make(tmp_path, window=40_000, history=history)
    await run_events(agent.start_turn("继续", Mode.BYPASS))
    kept = agent.history[1:-2]  # after the summary, before the new user / reply
    assert len(kept) >= 5
    assert kept == history[-len(kept):]


async def test_short_history_is_skipped_silently(tmp_path):
    agent, provider = make(tmp_path, window=40_000, history=long_history(1, 10))
    agent.runtime.estimator.anchor(100_000, 0)  # far over the threshold
    events = await run_events(agent.start_turn("hi", Mode.BYPASS))
    assert not any(isinstance(e, (CompactStarted, CompactFailed)) for e in events)
    assert summary_requests(provider) == []
    assert agent.runtime.auto_failures == 0


async def test_circuit_breaker(tmp_path):
    # The server keeps reporting a context over the threshold, so every turn tries again.
    agent, provider = make(tmp_path, window=40_000, history=long_history(),
                           summary=lambda n: [ServerError("HTTP 500：down", 500)],
                           normal=lambda n: [TextDelta("ok"), UsageEvent(30_000, 5)])
    failures = []
    for turn in range(4):
        events = await run_events(agent.start_turn(f"t{turn}", Mode.BYPASS))
        assert events[-1].reason is StopReason.COMPLETED  # a failed compaction goes on
        failures += [e for e in events if isinstance(e, CompactFailed)]
    assert len(summary_requests(provider)) == 3
    assert [f.disabled for f in failures] == [False, False, True]
    assert "服务端错误" in failures[0].reason and KEY not in failures[0].reason
    assert agent.runtime.auto_disabled


async def test_manual_compact_reenables_auto(tmp_path):
    agent, provider = make(tmp_path, window=40_000, history=long_history())
    agent.runtime.auto_failures = 3
    agent.runtime.auto_disabled = True
    events = await run_events(agent.start_compact(Mode.DEFAULT))
    assert any(isinstance(e, CompactFinished) and e.trigger is Trigger.MANUAL for e in events)
    assert events[-1].reason is StopReason.COMPLETED
    assert not agent.runtime.auto_disabled and agent.runtime.auto_failures == 0
    assert not agent.runtime.estimator.has_anchor  # cleared by the compaction


async def test_no_recompaction_of_a_fresh_summary(tmp_path):
    agent, provider = make(tmp_path, history=long_history())
    await run_events(agent.start_compact())
    events = await run_events(agent.start_compact())
    assert CompactSkipped(NOTHING_TO_COMPACT) in events
    assert len(summary_requests(provider)) == 1


async def test_small_window_recovery_stays_under_budget(tmp_path):
    big = tmp_path / "big.py"
    big.write_text("x = 1\n" * 20_000, encoding="utf-8")
    agent, _ = make(tmp_path, window=40_000, history=long_history())
    agent.runtime.touch_file(big.resolve())
    await run_events(agent.start_compact())
    head = agent.history[0].content
    assert "### big.py" in head and "(content truncated)" in head
    # files budget: half the 7000-token threshold = 3500 tokens = 12250 characters
    block = head.split("### big.py\n```\n", 1)[1].split("\n(content truncated)", 1)[0]
    assert len(block) == 12250


async def test_manual_compact_short_history(tmp_path):
    agent, provider = make(tmp_path, history=long_history(1, 10))
    before = list(agent.history)
    events = await run_events(agent.start_compact())
    assert CompactSkipped(NOTHING_TO_COMPACT) in events
    assert events[-1].reason is StopReason.COMPLETED
    assert provider.requests == [] and agent.history == before


async def test_cancel_during_summary_keeps_history(tmp_path):
    history = long_history()
    agent, _ = make(tmp_path, window=40_000, history=history, summary=lambda n: [HANG])
    turn = agent.start_turn("继续", Mode.BYPASS)
    seen = []

    async def consume():
        async for e in turn.events():
            seen.append(e)
            if isinstance(e, CompactStarted):
                turn.cancel()

    await asyncio.wait_for(consume(), 10)
    assert seen[-1].reason is StopReason.CANCELLED
    assert agent.history == history


async def test_cancel_manual_compact(tmp_path):
    history = long_history()
    agent, _ = make(tmp_path, history=history, summary=lambda n: [HANG])
    turn = agent.start_compact()
    seen = []

    async def consume():
        async for e in turn.events():
            seen.append(e)
            if isinstance(e, CompactStarted):
                turn.cancel()

    await asyncio.wait_for(consume(), 10)
    assert seen[-1].reason is StopReason.CANCELLED
    assert agent.history == history


# ---- recovery content ----

async def test_recovery_has_recent_files_and_tools(tmp_path):
    agent, _ = make(tmp_path, history=long_history())
    agent.runtime.touch_file((tmp_path / "a.txt").resolve())
    await run_events(agent.start_compact(Mode.DEFAULT))
    head = agent.history[0].content
    assert "### a.txt" in head and "hello" in head
    assert "read_file, write_file, edit_file, bash, glob, grep" in head


async def test_recovery_skips_files_already_in_tail(tmp_path):
    (tmp_path / "b.txt").write_text("bee\n", encoding="utf-8")
    history = long_history()
    # the kept tail ends with a read of a.txt
    history += [ChatMessage("user", "看 a.txt"),
                ChatMessage("assistant", "", tool_calls=(
                    ToolCall("ra", "read_file", '{"path": "a.txt"}'),)),
                ChatMessage("tool", "     1\thello", tool_call_id="ra"),
                ChatMessage("assistant", "读完了")]
    agent, _ = make(tmp_path, history=history)
    agent.runtime.touch_file((tmp_path / "b.txt").resolve())
    agent.runtime.touch_file((tmp_path / "a.txt").resolve())
    await run_events(agent.start_compact())
    head = agent.history[0].content
    assert "### b.txt" in head and "### a.txt" not in head
    assert any(m.tool_call_id == "ra" for m in agent.history)  # still in the tail


async def test_after_uses_measured_ratio(tmp_path):
    agent, _ = make(tmp_path, history=long_history())
    agent.runtime.estimator.anchor(10_000, 70_000)  # 7 characters per token, measured
    events = await run_events(agent.start_compact())
    done = next(e for e in events if isinstance(e, CompactFinished))
    chars_estimate = -(-sum(len(m.content) for m in agent.history) // 3.5)
    assert done.after < chars_estimate  # scaled by the measured ratio, not by 3.5


async def test_plan_mode_recovery_lists_read_only_tools(tmp_path):
    agent, _ = make(tmp_path, history=long_history())
    await run_events(agent.start_compact(Mode.PLAN))
    head = agent.history[0].content
    tools_line = head.rsplit("## 当前可用工具\n\n", 1)[1]
    assert tools_line == "read_file, glob, grep"


# ---- emergency compaction (F7) ----

async def test_emergency_compaction_then_retry(tmp_path):
    agent, provider = make(tmp_path, history=long_history(), normal=lambda n: [
        ContextTooLongError("HTTP 400：maximum context length", 400)] if n == 0
        else NORMAL_REPLY)
    events = await run_events(agent.start_turn("继续", Mode.BYPASS))
    assert summary_requests(provider) == [1] and len(provider.requests) == 3
    assert CompactStarted(Trigger.EMERGENCY) in events
    assert not any(isinstance(e, TurnFailed) for e in events)
    assert any(isinstance(e, TextChunk) for e in events)
    assert events[-1].reason is StopReason.COMPLETED
    assert provider.requests[2][1][0].content.startswith(BOUNDARY_NOTICE)


async def test_emergency_retry_overflows_again(tmp_path):
    agent, provider = make(tmp_path, history=long_history(), normal=lambda n: [
        ContextTooLongError("HTTP 400：maximum context length", 400)])
    events = await run_events(agent.start_turn("继续", Mode.BYPASS))
    assert len(provider.requests) == 3  # normal, summary, retry
    failed = [e for e in events if isinstance(e, TurnFailed)]
    assert len(failed) == 1 and isinstance(failed[0].error, ContextTooLongError)
    assert "/compact" in failed[0].error.hint
    assert events[-1].reason is StopReason.ERROR


async def test_emergency_with_nothing_to_compact(tmp_path):
    agent, provider = make(tmp_path, history=long_history(1, 10), normal=lambda n: [
        ContextTooLongError("HTTP 400：maximum context length", 400)])
    events = await run_events(agent.start_turn("hi", Mode.BYPASS))
    assert CompactFailed(Trigger.EMERGENCY, NOTHING_TO_COMPACT) in events
    assert isinstance(next(e for e in events if isinstance(e, TurnFailed)).error,
                      ContextTooLongError)
    assert len(provider.requests) == 1


async def test_emergency_failure_does_not_count_for_breaker(tmp_path):
    agent, _ = make(tmp_path, history=long_history(),
                    summary=lambda n: [ServerError("HTTP 500：down", 500)],
                    normal=lambda n: [ContextTooLongError("HTTP 400：context length", 400)])
    for _ in range(3):
        await run_events(agent.start_turn("x", Mode.BYPASS))
    assert agent.runtime.auto_failures == 0 and not agent.runtime.auto_disabled


# ---- session runtime across turns (F9) ----

async def test_runtime_survives_turns_and_modes(tmp_path):
    agent, _ = make(tmp_path)
    sid = agent.runtime.session_id
    for mode in (Mode.BYPASS, Mode.PLAN, Mode.DEFAULT):
        await run_events(agent.start_turn("hi", mode))
    assert agent.runtime.session_id == sid


async def test_usage_of_summary_reported(tmp_path):
    agent, _ = make(tmp_path, history=long_history())
    events = await run_events(agent.start_compact())
    assert UsageReport(900, 80, 0) in events
