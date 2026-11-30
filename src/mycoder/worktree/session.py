"""The current Worktree session on disk (ch14 F30/F31)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from mycoder.worktree.model import WorktreeSession

SESSION_NAME = "worktree_session.json"


def load_session(path: Path) -> WorktreeSession | None:
    """None when the file is missing, empty or ``null``; ValueError when it is broken."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError(f"无法读取会话文件（{type(e).__name__}）") from None
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError("会话文件不是合法的 JSON") from None
    if data is None:
        return None
    return WorktreeSession.from_dict(data)


def save_session(path: Path, session: WorktreeSession | None) -> None:
    """Atomic write; ``None`` writes ``null`` (cleared, not deleted)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "null" if session is None else json.dumps(session.to_dict(), ensure_ascii=False,
                                                     indent=2)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(tmp, path)
