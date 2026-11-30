"""Per-recipient mailbox files (ch15 F26/F27): ``mailbox/<agent_id>.json``."""

from __future__ import annotations

import contextlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from mycoder.team.filelock import file_lock
from mycoder.team.store import atomic_write_json

log = logging.getLogger("mycoder.team")

SUMMARY_MAX = 80


class MessageType(StrEnum):
    TEXT = "text"
    SHUTDOWN_REQUEST = "shutdown_request"
    SHUTDOWN_RESPONSE = "shutdown_response"
    PLAN_APPROVAL_REQUEST = "plan_approval_request"
    PLAN_APPROVAL_RESPONSE = "plan_approval_response"


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Message:
    from_: str
    text: str
    timestamp: str = ""
    read: bool = False
    type: MessageType = MessageType.TEXT
    request_id: str = ""
    approve: bool | None = None

    @property
    def summary(self) -> str:
        first = self.text.strip().splitlines()[0] if self.text.strip() else ""
        return first if len(first) <= SUMMARY_MAX else first[:SUMMARY_MAX] + "…"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"from": self.from_, "text": self.text,
                               "timestamp": self.timestamp, "read": self.read,
                               "summary": self.summary}
        if self.type is not MessageType.TEXT:
            out["type"] = self.type.value
            if self.request_id:
                out["requestId"] = self.request_id
            out["approve"] = self.approve
        return out

    @classmethod
    def from_dict(cls, d: Any) -> Message:
        if not isinstance(d, dict):
            raise ValueError("message is not an object")
        try:
            kind = MessageType(d.get("type") or "text")
        except ValueError:
            kind = MessageType.TEXT
        approve = d.get("approve")
        return cls(from_=str(d.get("from") or ""), text=str(d.get("text") or ""),
                   timestamp=str(d.get("timestamp") or ""), read=d.get("read") is True,
                   type=kind, request_id=str(d.get("requestId") or ""),
                   approve=approve if isinstance(approve, bool) else None)


class Mailbox:
    """One JSON array per recipient, read-modify-written under its own lock file."""

    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)

    def path(self, agent_id: str) -> Path:
        return self.dir / f"{agent_id}.json"

    def _lock(self, agent_id: str) -> Path:
        return self.dir / f"{agent_id}.lock"

    def exists(self) -> bool:
        return self.dir.is_dir()

    def _load(self, agent_id: str) -> list[Message]:
        path = self.path(agent_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                raise ValueError("not an array")
            return [Message.from_dict(m) for m in raw]
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            log.warning("mailbox %s unreadable (%s), kept as .bad", agent_id, type(e).__name__)
            with contextlib.suppress(OSError):
                os.replace(path, path.with_name(path.name + ".bad"))
            return []

    def _save(self, agent_id: str, messages: list[Message]) -> None:
        atomic_write_json(self.path(agent_id), [m.to_dict() for m in messages])

    async def write(self, agent_id: str, msg: Message) -> Message:
        if not msg.timestamp:
            msg.timestamp = now_iso()
        msg.read = False
        self.dir.mkdir(parents=True, exist_ok=True)
        async with file_lock(self._lock(agent_id)):
            messages = self._load(agent_id)
            messages.append(msg)
            self._save(agent_id, messages)
        log.info("mail -> %s (%s, %d chars)", agent_id, msg.type.value, len(msg.text))
        return msg

    async def read(self, agent_id: str) -> list[Message]:
        if not self.path(agent_id).exists():
            return []
        async with file_lock(self._lock(agent_id)):
            return self._load(agent_id)

    async def read_unread(self, agent_id: str) -> tuple[list[int], list[Message]]:
        messages = await self.read(agent_id)
        pairs = [(i, m) for i, m in enumerate(messages) if not m.read]
        return [i for i, _ in pairs], [m for _, m in pairs]

    async def mark_read(self, agent_id: str, indices: list[int]) -> None:
        if not indices or not self.path(agent_id).exists():
            return
        async with file_lock(self._lock(agent_id)):
            messages = self._load(agent_id)
            for i in indices:
                if 0 <= i < len(messages):
                    messages[i].read = True
            self._save(agent_id, messages)

    async def take_unread(self, agent_id: str) -> list[Message]:
        """Read every unread message and mark it read, in one locked step."""
        if not self.path(agent_id).exists():
            return []
        async with file_lock(self._lock(agent_id)):
            messages = self._load(agent_id)
            unread = [m for m in messages if not m.read]
            if unread:
                for m in unread:
                    m.read = True
                self._save(agent_id, messages)
        return [Message(m.from_, m.text, m.timestamp, False, m.type, m.request_id, m.approve)
                for m in unread]

    def has_unread(self, agent_id: str) -> bool:
        """A lock-free peek; a concurrent write at worst makes this one poll late."""
        try:
            raw = json.loads(self.path(agent_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(raw, list) and any(
            isinstance(m, dict) and m.get("read") is not True for m in raw)
