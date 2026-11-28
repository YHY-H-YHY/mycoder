"""Background sub-agent tasks (ch13): the manager, its four tools and notifications."""

from mycoder.task.manager import (
    BackgroundTask,
    EventSink,
    TaskError,
    TaskManager,
    TaskStatus,
)
from mycoder.task.notify import build_task_notification, done_notice
from mycoder.task.tools import (
    SendMessageTool,
    TaskGetTool,
    TaskListTool,
    TaskStopTool,
    task_tools,
)

__all__ = [
    "BackgroundTask",
    "EventSink",
    "SendMessageTool",
    "TaskError",
    "TaskGetTool",
    "TaskListTool",
    "TaskManager",
    "TaskStatus",
    "TaskStopTool",
    "build_task_notification",
    "done_notice",
    "task_tools",
]
