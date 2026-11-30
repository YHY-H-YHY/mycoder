"""TeamManager: teams of one project, spawning, messaging and the teammate lifecycle
(ch15 F1-F6, F14-F17, F23-F33)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mycoder.permission import Mode
from mycoder.team.backend import Backend, SpawnRequest, detect_backend, new_backend
from mycoder.team.mailbox import Mailbox, Message, MessageType, now_iso
from mycoder.team.member import (
    CONTINUE,
    SHUTDOWN,
    MemberBinding,
    compose_run,
    finish_segment,
    has_team_context,
)
from mycoder.team.model import (
    CONFIG_NAME,
    LEAD,
    MAILBOX_DIR,
    BackendType,
    Member,
    MemberExistsError,
    MemberNotFoundError,
    Team,
    TeamError,
    TeamHasActiveMembersError,
    TeammateSpawnError,
    TeamNotFoundError,
)
from mycoder.team.prompts import TEAM_SUFFIX
from mycoder.team.store import atomic_write_json, read_json, sanitize
from mycoder.team.tasks import TaskBoard

log = logging.getLogger("mycoder.team")

GENERAL = "general-purpose"
NO_WORKTREE = "当前目录不是 git 仓库根目录，无法为队员创建 Worktree"
NO_TEAM = "还没有 Team，请先用 TeamCreate 创建"
KILL_WAIT = 5.0  # seconds a cancelled in-process teammate gets to stop
SKIPPED = "跳过 Team 目录 {path}：{reason}"


def default_teams_dir() -> Path:
    """``~/.mycoder/teams`` (F1); the tests point it at a temporary directory."""
    from mycoder import paths

    return paths.mycoder_home() / "teams"


def worktree_name(team: Team, member: str) -> str:
    return f"team-{team.sanitized_name}/{member}"


class TeamManager:
    def __init__(self, teams_dir: Path, project_root: Path, *, worktrees: Any = None,
                 tasks: Any = None, names: Any = None,
                 backend_factory: Callable[..., Backend] = new_backend,
                 detect: Callable[[], BackendType] = detect_backend,
                 config_path: Path | None = None, fork_teammate: bool = False) -> None:
        from mycoder.task.names import AgentNameRegistry

        self.dir = Path(teams_dir)
        self.project_root = os.path.realpath(project_root)
        self.worktrees = worktrees
        self.tasks = tasks
        self.names = names if names is not None else (
            tasks.names if tasks is not None else AgentNameRegistry())
        self._backend_factory = backend_factory
        self._detect = detect
        self.config_path = config_path
        self.fork_teammate = fork_teammate
        # Set by the app once the lead agent exists.
        self.lead: Any = None
        self.catalog: Any = None
        self.environment_for: Callable[[Path], str] | None = None
        self.resolve_provider: Callable[[str], Any] | None = None
        self.provider_name = ""
        self.teams: dict[str, Team] = {}
        self.warnings: list[str] = []
        self._lock = asyncio.Lock()
        self._bindings: dict[str, MemberBinding] = {}  # in-process teammates by agent id
        self._agents: dict[str, Any] = {}
        self._writers: dict[str, Any] = {}
        self._seg_locks: dict[str, asyncio.Lock] = {}
        self._load()
        if tasks is not None:
            tasks.add_listener(self.on_task_done)

    # ---- loading (F5) ----

    def _load(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            children = sorted(self.dir.iterdir())
        except OSError as e:
            self.warnings.append(f"Team 目录不可用：{self.dir}（{type(e).__name__}）")
            return
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                team = Team.from_dict(read_json(child / CONFIG_NAME), child)
            except FileNotFoundError:
                continue
            except (OSError, ValueError, TypeError) as e:
                self.warnings.append(SKIPPED.format(path=child, reason=e))
                log.warning("team dir %s skipped: %s", child.name, type(e).__name__)
                continue
            if team.project_root and os.path.normcase(team.project_root) \
                    != os.path.normcase(self.project_root):
                continue  # another project's team
            self.teams[team.sanitized_name] = team
        log.info("teams loaded: %d", len(self.teams))

    async def refresh_liveness(self) -> None:
        """F5: teammates whose pane / task is gone are idle now."""
        for team in list(self.teams.values()):
            for m in team.teammates:
                if m.is_active is False:
                    continue
                alive = False
                with contextlib.suppress(Exception):
                    alive = await self.backend(m.backend_type).alive(m, team.mailbox_dir)
                if not alive:
                    await team.set_member_active(m.name, False)

    # ---- queries ----

    def backend(self, kind: BackendType) -> Backend:
        return self._backend_factory(kind, kill_task=self._kill_task)

    def _kill_task(self, agent_id: str) -> bool:
        return self.tasks.stop(agent_id) if self.tasks is not None else False

    def list(self) -> list[Team]:
        return sorted(self.teams.values(), key=lambda t: t.created_at)

    def has_teams(self) -> bool:
        return bool(self.teams)

    def latest(self) -> Team | None:
        teams = self.list()
        return teams[-1] if teams else None

    def get(self, name: str) -> Team | None:
        key = (name or "").strip()
        if key in self.teams:
            return self.teams[key]
        with contextlib.suppress(ValueError):
            key = sanitize(key)
            if key in self.teams:
                return self.teams[key]
        return next((t for t in self.teams.values() if t.name == name), None)

    def require(self, name: str) -> Team:
        team = self.get(name)
        if team is None:
            raise TeamNotFoundError(f"没有名为 {name} 的 Team")
        return team

    def team_for(self, caller: Any, team_name: str = "") -> Team:
        """The team a tool call works on: the teammate's own team, or (the lead) the named
        or most recently created one."""
        binding = getattr(caller, "team", None)
        if binding is not None:
            return binding.team
        if team_name:
            return self.require(team_name)
        team = self.latest()
        if team is None:
            raise TeamError(NO_TEAM)
        return team

    def find_member(self, name: str) -> tuple[Team, Member] | None:
        for team in self.list():
            m = team.member(name)
            if m is not None and m.agent_id != team.lead_agent_id:
                return team, m
        return None

    # ---- create / delete (F3, F6) ----

    async def create(self, name: str, description: str = "") -> Team:
        try:
            base = sanitize(name)
        except ValueError as e:
            raise TeamError(str(e)) from None
        async with self._lock:
            sanitized, n = base, 2
            while sanitized in self.teams or (self.dir / sanitized).exists():
                sanitized, n = f"{base}-{n}", n + 1
            team = Team(name=name.strip(), sanitized_name=sanitized, backend=self._detect(),
                        dir=self.dir / sanitized, project_root=self.project_root,
                        description=description.strip(),
                        members=[Member(LEAD, LEAD, agent_type="lead", is_active=None)])
            tmp = self.dir / f".{sanitized}.tmp-{secrets.token_hex(3)}"
            try:
                (tmp / MAILBOX_DIR).mkdir(parents=True)
                atomic_write_json(tmp / CONFIG_NAME, team.to_dict())
                os.replace(tmp, team.dir)
            except OSError as e:
                shutil.rmtree(tmp, ignore_errors=True)
                raise TeamError(f"创建 Team {sanitized} 失败：{type(e).__name__}: {e}") from None
            self.teams[sanitized] = team
        log.info("team %s created (backend=%s)", sanitized, team.backend.value)
        return team

    async def delete(self, name: str, force: bool = False) -> Team:
        team = self.require(name)
        team.reload_members_locked()
        busy = [m.name for m in team.teammates if m.is_active is not False]
        if busy and not force:
            raise TeamHasActiveMembersError(
                f"Team {team.sanitized_name} 还有活跃成员：{'、'.join(busy)}"
                "（等它们空闲，或加 --force / force=true 强制删除）")
        for m in team.teammates:
            await self._cleanup_member(team, m, remove_files=True)
        await self._remove_left_worktrees(team)
        shutil.rmtree(team.dir, ignore_errors=True)
        self.teams.pop(team.sanitized_name, None)
        log.info("team %s deleted (force=%s)", team.sanitized_name, force)
        return team

    async def _remove_left_worktrees(self, team: Team) -> None:
        """F6: Worktrees of members that already left (shutdown / kill keep them for the
        merge) belong to the team too and go with it."""
        if self.worktrees is None:
            return
        from mycoder.worktree import ExitOptions

        prefix = f"team-{team.sanitized_name}/"
        for wt in list(self.worktrees.list()):
            if not wt.name.startswith(prefix):
                continue
            try:
                await self.worktrees.remove(wt.name, ExitOptions(discard_changes=True))
            except Exception as e:
                log.warning("team %s: worktree not removed (%s)", team.sanitized_name,
                            type(e).__name__)

    async def kill_member(self, member_name: str) -> tuple[Team, Member]:
        found = self.find_member(member_name)
        if found is None:
            raise MemberNotFoundError(f"没有名为 {member_name} 的队员")
        team, member = found
        await self._cleanup_member(team, member, remove_files=False)
        await team.remove_member(member.name)
        log.info("team %s: member killed", team.sanitized_name)
        return team, member

    async def _cleanup_member(self, team: Team, m: Member, *, remove_files: bool) -> None:
        self._bindings.pop(m.agent_id, None)
        self._agents.pop(m.agent_id, None)
        try:
            await self.backend(m.backend_type).kill(m, team.mailbox_dir)
        except Exception as e:  # never stop a cleanup halfway
            log.warning("team %s: kill failed (%s)", team.sanitized_name, type(e).__name__)
        task = self.tasks.get(m.agent_id) if self.tasks is not None else None
        if task is not None and task.handle is not None and not task.handle.done():
            with contextlib.suppress(Exception):
                await asyncio.wait({task.handle}, timeout=KILL_WAIT)
        writer = self._writers.pop(m.agent_id, None)
        if writer is not None:
            writer.close()
        self.names.unregister_id(m.agent_id)
        if not remove_files:
            return
        wt = worktree_name(team, m.name)
        if self.worktrees is not None and self.worktrees.get(wt) is not None:
            from mycoder.worktree import ExitOptions

            try:
                await self.worktrees.remove(wt, ExitOptions(discard_changes=True))
            except Exception as e:
                log.warning("team %s: worktree not removed (%s)", team.sanitized_name,
                            type(e).__name__)
        if m.session_dir:
            shutil.rmtree(m.session_dir, ignore_errors=True)

    # ---- spawning (F14-F19) ----

    def _definition(self, kind: str) -> Any:
        if self.catalog is None:
            raise TeamError("没有可用的 Agent 角色目录")
        if kind:
            definition = self.catalog.resolve(kind)
            if definition is None:
                names = "、".join(self.catalog.names()) or "（无）"
                raise TeamError(f"未知 subagent_type：{kind}。可用：{names}")
            return definition
        if self.fork_teammate:
            return self.catalog.fork_definition()
        definition = self.catalog.resolve(GENERAL)
        if definition is None:
            raise TeamError(f"缺少内置角色 {GENERAL}")
        return definition

    async def spawn_teammate(self, parent: Any, args: dict[str, Any]) -> str:
        from mycoder.context.session import new_session_id, sessions_root
        from mycoder.subagent import INHERIT
        from mycoder.worktree import WorktreeError, validate_slug

        team = self.require(str(args.get("team_name") or ""))
        name = str(args.get("name") or "").strip()
        prompt = str(args.get("prompt") or "").strip()
        if not name:
            raise TeamError("派生队员时 name 必填（作为队员名）")
        try:
            validate_slug(name)
        except ValueError as e:
            raise TeamError(f"队员名不合法：{e}") from None
        if "/" in name or name == LEAD:
            raise TeamError(f"队员名不合法：{name}")
        team.reload_members_locked()
        if team.member(name) is not None:
            raise MemberExistsError(f"Team {team.sanitized_name} 已有成员 {name}；"
                                    "要给它新任务请用 SendMessage")
        if self.worktrees is None:
            raise TeamError(NO_WORKTREE)
        definition = self._definition(str(args.get("subagent_type") or "").strip())
        plan = args.get("plan_mode_required") is True
        model = str(args.get("model") or "").strip() or definition.model
        model = "" if model == INHERIT else model
        agent_id = f"agent-{secrets.token_hex(4)}"
        wt_name = worktree_name(team, name)
        try:
            wt = await self.worktrees.create(wt_name, "HEAD", manual=True)
        except (WorktreeError, ValueError) as e:
            raise TeamError(f"无法为队员创建 Worktree：{e}") from None
        session_dir = sessions_root(Path(self.project_root_path)) / new_session_id()
        member = Member(name=name, agent_id=agent_id,
                        agent_type="" if definition.is_fork else definition.name,
                        model=model, worktree_path=str(wt.path), branch=wt.branch,
                        backend_type=team.backend, is_active=True,
                        plan_mode_required=plan, session_dir=str(session_dir))
        mailbox = Mailbox(team.mailbox_dir)
        added = False
        try:
            await mailbox.write(agent_id, Message(LEAD, prompt))
            await team.add_member(member)
            added = True
            self.names.register(name, agent_id)
            history = self._fork_history(parent) if definition.is_fork else []
            req = SpawnRequest(team.sanitized_name, name, agent_id, str(wt.path),
                               str(session_dir), str(self.project_root_path),
                               str(team.mailbox_dir),
                               config_path=str(self.config_path or ""),
                               provider=self.provider_name, agent_type=member.agent_type,
                               model=model, plan_mode_required=plan)
            if team.backend is BackendType.IN_PROCESS:
                self._build_in_process(parent, team, member, definition, history)
                req.start = lambda: self._start_segment(agent_id)
            elif history:
                self._write_history(member, history)
            pane = await self.backend(team.backend).spawn(req)
            if pane:
                member.pane_id = pane
                await team.update_member(name, pane_id=pane)
        except Exception as e:
            await self._rollback(team, member, added)
            if isinstance(e, TeamError):
                raise
            log.exception("team %s: spawn failed", team.sanitized_name)
            raise TeammateSpawnError(f"启动队员失败：{type(e).__name__}: {e}") from None
        log.info("team %s: teammate %s spawned (%s)", team.sanitized_name, agent_id,
                 team.backend.value)
        return json.dumps({
            "member_name": name, "agent_id": agent_id, "worktree": str(wt.path),
            "branch": wt.branch, "backend": team.backend.value, "pane_id": member.pane_id,
            "message": "队员已启动。它每段工作结束时你会收到 <team-update>（idle 通知）；"
                       "给它新任务用 SendMessage。"}, ensure_ascii=False)

    @property
    def project_root_path(self) -> Path:
        return Path(self.project_root)

    async def _rollback(self, team: Team, member: Member, added: bool) -> None:
        with contextlib.suppress(Exception):
            await self._cleanup_member(team, member, remove_files=True)
        if added:
            with contextlib.suppress(Exception):
                await team.remove_member(member.name)
        with contextlib.suppress(OSError):
            Mailbox(team.mailbox_dir).path(member.agent_id).unlink()

    @staticmethod
    def _fork_history(parent: Any) -> list[Any]:
        from mycoder.subagent import build_forked_messages

        return list(build_forked_messages(parent.fork_prefix()))

    def _writer(self, member: Member) -> Any:
        from mycoder.session import ARCHIVE_NAME, SessionWriter

        model = member.model or (self.lead.provider.config.model if self.lead is not None
                                 else "")
        return SessionWriter(Path(member.session_dir) / ARCHIVE_NAME, model)

    def _write_history(self, member: Member, history: list[Any]) -> None:
        writer = self._writer(member)
        try:
            writer.append(history)
        finally:
            writer.close()

    def _build_in_process(self, parent: Any, team: Team, member: Member, definition: Any,
                          history: list[Any], *, first: bool = True) -> Any:
        from mycoder.agent.subagent import child_registry
        from mycoder.conversation import Conversation
        from mycoder.providers.base import SystemPrompt
        from mycoder.tools.filter import apply_agent_tool_filter

        if parent is None:
            raise TeamError("Lead 尚未就绪，无法启动同进程队员")
        wt = Path(member.worktree_path)
        names = parent.registry.names()
        if definition.is_fork:
            allowed = apply_agent_tool_filter(names, teammate=True)
            stable = parent.system.stable
        else:
            allowed = apply_agent_tool_filter(
                names, custom=definition.is_custom, allowed=definition.tools,
                disallowed=definition.disallowed_tools, teammate=True)
            parts = [definition.system_prompt.strip(), parent.skills_text]
            stable = "\n\n".join(p for p in parts if p)
        stable = f"{stable}\n\n{TEAM_SUFFIX}" if stable else TEAM_SUFFIX
        env = self.environment_for(wt) if self.environment_for is not None \
            else parent.system.environment
        writer = self._writer(member)
        if history and first:
            writer.append(history)
        conversation = Conversation(history, on_commit=writer.append,
                                    on_replace=writer.compacted)
        provider = self.resolve_provider(member.model) \
            if member.model and self.resolve_provider is not None else None
        child = parent.build_child(
            registry=child_registry(parent.registry, allowed), system=SystemPrompt(stable, env),
            provider=provider, label=member.name, kind="team",
            max_turns=definition.max_turns, dont_ask=True, cwd=wt,
            permissions=parent.permissions.scoped(wt), conversation=conversation)
        binding = MemberBinding(team, member.name, member.agent_id, member.worktree_path,
                                mode=Mode.PLAN if member.plan_mode_required else Mode.DEFAULT,
                                first=first)
        child.team = binding
        self._bindings[member.agent_id] = binding
        self._agents[member.agent_id] = child
        self._writers[member.agent_id] = writer
        return child

    def _seg_lock(self, agent_id: str) -> asyncio.Lock:
        lock = self._seg_locks.get(agent_id)
        if lock is None:
            lock = self._seg_locks[agent_id] = asyncio.Lock()
        return lock

    async def _start_segment(self, agent_id: str) -> bool:
        """Start the next segment of an in-process teammate if it is not running and has
        mail (F29/F31). True when a segment started."""
        async with self._seg_lock(agent_id):
            return await self._start_segment_locked(agent_id)

    async def _start_segment_locked(self, agent_id: str) -> bool:
        binding, child = self._bindings.get(agent_id), self._agents.get(agent_id)
        if binding is None or child is None or self.tasks is None:
            return False
        task = self.tasks.get(agent_id)
        if task is not None and not task.status.terminal:
            return False  # running: the mail waits for the next segment
        composed = await compose_run(binding)
        if composed is None:
            return False
        text, mode = composed
        team = binding.team
        await team.set_member_active(binding.member_name, True)
        if task is None:
            self.tasks.launch(child, text, mode=mode, name=binding.member_name,
                              description=f"团队 {team.sanitized_name} 队员",
                              task_id=agent_id, team=team.sanitized_name)
        else:
            self.tasks.resume(task, text, mode)
        log.info("team %s: segment started for %s (mode=%s)", team.sanitized_name,
                 agent_id, mode.value)
        return True

    async def on_task_done(self, task: Any) -> None:
        """TaskManager listener (F30)."""
        if not getattr(task, "team", ""):
            return
        binding = self._bindings.get(task.id)
        if binding is None:
            return  # killed / removed
        async with self._seg_lock(task.id):
            if self._bindings.get(task.id) is not binding:
                return
            status = task.status.value
            reason = {"completed": "available", "failed": "error",
                      "cancelled": "cancelled"}.get(status, status)
            reply = task.result if status == "completed" else (task.error or task.result)
            outcome = await finish_segment(binding, reply, reason)
            if outcome == SHUTDOWN:
                self._bindings.pop(task.id, None)
                self._agents.pop(task.id, None)
                writer = self._writers.pop(task.id, None)
                if writer is not None:
                    writer.close()
                self.names.unregister_id(task.id)
                return
            if outcome == CONTINUE:
                await self._start_segment_locked(task.id)

    async def _restore_in_process(self, team: Team, member: Member) -> None:
        """F31: rebuild a teammate of an earlier run from its session archive."""
        from mycoder.session import load_session

        history: list[Any] = []
        if Path(member.session_dir).is_dir():
            with contextlib.suppress(OSError):
                history = load_session(Path(member.session_dir)).messages
        definition = self._definition(member.agent_type) if member.agent_type \
            else self._definition("")
        self._build_in_process(self.lead, team, member, definition, history,
                               first=not has_team_context(history))
        self.names.register(member.name, member.agent_id)
        log.info("team %s: teammate %s restored (%d messages)", team.sanitized_name,
                 member.agent_id, len(history))

    # ---- messaging (F23-F28) ----

    def routes(self, caller: Any, to: str) -> bool:
        if getattr(caller, "team", None) is not None:
            return True
        to = (to or "").strip()
        if to == "*":
            return self.has_teams()
        return any(t.member(to) is not None for t in self.teams.values())

    def _lead_team(self, to: str) -> Team:
        if to == "*":
            team = self.latest()
            if team is None:
                raise TeamError(NO_TEAM)
            return team
        for team in reversed(self.list()):
            team.reload_members_locked()
            if team.member(to) is not None:
                return team
        agent_id = self.names.resolve(to)
        if agent_id is not None:
            for team in self.teams.values():
                if team.member(agent_id) is not None:
                    return team
        raise MemberNotFoundError(f"没有名为 {to} 的队员")

    async def send(self, caller: Any, to: str, text: str, kind: str = "text",
                   request_id: str = "", approve: bool | None = None) -> dict[str, Any]:
        try:
            mtype = MessageType((kind or "text").strip())
        except ValueError:
            names = "、".join(t.value for t in MessageType)
            raise TeamError(f"非法消息类型：{kind}（可选 {names}）") from None
        to = (to or "").strip()
        binding: MemberBinding | None = getattr(caller, "team", None)
        if binding is not None:
            team, sender, sender_id = binding.team, binding.member_name, binding.agent_id
        else:
            team = self._lead_team(to)
            sender = sender_id = team.lead_agent_id
        team.reload_members_locked()
        if to == "*":
            if mtype in (MessageType.SHUTDOWN_RESPONSE, MessageType.PLAN_APPROVAL_RESPONSE):
                raise TeamError(f"{mtype.value} 不能广播")
            recipients = [m for m in team.members if m.agent_id != sender_id]
            if not recipients:
                raise TeamError("团队里没有其他成员")
        else:
            target = team.member(to)
            if target is None:
                resolved = self.names.resolve(to)
                target = team.member(resolved) if resolved else None
            if target is None:
                raise MemberNotFoundError(f"团队 {team.sanitized_name} 中没有成员 {to}")
            if target.agent_id == sender_id:
                raise TeamError("不能给自己发消息")
            recipients = [target]
        is_lead = binding is None
        if mtype is MessageType.PLAN_APPROVAL_RESPONSE:
            if not is_lead:
                raise TeamError("plan_approval_response 只能由 Lead 发出")
            if not request_id or approve is None:
                raise TeamError("plan_approval_response 需要 request_id 和 approve")
        if mtype is MessageType.SHUTDOWN_RESPONSE:
            if any(r.agent_id != team.lead_agent_id for r in recipients):
                raise TeamError("shutdown_response 只能发给 Lead")
            if approve is None:
                raise TeamError("shutdown_response 需要 approve")
        if mtype in (MessageType.SHUTDOWN_REQUEST, MessageType.PLAN_APPROVAL_REQUEST) \
                and not request_id:
            request_id = f"req-{secrets.token_hex(4)}"
        stamp = now_iso()
        mailbox = Mailbox(team.mailbox_dir)
        for r in recipients:
            await mailbox.write(r.agent_id, Message(sender, text, stamp, type=mtype,
                                                    request_id=request_id, approve=approve))
        if mtype is MessageType.SHUTDOWN_RESPONSE and approve is True and binding is not None:
            binding.shutdown = True
        notes: list[str] = []
        for r in recipients:
            if r.agent_id == team.lead_agent_id:
                continue
            try:
                await self._deliver(team, r)
            except Exception as e:
                log.warning("team %s: delivery to %s failed (%s)", team.sanitized_name,
                            r.agent_id, type(e).__name__)
                notes.append(f"{r.name}：已写入邮箱，但唤醒失败（{e}）")
        result: dict[str, Any] = {"delivered_to": [r.agent_id for r in recipients],
                                  "timestamp": stamp}
        if request_id:
            result["request_id"] = request_id
        if notes:
            result["warnings"] = notes
        return result

    async def _deliver(self, team: Team, member: Member) -> None:
        if member.backend_type.is_pane:
            if not await self.backend(member.backend_type).alive(member, team.mailbox_dir):
                raise TeamError("队员窗格已不在，可用 /team kill 后重新派生")
            await self.backend(member.backend_type).wake(member)
            return
        if member.agent_id not in self._bindings:
            await self._restore_in_process(team, member)
        await self._start_segment(member.agent_id)

    # ---- the lead's mail (F32) ----

    async def poll_lead_mail(self) -> list[tuple[str, Message]]:
        items: list[tuple[str, Message]] = []
        for team in self.list():
            mailbox = Mailbox(team.mailbox_dir)
            if not mailbox.has_unread(team.lead_agent_id):
                continue
            try:
                messages = await mailbox.take_unread(team.lead_agent_id)
            except Exception as e:  # a busy lock: try again next second
                log.warning("team %s: lead mail not read (%s)", team.sanitized_name,
                            type(e).__name__)
                continue
            items += [(team.sanitized_name, m) for m in messages]
        return items

    async def task_counts(self, team: Team) -> dict[str, int]:
        counts: dict[str, int] = {}
        try:
            tasks = await TaskBoard(team.tasks_path).list()
        except Exception:
            return counts
        for task, _ in tasks:
            if task.assignee:
                counts[task.assignee] = counts.get(task.assignee, 0) + 1
        return counts

    async def shutdown(self) -> None:
        """On exit: in-process teammates stop with the process (their tasks are cancelled
        by the TaskManager); their archives are closed. Pane teammates keep running."""
        for writer in self._writers.values():
            writer.close()
        self._writers.clear()

    def now(self) -> float:
        return time.time()
