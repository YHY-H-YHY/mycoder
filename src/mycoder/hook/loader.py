"""Loading ``hooks.yaml`` (ch12 F5-F8): project then user file, validated in one pass.

Every problem becomes a warning naming the file and the hook; only the broken entry is
skipped and loading never raises (N1).
"""

from __future__ import annotations

import re
import string
from pathlib import Path
from typing import Any

import yaml

from mycoder.hook.engine import HookEngine
from mycoder.hook.model import (
    DEFAULT_TIMEOUT,
    Action,
    Atom,
    Combine,
    Condition,
    Event,
    HookRule,
    HttpAction,
    PromptAction,
    ShellAction,
    SubagentAction,
)
from mycoder.permission.matcher import MatcherError, compile_spec

HOOKS_FILE = "hooks.yaml"
NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")
RULE_KEYS = {"name", "event", "if", "action", "only_once", "async", "timeout"}
ACTION_KEYS = {
    "shell": ({"command"}, set()),
    "prompt": ({"text"}, set()),
    "http": ({"url"}, {"method", "headers", "body"}),
    "subagent": ({"agent_name", "prompt"}, set()),
}
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
TIMEOUT_MIN, TIMEOUT_MAX = 0.1, 600.0
_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(ms|s|m)?$")
EVENT_NAMES = " / ".join(e.value for e in Event)


class HookConfigError(ValueError):
    pass


def hook_paths(root: Path, home: Path) -> list[Path]:
    """Project file first, then the user file (F5)."""
    return [root / ".mycoder" / HOOKS_FILE, home / HOOKS_FILE]


def parse_duration(value: object) -> float:
    """``500ms`` / ``30s`` / ``5m`` / a number of seconds, within 0.1 s .. 10 min."""
    if isinstance(value, bool):
        raise ValueError("timeout 不能是布尔值")
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str):
        m = _DURATION_RE.match(value.strip())
        if m is None:
            raise ValueError(f"timeout 格式错误：{value}（应为 500ms、30s、5m 或秒数）")
        seconds = float(m.group(1)) * {"ms": 0.001, "s": 1.0, "m": 60.0, None: 1.0}[m.group(2)]
    else:
        raise ValueError("timeout 必须是时长字符串或数字")
    if not TIMEOUT_MIN <= seconds <= TIMEOUT_MAX:
        raise ValueError(f"timeout 超出范围（{TIMEOUT_MIN:g} 秒到 {TIMEOUT_MAX / 60:g} 分钟）")
    return seconds


