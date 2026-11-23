"""MCP server configuration: two YAML layers, merged, ${VAR}-expanded and validated (F1-F3).

Loading never raises. Anything broken is skipped with a warning; warnings name files,
servers and variable names but never quote values (they may be credentials).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from mycoder import paths

log = logging.getLogger(__name__)

SERVER_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(frozen=True)
class ServerConfig:
    """One MCP server, validated and with env / header values already expanded."""

    name: str
    type: Literal["stdio", "http"]
    command: str = ""
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    url: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:  # values may be secrets: show keys only
        if self.type == "stdio":
            return (f"ServerConfig(name={self.name!r}, type='stdio', command={self.command!r}, "
                    f"args={list(self.args)!r}, env_keys={sorted(self.env)!r})")
        return (f"ServerConfig(name={self.name!r}, type='http', url={self.url!r}, "
                f"header_keys={sorted(self.headers)!r})")


@dataclass
class McpConfig:
    servers: dict[str, ServerConfig] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _load_layer(path: Path, label: str, warnings: list[str]) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        warnings.append(f"{label}MCP 配置无法读取，已忽略：{path}")
        return {}
    except yaml.YAMLError:
        warnings.append(f"{label}MCP 配置 YAML 格式错误，已忽略：{path}")
        return {}
    if data is None:
        return {}
    if not isinstance(data, dict):
        warnings.append(f"{label}MCP 配置顶层不是映射，已忽略：{path}")
        return {}
    servers = data.get("mcp_servers")
    if servers is None:
        return {}
    if not isinstance(servers, dict):
        warnings.append(f"{label}配置的 mcp_servers 不是映射，已忽略：{path}")
        return {}
    return {str(k): v for k, v in servers.items()}


def _expand(value: str, server: str, warned: set[tuple[str, str]],
            warnings: list[str]) -> str:
    def sub(match: re.Match[str]) -> str:
        var = match.group(1)
        if var not in os.environ:
            if (server, var) not in warned:
                warned.add((server, var))
                warnings.append(f"MCP server {server} 引用的环境变量 ${{{var}}} 未定义，按空串处理")
            return ""
        return os.environ[var]

    return _VAR_RE.sub(sub, value)


def _str_map(raw: Any) -> dict[str, str] | None:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        return None
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        return None
    return dict(raw)


def _validate(name: str, raw: Any, warnings: list[str],
              warned: set[tuple[str, str]]) -> ServerConfig | None:
    def skip(reason: str) -> None:
        warnings.append(f"跳过 MCP server {name}：{reason}")

    if not SERVER_NAME_RE.fullmatch(name):
        skip("名字只能包含字母、数字、_ 和 -")
        return None
    if not isinstance(raw, dict):
        skip("定义必须是映射")
        return None
    kind = raw.get("type")
    if kind not in ("stdio", "http"):
        skip("type 缺失或非法（只能是 stdio 或 http）")
        return None

    if kind == "stdio":
        command = raw.get("command")
        if not isinstance(command, str) or not command.strip():
            skip("stdio 类型缺少 command（必须是非空字符串）")
            return None
        args = raw.get("args", [])
        if args is None:
            args = []
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            skip("args 必须是字符串列表")
            return None
        env = _str_map(raw.get("env"))
        if env is None:
            skip("env 必须是值为字符串的映射")
            return None
        env = {k: _expand(v, name, warned, warnings) for k, v in env.items()}
        return ServerConfig(name, "stdio", command=command, args=tuple(args), env=env)

    url = raw.get("url")
    if not isinstance(url, str) or not url.strip():
        skip("http 类型缺少 url（必须是非空字符串）")
        return None
    headers = _str_map(raw.get("headers"))
    if headers is None:
        skip("headers 必须是值为字符串的映射")
        return None
    headers = {k: _expand(v, name, warned, warnings) for k, v in headers.items()}
    return ServerConfig(name, "http", url=url.strip(), headers=headers)


def load_mcp_config(root: Path, *, home: Path | None = None) -> McpConfig:
    """Read ``<home>/config.yaml`` (default ``~/.mycoder``) and ``<root>/.mycoder.yaml``.

    Servers are merged by name; a project server replaces a user server as a whole.
    """
    cfg = McpConfig()
    try:
        user_path = (home if home is not None else paths.mycoder_home()) / "config.yaml"
        merged = _load_layer(user_path, "用户级", cfg.warnings)
        merged.update(_load_layer(paths.project_mcp_config_path(root), "项目级", cfg.warnings))
        warned: set[tuple[str, str]] = set()
        for name in sorted(merged):
            server = _validate(name, merged[name], cfg.warnings, warned)
            if server is not None:
                cfg.servers[name] = server
    except Exception as e:  # loading must never stop mycoder from starting (N1)
        log.exception("mcp config loading failed")
        cfg.servers.clear()
        cfg.warnings.append(f"MCP 配置加载失败，已忽略全部 MCP server：{type(e).__name__}")
    return cfg
