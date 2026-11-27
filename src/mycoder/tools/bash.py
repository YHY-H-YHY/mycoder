"""bash: run a shell command (PowerShell on Windows, /bin/sh elsewhere) with a timeout."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import (
    BASH_DEFAULT_TIMEOUT,
    BASH_MAX_OUTPUT_CHARS,
    BASH_MAX_TIMEOUT,
    PREVIEW_LINES,
)
from mycoder.tools.text import one_line, truncation_note

IS_WINDOWS = sys.platform == "win32"

# Make PowerShell emit UTF-8 so Chinese output survives the pipe.
PS_PREFIX = (
    "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
    "$OutputEncoding=[Console]::OutputEncoding;"
)


class BashTool(Tool):
    name = "bash"
    display_name = "Bash"
    key_param = "command"
    description = (
        "在当前工作目录执行一条 shell 命令，返回退出码、标准输出和标准错误。"
        + ("Windows 上命令在 PowerShell 中执行。" if IS_WINDOWS else "命令由 /bin/sh 执行。")
        + f"默认超时 {BASH_DEFAULT_TIMEOUT} 秒，可用 timeout 指定（最多 {BASH_MAX_TIMEOUT} 秒），"
        "超时后命令被终止。不支持需要交互输入的命令。"
        "读文件、找文件、列目录、搜索内容请优先用 read_file / glob / grep，"
        "不要用 bash 执行 cat、type、ls、dir、Get-ChildItem、find、grep、Select-String 等命令代替。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "要执行的命令"},
            "timeout": {"type": "integer",
                        "description": f"超时秒数，默认 {BASH_DEFAULT_TIMEOUT}，"
                                       f"最大 {BASH_MAX_TIMEOUT}"},
        },
        "required": ["command"],
    }

    def effective_timeout(self, args: dict[str, Any]) -> float:
        requested = args.get("timeout") or BASH_DEFAULT_TIMEOUT
        return float(min(max(requested, 1), BASH_MAX_TIMEOUT))

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        command = args["command"]
        limit = self.effective_timeout(args)
        try:
            proc = await _spawn(command, ctx)
        except OSError as e:
            return ToolResult.error(f"无法启动 shell：{e}")
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), limit)
        except asyncio.TimeoutError:
            _kill_tree(proc)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
            return ToolResult.error(f"命令已超时（{limit:g}s），已终止")
        except asyncio.CancelledError:
            _kill_tree(proc)  # app exit: never leave the command running (spec N2)
            raise
        return _format(proc.returncode, _decode(out_b), _decode(err_b))


async def _spawn(command: str, ctx: ToolContext) -> asyncio.subprocess.Process:
    common: dict[str, Any] = {
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "cwd": str(ctx.cwd),
    }
    if IS_WINDOWS:
        return await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-NonInteractive", "-Command", PS_PREFIX + command,
            **common,
        )
    return await asyncio.create_subprocess_exec(
        "/bin/sh", "-c", command, start_new_session=True, **common
    )


def kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill a shell and everything it started (also used by ch12 hooks)."""
    if proc.returncode is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, check=False)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


_kill_tree = kill_tree


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace").replace("\r\n", "\n")


def _format(code: int | None, out: str, err: str) -> ToolResult:
    total = len(out) + len(err)
    note = ""
    if total > BASH_MAX_OUTPUT_CHARS:
        out_budget = BASH_MAX_OUTPUT_CHARS * len(out) // total
        err_budget = BASH_MAX_OUTPUT_CHARS - out_budget
        note = truncation_note(f"输出共 {total} 字符（stdout {len(out)}、stderr {len(err)}），"
                               f"只保留前 {BASH_MAX_OUTPUT_CHARS} 字符；"
                               "可把输出重定向到文件后分段读取")
        out, err = out[:out_budget], err[:err_budget]
    content = f"exit_code: {code}\nstdout:\n{out}\nstderr:\n{err}{note}"
    shown = out if out.strip() else err
    preview = tuple(one_line(line, 200) for line in shown.splitlines() if line.strip())
    return ToolResult(content, summary=f"退出码 {code}", preview=preview[:PREVIEW_LINES])
