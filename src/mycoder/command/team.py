"""/team (ch15 F40-F43)."""

from __future__ import annotations

import logging
from typing import Any

from mycoder.command.model import display_width, pad
from mycoder.command.ui import UI

log = logging.getLogger("mycoder.command")

USAGE = "用法：/team list | info <名> | delete <名> [--force] | kill <成员>"
UNAVAILABLE = "Team 不可用（没有加载 Agent 角色）"
NONE_YET = "还没有 Team（让主 Agent 调用 TeamCreate 创建）"


def _state(active: bool | None) -> str:
    return "空闲" if active is False else "活跃"


def _list(ui: UI, teams: Any) -> None:
    items = teams.list()
    if not items:
        ui.notice(NONE_YET)
        return
    width = max(display_width(t.sanitized_name) for t in items) + 2
    lines = ["Team："]
    for t in items:
        mates = t.teammates
        active = sum(m.is_active is not False for m in mates)
        lines.append(f"  {pad(t.sanitized_name, width)}{t.backend.value}  "
                     f"{len(mates)} 名队员  [{active}/{len(mates)}] 活跃")
    ui.notice("\n".join(lines))


async def _info(ui: UI, teams: Any, name: str) -> None:
    team = teams.get(name)
    if team is None:
        ui.notice(f"⚠ 没有名为 {name} 的 Team")
        return
    team.reload_members_locked()
    counts = await teams.task_counts(team)
    lines = [f"Team {team.sanitized_name}（{team.backend.value}）",
             f"  配置：{team.config_path}"]
    if team.description:
        lines.append(f"  描述：{team.description}")
    mates = team.teammates
    if not mates:
        lines.append("  （还没有队员）")
    for m in mates:
        lines.append(f"  - {m.name}  {m.agent_id}  {m.backend_type.value}  "
                     f"{_state(m.is_active)}  任务 {counts.get(m.name, 0)} 个")
        lines.append(f"      worktree：{m.worktree_path}（分支 {m.branch}）")
        if m.pane_id:
            lines.append(f"      窗格：{m.pane_id}")
    ui.notice("\n".join(lines))


async def _run(ui: UI, teams: Any, sub: str, rest: list[str]) -> None:
    try:
        if sub == "info":
            await _info(ui, teams, rest[0])
        elif sub == "delete":
            team = await teams.delete(rest[0], force="--force" in rest[1:])
            ui.notice(f"已删除 Team {team.sanitized_name}")
        elif sub == "kill":
            team, member = await teams.kill_member(rest[0])
            ui.notice(f"已终止队员 {member.name}（Team {team.sanitized_name}），"
                      f"Worktree 保留在 {member.worktree_path}")
    except Exception as e:  # TeamError: the message says why
        log.info("/team %s failed: %s", sub, type(e).__name__)
        ui.notice(f"⚠ {e}")


def team_command(ui: UI, args: str) -> None:
    teams = ui.teams()
    if teams is None:
        ui.notice(UNAVAILABLE)
        return
    words = args.split()
    sub, rest = (words[0].lower(), words[1:]) if words else ("list", [])
    if sub == "list" and not rest:
        _list(ui, teams)
        return
    ok = (sub in ("info", "kill") and len(rest) == 1) \
        or (sub == "delete" and len(rest) >= 1 and not rest[0].startswith("--")
            and set(rest[1:]) <= {"--force"})
    if not ok:
        ui.notice(USAGE)
        return
    ui.run_async(_run(ui, teams, sub, rest))
