"""The unified ``Agent`` tool (ch13 F1-F3, F16, F22-F27).

With ``subagent_type`` it starts a defined role from an empty conversation; without it,
a fork child that inherits the parent's conversation, system prompt and tool list and
always runs in the background. A foreground child runs while this tool call waits; after
120 s (or when the user presses Esc) the same running child is handed to the TaskManager.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mycoder.agent.subagent import (
    FORK_NESTED,
    SUB_NESTED,
    MaxTurnsReached,
    SubAgentFailed,
    child_registry,
)
from mycoder.agent.worktree_run import (
    CREATE_FAILED,
    NO_WORKTREE,
    WorktreeLease,
    build_worktree_notice,
)
from mycoder.permission import Mode
from mycoder.providers.base import Provider, SystemPrompt
from mycoder.subagent import (
    FORK_BOILERPLATE,
    INHERIT,
    AgentCatalog,
    Definition,
    build_forked_messages,
    is_fork_context,
)
from mycoder.task.manager import EventSink, TaskManager
from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.filter import AGENT_TOOL, apply_agent_tool_filter
from mycoder.worktree import WorktreeError, WorktreeManager, random_agent_name

log = logging.getLogger("mycoder.subagent")

AUTO_BACKGROUND_SECONDS = 120.0  # F16-2: foreground time (approvals excluded)
TICK = 0.25  # how often the foreground wait re-checks the timer and the Esc flag
UNKNOWN_TYPE = "未知 subagent_type：{name}。可用：{names}"
BG_DISABLED_FORK = "后台已禁用（enable_subagent_background: false），无法 Fork"
NO_PARENT = "Agent 工具只能在 Agent 循环中调用"
TEAMMATE_NO_SPAWN = "队员不能再派生队员或子 Agent"
NO_TEAMS = "当前没有启用 Team 功能"
MAX_TURNS_NOTE = "\n\n（子 Agent 达到最大轮次 {turns}，结果可能不完整）"
STATUS_MESSAGES = {
    "async_launched": "子 Agent 已在后台启动，完成后你会收到 <task-notification>。",
    "timed_out_to_background": "子 Agent 运行超过 {s:g} 秒，已转入后台继续，完成后你会收到 "
                               "<task-notification>。",
    "moved_to_background": "用户把子 Agent 转入了后台，它会继续运行，完成后你会收到 "
                           "<task-notification>。",
}

PROVIDER_RESOLVER = Callable[[str], Provider | None]


def build_description(catalog: AgentCatalog) -> str:
    return (
        "启动一个子 Agent 处理独立的任务。子 Agent 有自己干净的上下文，只把最终结果返回给你，"
        "适合大范围搜索、调研、可以并行的独立子任务，避免中间过程挤占你的上下文。\n"
        "- 传 subagent_type 选择下面的预定义角色（从空白对话开始，看不到你的对话，prompt "
        "里要写清楚背景、范围和期望的输出）。\n"
        "- 不传 subagent_type 则 Fork：子 Agent 继承你当前的完整对话，在后台运行。\n"
        "- run_in_background=true 时后台运行并立即返回 task_id；完成后你会收到 "
        "<task-notification>。可用 TaskList / TaskGet / TaskStop 查看和停止后台任务，"
        "用 SendMessage 给起了 name 的后台 Agent 续派任务。\n"
        "- 一次回复里发起多个 Agent 调用可以并行执行。\n"
        "- team_name：把它派生为该 Team 的长期队员（此时 name 必填，是队员名）。队员在自己的 "
        "Worktree 里工作，每段工作结束你会收到 <team-update>，用 SendMessage 继续派活；"
        "plan_mode_required=true 时队员先提交计划，等你用 plan_approval_response 批准。\n"
        "可用的 subagent_type：\n" + catalog.describe()
    )


@dataclass(eq=False)
class Foreground:
    """A foreground sub-agent of the running turn; the app sets ``detach`` on Esc."""

    label: str
    detach: asyncio.Event = field(default_factory=asyncio.Event)


def _json(task_id: str, status: str, seconds: float) -> str:
    message = STATUS_MESSAGES[status].format(s=seconds)
    return json.dumps({"task_id": task_id, "status": status, "message": message},
                      ensure_ascii=False)


class AgentTool(Tool):
    name = AGENT_TOOL
    display_name = "Agent"
    description = ""  # replaced per instance from the catalog (F3)
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "交给子 Agent 的完整任务说明"},
            "description": {"type": "string", "description": "一句话描述任务（3-10 个字）"},
            "subagent_type": {"type": "string",
                              "description": "预定义角色名；不传则 Fork 当前对话（后台运行）"},
            "model": {"type": "string",
                      "description": "可选：inherit、已配置的供应商名，或当前供应商下的模型名"},
            "run_in_background": {"type": "boolean", "description": "true 时在后台运行"},
            "name": {"type": "string", "description": "可选：给子 Agent 起名，供 SendMessage 使用"},
            "team_name": {"type": "string",
                          "description": "可选：派生为该 Team 的队员（name 必填）"},
            "plan_mode_required": {"type": "boolean",
                                   "description": "可选：队员须先提交计划、经 Lead 批准后再动手"},
        },
        "required": ["prompt", "description"],
    }
    key_param = "description"
    read_only = True  # no side effects of its own; the child's calls are checked as usual
    timeout = 24 * 3600.0  # the foreground wait ends itself (finish / background / cancel)

    def __init__(self, catalog: AgentCatalog, manager: TaskManager, *,
                 background_enabled: bool = True,
                 resolve_provider: PROVIDER_RESOLVER | None = None,
                 auto_background: float = AUTO_BACKGROUND_SECONDS,
                 clock: Callable[[], float] = time.monotonic,
                 worktrees: WorktreeManager | None = None,
                 environment_for: Callable[[Path], str] | None = None,
                 teams: Any = None) -> None:
        self.catalog = catalog
        self.manager = manager
        self.background_enabled = background_enabled
        self.resolve_provider = resolve_provider
        self.auto_background = auto_background
        self._clock = clock
        self.worktrees = worktrees  # ch14: None outside a git repository root
        self.environment_for = environment_for  # a directory's environment section
        self.teams = teams  # ch15: the TeamManager (None = no team branch)
        self.description = build_description(catalog)

    def _provider(self, model: str) -> Provider | None:
        if not model or model == INHERIT or self.resolve_provider is None:
            return None
        return self.resolve_provider(model)

    @staticmethod
    def _stable(definition: Definition, parent: Any) -> str:
        """A defined role's system prompt, plus the Skill catalog so load_skill makes sense."""
        parts = [definition.system_prompt.strip()]
        if parent.skills_text:
            parts.append(parent.skills_text)
        return "\n\n".join(p for p in parts if p)

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        parent = ctx.agent
        if parent is None:
            return ToolResult.error(NO_PARENT)
        prompt = str(args.get("prompt") or "").strip()
        description = " ".join(str(args.get("description") or "").split())
        if not prompt:
            return ToolResult.error("prompt 不能为空")
        if not description:
            return ToolResult.error("description 不能为空")
        # F25: the caller, then the boilerplate fallback.
        if parent.is_fork or is_fork_context(parent.fork_prefix()):
            return ToolResult.error(FORK_NESTED)
        if parent.is_subagent:
            return ToolResult.error(SUB_NESTED)
        if str(args.get("team_name") or "").strip():  # ch15 F14-F16
            return await self._team(parent, args)

        kind = str(args.get("subagent_type") or "").strip()
        if kind:
            definition = self.catalog.resolve(kind)
            if definition is None:
                names = "、".join(self.catalog.names()) or "（无）"
                return ToolResult.error(UNKNOWN_TYPE.format(name=kind, names=names))
        else:
            definition = self.catalog.fork_definition()
        if definition.is_fork and not self.background_enabled:
            return ToolResult.error(BG_DISABLED_FORK)

        parent_mode: Mode = parent.turn_mode
        mode = Mode.PLAN if parent_mode is Mode.PLAN \
            else (definition.permission_mode or parent_mode)
        background = definition.is_fork or definition.background \
            or args.get("run_in_background") is True
        background = background and self.background_enabled
        name = str(args.get("name") or "").strip()
        model = str(args.get("model") or "").strip() or definition.model
        provider = self._provider(model)

        all_names = parent.registry.names()
        if definition.is_fork:
            allowed = apply_agent_tool_filter(all_names, background=True)
            child = parent.build_child(
                registry=child_registry(parent.registry, all_names), system=parent._system(),
                history=build_forked_messages(parent.fork_prefix()), provider=provider,
                label=name or "fork", kind="fork", max_turns=definition.max_turns,
                is_fork=True, tool_guard=frozenset(allowed))
            task_text = FORK_BOILERPLATE + prompt
        else:
            allowed = apply_agent_tool_filter(
                all_names, background=background, custom=definition.is_custom,
                allowed=definition.tools, disallowed=definition.disallowed_tools)
            env = parent.system.environment
            isolated: dict[str, Any] = {}
            task_text = prompt
            if definition.isolation:  # ch14 F21/F22
                if self.worktrees is None:
                    return ToolResult.error(NO_WORKTREE)
                wt_name = random_agent_name()
                try:
                    wt = await self.worktrees.create(wt_name, "HEAD", manual=False)
                except WorktreeError as e:
                    return ToolResult.error(CREATE_FAILED.format(error=e))
                if self.environment_for is not None:
                    env = self.environment_for(wt.path)
                isolated = {"cwd": wt.path, "permissions": parent.permissions.scoped(wt.path),
                            "isolation": WorktreeLease(self.worktrees, wt_name,
                                                       parent.ctx.cwd)}
                task_text = build_worktree_notice(parent.ctx.cwd, wt.path) + "\n\n" + prompt
            system = SystemPrompt(self._stable(definition, parent), env)
            child = parent.build_child(
                registry=child_registry(parent.registry, allowed), system=system,
                provider=provider, label=definition.name, kind="agent",
                max_turns=definition.max_turns, dont_ask=definition.dont_ask, **isolated)
        log.info("subagent %s start: %s, mode=%s, tools=%d, model=%s", child.label,
                 "background" if background else "foreground", mode.value,
                 len(allowed), child.provider.config.model)

        if background:
            task = self.manager.launch(child, task_text, mode=mode, name=name,
                                       description=description)
            return ToolResult(_json(task.id, "async_launched", self.auto_background),
                              summary=f"已在后台启动 {task.id}")
        return await self._foreground(parent, child, task_text, mode, name, description,
                                      ctx.emit)

    async def _team(self, parent: Any, args: dict[str, Any]) -> ToolResult:
        from mycoder.team.model import TeamError

        if getattr(parent, "team", None) is not None:
            return ToolResult.error(TEAMMATE_NO_SPAWN)
        if self.teams is None:
            return ToolResult.error(NO_TEAMS)
        try:
            text = await self.teams.spawn_teammate(parent, args)
        except TeamError as e:
            return ToolResult.error(str(e))
        name = str(args.get("name") or "").strip()
        return ToolResult(text, summary=f"队员 {name} 已启动")

    async def _foreground(self, parent: Any, child: Any, task_text: str, mode: Mode,
                          name: str, description: str, emit: Any) -> ToolResult:
        sink = EventSink(forward=emit)
        t0 = self._clock()
        handle = asyncio.create_task(child.run_to_completion(task_text, mode, sink))
        fg = Foreground(child.label)
        parent.foreground.add(fg)
        detached = asyncio.ensure_future(fg.detach.wait())
        status = ""
        active, last = 0.0, t0
        try:
            while not handle.done():
                await asyncio.wait({handle, detached}, timeout=TICK,
                                   return_when=asyncio.FIRST_COMPLETED)
                now = self._clock()
                if sink.pending_approvals == 0:  # time spent waiting for the user is free
                    active += now - last
                last = now
                if handle.done():
                    break
                if not self.background_enabled:
                    if fg.detach.is_set():
                        fg.detach.clear()
                        detached = asyncio.ensure_future(fg.detach.wait())
                    continue
                if fg.detach.is_set():
                    status = "moved_to_background"
                    break
                if active >= self.auto_background:
                    status = "timed_out_to_background"
                    break
        except asyncio.CancelledError:  # the main turn was cancelled
            handle.cancel()
            with contextlib.suppress(BaseException):
                await handle
            raise
        finally:
            detached.cancel()
            parent.foreground.discard(fg)

        if status:
            task = self.manager.adopt(child, handle, sink, mode=mode, name=name,
                                      description=description, start_time=t0)
            log.info("subagent %s moved to background as %s (%s)", child.label, task.id, status)
            return ToolResult(_json(task.id, status, self.auto_background),
                              summary=f"已转入后台 {task.id}")
        return self._result(child, handle, sink)

    @staticmethod
    def _result(child: Any, handle: asyncio.Task[str], sink: EventSink) -> ToolResult:
        tools = f"{sink.tool_count} 次工具调用"
        try:
            text = handle.result()
        except asyncio.CancelledError:
            return ToolResult.error("子 Agent 已被取消")
        except MaxTurnsReached as e:
            log.info("subagent %s hit max turns", child.label)
            body = (e.text or "（没有输出）") + MAX_TURNS_NOTE.format(turns=e.turns)
            return ToolResult(body, summary=f"达到最大轮次（{tools}）")
        except SubAgentFailed as e:
            log.info("subagent %s failed", child.label)
            return ToolResult.error(f"子 Agent 出错：{e}")
        except Exception as e:  # a bug must not reach the main loop (N3)
            log.exception("subagent %s crashed", child.label)
            return ToolResult.error(f"子 Agent 内部错误：{type(e).__name__}: {e}")
        log.info("subagent %s done: %s", child.label, tools)
        return ToolResult(text or "（子 Agent 没有输出）", summary=f"子 Agent 完成（{tools}）")
