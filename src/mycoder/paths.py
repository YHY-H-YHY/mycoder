"""Filesystem locations used by mycoder (all under ~/.mycoder)."""

from __future__ import annotations

from pathlib import Path


def mycoder_home() -> Path:
    return Path.home() / ".mycoder"


def config_path() -> Path:
    return mycoder_home() / "config.yaml"


def sessions_dir() -> Path:
    return mycoder_home() / "sessions"


def logs_dir() -> Path:
    return mycoder_home() / "logs"
