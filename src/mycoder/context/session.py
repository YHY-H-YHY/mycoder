"""Per-session context state that lives across turns (ch08 F1 / F9)."""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from pathlib import Path

from mycoder.context.limits import COMPACT_RESERVE_TOKENS, MAX_AUTO_FAILURES, RECENT_FILES_MAX
from mycoder.context.tokens import TokenEstimator
from mycoder.hook.model import HookState
from mycoder.skills.active import ActiveSkills

SESSION_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")


def new_session_id(now: datetime | None = None) -> str:
    """``YYYYMMDD-HHMMSS-xxxx`` (local start time + 4 hex, ch09 F9): readable, sortable by
    start time, unique within one second."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(2)}"


def parse_session_time(session_id: str) -> datetime | None:
    """The start time encoded in a new-format id; None for older formats or bad dates."""
    if not SESSION_ID_RE.match(session_id):
        return None
    try:
        return datetime.strptime(session_id[:15], "%Y%m%d-%H%M%S")
    except ValueError:
        return None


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
        self.turns_completed = 0  # turns that ended normally (ch09 F30)
        # ch11 F10: activated Skills belong to the session; /clear and /resume make a new
        # runtime, so they start empty.
        self.active_skills = ActiveSkills()
        # ch12 F25 / F19: the only_once record and the hook prompt queue, per session.
        self.hooks = HookState()
        # ch13 F18: <task-notification> blocks waiting for the next request's reminder.
        self.notifications: list[str] = []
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
