"""TaskList / TaskGet / TaskStop / SendMessage (ch13 F20). None of them needs approval:
they only look at or steer sub-agents, whose own tool calls are checked as usual."""

from __future__ import annotations

import json
import time
from typing import Any

from mycoder.task.manager import BackgroundTask, TaskError, TaskManager
from mycoder.tools.base import Tool, ToolContext, ToolResult


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _brief(task: BackgroundTask) -> dict[str, Any]:
    return {"id": task.id, "name": task.name, "description": task.description,
            "status": task.status.value, "tool_count": task.tool_count,
            "last_activity": task.last_activity}


class _TaskTool(Tool):
    read_only = True

    def __init__(self, manager: TaskManager) -> None:
        self.manager = manager


class TaskListTool(_TaskTool):
    name = "TaskList"
    display_name = "TaskList"
    description = ("列出本次运行中的全部后台子 Agent 任务"
                   "（id、name、状态、工具调用次数、最近活动）。")
    parameters: dict[str, Any] = {"type": "object", "properties": {}, "required": []}
    key_param = ""

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        tasks = self.manager.list()
        if not tasks:
            return ToolResult("[]", summary="没有后台任务")
        return ToolResult(_dump([_brief(t) for t in tasks]), summary=f"{len(tasks)} 个后台任务")


class TaskGetTool(_TaskTool):
    name = "TaskGet"
    display_name = "TaskGet"
    description = "查看一个后台任务的完整状态，包括最终结果或错误。"
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {"task_id": {"type": "string", "description": "任务 id，如 task_ab12cd34"}},
        "required": ["task_id"],
    }
    key_param = "task_id"

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        task = self.manager.get(str(args["task_id"]))
        if task is None:
            return ToolResult.error(f"未知任务：{args['task_id']}")
        data = _brief(task)
        data.update({"result": task.result, "error": task.error,
                     "elapsed_seconds": round(task.elapsed(time.monotonic()), 1),
                     "usage": {"input_tokens": task.usage[0], "output_tokens": task.usage[1]}})
        return ToolResult(_dump(data), summary=f"{task.id} {task.status.value}")


class TaskStopTool(_TaskTool):
    name = "TaskStop"
    display_name = "TaskStop"
    description = "停止一个正在运行的后台任务。"
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {"task_id": {"type": "string", "description": "任务 id"}},
        "required": ["task_id"],
    }
    key_param = "task_id"

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        task_id = str(args["task_id"])
        task = self.manager.get(task_id)
        if task is None:
            return ToolResult.error(f"未知任务：{task_id}")
        if not self.manager.stop(task_id):
            return ToolResult.error(f"任务 {task.id} 已结束（{task.status.value}），无需停止")
        return ToolResult(_dump({"task_id": task.id, "status": "cancellation_requested"}),
                          summary="已请求停止")


class SendMessageTool(_TaskTool):
    name = "SendMessage"
    display_name = "SendMessage"
    description = ("给一个已完成的后台子 Agent（启动时用 name 命名）发送新消息，让它在原有上下文里"
                   "继续工作。跑完后会再次收到 <task-notification>。")
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "启动 Agent 时给的 name"},
            "message": {"type": "string", "description": "新的任务或补充说明"},
        },
        "required": ["name", "message"],
    }
    key_param = "name"

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        message = str(args["message"]).strip()
        if not message:
            return ToolResult.error("message 不能为空")
        try:
            task = self.manager.send_message(str(args["name"]), message)
        except TaskError as e:
            return ToolResult.error(str(e))
        return ToolResult(_dump({"task_id": task.id, "status": "resumed"}),
                          summary=f"{task.id} 继续运行")


def task_tools(manager: TaskManager) -> list[Tool]:
    return [TaskListTool(manager), TaskGetTool(manager), TaskStopTool(manager),
            SendMessageTool(manager)]
