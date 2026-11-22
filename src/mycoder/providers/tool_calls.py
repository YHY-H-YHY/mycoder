"""Assemble streamed OpenAI-style ``delta.tool_calls`` fragments into whole tool calls."""

from __future__ import annotations

from typing import Any

from mycoder.providers.base import ToolCall


class ToolCallAccumulator:
    """Merges fragments by ``index``. ``function.arguments`` pieces are concatenated in arrival
    order. ``id`` and ``function.name`` pieces are concatenated too (the spec allows them to be
    split), except that a piece equal to the value collected so far is ignored, because some
    servers repeat the full id / name in every chunk.

    Fragments without ``index`` (some compatible servers omit it) open a new slot when they
    carry an unseen ``id`` and otherwise extend the most recent slot.
    """

    def __init__(self) -> None:
        self._slots: dict[int, dict[str, str]] = {}
        self._ids: set[str] = set()
        self._last: int | None = None

    def feed(self, fragments: Any) -> None:
        if not isinstance(fragments, list):
            return
        for frag in fragments:
            if isinstance(frag, dict):
                self._feed_one(frag)

    def _feed_one(self, frag: dict[str, Any]) -> None:
        call_id = frag.get("id") if isinstance(frag.get("id"), str) else ""
        index = frag.get("index")
        if not isinstance(index, int) or isinstance(index, bool):
            if (call_id and call_id not in self._ids) or self._last is None:
                index = max(self._slots, default=-1) + 1
            else:
                index = self._last
        slot = self._slots.setdefault(index, {"id": "", "name": "", "arguments": ""})
        self._last = index

        if call_id:
            _merge(slot, "id", call_id)
            self._ids.add(call_id)
        function = frag.get("function")
        if isinstance(function, dict):
            name = function.get("name")
            if isinstance(name, str) and name:
                _merge(slot, "name", name)
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                slot["arguments"] += arguments

    def has_calls(self) -> bool:
        return bool(self._slots)

    def result(self) -> tuple[ToolCall, ...]:
        return tuple(
            ToolCall(
                id=slot["id"] or f"call_{index}",
                name=slot["name"],
                arguments=slot["arguments"] if slot["arguments"].strip() else "{}",
            )
            for index, slot in sorted(self._slots.items())
        )


def _merge(slot: dict[str, str], key: str, piece: str) -> None:
    if slot[key] != piece:
        slot[key] += piece
