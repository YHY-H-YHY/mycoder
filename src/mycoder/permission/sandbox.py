"""Path sandbox: file tools may only touch paths inside the project root (spec F2, N2).

Paths are resolved first (symlinks and Windows junctions included) and compared second, so
a link inside the project that points outside it cannot be used to escape.
"""

from __future__ import annotations

import os
from pathlib import Path


class Sandbox:
    def __init__(self, root: Path) -> None:
        self.root = Path(os.path.realpath(root))
        self._key = os.path.normcase(str(self.root)).rstrip("\\/")

    def resolve(self, raw: str, base: Path) -> Path:
        """The real path ``raw`` refers to, relative paths taken from ``base``.

        ``..`` is folded lexically first (that is how Windows itself treats it). A target
        that does not exist yet (a new file, maybe under new directories) is resolved through
        its nearest existing ancestor. Raises OSError / ValueError on unusable input.
        """
        if "\0" in raw:
            raise ValueError("embedded NUL in path")
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = base / path
        path = Path(os.path.abspath(path))
        missing: list[str] = []
        current = path
        while not os.path.lexists(current):
            parent = current.parent
            if parent == current:  # no existing ancestor at all, e.g. an unknown drive
                break
            missing.append(current.name)
            current = parent
        real = Path(os.path.realpath(current))
        for name in reversed(missing):
            real = real / name
        return real

    def contains(self, path: Path) -> bool:
        key = os.path.normcase(str(path)).rstrip("\\/")
        return key == self._key or key.startswith(self._key + os.sep)

    def relative(self, path: Path) -> str:
        """Project-relative path with "/" separators; the root itself is "."."""
        text = str(path).rstrip("\\/")
        if not self.contains(path):
            return text.replace("\\", "/")
        rest = text[len(self._key):].lstrip("\\/")
        return rest.replace("\\", "/") or "."
