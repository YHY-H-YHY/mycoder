import sys

import pytest

from mycoder.permission.rules import (
    Rule,
    RuleSet,
    Target,
    exact_pattern,
    match_command,
    match_path,
    parse_rule,
    split_command,
)
from mycoder.permission.types import Effect


def cmd(command: str) -> Target:
    return Target("command", command=command, segments=tuple(split_command(command)))


def path(rel: str) -> Target:
    return Target("path", rel=rel)


def rules(*specs: tuple[str, Effect]) -> RuleSet:
    out = []
    for text, effect in specs:
        rule = parse_rule(text, effect, "local")
        assert rule is not None, text
        out.append(rule)
    return RuleSet(out)


A, Q, D = Effect.ALLOW, Effect.ASK, Effect.DENY


def test_parse():
    r = parse_rule("Bash(git *)", A, "user")
    assert r == Rule("Bash", "git *", A, "user")
    assert r.text == "Bash(git *)"
    bare = parse_rule("  Read ", A, "user")
    assert bare is not None and bare.pattern is None and bare.text == "Read"
    for bad in ("Foo(x)", "Bash(", "Bash()", "bash(ls)", "", 3, None, "Bash(ls) x"):
        assert parse_rule(bad, A, "user") is None


def test_split_command():
    assert split_command('git add . && git commit -m "a; b"') == [
        "git add .", 'git commit -m "a; b"']
    assert split_command("a; b || c | d\ne") == ["a", "b", "c", "d", "e"]
    assert split_command("echo 'x | y'") == ["echo 'x | y'"]
    assert split_command("  ; ;") == []


def test_command_matching():
    assert match_command("git status", "git status")
    assert not match_command("git status", "git push")
    assert match_command("git *", "git log --oneline")
    assert match_command("npm run test:*", "npm run test:unit")
    assert match_command("a\\*b", "a*b")
    assert not match_command("a\\*b", "axxb")


def test_path_matching():
    assert match_path("src/**", "src/a/b.py")
    assert not match_path("src/**", "docs/x.md")
    assert match_path("*.md", "a.md")
    assert not match_path("*.md", "docs/a.md")
    assert match_path("**/*.md", "docs/a.md")
    assert match_path("**/*.md", "a.md")
    assert match_path("./.env", ".env")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths are case-insensitive")
def test_path_case_insensitive_on_windows():
    assert match_path("Src/**", "src/A.py")


def test_exact_pattern():
    p = exact_pattern("a*b")
    assert match_command(p, "a*b")
    assert not match_command(p, "axxb")
    w = exact_pattern("type src\\a.py")
    assert match_command(w, "type src\\a.py")


def test_exact_command_and_wildcard():
    rs = rules(("Bash(git status)", A))
    assert rs.evaluate("Bash", cmd("git status"))[0] is A
    assert rs.evaluate("Bash", cmd("git push")) is None


def test_wildcard_does_not_cover_chained_command():
    rs = rules(("Bash(git *)", A))
    assert rs.evaluate("Bash", cmd("git log --oneline"))[0] is A
    assert rs.evaluate("Bash", cmd("git status; Remove-Item x")) is None
    assert rs.evaluate("Bash", cmd("git status && git diff"))[0] is A
    assert rs.evaluate("Bash", cmd("git status | Remove-Item x")) is None


def test_exact_rule_covering_whole_compound():
    rs = rules(("Bash(git add . && git commit)", A))
    assert rs.evaluate("Bash", cmd("git add . && git commit"))[0] is A


def test_segments_covered_by_different_rules():
    rs = rules(("Bash(git *)", A), ("Bash(npm test)", A))
    assert rs.evaluate("Bash", cmd("git add . && npm test"))[0] is A
    assert rs.evaluate("Bash", cmd("git add . && npm publish")) is None


def test_priority_deny_over_ask_over_allow():
    rs = rules(("Bash(git *)", A), ("Bash(git push*)", D))
    assert rs.evaluate("Bash", cmd("git push origin"))[0] is D
    rs = rules(("Bash(git *)", A), ("Bash(git push*)", Q))
    assert rs.evaluate("Bash", cmd("git push origin"))[0] is Q
    rs = rules(("Bash(git push*)", Q), ("Bash(git push*)", D))
    assert rs.evaluate("Bash", cmd("git push"))[0] is D


def test_deny_hits_any_segment():
    rs = rules(("Bash(git push*)", D), ("Bash", A))
    effect, rule = rs.evaluate("Bash", cmd("git add . && git push"))
    assert effect is D and rule.text == "Bash(git push*)"


def test_path_rules_and_bare():
    rs = rules(("Write(src/**)", A), ("Read(.env)", Q), ("Edit", D))
    assert rs.evaluate("Write", path("src/a/b.py"))[0] is A
    assert rs.evaluate("Write", path("docs/x.md")) is None
    assert rs.evaluate("Read", path(".env"))[0] is Q
    assert rs.evaluate("Edit", path("anything.txt"))[0] is D


def test_rules_only_apply_to_their_tool():
    rs = rules(("Read(.env)", D))
    assert rs.evaluate("Write", path(".env")) is None
    assert rs.evaluate("Read", path(".env"))[0] is D


def test_dedup_add():
    rs = rules(("Bash(ls)", A))
    rs.add(Rule("Bash", "ls", A, "session"))
    assert len(rs) == 1
