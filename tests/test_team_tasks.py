"""ch15 F21: the shared task list."""

import json

import pytest

from mycoder.team import TaskBoard, TaskBoardError, TaskStatus


@pytest.fixture
def board(tmp_path):
    return TaskBoard(tmp_path / "tasks.json")


async def test_create_and_dependencies(board):
    a = await board.create("设计 API", "细节", "alice")
    b = await board.create("实现", blocked_by=[a.id])
    assert a.id.startswith("task_") and len(a.id) == 11
    a2, ready_a = await board.get(a.id)
    assert a2.blocks == [b.id] and ready_a is True
    b2, ready_b = await board.get(b.id)
    assert b2.blocked_by == [a.id] and ready_b is False and b2.assignee == ""
    await board.update(a.id, status="completed")
    assert (await board.get(b.id))[1] is True
    raw = json.loads(board.path.read_text("utf-8"))
    assert [t["title"] for t in raw["tasks"]] == ["设计 API", "实现"]


async def test_list_filter(board):
    a = await board.create("a")
    await board.create("b")
    await board.update(a.id, status="in_progress", assignee=" bob ")
    items = await board.list(TaskStatus.IN_PROGRESS)
    assert [(t.title, t.assignee, r) for t, r in items] == [("a", "bob", True)]
    assert len(await board.list()) == 2


async def test_update_links_both_ways(board):
    a, b, c = [await board.create(x) for x in "abc"]
    await board.update(a.id, add_blocks=[b.id], add_blocked_by=[c.id])
    ta, _ = await board.get(a.id)
    tb, _ = await board.get(b.id)
    tc, _ = await board.get(c.id)
    assert ta.blocks == [b.id] and ta.blocked_by == [c.id]
    assert tb.blocked_by == [a.id] and tc.blocks == [a.id]
    await board.update(a.id, remove_blocks=[b.id], remove_blocked_by=[c.id])
    ta, _ = await board.get(a.id)
    tb, _ = await board.get(b.id)
    assert ta.blocks == [] and ta.blocked_by == [] and tb.blocked_by == []


@pytest.mark.parametrize("kwargs,msg", [
    ({"status": "done"}, "非法状态"), ({"add_blocks": ["SELF"]}, "不能依赖自己"),
    ({"add_blocked_by": ["task_none"]}, "未知任务"), ({"title": " "}, "不能为空"),
])
async def test_update_errors(board, kwargs, msg):
    a = await board.create("a")
    kwargs = {k: [a.id if x == "SELF" else x for x in v] if isinstance(v, list) else v
              for k, v in kwargs.items()}
    with pytest.raises(TaskBoardError, match=msg):
        await board.update(a.id, **kwargs)


async def test_errors(board):
    with pytest.raises(TaskBoardError, match="未知任务"):
        await board.get("task_x")
    with pytest.raises(TaskBoardError, match="未知任务"):
        await board.create("b", blocked_by=["task_x"])
    with pytest.raises(TaskBoardError, match="不能为空"):
        await board.create("  ")
    board.path.write_text("{bad", encoding="utf-8")
    with pytest.raises(TaskBoardError, match="无法读取"):
        await board.list()
