"""Layer 1: move oversized tool results out of the context (ch08 F4).

The replacement message is created once, before the results enter the history, and is never
rewritten, so every later request sends the same bytes (the preview is frozen, N3).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from mycoder.context.limits import (
    MESSAGE_RESULTS_MAX_BYTES,
    PREVIEW_MAX_BYTES,
    PREVIEW_MAX_LINES,
    TOOL_RESULT_MAX_BYTES,
)
from mycoder.providers.base import ChatMessage

log = logging.getLogger("mycoder.context")

SAVED_NOTE = "[结果过大（{size} 字节），完整内容已保存到 {path}，可用 read_file 分段读取]"
UNSAVED_NOTE = "[结果过大（{size} 字节），完整结果未能保存，以上仅为截断预览]"
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")
# Upper bound of a replacement message: the preview plus the note with its path.
_REPLACEMENT_BUDGET = PREVIEW_MAX_BYTES + 512


@dataclass(frozen=True)
class OffloadOutcome:
    messages: list[ChatMessage]
    offloaded: int = 0  # results replaced by a preview (saved or not)
    bytes: int = 0  # their original total size


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def make_preview(content: str) -> str:
    """The first 20 lines, then at most 2048 UTF-8 bytes (never splitting a character)."""
    head = "\n".join(content.split("\n")[:PREVIEW_MAX_LINES])
    data = head.encode("utf-8")
    if len(data) > PREVIEW_MAX_BYTES:
        head = data[:PREVIEW_MAX_BYTES].decode("utf-8", errors="ignore")
    return head


def _file_name(call_id: str | None, index: int) -> str:
    name = _UNSAFE.sub("_", call_id or "")
    return name or f"result-{index}"


def _replace(m: ChatMessage, index: int, results_dir: Path) -> ChatMessage:
    size = _size(m.content)
    path = results_dir / _file_name(m.tool_call_id, index)
    try:
        results_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(m.content, encoding="utf-8", newline="")
        note = SAVED_NOTE.format(size=size, path=path)
    except OSError as e:
        log.warning("tool result offload failed: %s", type(e).__name__)
        note = UNSAVED_NOTE.format(size=size)
    return ChatMessage("tool", f"{make_preview(m.content)}\n…\n{note}",
                       tool_call_id=m.tool_call_id)


def offload_results(messages: list[ChatMessage], results_dir: Path) -> OffloadOutcome:
    """Replace oversized tool results with frozen previews; other messages pass through.

    ``messages`` are the tool results of one model reply. First every result over 50000
    bytes is offloaded; then, while the reply's results together exceed 200000 bytes, the
    largest remaining ones are offloaded too.
    """
    out = list(messages)
    sizes = [_size(m.content) if m.role == "tool" else 0 for m in out]
    chosen = {i for i, s in enumerate(sizes) if s > TOOL_RESULT_MAX_BYTES}
    total = sum(_REPLACEMENT_BUDGET if i in chosen else s for i, s in enumerate(sizes))
    for i in sorted(range(len(out)), key=lambda k: sizes[k], reverse=True):
        if total <= MESSAGE_RESULTS_MAX_BYTES:
            break
        if i in chosen or sizes[i] == 0:
            continue
        chosen.add(i)
        total -= sizes[i] - _REPLACEMENT_BUDGET
    for i in sorted(chosen):
        out[i] = _replace(out[i], i, results_dir)
    return OffloadOutcome(out, len(chosen), sum(sizes[i] for i in chosen))
