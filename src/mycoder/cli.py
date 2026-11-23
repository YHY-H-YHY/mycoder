"""Command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mycoder import __version__, paths
from mycoder.config import ConfigError, load_config, missing_config_message
from mycoder.logging_setup import setup_logging

log = logging.getLogger("mycoder.cli")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mycoder", description="终端 AI 编程助手")
    parser.add_argument("--version", action="version", version=f"mycoder {__version__}")
    return parser


def run(argv: list[str] | None = None) -> int:
    build_parser().parse_args(argv)

    import mycoder.providers  # noqa: F401  (registers the built-in protocols)
    from mycoder.providers import available_protocols

    cwd = Path.cwd()
    path = paths.find_config(cwd)
    if path is None:
        print(missing_config_message(cwd), file=sys.stderr)
        return 1
    try:
        config = load_config(path, available_protocols())
    except ConfigError as e:
        print(f"配置错误（{path}）：{e}", file=sys.stderr)
        return 1

    setup_logging(paths.logs_dir(), config.secrets())
    log.info("mycoder %s starting; config=%s providers=%d",
             __version__, path, len(config.providers))

    from mycoder.mcp import load_mcp_config

    mcp_config = load_mcp_config(cwd)
    if mcp_config.servers:
        print(f"正在连接 {len(mcp_config.servers)} 个 MCP server…", file=sys.stderr, flush=True)
    return asyncio.run(run_app(config, mcp_config))


async def run_app(config: Any, mcp_config: Any, *, app_factory: Callable[..., Any] | None = None,
                  manager: Any = None) -> int:
    """Connect the MCP servers, run the TUI and close the connections, all in one event
    loop: the SDK's streams belong to the loop that created them (ch07 F9 / F11)."""
    from mycoder.mcp import McpManager

    if app_factory is None:
        from mycoder.tui.app import MyCoderApp as app_factory
    manager = manager or McpManager(__version__)
    try:
        startup = await manager.start(mcp_config)
        startup.warnings[:0] = mcp_config.warnings  # config problems first
        for warning in startup.warnings:
            print(f"⚠ {warning}", file=sys.stderr, flush=True)  # visible before the TUI
        if startup.tools:
            log.info("mcp tools registered: %d", len(startup.tools))
        app = app_factory(config, extra_tools=startup.tools, notices=startup.notices())
        await app.run_async()
    finally:
        await manager.close()
    return 0


def main() -> None:
    sys.exit(run())
