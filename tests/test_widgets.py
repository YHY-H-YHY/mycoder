import asyncio
import io

from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text
from textual._xterm_parser import XTermParser
from textual.app import App

from mycoder.providers.errors import AuthError
from mycoder.tui.widgets import (
    PLACEHOLDER,
    AssistantMessage,
    CachedRender,
    ChatMarkdown,
    PromptInput,
    StatusBar,
    TurnTimer,
    UserMessage,
    format_timer,
)
from tests.conftest import FakeClock


class Harness(App):
    def __init__(self, *widgets):
        super().__init__()
        self._widgets = widgets
        self.submitted: list[str] = []

    def compose(self):
        yield from self._widgets

    def on_prompt_input_submitted(self, message: PromptInput.Submitted) -> None:
        self.submitted.append(message.text)


def plain(widget) -> str:
    content = widget.content
    return content.plain if isinstance(content, Text) else str(content)


# ---- R8: TurnTimer ----

def test_format_timer():
    assert format_timer(5.7, False, False, 0) == "⠋ Imagining… (5s)"
    assert format_timer(7.2, True, False, 1) == "⠙ (7s)"
    assert format_timer(12.2, True, True, 3) == "(12s)"
    assert format_timer(-1, False, False, 0) == "⠋ Imagining… (0s)"


async def test_timer_ticks():
    timer = TurnTimer()
    async with Harness(timer).run_test() as pilot:
        timer.begin()
        await asyncio.sleep(0.3)
        await pilot.pause()
        assert "Imagining…" in plain(timer)
        assert timer.is_running
        timer.mark_text()
        assert "Imagining" not in plain(timer)
        timer.stop(3.4)
        assert plain(timer) == "(3s)"
        assert not timer.is_running


# ---- R9: AssistantMessage / UserMessage ----

async def test_assistant_stream_then_markdown():
    changes = []
    msg = AssistantMessage(on_change=lambda: changes.append(1), clock=FakeClock())
    async with Harness(msg).run_test() as pilot:
        msg.started()
        for part in ["# 标题\n", "**粗体** ", "正文"]:
            msg.text(part)
        await pilot.pause()
        assert isinstance(msg.body.content, Text)
        assert msg.body.content.plain == "# 标题\n**粗体** 正文"
        assert "Imagining" not in plain(msg.timer)
        msg.finished(2.0)
        await pilot.pause()
        assert isinstance(msg.body.content, CachedRender)
        assert isinstance(msg.body.content.renderable, Markdown)
        assert msg.rendered_markdown
        assert plain(msg.timer) == "(2s)"
        assert len(changes) == 4


SAMPLE_MD = (
    "# 标题\n\n- 列表项\n\n"
    "```python\ndef f():\n\treturn 1  # tab\nx = '" + "a" * 120 + "'\n```\n\n"
    "```\nplain block\n```\n\n    indented code\n\n```nosuchlang\nfoo\n```\n"
)


def _render(renderable, width: int, styles: bool = False) -> str:
    console = Console(
        width=width, record=True, file=io.StringIO(), legacy_windows=False,
        color_system="truecolor" if styles else None, force_terminal=styles,
    )
    console.print(renderable)
    return console.export_text(styles=styles)


def test_chat_markdown_matches_rich_markdown():
    for width in (30, 80):
        for styles in (False, True):
            fast = _render(ChatMarkdown(SAMPLE_MD), width, styles)
            assert fast == _render(Markdown(SAMPLE_MD), width, styles)


def test_cached_render_same_output_and_caches_per_width():
    cached = CachedRender(ChatMarkdown(SAMPLE_MD))
    for width in (40, 80, 40):
        assert _render(cached, width) == _render(ChatMarkdown(SAMPLE_MD), width)
    assert len(cached._cache) == 2


async def test_assistant_failed():
    msg = AssistantMessage(clock=FakeClock())
    async with Harness(msg).run_test() as pilot:
        msg.started()
        msg.text("半截")
        msg.failed(AuthError("HTTP 401：bad key", 401), 1.2)
        await pilot.pause()
        assert msg.error.has_class("visible")
        assert msg.error.display
        text = plain(msg.error)
        assert "认证失败" in text and "bad key" in text
        assert msg.body.content.plain == "半截"
        assert plain(msg.timer) == "(1s)"


async def test_user_message():
    um = UserMessage("第一行\n第二行")
    async with Harness(um).run_test():
        assert plain(um).startswith("❯ ")
        assert "第一行\n第二行" in plain(um)


# ---- R10: PromptInput ----

async def test_enter_submits_and_clears():
    box = PromptInput()
    app = Harness(box)
    async with app.run_test() as pilot:
        box.focus()
        await pilot.press("h", "i", "enter")
        await pilot.pause()
        assert app.submitted == ["hi"]
        assert box.text == ""


async def test_ctrl_j_newlines():
    box = PromptInput()
    app = Harness(box)
    async with app.run_test() as pilot:
        box.focus()
        await pilot.press("a", "ctrl+j", "b", "ctrl+j", "c", "enter")
        await pilot.pause()
        assert app.submitted == ["a\nb\nc"]


async def test_blank_not_submitted():
    box = PromptInput()
    app = Harness(box)
    async with app.run_test() as pilot:
        box.focus()
        await pilot.press("space", "space", "enter")
        await pilot.pause()
        assert app.submitted == []


async def test_placeholder():
    box = PromptInput()
    async with Harness(box).run_test():
        assert str(box.placeholder) == PLACEHOLDER


def parse_keys(data: str) -> list[str]:
    parser = XTermParser()
    events = [*parser.feed(data), *parser.feed("")]
    return [e.key for e in events if hasattr(e, "key")]


def test_parser_distinguishes_ctrl_j_from_enter():
    # Terminals send Enter as CR and Ctrl+J as LF; Textual must keep them apart.
    assert parse_keys("\r") == ["enter"]
    assert parse_keys("\n") == ["ctrl+j"]


# ---- R11: StatusBar ----

async def test_status_bar():
    bar = StatusBar()
    async with Harness(bar).run_test() as pilot:
        bar.set_provider("deepseek", "deepseek-chat")
        await pilot.pause()
        assert plain(bar.query_one("#status-provider")) == "deepseek"
        assert plain(bar.query_one("#status-model")) == "deepseek-chat"
