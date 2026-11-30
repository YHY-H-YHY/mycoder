"""Small persistence helpers of the team package (ch15 F3/F4)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def sanitize(name: str) -> str:
    """Letters, digits, ``.``, ``_`` and ``-`` only; others become ``-``, the ends are
    trimmed. Raises ValueError for an empty result."""
    out = _UNSAFE.sub("-", str(name or "")).strip("-")
    if not out or out in (".", ".."):
        raise ValueError(f"Team 名不合法：{name!r}（净化后为空）")
    return out


def atomic_write_json(path: Path, value: Any) -> None:
    """Write ``<path>.tmp`` then replace ``path`` in one step."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    data = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    """Raises FileNotFoundError / ValueError."""
    return json.loads(Path(path).read_text(encoding="utf-8"))
