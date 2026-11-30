"""Worktree names (ch14 F1/F2): strict checks so model input cannot escape the directory."""

from __future__ import annotations

import re

MAX_SLUG = 64
SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class SlugError(ValueError):
    """Why a name was rejected; the message is shown to the user / model."""


def validate_slug(name: str) -> None:
    """Raise SlugError unless ``name`` is a safe Worktree name."""
    if not isinstance(name, str) or not name:
        raise SlugError("名字不能为空")
    if len(name) > MAX_SLUG:
        raise SlugError(f"名字过长（{len(name)} 个字符，上限 {MAX_SLUG}）")
    for segment in name.split("/"):
        if not segment:
            raise SlugError(f"名字不合法：{name!r}（不能有空的路径段，例如 // 或开头、结尾的 /）")
        if segment in (".", ".."):
            raise SlugError(f"名字不合法：{name!r}（不能包含 . 或 .. 路径段）")
        if not SEGMENT_RE.fullmatch(segment):
            raise SlugError(f"名字不合法：{name!r}（每段只能包含字母、数字、.、_、-）")


def flat_slug(name: str) -> str:
    """The directory / branch form: nested names use ``+`` instead of ``/``."""
    return name.replace("/", "+")
