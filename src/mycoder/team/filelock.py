"""A cross-process lock file (ch15 F27): O_CREAT|O_EXCL, jittered retries, stale locks."""

from __future__ import annotations

import asyncio
import contextlib
import os
import random
import time
from collections.abc import AsyncIterator
from pathlib import Path

from mycoder.team.model import TeamError

LOCK_RETRIES = 10
LOCK_STALE_AFTER = 10.0  # seconds
LOCK_BACKOFF = (0.005, 0.1)  # seconds of random wait between attempts


class LockTimeout(TeamError):
    pass


def _try_create(path: Path) -> bool:
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return False
    except PermissionError:  # Windows: the file is being deleted right now
        return False
    try:
        os.write(fd, str(os.getpid()).encode())
    finally:
        os.close(fd)
    return True


def _is_stale(path: Path, stale: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > stale
    except OSError:
        return False


@contextlib.asynccontextmanager
async def file_lock(path: Path, *, retries: int = LOCK_RETRIES,
                    stale: float = LOCK_STALE_AFTER,
                    backoff: tuple[float, float] = LOCK_BACKOFF) -> AsyncIterator[None]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    acquired = False
    for _ in range(max(1, retries)):
        if _try_create(path):
            acquired = True
            break
        if _is_stale(path, stale):
            with contextlib.suppress(OSError):
                os.unlink(path)
            if _try_create(path):
                acquired = True
                break
        await asyncio.sleep(random.uniform(*backoff))
    if not acquired:
        raise LockTimeout(f"无法获取锁 {path.name}（已重试 {retries} 次）")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)
