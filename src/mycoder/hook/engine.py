"""The hook engine: event dispatch, only_once, async rules and background tasks (F24-F27)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

from mycoder.hook.actions import Outcome, run_action
from mycoder.hook.model import DispatchResult, Event, HookRule, HookState, Payload, evaluate

log = logging.getLogger("mycoder.hook")

Runner = Callable[..., Awaitable[Outcome]]  # run_action(rule, payload, state, cwd=, blocking=)
EXIT_WAIT = 5.0  # seconds background hooks may take after the app closed (F26)


class HookEngine:
    def __init__(self, rules: Sequence[HookRule], sources: Sequence[Path], *, cwd: Path,
                 runner: Runner = run_action) -> None:
        self.rules = tuple(rules)
        self.sources = tuple(sources)
        self.cwd = cwd
        self._runner = runner
        self._events = {r.event for r in self.rules}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._chain: asyncio.Task[Any] | None = None  # the last background dispatch

    def __bool__(self) -> bool:
        return bool(self.rules)

    def has(self, event: Event) -> bool:
        return event in self._events

    @property
    def pending(self) -> int:
        return sum(1 for t in self._tasks if not t.done())

    async def dispatch(self, event: Event, payload: Payload,
                       state: HookState) -> DispatchResult:
        """Run the matching rules in order (F24). The first block on a blocking event wins
        and stops the rest. Cancellation propagates (F30); nothing else is raised (N1)."""
        result = DispatchResult()
        if event not in self._events:
            return result
        payload = {"event": event.value, **payload}
        for rule in self.rules:
            if rule.event is not event:
                continue
            if rule.only_once and rule.name in state.fired:
                continue
            try:
                if not evaluate(rule.condition, payload):
                    continue
            except Exception:  # defensive: a matcher bug skips the rule
                log.exception("hook %s condition failed", rule.name)
                continue
            if rule.only_once:
                state.fired.add(rule.name)  # before running: a failure counts too (F25)
            if rule.is_async:
                self.spawn(self._runner(rule, payload, state, cwd=self.cwd, blocking=False))
                continue
            try:
                outcome = await self._runner(rule, payload, state, cwd=self.cwd,
                                             blocking=event.blocking)
            except asyncio.CancelledError:
                raise
            except Exception:  # a runner never raises; this guards a broken custom one
                log.exception("hook %s runner crashed", rule.name)
                continue
            if outcome.status == "blocked" and event.blocking:
                result.blocked_by, result.reason = rule.name, outcome.reason
                break
        return result

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """A tracked background task; its errors are logged, never raised."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background hook failed: %r", task.exception())

    def background(self, event: Event, payload: Payload,
                   state: HookState) -> asyncio.Task[Any] | None:
        """Dispatch without making the caller wait. Background dispatches run one after
        another, so a session's SessionEnd always finishes before the next SessionStart."""
        if event not in self._events:
            return None
        previous = self._chain

        async def run() -> None:
            if previous is not None and not previous.done():
                with contextlib.suppress(BaseException):
                    await asyncio.shield(previous)
            await self.dispatch(event, payload, state)

        self._chain = self.spawn(run())
        return self._chain

    async def drain(self, timeout: float = EXIT_WAIT) -> None:
        """On exit: wait for background hooks up to ``timeout`` s, then cancel the rest."""
        tasks = {t for t in self._tasks if not t.done()}
        if not tasks:
            return
        log.info("waiting for %d background hook(s)", len(tasks))
        _, left = await asyncio.wait(tasks, timeout=timeout)
        for task in left:
            task.cancel()
        if left:
            await asyncio.wait(left, timeout=2)
            log.warning("%d background hook(s) cancelled on exit", len(left))
