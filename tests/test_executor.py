import asyncio
import time

import pytest

from mycoder.agent.events import ToolFinished, ToolStarted
from mycoder.agent.executor import USER_DENIED, execute_batched, plan_batches
from mycoder.permission import Choice, Decision, Source, Verdict
from mycoder.providers.base import ToolCall
from mycoder.tools import default_registry
from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.registry import ToolRegistry

ARGS = {
    "R": ("read_file", '{"path": "a"}'),
    "G": ("glob", '{"pattern": "*"}'),
    "S": ("grep", '{"pattern": "x"}'),
    "W": ("write_file", '{"path": "a", "content": "x"}'),
    "B": ("bash", '{"command": "ls"}'),
    "?": ("nope", "{}"),
}


def prepared_of(letters: str):
    reg = default_registry()
    return [reg.prepare(ToolCall(f"c{i}", *ARGS[ch])) for i, ch in enumerate(letters)]


# ---- plan_batches (T7) ----

@pytest.mark.parametrize(("letters", "expected"), [
    ("RGWSR", [[0, 1], [2], [3, 4]]),
    ("WB", [[0], [1]]),
    ("R", [[0]]),
    ("", []),
    ("R?R", [[0, 1, 2]]),
    ("W?W", [[0], [1], [2]]),
    ("RRW", [[0, 1], [2]]),
    ("WRR", [[0], [1, 2]]),
])
def test_plan_batches(letters, expected):
    assert plan_batches(prepared_of(letters)) == expected


# ---- execute_batched (T8) ----

class Probe(Tool):
    """Sleeps ``delay`` seconds and records (name, start, end) in a shared log."""

    description = "probe"
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": []}
    key_param = "path"

    def __init__(self, name: str, delay: float, read_only: bool, log: list) -> None:
        self.name = name
        self.display_name = name.upper()
        self.read_only = read_only
        self.delay = delay
        self.log = log

    async def run(self, args, ctx):
        start = time.monotonic()
        await asyncio.sleep(self.delay)
        self.log.append((self.name, start, time.monotonic()))
        return ToolResult(f"{self.name} done", summary=self.name)


def setup(*specs):
    """specs: (name, delay, read_only). Returns registry, prepared calls, timing log."""
    log: list = []
    reg = ToolRegistry()
    for name, delay, ro in specs:
        reg.register(Probe(name, delay, ro, log))
    prepared = [reg.prepare(ToolCall(f"id-{name}", name, "{}")) for name, _, _ in specs]
    return reg, prepared, log


async def run(reg, prepared, ctx_path):
    events: list = []
    results: list = [None] * len(prepared)
    await execute_batched(prepared, reg, ToolContext(ctx_path), events.append, results)
    return events, results


async def test_read_only_calls_run_concurrently(tmp_path):
    reg, prepared, _ = setup(("r1", 0.3, True), ("r2", 0.3, True))
    t0 = time.monotonic()
    await run(reg, prepared, tmp_path)
    assert time.monotonic() - t0 < 0.5


async def test_write_waits_for_earlier_reads(tmp_path):
    reg, prepared, log = setup(("r1", 0.2, True), ("r2", 0.2, True), ("w", 0.01, False))
    await run(reg, prepared, tmp_path)
    times = {name: (start, end) for name, start, end in log}
    assert times["w"][0] >= max(times["r1"][1], times["r2"][1])


async def test_results_and_events_keep_call_order(tmp_path):
    reg, prepared, _ = setup(("slow", 0.3, True), ("fast", 0.05, True))
    events, results = await run(reg, prepared, tmp_path)
    assert [r.content for r in results] == ["slow done", "fast done"]
    kinds = [(type(e).__name__, e.call_id) for e in events]
    assert kinds[:2] == [("ToolStarted", "id-slow"), ("ToolStarted", "id-fast")]
    assert kinds[2:] == [("ToolFinished", "id-fast"), ("ToolFinished", "id-slow")]
    started = [e for e in events if isinstance(e, ToolStarted)]
    assert started[0].display_name == "SLOW"


async def test_each_result_belongs_to_its_call(tmp_path):
    reg, prepared, _ = setup(("a", 0.05, True), ("b", 0.01, True), ("w", 0.01, False),
                             ("c", 0.02, True))
    events, results = await run(reg, prepared, tmp_path)
    assert [r.content for r in results] == ["a done", "b done", "w done", "c done"]
    finished = {e.call_id: e.result.content for e in events if isinstance(e, ToolFinished)}
    assert finished == {"id-a": "a done", "id-b": "b done", "id-w": "w done", "id-c": "c done"}


async def test_unknown_calls_produce_errors_without_running(tmp_path):
    reg, prepared, log = setup(("r", 0.01, True))
    prepared.append(reg.prepare(ToolCall("id-x", "nope", "{}")))
    _, results = await run(reg, prepared, tmp_path)
    assert results[0].content == "r done"
    assert results[1].is_error and "未知工具" in results[1].content
    assert [name for name, _, _ in log] == ["r"]


async def test_cancellation_keeps_finished_results(tmp_path):
    reg, prepared, _ = setup(("quick", 0.05, True), ("slow", 5.0, True))
    results: list = [None] * 2
    task = asyncio.create_task(
        execute_batched(prepared, reg, ToolContext(tmp_path), lambda e: None, results))
    t0 = time.monotonic()
    await asyncio.sleep(0.2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - t0 < 1.0
    assert results[0].content == "quick done"
    assert results[1] is None


# ---- ch06 T7: approvals ----

ASK = Verdict(Decision.ASK, Source.MODE, "default 模式下命令执行需要确认")


def test_plan_batches_isolates_calls_needing_approval():
    prepared = prepared_of("RRRW")
    assert plan_batches(prepared, [None, ASK, None, None]) == [[0], [1], [2], [3]]
    assert plan_batches(prepared_of("RRW"), [None, None, None]) == [[0, 1], [2]]
    assert plan_batches(prepared_of("RRW")) == [[0, 1], [2]]


async def run_with_answer(reg, prepared, ctx_path, asks, choice):
    events: list = []
    results: list = [None] * len(prepared)
    asked: list = []

    async def approve(index, verdict):
        asked.append((index, verdict, len(events)))
        return choice

    await execute_batched(prepared, reg, ToolContext(ctx_path), events.append, results,
                          asks=asks, approve=approve)
    return events, results, asked


async def test_denied_call_never_runs(tmp_path):
    reg, prepared, log = setup(("w", 0.01, False))
    events, results, asked = await run_with_answer(reg, prepared, tmp_path, [ASK],
                                                   Choice.DENY)
    assert log == []
    assert results[0].is_error and results[0].content == USER_DENIED
    assert [type(e).__name__ for e in events] == ["ToolStarted", "ToolFinished"]
    assert asked == [(0, ASK, 1)]  # asked after ToolStarted, before ToolFinished


async def test_allowed_call_runs(tmp_path):
    reg, prepared, log = setup(("w", 0.01, False), ("r", 0.01, True))
    events, results, asked = await run_with_answer(reg, prepared, tmp_path, [ASK, None],
                                                   Choice.ALLOW_ONCE)
    assert [name for name, _, _ in log] == ["w", "r"]
    assert [r.content for r in results] == ["w done", "r done"]
    assert [i for i, _, _ in asked] == [0]
