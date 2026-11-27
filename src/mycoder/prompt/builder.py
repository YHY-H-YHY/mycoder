"""Assembling modules into the stable system prompt (spec F1/F3)."""

from __future__ import annotations

from collections.abc import Iterable

from mycoder.prompt.modules import FIXED_MODULES, Module, optional_modules


def assemble(modules: Iterable[Module]) -> str:
    """Join non-blank modules by priority (stable for ties), separated by one blank line."""
    ordered = sorted(modules, key=lambda m: m.priority)
    return "\n\n".join(m.content.strip() for m in ordered if m.content.strip())


def build_system_prompt(extra: Iterable[Module] = (), *, instructions: str = "",
                        memory: str = "", skills: str = "") -> str:
    """The stable system prompt: fixed modules, then the optional slots — project
    instructions (80), the Skill catalog (90, ch11 F7) and the long-term memory index (100),
    ch09 F8/F29. Empty slots are skipped, so with none of them the result equals the ch08
    prompt byte for byte."""
    return assemble([*FIXED_MODULES,
                     *optional_modules(custom=instructions, skills=skills, memory=memory),
                     *extra])
