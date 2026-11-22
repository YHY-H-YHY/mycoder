"""Order-preserving batched tool execution (spec F5, N6).

Consecutive concurrency-safe calls (read-only tools, or calls that failed preparation and
never run) form one batch that runs concurrently; every other call is a batch of its own.
Batches run strictly one after another, so a write never overtakes an earlier read.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Sequence

from mycoder.agent.events import AgentEvent, ToolFinished, ToolStarted
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.registry import PreparedCall, ToolRegistry

log = logging.getLogger("mycoder.agent")


def plan_batches(prepared: Sequence[PreparedCall]) -> list[list[int]]:
    """Group call indices in order, e.g. [R, G, W, S, R] -> [[0, 1], [2], [3, 4]]."""
    batches: list[list[int]] = []
    current: list[int] = []
    for index, call in enumerate(prepared):
        if call.concurrent_safe:
            current.append(index)
            continue
        if current:
            batches.append(current)
            current = []
        batches.append([index])
    if current:
        batches.append(current)
    return batches


async def execute_batched(prepared: Sequence[PreparedCall], registry: ToolRegistry,
                          ctx: ToolContext, emit: Callable[[AgentEvent], None],
                          results: list[ToolResult | None]) -> None:
    """Run every call, writing call k's result to ``results[k]``.

    ToolStarted is emitted for all calls of a batch, in call order, before the batch runs;
    ToolFinished is emitted for each call as soon as it completes. On cancellation the
    finished slots keep their results and the others stay None (the caller fills them).
    """

    async def run_one(index: int) -> None:
        call = prepared[index]
        started = time.monotonic()
        result = await registry.execute(call, ctx)
        results[index] = result
        emit(ToolFinished(call.call.id, result))
        log.info("tool %s(%s) %.2fs %s", call.call.name, call.key_arg,
                 time.monotonic() - started, "error" if result.is_error else "ok")

    for batch in plan_batches(prepared):
        for index in batch:
            call = prepared[index]
            emit(ToolStarted(call.call.id, call.display_name, call.key_arg))
        if len(batch) == 1:
            await run_one(batch[0])
        else:
            await asyncio.gather(*(run_one(index) for index in batch))
