"""Slash commands (ch10): registry, parser, dispatcher, UI protocol and the built-ins.
Independent of the UI framework."""

from mycoder.command.builtins import (
    DO_NOTICE,
    NEW_SESSION,
    NO_MEMORY,
    NOT_WRITTEN,
    PLAN_NOTICE,
    REVIEW_DIRECTIVE,
    build_registry,
    register_builtins,
)
from mycoder.command.dispatch import (
    COMMAND_FAILED,
    NO_ARGS,
    UNKNOWN_COMMAND,
    WAIT_FOR_TURN,
    dispatch,
)
from mycoder.command.model import Command, Handler, Kind, display_width, pad, two_columns
from mycoder.command.parser import ParsedCommand, parse
from mycoder.command.registry import HELP_HEADER, CommandError, Registry
from mycoder.command.ui import UI

__all__ = [
    "COMMAND_FAILED",
    "DO_NOTICE",
    "HELP_HEADER",
    "NEW_SESSION",
    "NOT_WRITTEN",
    "NO_ARGS",
    "NO_MEMORY",
    "PLAN_NOTICE",
    "REVIEW_DIRECTIVE",
    "UI",
    "UNKNOWN_COMMAND",
    "WAIT_FOR_TURN",
    "Command",
    "CommandError",
    "Handler",
    "Kind",
    "ParsedCommand",
    "Registry",
    "build_registry",
    "dispatch",
    "display_width",
    "pad",
    "parse",
    "register_builtins",
    "two_columns",
]
