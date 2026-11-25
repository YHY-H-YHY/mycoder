"""ChatMessage <-> JSONL archive lines (ch09 F11).

One user / assistant message per line; consecutive tool results become one ``tool`` line
with a ``tool_results`` array. A ``{"type": "compact"}`` line marks a compaction.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from mycoder.providers.base import ChatMessage, ToolCall

COMPACT_TYPE = "compact"


def compact_marker(ts: int) -> dict[str, Any]:
    return {"type": COMPACT_TYPE, "ts": ts}


def encode(messages: Sequence[ChatMessage], ts: int) -> list[dict[str, Any]]:
    lines: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            result = {"tool_call_id": m.tool_call_id or "", "content": m.content}
            last = lines[-1] if lines else None
            if last is not None and last["role"] == "tool":
                last["tool_results"].append(result)
            else:
                lines.append({"role": "tool", "tool_results": [result], "ts": ts})
            continue
        line: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.tool_calls:
            line["tool_calls"] = [{"id": c.id, "name": c.name, "arguments": c.arguments}
                                  for c in m.tool_calls]
        if m.reasoning:
            line["reasoning"] = m.reasoning
        line["ts"] = ts
        lines.append(line)
    return lines


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def decode_line(line: dict[str, Any]) -> list[ChatMessage] | None:
    """Messages of one message line; None for markers and malformed lines."""
    if "type" in line:
        return None
    role = line.get("role")
    if role == "tool":
        results = line.get("tool_results")
        if not isinstance(results, list) or not results:
            return None
        out: list[ChatMessage] = []
        for r in results:
            if not isinstance(r, dict):
                return None
            call_id, content = _str(r.get("tool_call_id")), _str(r.get("content"))
            if call_id is None or content is None:
                return None
            out.append(ChatMessage("tool", content, tool_call_id=call_id))
        return out
    if role not in ("user", "assistant"):
        return None
    content = line.get("content", "")
    if not isinstance(content, str):
        return None
    calls: list[ToolCall] = []
    raw_calls = line.get("tool_calls") or []
    if role == "assistant":
        if not isinstance(raw_calls, list):
            return None
        for c in raw_calls:
            if not isinstance(c, dict):
                return None
            cid, name, args = _str(c.get("id")), _str(c.get("name")), _str(c.get("arguments"))
            if cid is None or name is None or args is None:
                return None
            calls.append(ToolCall(cid, name, args))
    reasoning = _str(line.get("reasoning")) if role == "assistant" else None
    return [ChatMessage(role, content, tool_calls=tuple(calls), reasoning=reasoning or None)]


def decode(lines: Iterable[dict[str, Any]]) -> list[ChatMessage]:
    out: list[ChatMessage] = []
    for line in lines:
        messages = decode_line(line)
        if messages:
            out.extend(messages)
    return out
