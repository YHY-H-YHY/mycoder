"""Command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from rich.console import Console
from rich.text import Text

from mycoder import __version__, paths
from mycoder.app import App
from mycoder.config import AppConfig, ConfigError, load_config
from mycoder.logging_setup import setup_logging
from mycoder.session import Session, SessionStore
from mycoder.ui import picker

log = logging.getLogger("mycoder.cli")

NO_SESSION = "没有可恢复的会话，已开始新会话"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mycoder", description="命令行 AI 编程助手")
    parser.add_argument("--provider", metavar="NAME", help="使用指定的供应商（覆盖 default）")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--continue", dest="cont", action="store_true", help="恢复最近一次会话")
    group.add_argument("--resume", action="store_true", help="从最近的会话中选择一个恢复")
    parser.add_argument("--version", action="version", version=f"mycoder {__version__}")
    return parser


def _choose_session(
    args: argparse.Namespace, store: SessionStore, notices: list[str]
) -> Session | None:
    bad: list[str] = []
    session: Session | None = None
    if args.cont:
        session, bad = store.latest()
        if session is None:
            notices.append(NO_SESSION)
    elif args.resume:
        items, bad = store.list_recent(20)
        if bad:
            notices.append(f"已跳过无法读取的会话文件：{', '.join(bad)}")
            bad = []
        if not items:
            notices.append(NO_SESSION)
        else:
            session = picker.pick_session(items)
    if bad:
        notices.append(f"已跳过无法读取的会话文件：{', '.join(bad)}")
    return session


def _choose_provider(
    args: argparse.Namespace, config: AppConfig, session: Session | None, notices: list[str]
) -> str:
    if args.provider:
        return args.provider
    if session is not None:
        if config.get(session.provider) is not None:
            return session.provider
        notices.append(
            f"会话原来使用的供应商 '{session.provider}' 已不在配置中，改用 {config.default}")
    return config.default


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    console = Console()
    err = Console(stderr=True)

    import mycoder.providers  # noqa: F401 - registers built-in protocols
    from mycoder.providers.registry import available_protocols

    try:
        config = load_config(paths.config_path(), available_protocols())
    except ConfigError as e:
        err.print(Text("配置错误：", style="red") + Text(str(e)))
        return 1

    setup_logging(paths.logs_dir(), config.secrets())
    log.info("start provider=%s continue=%s resume=%s", args.provider, args.cont, args.resume)

    if args.provider and config.get(args.provider) is None:
        err.print(Text(
            f"供应商 '{args.provider}' 不存在，可用：{', '.join(config.names())}", style="red"))
        return 1

    store = SessionStore(paths.sessions_dir())
    notices: list[str] = []
    session = _choose_session(args, store, notices)
    provider_name = _choose_provider(args, config, session, notices)
    if session is None:
        session = store.new_session(provider_name)

    return asyncio.run(App(config, session, provider_name, store, console, notices).run())


def main() -> None:
    sys.exit(run())
