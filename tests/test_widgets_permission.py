"""ch06 T10: status bar mode badge and the approval prompt widget."""

import asyncio

import pytest
from rich.text import Text
from textual.app import App

from mycoder.agent import ApprovalRequested, StopReason, TurnEnded
from mycoder.permission import Choice, Mode
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, StatusBar

ALL = (Choice.ALLOW_ONCE, Choice.ALLOW_SESSION, Choice.ALLOW_ALWAYS, Choice.DENY)


class Harness(App):
    def __init__(self, *widgets):
        super().__init__()
        self._widgets = widgets
        self.resolved: list[ApprovalPrompt] = []

    def compose(self):
        yield from self._widgets

    def on_approval_prompt_resolved(self, message: ApprovalPrompt.Resolved) -> None:
        self.resolved.append(message.prompt)


def plain(widget) -> str:
    content = widget.content
    return content.plain if isinstance(content, Text) else str(content)


def request(choices=ALL, detail="echo hi", reason="default 模式下命令执行需要确认"):
    future = asyncio.get_running_loop().create_future()
    return ApprovalRequested("c1", "Bash", detail, reason, choices, future)


@pytest.mark.parametrize("mode,label", [
    (Mode.DEFAULT, "DEFAULT"), (Mode.ACCEPT_EDITS, "ACCEPT EDITS"),
    (Mode.PLAN, "PLAN"), (Mode.BYPASS, "BYPASS"),
])
async def test_status_bar_mode_badge(mode, label):
    bar = StatusBar()
    async with Harness(bar).run_test() as pilot:
        bar.set_model("deepseek-chat")
        bar.set_mode(mode)
        await pilot.pause()
        text = plain(bar.query_one("#status-mode"))
        assert text.startswith(f" {label} ")
        assert "Shift+Tab 切换" in text
        assert not bar.query("#status-provider")
        assert plain(bar.query_one("#status-model")) == "deepseek-chat"


async def test_prompt_renders_and_defaults_to_first():
    prompt = ApprovalPrompt(request())
    async with Harness(prompt).run_test():
        text = prompt.plain
        assert "⚠ 需要确认：Bash" in text
        assert "echo hi" in text and "需要确认" in text
        assert "❯ 1. 允许本次" in text
        for i, c in enumerate(ALL, 1):
            assert f"{i}. {c.value}" in text
        assert "数字键直选" in text
        assert prompt.cursor == 0 and prompt.pending


async def test_down_enter_picks_session():
    req = request()
    prompt = ApprovalPrompt(req)
    app = Harness(prompt)
    async with app.run_test() as pilot:
        prompt.focus()
        await pilot.press("down")
        assert "❯ 2. 本会话允许" in prompt.plain
        await pilot.press("enter")
        await pilot.pause()
        assert req.future.result() is Choice.ALLOW_SESSION
        assert prompt.plain == "✓ 本会话允许：Bash"
        assert app.resolved == [prompt]
        assert not prompt.can_focus


async def test_up_wraps_and_digit_denies():
    req = request()
    prompt = ApprovalPrompt(req)
    async with Harness(prompt).run_test() as pilot:
        prompt.focus()
        await pilot.press("up")
        assert prompt.cursor == 3
        await pilot.press("4")
        await pilot.pause()
        assert req.future.result() is Choice.DENY
        assert prompt.plain == "✗ 拒绝本次：Bash"
        await pilot.press("1")  # already answered: ignored
        assert prompt.resolved is Choice.DENY


async def test_two_choice_prompt_ignores_three():
    req = request(choices=(Choice.ALLOW_ONCE, Choice.DENY), reason="命中 ask 规则 Bash(git push*)")
    prompt = ApprovalPrompt(req)
    async with Harness(prompt).run_test() as pilot:
        prompt.focus()
        assert "3." not in prompt.plain
        await pilot.press("3")
        await pilot.pause()
        assert not req.future.done() and prompt.pending
        await pilot.press("2")
        await pilot.pause()
        assert req.future.result() is Choice.DENY


async def test_cancel_marks_prompt():
    req = request()
    prompt = ApprovalPrompt(req)
    async with Harness(prompt).run_test():
        prompt.cancel()
        assert prompt.plain == "已取消：Bash"
        assert not prompt.pending
        prompt.choose(Choice.ALLOW_ONCE)  # too late
        assert not req.future.done()


async def test_message_mounts_prompt_and_cancels_on_end():
    view = AssistantMessage()
    async with Harness(view).run_test() as pilot:
        view.started()
        req = request()
        view.apply(req)
        await pilot.pause()
        [prompt] = view.approvals
        assert list(view.children).index(prompt) < list(view.children).index(view.timer)
        assert pilot.app.focused is prompt
        view.apply(TurnEnded(StopReason.CANCELLED, 1.0))
        await pilot.pause()
        assert prompt.cancelled and "已取消" in prompt.plain
