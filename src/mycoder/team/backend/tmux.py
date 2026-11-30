"""The tmux backend (ch15 F9)."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

from mycoder.team.backend import Runner, SpawnRequest
from mycoder.team.backend.command import member_command
from mycoder.team.model import BackendType, Member, TeammateSpawnError

log = logging.getLogger("mycoder.team")

PANE_FORMAT = "#{pane_id}"


class TmuxBackend:
    type = BackendType.TMUX

    def __init__(self, run: Runner, env: Mapping[str, str] | None = None) -> None:
        self._run = run
        self._env = env

    def _inside(self) -> bool:
        env = os.environ if self._env is None else self._env
        return bool(env.get("TMUX"))

    async def spawn(self, req: SpawnRequest) -> str:
        cmd = member_command(req)
        if self._inside():
            args = ["tmux", "split-window", "-h", "-P", "-F", PANE_FORMAT,
                    "-c", req.worktree_path, "--", *cmd]
        else:  # F16: a detached session of its own, one per team
            session = f"mycoder-{req.team_name}"
            code, _, _ = await self._run(["tmux", "has-session", "-t", session])
            if code == 0:
                args = ["tmux", "split-window", "-h", "-t", session, "-P", "-F",
                        PANE_FORMAT, "-c", req.worktree_path, "--", *cmd]
            else:
                args = ["tmux", "new-session", "-d", "-s", session, "-P", "-F",
                        PANE_FORMAT, "-c", req.worktree_path, "--", *cmd]
        code, out, err = await self._run(args)
        pane = out.strip().splitlines()[0] if out.strip() else ""
        if code != 0 or not pane:
            raise TeammateSpawnError(f"tmux 启动队员失败：{(err or out).strip() or code}")
        log.info("tmux pane %s started for %s", pane, req.member_name)
        return pane

    async def wake(self, member: Member) -> None:
        if member.pane_id:
            await self._run(["tmux", "send-keys", "-t", member.pane_id, "", "Enter"])

    async def kill(self, member: Member, mailbox_dir: Path) -> None:
        if member.pane_id:  # a pane that is already gone is fine
            await self._run(["tmux", "kill-pane", "-t", member.pane_id])

    async def alive(self, member: Member, mailbox_dir: Path) -> bool:
        if not member.pane_id:
            return False
        code, _, _ = await self._run(["tmux", "display-message", "-p", "-t", member.pane_id,
                                      PANE_FORMAT])
        return code == 0
