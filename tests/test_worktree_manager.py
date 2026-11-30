"""ch14 F3-F16, F30/F31: WorktreeManager against real repositories."""

import json
import os

import pytest

from mycoder.worktree import (
    META_NAME,
    ExitAction,
    ExitOptions,
    SlugError,
    WorktreeError,
    WorktreeHasChangesError,
    WorktreeManager,
    WorktreeSession,
    load_session,
    private_gitdir,
    save_session,
)
from mycoder.worktree import manager as wmanager
from tests.worktree_support import commit_all, git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo")


@pytest.fixture
def mgr(repo):
    return WorktreeManager(repo)


def branches(repo):
    return git(repo, "branch", "--format=%(refname:short)").split()


# ---- construction (F3/F4) ----

def test_construct(repo, tmp_path):
    m = WorktreeManager(repo)
    assert m.repo_root == repo and (repo / ".mycoder" / "worktrees").is_dir()
    assert m.current_session is None and m.list() == [] and m.warnings == []
    with pytest.raises(WorktreeError, match="不是 git 仓库根目录"):
        WorktreeManager(repo / "src")
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(WorktreeError, match="不是 git 仓库根目录"):
        WorktreeManager(plain)


# ---- create (F5/F6) ----

async def test_create(mgr, repo):
    wt = await mgr.create("alice", manual=True)
    assert wt.path == repo / ".mycoder" / "worktrees" / "alice" and wt.path.is_dir()
    assert wt.branch == "worktree-alice" and "worktree-alice" in branches(repo)
    assert wt.head_commit == git(repo, "rev-parse", "HEAD") and wt.manual
    assert (wt.path / "README.md").exists()
    nested = await mgr.create("team/alice", manual=False)
    assert nested.path.name == "team+alice" and nested.branch == "worktree-team+alice"
    assert [w.name for w in mgr.list()] == ["alice", "team/alice"]
    with pytest.raises(WorktreeError, match="已存在"):
        await mgr.create("alice", manual=True)
    with pytest.raises(SlugError):
        await mgr.create("../etc", manual=True)
    assert not (repo / ".mycoder" / "etc").exists()
    meta = json.loads((private_gitdir(wt.path) / META_NAME).read_text(encoding="utf-8"))
    assert meta["name"] == "alice" and meta["manual"] is True
    assert git(wt.path, "status", "--porcelain") == ""  # the meta file is not visible
    assert git(repo, "status", "--porcelain") == ""  # nor is the worktrees directory


async def test_create_bad_base(mgr, repo):
    with pytest.raises(WorktreeError, match="创建 Worktree bad 失败"):
        await mgr.create("bad", "no-such-ref", manual=True)
    assert not (repo / ".mycoder" / "worktrees" / "bad").exists() and mgr.get("bad") is None


# ---- fast restore (F7) ----

async def test_fast_restore(mgr, repo, monkeypatch):
    created = await mgr.create("team/bob", manual=False)

    async def no_git(*args, **kwargs):
        raise AssertionError("git must not run during a fast restore")

    monkeypatch.setattr(wmanager, "run_git", no_git)
    monkeypatch.setattr(wmanager, "run_git_sync", lambda *a, **k: str(repo))
    again = WorktreeManager(repo)  # start-up scan
    restored = again.get("team/bob")
    assert restored is not None and restored.branch == "worktree-team+bob"
    assert restored.head_commit == created.head_commit and restored.manual is False
    other = WorktreeManager(repo)
    other._active.clear()
    via_create = await other.create("team/bob", manual=True)  # the directory exists
    assert via_create.head_commit == created.head_commit and via_create.manual is False


async def test_restore_without_meta(mgr, repo):
    wt = await mgr.create("plain", manual=False)
    (private_gitdir(wt.path) / META_NAME).unlink()
    restored = WorktreeManager(repo).get("plain")
    assert restored.manual is True and restored.head_commit == wt.head_commit


async def test_existing_non_worktree_dir(mgr, repo):
    (repo / ".mycoder" / "worktrees" / "junk").mkdir()
    with pytest.raises(WorktreeError, match="不是 Worktree"):
        await mgr.create("junk", manual=True)


# ---- enter / exit (F14/F15/F30) ----

async def test_enter_exit(mgr, repo):
    await mgr.create("alice", manual=True)
    cwd = os.getcwd()
    session = await mgr.enter("alice")
    assert os.getcwd() == cwd  # no chdir (N4)
    assert session.worktree_name == "alice" and session.original_cwd == str(repo)
    assert session.original_branch == "main" and len(session.session_id) == 32
    on_disk = json.loads(mgr.session_file.read_text(encoding="utf-8"))
    assert on_disk["worktree_path"] == str(repo / ".mycoder" / "worktrees" / "alice")
    assert await mgr.enter("alice") == session  # entering again: the same session
    await mgr.create("bob", manual=True)
    with pytest.raises(WorktreeError, match="请先 /worktree exit"):
        await mgr.enter("bob")
    report = await mgr.exit(ExitAction.KEEP)
    assert report.name == "alice" and not report.removed and mgr.current_session is None
    assert mgr.session_file.read_text(encoding="utf-8").strip() == "null"
    with pytest.raises(WorktreeError, match="当前不在任何 Worktree 中"):
        await mgr.exit()
    with pytest.raises(WorktreeError, match="没有名为 ghost"):
        await mgr.enter("ghost")


