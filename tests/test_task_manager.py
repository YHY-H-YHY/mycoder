"""ch13 F14-F19: the background task manager, its sink and notifications."""

import asyncio

import pytest

from mycoder.agent.events import ApprovalRequested, ToolStarted, UsageReport
from mycoder.agent.subagent import MaxTurnsReached, SubAgentFailed
from mycoder.permission import Choice, Mode
from mycoder.task import (
    EventSink,
    TaskError,
    TaskManager,
    TaskStatus,
    build_task_notification,
    done_notice,
)
from tests.subagent_support import wait_tasks


class FakeChild:
    """run_to_completion plays ``steps``: a str returns it, an exception raises it, an
    asyncio.Event is awaited; events in ``emit_first`` go to the sink first."""

    def __init__(self, *steps, emit_first=()):
        self.label = "fake"
        self.steps = list(steps)
        self.emit_first = list(emit_first)
        self.calls = []

    async def run_to_completion(self, task, mode=Mode.DEFAULT, emit=None):
        self.calls.append((task, mode))
        for event in self.emit_first:
            emit(event)
        while self.steps:
            step = self.steps.pop(0)
            if isinstance(step, asyncio.Event):
                await step.wait()
            elif isinstance(step, BaseException):
                raise step
            else:
                return step
        await asyncio.Event().wait()


def approval():
    return ApprovalRequested("c", "[来自 SubAgent x] Bash", "echo", "r", (Choice.ALLOW_ONCE,
                             Choice.DENY), asyncio.get_running_loop().create_future())


async def test_launch_completes_and_notifies():
    done = []
    manager = TaskManager(on_done=done.append)
    child = FakeChild("结果", emit_first=[ToolStarted("1", "Read", "a"), UsageReport(10, 3),
                                         ToolStarted("2", "Bash", "ls"), UsageReport(5, 1)])
    task = manager.launch(child, "做事", mode=Mode.PLAN, name="n", description="描述")
    assert task.id.startswith("task_") and len(task.id) == 13
    await wait_tasks(manager)
    assert done == [task] and task.status is TaskStatus.COMPLETED and task.result == "结果"
    assert (task.tool_count, task.last_activity, task.usage) == (2, "Bash", (15, 4))
    assert child.calls == [("做事", Mode.PLAN)] and task.end_time >= task.start_time
    text = build_task_notification(task)
    assert text.splitlines()[0] == "<task-notification>"
    assert f'Task {task.id} (name="n"): completed' in text and "Result: 结果" in text
    assert text.endswith("</task-notification>")
    assert done_notice(task).startswith(f"⚑ 后台任务 {task.id}（n） 已完成")


@pytest.mark.parametrize(("error", "status", "fragment"), [
    (SubAgentFailed("HTTP 500"), TaskStatus.FAILED, "Error: HTTP 500"),
    (RuntimeError("bug"), TaskStatus.FAILED, "Error: bug"),
    (MaxTurnsReached(3, "半成品"), TaskStatus.FAILED, "Partial result: 半成品"),
])
async def test_failures(error, status, fragment):
    manager = TaskManager()
    task = manager.launch(FakeChild(error), "x")
    await wait_tasks(manager)
    assert task.status is status and task.error
    assert fragment in build_task_notification(task)


async def test_stop():
    manager = TaskManager()
    task = manager.launch(FakeChild(), "x")
    await asyncio.sleep(0)
    assert manager.stop(task.id) is True
    await wait_tasks(manager)
    assert task.status is TaskStatus.CANCELLED
    assert manager.stop(task.id) is False and manager.stop("task_nope") is False
    assert "Error: 任务已被取消" in build_task_notification(task)


async def test_send_message_reuses_id():
    done = []
    manager = TaskManager(on_done=done.append)
    child = FakeChild("第一次", "第二次")
    task = manager.launch(child, "一", name="w")
    await wait_tasks(manager)
    again = manager.send_message("w", "二")
    assert again is task and task.status is TaskStatus.RUNNING and task.result == ""
    await wait_tasks(manager)
    assert task.result == "第二次" and [c[0] for c in child.calls] == ["一", "二"]
    assert done == [task, task] and len(manager.list()) == 1


async def test_send_message_errors():
    manager = TaskManager()
    gate = asyncio.Event()
    manager.launch(FakeChild(gate, "x"), "a", name="busy")
    failed = manager.launch(FakeChild(SubAgentFailed("e")), "b", name="bad")
    with pytest.raises(TaskError, match="没有名为 ghost"):
        manager.send_message("ghost", "m")
    with pytest.raises(TaskError, match="仍在运行"):
        manager.send_message("busy", "m")
    gate.set()
    await wait_tasks(manager)
    with pytest.raises(TaskError, match="已失败"):
        manager.send_message("bad", "m")
    assert failed.status is TaskStatus.FAILED


async def test_name_taken_by_later_launch():
    manager = TaskManager()
    first = manager.launch(FakeChild("1"), "a", name="same")
    second = manager.launch(FakeChild("2"), "b", name="same")
    assert manager.find("same") is second and manager.get(first.id) is first
    await wait_tasks(manager)
    assert [t.id for t in manager.list()] == [first.id, second.id]


async def test_background_approvals():
    seen = []
    manager = TaskManager(on_approval=lambda ev, task: seen.append((ev, task)))
    event = approval()
    task = manager.launch(FakeChild("ok", emit_first=[event]), "x")
    await wait_tasks(manager)
    assert seen == [(event, task)]
    plain = TaskManager()
    event2 = approval()
    plain.launch(FakeChild("ok", emit_first=[event2]), "x")
    await wait_tasks(plain)
    assert event2.future.result() is Choice.DENY  # no UI: denied


async def test_sink_reroutes_pending_on_background():
    forwarded, later = [], []
    sink = EventSink(forward=forwarded.append)
    first, second = approval(), approval()
    sink(first)
    sink(second)
    first.future.set_result(Choice.ALLOW_ONCE)
    assert forwarded == [first, second] and sink.pending_approvals == 1
    sink.to_background(later.append)
    assert later == [second]
    third = approval()
    sink(third)
    assert later == [second, third] and forwarded == [first, second]


async def test_adopt_keeps_counters():
    manager = TaskManager()
    sink = EventSink()
    sink(ToolStarted("1", "Grep", "x"))
    gate = asyncio.Event()
    child = FakeChild(gate, "接管后完成")
    handle = asyncio.create_task(child.run_to_completion("t", Mode.DEFAULT, sink))
    task = manager.adopt(child, handle, sink, name="a", description="d", start_time=1.0)
    assert task.tool_count == 1 and task.start_time == 1.0
    gate.set()
    await wait_tasks(manager)
    assert task.status is TaskStatus.COMPLETED and task.result == "接管后完成"


async def test_shutdown_cancels_running():
    done = []
    manager = TaskManager(on_done=done.append)
    task = manager.launch(FakeChild(), "x")
    await asyncio.sleep(0)
    await manager.shutdown()
    assert task.status is TaskStatus.CANCELLED and done == [task]


async def test_long_result_clipped():
    from mycoder.task.notify import RESULT_MAX

    manager = TaskManager()
    task = manager.launch(FakeChild("x" * (RESULT_MAX + 50)), "x")
    await wait_tasks(manager)
    text = build_task_notification(task)
    assert "已截断" in text and len(text) < RESULT_MAX + 300
