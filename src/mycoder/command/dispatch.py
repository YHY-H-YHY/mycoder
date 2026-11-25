"""Route a submitted line to a command (ch10 F3, F6, F7, F9)."""

from __future__ import annotations

import logging

from mycoder.command.parser import parse
from mycoder.command.registry import Registry
from mycoder.command.ui import UI

log = logging.getLogger("mycoder.command")

UNKNOWN_COMMAND = "未知命令 /{name}，输入 /help 查看可用命令"
NO_ARGS = "/{name} 不接受参数"
WAIT_FOR_TURN = "请等待当前任务完成"
COMMAND_FAILED = "/{name} 执行失败：{error}"


def dispatch(registry: Registry, ui: UI, text: str) -> bool:
    """Handle ``text`` if it is a slash command; False means it is a normal message."""
    parsed = parse(text)
    if parsed is None:
        return False
    cmd = registry.lookup(parsed.name)
    if cmd is None:
        ui.notice(UNKNOWN_COMMAND.format(name=parsed.name))
        return True
    if parsed.args and not cmd.takes_args:
        ui.notice(NO_ARGS.format(name=parsed.name))
        return True
    if ui.is_busy() and not cmd.allowed_when_busy:
        ui.notice(WAIT_FOR_TURN)
        return True
    log.info("command: /%s (%s)", cmd.name, cmd.kind.value)  # never the arguments
    try:
        cmd.handler(ui, parsed.args)
    except Exception as e:
        log.warning("command /%s failed: %s", cmd.name, type(e).__name__)
        ui.notice(COMMAND_FAILED.format(name=cmd.name, error=type(e).__name__))
    return True
