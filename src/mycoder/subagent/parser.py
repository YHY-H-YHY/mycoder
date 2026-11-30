"""Parsing one Agent definition file (ch13 F4/F6)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from mycoder.permission import parse_mode
from mycoder.subagent.definition import INHERIT, WORKTREE, Definition, Source

MAX_DEFINITION_BYTES = 256 * 1024
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
DONT_ASK = "dontask"
MODES = "default、acceptEdits、plan、bypassPermissions、dontAsk"


class DefinitionError(Exception):
    """Why a definition file was skipped; the message is shown to the user."""


def _names(meta: dict[str, Any], key: str) -> tuple[str, ...] | None:
    value = meta.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        return tuple(x.strip() for x in value.split(",") if x.strip())
    if isinstance(value, list) and all(isinstance(x, str) and x.strip() for x in value):
        return tuple(x.strip() for x in value)
    raise DefinitionError(f"{key} 必须是工具名列表，或逗号分隔的字符串")


def parse_definition(text: str, path: Path | None, source: Source
                     ) -> tuple[Definition, list[str]]:
    """``(definition, warnings)``. Fatal problems raise DefinitionError; bad optional
    fields fall back to their defaults with a warning (F6)."""
    from mycoder.skills.parser import SkillParseError, split_frontmatter

    try:
        meta, body = split_frontmatter(text)
    except SkillParseError as e:
        raise DefinitionError(str(e)) from None

    name = meta.get("name")
    if name is None or (isinstance(name, str) and not name.strip()):
        raise DefinitionError("缺少 name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name.strip()):
        raise DefinitionError(
            f"name 不合法：{name!r}（须为字母开头，只含字母、数字、-、_，最长 32 个字符）")
    name = name.strip()
    description = meta.get("description")
    if not isinstance(description, str) or not description.strip():
        raise DefinitionError("缺少 description（必须是非空字符串）")
    tools = _names(meta, "tools")
    disallowed = _names(meta, "disallowedTools") or ()

    warnings: list[str] = []
    where = f"Agent 定义 {name}（{path}）" if path is not None else f"Agent 定义 {name}"

    model = meta.get("model")
    if model is None:
        model = INHERIT
    elif not isinstance(model, str) or not model.strip():
        warnings.append(f"{where}：model 必须是非空字符串，已按 inherit 处理")
        model = INHERIT
    else:
        model = model.strip()

    max_turns = meta.get("maxTurns")
    if max_turns is None:
        max_turns = 0
    elif not isinstance(max_turns, int) or isinstance(max_turns, bool) or max_turns < 1:
        warnings.append(f"{where}：maxTurns 必须是正整数，已按默认值处理")
        max_turns = 0

    mode = None
    dont_ask = False
    raw_mode = meta.get("permissionMode")
    if raw_mode is not None:
        if isinstance(raw_mode, str) and raw_mode.strip().lower() == DONT_ASK:
            dont_ask = True
        else:
            mode = parse_mode(raw_mode)
            if mode is None:
                warnings.append(f"{where}：permissionMode 取值非法：{raw_mode}"
                                f"（可选 {MODES}），已按继承主会话模式处理")

    background = meta.get("background", False)
    if background is None:
        background = False
    if not isinstance(background, bool):
        warnings.append(f"{where}：background 必须是 true 或 false，已按 false 处理")
        background = False

    isolation = meta.get("isolation")
    if isolation is None or (isinstance(isolation, str) and not isolation.strip()):
        isolation = ""
    elif isinstance(isolation, str) and isolation.strip().lower() == WORKTREE:
        isolation = WORKTREE
    else:
        warnings.append(
            f"{where}：isolation 取值非法：{isolation}（可选 worktree），已按不隔离处理")
        isolation = ""

    return Definition(
        name=name,
        description=" ".join(description.split()),
        system_prompt=body,
        tools=tools,
        disallowed_tools=disallowed,
        model=model,
        max_turns=max_turns,
        permission_mode=mode,
        dont_ask=dont_ask,
        background=background,
        isolation=isolation,
        path=path,
        source=source,
    ), warnings


def decode(raw: bytes) -> str:
    if len(raw) > MAX_DEFINITION_BYTES:
        raise DefinitionError(f"文件过大（{len(raw)} 字节，上限 {MAX_DEFINITION_BYTES}）")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise DefinitionError("不是 UTF-8 编码") from None


def parse_file(path: Path, source: Source) -> tuple[Definition, list[str]]:
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise DefinitionError(f"无法读取（{type(e).__name__}）") from None
    return parse_definition(decode(raw), path, source)
