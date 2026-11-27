"""Skills as slash commands (ch11 F17/F18)."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from mycoder.command.model import Command, Handler, Kind
from mycoder.command.registry import Registry
from mycoder.command.ui import UI
from mycoder.skills import Skill

log = logging.getLogger("mycoder.command")

SKILL_TAG = " [skill]"
SKILL_ARG_HINT = "[参数]"
SKILL_CLASH = ("Skill {name} 与内置命令 /{owner} 同名，未注册斜杠命令"
               "（模型仍可通过 load_skill 加载）")


def _runner(name: str) -> Handler:
    def run(ui: UI, args: str) -> None:
        ui.run_skill(name, args)

    return run


def sync_skill_commands(registry: Registry, skills: Sequence[Skill]) -> list[str]:
    """Replace every Skill command with one per ``skills``; returns the clash notices."""
    for cmd in [c for c in registry if c.skill]:
        registry.unregister(cmd.name)
    notices: list[str] = []
    for skill in skills:
        owner = registry.lookup(skill.name)
        if owner is not None:
            notices.append(SKILL_CLASH.format(name=skill.name, owner=owner.name))
            log.warning("skill %s clashes with /%s", skill.name, owner.name)
            continue
        registry.register(Command(skill.name, skill.description + SKILL_TAG, Kind.PROMPT,
                                  _runner(skill.name), arg_hint=SKILL_ARG_HINT, skill=True))
    return notices
