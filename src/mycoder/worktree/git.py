"""git subprocesses and plain file reads of git metadata (ch14 F6/F7/F12/F32)."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows only


class GitError(Exception):
    """A git command failed; the message is git's own error text."""


def git_env() -> dict[str, str]:
    """The environment of every git subprocess: never prompt for anything."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_ASKPASS"] = ""
    return env


async def run_git(cwd: Path, *args: str) -> str:
    """Run ``git <args>`` in ``cwd``; stdout without the trailing newline."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", *args, cwd=str(cwd), env=git_env(), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=NO_WINDOW)
    except OSError as e:
        raise GitError(f"无法启动 git：{type(e).__name__}") from None
    try:
        out, err = await proc.communicate()
    except BaseException:
        if proc.returncode is None:
            proc.kill()
        raise
    if proc.returncode != 0:
        lines = [x for x in err.decode("utf-8", "replace").splitlines() if x.strip()]
        raise GitError(lines[-1].strip() if lines else f"git {args[0]} 失败（{proc.returncode}）")
    return out.decode("utf-8", "replace").rstrip("\r\n")


def run_git_sync(cwd: Path, *args: str, timeout: float = 5.0) -> str:
    """Synchronous variant for start-up checks."""
    try:
        proc = subprocess.run(["git", *args], cwd=str(cwd), env=git_env(),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        raise GitError(f"无法运行 git：{type(e).__name__}") from None
    if proc.returncode != 0:
        lines = [x for x in proc.stderr.decode("utf-8", "replace").splitlines() if x.strip()]
        raise GitError(lines[-1].strip() if lines else f"git {args[0]} 失败")
    return proc.stdout.decode("utf-8", "replace").rstrip("\r\n")


# ---- plain file reads (fast restore, F7) ----

def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None


def private_gitdir(wt: Path) -> Path | None:
    """The Worktree's own git directory, from the ``gitdir:`` line of its ``.git`` file."""
    text = _read(wt / ".git")
    if not text or not text.startswith("gitdir:"):
        return None
    gitdir = Path(text[len("gitdir:"):].strip())
    if not gitdir.is_absolute():
        gitdir = wt / gitdir
    return gitdir if gitdir.is_dir() else None


def common_dir(gitdir: Path) -> Path:
    raw = _read(gitdir / "commondir")
    if not raw:
        return gitdir
    path = Path(raw)
    return path if path.is_absolute() else (gitdir / path).resolve()


def read_head_sha(wt: Path) -> str | None:
    """HEAD's commit read from files only: HEAD, then the loose ref, then packed-refs."""
    gitdir = private_gitdir(wt)
    if gitdir is None:
        return None
    head = _read(gitdir / "HEAD")
    if not head:
        return None
    if not head.startswith("ref:"):
        return head
    ref = head[len("ref:"):].strip()
    common = common_dir(gitdir)
    for base in (gitdir, common):
        sha = _read(base / ref)
        if sha:
            return sha
    packed = _read(common / "packed-refs")
    for line in (packed or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == ref and not line.startswith(("#", "^")):
            return parts[0]
    return None


# ---- change checks (F12 / F32) ----

def _status_path(line: str) -> str:
    path = line[3:].strip().strip('"')
    return path.rstrip("/")


async def has_changes(wt: Path, base: str, ignore: Iterable[str] = ()) -> bool:
    """Uncommitted changes (``ignore``: untracked paths that do not count, e.g. our own
    links) or commits after ``base``. Any git failure counts as a change (fail closed)."""
    skip = {p.rstrip("/") for p in ignore}
    try:
        status = await run_git(wt, "status", "--porcelain", "--untracked-files=normal")
        lines = [x for x in status.splitlines() if x.strip()]
        if any(not (x.startswith("?? ") and _status_path(x) in skip) for x in lines):
            return True
        count = await run_git(wt, "rev-list", "--count", f"{base}..HEAD")
        return int(count.strip() or "0") > 0
    except (GitError, ValueError):
        return True


async def has_unique_commits(wt: Path, branch: str) -> bool:
    """HEAD has commits that are on no other local branch and on no remote. Fails closed."""
    try:
        out = await run_git(wt, "rev-list", "--max-count=1", "HEAD", "--not",
                            f"--exclude={branch}", "--branches", "--remotes")
    except GitError:
        return True
    return bool(out.strip())
