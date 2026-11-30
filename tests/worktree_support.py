"""Temporary git repositories for the ch14 tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

GITIGNORE = ".mycoder/worktrees/\n.mycoder/worktree_session.json\n"


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.strip()


def make_repo(path: Path, *, gitignore: str = GITIGNORE) -> Path:
    """A repository with one commit (README.md, .gitignore, src/app.py)."""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"),
                       ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        git(path, "config", key, value)
    (path / "README.md").write_text("# demo\nline2\nline3\n", encoding="utf-8")
    (path / ".gitignore").write_text(gitignore, encoding="utf-8")
    (path / "src").mkdir()
    (path / "src" / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "init")
    return Path(os.path.realpath(path))


def commit_all(repo: Path, message: str = "change") -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
