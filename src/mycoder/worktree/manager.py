"""WorktreeManager: the whole Worktree lifecycle of one repository (ch14 F3-F16, F32)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from mycoder.worktree.git import (
    GitError,
    has_changes,
    has_unique_commits,
    private_gitdir,
    read_head_sha,
    run_git,
    run_git_sync,
)
from mycoder.worktree.model import (
    BRANCH_PREFIX,
    CleanupReport,
    ExitAction,
    ExitOptions,
    ExitReport,
    Worktree,
    WorktreeError,
    WorktreeHasChangesError,
    WorktreeSession,
)
from mycoder.worktree.session import SESSION_NAME, load_session, save_session
from mycoder.worktree.setup import LINK_DIRS, is_link, post_create, remove_links
from mycoder.worktree.slug import flat_slug, validate_slug

log = logging.getLogger("mycoder.worktree")

WORKTREES_DIR = Path(".mycoder") / "worktrees"
META_NAME = "mycoder-worktree.json"  # in the Worktree's private git dir (F5)
EPHEMERAL = re.compile(r"^agent-a[0-9a-f]{7}$")  # sub-agent Worktrees (F22 / F32)
REMOVE_SETTLE = 0.1  # seconds between "worktree remove" and "branch -D" (lock files)

NOT_REPO_ROOT = "当前目录不是 git 仓库根目录，Worktree 不可用"
KEEP_CHANGES = ExitOptions()  # the default: refuse to delete anything with changes
HAS_CHANGES = "Worktree {name} 有未提交的修改或新的 commit，已拒绝删除（确认放弃请加 --discard）"


def random_agent_name() -> str:
    return "agent-a" + secrets.token_hex(4)[:7]


def _same_path(a: Path | str, b: Path | str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


class WorktreeManager:
    def __init__(self, repo_root: Path, *, link_dirs: tuple[str, ...] = LINK_DIRS) -> None:
        root = Path(os.path.realpath(repo_root))
        try:
            top = run_git_sync(root, "rev-parse", "--show-toplevel")
        except GitError as e:
            raise WorktreeError(f"{NOT_REPO_ROOT}（{e}）") from None
        if not top or not _same_path(top, root):
            raise WorktreeError(NOT_REPO_ROOT)
        self.repo_root = root
        self.worktree_dir = root / WORKTREES_DIR
        self.session_file = root / ".mycoder" / SESSION_NAME
        self.link_dirs = tuple(link_dirs)
        self.warnings: list[str] = []
        self._lock = asyncio.Lock()
        self._active: dict[str, Worktree] = {}
        self.worktree_dir.mkdir(parents=True, exist_ok=True)
        self.current_session = self._load_session()
        for child in sorted(self.worktree_dir.iterdir()):
            if child.is_dir():
                wt = self._restore(child)
                if wt is not None:
                    self._active[wt.name] = wt
        log.info("worktree manager: %d worktree(s), session=%s", len(self._active),
                 self.current_session.worktree_name if self.current_session else "-")

    # ---- start-up ----

    def _load_session(self) -> WorktreeSession | None:
        try:
            session = load_session(self.session_file)
        except ValueError as e:
            self.warnings.append(f"Worktree 会话文件损坏，已清空：{e}")
            save_session(self.session_file, None)
            return None
        if session is not None and not Path(session.worktree_path).is_dir():
            self.warnings.append(
                f"上次的 Worktree 会话 {session.worktree_name} 指向的目录已不存在，已清空")
            save_session(self.session_file, None)
            return None
        return session

    def _restore(self, path: Path) -> Worktree | None:
        """Fast restore (F7): file reads only, no git subprocess."""
        gitdir = private_gitdir(path)
        if gitdir is None:
            return None
        try:
            data = json.loads((gitdir / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        wt = Worktree.from_meta(data, path) if data is not None else None
        if wt is not None:
            return wt
        try:
            created = datetime.fromtimestamp(path.stat().st_mtime)
        except OSError:
            created = datetime.now()
        return Worktree(name=path.name, path=path, branch=BRANCH_PREFIX + path.name,
                        based_on="HEAD", head_commit=read_head_sha(path) or "",
                        created=created, manual=True)

    def is_ignored_by_git(self) -> bool:
        """F34: are the Worktree directory and the session file ignored by git?"""
        for rel in (".mycoder/worktrees/x", f".mycoder/{SESSION_NAME}"):
            try:
                run_git_sync(self.repo_root, "check-ignore", "-q", rel)
            except GitError:
                return False
        return True

    # ---- queries ----

    def list(self) -> list[Worktree]:
        return sorted(self._active.values(), key=lambda w: w.name)

    def get(self, name: str) -> Worktree | None:
        return self._active.get(name)

    def path_for(self, name: str) -> Path:
        return self.worktree_dir / flat_slug(name)

    def _links(self, wt: Path) -> list[str]:
        return [name for name in self.link_dirs if is_link(wt / name)]

    async def has_changes(self, wt: Worktree) -> bool:
        return await has_changes(wt.path, wt.head_commit or "HEAD", self._links(wt.path))

    # ---- create (F6) ----

    async def create(self, name: str, base_ref: str = "HEAD", *, manual: bool) -> Worktree:
        validate_slug(name)
        flat = flat_slug(name)
        path = self.worktree_dir / flat
        branch = BRANCH_PREFIX + flat
        async with self._lock:
            if name in self._active:
                raise WorktreeError(f"Worktree {name} 已存在")
            if path.exists():
                wt = self._restore(path)
                if wt is None:
                    raise WorktreeError(f"目录 {path} 已存在但不是 Worktree")
                self._active[name] = wt
                log.info("worktree %s restored", name)
                return wt
            self.worktree_dir.mkdir(parents=True, exist_ok=True)
            try:
                await run_git(self.repo_root, "worktree", "add", "-B", branch, str(path),
                              base_ref)
            except GitError as e:
                shutil.rmtree(path, ignore_errors=True)
                with contextlib.suppress(GitError):
                    await run_git(self.repo_root, "worktree", "prune")
                raise WorktreeError(f"创建 Worktree {name} 失败：{e}") from None
            for warning in await post_create(self.repo_root, path, self.link_dirs):
                log.warning("worktree %s: %s", name, warning)
            head = read_head_sha(path)
            if head is None:
                try:
                    head = await run_git(path, "rev-parse", "HEAD")
                except GitError:
                    head = ""
            wt = Worktree(name=name, path=path, branch=branch, based_on=base_ref,
                          head_commit=head, created=datetime.now(), manual=manual)
            gitdir = private_gitdir(path)
            if gitdir is not None:
                try:
                    (gitdir / META_NAME).write_text(json.dumps(wt.to_meta()), encoding="utf-8")
                except OSError as e:
                    log.warning("worktree %s: meta not written (%s)", name, type(e).__name__)
            self._active[name] = wt
            log.info("worktree %s created (%s, manual=%s)", name, branch, manual)
            return wt

    # ---- enter / exit (F14 / F15) ----

    async def enter(self, name: str) -> WorktreeSession:
        async with self._lock:
            wt = self._active.get(name)
            if wt is None:
                raise WorktreeError(f"没有名为 {name} 的 Worktree")
            current = self.current_session
            if current is not None:
                if current.worktree_name == name:
                    return current
                raise WorktreeError(f"已在 Worktree {current.worktree_name} 中，"
                                    "请先 /worktree exit")
            branch = head = ""
            with contextlib.suppress(GitError):
                branch = await run_git(self.repo_root, "rev-parse", "--abbrev-ref", "HEAD")
            with contextlib.suppress(GitError):
                head = await run_git(self.repo_root, "rev-parse", "HEAD")
            session = WorktreeSession(
                original_cwd=str(self.repo_root), worktree_path=str(wt.path),
                worktree_name=name, original_branch=branch, original_head_commit=head,
                session_id=uuid.uuid4().hex)
            save_session(self.session_file, session)
            self.current_session = session
            log.info("worktree %s entered", name)
            return session

    async def exit(self, action: ExitAction = ExitAction.KEEP,
                   opts: ExitOptions = KEEP_CHANGES) -> ExitReport:
        async with self._lock:
            session = self.current_session
            if session is None:
                raise WorktreeError("当前不在任何 Worktree 中")
            name = session.worktree_name
            wt = self._active.get(name)
            if action is ExitAction.REMOVE and wt is not None and not opts.discard_changes \
                    and await self.has_changes(wt):
                raise WorktreeHasChangesError(HAS_CHANGES.format(name=name))
            save_session(self.session_file, None)
            self.current_session = None
            log.info("worktree %s exited (%s)", name, action.value)
            removed = False
            if action is ExitAction.REMOVE and wt is not None:
                await self._remove_locked(wt)
                removed = True
            path = wt.path if wt is not None else Path(session.worktree_path)
            return ExitReport(name, removed, path, wt.branch if wt is not None else "")

    # ---- remove (F13) ----

    async def remove(self, name: str, opts: ExitOptions = KEEP_CHANGES) -> None:
        async with self._lock:
            wt = self._active.get(name)
            if wt is None:
                raise WorktreeError(f"没有名为 {name} 的 Worktree")
            if self.current_session is not None and self.current_session.worktree_name == name:
                raise WorktreeError(f"Worktree {name} 是当前会话，请先 /worktree exit")
            if not opts.discard_changes and await self.has_changes(wt):
                raise WorktreeHasChangesError(HAS_CHANGES.format(name=name))
            await self._remove_locked(wt)

    async def _remove_locked(self, wt: Worktree) -> None:
        try:
            remove_links(wt.path, self.link_dirs)
        except OSError as e:
            log.warning("worktree %s: links not removed (%s)", wt.name, type(e).__name__)
        try:
            await run_git(self.repo_root, "worktree", "remove", "--force", str(wt.path))
        except GitError as e:
            log.warning("worktree %s: git worktree remove failed: %s", wt.name, e)
        await asyncio.sleep(REMOVE_SETTLE)
        if wt.path.exists():
            shutil.rmtree(wt.path, ignore_errors=True)
            with contextlib.suppress(GitError):
                await run_git(self.repo_root, "worktree", "prune")
        with contextlib.suppress(GitError):
            await run_git(self.repo_root, "branch", "-D", wt.branch)
        self._active.pop(wt.name, None)
        log.info("worktree %s removed", wt.name)

    # ---- automatic cleanup (F16 / F32) ----

    async def auto_cleanup(self, name: str) -> CleanupReport:
        wt = self._active.get(name)
        if wt is None:
            return CleanupReport(kept=False)
        if wt.manual or await self.has_changes(wt):
            log.info("worktree %s kept", name)
            return CleanupReport(kept=True, path=wt.path, branch=wt.branch)
        try:
            await self.remove(name, ExitOptions(discard_changes=True))
        except WorktreeError as e:
            log.warning("worktree %s: cleanup failed: %s", name, e)
            return CleanupReport(kept=True, path=wt.path, branch=wt.branch)
        return CleanupReport(kept=False)

    async def sweep_stale(self, cutoff: datetime) -> list[str]:
        """Remove old, unchanged sub-agent Worktrees; anything doubtful is kept."""
        removed: list[str] = []
        try:
            children = sorted(self.worktree_dir.iterdir())
        except OSError:
            return removed
        for child in children:
            name = child.name
            try:
                if not child.is_dir() or not EPHEMERAL.fullmatch(name):  # layer 1
                    continue
                if datetime.fromtimestamp(child.stat().st_mtime) > cutoff:  # layer 2
                    continue
                session = self.current_session
                if session is not None and _same_path(session.worktree_path, child):
                    continue
                wt = self._active.get(name) or self._restore(child)
                if wt is None:
                    continue
                self._active.setdefault(name, wt)
                if await self.has_changes(wt):  # layer 3
                    continue
                if await has_unique_commits(child, wt.branch):
                    continue
                await self.remove(name, ExitOptions(discard_changes=True))
                removed.append(name)
            except Exception as e:  # never let one directory stop the sweep
                log.warning("worktree sweep: %s skipped (%s)", name, type(e).__name__)
        if removed:
            log.info("worktree sweep: removed %d stale worktree(s)", len(removed))
        return removed
