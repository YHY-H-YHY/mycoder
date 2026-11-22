"""Filesystem locations used by mycoder."""

from __future__ import annotations

from pathlib import Path

LOCAL_CONFIG_NAME = "mycoder.yaml"


def mycoder_home() -> Path:
    return Path.home() / ".mycoder"


def user_config_path() -> Path:
    return mycoder_home() / "config.yaml"


def local_config_path(cwd: Path) -> Path:
    return cwd / LOCAL_CONFIG_NAME


def find_config(cwd: Path) -> Path | None:
    """The config file to use: ./mycoder.yaml first, then ~/.mycoder/config.yaml."""
    for candidate in (local_config_path(cwd), user_config_path()):
        if candidate.is_file():
            return candidate
    return None


def logs_dir() -> Path:
    return mycoder_home() / "logs"


# Permission settings (ch06): user, project and local layers.
def user_settings_path() -> Path:
    return mycoder_home() / "settings.yaml"


def project_settings_path(root: Path) -> Path:
    return root / ".mycoder" / "settings.yaml"


def local_settings_path(root: Path) -> Path:
    return root / ".mycoder" / "settings.local.yaml"
