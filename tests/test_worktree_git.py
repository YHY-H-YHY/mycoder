"""ch14 F7/F12/F32: git helpers against real repositories."""

import os
from pathlib import Path

import pytest

from mycoder.worktree import (
    GitError,
    git_env,
    has_changes,
    has_unique_commits,
    private_gitdir,
    read_head_sha,
    run_git,
)
from tests.worktree_support import commit_all, git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo")


@pytest.fixture
def wt(repo):
    path = repo / ".mycoder" / "worktrees" / "w"
    git(repo, "worktree", "add", "-q", "-B", "worktree-w", str(path), "HEAD")
    return path


def test_env(monkeypatch):
    monkeypatch.setenv("GIT_ASKPASS", "/bin/secret-helper")
    env = git_env()
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_ASKPASS"] == ""


async def test_run_git(repo):
    assert await run_git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    with pytest.raises(GitError):
        await run_git(repo, "rev-parse", "--verify", "no-such-ref^{commit}", "--")


async def test_run_git_stdin_closed(repo):
    # "git hash-object --stdin" would wait forever on an open stdin.
    out = await run_git(repo, "hash-object", "--stdin")
    assert out == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # the empty blob


def test_read_head_sha(repo, wt):
    assert private_gitdir(wt) is not None and private_gitdir(repo) is None  # repo: a dir
    assert read_head_sha(wt) == git(wt, "rev-parse", "HEAD")
    (wt / "f.txt").write_text("x", encoding="utf-8")
    commit_all(wt)
    git(repo, "pack-refs", "--all")
    assert not (repo / ".git" / "refs" / "heads" / "worktree-w").exists()
    assert read_head_sha(wt) == git(wt, "rev-parse", "HEAD")
    assert read_head_sha(repo / "src") is None


async def test_has_changes(repo, wt):
    base = git(wt, "rev-parse", "HEAD")
    assert await has_changes(wt, base) is False
    (wt / "README.md").write_text("changed\n", encoding="utf-8")
    assert await has_changes(wt, base) is True
    git(wt, "checkout", "--", "README.md")
    (wt / "new.txt").write_text("n", encoding="utf-8")
    assert await has_changes(wt, base) is True
    os.remove(wt / "new.txt")
    (wt / "node_modules").write_text("pretend link", encoding="utf-8")
    assert await has_changes(wt, base, ignore=["node_modules"]) is False
    os.remove(wt / "node_modules")
    (wt / "c.txt").write_text("c", encoding="utf-8")
    commit_all(wt)
    assert await has_changes(wt, base) is True
    assert await has_changes(wt, "not-a-commit") is True  # git error: fail closed
    assert await has_changes(Path(str(wt) + "-missing"), base) is True


async def test_unique_commits(repo, wt):
    assert await has_unique_commits(wt, "worktree-w") is False
    (wt / "c.txt").write_text("c", encoding="utf-8")
    commit_all(wt)
    assert await has_unique_commits(wt, "worktree-w") is True
    git(repo, "branch", "keep", "worktree-w")  # now on another branch too
    assert await has_unique_commits(wt, "worktree-w") is False
