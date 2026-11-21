"""Terminal rendering of one streaming turn (TurnView implementation)."""

from __future__ import annotations

import time

from rich.console import Console, Group, RenderableType
from rich.live import Live
from rich.markdown import Markdown
from rich.spinner import Spinner
from rich.text import Text

from mycoder.providers.errors import ProviderError


def format_thinking_seconds(seconds: float) -> str:
    return f"✻ 已思考 {max(1, round(seconds))} 秒"


def _split_stable(buf: str) -> tuple[str, str]:
    """Split markdown into (finished blocks, in-progress tail).

    The cut is placed after the last blank line that is not inside a fenced code block,
    so the stable part can be rendered once and never changes.
    """
    in_fence = False
    cut = -1
    offset = 0
    lines = buf.split("\n")
    for i, line in enumerate(lines[:-1]):  # the last line may still be growing
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
        offset += len(line) + 1
        if not in_fence and i > 0 and line.strip() == "":
            cut = offset
    if cut <= 0:
        return "", buf
    stable = buf[:cut]
    if not stable.strip():
        return "", buf[cut:]
    return stable, buf[cut:]


class _LiveBody:
    def __init__(self, view: StreamView) -> None:
        self._view = view

    def __rich__(self) -> RenderableType:
        v = self._view
        if v._text_started:
            return Markdown(v._tail) if v._tail else Text("")
        elapsed = time.monotonic() - v._started_at
        label = f"思考中… {elapsed:.0f} 秒" if v._thinking_mode else "等待回复…"
        parts: list[RenderableType] = [Spinner("dots", text=Text(label, style="dim"))]
        if v._thinking_buf:
            max_lines = max(3, v._console.height - 4)
            lines = v._thinking_buf.splitlines()[-max_lines:]
            parts.append(Text("\n".join(lines), style="dim"))
        return Group(*parts)


class StreamView:
    def __init__(self, console: Console) -> None:
        self._console = console
        self._live: Live | None = None
        self._thinking_mode = False
        self._thinking_buf = ""
        self._text_started = False
        self._tail = ""
        self._started_at = time.monotonic()

    # -- TurnView --

    def start(self, *, thinking: bool) -> None:
        self._thinking_mode = thinking
        self._started_at = time.monotonic()
        self._live = Live(
            _LiveBody(self),
            console=self._console,
            refresh_per_second=10,
            transient=True,
        )
        self._live.start()

    def thinking(self, text: str) -> None:
        self._thinking_buf += text
        self._refresh()

    def thinking_done(self, seconds: float) -> None:
        self._thinking_buf = ""
        self._console.print(Text(format_thinking_seconds(seconds), style="dim"))
        self._refresh()

    def text(self, text: str) -> None:
        self._text_started = True
        self._tail += text
        stable, tail = _split_stable(self._tail)
        if stable:
            self._console.print(Markdown(stable.strip()))
            self._console.print()
            self._tail = tail
        self._refresh()

    def finish(self, *, interrupted: bool) -> None:
        self._stop()
        if self._tail.strip():
            self._console.print(Markdown(self._tail.strip()))
        self._tail = ""
        if interrupted:
            self._console.print(Text("（已中断）", style="yellow"))
        self._console.print()

    def fail(self, error: ProviderError) -> None:
        self._stop()
        if self._tail.strip():
            self._console.print(Markdown(self._tail.strip()))
        self._tail = ""
        self._console.print(Text(f"✗ {error.title}：{error.detail}", style="red"))
        if error.hint:
            self._console.print(Text(error.hint, style="dim"))
        self._console.print()

    # -- helpers --

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.refresh()

    def _stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None
