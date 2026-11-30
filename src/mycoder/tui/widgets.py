"""Widgets of the mycoder full-screen interface."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

from rich.console import Console, ConsoleOptions, RenderableType, RenderResult
from rich.markdown import CodeBlock, Markdown
from rich.measure import Measurement
from rich.padding import Padding
from rich.segment import Segment
from rich.style import Style
from rich.syntax import Syntax
from rich.text import Text
from textual import events
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.timer import Timer
from textual.widgets import Static, TextArea

from mycoder.agent.events import (
    AgentEvent,
    ApprovalRequested,
    CompactFailed,
    CompactFinished,
    CompactSkipped,
    CompactStarted,
    IterationStarted,
    StopReason,
    TextChunk,
    ToolFinished,
    ToolStarted,
    TurnEnded,
    TurnFailed,
)
from mycoder.agent.loop import MAX_ITERATIONS
from mycoder.context.compact import Trigger
from mycoder.context.limits import MAX_AUTO_FAILURES
from mycoder.permission import Choice, Mode
from mycoder.providers.errors import ProviderError
from mycoder.tools.base import ToolResult
from mycoder.tools.text import one_line
from mycoder.tui.banner import banner_text

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
READY_TEXT = ("就绪 · Enter 发送，Ctrl+J 换行，Esc 取消，Shift+Tab 切换模式，"
              "输入 /help 查看命令，Ctrl+C 退出")
APPROVAL_HINT = "↑↓ 选择 · Enter 确认 · 数字键直选 · Esc 取消本次任务"
PLACEHOLDER = "Send a message..."


def format_timer(elapsed: float, got_text: bool, final: bool, frame: int,
                 iteration: int = 1) -> str:
    seconds = int(max(0.0, elapsed))
    if final:
        return f"({seconds}s)"
    spinner = SPINNER[frame % len(SPINNER)]
    progress = f"{seconds}s · 第 {iteration} 轮" if iteration >= 2 else f"{seconds}s"
    if not got_text:
        return f"{spinner} Imagining… ({progress})"
    return f"{spinner} ({progress})"


def format_tokens(n: int) -> str:
    """999 -> '999', 1000 -> '1k', 1234 -> '1.2k', 2_500_000 -> '2.5M'."""
    if n < 1000:
        return str(n)
    value, unit = (n / 1000, "k") if n < 1_000_000 else (n / 1_000_000, "M")
    text = f"{value:.1f}".removesuffix(".0")
    return f"{text}{unit}"


@lru_cache(maxsize=256)
def _highlight(code: str, lexer_name: str, theme: str) -> tuple[Text, Style]:
    """Pygments highlighting is width-independent, so do it once per code block."""
    syntax = Syntax(code, lexer_name, theme=theme, word_wrap=True, padding=1)
    return syntax.highlight(code), syntax._get_base_style()


class FastCodeBlock(CodeBlock):
    """Same look as Rich's CodeBlock, but re-uses the cached highlighting on re-render."""

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        text, base_style = _highlight(str(self.text).rstrip(), self.lexer_name, self.theme)
        text = text.copy()
        text.rstrip()  # highlight() ends with a newline; Syntax drops it, so do we
        yield Padding(text, 1, style=base_style, expand=True)


class ChatMarkdown(Markdown):
    elements = {**Markdown.elements, "fence": FastCodeBlock, "code_block": FastCodeBlock}


class CachedRender:
    """Wraps a Rich renderable and caches its rendered lines per layout width.

    Textual re-renders every visible renderable on each layout pass (resize, scroll, hover).
    Rich Markdown re-parses and re-highlights code blocks with Pygments on every render, so
    without this cache dragging the window re-renders the whole history many times a second.
    """

    MAX_ENTRIES = 8

    def __init__(self, renderable: RenderableType) -> None:
        self.renderable = renderable
        self._cache: dict[tuple, list[list[Segment]]] = {}

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        key = (options.max_width, options.justify, options.overflow, options.no_wrap)
        lines = self._cache.get(key)
        if lines is None:
            lines = console.render_lines(self.renderable, options.update(height=None), pad=False)
            if len(self._cache) >= self.MAX_ENTRIES:
                self._cache.clear()
            self._cache[key] = lines
        new_line = Segment.line()
        for line in lines:
            yield from line
            yield new_line

    def __rich_measure__(self, console: Console, options: ConsoleOptions) -> Measurement:
        return Measurement.get(console, options, self.renderable)


