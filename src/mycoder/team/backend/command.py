"""The command line of a pane teammate (ch15 F11). The initial task is never on it: it
is written to the teammate's mailbox before the pane starts."""

from __future__ import annotations

import sys
from pathlib import Path

from mycoder.team.backend import SpawnRequest


def member_command(req: SpawnRequest, python: str | None = None) -> list[str]:
    cmd = [python or sys.executable, "-m", "mycoder", "--team-member",
           "--team", req.team_name, "--member", req.member_name,
           "--agent-id", req.agent_id, "--worktree", req.worktree_path,
           "--session-dir", req.session_dir, "--project-root", req.project_root]
    if req.mailbox_dir:  # the team directory, so a different home still finds it
        cmd += ["--team-dir", str(Path(req.mailbox_dir).parent)]
    if req.config_path:
        cmd += ["--config", req.config_path]
    if req.provider:
        cmd += ["--provider", req.provider]
    if req.agent_type:
        cmd += ["--agent-type", req.agent_type]
    if req.model:
        cmd += ["--model", req.model]
    if req.plan_mode_required:
        cmd.append("--plan-mode")
    return cmd
