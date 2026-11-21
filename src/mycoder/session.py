"""Session data and on-disk persistence (one JSON file per session)."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from mycoder.providers.base import ChatMessage

FORMAT_VERSION = 1


def now() -> datetime:
    return datetime.now().astimezone()


@dataclass
class SessionMessage:
    role: Literal["user", "assistant"]
    content: str
    thinking_seconds: float | None = None
    interrupted: bool = False


@dataclass
class Session:
    id: str
    provider: str
    created_at: datetime
    updated_at: datetime
    messages: list[SessionMessage] = field(default_factory=list)

    def to_chat_messages(self) -> list[ChatMessage]:
        return [ChatMessage(m.role, m.content) for m in self.messages]

    def summary(self, width: int = 30) -> str:
        for m in self.messages:
            if m.role == "user":
                text = " ".join(m.content.split())
                return text if len(text) <= width else text[:width] + "…"
        return "(空会话)"


@dataclass(frozen=True)
class SessionInfo:
    session: Session
    path: Path


def _to_dict(session: Session) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    for m in session.messages:
        if m.role == "user":
            messages.append({"role": "user", "content": m.content})
        else:
            messages.append({
                "role": "assistant",
                "content": m.content,
                "thinking_seconds": m.thinking_seconds,
                "interrupted": m.interrupted,
            })
    return {
        "version": FORMAT_VERSION,
        "id": session.id,
        "provider": session.provider,
        "created_at": session.created_at.isoformat(),
        "updated_at": session.updated_at.isoformat(),
        "messages": messages,
    }


def _from_dict(data: Any) -> Session:
    if not isinstance(data, dict):
        raise ValueError("session file is not an object")
    if data.get("version") != FORMAT_VERSION:
        raise ValueError(f"unsupported session version: {data.get('version')!r}")
    try:
        messages = []
        for raw in data["messages"]:
            role = raw["role"]
            if role not in ("user", "assistant"):
                raise ValueError(f"bad role: {role!r}")
            content = raw["content"]
            if not isinstance(content, str):
                raise ValueError("content must be a string")
            seconds = raw.get("thinking_seconds")
            messages.append(SessionMessage(
                role=role,
                content=content,
                thinking_seconds=float(seconds) if seconds is not None else None,
                interrupted=bool(raw.get("interrupted", False)),
            ))
        return Session(
            id=str(data["id"]),
            provider=str(data["provider"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            messages=messages,
        )
    except (KeyError, TypeError) as e:
        raise ValueError(f"malformed session file: {e}") from None


class SessionStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)

    def new_session(self, provider: str) -> Session:
        stamp = now()
        sid = f"{stamp:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        return Session(id=sid, provider=provider, created_at=stamp, updated_at=stamp)

    def path_for(self, session: Session) -> Path:
        return self.directory / f"{session.id}.json"

    def save(self, session: Session) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.path_for(session)
        tmp = target.with_name(target.name + ".tmp")
        text = json.dumps(_to_dict(session), ensure_ascii=False, indent=2)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)

    def _load_all(self) -> tuple[list[SessionInfo], list[str]]:
        items: list[SessionInfo] = []
        bad: list[str] = []
        if not self.directory.is_dir():
            return items, bad
        for path in self.directory.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                items.append(SessionInfo(_from_dict(data), path))
            except Exception:  # noqa: BLE001 - any unreadable file is skipped
                bad.append(path.name)
        items.sort(key=lambda i: i.session.updated_at, reverse=True)
        return items, sorted(bad)

    def list_recent(self, limit: int = 20) -> tuple[list[SessionInfo], list[str]]:
        items, bad = self._load_all()
        return items[:limit], bad

    def latest(self) -> tuple[Session | None, list[str]]:
        items, bad = self._load_all()
        return (items[0].session if items else None), bad