async def test_exit_remove_protected(mgr, repo):
    wt = await mgr.create("alice", manual=True)
    await mgr.enter("alice")
    (wt.path / "test.txt").write_text("modified\n", encoding="utf-8")
    with pytest.raises(WorktreeHasChangesError, match="--discard"):
        await mgr.exit(ExitAction.REMOVE)
    assert wt.path.is_dir() and mgr.current_session is not None  # unchanged
    report = await mgr.exit(ExitAction.REMOVE, ExitOptions(discard_changes=True))
    assert report.removed and not wt.path.exists()
    assert "worktree-alice" not in branches(repo) and mgr.get("alice") is None
    assert load_session(mgr.session_file) is None


# ---- remove (F13) ----

async def test_remove(mgr, repo):
    wt = await mgr.create("w", manual=True)
    (wt.path / "c.txt").write_text("c", encoding="utf-8")
    commit_all(wt.path)  # a new commit only: still a change
    with pytest.raises(WorktreeHasChangesError):
        await mgr.remove("w")
    assert wt.path.is_dir()
    await mgr.remove("w", ExitOptions(discard_changes=True))
    assert not wt.path.exists() and "worktree-w" not in branches(repo)
    assert "worktree" not in git(repo, "worktree", "list")[len(str(repo)):]
    with pytest.raises(WorktreeError, match="没有名为 w"):
        await mgr.remove("w")


async def test_remove_current_refused(mgr):
    await mgr.create("cur", manual=True)
    await mgr.enter("cur")
    with pytest.raises(WorktreeError, match="当前会话"):
        await mgr.remove("cur", ExitOptions(discard_changes=True))


async def test_remove_keeps_linked_target(mgr, repo):
    (repo / "node_modules" / "p").mkdir(parents=True)
    (repo / "node_modules" / "p" / "i.js").write_text("x", encoding="utf-8")
    with open(repo / ".gitignore", "a", encoding="utf-8") as f:
        f.write("node_modules/\n")
    commit_all(repo, "ignore node_modules")
    wt = await mgr.create("linked", manual=False)
    assert (wt.path / "node_modules" / "p" / "i.js").exists()
    assert not await mgr.has_changes(wt)  # the link itself is not a change
    await mgr.remove("linked")
    assert not wt.path.exists()
    assert (repo / "node_modules" / "p" / "i.js").read_text(encoding="utf-8") == "x"


# ---- auto cleanup (F16) ----

async def test_auto_cleanup(mgr, repo):
    manual = await mgr.create("mine", manual=True)
    assert (await mgr.auto_cleanup("mine")).kept and manual.path.is_dir()
    clean = await mgr.create("agent-a0000001", manual=False)
    report = await mgr.auto_cleanup("agent-a0000001")
    assert not report.kept and not clean.path.exists()
    dirty = await mgr.create("agent-a0000002", manual=False)
    (dirty.path / "x.txt").write_text("x", encoding="utf-8")
    report = await mgr.auto_cleanup("agent-a0000002")
    assert report.kept and report.path == dirty.path and report.branch == dirty.branch
    assert not (await mgr.auto_cleanup("ghost")).kept


# ---- session file (F30/F31) ----

def session_for(repo, path, name="s"):
    return WorktreeSession(str(repo), str(path), name, "main", "abc", "id")


async def test_session_restored(mgr, repo):
    await mgr.create("s", manual=True)
    await mgr.enter("s")
    again = WorktreeManager(repo)
    assert again.current_session == mgr.current_session and again.warnings == []


def test_session_gone_cleared(repo):
    WorktreeManager(repo)
    save_session(repo / ".mycoder" / "worktree_session.json",
                 session_for(repo, repo / ".mycoder" / "worktrees" / "gone", "gone"))
    m = WorktreeManager(repo)
    assert m.current_session is None and "gone" in m.warnings[0] and "已不存在" in m.warnings[0]
    assert m.session_file.read_text(encoding="utf-8").strip() == "null"


@pytest.mark.parametrize("text", ["{not json", '{"worktree_path": 1}', "[1, 2]"])
def test_session_broken_cleared(repo, text):
    (repo / ".mycoder").mkdir(exist_ok=True)
    (repo / ".mycoder" / "worktree_session.json").write_text(text, encoding="utf-8")
    m = WorktreeManager(repo)
    assert m.current_session is None and "损坏" in m.warnings[0]
    assert m.session_file.read_text(encoding="utf-8").strip() == "null"


def test_save_session_atomic(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    save_session(path, None)
    assert path.read_text(encoding="utf-8").strip() == "null" and load_session(path) is None
    session = session_for(tmp_path, tmp_path)
    save_session(path, session)
    assert load_session(path) == session
    assert set(json.loads(path.read_text(encoding="utf-8"))) == {
        "original_cwd", "worktree_path", "worktree_name", "original_branch",
        "original_head_commit", "session_id", "hook_based"}

    def broken_replace(src, dst):
        raise OSError("crash before the rename")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        save_session(path, None)
    assert load_session(path) == session  # the old file is intact
    path.write_text("", encoding="utf-8")
    assert load_session(path) is None


def test_gitignore_check(repo, tmp_path):
    assert WorktreeManager(repo).is_ignored_by_git()
    bare = make_repo(tmp_path / "noignore", gitignore="*.pyc\n")
    assert not WorktreeManager(bare).is_ignored_by_git()
