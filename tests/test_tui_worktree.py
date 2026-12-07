"""ch14 in the app: /worktree, the main agent entering and leaving, restore, sweep."""

import asyncio
import contextlib
import json
import os
import time

from mycoder.config import AppConfig
from mycoder.providers.base import TextDelta
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ModeNotice
from mycoder.worktree import WorktreeManager
from tests.conftest import calls_event, engine_for, provider_cfg
from tests.subagent_support import RouteProvider
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_for, wait_idle
from tests.worktree_support import make_repo


def make_app(repo, manager=None):
    manager = manager or WorktreeManager(repo)
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                      cwd=repo, permissions=engine_for(repo), worktrees=manager)


def notices(app):
    return [plain(n) for n in app.query(ModeNotice)]


async def command(pilot, app, text, expect):
    before = len(notices(app))
    await submit(pilot, text)
    await wait_for(pilot, lambda: len(notices(app)) > before and expect in notices(app)[-1])
    return notices(app)[-1]


def reader(app, path):
    def main(req):
        if req.tool_results == 0:
            return [calls_event(("r1", "read_file", json.dumps({"path": path})))]
        return [TextDelta("读完")]

    app.agent.provider = RouteProvider(main)


async def test_create_list_enter_exit(fake_protocol, tmp_path):
    repo = make_repo(tmp_path / "repo")
    app = make_app(repo)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        before = app.agent._system()
        tools = [t.name for t in app.agent._tools(app.mode)]
        out = await command(pilot, app, "/worktree create demo", "已创建")
        wt = repo / ".mycoder" / "worktrees" / "demo"
        assert str(wt) in out and "worktree-demo" in out
        listing = await command(pilot, app, "/worktree list", "demo")
        assert "[手动]" in listing
        (wt / "probe.txt").write_text("ONLY-IN-WORKTREE\n", encoding="utf-8")

        await command(pilot, app, "/worktree enter demo", "已进入")
        assert app.agent.ctx.cwd == wt and app.work_dir() == wt
        assert str(wt) in app.agent._system().environment
        assert [t.name for t in app.agent._tools(app.mode)] == tools  # unchanged (C24)
        reader(app, "probe.txt")
        await submit(pilot, "读 probe")
        await wait_idle(pilot)
        assert "ONLY-IN-WORKTREE" in app.agent.history[2].content
        assert "* demo" in await command(pilot, app, "/worktree list", "demo")

        await command(pilot, app, "/worktree exit", "已退出")
        assert app.agent.ctx.cwd == repo and app.work_dir() == repo
        assert app.agent._system() == before  # byte for byte (F20)
        assert wt.is_dir()  # kept
        reader(app, "probe.txt")
        await submit(pilot, "再读")
        await wait_idle(pilot)
        assert "ONLY-IN-WORKTREE" not in app.agent.history[-2].content


async def test_exit_remove_protected(fake_protocol, tmp_path):
    repo = make_repo(tmp_path / "repo")
    app = make_app(repo)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await command(pilot, app, "/worktree create w", "已创建")
        wt = repo / ".mycoder" / "worktrees" / "w"
        await command(pilot, app, "/worktree enter w", "已进入")
        (wt / "README.md").write_text("changed\n", encoding="utf-8")
        out = await command(pilot, app, "/worktree exit --remove", "--discard")
        assert out.startswith("⚠") and wt.is_dir() and app.agent.ctx.cwd == wt
        await command(pilot, app, "/worktree exit --remove --discard", "并已删除")
        assert not wt.exists() and app.agent.ctx.cwd == repo


async def test_bad_names(fake_protocol, tmp_path):
    repo = make_repo(tmp_path / "repo")
    app = make_app(repo)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        for name in ("../etc", ".."):
            assert "不合法" in await command(pilot, app, f"/worktree create {name}", "⚠")
        assert not (repo / ".mycoder" / "etc").exists()
        assert sorted(p.name for p in (repo / ".mycoder" / "worktrees").iterdir()) == []
        await command(pilot, app, "/worktree create normal_one", "已创建")


async def test_session_restored(fake_protocol, tmp_path):
    repo = make_repo(tmp_path / "repo")
    manager = WorktreeManager(repo)
    await manager.create("kept", manual=True)
    await manager.enter("kept")
    app = make_app(repo, WorktreeManager(repo))  # a fresh start
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        wt = repo / ".mycoder" / "worktrees" / "kept"
        assert app.agent.ctx.cwd == wt
        assert any("已恢复上次的 Worktree 会话 kept" in n for n in notices(app))


async def test_sweep_at_startup(fake_protocol, tmp_path):
    repo = make_repo(tmp_path / "repo")
    manager = WorktreeManager(repo)
    stale = await manager.create("agent-a1234567", manual=False)
    old = time.time() - 3 * 24 * 3600
    os.utime(stale.path, (old, old))
    app = make_app(repo, manager)
    async with app.run_test(size=SIZE) as pilot:
        await wait_for(pilot, lambda: not stale.path.exists())
        sweep = app._sweep
        assert sweep is not None and not sweep.done()
    # unmount only requests cancel(); if the sweep was awaiting a git subprocess it is
    # still "cancelling" here, so let it finish before checking
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(sweep, 10)
    assert sweep.cancelled() or sweep.done()


async def test_unavailable_without_manager(fake_protocol, tmp_path):
    app = MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                     cwd=tmp_path, permissions=engine_for(tmp_path))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert "不可用" in await command(pilot, app, "/worktree list", "Worktree")
        assert app._sweep is None


def test_load_worktrees(tmp_path):
    from mycoder.cli import GITIGNORE_HINT, load_worktrees

    manager, warnings = load_worktrees(make_repo(tmp_path / "repo"))
    assert isinstance(manager, WorktreeManager) and warnings == []
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    assert load_worktrees(plain_dir) == (None, [])  # silently off
    _, warnings = load_worktrees(make_repo(tmp_path / "bare", gitignore="*.pyc\n"))
    assert warnings == [GITIGNORE_HINT]
