"""The <task-notification> block injected into the main conversation (ch13 F18)."""

from __future__ import annotations

from mycoder.task.manager import BackgroundTask, TaskStatus

RESULT_MAX = 4000  # characters of a result in the notification; TaskGet has the rest


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) <= RESULT_MAX:
        return text
    return text[:RESULT_MAX] + "…（已截断，完整结果用 TaskGet 查看）"


def build_task_notification(task: BackgroundTask) -> str:
    name = f' (name="{task.name}")' if task.name else ""
    lines = ["<task-notification>", f"Task {task.id}{name}: {task.status.value}"]
    if task.description:
        lines.append(f"Description: {task.description}")
    if task.status is TaskStatus.COMPLETED:
        lines.append(f"Result: {_clip(task.result) or '（子 Agent 没有输出）'}")
    elif task.status is TaskStatus.CANCELLED:
        lines.append("Error: 任务已被取消")
    else:
        lines.append(f"Error: {task.error}")
        if task.result.strip():
            lines.append(f"Partial result: {_clip(task.result)}")
    lines.append("</task-notification>")
    return "\n".join(lines)


def done_notice(task: BackgroundTask) -> str:
    """The one-line notice shown in the chat (not sent to the model)."""
    label = f"{task.id}（{task.name}）" if task.name else task.id
    text = {TaskStatus.COMPLETED: "已完成", TaskStatus.FAILED: "失败",
            TaskStatus.CANCELLED: "已取消"}.get(task.status, task.status.value)
    tail = f"：{task.description}" if task.description else ""
    return f"⚑ 后台任务 {label} {text}{tail}"
