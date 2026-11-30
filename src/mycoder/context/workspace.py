"""Per-directory context (ch14 F20): environment, MYCODER.md and notes, keyed by the
absolute (real) path. Nothing is ever evicted, so going back to a directory gives back
exactly the same system prompt (and keeps hitting the prompt cache)."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mycoder import paths
from mycoder.instructions import instruction_sources, load_instructions
from mycoder.memory import MemoryManager
from mycoder.prompt import gather_environment

log = logging.getLogger("mycoder.context")


@dataclass(frozen=True)
class Workspace:
    cwd: Path
    environment: str  # the rendered environment section
    instructions: str
    instruction_files: tuple[Path, ...]
    memory: MemoryManager | None


def workspace_key(path: Path) -> str:
    return os.path.normcase(os.path.realpath(path))


class WorkspaceCache:
    def __init__(self, *, version: str, model: Callable[[], str], home: Path | None = None,
                 memory: bool = True, gather: Callable[..., object] = gather_environment
                 ) -> None:
        self._version = version
        self._model = model
        self._home = home
        self._memory = memory
        self._gather = gather
        self._items: dict[str, Workspace] = {}

    def put(self, ws: Workspace) -> None:
        self._items[workspace_key(ws.cwd)] = ws

    def __contains__(self, path: Path) -> bool:
        return workspace_key(path) in self._items

    def get(self, cwd: Path) -> Workspace:
        key = workspace_key(cwd)
        ws = self._items.get(key)
        if ws is None:
            ws = self._load(Path(os.path.realpath(cwd)))
            self._items[key] = ws
        return ws

    def _load(self, cwd: Path) -> Workspace:
        home = self._home if self._home is not None else paths.mycoder_home()
        env = self._gather(cwd, self._version, self._model())
        files = tuple(p for p, _ in instruction_sources(cwd, home) if p.is_file())
        memory = (MemoryManager(paths.project_memory_dir(cwd), paths.user_memory_dir())
                  if self._memory else None)
        log.info("workspace context gathered (%d instruction file(s))", len(files))
        return Workspace(cwd=cwd, environment=env.render(),  # type: ignore[attr-defined]
                         instructions=load_instructions(cwd, home), instruction_files=files,
                         memory=memory)
