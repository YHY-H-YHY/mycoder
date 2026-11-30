"""ch15 F14-F19, F29-F35: in-process teammates end to end with a scripted provider."""

import json
import re
from pathlib import Path

from mycoder.agent import StopReason
from mycoder.permission import Mode
from mycoder.providers.base import TextDelta
from mycoder.session import ARCHIVE_NAME
from mycoder.team import TEAM_SUFFIX, Mailbox, MessageType
from tests.conftest import calls_event, run_events
from tests.subagent_support import tool_messages
from tests.team_support import Lab, call, is_member, last_user


def rid(text):
    return re.search(r"request_id=(req-[0-9a-f]+)", text).group(1)


def lead_script(*calls, final="已派出队员"):
    """Lead request k (k tool results so far) makes calls[k]; then ``final``."""
    def main(req):
        k = req.tool_results
        return [calls_event(calls[k])] if k < len(calls) else [TextDelta(final)]
    return main


def alice(req):
    text, k = last_user(req), req.tool_results
    if "shutdown_request" in text:
        return [calls_event(call("SendMessage", "s1", name="lead", message="好的",
                                 type="shutdown_response", request_id=rid(text),
                                 approve=True))] if k == 0 else [TextDelta("bye")]
    if "问一下" in text:
        return [calls_event(call("SendMessage", "q1", name="lead",
                                 message="问题：用哪个库？"))] if k == 0 else [TextDelta("已问")]
    if "写 hello" in text:
        return [calls_event(call("write_file", "w1", path="hello.txt",
                                 content="hi\n"))] if k == 0 else [TextDelta("完成 hello")]
    return [TextDelta(f"收到：{text[-30:]}")]


def bob(req):
    text, k = last_user(req), req.tool_results
    if "approve=true" in text:
        return [calls_event(call("write_file", "w2", path="b.txt",
                                 content="b\n"))] if k == 0 else [TextDelta("已按计划执行")]
    if k == 0:
        return [calls_event(call("SendMessage", "p1", name="lead", message="计划：改 b.txt",
                                 type="plan_approval_request"))]
    return [TextDelta("计划已提交，等待审批")]


def route(lead):
    def r(req):
        if is_member(req, "alice"):
            return alice(req)
        if is_member(req, "bob"):
            return bob(req)
        return lead(req)
    return r


SPAWN_ALICE = call("Agent", "a1", team_name="t", name="alice", prompt="写 hello.txt",
                   description="写文件")


async def start_team(tmp_path, *extra_calls):
    lab = Lab(tmp_path, route(lead_script(call("TeamCreate", "c0", team_name="t"),
                                          SPAWN_ALICE, *extra_calls)))
    events = await run_events(lab.agent.start_turn("组队干活"))
    assert events[-1].reason is StopReason.COMPLETED
    await lab.idle()
    return lab


async def test_spawn_run_idle(tmp_path):
    lab = await start_team(tmp_path)
    created, spawned = (json.loads(m.content) for m in tool_messages(lab.agent))
    assert created["team_name"] == "t" and created["backend"] == "in-process"
    assert spawned["member_name"] == "alice" and spawned["agent_id"].startswith("agent-")
    assert spawned["branch"] == "worktree-team-t+alice"
    wt = lab.root / ".mycoder" / "worktrees" / "team-t+alice"
    assert spawned["worktree"] == str(wt) and (wt / "hello.txt").read_text() == "hi\n"
    assert not (lab.root / "hello.txt").exists()

    team = lab.teams.get("t")
    team.reload_members_locked()
    member = team.member("alice")
    assert member.is_active is False and member.agent_type == "general-purpose"
    req = lab.provider.where(lambda r: is_member(r, "alice"))[0]
    first = req.messages[0].content
    assert first.startswith("<team-context>") and "team: t" in first
    assert "alice(general-purpose)" in first and "lead(lead)" in first
    assert "<incoming-messages>" in first and "写 hello.txt" in first and "来自 lead" in first
    assert req.system.stable.endswith(TEAM_SUFFIX) and req.system.environment == "ENV:team-t+alice"
    for name in ("SendMessage", "TeamTaskList", "TeamTaskUpdate", "write_file"):
        assert name in req.tools
    for name in ("Agent", "TeamCreate", "TeamDelete", "TaskList", "TaskStop"):
        assert name not in req.tools
    assert Path(member.session_dir).parent == lab.root / ".mycoder" / "sessions"
    assert (Path(member.session_dir) / ARCHIVE_NAME).is_file()

    mail = await lab.lead_mail()
    assert len(mail) == 1
    team_name, msg = mail[0]
    assert team_name == "t" and msg.from_ == "alice"
    assert msg.text.startswith("[idle] alice (reason: available)") and "完成 hello" in msg.text
    assert lab.tasks.get(member.agent_id).team == "t"


