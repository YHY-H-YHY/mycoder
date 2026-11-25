"""One memory directory (project or user level): note files and the MEMORY.md index
(ch09 F26/F28/F33). File names come from the model, so every one is validated: nothing can
be written outside the directory."""

from __future__ import annotations

import logging
import os
import tempfile
import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from mycoder.memory.types import (
    FILENAME_RE,
    SLUG_RE,
    NoteType,
    UpdateAction,
    note_filename,
    type_of,
)

log = logging.getLogger("mycoder.memory")

INDEX_NAME = "MEMORY.md"
DESCRIPTION_MAX = 120


def _one_line(text: str, limit: int = DESCRIPTION_MAX) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _iso(t: datetime) -> str:
    return t.replace(microsecond=0).isoformat()


def index_line(note_type: NoteType, title: str, filename: str, description: str) -> str:
    return f"- [{note_type.value}] [{_one_line(title, 80)}]({filename}) — {_one_line(description)}"


def render_note(meta: dict[str, Any], content: str) -> str:
    head = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False)
    return f"---\n{head}---\n{content.strip()}\n"


def parse_note(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            try:
                meta = yaml.safe_load(text[4:end]) or {}
            except yaml.YAMLError:
                meta = {}
            if isinstance(meta, dict):
                return meta, text[end + 5:].strip()
    return {}, text.strip()


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class MemoryStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    @property
    def index_path(self) -> Path:
        return self.directory / INDEX_NAME

    def load_index(self) -> str:
        try:
            return self.index_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def read_note(self, filename: str) -> tuple[dict[str, Any], str] | None:
        if not FILENAME_RE.match(filename):
            return None
        try:
            return parse_note((self.directory / filename).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return None

    # ---- applying model operations ----

    def apply(self, actions: Sequence[UpdateAction], now: datetime) -> int:
        """Run the operations in order; returns how many took effect. Invalid ones are
        skipped and logged (only their kind, never their content)."""
        with self._lock:
            lines = [x for x in self.load_index().splitlines() if x.strip()]
            original = list(lines)
            applied = 0
            for a in actions:
                try:
                    ok = self._apply_one(a, lines, now)
                except OSError as e:
                    log.warning("memory %s failed (%s)", a.action, type(e).__name__)
                    ok = False
                if ok:
                    applied += 1
                else:
                    log.info("memory %s skipped", a.action)
            if lines != original:
                _write_atomic(self.index_path, "\n".join(lines) + "\n" if lines else "")
            return applied

    def _apply_one(self, a: UpdateAction, lines: list[str], now: datetime) -> bool:
        if a.action == "create":
            if a.type is None or not SLUG_RE.match(a.slug) or not a.title.strip() \
                    or not a.content.strip():
                return False
            filename = note_filename(a.type, a.slug)
            return self._write(filename, a.type, a.title, a.description, a.content, lines, now)
        if a.action == "update":
            note_type = type_of(a.filename)
            if not FILENAME_RE.match(a.filename) or note_type is None or not a.content.strip() \
                    or not (self.directory / a.filename).is_file():
                return False
            return self._write(a.filename, note_type, a.title, a.description, a.content, lines,
                               now)
        if a.action == "delete":
            if not FILENAME_RE.match(a.filename):
                return False
            path = self.directory / a.filename
            existed = path.is_file()
            if existed:
                path.unlink()
            removed = self._remove_line(lines, a.filename)
            return existed or removed
        return False

    def _write(self, filename: str, note_type: NoteType, title: str, description: str,
               content: str, lines: list[str], now: datetime) -> bool:
        """Create or rewrite one note (an existing file keeps its ``created``)."""
        old = self.read_note(filename)
        old_meta = old[0] if old else {}
        created = old_meta.get("created")
        if isinstance(created, datetime):  # a hand-edited, unquoted timestamp
            created = _iso(created)
        title = _one_line(title or str(old_meta.get("title") or ""), 80) or filename[:-3]
        meta = {"type": note_type.value, "title": title,
                "created": created if isinstance(created, str) else _iso(now),
                "updated": _iso(now)}
        _write_atomic(self.directory / filename, render_note(meta, content))
        desc = description.strip() or content.strip().splitlines()[0]
        new_line = index_line(note_type, title, filename, desc)
        for i, line in enumerate(lines):
            if f"]({filename})" in line:
                lines[i] = new_line
                break
        else:
            lines.append(new_line)
        return True

    @staticmethod
    def _remove_line(lines: list[str], filename: str) -> bool:
        before = len(lines)
        lines[:] = [x for x in lines if f"]({filename})" not in x]
        return len(lines) != before
