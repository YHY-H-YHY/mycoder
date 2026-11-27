"""Command metadata (ch10 F1, F8)."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mycoder.command.ui import UI


class Kind(str, Enum):
    LOCAL = "local"  # only prints; no mode/session/history change, no model call
    UI = "ui"  # changes the interface: mode, session, exit, compaction, resume
    PROMPT = "prompt"  # sends a preset user message and starts a reply


Handler = Callable[["UI", str], None]  # (ui, args)


@dataclass(frozen=True)
class Command:
    name: str  # lowercase, without the slash
    description: str
    kind: Kind
    handler: Handler
    aliases: tuple[str, ...] = ()
    arg_hint: str | None = None  # e.g. "[任务]"; None: takes no arguments
    hidden: bool = False  # dispatchable, but not in /help or the completion menu
    any_time: bool = False  # allowed while a turn runs (/exit)
    skill: bool = False  # registered from a Skill (ch11 F17); replaced on a hot update

    @property
    def takes_args(self) -> bool:
        return self.arg_hint is not None

    @property
    def usage(self) -> str:
        return f"/{self.name} {self.arg_hint}" if self.arg_hint else f"/{self.name}"

    @property
    def allowed_when_busy(self) -> bool:
        return self.kind is Kind.LOCAL or self.any_time


def display_width(text: str) -> int:
    """Terminal columns: East Asian wide/full-width characters take two."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def two_columns(rows: list[tuple[str, str]], indent: str = "  ", gap: int = 2) -> list[str]:
    width = max((display_width(left) for left, _ in rows), default=0) + gap
    return [f"{indent}{pad(left, width)}{right}".rstrip() for left, right in rows]
