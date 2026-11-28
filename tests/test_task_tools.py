"""ch13 F20: TaskList / TaskGet / TaskStop / SendMessage."""

import asyncio
import json

from mycoder.agent.subagent import SubAgentFailed
from mycoder.task import TaskManager, TaskStatus, task_tools
from mycoder.tools import ToolContext
from tests.subagent_support import wait_tasks
from tests.test_task_manager import FakeChild

CTX = ToolContext(cwd=None)


def tools(manager):
    return {t.name: t for t in task_tools(manager)}


async def test_specs():
    t = tools(TaskManager())
    assert list(t) == ["TaskList", "TaskGet", "TaskStop", "SendMessage"]
    assert all(x.read_only for x in t.values())
    assert t["SendMessage"].parameters["required"] == ["name", "message"]


async def test_list_and_get():
    manager = TaskManager()
    t = tools(manager)
    empty = await t["TaskList"].run({}, CTX)
    assert empty.content == "[]"
    gate = asyncio.Event()
    a = manager.launch(FakeChild("A 完成"), "a", name="alpha", description="甲")
    b = manager.launch(FakeChild(gate, "B"), "b")
    await asyncio.sleep(0.05)
    rows = json.loads((await t["TaskList"].run({}, CTX)).content)
    assert [r["id"] for r in rows] == [a.id, b.id]
    assert rows[0] == {"id": a.id, "name": "alpha", "description": "甲", "status": "completed",
                       "tool_count": 0, "last_activity": ""}
    assert rows[1]["status"] == "running"
    got = json.loads((await t["TaskGet"].run({"task_id": a.id}, CTX)).content)
    assert got["result"] == "A 完成" and got["usage"] == {"input_tokens": 0, "output_tokens": 0}
    missing = await t["TaskGet"].run({"task_id": "task_00000000"}, CTX)
    assert missing.is_error and "未知任务" in missing.content
    gate.set()
    await wait_tasks(manager)


async def test_stop():
    manager = TaskManager()
    t = tools(manager)
    task = manager.launch(FakeChild(), "x")
    await asyncio.sleep(0)
    result = await t["TaskStop"].run({"task_id": task.id}, CTX)
    assert json.loads(result.content) == {"task_id": task.id, "status": "cancellation_requested"}
    await wait_tasks(manager)
    assert task.status is TaskStatus.CANCELLED
    again = await t["TaskStop"].run({"task_id": task.id}, CTX)
    assert again.is_error and "已结束" in again.content
    unknown = await t["TaskStop"].run({"task_id": "nope"}, CTX)
    assert unknown.is_error


async def test_send_message():
    manager = TaskManager()
    t = tools(manager)
    child = FakeChild("一", "二")
    task = manager.launch(child, "first", name="w")
    await wait_tasks(manager)
    result = await t["SendMessage"].run({"name": "w", "message": "继续"}, CTX)
    assert json.loads(result.content) == {"task_id": task.id, "status": "resumed"}
    await wait_tasks(manager)
    assert task.result == "二"
    for args, fragment in (({"name": "ghost", "message": "m"}, "没有名为"),
                           ({"name": "w", "message": "  "}, "不能为空")):
        bad = await t["SendMessage"].run(args, CTX)
        assert bad.is_error and fragment in bad.content
    manager.launch(FakeChild(SubAgentFailed("x")), "y", name="f")
    await wait_tasks(manager)
    failed = await t["SendMessage"].run({"name": "f", "message": "m"}, CTX)
    assert failed.is_error and "已失败" in failed.content
