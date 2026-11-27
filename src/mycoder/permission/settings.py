"""Loading and writing permission settings files (spec F4, N5).

A broken file or rule is skipped with a warning; loading never raises and never widens
permissions. Warnings name the file but never quote its contents.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from mycoder.permission.rules import Rule, parse_rule_checked
from mycoder.permission.types import Effect, Mode, parse_mode

LAYER_NAMES = {"user": "用户级", "project": "项目级", "local": "本地级"}
_RULE_TEXT_MAX = 80


@dataclass
class LoadedSettings:
    layer: str
    path: Path
    default_mode: Mode | None = None
    rules: list[Rule] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _short(value: object) -> str:
    text = value if isinstance(value, str) else repr(value)
    text = " ".join(text.split())
    return text if len(text) <= _RULE_TEXT_MAX else text[:_RULE_TEXT_MAX] + "…"


def load_settings(path: Path, layer: str) -> LoadedSettings:
    result = LoadedSettings(layer, path)
    name = LAYER_NAMES.get(layer, layer)
    try:
        if not path.is_file():
            return result
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        result.warnings.append(f"{name}权限配置无法读取，已忽略：{path}")
        return result
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        result.warnings.append(f"{name}权限配置 YAML 格式错误，已忽略：{path}")
        return result
    if data is None:
        return result
    if not isinstance(data, dict):
        result.warnings.append(f"{name}权限配置顶层不是映射，已忽略：{path}")
        return result

    if "default_mode" in data:
        mode = parse_mode(data["default_mode"])
        if mode is None:
            result.warnings.append(
                f"{name}权限配置的 default_mode 无效（{_short(data['default_mode'])}），已忽略")
        result.default_mode = mode

    perms = data.get("permissions")
    if perms is None:
        return result
    if not isinstance(perms, dict):
        result.warnings.append(f"{name}权限配置的 permissions 不是映射，已忽略")
        return result
    for effect in (Effect.ALLOW, Effect.ASK, Effect.DENY):
        items = perms.get(effect.value)
        if items is None:
            continue
        if not isinstance(items, list):
            result.warnings.append(f"{name}权限配置的 {effect.value} 不是列表，已忽略")
            continue
        for item in items:
            rule, reason = parse_rule_checked(item, effect, layer)
            if rule is None:
                result.warnings.append(
                    f"{name}权限配置中的规则无效，已跳过：{_short(item)}（{reason}；{path}）")
            else:
                result.rules.append(rule)
    return result


def append_allow(path: Path, rule_text: str) -> None:
    """Add an allow rule to a settings file, keeping its other keys.

    Raises OSError when the file cannot be written, or when it exists but is not a valid
    settings mapping (it is never overwritten in that case).
    """
    data: dict = {}
    if path.exists():
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError) as exc:
            raise OSError("本地级权限配置损坏，未写入") from exc
        if loaded is not None and not isinstance(loaded, dict):
            raise OSError("本地级权限配置损坏，未写入")
        data = loaded or {}
    perms = data.setdefault("permissions", {})
    if perms is None:
        perms = data["permissions"] = {}
    if not isinstance(perms, dict):
        raise OSError("本地级权限配置损坏，未写入")
    allow = perms.setdefault("allow", [])
    if allow is None:
        allow = perms["allow"] = []
    if not isinstance(allow, list):
        raise OSError("本地级权限配置损坏，未写入")
    if rule_text in allow:
        return
    allow.append(rule_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")
