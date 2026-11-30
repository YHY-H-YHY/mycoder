"""Command-line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mycoder import __version__, paths
from mycoder.config import ConfigError, load_config, missing_config_message
from mycoder.logging_setup import setup_logging

log = logging.getLogger("mycoder.cli")

MEMORY_EXIT_WAIT = 15.0  # seconds a running memory update may take after the TUI closes
SAVING_MEMORY = "正在保存记忆…"
PROJECT_HOOKS = "已启用 {n} 条项目级 Hook（{path}），它们会自动执行"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mycoder", description="终端 AI 编程助手")
    parser.add_argument("--version", action="version", version=f"mycoder {__version__}")
    from mycoder.team.runner import add_arguments

    add_arguments(parser)  # ch15: the hidden teammate-process flags
    return parser


def run(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.team_member:  # ch15 F12: a pane teammate (tmux / Windows Terminal)
        from mycoder.team.runner import main_member

        return main_member(args)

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

    from mycoder.command import CommandError, build_registry
    from mycoder.hook import load_hooks
    from mycoder.instructions import instruction_sources, load_instructions
    from mycoder.mcp import load_mcp_config
    from mycoder.memory import MemoryManager
    from mycoder.skills import Catalog, SkillRoots
    from mycoder.subagent import AgentCatalog, AgentRoots

    try:  # ch10 F2: a clashing command name stops the start, before the TUI
        commands = build_registry()
    except CommandError as e:
        log.error("command registration failed: %s", e)
        print(f"命令注册失败：{e}", file=sys.stderr)
        return 1
    # ch11 F5: the three Skill tiers; a broken file is skipped with a warning (F4).
    skills = Catalog(SkillRoots.default(cwd))
    skill_warnings = skills.load()
    # ch09 F36: project instructions and the memory index, loaded once.
    home = paths.mycoder_home()
    instructions = load_instructions(cwd, home)
    instruction_files = [p for p, _ in instruction_sources(cwd, home) if p.is_file()]
    memory = MemoryManager(paths.project_memory_dir(cwd), paths.user_memory_dir())
    # ch12 F23: hooks.yaml, project then user; a broken rule is skipped with a warning.
    hooks, hook_warnings = load_hooks(cwd, home)
    # ch13 F5/F6: Agent roles, project > user > builtin; a broken file is skipped.
    agents = AgentCatalog(AgentRoots.default(cwd))
    agent_warnings = agents.load()
    # ch14 F3/F34: Worktrees at a git repository root only; anywhere else, silently off.
    worktrees, worktree_warnings = load_worktrees(cwd)
    # ch15 F34-F36: Coordinator mode needs the feature flag and the environment variable.
    from mycoder import coordinator

    coordinated = coordinator.is_enabled(config)
    mcp_config = load_mcp_config(cwd)
    if mcp_config.servers:
        print(f"正在连接 {len(mcp_config.servers)} 个 MCP server…", file=sys.stderr, flush=True)
    return asyncio.run(run_app(config, mcp_config, root=cwd, instructions=instructions,
                               memory=memory, commands=commands,
                               instruction_files=instruction_files, skills=skills,
                               skill_warnings=skill_warnings, hooks=hooks,
                               hook_warnings=hook_warnings, agents=agents,
                               agent_warnings=agent_warnings, worktrees=worktrees,
                               worktree_warnings=worktree_warnings,
                               coordinator=coordinated, config_path=path))


GITIGNORE_HINT = ("建议在 .gitignore 中加入 .mycoder/worktrees/ 和 "
                  ".mycoder/worktree_session.json，避免 Worktree 被提交")


def load_worktrees(cwd: Path) -> tuple[Any, list[str]]:
    """(WorktreeManager or None, warnings)."""
    from mycoder.worktree import WorktreeError, WorktreeManager

    try:
        manager = WorktreeManager(cwd)
    except WorktreeError as e:
        log.info("worktrees off: %s", e)
        return None, []
    warnings = list(manager.warnings)
    if not manager.is_ignored_by_git():
        warnings.append(GITIGNORE_HINT)
    return manager, warnings


async def run_app(config: Any, mcp_config: Any, *, app_factory: Callable[..., Any] | None = None,
                  manager: Any = None, root: Path | None = None, instructions: str = "",
                  memory: Any = None, commands: Any = None,
                  instruction_files: Sequence[Path] = (), skills: Any = None,
                  skill_warnings: Sequence[str] = (), hooks: Any = None,
                  hook_warnings: Sequence[str] = (), agents: Any = None,
                  agent_warnings: Sequence[str] = (), worktrees: Any = None,
                  worktree_warnings: Sequence[str] = (), coordinator: bool = False,
                  config_path: Path | None = None) -> int:
    """Connect the MCP servers, run the TUI and close the connections, all in one event
    loop: the SDK's streams belong to the loop that created them (ch07 F9 / F11).
    With ``root`` the session archive is on and expired sessions are cleaned up in the
    background (ch09 F23). With ``skills`` every whitelist is checked once the MCP tools
    are known; an unknown tool stops the start (ch11 F16)."""
    from mycoder.mcp import McpManager

    if app_factory is None:
        from mycoder.tui.app import MyCoderApp as app_factory
    cleanup: asyncio.Task[int] | None = None
    if root is not None:
        from mycoder.context.session import sessions_root
        from mycoder.session import clean_expired

        cleanup = asyncio.create_task(asyncio.to_thread(clean_expired, sessions_root(root)))
    manager = manager or McpManager(__version__)
    try:
        startup = await manager.start(mcp_config)
        startup.warnings[:0] = mcp_config.warnings  # config problems first
        for warning in startup.warnings:
            print(f"⚠ {warning}", file=sys.stderr, flush=True)  # visible before the TUI
        if startup.tools:
            log.info("mcp tools registered: %d", len(startup.tools))
        notices = list(startup.notices())
        extra: dict[str, Any] = {}
        if skills is not None:
            if not _check_skills(skills, startup.tools, subagents=agents is not None):
                return 1
            notices += [f"⚠ {w}" for w in skill_warnings]
            if commands is not None:
                from mycoder.command import sync_skill_commands

                notices += [f"⚠ {w}" for w in sync_skill_commands(commands, skills.skills())]
            extra["skills"] = skills
        for warning in hook_warnings:
            print(f"⚠ {warning}", file=sys.stderr, flush=True)
        notices += [f"⚠ {w}" for w in hook_warnings]
        if hooks is not None:
            notices += _hook_notices(hooks, root)
            extra["hooks"] = hooks
        for warning in agent_warnings:  # ch13 F6
            print(f"⚠ {warning}", file=sys.stderr, flush=True)
        notices += [f"⚠ {w}" for w in agent_warnings]
        if agents is not None:
            extra["agents"] = agents
        notices += [f"⚠ {w}" for w in worktree_warnings]  # ch14 F31/F34
        if worktrees is not None:
            extra["worktrees"] = worktrees
        if coordinator:  # ch15
            extra["coordinator"] = True
        if config_path is not None:
            extra["config_path"] = config_path
        app = app_factory(config, extra_tools=startup.tools, notices=notices,
                          instructions=instructions, memory=memory,
                          persist_sessions=root is not None, commands=commands,
                          instruction_files=instruction_files, **extra)
        try:
            await app.run_async()
        finally:
            finish = getattr(app, "finish_hooks", None)
            if finish is not None:  # SessionEnd + background hooks, at most a few seconds
                await finish()
        if getattr(app, "has_background", False):
            print(SAVING_MEMORY, file=sys.stderr, flush=True)
            await app.wait_background(MEMORY_EXIT_WAIT)
    finally:
        await manager.close()
        if cleanup is not None:
            try:
                await cleanup
            except Exception:
                log.exception("session cleanup failed")
    return 0


def _hook_notices(hooks: Any, root: Path | None) -> list[str]:
    """ch12 F32: project hooks run commands from a repository, so say so on every start."""
    if root is None:
        return []
    project = [r for r in hooks.rules if r.source.is_relative_to(root)]
    if not project:
        return []
    log.info("project hooks enabled: %d from %s", len(project), project[0].source)
    return [f"⚠ {PROJECT_HOOKS.format(n=len(project), path=project[0].source)}"]


SUBAGENT_TOOLS = ("Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage",  # ch13
                  "TeamCreate", "TeamDelete", "TeamTaskCreate", "TeamTaskGet",  # ch15
                  "TeamTaskList", "TeamTaskUpdate")


def _check_skills(skills: Any, mcp_tools: Sequence[Any], subagents: bool = False) -> bool:
    """ch11 F16: every whitelist entry must name a core tool, a connected MCP tool or
    load_skill. Prints the problems and returns False otherwise."""
    from mycoder.skills import LOAD_SKILL
    from mycoder.tools import default_registry

    skills.set_known_tools([*default_registry().names(), *(t.name for t in mcp_tools),
                            LOAD_SKILL, *(SUBAGENT_TOOLS if subagents else ())])
    errors = skills.tool_errors()
    for error in errors:
        print(f"Skill 校验失败：{error}", file=sys.stderr)
    if errors:
        log.error("skill validation failed: %d unknown tool(s)", len(errors))
        return False
    log.info("skills ready: %d", len(skills.skills()))
    return True


def main() -> None:
    sys.exit(run())