class Banner(Static):
    def __init__(self, version: str, cwd: Path, **kwargs) -> None:
        super().__init__(banner_text(version, cwd), **kwargs)


class ReadyLine(Static):
    def __init__(self, **kwargs) -> None:
        super().__init__(Text(READY_TEXT), **kwargs)


class UserMessage(Static):
    def __init__(self, text: str, **kwargs) -> None:
        content = Text()
        content.append("❯ ", style="bold cyan")
        content.append(text)
        super().__init__(content, **kwargs)
        self.text = text


class TurnTimer(Static):
    def __init__(self, clock: Callable[[], float] = time.monotonic, **kwargs) -> None:
        super().__init__(Text(""), **kwargs)
        self._clock = clock
        self._start: float | None = None
        self._got_text = False
        self._final: float | None = None
        self._frame = 0
        self._iteration = 1
        self._interval: Timer | None = None

    @property
    def is_running(self) -> bool:
        return self._start is not None and self._final is None

    def begin(self) -> None:
        self._start = self._clock()
        self._render_now()
        self._interval = self.set_interval(0.1, self._tick)

    def mark_text(self) -> None:
        self._got_text = True
        self._render_now()

    def set_iteration(self, n: int) -> None:
        self._iteration = n
        self._render_now()

    def stop(self, elapsed: float) -> None:
        self._final = elapsed
        if self._interval is not None:
            self._interval.stop()
            self._interval = None
        self.update(Text(format_timer(elapsed, self._got_text, True, 0)))

    def _tick(self) -> None:
        self._frame += 1
        self._render_now()

    def _render_now(self) -> None:
        if self._final is not None or self._start is None:
            return
        elapsed = self._clock() - self._start
        self.update(Text(format_timer(elapsed, self._got_text, False, self._frame,
                                      self._iteration)))


class TextSegment(Static):
    """A run of assistant text: plain while streaming, Markdown once closed."""

    def __init__(self, **kwargs) -> None:
        super().__init__(Text(""), **kwargs)
        self.buffer = ""
        self.closed = False

    def append(self, delta: str) -> None:
        self.buffer += delta
        self.update(Text(self.buffer))

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.buffer.strip():
            self.update(CachedRender(ChatMarkdown(self.buffer)))


TOOL_RUNNING = "运行中…"


class ToolCallLine(Static):
    """`● Read(README.md)` plus one result line (and an optional short preview)."""

    # Textual ignores Rich's no_wrap; every line is cut with an ellipsis instead of wrapping.
    DEFAULT_CSS = """
    ToolCallLine {
        height: auto;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    """

    def __init__(self, call_id: str, display_name: str, key_arg: str, **kwargs) -> None:
        self.call_id = call_id
        self.label = f"{display_name}({key_arg})"
        self.result: ToolResult | None = None
        super().__init__(self._build(), **kwargs)

    @property
    def plain(self) -> str:
        return self._build().plain

    def finish(self, result: ToolResult) -> None:
        self.result = result
        self.update(self._build())

    def _build(self) -> Text:
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append("● ", style="bold cyan")
        text.append(self.label, style="bold")
        text.append("\n  ⎿ ", style="dim")
        result = self.result
        if result is None:
            text.append(TOOL_RUNNING, style="dim")
            return text
        summary = result.summary or result.content.strip().split("\n", 1)[0]
        text.append(one_line(summary, 200), style="red" if result.is_error else "dim")
        for line in result.preview:
            text.append(f"\n    {line}", style="dim")
        return text


STOP_TEXT = {
    StopReason.MAX_ITERATIONS: f"⚠ 已达迭代上限（{MAX_ITERATIONS} 次），自动停止；可发消息让它继续",
    StopReason.CANCELLED: "⚠ 已取消",
    StopReason.UNKNOWN_TOOLS: "⚠ 模型连续请求不存在的工具，已停止",
}


class StopNotice(Static):
    """Why a turn stopped early (shown above the timer)."""

    def __init__(self, reason: StopReason, **kwargs) -> None:
        self.reason = reason
        super().__init__(Text(STOP_TEXT[reason], style="yellow"), **kwargs)


class ModeNotice(Static):
    """A one-line system note in the chat, e.g. after /plan or /do."""

    def __init__(self, text: str, **kwargs) -> None:
        super().__init__(Text(text), **kwargs)


