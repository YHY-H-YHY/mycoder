"""/resume (ch09 F16-F22): the session list screen and redrawing a resumed history."""

from __future__ import annotations

import time
from collections.abc import Sequence

from textual import events
from textual.binding import Binding
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from mycoder.command import REVIEW_DIRECTIVE
from mycoder.context.compact import is_compaction_head
from mycoder.prompt import EXECUTE_DIRECTIVE
from mycoder.providers.base import ChatMessage
from mycoder.session import SessionInfo, format_size, relative_time
from mycoder.tools.base import ToolResult
from mycoder.tools.registry import ToolRegistry
from mycoder.tui.widgets import HistoryAssistant, ModeNotice, UserMessage

TITLE = "恢复会话（输入文字过滤 · ↑↓ 选择 · Enter 恢复 · Esc 取消）"
FILTER_PLACEHOLDER = "输入关键词按标题过滤…"
COMPACTED_NOTICE = "较早的对话已压缩为摘要"
HIDDEN_NOTICE = "（更早的 {n} 条消息未显示）"
HISTORY_LIMIT = 200
UNKNOWN_MODEL = "未知模型"


def option_text(info: SessionInfo, now: float) -> str:
    return " · ".join([info.title, relative_time(now - info.modified),
                       info.model or UNKNOWN_MODEL, format_size(info.size)])


def filter_sessions(sessions: Sequence[SessionInfo], query: str) -> list[SessionInfo]:
    q = query.strip().lower()
    return [s for s in sessions if q in s.title.lower()] if q else list(sessions)


class ResumeScreen(Screen[SessionInfo | None]):
    """Typing filters by title, ↑↓ move, Enter resumes, Esc cancels (dismisses None)."""

    BINDINGS = [Binding("escape", "cancel", "取消")]

    def __init__(self, sessions: Sequence[SessionInfo], now: float | None = None) -> None:
        super().__init__()
        self.sessions = list(sessions)
        self.shown: list[SessionInfo] = list(sessions)
        self._now = time.time() if now is None else now

    def compose(self):
        yield Static(TITLE, id="resume-title")
        yield Input(placeholder=FILTER_PLACEHOLDER, id="resume-filter")
        yield OptionList(id="resume-list")

    @property
    def options(self) -> OptionList:
        return self.query_one(OptionList)

    def on_mount(self) -> None:
        self._refill("")
        self.query_one(Input).focus()

    def _refill(self, query: str) -> None:
        self.shown = filter_sessions(self.sessions, query)
        options = self.options
        options.clear_options()
        options.add_options([Option(option_text(s, self._now), id=str(i))
                             for i, s in enumerate(self.shown)])
        if self.shown:
            options.highlighted = 0

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self._refill(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._choose(self.options.highlighted)

    def on_key(self, event: events.Key) -> None:
        if event.key in ("up", "down") and isinstance(self.focused, Input):
            if event.key == "up":
                self.options.action_cursor_up()
            else:
                self.options.action_cursor_down()
            event.stop()
            event.prevent_default()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self._choose(event.option_index)

    def _choose(self, index: int | None) -> None:
        if index is not None and 0 <= index < len(self.shown):
            self.dismiss(self.shown[index])

    def action_cancel(self) -> None:
        self.dismiss(None)


# Prompt commands are redrawn as the command, as they were shown when typed (ch10 F8).
SHOWN_AS = {EXECUTE_DIRECTIVE: "/do", REVIEW_DIRECTIVE: "/review"}


def render_history(messages: Sequence[ChatMessage], registry: ToolRegistry,
                   limit: int = HISTORY_LIMIT) -> list[Widget]:
    """Chat widgets for a resumed history: user messages, assistant replies (text and tool
    lines with a one-line result) and a note for a compaction summary. Only the last
    ``limit`` messages are drawn."""
    start = max(0, len(messages) - limit)
    while start < len(messages) and messages[start].role == "tool":
        start += 1  # never start in the middle of a tool batch
    results = {m.tool_call_id: m.content for m in messages if m.role == "tool"}
    widgets: list[Widget] = []
    if start:
        widgets.append(ModeNotice(HIDDEN_NOTICE.format(n=start)))
    parts: list[tuple] = []

    def flush() -> None:
        if parts:
            widgets.append(HistoryAssistant(list(parts)))
            parts.clear()

    for m in messages[start:]:
        if m.role == "user":
            flush()
            if is_compaction_head(m):
                widgets.append(ModeNotice(COMPACTED_NOTICE))
            else:
                widgets.append(UserMessage(SHOWN_AS.get(m.content, m.content)))
        elif m.role == "assistant":
            if is_compaction_head(m):
                continue
            if m.content.strip():
                parts.append(("text", m.content))
            for call in m.tool_calls:
                prepared = registry.prepare(call)
                parts.append(("tool", prepared.display_name or call.name, prepared.key_arg,
                              ToolResult(results.get(call.id, ""))))
    flush()
    return widgets
