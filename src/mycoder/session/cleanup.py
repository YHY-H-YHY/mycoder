"""Removing sessions older than 30 days (ch09 F23/F24)."""

from __future__ import annotations

import logging
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from mycoder.context.session import parse_session_time

log = logging.getLogger("mycoder.session")

MAX_AGE = timedelta(days=30)


def clean_expired(sessions_dir: Path, now: datetime | None = None,
                  max_age: timedelta = MAX_AGE) -> int:
    """Delete new-format session directories whose id time is older than ``max_age``.
    Older id formats are never touched. Returns how many were removed."""
    now = now or datetime.now()
    try:
        children = list(sessions_dir.iterdir())
    except OSError:
        return 0
    removed = 0
    for child in children:
        started = parse_session_time(child.name)
        if started is None or now - started <= max_age or not child.is_dir():
            continue
        try:
            shutil.rmtree(child)
            removed += 1
        except OSError as e:
            log.warning("could not remove expired session %s (%s)", child.name,
                        type(e).__name__)
    if removed:
        log.info("expired sessions removed: %d", removed)
    return removed
