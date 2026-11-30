"""Teammate backends (ch15 F7-F13): tmux panes, Windows Terminal panes, in-process tasks.
The backend of a team is detected once, when the team is created; there is no silent
fallback afterwards."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from mycoder.team.model import BackendType, Member

RunResult = tuple[int, str, str]
Runner = Callable[[list[str]], Awaitable[RunResult]]
RUN_TIMEOUT = 15.0


@dataclass
class SpawnRequest:
    team_name: str
    member_name: str
    agent_id: str
    worktree_path: str
    session_dir: str
    project_root: str
    mailbox_dir: str
    config_path: str = ""
    provider: str = ""
    agent_type: str = ""
    model: str = ""
    plan_mode_required: bool = False
    start: Callable[[], Awaitable[None]] | None = None  # in-process: launch the task


class Backend(Protocol):
    type: BackendType

    async def spawn(self, req: SpawnRequest) -> str:
        """Start the teammate; returns the pane id ("" in-process)."""

    async def wake(self, member: Member) -> None: ...

    async def kill(self, member: Member, mailbox_dir: Path) -> None: ...

    async def alive(self, member: Member, mailbox_dir: Path) -> bool: ...


async def run_command(args: list[str], timeout: float = RUN_TIMEOUT) -> RunResult:
    """Run a short helper command (tmux / wt / taskkill); never raises."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE)
    except OSError as e:
        return 127, "", f"{type(e).__name__}: {e}"
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 124, "", "timeout"
    return (proc.returncode or 0, out.decode("utf-8", "replace"),
            err.decode("utf-8", "replace"))


def detect_backend(env: Mapping[str, str] | None = None,
                   which: Callable[[str], str | None] = shutil.which) -> BackendType:
    """F8: inside tmux -> tmux; inside Windows Terminal with ``wt`` -> Windows Terminal;
    tmux installed -> tmux (a detached session); otherwise in-process."""
    env = os.environ if env is None else env
    if env.get("TMUX"):
        return BackendType.TMUX
    if env.get("WT_SESSION") and which("wt"):
        return BackendType.WINDOWS_TERMINAL
    if which("tmux"):
        return BackendType.TMUX
    return BackendType.IN_PROCESS


def new_backend(kind: BackendType, *, run: Runner = run_command,
                kill_task: Callable[[str], bool] | None = None,
                env: Mapping[str, str] | None = None) -> Backend:
    from mycoder.team.backend.inprocess import InProcessBackend
    from mycoder.team.backend.tmux import TmuxBackend
    from mycoder.team.backend.wt import WindowsTerminalBackend

    if kind is BackendType.TMUX:
        return TmuxBackend(run, env)
    if kind is BackendType.WINDOWS_TERMINAL:
        return WindowsTerminalBackend(run)
    return InProcessBackend(kill_task)


__all__ = ["Backend", "RunResult", "Runner", "SpawnRequest", "detect_backend",
           "new_backend", "run_command"]
