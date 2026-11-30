"""ch14 F24-F29: /worktree parsing and output (fake control, no git)."""

from pathlib import Path

import pytest

from mycoder.command import build_registry, dispatch
from mycoder.command.ui import WorktreeSummary
from mycoder.command.worktree import UNAVAILABLE, USAGE
from mycoder.worktree import SlugError, WorktreeError, WorktreeHasChangesError, validate_slug
from tests.test_command_builtins import FakeUI

ROOT = Path("/repo/.mycoder/worktrees")


class FakeControl:
    def __init__(self):
        self.calls = []
        self.items = []
        self.fail: Exception | None = None

    def _maybe_fail(self):
        if self.fail is not None:
            raise self.fail

    async def create(self, name):
        self.calls.append(("create", name))
        validate_slug(name)
        self._maybe_fail()
        return ROOT / name, f"worktree-{name}"

    def list(self):
        return self.items

    async def enter(self, name):
        self.calls.append(("enter", name))
        self._maybe_fail()
        return ROOT / name

    async def exit(self, remove, discard):
        self.calls.append(("exit", remove, discard))
        self._maybe_fail()
        return "alice", remove

    async def remove(self, name, discard):
        self.calls.append(("remove", name, discard))
        self._maybe_fail()

    def current(self):
        return None


class UIWithWorktrees(FakeUI):
    def __init__(self, tmp_path, control):
        super().__init__(tmp_path)
        self.control = control
        self.pending = []

    def worktrees(self):
        return self.control

    def run_async(self, coro):
        self.pending.append(coro)


@pytest.fixture
def control():
    return FakeControl()


@pytest.fixture
def ui(tmp_path, control):
    return UIWithWorktrees(tmp_path, control)


async def run(ui, text):
    reg = build_registry()
    assert dispatch(reg, ui, text) is True
    while getattr(ui, "pending", None):
        await ui.pending.pop(0)
    return ui.notices[-1] if ui.notices else None


async def test_create(ui, control):
    out = await run(ui, "/worktree create alice")
    assert control.calls == [("create", "alice")]
    assert "已创建 Worktree alice" in out and "worktree-alice" in out


@pytest.mark.parametrize("name", ["../etc", "..", "a//b"])
async def test_create_bad_name(ui, control, name):
    out = await run(ui, f"/worktree create {name}")
    assert out.startswith("⚠ 名字不合法") or out.startswith("⚠ 名字")


async def test_list(ui, control):
    assert await run(ui, "/worktree list") == "还没有 Worktree（用 /worktree create <名字> 创建）"
    control.items = [WorktreeSummary("alice", ROOT / "alice", "worktree-alice", True, True),
                     WorktreeSummary("agent-a1234567", ROOT / "agent-a1234567",
                                     "worktree-agent-a1234567", False, False)]
    out = await run(ui, "/worktree list")
    lines = out.splitlines()
    assert lines[1].startswith("* alice") and lines[1].endswith("[手动]")
    assert lines[2].startswith("  agent-a1234567") and "[手动]" not in lines[2]


async def test_enter_exit_remove(ui, control):
    assert "已进入 Worktree alice" in await run(ui, "/worktree enter alice")
    assert await run(ui, "/worktree exit") == "已退出 Worktree alice（保留）"
    assert await run(ui, "/worktree exit --remove --discard") == "已退出 Worktree alice，并已删除"
    assert await run(ui, "/worktree remove bob --discard") == "已删除 Worktree bob"
    assert control.calls == [("enter", "alice"), ("exit", False, False),
                             ("exit", True, True), ("remove", "bob", True)]


async def test_errors_shown(ui, control):
    control.fail = WorktreeHasChangesError("有未提交的修改（确认放弃请加 --discard）")
    assert "--discard" in await run(ui, "/worktree exit --remove")
    control.fail = WorktreeError("当前不在任何 Worktree 中")
    assert await run(ui, "/worktree exit") == "⚠ 当前不在任何 Worktree 中"


@pytest.mark.parametrize("args", ["", "create", "create a b", "enter", "exit --force",
                                  "remove", "remove --discard", "remove a --remove", "bogus",
                                  "list extra"])
async def test_usage(ui, control, args):
    assert await run(ui, f"/worktree {args}") == USAGE
    assert control.calls == []


async def test_unavailable(tmp_path):
    ui = FakeUI(tmp_path)
    assert await run(ui, "/worktree list") == UNAVAILABLE


def test_slug_error_is_value_error():
    assert issubclass(SlugError, ValueError)
