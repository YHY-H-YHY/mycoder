"""ch15 F1-F4: names, atomic files and team / member records."""

import json

import pytest

from mycoder.team import (
    BackendType,
    Member,
    MemberExistsError,
    Team,
    atomic_write_json,
    read_json,
    sanitize,
)


@pytest.mark.parametrize("raw,out", [
    ("alpha", "alpha"), ("my team", "my-team"), ("a/b\\c", "a-b-c"), ("v1.2_x", "v1.2_x"),
    (" -x- ", "x"), ("队A", "A"),
])
def test_sanitize_basic(raw, out):
    assert sanitize(raw) == out


@pytest.mark.parametrize("raw", ["", "  ", "///", ".", "..", "中文队"])
def test_sanitize_empty(raw):
    with pytest.raises(ValueError):
        sanitize(raw)


def test_atomic_write(tmp_path):
    path = tmp_path / "d" / "x.json"
    atomic_write_json(path, {"a": "中"})
    assert read_json(path) == {"a": "中"}
    assert not (tmp_path / "d" / "x.json.tmp").exists()
    assert "中" in path.read_text(encoding="utf-8")  # ensure_ascii=False


def make_team(tmp_path):
    team = Team("Alpha Team", "Alpha-Team", BackendType.IN_PROCESS, tmp_path / "Alpha-Team",
                project_root=str(tmp_path), members=[Member("lead", "lead", "lead")])
    team.save_locked()
    return team


def test_roundtrip(tmp_path):
    team = make_team(tmp_path)
    team.members.append(Member("alice", "agent-1", "Explore", "m", "/w", "b",
                               BackendType.TMUX, "%3", False, True, "/s"))
    team.save_locked()
    data = read_json(team.config_path)
    assert data["lead_agent_id"] == "lead" and data["backend"] == "in-process"
    back = Team.from_dict(data, team.dir)
    alice = back.member("alice")
    assert alice == team.members[1] and alice.idle
    assert back.member("agent-1") is alice
    assert [m.name for m in back.teammates] == ["alice"]


@pytest.mark.parametrize("bad", [[], {"name": "x"}, {"name": "x", "sanitized_name": "x",
                                                    "members": {}},
                                 {"name": "x", "sanitized_name": "x", "members": [{"n": 1}]}])
def test_from_dict_rejects(tmp_path, bad):
    with pytest.raises(ValueError):
        Team.from_dict(bad, tmp_path)


def test_unknown_backend_is_in_process(tmp_path):
    team = Team.from_dict({"name": "x", "sanitized_name": "x", "backend": "iterm2"}, tmp_path)
    assert team.backend is BackendType.IN_PROCESS


async def test_member_ops_reload_from_disk(tmp_path):
    team = make_team(tmp_path)
    await team.add_member(Member("alice", "a1", is_active=True))
    # another process adds bob behind our back
    other = Team.from_dict(read_json(team.config_path), team.dir)
    await other.add_member(Member("bob", "b1", is_active=True))
    assert await team.set_member_active("alice", False) is True
    names = [m["name"] for m in json.loads(team.config_path.read_text("utf-8"))["members"]]
    assert names == ["lead", "alice", "bob"]  # bob was not overwritten (F4)
    with pytest.raises(MemberExistsError):
        await team.add_member(Member("bob", "b2"))
    assert (await team.remove_member("bob")).agent_id == "b1"
    assert await team.remove_member("bob") is None
    assert await team.set_member_active("ghost", True) is False
    await team.update_member("alice", pane_id="%9")
    assert team.member("alice").pane_id == "%9"


def test_reload_keeps_memory_on_bad_file(tmp_path):
    team = make_team(tmp_path)
    team.config_path.write_text("{broken", encoding="utf-8")
    team.reload_members_locked()
    assert [m.name for m in team.members] == ["lead"]
