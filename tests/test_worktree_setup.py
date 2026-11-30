"""ch14 F8-F11: set-up after git worktree add."""

import pytest

from mycoder.worktree import is_link, post_create, remove_links
from mycoder.worktree import setup as wsetup
from tests.worktree_support import GITIGNORE, git, make_repo


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "repo", gitignore=GITIGNORE + "node_modules/\n*.env\n"
                     "mycoder.yaml\n.mycoder/settings.local.yaml\n")


def add(repo, name="w"):
    path = repo / ".mycoder" / "worktrees" / name
    git(repo, "worktree", "add", "-q", "-B", f"worktree-{name}", str(path), "HEAD")
    return path


async def test_local_files(repo):
    (repo / "mycoder.yaml").write_text("providers: []\n", encoding="utf-8")
    (repo / ".mycoder").mkdir()
    (repo / ".mycoder" / "settings.local.yaml").write_text("allow: []\n", encoding="utf-8")
    wt = add(repo)
    (wt / ".mycoder").mkdir()
    (wt / ".mycoder" / "settings.local.yaml").write_text("mine\n", encoding="utf-8")
    assert await post_create(repo, wt) == []
    assert (wt / "mycoder.yaml").read_text(encoding="utf-8") == "providers: []\n"
    assert (wt / ".mycoder" / "settings.local.yaml").read_text(encoding="utf-8") == "mine\n"


async def test_hooks_husky(repo):
    (repo / ".husky").mkdir()
    wt = add(repo)
    assert await post_create(repo, wt) == []
    assert git(wt, "config", "--get", "core.hooksPath") == str((repo / ".husky").resolve())
    with pytest.raises(AssertionError):  # the main repository is unchanged
        git(repo, "config", "--get", "core.hooksPath")


async def test_hooks_configured(repo):
    (repo / "githooks").mkdir()
    git(repo, "config", "core.hooksPath", "githooks")
    wt = add(repo)
    await post_create(repo, wt)
    assert git(wt, "config", "--get", "core.hooksPath") == str((repo / "githooks").resolve())
    assert git(repo, "config", "--get", "core.hooksPath") == "githooks"


async def test_no_hooks(repo):
    wt = add(repo)
    await post_create(repo, wt)
    with pytest.raises(AssertionError):
        git(wt, "config", "--get", "core.hooksPath")


async def test_links_and_removal(repo):
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
    wt = add(repo)
    assert await post_create(repo, wt) == []
    link = wt / "node_modules"
    assert is_link(link) and (link / "pkg" / "index.js").read_text(encoding="utf-8") == "x"
    assert not (wt / ".venv").exists()  # missing in the repo: nothing linked
    remove_links(wt)
    assert not link.exists()
    assert (repo / "node_modules" / "pkg" / "index.js").exists()  # the target survives


async def test_include(repo):
    (repo / ".worktreeinclude").write_text("# comment\n*.env\n\nconfig/*.secret\n",
                                           encoding="utf-8")
    (repo / ".env").write_text("TOKEN=1\n", encoding="utf-8")
    (repo / "sub").mkdir()
    (repo / "sub" / "local.env").write_text("B=2\n", encoding="utf-8")
    (repo / "other.log").write_text("not listed\n", encoding="utf-8")
    with open(repo / ".gitignore", "a", encoding="utf-8") as f:
        f.write("*.log\n")
    wt = add(repo)
    assert await post_create(repo, wt) == []
    assert (wt / ".env").read_text(encoding="utf-8") == "TOKEN=1\n"
    assert (wt / "sub" / "local.env").exists()
    assert not (wt / "other.log").exists()


async def test_failure_is_only_a_warning(repo, monkeypatch):
    (repo / "mycoder.yaml").write_text("k\n", encoding="utf-8")

    def boom(*args):
        raise OSError("disk on fire")

    monkeypatch.setattr(wsetup, "link_large_dirs", boom)
    wt = add(repo)
    warnings = await post_create(repo, wt)
    assert len(warnings) == 1 and "链接大目录" in warnings[0] and "disk on fire" in warnings[0]
    assert (wt / "mycoder.yaml").exists()  # the other steps ran
