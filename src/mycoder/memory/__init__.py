"""Automatic notes (ch09): long-term memory kept by the model in two levels."""

from mycoder.memory.manager import INDEX_MAX_BYTES, TRUNCATED, MemoryManager, truncate_index
from mycoder.memory.prompts import MEMORY_KEYWORDS, has_memory_signal, parse_actions
from mycoder.memory.store import INDEX_NAME, MemoryStore
from mycoder.memory.types import Level, NoteType, UpdateAction

__all__ = [
    "INDEX_MAX_BYTES",
    "INDEX_NAME",
    "MEMORY_KEYWORDS",
    "TRUNCATED",
    "Level",
    "MemoryManager",
    "MemoryStore",
    "NoteType",
    "UpdateAction",
    "has_memory_signal",
    "parse_actions",
    "truncate_index",
]
