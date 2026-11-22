"""Built-in dangerous command blacklist (spec F1, N1).

A heuristic last line of defence, not a complete list. It has no loading entry point: no
setting, rule or mode (bypassPermissions included) can change or disable it.
"""

from __future__ import annotations

import re

_SNIPPET_MAX = 60

# Path targets that must never be deleted recursively.
_WIN_ROOT = r"[a-z]:[\\/]?\*?"  # C:  C:\  C:/  C:\*
_WIN_SYSTEM = r"[a-z]:[\\/](?:windows|users|program files(?: \(x86\))?|programdata)[\\/]?\*?"
_WIN_HOME = (r"(?:~|\$home|\$env:userprofile|\$env:systemroot|\$env:windir"
             r"|%userprofile%|%systemroot%)[\\/]?\*?")
_WIN_TARGET = rf"[\"']?(?:{_WIN_SYSTEM}|{_WIN_ROOT}|{_WIN_HOME})[\"']?"
_END = r"(?=\s|$|;|&|\|)"
_START = r"(?:^|[;&|(\s])"

_PS_REMOVE = r"(?:remove-item|rm|del|ri|rd|rmdir|erase)"
_PS_RECURSE = r"-r(?:ecurse)?\b"

_PATTERNS: tuple[re.Pattern[str], ...] = tuple(re.compile(p, re.IGNORECASE) for p in (
    # PowerShell recursive delete of a drive root, home or system directory, with the
    # target before or after -Recurse.
    rf"{_START}{_PS_REMOVE}\s+(?:[^;&|]*\s)?{_WIN_TARGET}{_END}[^;&|]*\s{_PS_RECURSE}",
    rf"{_START}{_PS_REMOVE}\s+[^;&|]*{_PS_RECURSE}[^;&|]*\s{_WIN_TARGET}{_END}",
    # cmd: rd /s, rmdir /s, del /s on a root or system directory (switches before or after).
    rf"{_START}(?:rd|rmdir|del|erase)\s+(?:[^;&|]*\s)?/s\b[^;&|]*\s{_WIN_TARGET}{_END}",
    rf"{_START}(?:rd|rmdir|del|erase)\s+{_WIN_TARGET}\s+(?:[^;&|]*\s)?/s\b",
    # Unix: rm -rf / ~ $HOME /*
    rf"{_START}(?:sudo\s+)?rm\s+(?:-[a-z-]+\s+)*-[a-z]*r[a-z]*\s+(?:-[a-z-]+\s+)*"
    r"[\"']?(?:/\*?|~/?\*?|\$home/?\*?)[\"']?(?=\s|$|;|&|\|)",
    # Formatting and wiping disks.
    rf"{_START}format(?:\.com)?\s+[a-z]:",
    r"\b(?:format-volume|clear-disk|initialize-disk|diskpart)\b",
    r"\bmkfs(?:\.\w+)?\b",
    r"\bdd\b[^;&|]*\bof=/dev/",
    r">\s*/dev/(?:sd|hd|nvme|disk)",
    # Fork bomb.
    r":\s*\(\s*\)\s*\{[^}]*:\s*\|\s*:\s*&[^}]*\}\s*;\s*:",
    # System damage.
    r"\breg(?:\.exe)?\s+delete\s+(?:hklm|hkcr|hkey_local_machine|hkey_classes_root)\b",
    r"\bremove-item\b[^;&|]*\b(?:hklm|hkcr):",
    r"\bbcdedit\b",
    r"\bvssadmin\b[^;&|]*\bdelete\s+shadows\b",
    r"\bwmic\b[^;&|]*\bshadowcopy\b[^;&|]*\bdelete\b",
    r"\bcipher(?:\.exe)?\s+/w\b",
    r"\bchmod\s+-R\s+0?777\s+/(?=\s|$)",
    r"\bchown\s+-R\s+\S+\s+/(?=\s|$)",
    # Shutting down or restarting the machine.
    r"\b(?:stop-computer|restart-computer)\b",
    r"(?:^|[;&|(])\s*(?:sudo\s+)?shutdown(?:\.exe)?(?=\s|$)",  # only as the command itself
))


def match_blacklist(command: str) -> str | None:
    """The matching fragment if ``command`` hits the blacklist, else None."""
    for pattern in _PATTERNS:
        match = pattern.search(command)
        if match:
            snippet = " ".join(match.group(0).split())
            if len(snippet) > _SNIPPET_MAX:
                snippet = snippet[:_SNIPPET_MAX] + "…"
            return snippet
    return None
