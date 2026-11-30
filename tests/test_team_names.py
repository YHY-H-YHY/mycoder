"""ch15 F24: the shared name registry and the TaskManager changes."""

import asyncio

import pytest

from mycoder.permission import Mode
from mycoder.task import TaskError, TaskManager, TaskStatus
from mycoder.task.names import AgentNameRegistry


def test_registry():
    r = AgentNameRegistry()
    r.register("alice", "a1")
    assert r.resolve("alice") == "a1" and r.resolve("a1") == "a1" and r.resolve("x") is None
    assert r.name_of("a1") == "alice"
    r.register("alice", "a2")  # a later registration takes the name over
    assert r.resolve("alice") == "a2" and r.name_of("a1") is None
    r.register("bob", "a2")  # an id gets a new name
    assert r.resolve("alice") is None and r.items() == {"bob": "a2"}
    r.unregister_id("a2")
    assert r.items() == {}
    r.register("c", "a3")
    r.unregister("c")
    assert r.resolve("a3") is None
    r.register("", "x")
    assert r.items() == {}


class Echo:
    label = "echo"

    def __init__(self):
        self.calls = []

    async def run_to_completion(self, text, mode=Mode.DEFAULT, emit=None):
        self.calls.append((text, mode))
        await asyncio.sleep(0)
        return f"done:{text}"


async def test_launch_with_id_listener_and_resume():
    names = AgentNameRegistry()
    m = TaskManager(names=names)
    seen = []

    async def listener(task):
        await asyncio.sleep(0)
        seen.append((task.id, task.status, task.team))

    m.add_listener(listener)
    agent = Echo()
    task = m.launch(agent, "a", name="alice", task_id="agent-1234abcd", team="t1")
    assert task.id == "agent-1234abcd" and m.find("alice") is task
    with pytest.raises(TaskError):
        m.launch(Echo(), "b", task_id="agent-1234abcd")
    await asyncio.sleep(0.05)
    assert seen == [("agent-1234abcd", TaskStatus.COMPLETED, "t1")]
    start = task.start_time
    m.resume(task, "next", Mode.PLAN)
    await asyncio.sleep(0.05)
    assert agent.calls == [("a", Mode.DEFAULT), ("next", Mode.PLAN)]
    assert task.result == "done:next" and task.start_time == start
    assert len(seen) == 2