async def test_continue_with_send_message(tmp_path):
    lab = await start_team(tmp_path)
    await lab.lead_mail()
    result = await lab.teams.send(lab.agent, "alice", "问一下 用什么库")
    assert len(result["delivered_to"]) == 1
    await lab.idle()
    reqs = lab.provider.where(lambda r: is_member(r, "alice"))
    last = reqs[-1]
    users = [m for m in last.messages if m.role == "user"]
    assert len(users) == 2 and "<team-context>" not in users[1].content
    assert "问一下" in users[1].content
    mail = [m for _, m in await lab.lead_mail()]
    assert [m.text for m in mail][0] == "问题：用哪个库？"
    assert mail[1].text.startswith("[idle] alice") and "已问" in mail[1].text


async def test_mail_during_segment_continues(tmp_path):
    """F30: mail that arrives while a segment runs starts the next segment at once."""
    lab = await start_team(tmp_path)
    await lab.lead_mail()
    team = lab.teams.get("t")
    agent_id = team.member("alice").agent_id
    await Mailbox(team.mailbox_dir).write(agent_id, Message_("lead", "一"))
    await Mailbox(team.mailbox_dir).write(agent_id, Message_("lead", "二"))
    await lab.teams._start_segment(agent_id)
    await lab.idle()
    reqs = lab.provider.where(lambda r: is_member(r, "alice"))
    texts = last_user(reqs[-1])
    assert "收到 2 条新消息" in texts  # both arrived before the segment started
    mail = await lab.lead_mail()
    assert sum(m.text.startswith("[idle]") for _, m in mail) == 1


def Message_(sender, text):
    from mycoder.team import Message

    return Message(sender, text)


async def test_plan_approval(tmp_path):
    spawn_bob = call("Agent", "a2", team_name="t", name="bob", prompt="计划任务：改 b",
                     description="改 b", plan_mode_required=True)
    lab = await start_team(tmp_path, spawn_bob)
    reqs = lab.provider.where(lambda r: is_member(r, "bob"))
    assert "write_file" not in reqs[0].tools and "SendMessage" in reqs[0].tools
    team = lab.teams.get("t")
    team.reload_members_locked()
    assert team.member("bob").plan_mode_required is True
    mail = [m for _, m in await lab.lead_mail()]
    plan = next(m for m in mail if m.type is MessageType.PLAN_APPROVAL_REQUEST)
    assert plan.from_ == "bob" and plan.request_id.startswith("req-")
    # rejected: stays in plan mode
    await lab.teams.send(lab.agent, "bob", "再细一点", "plan_approval_response",
                         plan.request_id, False)
    await lab.idle()
    reqs = lab.provider.where(lambda r: is_member(r, "bob"))
    assert "write_file" not in reqs[-1].tools and "驳回" in last_user(reqs[-1])
    await lab.lead_mail()
    # approved: the next segment runs in default mode and may write
    await lab.teams.send(lab.agent, "bob", "批准", "plan_approval_response",
                         plan.request_id, True)
    await lab.idle()
    reqs = lab.provider.where(lambda r: is_member(r, "bob"))
    assert "write_file" in reqs[-1].tools
    assert lab.teams._bindings[team.member("bob").agent_id].mode is Mode.DEFAULT
    wt = lab.root / ".mycoder" / "worktrees" / "team-t+bob"
    assert (wt / "b.txt").read_text() == "b\n"


async def test_shutdown(tmp_path):
    lab = await start_team(tmp_path)
    await lab.lead_mail()
    team = lab.teams.get("t")
    agent_id = team.member("alice").agent_id
    r = await lab.teams.send(lab.agent, "alice", "收工吧", "shutdown_request")
    await lab.idle()
    mail = [m for _, m in await lab.lead_mail()]
    response = next(m for m in mail if m.type is MessageType.SHUTDOWN_RESPONSE)
    assert response.approve is True and response.request_id == r["request_id"]
    assert any(m.text.startswith("[shutdown] alice") for m in mail)
    team.reload_members_locked()
    assert team.member("alice") is None and agent_id not in lab.teams._bindings
    assert (lab.root / ".mycoder" / "worktrees" / "team-t+alice").is_dir()  # kept
    assert lab.tasks.names.resolve("alice") is None


async def test_restore_after_restart(tmp_path):
    """F31: a new process rebuilds an idle in-process teammate from its archive."""
    lab = await start_team(tmp_path)
    await lab.lead_mail()
    lab2 = Lab(tmp_path / "second", route(lead_script()), root=lab.root, home=lab.home)
    assert [t.sanitized_name for t in lab2.teams.list()] == ["t"]
    await lab2.teams.refresh_liveness()
    await lab2.teams.send(lab2.agent, "alice", "问一下 恢复了吗")
    await lab2.idle()
    reqs = lab2.provider.where(lambda r: is_member(r, "alice"))
    assert reqs, "the restored teammate ran"
    users = [m.content for m in reqs[-1].messages if m.role == "user"]
    assert len(users) == 2 and "写 hello.txt" in users[0] and "恢复了吗" in users[1]


