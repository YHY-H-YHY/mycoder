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


# MCP (ch07): project-level server list; the user level is the mcp_servers section of
# user_config_path(). Server stderr goes to one log file per server.
def project_mcp_config_path(root: Path) -> Path:
    return root / ".mycoder.yaml"


def mcp_logs_dir() -> Path:
    return logs_dir() / "mcp"


# Project instructions and automatic notes (ch09).
INSTRUCTIONS_FILE = "MYCODER.md"


def project_memory_dir(root: Path) -> Path:
    return root / ".mycoder" / "memory"


def user_memory_dir() -> Path:
    return mycoder_home() / "memory"
