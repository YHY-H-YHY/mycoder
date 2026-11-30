"""ch15 F11/F12/F29: the pane teammate process loop, run in this process with a scripted
provider."""

import asyncio
import shutil

from mycoder.providers.base import TextDelta
from mycoder.team import BackendType, Mailbox, Member, Message, MessageType, Team
from mycoder.team import manager as team_manager
from mycoder.team.backend.command import member_command
from mycoder.team.backend.wt import pid_file
from mycoder.team.runner import run_member
from tests.conftest import calls_event
from tests.subagent_support import RouteProvider
from tests.team_support import call, last_user

CONFIG = ("providers:\n  - name: fake\n    protocol: fake\n    model: fake-model\n"
          "    api_key: sk-fake-1234567890\n")


def setup(tmp_path, monkeypatch, route):
    root = tmp_path / "proj"
    wt = root / ".mycoder" / "worktrees" / "team-t+alice"
    wt.mkdir(parents=True)
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    teams_dir = team_manager.default_teams_dir()
    team = Team("t", "t", BackendType.WINDOWS_TERMINAL, teams_dir / "t", project_root=str(root),
                members=[Member("lead", "lead", "lead"),
                         Member("alice", "agent-1", "general-purpose", worktree_path=str(wt),
                                backend_type=BackendType.WINDOWS_TERMINAL, is_active=True,
                                session_dir=str(root / ".mycoder" / "sessions" / "s1"))])
    team.mailbox_dir.mkdir(parents=True)
    team.save_locked()
    provider = RouteProvider(route)
    monkeypatch.setattr("mycoder.providers.registry.create_provider",
                        lambda cfg, client: provider)
    from mycoder.cli import build_parser
    from mycoder.team import SpawnRequest

    req = SpawnRequest("t", "alice", "agent-1", str(wt), str(root / ".mycoder" / "sessions" /
                                                             "s1"),
                       str(root), str(team.mailbox_dir), config_path=str(config))
    args = build_parser().parse_args(member_command(req)[3:])
    return team, provider, args


async def wait_until(pred, timeout=10.0):
    async def loop():
        while not pred():
            await asyncio.sleep(0.05)
    await asyncio.wait_for(loop(), timeout)


async def test_segment_idle_and_exit_when_team_deleted(tmp_path, monkeypatch, fake_protocol):
    team, provider, args = setup(tmp_path, monkeypatch, lambda req: [TextDelta("活干完了")])
    box = Mailbox(team.mailbox_dir)
    await box.write("agent-1", Message("lead", "写 r.txt"))
    task = asyncio.create_task(run_member(args, client_factory=lambda: None))
    await wait_until(lambda: box.has_unread("lead"))
    assert pid_file(team.mailbox_dir, "agent-1").exists()
    [idle] = await box.take_unread("lead")
    assert idle.text.startswith("[idle] alice (reason: available)") and "活干完了" in idle.text
    first = last_user(provider.log[0])
    assert first.startswith("<team-context>") and "写 r.txt" in first
    assert "Agent" not in provider.log[0].tools and "SendMessage" in provider.log[0].tools
    team.reload_members_locked()
    assert team.member("alice").is_active is False
    # a second message: the same conversation continues
    await box.write("agent-1", Message("lead", "再来"))
    await wait_until(lambda: box.has_unread("lead"))
    assert len(provider.log) == 2
    users = [m for m in provider.log[1].messages if m.role == "user"]
    assert len(users) == 2 and "<team-context>" not in users[1].content
    shutil.rmtree(team.dir)
    assert await asyncio.wait_for(task, 5) == 0


async def test_shutdown_approved_exits(tmp_path, monkeypatch, fake_protocol):
    def route(req):
        text = last_user(req)
        if req.tool_results == 0:
            rid = text.split("request_id=")[1].split("，")[0].split("）")[0]
            return [calls_event(call("SendMessage", "s", name="lead", message="收工",
                                     type="shutdown_response", request_id=rid, approve=True))]
        return [TextDelta("bye")]

    team, provider, args = setup(tmp_path, monkeypatch, route)
    box = Mailbox(team.mailbox_dir)
    await box.write("agent-1", Message("lead", "可以收工了", type=MessageType.SHUTDOWN_REQUEST,
                                       request_id="req-abc"))
    assert await asyncio.wait_for(run_member(args, client_factory=lambda: None), 10) == 0
    mail = await box.read("lead")
    assert mail[0].type is MessageType.SHUTDOWN_RESPONSE and mail[0].request_id == "req-abc"
    assert mail[1].text.startswith("[shutdown] alice")
    team.reload_members_locked()
    assert team.member("alice") is None
    assert not pid_file(team.mailbox_dir, "agent-1").exists()


async def test_missing_team(tmp_path, monkeypatch, fake_protocol, capsys):
    from mycoder.cli import build_parser

    args = build_parser().parse_args(["--team-member", "--team", "nope", "--member", "a",
                                      "--agent-id", "x"])
    assert await run_member(args) == 1
    assert "无法读取 Team nope" in capsys.readouterr().out
