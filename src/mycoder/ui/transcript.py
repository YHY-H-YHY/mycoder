"""Static output: welcome banner and replay of a restored session."""

from __future__ import annotations

from collections.abc import Sequence

from rich.console import Console
from rich.markdown import Markdown
from rich.text import Text

from mycoder import __version__
from mycoder.config import ProviderConfig
from mycoder.session import SessionMessage
from mycoder.ui.stream_view import format_thinking_seconds


def on_off(value: bool) -> str:
    return "开" if value else "关"


def print_welcome(console: Console, cfg: ProviderConfig, thinking: bool) -> None:
    console.print(Text(f"mycoder {__version__}", style="bold"))
    console.print(Text(f"供应商 {cfg.name} · 模型 {cfg.model} · thinking {on_off(thinking)}"))
    console.print(Text("输入 /help 查看命令和快捷键", style="dim"))
    console.print()


def print_history(console: Console, messages: Sequence[SessionMessage]) -> None:
    for m in messages:
        if m.role == "user":
            line = Text()
            line.append("> ", style="bold cyan")
            line.append(m.content)
            console.print(line)
        else:
            if m.thinking_seconds is not None:
                console.print(Text(format_thinking_seconds(m.thinking_seconds), style="dim"))
            if m.content.strip():
                console.print(Markdown(m.content))
            if m.interrupted:
                console.print(Text("（已中断）", style="yellow"))
            console.print()
