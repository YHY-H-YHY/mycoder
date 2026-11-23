"""Per-session context state that lives across turns (ch08 F1 / F9)."""

from __future__ import annotations

import secrets
import time
from pathlib import Path

from mycoder.context.limits import COMPACT_RESERVE_TOKENS, MAX_AUTO_FAILURES, RECENT_FILES_MAX
from mycoder.context.tokens import TokenEstimator


def new_session_id(now: float | None = None) -> str:
    """``<unix seconds>-<8 hex>``: sortable by start time, unique within one second."""
    stamp = int(time.time() if now is None else now)
    return f"{stamp}-{secrets.token_hex(4)}"


def sessions_root(root: Path) -> Path:
    return root / ".mycoder" / "sessions"


class SessionRuntime:
    """One per session: the session id, token estimator, compaction circuit breaker and the
    recently touched files. Mode switches never touch it."""

    def __init__(self, root: Path, session_id: str | None = None) -> None:
        self.root = root
        self.session_id = session_id or new_session_id()
        self.estimator = TokenEstimator()
        self.auto_failures = 0
        self.auto_disabled = False
        self._recent: dict[Path, int] = {}
        self._tick = 0

    @property
    def session_dir(self) -> Path:
        """Only the path; it is created on the first write."""
        return sessions_root(self.root) / self.session_id

    @property
    def tool_results_dir(self) -> Path:
        return self.session_dir / "tool-results"

    # ---- recent files (F6-1) ----

    def touch_file(self, path: Path) -> None:
        self._tick += 1
        self._recent.pop(path, None)
        self._recent[path] = self._tick

    def recent_files(self, limit: int = RECENT_FILES_MAX) -> list[Path]:
        """Most recently touched first."""
        ordered = sorted(self._recent, key=self._recent.__getitem__, reverse=True)
        return ordered[:limit]

    # ---- automatic compaction and its circuit breaker (F5-1 / F5-7) ----

    @staticmethod
    def threshold(window: int) -> int:
        return window - COMPACT_RESERVE_TOKENS

    def should_auto_compact(self, estimate: int, window: int) -> bool:
        return not self.auto_disabled and estimate >= self.threshold(window)

    def record_auto_failure(self) -> bool:
        """Count a failed automatic compaction; True when this one trips the breaker."""
        self.auto_failures += 1
        if self.auto_failures >= MAX_AUTO_FAILURES and not self.auto_disabled:
            self.auto_disabled = True
            return True
        return False

    def record_success(self, manual: bool) -> None:
        self.auto_failures = 0
        if manual:
            self.auto_disabled = False
