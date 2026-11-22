import sys

import pytest
import yaml

from mycoder.permission import Choice, Decision, Mode, PermissionEngine, Source
from mycoder.permission.engine import categorize, mode_fallback
from mycoder.permission.types import Category


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x", encoding="utf-8")
    (root / ".env").write_text("K=V", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    return root


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def settings(path, **data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def user_file(home):
    return home / "settings.yaml"


def project_file(proj):
    return proj / ".mycoder" / "settings.yaml"


def local_file(proj):
    return proj / ".mycoder" / "settings.local.yaml"


def engine(proj, home):
    return PermissionEngine.load(proj, home=home)


def bash(e, command, mode=Mode.DEFAULT):
    return e.check("bash", {"command": command}, False, mode)


def read(e, path, mode=Mode.DEFAULT):
    return e.check("read_file", {"path": path}, True, mode)


def write(e, path, mode=Mode.DEFAULT):
    return e.check("write_file", {"path": path, "content": "x"}, False, mode)


MATRIX = {
    Mode.DEFAULT: (Decision.ALLOW, Decision.ASK, Decision.ASK),
    Mode.ACCEPT_EDITS: (Decision.ALLOW, Decision.ALLOW, Decision.ASK),
    Mode.PLAN: (Decision.ALLOW, Decision.ASK, Decision.ASK),
    Mode.BYPASS: (Decision.ALLOW, Decision.ALLOW, Decision.ALLOW),
}


@pytest.mark.parametrize("mode", list(Mode))
def test_mode_matrix(proj, home, mode):
    e = engine(proj, home)
    r, w, x = MATRIX[mode]
    assert read(e, "src/a.py", mode).decision is r
    assert write(e, "src/b.py", mode).decision is w
    assert e.check("edit_file", {"path": "src/a.py"}, False, mode).decision is w
    assert bash(e, "python -V", mode).decision is x
    for decision, mode_decision in zip(MATRIX[mode], (
            mode_fallback(mode, Category.READ), mode_fallback(mode, Category.WRITE),
            mode_fallback(mode, Category.EXEC)), strict=True):
        assert decision is mode_decision


def test_categorize():
    assert categorize("write_file", False) is Category.WRITE
    assert categorize("edit_file", False) is Category.WRITE
    assert categorize("bash", False) is Category.EXEC
    assert categorize("glob", True) is Category.READ
    assert categorize("mystery", False) is Category.EXEC


def test_blacklist_beats_bypass_and_rules(proj, home):
    settings(local_file(proj), permissions={"allow": ["Bash"], "deny": ["Bash(rm*)"]})
    e = engine(proj, home)
    v = bash(e, "rm -rf /", Mode.BYPASS)
    assert v.decision is Decision.DENY and v.source is Source.BLACKLIST
    assert "危险命令黑名单" in v.reason


def test_deny_rule_short_circuits_bypass(proj, home):
    settings(user_file(home), permissions={"deny": ["Bash(git push*)"]})
    v = bash(engine(proj, home), "git push", Mode.BYPASS)
    assert v.decision is Decision.DENY and v.source is Source.RULE
    assert "git push*" in v.reason


def test_allow_rule_in_default(proj, home):
    settings(project_file(proj), permissions={"allow": ["Bash(git status)"]})
    v = bash(engine(proj, home), "git status")
    assert v.decision is Decision.ALLOW and v.source is Source.RULE


def test_layers_are_skipped_when_irrelevant(proj, home):
    e = engine(proj, home)
    assert write(e, "rm -rf /.txt", Mode.BYPASS).decision is Decision.ALLOW
    v = bash(e, "type ..\\outside.txt")
    assert v.decision is Decision.ASK and v.source is Source.MODE


def test_sandbox(proj, home, tmp_path):
    e = engine(proj, home)
    for raw in ("../outside.txt", str(tmp_path / "outside.txt")):
        v = read(e, raw, Mode.BYPASS)
        assert v.decision is Decision.DENY and v.source is Source.SANDBOX
        assert "路径在项目目录之外" in v.reason
    v = e.check("write_file", {"content": "x"}, False, Mode.BYPASS)
    assert v.decision is Decision.DENY and v.source is Source.SANDBOX
    assert read(e, "a\0b").decision is Decision.DENY
    assert e.check("glob", {"pattern": "*.py"}, True, Mode.DEFAULT).decision is Decision.ALLOW
    v = e.check("grep", {"pattern": "x", "path": ".."}, True, Mode.DEFAULT)
    assert v.decision is Decision.DENY


@pytest.mark.skipif(sys.platform != "win32", reason="Windows paths")
def test_sandbox_windows_system_file(proj, home):
    v = read(engine(proj, home), "C:\\Windows\\win.ini", Mode.BYPASS)
    assert v.decision is Decision.DENY and v.source is Source.SANDBOX


def test_sandbox_beats_allow_rule(proj, home):
    settings(local_file(proj), permissions={"allow": ["Read"]})
    assert read(engine(proj, home), "../outside.txt").decision is Decision.DENY


def test_ask_rule_in_bypass(proj, home):
    settings(project_file(proj), permissions={"ask": ["Read(.env)"]})
    v = read(engine(proj, home), ".env", Mode.BYPASS)
    assert v.decision is Decision.ASK and v.source is Source.RULE
    assert v.choices == (Choice.ALLOW_ONCE, Choice.DENY)


def test_merge_ignores_layer(proj, home):
    settings(user_file(home), permissions={"deny": ["Bash(git push*)"]})
    settings(local_file(proj), permissions={"allow": ["Bash(git *)"]})
    e = engine(proj, home)
    assert bash(e, "git push").decision is Decision.DENY
    assert bash(e, "git status").decision is Decision.ALLOW


def test_project_ask_beats_local_allow(proj, home):
    settings(project_file(proj), permissions={"ask": ["Write(src/**)"]})
    settings(local_file(proj), permissions={"allow": ["Write(src/**)"]})
    v = write(engine(proj, home), "src/x.py", Mode.ACCEPT_EDITS)
    assert v.decision is Decision.ASK and v.source is Source.RULE


def test_tool_routing(proj, home):
    settings(local_file(proj), permissions={"deny": [
        "Read(src/a.py)", "Glob(src)", "Grep(src)", "Edit(src/a.py)"]})
    e = engine(proj, home)
    assert read(e, "src/a.py").decision is Decision.DENY
    assert write(e, "src/a.py", Mode.BYPASS).decision is Decision.ALLOW
    assert e.check("edit_file", {"path": "src/a.py"}, False, Mode.BYPASS).decision \
        is Decision.DENY
    assert e.check("glob", {"pattern": "*", "path": "src"}, True, Mode.DEFAULT).decision \
        is Decision.DENY
    assert e.check("grep", {"pattern": "x", "path": "src"}, True, Mode.DEFAULT).decision \
        is Decision.DENY
    assert e.check("grep", {"pattern": "x"}, True, Mode.DEFAULT).decision is Decision.ALLOW
    assert bash(e, "cat src/a.py", Mode.BYPASS).decision is Decision.ALLOW


def test_start_mode_precedence(proj, home):
    assert engine(proj, home).start_mode is Mode.DEFAULT
    settings(user_file(home), default_mode="bypassPermissions")
    assert engine(proj, home).start_mode is Mode.BYPASS
    settings(project_file(proj), default_mode="acceptEdits")
    assert engine(proj, home).start_mode is Mode.ACCEPT_EDITS
    settings(local_file(proj), default_mode="plan")
    assert engine(proj, home).start_mode is Mode.PLAN
    settings(local_file(proj), default_mode="nonsense")
    e = engine(proj, home)
    assert e.start_mode is Mode.ACCEPT_EDITS and e.warnings


def test_broken_layer_degrades(proj, home):
    project_file(proj).parent.mkdir(parents=True)
    project_file(proj).write_text("permissions: [oops", encoding="utf-8")
    settings(user_file(home), permissions={"deny": ["Bash(git push*)"]})
    e = engine(proj, home)
    assert e.warnings and "oops" not in " ".join(e.warnings)
    assert bash(e, "git push").decision is Decision.DENY


def test_unknown_tool(proj, home):
    e = engine(proj, home)
    assert e.check("mystery", {}, False, Mode.DEFAULT).decision is Decision.ASK
    assert e.check("mystery", {}, False, Mode.BYPASS).decision is Decision.ALLOW
    assert e.check("mystery_ro", {}, True, Mode.DEFAULT).decision is Decision.ALLOW


def test_remember_session(proj, home):
    e = engine(proj, home)
    assert write(e, "src/n.py").decision is Decision.ASK
    e.remember("write_file", {"path": "src/n.py"}, Choice.ALLOW_SESSION)
    v = write(e, "src/n.py")
    assert v.decision is Decision.ALLOW and v.source is Source.RULE
    assert write(e, "src/other.py").decision is Decision.ASK
    assert not local_file(proj).exists()
    assert write(engine(proj, home), "src/n.py").decision is Decision.ASK


def test_remember_always(proj, home):
    e = engine(proj, home)
    e.remember("bash", {"command": "git add . && npm test"}, Choice.ALLOW_ALWAYS)
    data = yaml.safe_load(local_file(proj).read_text(encoding="utf-8"))
    assert data["permissions"]["allow"] == ["Bash(git add .)", "Bash(npm test)"]
    for fresh in (e, engine(proj, home)):
        assert bash(fresh, "git add . && npm test").decision is Decision.ALLOW
        assert bash(fresh, "npm test; Remove-Item x").decision is Decision.ASK


def test_remember_escapes_wildcards(proj, home):
    e = engine(proj, home)
    e.remember("bash", {"command": "ls *.py"}, Choice.ALLOW_SESSION)
    assert bash(e, "ls *.py").decision is Decision.ALLOW
    assert bash(e, "ls x.py").decision is Decision.ASK


def test_remember_once_and_deny_are_noops(proj, home):
    e = engine(proj, home)
    e.remember("bash", {"command": "ls"}, Choice.ALLOW_ONCE)
    e.remember("bash", {"command": "ls"}, Choice.DENY)
    assert bash(e, "ls").decision is Decision.ASK


def test_remember_always_broken_file_keeps_session(proj, home):
    local_file(proj).parent.mkdir(parents=True)
    local_file(proj).write_text("a: [1", encoding="utf-8")
    e = engine(proj, home)
    with pytest.raises(OSError):
        e.remember("bash", {"command": "ls"}, Choice.ALLOW_ALWAYS)
    assert bash(e, "ls").decision is Decision.ALLOW