COMPACTING = "正在压缩上下文..."
COMPACTING_EMERGENCY = "上下文撞墙，自动压缩中..."
COMPACTED = "已压缩，token 从 {before} 降至 {after}"
COMPACT_FAILED = "压缩失败：{reason}"
AUTO_DISABLED = (f"自动压缩已连续失败 {MAX_AUTO_FAILURES} 次，本会话停用自动压缩，"
                 "可手动 /compact")


class ContextNotice(Static):
    """A context-management note inside a turn (ch08 F10)."""

    def __init__(self, text: str, style: str = "dim", **kwargs) -> None:
        self.text = text
        super().__init__(Text(text, style=style), **kwargs)


def context_notices(event: AgentEvent) -> list[tuple[str, str]]:
    """(text, style) lines for a compaction event; empty for other events."""
    if isinstance(event, CompactStarted):
        text = COMPACTING_EMERGENCY if event.trigger is Trigger.EMERGENCY else COMPACTING
        return [(text, "dim")]
    if isinstance(event, CompactFinished):
        return [(COMPACTED.format(before=event.before, after=event.after), "green")]
    if isinstance(event, CompactFailed):
        lines = [(COMPACT_FAILED.format(reason=event.reason), "yellow")]
        if event.disabled:
            lines.append((AUTO_DISABLED, "yellow"))
        return lines
    if isinstance(event, CompactSkipped):
        return [(event.reason, "dim")]
    return []


class ApprovalPrompt(Static, can_focus=True):
    """Asks the user whether a tool call may run; answers the event's future."""

    class Resolved(Message):
        def __init__(self, prompt: ApprovalPrompt) -> None:
            super().__init__()
            self.prompt = prompt

    def __init__(self, request: ApprovalRequested, **kwargs) -> None:
        self.request = request
        self.cursor = 0
        self.resolved: Choice | None = None
        self.cancelled = False
        super().__init__(self._render_text(), **kwargs)

    @property
    def pending(self) -> bool:
        return self.resolved is None and not self.cancelled

    @property
    def plain(self) -> str:
        return self._render_text().plain

    def _render_text(self) -> Text:
        req = self.request
        text = Text()
        if self.resolved is not None:
            ok = self.resolved is not Choice.DENY
            text.append(f"{'✓' if ok else '✗'} {self.resolved.value}：{req.display_name}",
                        style="green" if ok else "red")
            return text
        if self.cancelled:
            text.append(f"已取消：{req.display_name}", style="dim")
            return text
        text.append(f"⚠ 需要确认：{req.display_name}", style="bold yellow")
        if req.detail:
            text.append(f"\n{req.detail}")
        if req.reason:
            text.append(f"\n{req.reason}", style="dim")
        for i, choice in enumerate(req.choices):
            line = f"{i + 1}. {choice.value}"
            if i == self.cursor:
                text.append(f"\n❯ {line}", style="bold cyan")
            else:
                text.append(f"\n  {line}")
        text.append(f"\n{APPROVAL_HINT}", style="dim")
        return text

    def _refresh(self) -> None:
        self.update(self._render_text())

    def on_key(self, event: events.Key) -> None:
        if not self.pending:
            return
        n = len(self.request.choices)
        key = event.key
        if key == "up":
            self.cursor = (self.cursor - 1) % n
            self._refresh()
        elif key == "down":
            self.cursor = (self.cursor + 1) % n
            self._refresh()
        elif key == "enter":
            self.choose(self.request.choices[self.cursor])
        elif key.isdigit() and 1 <= int(key) <= n:
            self.choose(self.request.choices[int(key) - 1])
        elif key in ("tab", "shift+tab"):
            pass  # keep focus here until the user answers
        else:
            return
        event.stop()
        event.prevent_default()

    def choose(self, choice: Choice) -> None:
        if not self.pending:
            return
        future: asyncio.Future = self.request.future
        if not future.done():
            future.set_result(choice)
        self.resolved = choice
        self.can_focus = False
        self._refresh()
        self.post_message(self.Resolved(self))

    def cancel(self) -> None:
        if not self.pending:
            return
        self.cancelled = True
        self.can_focus = False
        self._refresh()


