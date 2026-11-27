"""Skills activated in the current session (ch11 F9/F10/F15)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ActiveSkill:
    name: str
    text: str  # the rendered SOP
    tools: tuple[str, ...] | None  # the whitelist; None: no restriction
    directory: Path | None = None  # directory Skills only
    resources: tuple[str, ...] = ()


class ActiveSkills:
    """In activation order; activating a name again replaces it in place."""

    def __init__(self) -> None:
        self._entries: list[ActiveSkill] = []

    def activate(self, entry: ActiveSkill) -> None:
        for i, old in enumerate(self._entries):
            if old.name == entry.name:
                self._entries[i] = entry
                return
        self._entries.append(entry)

    def clear(self) -> None:
        self._entries.clear()

    def entries(self) -> list[ActiveSkill]:
        return list(self._entries)

    def names(self) -> list[str]:
        return [e.name for e in self._entries]

    def allowed_tools(self) -> frozenset[str] | None:
        """The union of the whitelists, or None (no narrowing) when nothing is active or
        any active Skill needs every tool."""
        if not self._entries or any(e.tools is None for e in self._entries):
            return None
        return frozenset(t for e in self._entries for t in (e.tools or ()))

    def __bool__(self) -> bool:
        return bool(self._entries)

    def __len__(self) -> int:
        return len(self._entries)
