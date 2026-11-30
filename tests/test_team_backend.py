"""ch15 F7-F13: backend detection and the three backends (tmux / wt with a fake runner)."""

import os
import sys
from pathlib import Path

import pytest

from mycoder.team import BackendType, Member, SpawnRequest, TeammateSpawnError, detect_backend
from mycoder.team.backend import new_backend, run_command
from mycoder.team.backend.command import member_command
from mycoder.team.backend.wt import pid_file, read_pid


def which_of(*present):
    return lambda name: f"/bin/{name}" if name in present else None


@pytest.mark.parametrize("env,present,expected", [
    ({"TMUX": "/tmp/s,1,0"}, (), BackendType.TMUX),
    ({"TMUX": "x", "WT_SESSION": "g"}, ("wt",), BackendType.TMUX),
    ({"WT_SESSION": "g"}, ("wt",), BackendType.WINDOWS_TERMINAL),
    ({"WT_SESSION": "g"}, (), BackendType.IN_PROCESS),
    ({"WT_SESSION": "g"}, ("tmux",), BackendType.TMUX),
    ({}, ("tmux", "wt"), BackendType.TMUX),
    ({}, ("wt",), BackendType.IN_PROCESS),
    ({}, (), BackendType.IN_PROCESS),
])
def test_detect(env, present, expected):
    assert detect_backend(env, which_of(*present)) is expected


def req(**kw):
    base = dict(team_name="t1", member_name="alice", agent_id="agent-1", worktree_path="/w",
                session_dir="/s", project_root="/p", mailbox_dir="/m")
    return SpawnRequest(**{**base, **kw})


def test_member_command():
    cmd = member_command(req(), python="py")
    assert cmd == ["py", "-m", "mycoder", "--team-member", "--team", "t1", "--member", "alice",
                   "--agent-id", "agent-1", "--worktree", "/w", "--session-dir", "/s",
                   "--project-root", "/p", "--team-dir", str(Path("/m").parent)]
    full = member_command(req(config_path="/c.yaml", provider="ds", agent_type="Explore",
                              model="m2", plan_mode_required=True), python="py")
    assert full[-9:] == ["--config", "/c.yaml", "--provider", "ds", "--agent-type", "Explore",
                         "--model", "m2", "--plan-mode"]
    assert "做点事" not in " ".join(full)  # the task travels through the mailbox (F11)


def test_member_command_parses():
    from mycoder.cli import build_parser

    args = build_parser().parse_args(member_command(req(plan_mode_required=True))[3:])
    assert args.team_member and args.team == "t1" and args.agent_id == "agent-1"
    assert args.plan_mode and args.config == ""
    assert build_parser().parse_args([]).team_member is False


class FakeRun:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    async def __call__(self, args):
        self.calls.append(args)
        return self.results.pop(0) if self.results else (0, "", "")


async def test_tmux_inside():
    run = FakeRun((0, "%7\n", ""))
    b = new_backend(BackendType.TMUX, run=run, env={"TMUX": "x"})
    assert await b.spawn(req()) == "%7"
    args = run.calls[0]
    assert args[:8] == ["tmux", "split-window", "-h", "-P", "-F", "#{pane_id}", "-c", "/w"]
    assert args[8] == "--" and "--team-member" in args
    m = Member("alice", "agent-1", pane_id="%7")
    await b.wake(m)
    await b.kill(m, "/m")
    assert run.calls[1] == ["tmux", "send-keys", "-t", "%7", "", "Enter"]
    assert run.calls[2] == ["tmux", "kill-pane", "-t", "%7"]
    run.results = [(1, "", "no pane")]
    assert await b.alive(m, "/m") is False
    assert await b.alive(Member("x", "y"), "/m") is False


async def test_tmux_outside_session():
    run = FakeRun((1, "", "no session"), (0, "%1", ""))
    b = new_backend(BackendType.TMUX, run=run, env={})
    assert await b.spawn(req()) == "%1"
    assert run.calls[0] == ["tmux", "has-session", "-t", "mycoder-t1"]
    assert run.calls[1][:4] == ["tmux", "new-session", "-d", "-s"]
    run = FakeRun((0, "", ""), (0, "%2", ""))
    b = new_backend(BackendType.TMUX, run=run, env={})
    assert await b.spawn(req()) == "%2"
    assert run.calls[1][:5] == ["tmux", "split-window", "-h", "-t", "mycoder-t1"]


async def test_tmux_failure():
    b = new_backend(BackendType.TMUX, run=FakeRun((1, "", "boom")), env={"TMUX": "x"})
    with pytest.raises(TeammateSpawnError, match="boom"):
        await b.spawn(req())


async def test_windows_terminal(tmp_path):
    run = FakeRun((0, "", ""))
    b = new_backend(BackendType.WINDOWS_TERMINAL, run=run)
    assert await b.spawn(req()) == "wt:agent-1"
    assert run.calls[0][:8] == ["wt", "-w", "0", "split-pane", "--title", "t1:alice", "-d", "/w"]
    m = Member("alice", "agent-1")
    assert await b.alive(m, tmp_path) is False  # no pid file yet
    pid_file(tmp_path, "agent-1").write_text("4242", encoding="utf-8")
    assert read_pid(tmp_path, "agent-1") == 4242
    run.results = [(0, "python.exe 4242 Console", ""), (0, "", "")]
    if sys.platform == "win32":
        assert await b.alive(m, tmp_path) is True
    await b.kill(m, tmp_path)
    if sys.platform == "win32":
        assert run.calls[-1] == ["taskkill", "/PID", "4242", "/T", "/F"]
    assert not pid_file(tmp_path, "agent-1").exists()
    await b.wake(m)  # a no-op


async def test_windows_terminal_failure():
    b = new_backend(BackendType.WINDOWS_TERMINAL, run=FakeRun((2, "", "wt missing")))
    with pytest.raises(TeammateSpawnError, match="wt missing"):
        await b.spawn(req())


async def test_windows_terminal_alive_own_pid(tmp_path):
    b = new_backend(BackendType.WINDOWS_TERMINAL)  # the real tasklist / os.kill
    pid_file(tmp_path, "a").write_text(str(os.getpid()), encoding="utf-8")
    assert await b.alive(Member("x", "a"), tmp_path) is True


async def test_in_process():
    started, killed = [], []

    async def start():
        started.append(1)

    b = new_backend(BackendType.IN_PROCESS, kill_task=lambda i: killed.append(i) or True)
    assert await b.spawn(req(start=start)) == "" and started == [1]
    await b.kill(Member("a", "agent-1"), "/m")
    assert killed == ["agent-1"]
    assert await b.alive(Member("a", "agent-1"), "/m") is False
    with pytest.raises(TeammateSpawnError):
        await b.spawn(req())


async def test_run_command_missing_binary():
    code, _, err = await run_command(["definitely-not-a-command-xyz"])
    assert code == 127 and err
