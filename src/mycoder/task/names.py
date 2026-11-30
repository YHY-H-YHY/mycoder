"""Agent name <-> id registry (ch15 F24): shared by background tasks and team members.
A later registration of the same name takes it over."""

from __future__ import annotations

import threading


class AgentNameRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_name: dict[str, str] = {}
        self._by_id: dict[str, str] = {}

    def register(self, name: str, agent_id: str) -> None:
        name, agent_id = name.strip(), agent_id.strip()
        if not name or not agent_id:
            return
        with self._lock:
            old_id = self._by_name.get(name)
            if old_id is not None and self._by_id.get(old_id) == name:
                del self._by_id[old_id]
            old_name = self._by_id.get(agent_id)
            if old_name is not None and self._by_name.get(old_name) == agent_id:
                del self._by_name[old_name]
            self._by_name[name] = agent_id
            self._by_id[agent_id] = name

    def unregister(self, name: str) -> None:
        with self._lock:
            agent_id = self._by_name.pop(name.strip(), None)
            if agent_id is not None and self._by_id.get(agent_id) == name.strip():
                del self._by_id[agent_id]

    def unregister_id(self, agent_id: str) -> None:
        with self._lock:
            name = self._by_id.pop(agent_id.strip(), None)
            if name is not None and self._by_name.get(name) == agent_id.strip():
                del self._by_name[name]

    def resolve(self, name_or_id: str) -> str | None:
        key = name_or_id.strip()
        with self._lock:
            if key in self._by_name:
                return self._by_name[key]
            return key if key in self._by_id else None

    def name_of(self, agent_id: str) -> str | None:
        with self._lock:
            return self._by_id.get(agent_id.strip())

    def items(self) -> dict[str, str]:
        with self._lock:
            return dict(self._by_name)