class AssistantMessage(Vertical):
    """One assistant turn, rendered from agent events via ``apply``.

    Children appear in time order: text segments, tool lines and the stop notice, with the
    timer and the error block always at the bottom. Tool lines are mounted when a tool
    starts, so they keep call order even when a concurrent batch finishes out of order.
    """

    def __init__(self, on_change: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, **kwargs) -> None:
        super().__init__(**kwargs)
        self._markdown = False
        self._on_change = on_change or (lambda: None)
        self._open: TextSegment | None = None
        self._texts: list[TextSegment] = []
        self._tools: dict[str, ToolCallLine] = {}
        self._approvals: list[ApprovalPrompt] = []
        self._notices: list[ContextNotice] = []
        self._after_block = False
        self.timer = TurnTimer(clock=clock)
        self.error = Static(Text(""), classes="error")

    def compose(self):
        yield self.timer
        yield self.error

    @property
    def buffer(self) -> str:
        return "\n\n".join(s.buffer for s in self._texts)

    @property
    def rendered_markdown(self) -> bool:
        return self._markdown

    @property
    def tool_lines(self) -> list[ToolCallLine]:
        return list(self._tools.values())

    @property
    def text_segments(self) -> list[TextSegment]:
        return list(self._texts)

    @property
    def approvals(self) -> list[ApprovalPrompt]:
        return list(self._approvals)

    @property
    def context_notices(self) -> list[ContextNotice]:
        return list(self._notices)

    def _add(self, widget: Static) -> None:
        self.mount(widget, before=self.timer)

    def _close_text(self) -> None:
        if self._open is not None:
            self._open.close()
            self._open = None

    def apply(self, event: AgentEvent) -> None:
        if isinstance(event, TextChunk):
            self.text(event.text)
        elif isinstance(event, IterationStarted):
            self.timer.set_iteration(event.n)
        elif isinstance(event, ApprovalRequested):
            self.approval(event)
        elif isinstance(event, ToolStarted):
            self.tool_started(event.call_id, event.display_name, event.key_arg)
        elif isinstance(event, ToolFinished):
            self.tool_finished(event.call_id, event.result)
        elif isinstance(event, TurnFailed):
            self._show_error(event.error)
        elif isinstance(event, TurnEnded):
            self.ended(event.reason, event.elapsed)
        else:
            for text, style in context_notices(event):
                self.notice(text, style)
        # UsageReport goes to the status bar, not here.

    def notice(self, text: str, style: str = "dim") -> None:
        self._close_text()
        widget = ContextNotice(text, style)
        self._notices.append(widget)
        self._add(widget)
        self._after_block = True
        self.timer.mark_text()
        self._on_change()

    def started(self) -> None:
        self.timer.begin()

    def text(self, delta: str) -> None:
        if self._open is None:
            self._open = TextSegment(classes="segment after-block" if self._after_block
                                     else "segment")
            self._texts.append(self._open)
            self._add(self._open)
        self._open.append(delta)
        self.timer.mark_text()
        self._on_change()

    def tool_started(self, call_id: str, display_name: str, key_arg: str) -> None:
        self._close_text()
        line = ToolCallLine(call_id, display_name, key_arg)
        self._tools[call_id] = line
        self._add(line)
        self._after_block = True
        self.timer.mark_text()
        self._on_change()

    def approval(self, request: ApprovalRequested) -> ApprovalPrompt:
        self._close_text()
        prompt = ApprovalPrompt(request)
        self._approvals.append(prompt)
        self._add(prompt)
        self._after_block = True
        self.timer.mark_text()
        prompt.focus()
        self._on_change()
        return prompt

    def tool_finished(self, call_id: str, result: ToolResult) -> None:
        line = self._tools.get(call_id)
        if line is not None:
            line.finish(result)
        self._on_change()

    def ended(self, reason: StopReason, elapsed: float) -> None:
        self._close_text()
        for prompt in self._approvals:
            prompt.cancel()
        self._markdown = True
        if reason in STOP_TEXT:
            self._add(StopNotice(reason))
        self.timer.stop(elapsed)
        self._on_change()

    def _show_error(self, error: ProviderError) -> None:
        self._close_text()
        message = Text()
        message.append(f"✗ {error.title}：{error.detail}", style="bold red")
        if error.hint:
            message.append("\n")
            message.append(error.hint, style="dim")
        self.error.update(message)
        self.error.add_class("visible")
        self._on_change()


