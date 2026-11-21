"""Start-up banner: YHY block letters, app name/version and working directory."""

from __future__ import annotations

from pathlib import Path

from rich.text import Text

YHY_ART = "\n".join([
    "██╗   ██╗██╗  ██╗██╗   ██╗",
    "╚██╗ ██╔╝██║  ██║╚██╗ ██╔╝",
    " ╚████╔╝ ███████║ ╚████╔╝",
    "  ╚██╔╝  ██╔══██║  ╚██╔╝",
    "   ██║   ██║  ██║   ██║",
    "   ╚═╝   ╚═╝  ╚═╝   ╚═╝",
])


def banner_text(version: str, cwd: Path) -> Text:
    text = Text()
    text.append(YHY_ART, style="bold cyan")
    text.append("\n\n")
    text.append(f"mycoder v{version}", style="bold")
    text.append("\n")
    text.append(f"cwd: {cwd}", style="dim")
    return text
