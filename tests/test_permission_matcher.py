"""ch12 F1-F4: the four matcher kinds, shared by permission rules and Hook conditions."""

import pytest

from mycoder.permission.engine import PermissionEngine
from mycoder.permission.matcher import (
    ExactMatcher,
    GlobMatcher,
    MatcherError,
    NotMatcher,
    RegexMatcher,
    compile_pattern,
    compile_spec,
    is_whole_safe,
)
from mycoder.permission.rules import Rule, RuleSet, Target, exact_pattern, parse_rule_checked
from mycoder.permission.settings import load_settings
from mycoder.permission.types import Decision, Effect, Mode


@pytest.mark.parametrize(("pattern", "text", "hit"), [
    ("=git status", "git status", True),
    ("=git status", "git status -s", False),
    ("=", "", True),
    ("~^npm (install|test)$", "npm install", True),
    ("~^npm (install|test)$", "npm run dev", False),
    ("~rm", "sudo rm -rf", True),  # searched, not anchored
    ("!=foo", "foo", False),
    ("!=foo", "bar", True),
    ("!~^rm", "rm -rf .", False),
    ("!~^rm", "ls -lh", True),
    ("!git *", "git status", False),
    ("!git *", "npm install", True),
    ("!!=x", "x", True),  # double negation
    ("git *", "git log", True),
    ("\\=x", "=x", True),  # escaped: a literal leading =
    ("\\~x", "~x", True),
    ("\\!x", "!x", True),
    ("\\!x", "x", False),
], ids=lambda v: repr(v))
def test_compile_pattern_command(pattern, text, hit):
    assert compile_pattern(pattern, "command").match(text) is hit


def test_kinds_and_str():
    assert isinstance(compile_pattern("=a", "path"), ExactMatcher)
    assert isinstance(compile_pattern("~a", "path"), RegexMatcher)
    assert isinstance(compile_pattern("!a", "path"), NotMatcher)
    assert isinstance(compile_pattern("a", "path"), GlobMatcher)
    assert str(compile_pattern("!~^rm", "command")) == "!~^rm"
    assert str(compile_pattern("=x", "command")) == "=x"


@pytest.mark.parametrize(("pattern", "needle"), [
    ("", "模式为空"), ("!", "缺少"), ("~", "正则为空"), ("~npm (install", "正则错误"),
    ("!~[", "正则错误"),
])
def test_compile_errors(pattern, needle):
    with pytest.raises(MatcherError, match=needle):
        compile_pattern(pattern, "command")


def test_path_and_hook_globs():
    path = compile_pattern("src/*.py", "path")
    assert path.match("src/a.py") and not path.match("src/sub/a.py")
    hook = compile_spec({"type": "glob", "value": "**/*.py"})
    assert hook.match("a.py") and hook.match("src/a.py")
    assert hook.match("D:\\work\\proj\\src\\a.py")  # backslashes normalised
    assert not hook.match("a.txt")


@pytest.mark.parametrize(("spec", "text", "hit"), [
    ({"type": "exact", "value": "write_file"}, "write_file", True),
    ({"type": "exact", "value": False}, "false", True),
    ({"type": "exact", "value": True}, "false", False),
    ({"type": "exact", "value": 3}, "3", True),
    ({"type": "regex", "value": "(?i)delete"}, "请帮我 DELETE 文件", True),
    ({"type": "not", "inner": {"type": "regex", "value": "^rm"}}, "ls", True),
    ({"type": "not", "inner": {"type": "not", "inner": {"type": "exact", "value": "a"}}},
     "a", True),
    ({"type": "exact", "value": ""}, "", True),
])
def test_compile_spec(spec, text, hit):
    assert compile_spec(spec).match(text) is hit


@pytest.mark.parametrize(("spec", "needle"), [
    ("x", "映射"), ({"type": "fuzzy", "value": "a"}, "match.type"),
    ({"type": "exact"}, "缺少 value"), ({"type": "exact", "value": [1]}, "缺少 value"),
    ({"type": "not"}, "缺少 inner"), ({"type": "not", "inner": "x"}, "映射"),
    ({"type": "regex", "value": "("}, "正则错误"), ({"type": "glob", "value": ""}, "glob 为空"),
    ({"type": "exact", "value": "a", "inner": {}}, "不接受字段"),
])
def test_compile_spec_errors(spec, needle):
    with pytest.raises(MatcherError, match=needle):
        compile_spec(spec)


