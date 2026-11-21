"""Widgets of the mycoder full-screen interface."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from rich.markdown import Markdown
from rich.text import Text
from textual import events
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.timer import Timer
from textual.widgets import Static, TextArea

from mycoder.providers.errors import ProviderError
from mycoder.tui.banner import banner_text

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
READY_TEXT = "就绪 · Enter 发送，Alt+Enter 换行，/exit 或 Ctrl+C 退出"
PLACEHOLDER = "Send a message..."


def format_timer(elapsed: float, got_text: bool, final: bool, frame: int) -> str:
    seconds = int(max(0.0, elapsed))
    if final:
        return f"({seconds}s)"
    spinner = SPINNER[frame % len(SPINNER)]
    if not got_text:
        return f"{spinner} Imagining… ({seconds}s)"
    return f"{spinner} ({seconds}s)"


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
        self.update(Text(format_timer(elapsed, self._got_text, False, self._frame)))


class AssistantMessage(Vertical):
    """One assistant reply; implements conversation.TurnView."""

    def __init__(self, on_change: Callable[[], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, **kwargs) -> None:
        super().__init__(**kwargs)
        self._buffer = ""
        self._markdown = False
        self._on_change = on_change or (lambda: None)
        self.body = Static(Text(""), classes="body")
        self.timer = TurnTimer(clock=clock)
        self.error = Static(Text(""), classes="error")

    def compose(self):
        yield self.body
        yield self.timer
        yield self.error

    @property
    def buffer(self) -> str:
        return self._buffer

    @property
    def rendered_markdown(self) -> bool:
        return self._markdown

    # -- TurnView --

    def started(self) -> None:
        self.timer.begin()

    def text(self, delta: str) -> None:
        self._buffer += delta
        self.body.update(Text(self._buffer))
        self.timer.mark_text()
        self._on_change()

    def finished(self, elapsed: float) -> None:
        if self._buffer.strip():
            self.body.update(Markdown(self._buffer))
        self._markdown = True
        self.timer.stop(elapsed)
        self._on_change()

    def failed(self, error: ProviderError, elapsed: float) -> None:
        self.timer.stop(elapsed)
        message = Text()
        message.append(f"✗ {error.title}：{error.detail}", style="bold red")
        if error.hint:
            message.append("\n")
            message.append(error.hint, style="dim")
        self.error.update(message)
        self.error.add_class("visible")
        self._on_change()


class PromptInput(TextArea):
    """Multi-line input: Enter submits, Alt+Enter inserts a newline."""

    class Submitted(Message):
        def __init__(self, text: str) -> None:
            super().__init__()
            self.text = text

    def __init__(self, **kwargs) -> None:
        super().__init__(
            placeholder=PLACEHOLDER,
            show_line_numbers=False,
            soft_wrap=True,
            highlight_cursor_line=False,
            **kwargs,
        )

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            text = self.text
            if text.strip():
                self.post_message(self.Submitted(text))
                self.clear()
            return
        if event.key == "alt+enter":
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        await super()._on_key(event)


class StatusBar(Horizontal):
    def compose(self):
        yield Static(Text("选择供应商…"), id="status-provider")
        yield Static(Text(""), id="status-model")

    def set_provider(self, name: str, model: str) -> None:
        self.query_one("#status-provider", Static).update(Text(name))
        self.query_one("#status-model", Static).update(Text(model))
