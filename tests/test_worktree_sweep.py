"""ch14 F32: sweeping stale sub-agent Worktrees."""

import os
import time
from datetime import datetime, timedelta

import pytest

from mycoder.worktree import EPHEMERAL, WorktreeManager, random_agent_name
from tests.worktree_support import commit_all, make_repo

DAY = 24 * 3600


@pytest.fixture
def mgr(tmp_path):
    return WorktreeManager(make_repo(tmp_path / "repo"))


def age(path, seconds=2 * DAY):
    old = time.time() - seconds
    os.utime(path, (old, old))


def cutoff():
    return datetime.now() - timedelta(hours=24)


def test_random_name():
    names = {random_agent_name() for _ in range(20)}
    assert all(EPHEMERAL.fullmatch(n) for n in names) and len(names) > 1


async def test_three_layers(mgr):
    stale = await mgr.create("agent-a1111111", manual=False)
    manual = await mgr.create("feature", manual=True)
    fresh = await mgr.create("agent-a2222222", manual=False)
    dirty = await mgr.create("agent-a3333333", manual=False)
    committed = await mgr.create("agent-a4444444", manual=False)
    current = await mgr.create("agent-a5555555", manual=False)
    (dirty.path / "wip.txt").write_text("wip", encoding="utf-8")
    (committed.path / "done.txt").write_text("done", encoding="utf-8")
    commit_all(committed.path)
    await mgr.enter("agent-a5555555")
    for wt in (stale, manual, dirty, committed, current):
        age(wt.path)

    assert await mgr.sweep_stale(cutoff()) == ["agent-a1111111"]
    assert not stale.path.exists()
    for wt in (manual, fresh, dirty, committed, current):
        assert wt.path.is_dir(), wt.name


async def test_unique_commit_on_other_branch_is_safe(mgr):
    from tests.worktree_support import git

    wt = await mgr.create("agent-a6666666", manual=False)
    (wt.path / "f.txt").write_text("f", encoding="utf-8")
    commit_all(wt.path)
    git(mgr.repo_root, "merge", "-q", "--ff-only", "worktree-agent-a6666666")  # on main now
    # rev-list base..HEAD still counts it as a new commit: kept (fail closed on changes)
    age(wt.path)
    assert await mgr.sweep_stale(cutoff()) == []


async def test_sweep_survives_errors(mgr, monkeypatch):
    wt = await mgr.create("agent-a7777777", manual=False)
    age(wt.path)

    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(mgr, "has_changes", broken)
    assert await mgr.sweep_stale(cutoff()) == [] and wt.path.is_dir()