def _str(data: dict, key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HookConfigError(f"{where}.{key} 必须是非空字符串")
    return value


def _check_template(body: str) -> None:
    """Only plain ``{field}`` / ``{field[key]}`` lookups (N10): no attributes, no
    conversions, no positional fields."""
    try:
        parts = list(string.Formatter().parse(body))
    except ValueError as e:
        raise HookConfigError(f"action.body 模板格式错误：{e}") from None
    for _, field_name, spec, conversion in parts:
        if field_name is None:
            continue
        if not field_name or field_name[0].isdigit():
            raise HookConfigError("action.body 模板不支持位置参数 {}，请写字段名")
        if "." in field_name or conversion or (spec and "{" in spec):
            raise HookConfigError(
                f"action.body 模板只支持 {{字段}} 和 {{字段[键]}}：{{{field_name}}}")


def _action(raw: object) -> Action:
    if not isinstance(raw, dict):
        raise HookConfigError("缺少 action，或 action 不是映射")
    kind = raw.get("type")
    if kind not in ACTION_KEYS:
        raise HookConfigError(f"action.type 必须是 {' / '.join(ACTION_KEYS)} 之一")
    required, optional = ACTION_KEYS[kind]
    extra = set(raw) - required - optional - {"type"}
    if extra:
        raise HookConfigError(f"{kind} 动作不接受字段 {', '.join(sorted(map(str, extra)))}")
    if kind == "shell":
        return ShellAction(_str(raw, "command", "action"))
    if kind == "prompt":
        return PromptAction(_str(raw, "text", "action"))
    if kind == "subagent":
        return SubagentAction(_str(raw, "agent_name", "action"), _str(raw, "prompt", "action"))
    url = _str(raw, "url", "action")
    if not url.startswith(("http://", "https://")):
        raise HookConfigError("action.url 必须以 http:// 或 https:// 开头")
    method = raw.get("method", "POST")
    if not isinstance(method, str) or method.upper() not in HTTP_METHODS:
        raise HookConfigError(f"action.method 必须是 {' / '.join(sorted(HTTP_METHODS))} 之一")
    headers = raw.get("headers") or {}
    if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
        raise HookConfigError("action.headers 必须是字符串到字符串的映射")
    body = raw.get("body")
    if body is not None:
        if not isinstance(body, str):
            raise HookConfigError("action.body 必须是字符串")
        _check_template(body)
    return HttpAction(url, method.upper(), tuple(headers.items()), body)


def _condition(raw: object) -> Condition | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or len(raw) != 1:
        raise HookConfigError("if 只能包含 all_of 或 any_of 中的一个")
    key, atoms = next(iter(raw.items()))
    if key not in ("all_of", "any_of"):
        raise HookConfigError("if 只能包含 all_of 或 any_of 中的一个")
    if not isinstance(atoms, list) or not atoms:
        raise HookConfigError(f"if.{key} 必须是非空列表")
    out: list[Atom] = []
    for i, atom in enumerate(atoms, 1):
        where = f"if.{key} 第 {i} 项"
        if not isinstance(atom, dict) or set(atom) != {"field", "match"}:
            raise HookConfigError(f"{where} 必须恰好包含 field 和 match")
        field_name = atom["field"]
        if not isinstance(field_name, str) or not field_name.strip():
            raise HookConfigError(f"{where} 的 field 必须是非空字符串")
        try:
            matcher = compile_spec(atom["match"], "hook")
        except MatcherError as e:
            raise HookConfigError(f"{where}：{e}") from None
        out.append(Atom(field_name.strip(), matcher))
    return Condition(Combine(key), tuple(out))


def _rule(raw: dict, source: Path) -> HookRule:
    extra = set(raw) - RULE_KEYS
    if extra:
        raise HookConfigError(f"未知字段 {', '.join(sorted(map(str, extra)))}")
    event_name = raw.get("event")
    try:
        event = Event(event_name)
    except ValueError:
        raise HookConfigError(f"未知事件 \"{event_name}\"（可选：{EVENT_NAMES}）") from None
    flags = {}
    for key in ("only_once", "async"):
        value = raw.get(key, False)
        if not isinstance(value, bool):
            raise HookConfigError(f"{key} 必须是 true 或 false")
        flags[key] = value
    if flags["async"] and event.blocking:
        raise HookConfigError(f"拦截类事件 {event.value} 不允许 async（异步无法表达拦截）")
    try:
        timeout = parse_duration(raw["timeout"]) if "timeout" in raw else DEFAULT_TIMEOUT
    except ValueError as e:
        raise HookConfigError(str(e)) from None
    return HookRule(raw["name"], event, _action(raw.get("action")), source,
                    _condition(raw.get("if")), flags["only_once"], flags["async"], timeout)


def _read(path: Path, warnings: list[str]) -> list[Any] | None:
    try:
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        warnings.append(f"Hook 配置无法读取，已忽略：{path}（{type(e).__name__}）")
        return None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f"第 {mark.line + 1} 行" if mark is not None else ""
        warnings.append(f"Hook 配置 YAML 格式错误{where}，已忽略：{path}")
        return None
    if data is None:
        return []
    if not isinstance(data, dict) or set(data) != {"hooks"}:
        warnings.append(f"Hook 配置顶层必须只有 hooks 一个键，已忽略：{path}")
        return None
    if data["hooks"] is None:
        return []
    if not isinstance(data["hooks"], list):
        warnings.append(f"Hook 配置的 hooks 必须是列表，已忽略：{path}")
        return None
    return data["hooks"]


def load_hooks(root: Path, home: Path) -> tuple[HookEngine, list[str]]:
    """All hooks of the project and user files, plus warnings. Never raises."""
    warnings: list[str] = []
    rules: list[HookRule] = []
    sources: list[Path] = []
    seen: dict[str, Path] = {}
    for path in hook_paths(root, home):
        items = _read(path, warnings)
        if items is None:
            continue
        sources.append(path)
        for index, raw in enumerate(items, 1):
            name = raw.get("name") if isinstance(raw, dict) else None
            label = f"Hook \"{name}\"" if isinstance(name, str) and name else f"第 {index} 条"
            try:
                if not isinstance(raw, dict):
                    raise HookConfigError("条目必须是映射")
                if not isinstance(name, str) or not name:
                    raise HookConfigError("缺少 name")
                if not NAME_RE.match(name):
                    raise HookConfigError("name 只能包含字母、数字、- 和 _")
                if name in seen:
                    raise HookConfigError(f"名字重复（已在 {seen[name]} 中定义）")
                rule = _rule(raw, path)
            except HookConfigError as e:
                warnings.append(f"Hook 配置 {path}：{label}：{e}，已跳过")
                continue
            seen[name] = path
            rules.append(rule)
    return HookEngine(rules, sources, cwd=root), warnings
