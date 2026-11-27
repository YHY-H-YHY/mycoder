"""The three-tier Skill catalog with hot update (ch11 F4/F5/F16/F20)."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from mycoder import paths
from mycoder.skills.model import ENTRY_NAME, Skill, Tier
from mycoder.skills.parser import SkillParseError, parse_skill

log = logging.getLogger("mycoder.skills")

BUILTIN_DIR = Path(__file__).parent / "builtin"
SKIPPED = "跳过 Skill 文件 {path}：{reason}"
DUPLICATE = "Skill 名 {name} 重复：使用 {kept}，忽略 {path}"
UNKNOWN_TOOL = "Skill {name}（{path}）：tools 中的 {tool} 不存在。可用工具：{known}"
REJECTED = "Skill {name} 已停用：tools 中的 {tool} 不存在（{path}）"
REREAD_FAILED = "Skill {name} 重新读取失败，沿用上一个版本：{reason}"


@dataclass(frozen=True)
class SkillRoots:
    project: Path
    user: Path
    builtin: Path = BUILTIN_DIR

    @classmethod
    def default(cls, cwd: Path) -> SkillRoots:
        return cls(cwd / ".mycoder" / "skills", paths.mycoder_home() / "skills", BUILTIN_DIR)

    def ordered(self) -> list[tuple[Tier, Path]]:
        return [(Tier.PROJECT, self.project), (Tier.USER, self.user),
                (Tier.BUILTIN, self.builtin)]


@dataclass(frozen=True)
class CatalogDiff:
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    modified: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.modified)

    def describe(self) -> str:
        parts = []
        for label, names in (("新增", self.added), ("移除", self.removed),
                             ("修改", self.modified)):
            if names:
                parts.append(f"{label} {'、'.join(names)}")
        return "Skill 已更新：" + "；".join(parts)


def _candidates(root: Path) -> list[tuple[Path, bool]]:
    """(entry file, is_directory) under one root, sorted by entry name."""
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    out: list[tuple[Path, bool]] = []
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_file() and entry.suffix.lower() == ".md":
                out.append((entry, False))
            elif entry.is_dir() and (entry / ENTRY_NAME).is_file():
                out.append((entry / ENTRY_NAME, True))
        except OSError:
            continue
    return out


def _signature(skill: Skill) -> tuple:
    return (skill.path, skill.description, skill.body, skill.tools, skill.mode, skill.context,
            skill.model)


class Catalog:
    def __init__(self, roots: SkillRoots) -> None:
        self.roots = roots
        self._skills: dict[str, Skill] = {}
        self._fingerprint: tuple = ()
        self._known: frozenset[str] = frozenset()

    # ---- scanning ----

    def _fingerprint_now(self) -> tuple:
        out = []
        for tier, root in self.roots.ordered():
            for path, _ in _candidates(root):
                try:
                    st = path.stat()
                except OSError:
                    continue
                out.append((tier.value, str(path), st.st_mtime_ns, st.st_size))
        return tuple(out)

    def load(self) -> list[str]:
        """Scan the three tiers; returns warnings (skipped files, duplicate names)."""
        found: dict[str, Skill] = {}
        warnings: list[str] = []
        skipped = 0
        self._fingerprint = self._fingerprint_now()
        for tier, root in self.roots.ordered():
            in_tier: dict[str, Path] = {}
            for path, is_dir in _candidates(root):
                try:
                    skill = parse_skill(path, tier, is_directory=is_dir)
                except SkillParseError as e:
                    skipped += 1
                    warnings.append(SKIPPED.format(path=path, reason=e))
                    log.warning("skill file skipped (%s): %s", tier.value, e)
                    continue
                if skill.name in in_tier:
                    warnings.append(DUPLICATE.format(name=skill.name, kept=in_tier[skill.name],
                                                     path=path))
                    log.warning("duplicate skill name %s in %s tier", skill.name, tier.value)
                    continue
                in_tier[skill.name] = path
                if skill.name in found:
                    log.info("skill %s (%s) overridden by %s", skill.name, tier.value,
                             found[skill.name].tier.value)
                    continue
                found[skill.name] = skill
        self._skills = dict(sorted(found.items()))
        log.info("skills loaded: %d (skipped %d)", len(self._skills), skipped)
        return warnings

    def skills(self) -> list[Skill]:
        return list(self._skills.values())

    def names(self) -> list[str]:
        return list(self._skills)

    def get(self, name: str) -> Skill | None:
        return self._skills.get(name)

    # ---- hot update (F20) ----

    def fresh(self, name: str) -> tuple[Skill | None, str | None]:
        """Re-read a Skill's file. On failure the last good version is kept and a warning
        returned; ``(None, None)`` when the name is not in the catalog."""
        old = self._skills.get(name)
        if old is None:
            return None, None
        try:
            skill = parse_skill(old.path, old.tier, is_directory=old.is_directory)
        except SkillParseError as e:
            log.warning("skill %s re-read failed: %s", name, e)
            return old, REREAD_FAILED.format(name=name, reason=e)
        if skill.name != name:
            return old, REREAD_FAILED.format(name=name, reason=f"name 改成了 {skill.name}，"
                                                               "将在下次刷新时按新名字加载")
        bad = self._unknown_tool(skill)
        if bad is not None:
            return old, REREAD_FAILED.format(name=name, reason=f"tools 中的 {bad} 不存在")
        self._skills[name] = skill
        return skill, None

    def changed(self) -> bool:
        return self._fingerprint_now() != self._fingerprint

    def reload(self) -> tuple[CatalogDiff, list[str]]:
        before = {n: _signature(s) for n, s in self._skills.items()}
        warnings = self.load()
        warnings += self.reject_unknown_tools()
        after = {n: _signature(s) for n, s in self._skills.items()}
        diff = CatalogDiff(
            added=tuple(n for n in after if n not in before),
            removed=tuple(n for n in before if n not in after),
            modified=tuple(n for n in after if n in before and after[n] != before[n]),
        )
        log.info("skills reloaded: +%d -%d ~%d", len(diff.added), len(diff.removed),
                 len(diff.modified))
        return diff, warnings

    # ---- tool whitelist validation (F16) ----

    def set_known_tools(self, names: Iterable[str]) -> None:
        self._known = frozenset(names)

    def _unknown_tool(self, skill: Skill) -> str | None:
        if not self._known or skill.tools is None:
            return None
        return next((t for t in skill.tools if t not in self._known), None)

    def tool_errors(self) -> list[str]:
        """One line per Skill whose whitelist names a tool that does not exist."""
        known = "、".join(sorted(self._known))
        out = []
        for skill in self._skills.values():
            for tool in skill.tools or ():
                if tool not in self._known:
                    out.append(UNKNOWN_TOOL.format(name=skill.name, path=skill.path, tool=tool,
                                                   known=known))
        return out

    def reject_unknown_tools(self) -> list[str]:
        """Drop the Skills with an unknown tool (hot update); returns notices."""
        notices = []
        for name, skill in list(self._skills.items()):
            bad = self._unknown_tool(skill)
            if bad is not None:
                del self._skills[name]
                notices.append(REJECTED.format(name=name, tool=bad, path=skill.path))
                log.warning("skill %s rejected: unknown tool", name)
        return notices
