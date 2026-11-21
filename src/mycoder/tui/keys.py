"""Make Alt+Enter distinguishable from Enter in Textual.

Terminals without the kitty keyboard protocol (including Windows Terminal in its default
mode) send Alt+Enter as ESC followed by CR. Textual's XTermParser only adds the ``alt+``
prefix to single-character key names, so ESC+CR is reported as a plain ``enter`` and the
modifier is lost. This patch reports that sequence as ``alt+enter``; every other key is
left untouched. Terminals that do speak the kitty protocol already report ``alt+enter``.
"""

from __future__ import annotations

from collections.abc import Iterable

from textual import events
from textual._xterm_parser import XTermParser

_ENTER_SEQUENCES = ("\r", "\n")
_installed = False


def install_alt_enter_support() -> None:
    global _installed
    if _installed:
        return
    original = XTermParser._sequence_to_key_events

    def patched(self: XTermParser, sequence: str, alt: bool = False) -> Iterable[events.Key]:
        if alt and sequence in _ENTER_SEQUENCES:
            yield events.Key("alt+enter", None)
            return
        yield from original(self, sequence, alt=alt)

    XTermParser._sequence_to_key_events = patched  # type: ignore[method-assign]
    _installed = True
