"""Set-up after ``git worktree add`` (ch14 F8-F11). Every step is best effort."""

from __future__ import annotations

import fnmatch
import logging
import os
import shutil
from pathlib import Path

from mycoder.worktree.git import run_git

log = logging.getLogger("mycoder.worktree")

LINK_DIRS = ("node_modules", ".venv", "vendor")
LOCAL_FILES = ("mycoder.yaml", ".mycoder/settings.local.yaml")
INCLUDE_FILE = ".worktreeinclude"
HUSKY_DIR = ".husky"


# ---- links ----

def is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def make_link(target: Path, link: Path) -> None:
    """A directory symlink; on Windows without the privilege, a junction instead."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi  # Windows only: junctions need no special privilege

        _winapi.CreateJunction(str(target), str(link))


def remove_links(wt: Path, link_dirs: tuple[str, ...] = LINK_DIRS) -> None:
    """Remove our links (never what they point to) before the Worktree is deleted."""
    for name in link_dirs:
        path = wt / name
        if path.is_symlink():
            os.unlink(path)
        elif os.path.isjunction(path):
            os.rmdir(path)  # removes the junction itself


# ---- the four steps ----

def copy_local_files(repo: Path, wt: Path) -> None:
    """A: local config files that git does not carry."""
    for rel in LOCAL_FILES:
        src, dst = repo / rel, wt / rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


async def setup_hooks(repo: Path, wt: Path) -> None:
    """B: point the Worktree's own core.hooksPath at the main repository's hooks dir."""
    try:
        configured = await run_git(repo, "config", "--get", "core.hooksPath")
    except Exception:  # unset: git exits 1
        configured = ""
    if configured.strip():
        hooks = Path(configured.strip())
        if not hooks.is_absolute():
            hooks = repo / hooks
    elif (repo / HUSKY_DIR).is_dir():
        hooks = repo / HUSKY_DIR
    else:
        return  # the default .git/hooks is shared by every worktree already
    await run_git(repo, "config", "extensions.worktreeConfig", "true")
    await run_git(wt, "config", "--worktree", "core.hooksPath", str(hooks.resolve()))


def link_large_dirs(repo: Path, wt: Path, link_dirs: tuple[str, ...] = LINK_DIRS) -> None:
    """C: share big dependency directories instead of reinstalling them."""
    for name in link_dirs:
        src, dst = repo / name, wt / name
        if src.is_dir() and not os.path.lexists(dst):
            make_link(src.resolve(), dst)


def read_include_patterns(repo: Path) -> list[str]:
    try:
        text = (repo / INCLUDE_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    return [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]


async def copy_included(repo: Path, wt: Path) -> None:
    """D: ignored files the project still needs to run (listed in .worktreeinclude)."""
    patterns = read_include_patterns(repo)
    if not patterns:
        return
    out = await run_git(repo, "ls-files", "--others", "--ignored", "--exclude-standard")
    copied = 0
    for rel in out.splitlines():
        rel = rel.strip()
        if not rel or rel.startswith(".mycoder/worktrees/"):
            continue
        name = rel.rsplit("/", 1)[-1]
        if not any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in patterns):
            continue
        src, dst = repo / rel, wt / rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
    log.info("worktree include: %d file(s) copied", copied)


async def post_create(repo: Path, wt: Path, link_dirs: tuple[str, ...] = LINK_DIRS
                      ) -> list[str]:
    """Run A-D; returns one warning per failed step (the Worktree is usable anyway)."""
    warnings: list[str] = []

    async def step(label: str, fn, *args) -> None:
        try:
            result = fn(*args)
            if hasattr(result, "__await__"):
                await result
        except Exception as e:
            warnings.append(f"Worktree 初始化（{label}）失败：{type(e).__name__}: {e}")

    await step("复制本地配置", copy_local_files, repo, wt)
    await step("git hooks", setup_hooks, repo, wt)
    await step("链接大目录", link_large_dirs, repo, wt, link_dirs)
    await step(".worktreeinclude", copy_included, repo, wt)
    return warnings
