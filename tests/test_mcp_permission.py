"""Permission rules for MCP tools (ch07 T7): name rules, mode fallback, remembering."""

from __future__ import annotations

import pytest
import yaml

from mycoder.permission import PermissionEngine
from mycoder.permission.rules import MCP_RULE, Rule, parse_rule
from mycoder.permission.types import Choice, Decision, Effect, Mode, Source

A = Effect.ALLOW
TOOL = "mcp__github__create_issue"
ARGS = {"title": "t", "body": "b"}


@pytest.fixture
def proj(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "home"
    d.mkdir()
    return d


def settings(path, **data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def engine(proj, home, **permissions) -> PermissionEngine:
    if permissions:
        settings(proj / ".mycoder" / "settings.yaml", permissions=permissions)
    return PermissionEngine.load(proj, home=home)


def check(e, name=TOOL, mode=Mode.DEFAULT, read_only=False, args=None):
    return e.check(name, ARGS if args is None else args, read_only, mode)


def test_parse_mcp_rules():
    exact = parse_rule("mcp__github__create_issue", A, "user")
    assert exact == Rule(MCP_RULE, "mcp__github__create_issue", A, "user")
    assert exact.text == "mcp__github__create_issue"
    wild = parse_rule("  mcp__github__*  ", A, "user")
    assert wild is not None and wild.text == "mcp__github__*"
    for bad in ("mcp__x(y)", "mcp_x", "mcp__a b", "mcp__", "MCP__a__b", "mcp__a.b"):
        assert parse_rule(bad, A, "user") is None, bad


def test_settings_accept_mcp_rules_and_reject_parenthesised(proj, home):
    e = engine(proj, home, allow=["mcp__github__*"], deny=["mcp__x(y)"])
    assert len(e.rules) == 1
    assert len(e.warnings) == 1
    assert "规则无效" in e.warnings[0] and "mcp__x(y)" in e.warnings[0]


@pytest.mark.parametrize("mode, read_only, expected", [
    (Mode.DEFAULT, True, Decision.ALLOW),
    (Mode.DEFAULT, False, Decision.ASK),
    (Mode.ACCEPT_EDITS, False, Decision.ASK),
    (Mode.ACCEPT_EDITS, True, Decision.ALLOW),
    (Mode.BYPASS, False, Decision.ALLOW),
    (Mode.PLAN, True, Decision.ALLOW),
])
def test_mode_fallback(proj, home, mode, read_only, expected):
    v = check(engine(proj, home), mode=mode, read_only=read_only)
    assert v.decision is expected and v.source is Source.MODE


def test_wildcard_allow(proj, home):
    e = engine(proj, home, allow=["mcp__github__*"])
    v = check(e)
    assert v.decision is Decision.ALLOW and v.source is Source.RULE
    assert v.rule == "mcp__github__*"
    assert check(e, "mcp__gitlab__create_issue").decision is Decision.ASK


def test_exact_allow_only_that_tool(proj, home):
    e = engine(proj, home, allow=[TOOL])
    assert check(e).decision is Decision.ALLOW
    assert check(e, "mcp__github__create_issue_comment").decision is Decision.ASK


def test_deny_and_ask_beat_bypass_and_allow(proj, home):
    e = engine(proj, home, allow=["mcp__github__*"], deny=["mcp__github__delete_*"],
               ask=["mcp__github__merge_pr"])
    v = check(e, "mcp__github__delete_repo", Mode.BYPASS)
    assert v.decision is Decision.DENY and v.source is Source.RULE
    assert "mcp__github__delete_*" in v.reason
    assert check(e, "mcp__github__merge_pr", Mode.BYPASS).decision is Decision.ASK
    assert check(e, TOOL, Mode.BYPASS).decision is Decision.ALLOW


def test_blacklist_and_sandbox_do_not_apply(proj, home):
    e = engine(proj, home)
    args = {"command": "rm -rf /", "path": "C:\\Windows\\win.ini"}
    v = check(e, mode=Mode.BYPASS, args=args)
    assert v.decision is Decision.ALLOW and v.source is Source.MODE
    # built-in tools are still guarded
    assert e.check("bash", {"command": "rm -rf /"}, False, Mode.BYPASS).source is Source.BLACKLIST
    assert e.check("read_file", {"path": "C:\\Windows\\win.ini"}, True,
                   Mode.BYPASS).source is Source.SANDBOX


def test_mcp_rules_do_not_leak_to_builtins(proj, home):
    e = engine(proj, home, allow=["mcp__*"])
    assert e.check("bash", {"command": "echo hi"}, False, Mode.DEFAULT).decision is Decision.ASK


def test_remember_session(proj, home):
    e = engine(proj, home)
    assert e.rules_for(TOOL, ARGS) == [TOOL]
    e.remember(TOOL, ARGS, Choice.ALLOW_SESSION)
    assert check(e).decision is Decision.ALLOW
    assert check(e, "mcp__github__other").decision is Decision.ASK
    assert not (proj / ".mycoder" / "settings.local.yaml").exists()


def test_remember_always_persists(proj, home):
    e = engine(proj, home)
    e.remember(TOOL, ARGS, Choice.ALLOW_ALWAYS)
    data = yaml.safe_load((proj / ".mycoder" / "settings.local.yaml").read_text("utf-8"))
    assert data["permissions"]["allow"] == [TOOL]
    fresh = PermissionEngine.load(proj, home=home)
    assert check(fresh).decision is Decision.ALLOW and fresh.warnings == []


def test_builtin_remember_unchanged(proj, home):
    e = engine(proj, home)
    assert e.rules_for("bash", {"command": "git status && ls *.py"}) == [
        "Bash(git status)", "Bash(ls \\*.py)"]
    assert e.rules_for("write_file", {"path": "src/a.py"}) == ["Write(src/a.py)"]
    e.remember("bash", {"command": "ls *.py"}, Choice.ALLOW_SESSION)
    assert e.check("bash", {"command": "ls *.py"}, False, Mode.DEFAULT).decision is Decision.ALLOW
    assert e.check("bash", {"command": "ls a.py"}, False, Mode.DEFAULT).decision is Decision.ASK


def test_unknown_non_mcp_tool_still_has_no_rules(proj, home):
    e = engine(proj, home, allow=["mcp__*"])
    assert e.rules_for("mystery", {}) == []
    assert e.check("mystery", {}, False, Mode.DEFAULT).decision is Decision.ASK
