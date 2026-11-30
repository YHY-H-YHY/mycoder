"""TeamCreate / TeamDelete and the shared task list tools (ch15 F20-F22)."""

from __future__ import annotations

import json
from typing import Any

from mycoder.team.model import TeamError
from mycoder.team.tasks import TaskBoard, parse_status
from mycoder.tools.base import Tool, ToolContext, ToolResult

STR_LIST = {"type": "array", "items": {"type": "string"}}
NOT_FOR_SUBAGENT = "子 Agent 不能管理 Team"
TEAM_NAME = {"type": "string", "description": "可选：Team 名（Lead 使用；默认最近创建的 Team）"}


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _str_list(args: dict[str, Any], key: str) -> list[str]:
    value = args.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise TeamError(f"参数 {key} 应为字符串数组")
    return [x.strip() for x in value if x.strip()]


def _opt_str(args: dict[str, Any], key: str) -> str | None:
    value = args.get(key)
    return value if isinstance(value, str) else None


class _TeamTool(Tool):
    # Like the ch13 task tools: no approval, also offered in Plan Mode. They only touch the
    # team's own files under ~/.mycoder/teams (F20-F22).
    read_only = True

    def __init__(self, manager: Any) -> None:
        self.manager = manager

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            return await self.call(args, ctx)
        except TeamError as e:
            return ToolResult.error(str(e))

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raise NotImplementedError

    def _board(self, args: dict[str, Any], ctx: ToolContext) -> tuple[Any, TaskBoard]:
        agent = ctx.agent
        if agent is not None and agent.is_subagent and getattr(agent, "team", None) is None:
            raise TeamError("只有 Team 成员和 Lead 能使用任务清单")
        team = self.manager.team_for(agent, str(args.get("team_name") or "").strip())
        return team, TaskBoard(team.tasks_path)


class TeamCreateTool(_TeamTool):
    name = "TeamCreate"
    display_name = "TeamCreate"
    description = ("创建一个长期存在的 Team，你成为它的 Lead。"
                   "之后用 Agent(team_name=..., name=...) "
                   "派生队员（每人一个 Worktree），用 TeamTask* 维护共享任务清单，用 SendMessage "
                   "和队员通信。全部完成后在项目根目录用 bash 执行 git merge "
                   "worktree-team-<团队>+<队员> --no-ff 合并各人的分支。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "team_name": {"type": "string", "description": "团队名（会被净化用于目录名）"},
            "description": {"type": "string", "description": "可选：团队描述"},
        },
        "required": ["team_name"],
    }
    key_param = "team_name"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if ctx.agent is not None and ctx.agent.is_subagent:
            return ToolResult.error(NOT_FOR_SUBAGENT)
        team = await self.manager.create(str(args["team_name"]),
                                         str(args.get("description") or ""))
        return ToolResult(_dump({"team_name": team.sanitized_name,
                                 "backend": team.backend.value,
                                 "config_path": str(team.config_path)}),
                          summary=f"已创建 Team {team.sanitized_name}（{team.backend.value}）")


class TeamDeleteTool(_TeamTool):
    name = "TeamDelete"
    display_name = "TeamDelete"
    description = ("删除一个 Team：结束所有队员，删除它们的 Worktree（未合并的修改会丢失）和会话。"
                   "有活跃成员时拒绝，除非 force=true。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "team_name": {"type": "string", "description": "团队名"},
            "force": {"type": "boolean", "description": "true 时即使有活跃成员也删除"},
        },
        "required": ["team_name"],
    }
    key_param = "team_name"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        if ctx.agent is not None and ctx.agent.is_subagent:
            return ToolResult.error(NOT_FOR_SUBAGENT)
        team = await self.manager.delete(str(args["team_name"]), args.get("force") is True)
        return ToolResult(_dump({"deleted": team.sanitized_name}),
                          summary=f"已删除 Team {team.sanitized_name}")


