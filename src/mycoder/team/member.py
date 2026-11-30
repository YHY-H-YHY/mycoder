"""One teammate's working state and the start of each segment (ch15 F29/F34/F35).

A teammate works in segments: each segment starts by taking every unread message and
turning them into the segment's first user message (stored in the history, so a resumed
teammate still remembers them). The segment's permission mode is decided here too.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mycoder.permission import Mode
from mycoder.team.mailbox import Mailbox, Message, MessageType
from mycoder.team.model import Team
from mycoder.team.prompts import incoming_messages, team_context

SHUTDOWN = "shutdown"
CONTINUE = "continue"
IDLE = "idle"
SHUTDOWN_NOTE = "[shutdown] {name} 已同意收工并退出（Worktree 保留在 {path}，分支 {branch}）"

IDLE_REPLY_MAX = 4000
START_NOTE = "请阅读上面的消息并开始工作。"


@dataclass(eq=False)
class MemberBinding:
    """Attached to the teammate's Agent as ``agent.team``."""

    team: Team
    member_name: str
    agent_id: str
    worktree: str
    mode: Mode = Mode.DEFAULT  # the mode of the next segment (PLAN until approved)
    first: bool = True  # the next segment is the first one: add <team-context>
    shutdown: bool = False  # the teammate approved a shutdown_request

    @property
    def mailbox(self) -> Mailbox:
        return Mailbox(self.team.mailbox_dir)


async def compose_run(binding: MemberBinding) -> tuple[str, Mode] | None:
    """The next segment's first user message and mode; None when there is no mail."""
    messages = await binding.mailbox.take_unread(binding.agent_id)
    if not messages:
        return None
    for msg in messages:
        if msg.type is MessageType.PLAN_APPROVAL_RESPONSE and msg.approve is True:
            binding.mode = Mode.DEFAULT  # the lead's mode (fixed to default, F35)
    parts: list[str] = []
    if binding.first:
        binding.team.reload_members_locked()  # read-only refresh of the roster
        parts.append(team_context(binding.team, binding.member_name, binding.agent_id,
                                  binding.worktree))
    parts.append(incoming_messages(messages))
    parts.append(START_NOTE)
    binding.first = False
    return "\n\n".join(parts), binding.mode


def idle_text(name: str, reply: str = "", reason: str = "available") -> str:
    head = f"[idle] {name} (reason: {reason})"
    reply = reply.strip()
    if not reply:
        return head
    if len(reply) > IDLE_REPLY_MAX:
        reply = reply[:IDLE_REPLY_MAX] + "…（已截断）"
    return f"{head}\n\n{reply}"


async def finish_segment(binding: MemberBinding, reply: str, reason: str = "available"
                         ) -> str:
    """After a segment (F30): SHUTDOWN (the member left the team), CONTINUE (more mail:
    start the next segment) or IDLE (marked idle, the lead was told)."""
    team, mailbox = binding.team, binding.mailbox
    if binding.shutdown:
        member = await team.remove_member(binding.member_name)
        path = member.worktree_path if member is not None else binding.worktree
        branch = member.branch if member is not None else ""
        await mailbox.write(team.lead_agent_id, Message(binding.member_name, SHUTDOWN_NOTE.format(
            name=binding.member_name, path=path, branch=branch)))
        return SHUTDOWN
    if mailbox.has_unread(binding.agent_id):
        return CONTINUE
    await team.set_member_active(binding.member_name, False)
    await mailbox.write(team.lead_agent_id,
                        Message(binding.member_name, idle_text(binding.member_name, reply, reason)))
    return IDLE


def has_team_context(history: list) -> bool:
    """True when a restored history already carries the first segment's <team-context>."""
    return any(getattr(m, "role", "") == "user" and "<team-context>" in str(m.content)
               for m in history)


def session_archive(session_dir: str) -> Path:
    from mycoder.session import ARCHIVE_NAME

    return Path(session_dir) / ARCHIVE_NAME
