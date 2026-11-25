"""Append-only writer of a session's ``conversation.jsonl`` (ch09 F10-F15)."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, BinaryIO

from mycoder.providers.base import ChatMessage
from mycoder.session.codec import compact_marker, encode

log = logging.getLogger("mycoder.session")

ARCHIVE_NAME = "conversation.jsonl"


def _dumps(line: dict[str, Any]) -> bytes:
    return (json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class SessionWriter:
    """Created lazily: the directory and file appear with the first write. Each segment is
    serialized first and written with one write + flush + fsync under a lock, so lines from
    concurrent callers never interleave. Write errors are logged, never raised (F15)."""

    def __init__(self, path: Path, model: str, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self.model = model
        self._clock = clock
        self._lock = threading.Lock()
        self._file: BinaryIO | None = None
        self._first = False  # the next line is the first of the file
        self._closed = False

    def append(self, messages: Sequence[ChatMessage]) -> None:
        """Conversation.on_commit: one committed segment."""
        if messages:
            self._write(encode(messages, int(self._clock())))

    def compacted(self, messages: Sequence[ChatMessage]) -> None:
        """Conversation.on_replace: a compaction marker, then the whole new history."""
        ts = int(self._clock())
        self._write([compact_marker(ts), *encode(messages, ts)])

    def _open(self) -> BinaryIO:
        if self._file is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "ab")  # noqa: SIM115 (kept open for the session)
            self._first = self._file.tell() == 0
            if not self._first and not self._ends_with_newline():
                self._file.write(b"\n")  # a crash left half a line: never glue onto it

        return self._file

    def _ends_with_newline(self) -> bool:
        with open(self.path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) == b"\n"

    def _write(self, lines: list[dict[str, Any]]) -> None:
        if not lines:
            return
        with self._lock:
            if self._closed:
                return
            try:
                f = self._open()
                if self._first and "role" in lines[0]:
                    lines[0] = {**lines[0], "model": self.model}
                data = b"".join(_dumps(line) for line in lines)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
                self._first = False
            except OSError as e:
                log.warning("session archive write failed (%s), %d line(s) lost",
                            type(e).__name__, len(lines))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._file is not None:
                try:
                    self._file.close()
                except OSError:
                    pass
                self._file = None

    def __enter__(self) -> SessionWriter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
