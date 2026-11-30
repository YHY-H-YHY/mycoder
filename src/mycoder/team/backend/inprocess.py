"""The in-process backend (ch15 F13): the teammate is a background task of this process."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from mycoder.team.backend import SpawnRequest
from mycoder.team.model import BackendType, Member, TeammateSpawnError


class InProcessBackend:
    type = BackendType.IN_PROCESS

    def __init__(self, kill_task: Callable[[str], bool] | None = None) -> None:
        self._kill_task = kill_task

    async def spawn(self, req: SpawnRequest) -> str:
        if req.start is None:
            raise TeammateSpawnError("同进程队员缺少启动函数")
        await req.start()
        return ""

    async def wake(self, member: Member) -> None:
        return None  # the next segment reads the mailbox itself

    async def kill(self, member: Member, mailbox_dir: Path) -> None:
        if self._kill_task is not None:
            self._kill_task(member.agent_id)

    async def alive(self, member: Member, mailbox_dir: Path) -> bool:
        return False  # after a restart an in-process teammate is gone