class HistoryAssistant(Vertical):
    """A finished assistant reply redrawn from a resumed session (ch09 F22): its text
    segments (Markdown) and tool lines with a one-line result, no timer."""

    def __init__(self, parts: list[tuple], **kwargs) -> None:
        """``parts``: ("text", markdown) or ("tool", display_name, key_arg, ToolResult)."""
        super().__init__(**kwargs)
        self.parts = parts

    def compose(self):
        after_block = False
        for i, part in enumerate(self.parts):
            if part[0] == "text":
                segment = TextSegment(classes="segment after-block" if after_block
                                      else "segment")
                segment.buffer = part[1]
                segment.closed = True
                segment.update(CachedRender(ChatMarkdown(part[1])))
                yield segment
            else:
                line = ToolCallLine(f"history-{i}", part[1], part[2])
                line.finish(part[3])
                yield line
                after_block = True


class PromptInput(TextArea):
    """Multi-line input: Enter submits, Ctrl+J inserts a newline."""

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self, **kwargs) -> None:
        self.completion: Any = None  # CompletionMenu (ch10), set by the app
        super().__init__(
            placeholder=PLACEHOLDER,
            show_line_numbers=False,
            soft_wrap=True,
            highlight_cursor_line=False,
            **kwargs,
        )

    # Textual bug: with soft_wrap on, undoing a multi-line edit (e.g. a paste) can compute
    # the cursor offset against the stale wrapped document and raise ValueError, which
    # crashes the whole app. The document itself is already updated at that point, so we
    # only need to rebuild the wrap data and put the cursor somewhere valid.

    def undo(self) -> None:
        try:
            super().undo()
        except ValueError:
            self._recover_after_history_error()

    def redo(self) -> None:
        try:
            super().redo()
        except ValueError:
            self._recover_after_history_error()

    def _recover_after_history_error(self) -> None:
        self.history.clear()
        self._rewrap_and_refresh_virtual_size()
        self.move_cursor(self.document.end)

    def _menu_key(self, event: events.Key) -> bool:
        """Keys for the active completion menu (ch10 F24, F26); True when consumed."""
        menu = self.completion
        if menu is None or not menu.active:
            return False
        key = event.key
        selected = menu.selected
        if key in ("up", "down"):
            menu.move(-1 if key == "up" else 1)
        elif key == "tab":
            if selected is not None:
                self.text = f"/{selected.name} "
                self.move_cursor(self.document.end)
        elif key == "escape":
            menu.dismiss(self.text)
        elif key == "enter" and selected is not None:
            self.post_message(self.Submitted(f"/{selected.name}"))
            self.clear()
        else:
            return False
        event.stop()
        event.prevent_default()
        return True

    async def _on_key(self, event: events.Key) -> None:
        if self._menu_key(event):
            return
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            text = self.text
            if text.strip():
                self.post_message(self.Submitted(text))
                self.clear()
            return
        if event.key == "ctrl+j":
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        await super()._on_key(event)


MODE_STYLES = {
    Mode.DEFAULT: "bold black on cyan",
    Mode.ACCEPT_EDITS: "bold black on green",
    Mode.PLAN: "bold black on yellow",
    Mode.BYPASS: "bold white on red",
}


class StatusBar(Horizontal):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.input_tokens = 0
        self.output_tokens = 0
        self.badge_text = ""  # ch15: e.g. [COORDINATOR], shown after the mode
        self._shown_mode: Mode | None = None

    def compose(self):
        yield Static(Text(""), id="status-mode")
        yield Static(Text(""), id="status-usage")
        yield Static(Text(""), id="status-model")

    def set_model(self, model: str) -> None:
        self.query_one("#status-model", Static).update(Text(model))

    def set_badge(self, text: str) -> None:
        self.badge_text = text
        if self._shown_mode is not None:
            self.set_mode(self._shown_mode)

    def set_mode(self, mode: Mode) -> None:
        self._shown_mode = mode
        badge = Text(f" {mode.label} ", style=MODE_STYLES[mode])
        if self.badge_text:
            badge.append(f" {self.badge_text}", style="bold yellow")
        badge.append("  Shift+Tab 切换", style="dim")
        self.query_one("#status-mode", Static).update(badge)

    def reset_usage(self) -> None:
        """/clear (ch10 F19): a new session starts from zero."""
        self.input_tokens = self.output_tokens = 0
        self.query_one("#status-usage", Static).update(Text(""))

    def add_usage(self, input_tokens: int, output_tokens: int) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        text = f"↑{format_tokens(self.input_tokens)} ↓{format_tokens(self.output_tokens)}  "
        self.query_one("#status-usage", Static).update(Text(text))
