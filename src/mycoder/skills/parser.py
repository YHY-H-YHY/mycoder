"""Parsing one Skill file: YAML frontmatter + Markdown SOP (ch11 F1/F4)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from mycoder.skills.model import NAME_RE, ExecMode, ForkContext, Skill, Tier

MAX_SKILL_BYTES = 256 * 1024


class SkillParseError(Exception):
    """Why a Skill file was skipped; the message is shown to the user."""


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """``(meta, body)``. The first line must be ``---``; the frontmatter ends at the next
    line that is exactly ``---``."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise SkillParseError("缺少 frontmatter（第一行必须是 ---）")
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            head, body = "\n".join(lines[1:i]), "\n".join(lines[i + 1:])
            break
    else:
        raise SkillParseError("frontmatter 没有结束标记 ---")
    try:
        meta = yaml.safe_load(head)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f"（第 {mark.line + 2} 行）" if mark is not None else ""
        raise SkillParseError(f"frontmatter YAML 格式错误{where}") from None
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise SkillParseError("frontmatter 必须是键值映射")
    return meta, body.strip()


def _tools(value: Any) -> tuple[str, ...] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return tuple(x.strip() for x in value.split(",") if x.strip())
    if isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value):
        return tuple(x.strip() for x in value)
    raise SkillParseError("tools 必须是工具名列表，或逗号分隔的字符串")


def _choice(meta: dict[str, Any], key: str, enum: type, default: Any) -> Any:
    value = meta.get(key)
    if value is None:
        return default
    choices = "、".join(m.value for m in enum)
    if not isinstance(value, str):
        raise SkillParseError(f"{key} 取值非法（可选 {choices}）")
    try:
        return enum(value.strip().lower())
    except ValueError:
        raise SkillParseError(f"{key} 取值非法：{value}（可选 {choices}）") from None


def parse_skill(path: Path, tier: Tier, *, is_directory: bool = False) -> Skill:
    try:
        size = path.stat().st_size
        if size > MAX_SKILL_BYTES:
            raise SkillParseError(f"文件过大（{size} 字节，上限 {MAX_SKILL_BYTES}）")
        raw = path.read_bytes()
    except OSError as e:
        raise SkillParseError(f"无法读取（{type(e).__name__}）") from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise SkillParseError("不是 UTF-8 编码") from None
    meta, body = split_frontmatter(text)

    name = meta.get("name")
    if name is None or (isinstance(name, str) and not name.strip()):
        raise SkillParseError("缺少 name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name.strip()):
        raise SkillParseError(
            f"name 不合法：{name!r}（须为小写字母开头，只含小写字母、数字、-、_）")
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        raise SkillParseError("缺少 description（必须是非空字符串）")
    model = meta.get("model")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise SkillParseError("model 必须是非空字符串（不需要时请删除该字段）")
    return Skill(
        name=name.strip(),
        description=" ".join(description.split()),
        body=body,
        path=path,
        tier=tier,
        tools=_tools(meta.get("tools")),
        mode=_choice(meta, "mode", ExecMode, ExecMode.INLINE),
        context=_choice(meta, "context", ForkContext, ForkContext.NONE),
        model=model.strip() if isinstance(model, str) else None,
        is_directory=is_directory,
    )
