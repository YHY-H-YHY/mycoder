"""Bottom input line."""

from __future__ import annotations

from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings

NEWLINE_KEYS: list[tuple[str, str]] = [
    ("Enter", "发送"),
    ("Alt+Enter", "换行"),
    ("↑ / ↓", "浏览本次输入历史"),
    ("Ctrl+C", "生成中：中断；空闲：清空输入行"),
    ("Ctrl+D", "退出"),
]


def _bindings() -> KeyBindings:
    kb = KeyBindings()

    @kb.add("escape", "enter")
    def _newline(event: Any) -> None:
        event.current_buffer.insert_text("\n")

    return kb


class InputReader:
    def __init__(self, input: Any = None, output: Any = None) -> None:
        self._session: PromptSession[str] = PromptSession(
            history=InMemoryHistory(),
            key_bindings=_bindings(),
            multiline=False,
            prompt_continuation="  ",
            input=input,
            output=output,
        )

    async def read(self) -> str | None:
        while True:
            try:
                text = await self._session.prompt_async("> ")
            except KeyboardInterrupt:
                continue
            except EOFError:
                return None
            if text.strip():
                return text
