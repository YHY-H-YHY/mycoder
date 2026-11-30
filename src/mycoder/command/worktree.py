"""/worktree (ch14 F24-F29)."""

from __future__ import annotations

import logging

from mycoder.command.model import display_width, pad
from mycoder.command.ui import UI, WorktreeControl

log = logging.getLogger("mycoder.command")

USAGE = ("用法：/worktree create <名字> | list | enter <名字> | exit [--remove] [--discard]"
         " | remove <名字> [--discard]")
UNAVAILABLE = "Worktree 不可用：当前目录不是 git 仓库根目录"
NONE_YET = "还没有 Worktree（用 /worktree create <名字> 创建）"
LIST_HEADER = "Worktree（* 当前所在）："


def _flags(words: list[str], allowed: set[str]) -> set[str] | None:
    flags = set(words)
    return flags if flags <= allowed else None


async def _run(ui: UI, control: WorktreeControl, sub: str, rest: list[str]) -> None:
    try:
        if sub == "create":
            path, branch = await control.create(rest[0])
            ui.notice(f"已创建 Worktree {rest[0]}：{path}（分支 {branch}）")
        elif sub == "enter":
            path = await control.enter(rest[0])
            ui.notice(f"已进入 Worktree {rest[0]}，工作目录：{path}")
        elif sub == "exit":
            name, removed = await control.exit("--remove" in rest, "--discard" in rest)
            ui.notice(f"已退出 Worktree {name}" + ("，并已删除" if removed else "（保留）"))
        elif sub == "remove":
            await control.remove(rest[0], "--discard" in rest[1:])
            ui.notice(f"已删除 Worktree {rest[0]}")
    except Exception as e:  # WorktreeError / SlugError: the message says why
        log.info("/worktree %s failed: %s", sub, type(e).__name__)
        ui.notice(f"⚠ {e}")


def _list(ui: UI, control: WorktreeControl) -> None:
    items = control.list()
    if not items:
        ui.notice(NONE_YET)
        return
    width = max(display_width(w.name) for w in items) + 2
    lines = [LIST_HEADER]
    for w in items:
        mark = "*" if w.current else " "
        tag = "  [手动]" if w.manual else ""
        lines.append(f"{mark} {pad(w.name, width)}{w.branch}  {w.path}{tag}")
    ui.notice("\n".join(lines))


def worktree_command(ui: UI, args: str) -> None:
    control = ui.worktrees()
    if control is None:
        ui.notice(UNAVAILABLE)
        return
    words = args.split()
    if not words:
        ui.notice(USAGE)
        return
    sub, rest = words[0].lower(), words[1:]
    if sub == "list" and not rest:
        _list(ui, control)
        return
    ok = (sub in ("create", "enter") and len(rest) == 1) \
        or (sub == "exit" and _flags(rest, {"--remove", "--discard"}) is not None) \
        or (sub == "remove" and len(rest) >= 1 and not rest[0].startswith("--")
            and _flags(rest[1:], {"--discard"}) is not None)
    if not ok:
        ui.notice(USAGE)
        return
    ui.run_async(_run(ui, control, sub, rest))
