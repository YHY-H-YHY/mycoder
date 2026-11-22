import asyncio
import io

from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text
from textual._xterm_parser import XTermParser
from textual.app import App

from mycoder.providers.errors import AuthError
from mycoder.tools.base import ToolResult
from mycoder.tui.widgets import (
    PLACEHOLDER,
    AssistantMessage,
    CachedRender,
    ChatMarkdown,
    PromptInput,
    SkipNotice,
    StatusBar,
    TextSegment,
    ToolCallLine,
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
        [body] = msg.text_segments
        assert isinstance(body.content, Text)
        assert body.content.plain == "# 标题\n**粗体** 正文"
        assert "Imagining" not in plain(msg.timer)
        msg.finished(2.0)
        await pilot.pause()
        assert isinstance(body.content, CachedRender)
        assert isinstance(body.content.renderable, Markdown)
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
        [body] = msg.text_segments
        assert isinstance(body.content, CachedRender)
        assert msg.buffer == "半截"
        assert plain(msg.timer) == "(1s)"


# ---- ch03: tool lines (AC15) ----

async def test_tool_turn_layout_in_time_order():
    msg = AssistantMessage(clock=FakeClock())
    async with Harness(msg).run_test() as pilot:
        msg.started()
        msg.text("我先看看。")
        msg.tool_started("c1", "Read", "README.md")
        await pilot.pause()
        first = msg.text_segments[0]
        assert first.closed and isinstance(first.content, CachedRender)
        [line] = msg.tool_lines
        assert line.plain == "● Read(README.md)\n  ⎿ 运行中…"
        assert "Imagining" not in plain(msg.timer)

        msg.tool_finished("c1", ToolResult("...", summary="读取 12 行"))
        msg.text("代号是青鸟。")
        msg.finished(3.0)
        await pilot.pause()
        assert line.plain == "● Read(README.md)\n  ⎿ 读取 12 行"
        kinds = [type(w).__name__ for w in msg.children]
        assert kinds == ["TextSegment", "ToolCallLine", "TextSegment", "TurnTimer", "Static"]
        assert msg.buffer == "我先看看。\n\n代号是青鸟。"
        assert msg.rendered_markdown
        assert "thinking" not in msg.buffer


async def test_tool_line_error_and_preview():
    err = ToolCallLine("1", "Edit", "notes.txt")
    ok = ToolCallLine("2", "Bash", "git status")
    async with Harness(err, ok).run_test() as pilot:
        err.finish(ToolResult.error("old_string 匹配到 2 处，不唯一\n请加上下文"))
        ok.finish(ToolResult("...", summary="退出码 0", preview=("On branch main", "clean")))
        await pilot.pause()
        assert err.plain == "● Edit(notes.txt)\n  ⎿ old_string 匹配到 2 处，不唯一 请加上下文"
        spans = [s for s in err.content.spans if "red" in str(s.style)]
        assert spans, "error summary should be red"
        assert ok.plain == "● Bash(git status)\n  ⎿ 退出码 0\n    On branch main\n    clean"


async def test_tool_line_does_not_wrap_on_narrow_screen():
    line = ToolCallLine("1", "Read", "src/" + "very_long_directory_name/" * 3 + "file.py")
    async with Harness(line).run_test(size=(30, 10)) as pilot:
        line.finish(ToolResult("x", summary="读取 2000 行（已截断）" * 3))
        await pilot.pause()
        assert line.size.height == 2


async def test_skip_notice():
    msg = AssistantMessage(clock=FakeClock())
    async with Harness(msg).run_test() as pilot:
        msg.started()
        msg.tools_skipped(["Write(a.txt)", "Bash(ls)"])
        msg.finished(1.0)
        await pilot.pause()
        [notice] = msg.query(SkipNotice)
        assert plain(notice) == "⚠ 单轮工具调用已达上限，以下工具未执行：Write(a.txt), Bash(ls)"


async def test_empty_text_segment_not_created_without_text():
    msg = AssistantMessage(clock=FakeClock())
    async with Harness(msg).run_test() as pilot:
        msg.started()
        msg.tool_started("1", "Glob", "**/*.py")
        msg.tool_finished("1", ToolResult("无匹配", summary="无匹配"))
        msg.finished(1.0)
        await pilot.pause()
        assert msg.query(TextSegment).nodes == []
        assert msg.buffer == ""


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


async def test_undo_after_multiline_paste_does_not_crash():
    from textual import events

    box = PromptInput()
    app = Harness(box)
    async with app.run_test() as pilot:
        box.focus()
        box.post_message(events.Paste("C:\\Users> uv tool install .\n" + "x" * 40 + "\n" * 12))
        await pilot.pause()
        for _ in range(3):
            await pilot.press("ctrl+z")
            await pilot.pause()
        await pilot.press("ctrl+y")
        await pilot.pause()
        assert app.is_running
        box.text = ""
        await pilot.press("o", "k", "enter")
        await pilot.pause()
        assert app.submitted == ["ok"]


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
