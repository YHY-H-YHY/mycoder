"""Command-line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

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

    from mycoder.tui.app import MyCoderApp

    MyCoderApp(config).run()
    return 0


def main() -> None:
    sys.exit(run())
