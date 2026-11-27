"""The command registry (ch10 F1-F3, F10, F22)."""

from __future__ import annotations

import re

from mycoder.command.model import Command, two_columns

NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
HELP_HEADER = "可用命令："


class CommandError(Exception):
    """A clashing or malformed command name; raised at registration (startup)."""


class Registry:
    def __init__(self) -> None:
        self._by_name: dict[str, Command] = {}  # names and aliases
        self._commands: list[Command] = []

    def register(self, cmd: Command) -> None:
        keys = (cmd.name, *cmd.aliases)
        for key in keys:
            if not NAME_RE.fullmatch(key):
                raise CommandError(
                    f"命令名不合法：{key!r}（须为小写字母开头，只含小写字母、数字、-、_）")
        seen: set[str] = set()
        for key in keys:
            owner = self._by_name.get(key)
            if owner is not None:
                raise CommandError(f"命令名冲突：/{key} 已被 /{owner.name} 使用")
            if key in seen:
                raise CommandError(f"命令名冲突：/{key} 在 /{cmd.name} 中重复")
            seen.add(key)
        for key in keys:
            self._by_name[key] = cmd
        self._commands.append(cmd)

    def unregister(self, name: str) -> None:
        """Remove a command and its aliases (ch11 hot update); unknown names are ignored."""
        cmd = self._by_name.get(name)
        if cmd is None or cmd.name != name:
            return
        for key in (cmd.name, *cmd.aliases):
            self._by_name.pop(key, None)
        self._commands.remove(cmd)

    def lookup(self, name: str) -> Command | None:
        return self._by_name.get(name.lower())

    def visible(self) -> list[Command]:
        return sorted((c for c in self._commands if not c.hidden), key=lambda c: c.name)

    def complete(self, prefix: str) -> list[Command]:
        """Visible commands whose name (not alias or description) starts with ``prefix``."""
        prefix = prefix.lower()
        return [c for c in self.visible() if c.name.startswith(prefix)]

    def help_text(self) -> str:
        rows = [(c.usage, c.description) for c in self.visible()]
        return "\n".join([HELP_HEADER, *two_columns(rows)])

    def __len__(self) -> int:
        return len(self._commands)

    def __iter__(self):
        return iter(list(self._commands))
