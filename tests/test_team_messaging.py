"""ch15 F20-F28: SendMessage routing between teammates, broadcast, structured-message
rules and the team tools' guards."""

import json

import pytest

from mycoder.providers.base import TextDelta
from mycoder.task.tools import SendMessageTool
from mycoder.team import Mailbox, TeamError
from mycoder.team.tools import TeamCreateTool, TeamTaskListTool
from mycoder.tools import ToolContext
from tests.conftest import calls_event, run_events
from tests.team_support import Lab, call, is_member, last_user


def teammate(req):
    text = last_user(req)
    if "转告 carol" in text and req.tool_results == 0:
        return [calls_event(call("SendMessage", "m1", name="carol", message="alice 说：好了"))]
    return [TextDelta(f"ok {text[-12:]}")]


def lead(*calls):
    def main(req):
        k = req.tool_results
        return [calls_event(calls[k])] if k < len(calls) else [TextDelta("派完")]
    return main


def route(main):
    def r(req):
        if is_member(req, "alice") or is_member(req, "carol"):
            return teammate(req)
        return main(req)
    return r


async def two_mates(tmp_path):
    lab = Lab(tmp_path, route(lead(
        call("TeamCreate", "c", team_name="t"),
        call("Agent", "a1", team_name="t", name="alice", prompt="待命", description="d"),
        call("Agent", "a2", team_name="t", name="carol", prompt="待命", description="d"))))
    await run_events(lab.agent.start_turn("组队"))
    await lab.idle()
    await lab.lead_mail()
    team = lab.teams.get("t")
    team.reload_members_locked()
    return lab, team


async def test_teammate_to_teammate(tmp_path):
    lab, team = await two_mates(tmp_path)
    await lab.teams.send(lab.agent, "alice", "转告 carol")
    await lab.idle()
    carol = [r for r in lab.provider.log if is_member(r, "carol")]
    assert "alice 说：好了" in last_user(carol[-1]) and "来自 alice" in last_user(carol[-1])
    idle = [m.from_ for _, m in await lab.lead_mail() if m.text.startswith("[idle]")]
    assert sorted(idle) == ["alice", "carol"]


async def test_broadcast_from_lead(tmp_path):
    lab, team = await two_mates(tmp_path)
    result = await lab.teams.send(lab.agent, "*", "全体注意")
    ids = {team.member("alice").agent_id, team.member("carol").agent_id}
    assert set(result["delivered_to"]) == ids
    await lab.idle()
    for name in ("alice", "carol"):
        reqs = [r for r in lab.provider.log if is_member(r, name)]
        assert "全体注意" in last_user(reqs[-1])


async def test_teammate_rules(tmp_path):
    lab, team = await two_mates(tmp_path)
    alice = lab.teams._agents[team.member("alice").agent_id]
    with pytest.raises(TeamError, match="只能由 Lead 发出"):
        await lab.teams.send(alice, "carol", "x", "plan_approval_response", "req-1", True)
    with pytest.raises(TeamError, match="没有成员 ghost"):
        await lab.teams.send(alice, "ghost", "x")
    with pytest.raises(TeamError, match="不能给自己发消息"):
        await lab.teams.send(alice, "alice", "x")
    r = await lab.teams.send(alice, "*", "大家好")  # broadcast reaches the lead too
    assert team.lead_agent_id in r["delivered_to"] and len(r["delivered_to"]) == 2
    await lab.idle()
    lead_mail = [m for _, m in await lab.lead_mail()]
    assert any(m.text == "大家好" and m.from_ == "alice" for m in lead_mail)
    # a teammate's SendMessage always routes to the team, never to background tasks
    tool = SendMessageTool(lab.tasks, lab.teams)
    out = await tool.run({"name": "ghost", "message": "x"}, ToolContext(lab.root, agent=alice))
    assert out.is_error and "ghost" in out.content


async def test_send_message_tool_paths(tmp_path):
    lab, team = await two_mates(tmp_path)
    tool = SendMessageTool(lab.tasks, lab.teams)
    ctx = ToolContext(lab.root, agent=lab.agent)
    out = await tool.run({"name": "carol", "message": "新任务"}, ctx)
    assert not out.is_error and json.loads(out.content)["delivered_to"] == [
        team.member("carol").agent_id]
    assert "已送达 1 人" in out.summary
    out = await tool.run({"name": "nobody", "message": "x", "type": "shutdown_request"}, ctx)
    assert out.is_error and "Team 成员" in out.content
    out = await tool.run({"name": "nobody", "message": "x"}, ctx)  # the ch13 path
    assert out.is_error and "nobody" in out.content
    await lab.idle()


async def test_tool_guards(tmp_path):
    lab, team = await two_mates(tmp_path)
    alice = lab.teams._agents[team.member("alice").agent_id]
    assert "TeamCreate" not in alice.registry.names()
    out = await TeamCreateTool(lab.teams).run({"team_name": "x"},
                                              ToolContext(lab.root, agent=alice))
    assert out.is_error and "子 Agent 不能管理 Team" in out.content

    class Plain:
        is_subagent = True
        team = None

    out = await TeamTaskListTool(lab.teams).run({}, ToolContext(lab.root, agent=Plain()))
    assert out.is_error and "只有 Team 成员和 Lead" in out.content
    out = await TeamTaskListTool(lab.teams).run({"status": "weird"},
                                                ToolContext(lab.root, agent=alice))
    assert out.is_error and "非法状态" in out.content


async def test_offline_pane_member_keeps_mail(tmp_path):
    """F28: a pane teammate whose pane is gone keeps the message; the lead is told."""
    from mycoder.team import BackendType, Member

    lab, team = await two_mates(tmp_path)
    await team.add_member(Member("pane", "agent-pane", backend_type=BackendType.TMUX,
                                 pane_id="%9", is_active=False))

    class DeadPane:
        async def alive(self, member, mailbox_dir):
            return False

    lab.teams.backend = lambda kind: DeadPane() if kind is BackendType.TMUX else None
    result = await lab.teams.send(lab.agent, "pane", "在吗")
    assert "唤醒失败" in result["warnings"][0]
    assert Mailbox(team.mailbox_dir).has_unread("agent-pane")
