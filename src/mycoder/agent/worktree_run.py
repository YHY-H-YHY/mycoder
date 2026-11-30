"""Running a sub-agent in a temporary Worktree (ch14 F21-F23)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from mycoder.worktree import WorktreeError, WorktreeManager

log = logging.getLogger("mycoder.subagent")

KEPT_NOTE = "\n\n[Worktree 保留在 {path}，分支 {branch}]"
NO_WORKTREE = "当前目录不是 git 仓库根目录，无法使用 Worktree 隔离"
CREATE_FAILED = "无法为子 Agent 创建 Worktree：{error}"

NOTICE = """<worktree-context>
你在一个独立的 git Worktree 中工作，它是父项目的一份隔离副本：
- 父项目目录：{parent}
- 你的工作目录：{path}
相对路径都按你的工作目录解析；你只能读写工作目录内的文件，父项目目录不可访问。
你的修改不会影响父项目，也不会被自动合并。上下文里出现的父项目路径，请换成工作目录下对应的路径。
需要修改文件时，修改前先重新读取一遍。
</worktree-context>"""


def build_worktree_notice(parent_cwd: Path, wt_path: Path) -> str:
    return NOTICE.format(parent=parent_cwd, path=wt_path)


@dataclass
class WorktreeLease:
    """The Worktree an isolated child runs in. ``ensure`` re-creates it under the same
    name after a cleanup (SendMessage resumes); ``release`` cleans it up."""

    manager: WorktreeManager
    name: str
    parent_cwd: Path

    @property
    def path(self) -> Path:
        return self.manager.path_for(self.name)

    async def ensure(self) -> None:
        if self.manager.get(self.name) is None:
            log.info("worktree %s re-created for a resumed sub-agent", self.name)
            await self.manager.create(self.name, "HEAD", manual=False)

    async def release(self) -> str:
        """Clean up; the note to append to the result ("" when the Worktree is gone)."""
        try:
            report = await self.manager.auto_cleanup(self.name)
        except WorktreeError as e:
            log.warning("worktree %s: cleanup failed: %s", self.name, e)
            return KEPT_NOTE.format(path=self.path, branch="worktree-" + self.name)
        if not report.kept:
            return ""
        return KEPT_NOTE.format(path=report.path, branch=report.branch)
