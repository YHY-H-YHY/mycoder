"""The Windows Terminal backend (ch15 F10): a new pane of the current window runs the
teammate process. ``wt`` has no send-keys and no close-pane, so the teammate polls its
mailbox every second and is stopped through the pid file it writes."""

from __future__ import annotations

import contextlib
import logging
import os
import sys
from pathlib import Path

from mycoder.team.backend import Runner, SpawnRequest
from mycoder.team.backend.command import member_command
from mycoder.team.model import BackendType, Member, TeammateSpawnError

log = logging.getLogger("mycoder.team")


def pid_file(mailbox_dir: Path, agent_id: str) -> Path:
    return Path(mailbox_dir) / f"{agent_id}.pid"


def read_pid(mailbox_dir: Path, agent_id: str) -> int | None:
    try:
        text = pid_file(mailbox_dir, agent_id).read_text(encoding="utf-8").strip()
        return int(text)
    except (OSError, ValueError):
        return None


class WindowsTerminalBackend:
    type = BackendType.WINDOWS_TERMINAL

    def __init__(self, run: Runner) -> None:
        self._run = run

    async def spawn(self, req: SpawnRequest) -> str:
        args = ["wt", "-w", "0", "split-pane", "--title", f"{req.team_name}:{req.member_name}",
                "-d", req.worktree_path, "--", *member_command(req)]
        code, out, err = await self._run(args)
        if code != 0:
            raise TeammateSpawnError(
                f"Windows Terminal 启动队员失败：{(err or out).strip() or code}")
        log.info("windows terminal pane started for %s", req.member_name)
        return f"wt:{req.agent_id}"

    async def wake(self, member: Member) -> None:
        return None  # the teammate polls its mailbox every second

    async def kill(self, member: Member, mailbox_dir: Path) -> None:
        pid = read_pid(mailbox_dir, member.agent_id)
        if pid is None:
            return
        if sys.platform == "win32":
            await self._run(["taskkill", "/PID", str(pid), "/T", "/F"])
        else:
            with contextlib.suppress(OSError):
                os.kill(pid, 15)
        with contextlib.suppress(OSError):
            pid_file(mailbox_dir, member.agent_id).unlink()

    async def alive(self, member: Member, mailbox_dir: Path) -> bool:
        pid = read_pid(mailbox_dir, member.agent_id)
        if pid is None:
            return False
        if sys.platform == "win32":
            code, out, _ = await self._run(["tasklist", "/FI", f"PID eq {pid}", "/NH"])
            return code == 0 and str(pid) in out
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
