"""A pane teammate's process: ``python -m mycoder --team-member ...`` (ch15 F12/F13/F29).

Headless: no TUI. The loop takes the mailbox, runs one segment, reports idle to the lead
and waits for the next message (1 s poll, or Enter on stdin from ``tmux send-keys``).
It exits when the lead approves its shutdown, or when the team directory is deleted."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import logging
import os
import sys
from pathlib import Path
from typing import Any

from mycoder import __version__, paths
from mycoder.permission import Mode
from mycoder.team.backend.wt import pid_file
from mycoder.team.mailbox import Mailbox
from mycoder.team.member import (
    SHUTDOWN,
    MemberBinding,
    compose_run,
    finish_segment,
    has_team_context,
)
from mycoder.team.model import CONFIG_NAME, Team
from mycoder.team.prompts import TEAM_SUFFIX
from mycoder.team.store import read_json

log = logging.getLogger("mycoder.team.runner")

POLL = 1.0
GONE = "Team 目录已被删除，队员退出"
BANNER = "mycoder {version} · Team {team} · 队员 {name}（{agent_id}）\nWorktree：{path}\n"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    g = parser.add_argument_group("team member (internal)")
    g.add_argument("--team-member", action="store_true", help=argparse.SUPPRESS)
    for flag in ("--team", "--member", "--agent-id", "--worktree", "--session-dir",
                 "--project-root", "--config", "--provider", "--agent-type", "--model",
                 "--team-dir"):
        g.add_argument(flag, default="", help=argparse.SUPPRESS)
    g.add_argument("--plan-mode", action="store_true", help=argparse.SUPPRESS)


def _say(text: str) -> None:
    with contextlib.suppress(Exception):
        print(text, flush=True)


async def _stdin_waker(event: asyncio.Event) -> None:
    """tmux ``send-keys Enter`` lands on stdin: wake the loop at once."""
    if sys.stdin is None or not sys.stdin.isatty():
        return
    while True:
        line = await asyncio.to_thread(sys.stdin.readline)
        if not line:
            return
        event.set()


def build_agent(args: argparse.Namespace, team: Team, client: Any) -> tuple[Any, Any, bool]:
    """The teammate's Agent: the role's prompt + TEAM_SUFFIX, teammate tool set, scoped
    sandbox in its Worktree, no approvals (F18/F19)."""
    import mycoder.providers  # noqa: F401  (registers the built-in protocols)
    from mycoder.agent import Agent
    from mycoder.agent.subagent import child_registry
    from mycoder.config import load_config
    from mycoder.conversation import Conversation
    from mycoder.permission import PermissionEngine
    from mycoder.prompt import gather_environment
    from mycoder.providers import available_protocols
    from mycoder.providers.base import SystemPrompt
    from mycoder.providers.registry import create_provider
    from mycoder.session import ARCHIVE_NAME, SessionWriter, load_session
    from mycoder.subagent import AgentCatalog, AgentRoots
    from mycoder.task import TaskManager, task_tools
    from mycoder.team.manager import TeamManager
    from mycoder.team.tools import team_task_tools
    from mycoder.tools import ToolContext, default_registry
    from mycoder.tools.filter import apply_agent_tool_filter

    root = Path(args.project_root)
    wt = Path(args.worktree)
    config_path = Path(args.config) if args.config else paths.find_config(root)
    if config_path is None:
        raise RuntimeError("找不到 mycoder 配置文件")
    config = load_config(config_path, available_protocols())
    cfg = next((p for p in config.providers if p.name == args.provider), config.providers[0])
    if args.model and args.model != cfg.model:
        cfg = dataclasses.replace(cfg, model=args.model)
    provider = create_provider(cfg, client)

    teams = TeamManager(team.dir.parent, root)  # the router for SendMessage
    registry = default_registry()
    for tool in [*task_tools(TaskManager(), teams), *team_task_tools(teams)]:
        registry.register(tool)

    catalog = AgentCatalog(AgentRoots.default(root))
    catalog.load()
    definition = catalog.resolve(args.agent_type or "general-purpose")
    names = registry.names()
    if definition is None:
        allowed = apply_agent_tool_filter(names, teammate=True)
        prompt, max_turns = "", 0
    else:
        allowed = apply_agent_tool_filter(
            names, custom=definition.is_custom, allowed=definition.tools,
            disallowed=definition.disallowed_tools, teammate=True)
        prompt, max_turns = definition.system_prompt.strip(), definition.max_turns
    stable = f"{prompt}\n\n{TEAM_SUFFIX}" if prompt else TEAM_SUFFIX
    env = gather_environment(wt, __version__, cfg.model).render()

    session_dir = Path(args.session_dir)
    history: list[Any] = []
    if session_dir.is_dir():
        with contextlib.suppress(OSError):
            history = load_session(session_dir).messages
    writer = SessionWriter(session_dir / ARCHIVE_NAME, cfg.model)
    conversation = Conversation(history, on_commit=writer.append,
                                on_replace=writer.compacted)
    permissions = PermissionEngine.load(root).scoped(wt).allow_temp_dirs()
    agent = Agent(provider, child_registry(registry, allowed), ToolContext(wt),
                  system=SystemPrompt(stable, env), permissions=permissions,
                  conversation=conversation, max_turns=max_turns, label=args.member,
                  dont_ask=True)  # a label makes it a sub-agent (no nested Agent calls)
    return agent, writer, not has_team_context(history)


async def run_member(args: argparse.Namespace, client_factory: Any = None) -> int:
    import httpx

    from mycoder.team import manager as team_manager

    team_dir = Path(args.team_dir) if args.team_dir \
        else team_manager.default_teams_dir() / args.team
    try:
        team = Team.from_dict(read_json(team_dir / CONFIG_NAME), team_dir)
    except (OSError, ValueError) as e:
        _say(f"无法读取 Team {args.team}：{e}")
        return 1
    pid_path = pid_file(team.mailbox_dir, args.agent_id)
    with contextlib.suppress(OSError):
        pid_path.write_text(str(os.getpid()), encoding="utf-8")
    client = (client_factory or httpx.AsyncClient)()
    try:
        agent, writer, first = build_agent(args, team, client)
    except Exception as e:
        log.exception("teammate start failed")
        _say(f"队员启动失败：{type(e).__name__}: {e}")
        return 1
    binding = MemberBinding(team, args.member, args.agent_id, args.worktree,
                            mode=Mode.PLAN if args.plan_mode else Mode.DEFAULT,
                            first=first)
    agent.team = binding
    _say(BANNER.format(version=__version__, team=team.sanitized_name, name=args.member,
                       agent_id=args.agent_id, path=args.worktree))
    wake = asyncio.Event()
    waker = asyncio.create_task(_stdin_waker(wake))
    mailbox = Mailbox(team.mailbox_dir)
    try:
        while True:
            if not team.mailbox_dir.is_dir():
                _say(GONE)
                return 0
            if not mailbox.has_unread(args.agent_id):
                wake.clear()
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(wake.wait(), POLL)
                continue
            composed = await compose_run(binding)
            if composed is None:
                continue
            text, mode = composed
            await team.set_member_active(args.member, True)
            _say(f"▶ 新一段工作（{mode.value}）")
            reason, reply = "available", ""
            try:
                reply = await agent.run_to_completion(text, mode)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                reason, reply = "error", f"{type(e).__name__}: {e}"
                log.warning("teammate segment failed: %s", type(e).__name__)
            _say(f"■ 本段结束：{reply[:400]}")
            if await finish_segment(binding, reply, reason) == SHUTDOWN:
                _say("已同意收工，退出")
                return 0
    finally:
        waker.cancel()
        writer.close()
        with contextlib.suppress(OSError):
            pid_path.unlink()
        with contextlib.suppress(Exception):
            await client.aclose()


def _secrets(args: argparse.Namespace) -> list[str]:
    """The api keys to redact in the log (N5), read before logging starts."""
    import mycoder.providers  # noqa: F401
    from mycoder.config import load_config
    from mycoder.providers import available_protocols

    try:
        path = Path(args.config) if args.config else paths.find_config(Path(args.project_root))
        return load_config(path, available_protocols()).secrets() if path else []
    except Exception:
        return []


def main_member(args: argparse.Namespace) -> int:
    from mycoder.logging_setup import setup_logging

    setup_logging(paths.logs_dir(), _secrets(args))
    log.info("teammate process %s starting (team %s)", args.agent_id, args.team)
    try:
        return asyncio.run(run_member(args))
    except KeyboardInterrupt:
        return 130