async def test_rejections(tmp_path):
    lab = await start_team(tmp_path, call("Agent", "a3", team_name="t", name="alice",
                                          prompt="again", description="d"),
                           call("Agent", "a4", team_name="nope", name="z", prompt="p",
                                description="d"),
                           call("Agent", "a5", team_name="t", prompt="p", description="d"))
    msgs = [m.content for m in tool_messages(lab.agent)]
    assert "已有成员 alice" in msgs[2]
    assert "没有名为 nope 的 Team" in msgs[3]
    assert "name 必填" in msgs[4]
    # a teammate cannot spawn: the Agent tool is not offered and is refused if named
    team = lab.teams.get("t")
    child = lab.teams._agents[team.member("alice").agent_id]
    assert "Agent" not in child.registry.names()


async def test_kill_and_force_delete(tmp_path):
    lab = await start_team(tmp_path)
    t, m = await lab.teams.kill_member("alice")
    assert m.name == "alice" and t.member("alice") is None
    wt = lab.root / ".mycoder" / "worktrees" / "team-t+alice"
    assert wt.is_dir()
    await lab.teams.create("t2")
    other = await lab.worktrees.create("team-t2/x", "HEAD", manual=True)
    await lab.teams.delete("t")  # a left member's Worktree goes with its team
    assert not wt.exists() and other.path.is_dir()
    lab2 = await start_team(tmp_path / "x")
    team = lab2.teams.get("t")
    wt2 = lab2.root / ".mycoder" / "worktrees" / "team-t+alice"
    session_dir = team.member("alice").session_dir
    await team.set_member_active("alice", True)
    await lab2.teams.delete("t", force=True)
    assert not wt2.exists() and not team.dir.exists()
    assert not Path(session_dir).exists()


async def test_spawn_failure_rolls_back(tmp_path):
    """A backend that cannot start the teammate leaves no Worktree and no member."""
    from mycoder.team import BackendType, TeammateSpawnError

    class Broken:
        async def spawn(self, req):
            raise TeammateSpawnError("wt missing")

        async def kill(self, member, mailbox_dir):
            return None

    lab = Lab(tmp_path, route(lead_script(call("TeamCreate", "c0", team_name="t"),
                                          SPAWN_ALICE)),
              backend=BackendType.WINDOWS_TERMINAL, backend_factory=lambda kind, **kw: Broken())
    await run_events(lab.agent.start_turn("x"))
    msgs = [m.content for m in tool_messages(lab.agent)]
    assert "wt missing" in msgs[1]
    team = lab.teams.get("t")
    team.reload_members_locked()
    assert team.member("alice") is None and team.teammates == []
    assert not (lab.root / ".mycoder" / "worktrees" / "team-t+alice").exists()
    from tests.worktree_support import git

    assert "worktree-team-t+alice" not in git(lab.root, "branch", "--format=%(refname:short)")
    assert list(team.mailbox_dir.glob("agent-*.json")) == []
    assert lab.tasks.names.resolve("alice") is None


async def test_teammate_bash_does_not_ask(tmp_path):
    """F17: a teammate never waits for an approval, even for bash."""
    def mate(req):
        if req.tool_results == 0:
            return [calls_event(call("bash", "b1", command="git status --short"))]
        return [TextDelta("bash ok")]

    lab = Lab(tmp_path, lambda req: mate(req) if is_member(req, "alice") else lead_script(
        call("TeamCreate", "c0", team_name="t"), SPAWN_ALICE)(req))
    await run_events(lab.agent.start_turn("x"))
    await lab.idle(30)
    reqs = lab.provider.where(lambda r: is_member(r, "alice"))
    tool_msgs = [m for m in reqs[-1].messages if m.role == "tool"]
    assert tool_msgs and "拒绝" not in tool_msgs[0].content
    mail = await lab.lead_mail()
    assert "bash ok" in mail[0][1].text


async def test_team_task_tools_for_lead_and_teammate(tmp_path):
    lab = await start_team(tmp_path, call("TeamTaskCreate", "k1", title="做 A",
                                          assignee="alice"),
                           call("TeamTaskList", "k2"))
    msgs = [m.content for m in tool_messages(lab.agent)]
    task = json.loads(msgs[2])
    listed = json.loads(msgs[3])
    assert task["title"] == "做 A" and listed[0]["id"] == task["id"]
    assert listed[0]["is_ready"] is True
    tasks_json = json.loads(lab.teams.get("t").tasks_path.read_text("utf-8"))
    assert tasks_json["tasks"][0]["assignee"] == "alice"
