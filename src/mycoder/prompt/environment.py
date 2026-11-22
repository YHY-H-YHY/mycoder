"""The environment section, gathered once per session (spec F2/N4/N5).

It is sent as a second system message after the stable prompt, so it is not part of the
fixed prefix; because it stays the same for the whole session, the history after it still
hits the cache.
"""

from __future__ import annotations

import platform
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from mycoder.tools.bash import IS_WINDOWS

GIT_TIMEOUT = 2.0  # seconds; the only external call made at start-up


@dataclass(frozen=True)
class Environment:
    cwd: str
    os_name: str
    shell: str
    date: str
    git: str | None  # one-line summary; None when unavailable
    version: str
    model: str

    def render(self) -> str:
        lines = [
            "# 环境信息",
            "以下是会话开始时的快照。工作目录、操作系统、日期、版本和模型可以直接使用，"
            "不需要再用命令确认；只有 git 状态可能在会话中变化，需要最新 git 状态时再用工具查看。",
            f"- 工作目录：{self.cwd}",
            f"- 操作系统：{self.os_name}（命令在 {self.shell} 中执行）",
            f"- 日期：{self.date}",
        ]
        if self.git is not None:
            lines.append(f"- git：{self.git}")
        lines.append(f"- mycoder 版本：{self.version}")
        lines.append(f"- 模型：{self.model}")
        return "\n".join(lines)


def run_git_status(cwd: Path) -> str | None:
    """``git status --porcelain=v1 --branch`` output, or None on any failure."""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain=v1", "--branch"],
            cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=GIT_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),  # Windows only
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def summarize_git(porcelain: str) -> str | None:
    """Turn porcelain output into "分支 X，工作区干净" / "分支 X，N 个文件有未提交的改动"."""
    lines = porcelain.splitlines()
    if not lines or not lines[0].startswith("## "):
        return None
    branch = lines[0][3:]
    for prefix in ("No commits yet on ", "Initial commit on "):
        if branch.startswith(prefix):
            branch = branch[len(prefix):]
    branch = branch.split("...", 1)[0].split(" [", 1)[0].strip()
    changed = sum(1 for line in lines[1:] if line.strip())
    if changed == 0:
        return f"分支 {branch}，工作区干净"
    return f"分支 {branch}，{changed} 个文件有未提交的改动"


def gather_environment(
    cwd: Path, version: str, model: str, *,
    today: date | None = None,
    git_runner: Callable[[Path], str | None] = run_git_status,
) -> Environment:
    """Collect the environment. Reads no environment variables (N5)."""
    raw = git_runner(cwd)
    return Environment(
        cwd=str(cwd),
        os_name=platform.system(),
        shell="PowerShell" if IS_WINDOWS else "/bin/sh",
        date=(today or date.today()).isoformat(),
        git=summarize_git(raw) if raw is not None else None,
        version=version,
        model=model,
    )
