"""Note types, levels and the operations the model may ask for (ch09 F25-F28, F32)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class NoteType(str, Enum):
    USER_PREFERENCE = "user_preference"
    CORRECTION_FEEDBACK = "correction_feedback"
    PROJECT_KNOWLEDGE = "project_knowledge"
    REFERENCE_MATERIAL = "reference_material"


class Level(str, Enum):
    PROJECT = "project"
    USER = "user"


ACTIONS = ("create", "update", "delete")
SLUG_RE = re.compile(r"^[a-z0-9_]{1,60}$")
FILENAME_RE = re.compile(
    r"^(user_preference|correction_feedback|project_knowledge|reference_material)"
    r"_[a-z0-9_]{1,60}\.md$")


def note_filename(note_type: NoteType, slug: str) -> str:
    return f"{note_type.value}_{slug}.md"


def type_of(filename: str) -> NoteType | None:
    for t in NoteType:
        if filename.startswith(t.value + "_"):
            return t
    return None


@dataclass(frozen=True)
class UpdateAction:
    action: str  # create / update / delete
    level: Level
    type: NoteType | None = None  # create only
    title: str = ""
    slug: str = ""  # create only
    description: str = ""
    content: str = ""
    filename: str = ""  # update / delete
