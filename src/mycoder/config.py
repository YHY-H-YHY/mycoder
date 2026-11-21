"""Loading and validating ~/.mycoder/config.yaml."""

from __future__ import annotations

import os
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REQUIRED_FIELDS = ("name", "protocol", "model", "base_url", "api_key")

EXAMPLE_CONFIG = """\
default: deepseek
providers:
  - name: deepseek
    protocol: deepseek
    model: deepseek-chat
    base_url: https://api.deepseek.com
    api_key: ${DEEPSEEK_API_KEY}
    thinking: true
  - name: openai
    protocol: openai
    model: gpt-5-mini
    base_url: https://api.openai.com/v1
    api_key: ${OPENAI_API_KEY}
"""

_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


class ConfigError(Exception):
    """A problem with the configuration file; the message is shown to the user."""


def mask_key(key: str) -> str:
    if len(key) >= 8:
        return f"{key[:3]}****{key[-4:]}"
    return "****"


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    protocol: str
    model: str
    base_url: str
    api_key: str = field(repr=False)
    thinking: bool = False

    def masked_key(self) -> str:
        return mask_key(self.api_key)

    def __repr__(self) -> str:
        return (
            f"ProviderConfig(name={self.name!r}, protocol={self.protocol!r}, "
            f"model={self.model!r}, base_url={self.base_url!r}, "
            f"api_key={self.masked_key()!r}, thinking={self.thinking!r})"
        )


@dataclass(frozen=True)
class AppConfig:
    default: str
    providers: dict[str, ProviderConfig]

    def get(self, name: str) -> ProviderConfig | None:
        return self.providers.get(name)

    def names(self) -> list[str]:
        return list(self.providers)

    def secrets(self) -> list[str]:
        return [p.api_key for p in self.providers.values() if p.api_key]


def load_config(path: Path, known_protocols: Collection[str]) -> AppConfig:
    if not path.is_file():
        raise ConfigError(f"配置文件不存在：{path}\n请创建该文件，示例：\n\n{EXAMPLE_CONFIG}")

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"配置文件 YAML 格式错误：{e}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"无法读取配置文件 {path}：{e}") from None

    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是映射（包含 default 和 providers）")

    entries = raw.get("providers")
    if not isinstance(entries, list) or not entries:
        raise ConfigError("配置文件缺少 providers，或 providers 不是非空列表")

    protocols = sorted(known_protocols)
    parsed: list[dict[str, Any]] = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"第 {index} 个供应商必须是映射")
        label = entry.get("name") if isinstance(entry.get("name"), str) else f"第 {index} 个"
        for key in REQUIRED_FIELDS:
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"供应商 {label}：缺少必填字段 {key}（必须是非空字符串）")
        if entry["protocol"] not in known_protocols:
            raise ConfigError(
                f"供应商 {label}：protocol '{entry['protocol']}' 不支持，"
                f"可选值：{', '.join(protocols)}"
            )
        thinking = entry.get("thinking", False)
        if thinking is None:
            thinking = False
        if not isinstance(thinking, bool):
            raise ConfigError(f"供应商 {label}：thinking 必须是 true 或 false")
        parsed.append({**entry, "thinking": thinking})

    providers: dict[str, ProviderConfig] = {}
    for entry in parsed:
        name = entry["name"]
        if name in providers:
            raise ConfigError(f"供应商名称重复：{name}")
        providers[name] = ProviderConfig(
            name=name,
            protocol=entry["protocol"],
            model=entry["model"],
            base_url=entry["base_url"].rstrip("/"),
            api_key=entry["api_key"],
            thinking=entry["thinking"],
        )

    default = raw.get("default")
    if not isinstance(default, str) or default not in providers:
        raise ConfigError(
            f"default 指向的供应商 '{default}' 不存在，可用：{', '.join(providers)}"
        )

    resolved = {name: _resolve_env(cfg) for name, cfg in providers.items()}
    return AppConfig(default=default, providers=resolved)


def _resolve_env(cfg: ProviderConfig) -> ProviderConfig:
    match = _ENV_REF.match(cfg.api_key.strip())
    if not match:
        return cfg
    var = match.group(1)
    value = os.environ.get(var, "")
    if not value:
        raise ConfigError(f"供应商 {cfg.name}：api_key 引用的环境变量 {var} 未设置")
    return ProviderConfig(
        name=cfg.name,
        protocol=cfg.protocol,
        model=cfg.model,
        base_url=cfg.base_url,
        api_key=value,
        thinking=cfg.thinking,
    )
