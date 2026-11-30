"""Loading and validating the YAML configuration."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from mycoder import paths
from mycoder.context.limits import (
    DEFAULT_CONTEXT_WINDOWS,
    FALLBACK_CONTEXT_WINDOW,
    MIN_CONTEXT_WINDOW,
)

REQUIRED_FIELDS = ("name", "protocol", "model", "api_key")

EXAMPLE_CONFIG = """\
providers:
  - name: deepseek
    protocol: deepseek
    api_key: sk-你的密钥
    model: deepseek-chat
    thinking: true
  - name: openai
    protocol: openai
    api_key: sk-你的密钥
    model: gpt-5-mini
"""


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
    api_key: str = field(repr=False)
    base_url: str | None = None
    thinking: bool = False
    context_window: int | None = None  # tokens; None = the protocol default (ch08 F2)

    def masked_key(self) -> str:
        return mask_key(self.api_key)

    @property
    def window(self) -> int:
        """The effective context window in tokens."""
        if self.context_window is not None:
            return self.context_window
        return DEFAULT_CONTEXT_WINDOWS.get(self.protocol, FALLBACK_CONTEXT_WINDOW)

    def __repr__(self) -> str:
        return (
            f"ProviderConfig(name={self.name!r}, protocol={self.protocol!r}, "
            f"model={self.model!r}, api_key={self.masked_key()!r}, "
            f"base_url={self.base_url!r}, thinking={self.thinking!r}, "
            f"context_window={self.context_window!r})"
        )


@dataclass(frozen=True)
class AppConfig:
    providers: list[ProviderConfig]
    # ch13 F32: YAML key enable_subagent_background. False: every sub-agent runs in the
    # foreground and the fork path is refused.
    subagent_background: bool = True
    # ch15 F36/F38: the ``features`` section. coordinator_mode is one of the two locks of
    # Coordinator mode (the other is MYCODER_COORDINATOR_MODE); fork_teammate lets a
    # teammate without a role fork the lead's conversation.
    coordinator_mode: bool = False
    fork_teammate: bool = False

    def secrets(self) -> list[str]:
        return [p.api_key for p in self.providers if p.api_key]


def missing_config_message(cwd: Path) -> str:
    return (
        "未找到配置文件。已查找：\n"
        f"  {paths.local_config_path(cwd)}\n"
        f"  {paths.user_config_path()}\n"
        f"请创建其中一个，示例：\n\n{EXAMPLE_CONFIG}"
    )


def load_config(path: Path, known_protocols: Collection[str]) -> AppConfig:
    if not path.is_file():
        raise ConfigError(f"配置文件不存在：{path}")

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"配置文件 YAML 格式错误：{e}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ConfigError(f"无法读取配置文件 {path}：{e}") from None

    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是映射（包含 providers 列表）")

    entries = raw.get("providers")
    if not isinstance(entries, list) or not entries:
        raise ConfigError("配置文件缺少 providers，或 providers 不是非空列表")

    protocols = ", ".join(sorted(known_protocols))
    providers: list[ProviderConfig] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"第 {index} 个供应商必须是映射")
        name = entry.get("name")
        label = name if isinstance(name, str) and name.strip() else f"第 {index} 个"
        for key in REQUIRED_FIELDS:
            value = entry.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"供应商 {label}：缺少必填字段 {key}（必须是非空字符串）")
        if entry["protocol"] not in known_protocols:
            raise ConfigError(
                f"供应商 {label}：protocol '{entry['protocol']}' 不支持，可选值：{protocols}")
        base_url = entry.get("base_url")
        if base_url is not None and (not isinstance(base_url, str) or not base_url.strip()):
            raise ConfigError(f"供应商 {label}：base_url 必须是非空字符串（不需要时请删除该字段）")
        thinking = entry.get("thinking", False)
        if thinking is None:
            thinking = False
        if not isinstance(thinking, bool):
            raise ConfigError(f"供应商 {label}：thinking 必须是 true 或 false")
        window = entry.get("context_window")
        if window is not None and (not isinstance(window, int) or isinstance(window, bool)
                                   or window < MIN_CONTEXT_WINDOW):
            raise ConfigError(
                f"供应商 {label}：context_window 必须是不小于 {MIN_CONTEXT_WINDOW} 的整数"
                "（单位 token，不需要时请删除该字段）")
        if name in seen:
            raise ConfigError(f"供应商名称重复：{name}")
        seen.add(name)
        providers.append(ProviderConfig(
            name=name,
            protocol=entry["protocol"],
            model=entry["model"],
            api_key=entry["api_key"],
            base_url=base_url.strip().rstrip("/") if base_url else None,
            thinking=thinking,
            context_window=window,
        ))
    background = raw.get("enable_subagent_background", True)
    if background is None:
        background = True
    if not isinstance(background, bool):
        raise ConfigError("enable_subagent_background 必须是 true 或 false")
    features = raw.get("features") or {}
    if not isinstance(features, dict):
        raise ConfigError("features 必须是映射")
    flags: dict[str, bool] = {}
    for key in ("coordinator_mode", "fork_teammate"):
        value = features.get(key, False)
        if value is None:
            value = False
        if not isinstance(value, bool):
            raise ConfigError(f"features.{key} 必须是 true 或 false")
        flags[key] = value
    return AppConfig(providers=providers, subagent_background=background, **flags)
