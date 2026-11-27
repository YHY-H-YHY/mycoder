"""What a command may do to the interface (ch10 F28). The TUI app implements this; tests
use a plain fake. Nothing here depends on a UI framework."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from mycoder.hook import HookRule
from mycoder.permission import Mode
from mycoder.skills import Skill


class UI(Protocol):
    def notice(self, text: str) -> None:
        """Show an informational line in the chat."""

    def is_busy(self) -> bool:
        """A reply or compaction is running."""

    def current_mode(self) -> Mode: ...

    def set_permission_mode(self, mode: Mode, notice: str | None = None) -> None:
        """Switch mode; ``notice`` replaces the default mode notice."""

    def send_prompt(self, shown: str, text: str) -> None:
        """Add ``text`` as a user message (shown as ``shown``) and start a reply."""

    def usage(self) -> tuple[int, int]:
        """(input, output) tokens used in this session."""

    def model_name(self) -> str: ...

    def work_dir(self) -> Path: ...

    def tool_count(self) -> int: ...

    def memory_files(self) -> list[tuple[str, list[str]]]:
        """[(group title, entries)] of loaded instruction files and note files."""

    def memory_count(self) -> int:
        """Notes listed in the memory indexes."""

    def session_id(self) -> str: ...

    def session_path(self) -> Path:
        """The session's conversation.jsonl (may not exist yet)."""

    def exit_app(self) -> None:
        """Cancel any running reply and exit."""

    def compact(self) -> None: ...

    def open_resume(self) -> None: ...

    def new_session(self) -> str:
        """End this session, start a new one; returns the new session id."""

    # ---- Skills (ch11) ----

    def run_skill(self, name: str, args: str) -> None:
        """Run a Skill: inline (activate + send) or fork (sub-conversation)."""

    def skills(self) -> list[Skill]:
        """The Skill catalog, sorted by name."""

    def active_skills(self) -> list[str]:
        """Names of the Skills active in this session."""

    # ---- hooks (ch12) ----

    def hook_rules(self) -> list[HookRule]:
        """Loaded hooks, in dispatch order (project file first)."""

    def hook_sources(self) -> list[Path]:
        """The hooks.yaml files that were read."""
