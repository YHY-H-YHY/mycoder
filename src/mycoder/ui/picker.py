"""Arrow-key session picker for --resume."""

from __future__ import annotations

from typing import Any

from prompt_toolkit.application import Application
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl

from mycoder.session import Session, SessionInfo

TITLE = "选择要恢复的会话（↑↓ 选择，Enter 确认，Esc 取消）"


def format_item(info: SessionInfo) -> str:
    s = info.session
    return f"{s.updated_at:%Y-%m-%d %H:%M}  {s.provider}  {s.summary()}"


def pick_session(
    items: list[SessionInfo], input: Any = None, output: Any = None
) -> Session | None:
    if not items:
        return None
    state = {"index": 0}

    def render() -> FormattedText:
        lines: list[tuple[str, str]] = [("bold", TITLE + "\n")]
        for i, info in enumerate(items):
            if i == state["index"]:
                lines.append(("reverse", f"❯ {format_item(info)}"))
            else:
                lines.append(("", f"  {format_item(info)}"))
            lines.append(("", "\n"))
        return FormattedText(lines)

    kb = KeyBindings()

    @kb.add("up")
    def _up(event: Any) -> None:
        state["index"] = (state["index"] - 1) % len(items)

    @kb.add("down")
    def _down(event: Any) -> None:
        state["index"] = (state["index"] + 1) % len(items)

    @kb.add("enter")
    def _enter(event: Any) -> None:
        event.app.exit(result=items[state["index"]].session)

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(event: Any) -> None:
        event.app.exit(result=None)

    app: Application[Session | None] = Application(
        layout=Layout(HSplit([Window(FormattedTextControl(render), always_hide_cursor=True)])),
        key_bindings=kb,
        full_screen=False,
        input=input,
        output=output,
    )
    return app.run()
