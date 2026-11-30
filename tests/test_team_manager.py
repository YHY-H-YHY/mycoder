"""ch15 F1-F6, F32, F40-F43: TeamManager create / load / delete / lead mail."""

import json

import pytest

from mycoder.team import (
    BackendType,
    Mailbox,
    Member,
    Message,
    TeamError,
    TeamHasActiveMembersError,
    TeamManager,
    TeamNotFoundError,
)


def manager(tmp_path, backend=BackendType.IN_PROCESS, project=None):
    project = project or tmp_path / "proj"
    project.mkdir(exist_ok=True)
    return TeamManager(tmp_path / "teams", project, detect=lambda: backend)


async def test_create_layout(tmp_path):
    m = manager(tmp_path, BackendType.TMUX)
    assert not m.has_teams() and m.latest() is None
    team = await m.create(" Alpha team ", "做登录")
    assert team.sanitized_name == "Alpha-team" and team.name == "Alpha team"
    assert team.dir == tmp_path / "teams" / "Alpha-team"
    assert (team.dir / "mailbox").is_dir()
    data = json.loads(team.config_path.read_text("utf-8"))
    assert data["backend"] == "tmux" and data["lead_agent_id"] == "lead"
    assert data["description"] == "做登录"
    assert [mm["name"] for mm in data["members"]] == ["lead"]
    assert m.has_teams() and m.get("Alpha team") is team and m.get("Alpha-team") is team
    assert not list((tmp_path / "teams").glob(".*tmp*"))


async def test_name_conflicts_get_suffix(tmp_path):
    m = manager(tmp_path)
    names = [(await m.create(n)).sanitized_name for n in ("x", "x", "x!")]
    assert names == ["x", "x-2", "x-3"]
    assert m.latest().sanitized_name == "x-3"
    with pytest.raises(TeamError):
        await m.create("中文")


async def test_create_failure_leaves_nothing(tmp_path, monkeypatch):
    m = manager(tmp_path)

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("mycoder.team.manager.atomic_write_json", boom)
    with pytest.raises(TeamError, match="disk full"):
        await m.create("t")
    assert list((tmp_path / "teams").iterdir()) == [] and not m.has_teams()


async def test_load_filters_and_skips(tmp_path):
    m = manager(tmp_path)
    await m.create("mine")
    other = manager(tmp_path, project=tmp_path / "other")
    assert other.list() == []  # another project's team is not loaded (F5)
    await other.create("theirs")
    bad = tmp_path / "teams" / "broken"
    bad.mkdir()
    (bad / "config.json").write_text("{nope", encoding="utf-8")
    (tmp_path / "teams" / "empty").mkdir()
    again = manager(tmp_path)
    assert [t.sanitized_name for t in again.list()] == ["mine"]
    assert len(again.warnings) == 1 and "broken" in again.warnings[0]


async def test_delete(tmp_path):
    m = manager(tmp_path)
    team = await m.create("t")
    await team.add_member(Member("alice", "a1", is_active=True))
    with pytest.raises(TeamHasActiveMembersError, match="alice"):
        await m.delete("t")
    await team.set_member_active("alice", False)
    await m.delete("t")
    assert not team.dir.exists() and not m.has_teams()
    with pytest.raises(TeamNotFoundError):
        await m.delete("t")
    team = await m.create("u")
    await team.add_member(Member("bob", "b1", is_active=True))
    await m.delete("u", force=True)
    assert not team.dir.exists()


async def test_refresh_liveness_marks_gone_teammates_idle(tmp_path):
    m = manager(tmp_path)
    team = await m.create("t")
    await team.add_member(Member("alice", "a1", is_active=True))
    await m.refresh_liveness()  # in-process teammates do not survive a restart
    assert team.member("alice").is_active is False


async def test_poll_lead_mail(tmp_path):
    m = manager(tmp_path)
    t1, t2 = await m.create("t1"), await m.create("t2")
    assert await m.poll_lead_mail() == []
    await Mailbox(t1.mailbox_dir).write("lead", Message("alice", "[idle] alice"))
    await Mailbox(t2.mailbox_dir).write("lead", Message("bob", "hi"))
    items = await m.poll_lead_mail()
    assert [(t, msg.from_) for t, msg in items] == [("t1", "alice"), ("t2", "bob")]
    assert await m.poll_lead_mail() == []


async def test_routes_and_send_from_lead(tmp_path):
    m = manager(tmp_path)

    class Lead:
        team = None

    assert m.routes(Lead(), "*") is False
    team = await m.create("t")
    await team.add_member(Member("alice", "a1", backend_type=BackendType.TMUX,
                                 is_active=False))
    assert m.routes(Lead(), "*") and m.routes(Lead(), "alice") and m.routes(Lead(), "a1")
    assert not m.routes(Lead(), "bg-worker")
    delivered = []

    async def deliver(team, member):
        delivered.append(member.name)

    m._deliver = deliver
    result = await m.send(Lead(), "alice", "do X")
    assert result["delivered_to"] == ["a1"] and delivered == ["alice"]
    msgs = await Mailbox(team.mailbox_dir).read("a1")
    assert msgs[0].from_ == "lead" and msgs[0].text == "do X"
    r = await m.send(Lead(), "alice", "stop", "shutdown_request")
    assert r["request_id"].startswith("req-")
    for kind, extra, msg in [("bogus", {}, "非法消息类型"),
                             ("plan_approval_response", {}, "request_id 和 approve"),
                             ("shutdown_response", {"approve": True}, "只能发给 Lead"),
                             ("shutdown_response", {"approve": True, "to": "*"}, "不能广播")]:
        with pytest.raises(TeamError, match=msg):
            await m.send(Lead(), extra.pop("to", "alice"), "x", kind, **extra)
    with pytest.raises(TeamError, match="没有名为 ghost"):
        await m.send(Lead(), "ghost", "x")