def test_whole_safe():
    assert is_whole_safe(compile_pattern("=git status", "command"))
    assert is_whole_safe(compile_pattern("git status", "command"))
    assert not is_whole_safe(compile_pattern("git *", "command"))
    assert not is_whole_safe(compile_pattern("~^git", "command"))
    assert not is_whole_safe(compile_pattern("!rm *", "command"))


# ---- in permission rules ----

def cmd(command):
    from mycoder.permission.rules import split_command
    return Target("command", command=command, segments=tuple(split_command(command)))


def rules(*texts, effect=Effect.DENY):
    out = []
    for text in texts:
        rule, reason = parse_rule_checked(text, effect, "project")
        assert rule is not None, reason
        out.append(rule)
    return RuleSet(out)


def test_rule_exact_and_regex_deny():
    rs = rules("Bash(=git status)")
    assert rs.evaluate("Bash", cmd("git status"))[0] is Effect.DENY
    assert rs.evaluate("Bash", cmd("git status -s")) is None
    rs = rules("Bash(~^npm (install|test)$)")
    assert rs.evaluate("Bash", cmd("npm install"))
    assert rs.evaluate("Bash", cmd("npm run dev")) is None
    rs = rules("Bash(!~^rm)")
    assert rs.evaluate("Bash", cmd("rm -rf .")) is None
    assert rs.evaluate("Bash", cmd("ls -lh"))


def test_allow_must_cover_every_segment():
    rs = rules("Bash(!~^rm)", effect=Effect.ALLOW)
    assert rs.evaluate("Bash", cmd("ls -lh"))[0] is Effect.ALLOW
    assert rs.evaluate("Bash", cmd("ls && rm x")) is None
    rs = rules("Bash(~^git )", effect=Effect.ALLOW)
    assert rs.evaluate("Bash", cmd("git status; rm y")) is None
    assert rs.evaluate("Bash", cmd("git status && git log"))
    rs = rules("Bash(=git status)", effect=Effect.ALLOW)
    assert rs.evaluate("Bash", cmd("git status"))[0] is Effect.ALLOW


def test_path_rules_with_prefixes():
    rs = rules("Write(~\\.env$)")
    assert rs.evaluate("Write", Target("path", rel="config/.env"))
    assert rs.evaluate("Write", Target("path", rel="src/a.py")) is None
    rs = rules("Write(!src/**)")
    assert rs.evaluate("Write", Target("path", rel="docs/a.md"))
    assert rs.evaluate("Write", Target("path", rel="src/a.py")) is None


def test_rule_equality_ignores_matcher():
    a = Rule("Bash", "git *", Effect.ALLOW)
    assert a == Rule("Bash", "git *", Effect.ALLOW) and a.matcher is not None
    assert Rule("Bash", None, Effect.ALLOW).matcher is None


def test_exact_pattern_escapes_prefix_chars():
    for literal in ("=x", "~x", "!x", "a*b", "\\y"):
        assert compile_pattern(exact_pattern(literal), "command").match(literal)
        assert not compile_pattern(exact_pattern(literal), "command").match(literal + "z")


def test_invalid_rule_warning_has_reason(tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text("permissions:\n  deny:\n    - 'Bash(~npm (install)'\n    - 'Bash(!)'\n"
                    "    - 'Bash(=git status)'\n", encoding="utf-8")
    loaded = load_settings(path, "project")
    assert [r.text for r in loaded.rules] == ["Bash(=git status)"]
    assert len(loaded.warnings) == 2
    assert "Bash(~npm (install)" in loaded.warnings[0] and "正则错误" in loaded.warnings[0]
    assert str(path) in loaded.warnings[0]
    assert "缺少" in loaded.warnings[1]


def test_engine_end_to_end(tmp_path):
    (tmp_path / ".mycoder").mkdir()
    (tmp_path / ".mycoder" / "settings.yaml").write_text(
        "permissions:\n  deny: ['Bash(=git status)']\n  allow: ['Bash(~^npm (install|test)$)']\n",
        encoding="utf-8")
    engine = PermissionEngine.load(tmp_path, home=tmp_path / "home")
    check = engine.check
    assert check("bash", {"command": "git status"}, False, Mode.DEFAULT).decision is Decision.DENY
    assert check("bash", {"command": "git status -s"}, False,
                 Mode.DEFAULT).decision is Decision.ASK
    assert check("bash", {"command": "npm test"}, False, Mode.DEFAULT).decision is Decision.ALLOW
    assert check("bash", {"command": "npm run dev"}, False,
                 Mode.DEFAULT).decision is Decision.ASK
