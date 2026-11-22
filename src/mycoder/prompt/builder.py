"""Assembling modules into the stable system prompt (spec F1/F3)."""

from __future__ import annotations

from collections.abc import Iterable

from mycoder.prompt.modules import FIXED_MODULES, Module, optional_modules


def assemble(modules: Iterable[Module]) -> str:
    """Join non-blank modules by priority (stable for ties), separated by one blank line."""
    ordered = sorted(modules, key=lambda m: m.priority)
    return "\n\n".join(m.content.strip() for m in ordered if m.content.strip())


def build_system_prompt(extra: Iterable[Module] = ()) -> str:
    """The stable system prompt: fixed modules, then the (currently empty) optional slots."""
    return assemble([*FIXED_MODULES, *optional_modules(), *extra])
