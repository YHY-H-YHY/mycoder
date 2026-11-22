import asyncio
import os
import subprocess
import sys
import time

import pytest

from mycoder.tools import bash as bash_mod
from mycoder.tools.base import ToolContext
from mycoder.tools.bash import BashTool

WIN = sys.platform == "win32"
ECHO = "Write-Output hello" if WIN else "echo hello"
STDERR = "[Console]::Error.WriteLine('oops')" if WIN else "echo oops 1>&2"
EXIT3 = "exit 3"
SLEEP = "Start-Sleep -Seconds 30" if WIN else "sleep 30"
BIG = "'x' * 100000" if WIN else "head -c 100000 /dev/zero | tr '\\0' x"
PWD = "(Get-Location).Path" if WIN else "pwd"
CHINESE = "Write-Output '你好，世界'" if WIN else "echo 你好，世界"


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)


@pytest.fixture
def spawned(monkeypatch):
    """Record every process the tool starts."""
    procs = []
    original = bash_mod._spawn

    async def spy(command, ctx):
        proc = await original(command, ctx)
        procs.append(proc)
        return proc

    monkeypatch.setattr(bash_mod, "_spawn", spy)
    return procs


def alive(pid: int) -> bool:
    if WIN:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


async def run(ctx, command, **extra):
    return await BashTool().run({"command": command, **extra}, ctx)


async def test_stdout_and_exit_code(ctx):
    r = await run(ctx, ECHO)
    assert not r.is_error
    assert r.content.startswith("exit_code: 0\nstdout:\nhello")
    assert r.summary == "退出码 0"
    assert r.preview == ("hello",)


async def test_stderr(ctx):
    r = await run(ctx, STDERR)
    assert "stderr:\noops" in r.content
    assert r.preview == ("oops",)


async def test_nonzero_exit_is_not_an_error(ctx):
    r = await run(ctx, EXIT3)
    assert not r.is_error
    assert "exit_code: 3" in r.content and r.summary == "退出码 3"


async def test_timeout_kills_process(ctx, spawned):
    started = time.monotonic()
    r = await run(ctx, SLEEP, timeout=1)
    assert time.monotonic() - started < 6
    assert r.is_error and "已超时（1s）" in r.content
    await asyncio.sleep(0.3)
    assert not alive(spawned[0].pid)


async def test_cancel_kills_process(ctx, spawned):
    task = asyncio.ensure_future(run(ctx, SLEEP))
    for _ in range(100):
        if spawned:
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)
    assert not alive(spawned[0].pid)


async def test_large_output_truncated(ctx):
    r = await run(ctx, BIG)
    assert "[已截断：输出共 100" in r.content
    assert len(r.content) < 31000


async def test_runs_in_context_cwd(ctx, tmp_path):
    r = await run(ctx, PWD)
    assert str(tmp_path) in r.content


async def test_chinese_output(ctx):
    r = await run(ctx, CHINESE)
    assert "你好，世界" in r.content


def test_effective_timeout_bounds():
    tool = BashTool()
    assert tool.effective_timeout({}) == 120
    assert tool.effective_timeout({"timeout": 5}) == 5
    assert tool.effective_timeout({"timeout": 9999}) == 600
    assert tool.effective_timeout({"timeout": 0}) == 120
    assert tool.effective_timeout({"timeout": -3}) == 1


def test_description_prefers_dedicated_tools():
    tool = BashTool()
    assert "优先用 read_file / glob / grep" in tool.description
    assert tool.parameters["required"] == ["command"]
    assert set(tool.parameters["properties"]) == {"command", "timeout"}
