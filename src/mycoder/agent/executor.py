"""Order-preserving batched tool execution (spec F5, N6).

Consecutive concurrency-safe calls (read-only tools, or calls that failed preparation and
never run) form one batch that runs concurrently; every other call is a batch of its own.
Batches run strictly one after another, so a write never overtakes an earlier read.
A call that needs the user's approval (ch06) is always a batch of its own, even when the
tool is read-only, so nothing else runs while the user decides.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence

from mycoder.agent.events import AgentEvent, ToolFinished, ToolStarted
from mycoder.permission import Choice, Verdict
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.registry import PreparedCall, ToolRegistry

log = logging.getLogger("mycoder.agent")

USER_DENIED = "用户拒绝了本次调用。请换一种做法，或询问用户原因。"

Approve = Callable[[int, Verdict], Awaitable[Choice]]
After = Callable[[int, ToolResult], Awaitable[None]]  # ch12: PostToolUse


def plan_batches(prepared: Sequence[PreparedCall],
                 asks: Sequence[Verdict | None] | None = None) -> list[list[int]]:
    """Group call indices in order, e.g. [R, G, W, S, R] -> [[0, 1], [2], [3, 4]]."""
    batches: list[list[int]] = []
    current: list[int] = []
    for index, call in enumerate(prepared):
        needs_approval = asks is not None and asks[index] is not None
        if call.concurrent_safe and not needs_approval:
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
                          results: list[ToolResult | None], *,
                          asks: Sequence[Verdict | None] | None = None,
                          approve: Approve | None = None,
                          after: After | None = None) -> None:
    """Run every call, writing call k's result to ``results[k]``.

    ToolStarted is emitted for all calls of a batch, in call order, before the batch runs;
    ToolFinished is emitted for each call as soon as it completes. On cancellation the
    finished slots keep their results and the others stay None (the caller fills them).

    A call with ``asks[k]`` set waits for ``approve(k, verdict)`` after its ToolStarted;
    a DENY answer becomes an error result and the tool never runs.

    ``after(k, result)`` is awaited right after call k's ToolFinished (ch12 PostToolUse).
    """

    async def run_one(index: int) -> None:
        call = prepared[index]
        verdict = asks[index] if asks is not None else None
        if verdict is not None:
            assert approve is not None, "asks given without approve"
            choice = await approve(index, verdict)
            if choice is Choice.DENY:
                result = ToolResult.error(USER_DENIED)
                results[index] = result
                emit(ToolFinished(call.call.id, result))
                log.info("tool %s denied by user", call.call.name)
                if after is not None:
                    await after(index, result)
                return
        started = time.monotonic()
        result = await registry.execute(call, ctx)
        results[index] = result
        emit(ToolFinished(call.call.id, result))
        elapsed = time.monotonic() - started
        if call.error is not None:
            # Denied or invalid: it never ran, and its command / path stays out of the log.
            log.info("tool %s rejected", call.call.name)
        else:
            log.info("tool %s(%s) %.2fs %s", call.call.name, call.key_arg, elapsed,
                     "error" if result.is_error else "ok")
        if after is not None:
            await after(index, result)

    for batch in plan_batches(prepared, asks):
        for index in batch:
            call = prepared[index]
            emit(ToolStarted(call.call.id, call.display_name, call.key_arg))
        if len(batch) == 1:
            await run_one(batch[0])
        else:
            await asyncio.gather(*(run_one(index) for index in batch))
