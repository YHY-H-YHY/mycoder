"""The built-in slash commands (ch08 F8, /resume ch09 F16): one table, one parser, one
help text."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

UNKNOWN_COMMAND = "未知命令 /{name}"
NO_ARGS = "/{name} 不接受参数"
_NAME = re.compile(r"/([A-Za-z][A-Za-z0-9_-]*)")


@dataclass(frozen=True)
class Command:
    name: str  # without the slash
    description: str
    takes_args: bool
    run: Callable[[Any, str], None]  # (app, args)
    busy_message: str | None = None  # while a turn runs: show this instead of refusing


@dataclass(frozen=True)
class ParsedCommand:
    name: str
    args: str
    command: Command | None  # None: unknown command


def _exit(app: Any, args: str) -> None:
    app.exit()


def _plan(app: Any, args: str) -> None:
    app.run_plan(args)


def _do(app: Any, args: str) -> None:
    app.run_do()


def _compact(app: Any, args: str) -> None:
    app.run_compact()


def _resume(app: Any, args: str) -> None:
    app.run_resume()


WAIT_FOR_TURN = "请等待当前任务完成"


BUILTIN_COMMANDS: tuple[Command, ...] = (
    Command("compact", "压缩上下文：把较早的对话总结成摘要，保留最近的内容", False, _compact),
    Command("do", "退出计划模式，按计划开始执行", False, _do),
    Command("exit", "退出 mycoder（也可以在空闲时按 Ctrl+C）", False, _exit),
    Command("plan", "进入计划模式，只开放只读工具；可写成 /plan <任务>", True, _plan),
    Command("resume", "恢复历史会话：列出之前的会话，选择后接着聊", False, _resume,
            busy_message=WAIT_FOR_TURN),
)
_BY_NAME = {c.name: c for c in BUILTIN_COMMANDS}


def parse_command(text: str) -> ParsedCommand | None:
    """A command when the first word is ``/name`` (letter first; letters, digits, ``-``,
    ``_``). Anything else, e.g. a path like ``/home/a.py 是什么``, is a normal message."""
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return None
    match = _NAME.fullmatch(parts[0])
    if match is None:
        return None
    name = match.group(1)
    args = parts[1].strip() if len(parts) > 1 else ""
    return ParsedCommand(name, args, _BY_NAME.get(name))


def help_text() -> str:
    width = max(len(c.name) for c in BUILTIN_COMMANDS) + 1
    lines = [f"  /{c.name:<{width}} {c.description}" for c in BUILTIN_COMMANDS]
    return "可用命令：\n" + "\n".join(lines)