class TeamTaskCreateTool(_TeamTool):
    name = "TeamTaskCreate"
    display_name = "TeamTaskCreate"
    description = ("在团队共享任务清单里新建任务，可指定负责人和依赖"
                   "（blocked_by：先完成的任务 id）。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "任务标题"},
            "description": {"type": "string", "description": "任务详情"},
            "assignee": {"type": "string", "description": "负责人（队员名）"},
            "blocked_by": {**STR_LIST, "description": "依赖的任务 id 列表"},
            "team_name": TEAM_NAME,
        },
        "required": ["title"],
    }
    key_param = "title"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        _, board = self._board(args, ctx)
        task = await board.create(str(args["title"]), str(args.get("description") or ""),
                                  str(args.get("assignee") or ""),
                                  _str_list(args, "blocked_by"))
        return ToolResult(_dump(task.to_dict()), summary=f"已创建 {task.id}")


class TeamTaskGetTool(_TeamTool):
    name = "TeamTaskGet"
    display_name = "TeamTaskGet"
    description = "查看共享任务清单里一个任务的详情（含依赖和 is_ready）。"
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {"task_id": {"type": "string", "description": "任务 id"},
                       "team_name": TEAM_NAME},
        "required": ["task_id"],
    }
    key_param = "task_id"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        _, board = self._board(args, ctx)
        task, ready = await board.get(str(args["task_id"]))
        return ToolResult(_dump(task.to_dict(ready)), summary=f"{task.id} {task.status.value}")


class TeamTaskListTool(_TeamTool):
    name = "TeamTaskList"
    display_name = "TeamTaskList"
    description = ("列出团队共享任务清单，可按状态过滤（pending / in_progress / completed / "
                   "blocked）。每项带 is_ready：它依赖的任务是否都已完成。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {"status": {"type": "string", "description": "可选：按状态过滤"},
                       "team_name": TEAM_NAME},
        "required": [],
    }
    key_param = "status"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        _, board = self._board(args, ctx)
        raw = str(args.get("status") or "").strip()
        status = parse_status(raw) if raw else None
        items = await board.list(status)
        return ToolResult(_dump([t.to_dict(ready) for t, ready in items]),
                          summary=f"{len(items)} 个任务")


class TeamTaskUpdateTool(_TeamTool):
    name = "TeamTaskUpdate"
    display_name = "TeamTaskUpdate"
    description = ("更新共享任务：标题、描述、状态、负责人，或增删依赖"
                   "（add_blocked_by：本任务要等哪些任务完成；add_blocks：哪些任务要等本任务"
                   "完成），依赖双向维护。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "task_id": {"type": "string", "description": "任务 id"},
            "title": {"type": "string"},
            "description": {"type": "string"},
            "status": {"type": "string",
                       "description": "pending / in_progress / completed / blocked"},
            "assignee": {"type": "string"},
            "add_blocks": STR_LIST,
            "add_blocked_by": STR_LIST,
            "remove_blocks": STR_LIST,
            "remove_blocked_by": STR_LIST,
            "team_name": TEAM_NAME,
        },
        "required": ["task_id"],
    }
    key_param = "task_id"

    async def call(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        _, board = self._board(args, ctx)
        task, ready = await board.update(
            str(args["task_id"]), title=_opt_str(args, "title"),
            description=_opt_str(args, "description"), status=args.get("status"),
            assignee=_opt_str(args, "assignee"), add_blocks=_str_list(args, "add_blocks"),
            add_blocked_by=_str_list(args, "add_blocked_by"),
            remove_blocks=_str_list(args, "remove_blocks"),
            remove_blocked_by=_str_list(args, "remove_blocked_by"))
        return ToolResult(_dump(task.to_dict(ready)), summary=f"{task.id} 已更新")


def team_admin_tools(manager: Any) -> list[Tool]:
    return [TeamCreateTool(manager), TeamDeleteTool(manager)]


def team_task_tools(manager: Any) -> list[Tool]:
    return [TeamTaskCreateTool(manager), TeamTaskGetTool(manager), TeamTaskListTool(manager),
            TeamTaskUpdateTool(manager)]
