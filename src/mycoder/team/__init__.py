"""Agent teams (ch15): a lead, long-lived teammates, a shared task list and mailboxes.
No dependency on the TUI or textual."""

from mycoder.task.names import AgentNameRegistry
from mycoder.team.backend import SpawnRequest, detect_backend, new_backend
from mycoder.team.filelock import LockTimeout, file_lock
from mycoder.team.mailbox import Mailbox, Message, MessageType
from mycoder.team.manager import TeamManager, worktree_name
from mycoder.team.member import MemberBinding, compose_run, finish_segment, idle_text
from mycoder.team.model import (
    LEAD,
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
from mycoder.team.prompts import TEAM_SUFFIX, TEAM_UPDATE_PROMPT, team_update
from mycoder.team.store import atomic_write_json, read_json, sanitize
from mycoder.team.tasks import TaskBoard, TaskBoardError, TaskStatus, TeamTask
from mycoder.team.tools import team_admin_tools, team_task_tools

__all__ = [
    "LEAD", "TEAM_SUFFIX", "TEAM_UPDATE_PROMPT", "AgentNameRegistry", "BackendType",
    "LockTimeout", "Mailbox", "Member", "MemberBinding", "MemberExistsError",
    "MemberNotFoundError", "Message", "MessageType", "SpawnRequest", "TaskBoard",
    "TaskBoardError", "TaskStatus", "Team", "TeamError", "TeamHasActiveMembersError",
    "TeamManager", "TeamNotFoundError", "TeamTask", "TeammateSpawnError",
    "atomic_write_json", "compose_run", "detect_backend", "file_lock", "finish_segment",
    "idle_text", "new_backend", "read_json", "sanitize", "team_admin_tools",
    "team_task_tools", "team_update", "worktree_name",
]
