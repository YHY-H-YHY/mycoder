"""The Agent role catalog: builtin, user and project tiers (ch13 F5/F6)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from mycoder import paths
from mycoder.subagent.definition import Definition, Source, fork_definition
from mycoder.subagent.parser import DefinitionError, parse_file

log = logging.getLogger("mycoder.subagent")

BUILTIN_DIR = Path(__file__).parent / "builtin"
SKIPPED = "跳过 Agent 定义文件 {path}：{reason}"
DUPLICATE = "Agent 名 {name} 在同一层重复：使用 {kept}，忽略 {path}"


@dataclass(frozen=True)
class AgentRoots:
    project: Path
    user: Path
    builtin: Path = BUILTIN_DIR

    @classmethod
    def default(cls, cwd: Path) -> AgentRoots:
        return cls(cwd / ".mycoder" / "agents", paths.mycoder_home() / "agents", BUILTIN_DIR)

    def ordered(self) -> list[tuple[Source, Path | None]]:
        """Lowest priority first; later tiers override earlier ones."""
        return [(Source.PLUGIN, None), (Source.BUILTIN, self.builtin),
                (Source.USER, self.user), (Source.PROJECT, self.project)]


def _files(root: Path) -> list[Path]:
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    out = []
    for entry in entries:
        try:
            if not entry.name.startswith(".") and entry.suffix.lower() == ".md" \
                    and entry.is_file():
                out.append(entry)
        except OSError:
            continue
    return out


class AgentCatalog:
    def __init__(self, roots: AgentRoots) -> None:
        self.roots = roots
        self._defs: dict[str, Definition] = {}  # lowercase name -> winning definition
        self._by_source: dict[Source, list[Definition]] = {}

    def load(self) -> list[str]:
        """Scan every tier; returns warnings. A broken builtin file raises (N4)."""
        found: dict[str, Definition] = {}
        by_source: dict[Source, list[Definition]] = {}
        warnings: list[str] = []
        for source, root in self.roots.ordered():
            tier: dict[str, Definition] = {}
            for path in _files(root) if root is not None else []:
                try:
                    definition, notes = parse_file(path, source)
                except DefinitionError as e:
                    if source is Source.BUILTIN:
                        raise RuntimeError(f"内置 Agent 定义损坏：{path}：{e}") from None
                    warnings.append(SKIPPED.format(path=path, reason=e))
                    log.warning("agent definition skipped (%s): %s", source, e)
                    continue
                warnings.extend(notes)
                if definition.key in tier:
                    warnings.append(DUPLICATE.format(name=definition.name,
                                                     kept=tier[definition.key].path, path=path))
                    continue
                tier[definition.key] = definition
            by_source[source] = list(tier.values())
            for key, definition in tier.items():
                if key in found:
                    log.info("agent %s (%s) overridden by %s", definition.name,
                             found[key].source, source)
                found[key] = definition
        self._defs = dict(sorted(found.items()))
        self._by_source = by_source
        log.info("agent definitions loaded: %d", len(self._defs))
        return warnings

    def resolve(self, name: str) -> Definition | None:
        return self._defs.get(name.strip().lower())

    def list(self) -> list[Definition]:
        return list(self._defs.values())

    def names(self) -> list[str]:
        return [d.name for d in self._defs.values()]

    def list_by_source(self, source: Source) -> list[Definition]:
        return list(self._by_source.get(source, []))

    @staticmethod
    def fork_definition() -> Definition:
        return fork_definition()

    def describe(self) -> str:
        """One line per role, for the Agent tool description (F3)."""
        return "\n".join(
            f"- {d.name}：{d.description}" + ("（Worktree 隔离）" if d.isolation else "")
            for d in self._defs.values())
