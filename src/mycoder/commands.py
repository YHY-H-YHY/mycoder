"""Slash commands."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

import httpx
from rich.console import Console
from rich.table import Table
from rich.text import Text

from mycoder.config import AppConfig
from mycoder.conversation import Conversation
from mycoder.providers.registry import create_provider
from mycoder.ui.input import NEWLINE_KEYS
from mycoder.ui.transcript import on_off


class Outcome(Enum):
    CONTINUE = auto()
    EXIT = auto()


@dataclass
class CommandContext:
    conversation: Conversation
    config: AppConfig
    client: httpx.AsyncClient
    console: Console


@dataclass(frozen=True)
class Command:
    name: str
    usage: str
    help: str
    handler: Callable[[CommandContext, str], Outcome]


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, Command] = {}

    def register(self, command: Command) -> None:
        self._commands[command.name] = command

    def is_command(self, text: str) -> bool:
        return text.strip().startswith("/")

    def commands(self) -> list[Command]:
        return list(self._commands.values())

    def dispatch(self, ctx: CommandContext, text: str) -> Outcome:
        body = text.strip()[1:]
        name, _, args = body.partition(" ")
        if not name:
            name, _, args = body.partition("\t")
        command = self._commands.get(name)
        if command is None:
            msg = Text()
            msg.append(f"未知命令 /{name}", style="red")
            msg.append("，输入 /help 查看可用命令")
            ctx.console.print(msg)
            return Outcome.CONTINUE
        return command.handler(ctx, args.strip())


# ---- built-in commands ----

def _help(registry: CommandRegistry) -> Callable[[CommandContext, str], Outcome]:
    def handler(ctx: CommandContext, args: str) -> Outcome:
        table = Table(title="命令", show_header=False, box=None, padding=(0, 2))
        for cmd in registry.commands():
            table.add_row(Text(cmd.usage, style="cyan"), cmd.help)
        ctx.console.print(table)
        keys = Table(title="快捷键", show_header=False, box=None, padding=(0, 2))
        for key, desc in NEWLINE_KEYS:
            keys.add_row(Text(key, style="cyan"), desc)
        ctx.console.print(keys)
        return Outcome.CONTINUE

    return handler


def _exit(ctx: CommandContext, args: str) -> Outcome:
    return Outcome.EXIT


def _provider(ctx: CommandContext, args: str) -> Outcome:
    conv = ctx.conversation
    if not args:
        table = Table(show_header=True, header_style="bold")
        for col in ("当前", "名称", "协议", "模型", "api_key"):
            table.add_column(col)
        current = conv.provider.config.name
        for cfg in ctx.config.providers.values():
            table.add_row(
                "●" if cfg.name == current else "",
                cfg.name, cfg.protocol, cfg.model, cfg.masked_key(),
            )
        ctx.console.print(table)
        return Outcome.CONTINUE

    cfg = ctx.config.get(args)
    if cfg is None:
        ctx.console.print(Text(
            f"供应商 '{args}' 不存在，可用：{', '.join(ctx.config.names())}", style="red"))
        return Outcome.CONTINUE
    conv.switch_provider(create_provider(cfg, ctx.client))
    ctx.console.print(
        f"已切换到 {cfg.name}（{cfg.model}），thinking {on_off(conv.thinking)}", markup=False)
    return Outcome.CONTINUE


def _thinking(ctx: CommandContext, args: str) -> Outcome:
    conv = ctx.conversation
    arg = args.lower()
    if not arg:
        ctx.console.print(f"thinking：{on_off(conv.thinking)}", markup=False)
    elif arg in ("on", "off"):
        conv.set_thinking(arg == "on")
        ctx.console.print(f"thinking：{on_off(conv.thinking)}（仅本次运行有效）", markup=False)
    else:
        ctx.console.print("用法：/thinking on|off", markup=False)
    return Outcome.CONTINUE


def _clear(ctx: CommandContext, args: str) -> Outcome:
    ctx.conversation.reset()
    ctx.console.print("已开始新会话")
    return Outcome.CONTINUE


def build_default_registry() -> CommandRegistry:
    registry = CommandRegistry()
    registry.register(Command("provider", "/provider [name]",
                              "列出供应商；带名称时切换到该供应商", _provider))
    registry.register(Command("thinking", "/thinking [on|off]",
                              "查看或开关扩展思考（仅本次运行）", _thinking))
    registry.register(Command("clear", "/clear", "清空对话，开始新会话", _clear))
    registry.register(Command("help", "/help", "显示本帮助", _help(registry)))
    registry.register(Command("exit", "/exit", "退出程序", _exit))
    return registry
