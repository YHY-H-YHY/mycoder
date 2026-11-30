"""Path sandbox: file tools may only touch paths inside the project root (spec F2, N2).

Paths are resolved first (symlinks and Windows junctions included) and compared second, so
a link inside the project that points outside it cannot be used to escape.
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path


def _key(path: Path | str) -> str:
    return os.path.normcase(str(path)).rstrip("\\/")


def temp_roots() -> tuple[Path, ...]:
    """The system temporary directories (ch15 F44): the user's temp directory, plus
    /tmp and macOS's /private/tmp on POSIX; only those that exist, as real paths."""
    candidates = [tempfile.gettempdir()]
    if sys.platform != "win32":
        candidates += ["/tmp", "/private/tmp"]
    out: list[Path] = []
    for raw in candidates:
        try:
            real = Path(os.path.realpath(raw))
        except (OSError, ValueError):
            continue
        if real.is_dir() and all(_key(real) != _key(p) for p in out):
            out.append(real)
    return tuple(out)


class Sandbox:
    def __init__(self, root: Path, extra: Sequence[Path] = ()) -> None:
        self.root = Path(os.path.realpath(root))
        self._key = _key(self.root)
        # ch15: more directories file tools may use (the system temp directories).
        self.extra = tuple(Path(os.path.realpath(p)) for p in extra)
        self._extra_keys = tuple(_key(p) for p in self.extra)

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
        key = _key(path)
        return key == self._key or key.startswith(self._key + os.sep)

    def allows(self, path: Path) -> bool:
        """Inside the root or inside one of the extra directories."""
        if self.contains(path):
            return True
        key = _key(path)
        return any(key == k or key.startswith(k + os.sep) for k in self._extra_keys)

    def relative(self, path: Path) -> str:
        """Project-relative path with "/" separators; the root itself is "."."""
        text = str(path).rstrip("\\/")
        if not self.contains(path):
            return text.replace("\\", "/")
        rest = text[len(self._key):].lstrip("\\/")
        return rest.replace("\\", "/") or "."
