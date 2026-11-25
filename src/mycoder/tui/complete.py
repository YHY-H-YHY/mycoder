"""The slash-command completion menu under the input box (ch10 F22-F27)."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from mycoder.command import Command, Registry, display_width, pad

MAX_ROWS = 8
NO_MATCH = "无匹配命令"
MENU_HINT = "↑↓ 选择 · Enter 执行 · Tab 补全 · Esc 关闭"


def command_prefix(text: str) -> str | None:
    """The name typed so far, or None when the menu should not show: not starting with
    ``/``, multi-line, or already past the name (whitespace typed)."""
    if not text.startswith("/") or "\n" in text:
        return None
    rest = text[1:]
    if any(ch.isspace() for ch in rest):
        return None
    return rest


class CompletionMenu(Static):
    """Shows candidates while the input looks like a command name. Never focused: the
    input box forwards ↑↓ / Enter / Tab / Esc to it while it is active."""

    def __init__(self, registry: Registry, **kwargs) -> None:
        super().__init__("", **kwargs)
        self.registry = registry
        self.items: list[Command] = []
        self.cursor = 0
        self.top = 0
        self.active = False
        self._dismissed: str | None = None
        self.border_subtitle = MENU_HINT

    @property
    def selected(self) -> Command | None:
        return self.items[self.cursor] if self.active and self.items else None

    @property
    def shown(self) -> list[Command]:
        return self.items[self.top:self.top + MAX_ROWS]

    def sync(self, text: str) -> None:
        if self._dismissed is not None:
            if text == self._dismissed:
                return
            self._dismissed = None  # edited after Esc: decide again
        prefix = command_prefix(text)
        if prefix is None:
            self._set_active(False)
            return
        items = self.registry.complete(prefix)
        if not self.active or items != self.items:
            self.items, self.cursor, self.top = items, 0, 0
        self._set_active(True)

    def move(self, delta: int) -> None:
        if not self.items:
            return
        self.cursor = max(0, min(len(self.items) - 1, self.cursor + delta))
        if self.cursor < self.top:
            self.top = self.cursor
        elif self.cursor >= self.top + MAX_ROWS:
            self.top = self.cursor - MAX_ROWS + 1
        self._redraw()

    def dismiss(self, text: str) -> None:
        self._dismissed = text
        self._set_active(False)

    def _set_active(self, active: bool) -> None:
        self.active = active
        self.set_class(active, "active")
        if active:
            self._redraw()

    def render_rows(self) -> Text:
        if not self.items:
            return Text(NO_MATCH, style="dim")
        width = max(display_width(c.usage) for c in self.items) + 2
        text = Text()
        for i, cmd in enumerate(self.shown, start=self.top):
            if i > self.top:
                text.append("\n")
            line = Text(pad(cmd.usage, width), style="bold cyan")
            line.append(cmd.description, style="")
            if i == self.cursor:
                line.stylize("reverse")
            text.append_text(line)
        return text

    def _redraw(self) -> None:
        self.update(self.render_rows())
