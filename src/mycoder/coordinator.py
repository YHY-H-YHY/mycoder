"""Coordinator mode (ch15 F36/F37): two locks, a tool whitelist and a discipline prompt.
Decided once at start-up; there is no way to turn it off while running."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

ENV = "MYCODER_COORDINATOR_MODE"
BADGE = "[COORDINATOR]"

COORDINATOR_ALLOWED_TOOLS: tuple[str, ...] = (
    "Agent", "TeamCreate", "TeamDelete",
    "TeamTaskCreate", "TeamTaskGet", "TeamTaskList", "TeamTaskUpdate",
    "SendMessage", "TaskList", "TaskGet", "TaskStop",
    "read_file", "glob", "grep", "bash",
)
_ALWAYS = ("load_skill",)  # system tools stay available

SYSTEM_PROMPT_SUFFIX = """\
# Coordinator 模式

你是团队的协调者（Lead），只负责拆解目标、派人、决策和收敛，不亲自修改代码：
你没有 write_file / edit_file 工具，代码修改一律交给队员。

按四个阶段推进：
1. Research：必要时用 read_file / glob / grep 做第一次目标定位，弄清要改哪些模块。
2. Synthesis：用 TeamCreate 建团队，用 TeamTaskCreate 把目标拆成带依赖的任务，
   用 Agent(team_name=..., name=...) 派出队员，每人负责一块。
3. Implementation：队员各自在自己的 Worktree 里工作，彼此用 SendMessage 和任务清单协作。
4. Verification：队员都汇报完成后，在项目根目录用 bash 逐个合并：
   git merge worktree-team-<团队>+<队员> --no-ff -m "merge: <队员>"
   有冲突就用 read_file 看冲突、用 bash 写入解决结果，再 git add / git commit；
   解决不了就 git merge --abort，保留队员 Worktree，把冲突文件和 Worktree 路径报告给用户。

纪律：
- 派出队员或发出 SendMessage 后，立刻停手：只用一句话总结「已派 N 名队员做 X，等待汇报」，
  然后结束本轮。不要接着用 read_file / glob / grep / bash 自己去探索，也不要用 sleep 或
  TeamTaskList 轮询。队员完成时你会自动收到 <team-update>。
- 只在三种情况下自己用读类工具：Research 的第一次定位；Synthesis 阶段读队员产出的报告；
  Verification 阶段的 git diff / git status / git merge 等收敛操作。"""


def env_truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


def is_enabled(config: Any, env: Mapping[str, str] | None = None) -> bool:
    """Both locks: ``features.coordinator_mode`` in the config and the environment."""
    if not getattr(config, "coordinator_mode", False):
        return False
    source = os.environ if env is None else env
    return env_truthy(source.get(ENV))


def allowed_tools() -> list[str]:
    return list(COORDINATOR_ALLOWED_TOOLS)


def allowed(name: str) -> bool:
    return name in COORDINATOR_ALLOWED_TOOLS or name in _ALWAYS


def system_prompt_suffix() -> str:
    return SYSTEM_PROMPT_SUFFIX
