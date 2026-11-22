import pytest
import yaml

from mycoder.permission.settings import append_allow, load_settings
from mycoder.permission.types import Effect, Mode


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file(tmp_path):
    s = load_settings(tmp_path / "nope.yaml", "user")
    assert s.rules == [] and s.warnings == [] and s.default_mode is None


def test_empty_file(tmp_path):
    s = load_settings(write(tmp_path / "s.yaml", ""), "user")
    assert s.rules == [] and s.warnings == []


def test_bad_yaml_warns_without_content(tmp_path):
    p = write(tmp_path / "s.yaml", "secret_token: [1")
    s = load_settings(p, "project")
    assert s.rules == [] and len(s.warnings) == 1
    assert "项目级" in s.warnings[0] and "secret_token" not in s.warnings[0]


def test_top_level_list(tmp_path):
    s = load_settings(write(tmp_path / "s.yaml", "- a\n- b\n"), "local")
    assert s.rules == [] and len(s.warnings) == 1


def test_invalid_default_mode(tmp_path):
    s = load_settings(write(tmp_path / "s.yaml", "default_mode: turbo\n"), "user")
    assert s.default_mode is None and len(s.warnings) == 1


def test_valid_settings_and_bad_rules(tmp_path):
    p = write(tmp_path / "s.yaml", """
default_mode: acceptEdits
permissions:
  allow: ["Bash(git *)", "Foo(x)", 3]
  ask: ["Bash(npm publish*)"]
  deny: ["Read(.env)"]
""")
    s = load_settings(p, "project")
    assert s.default_mode is Mode.ACCEPT_EDITS
    assert [(r.text, r.effect) for r in s.rules] == [
        ("Bash(git *)", Effect.ALLOW), ("Bash(npm publish*)", Effect.ASK),
        ("Read(.env)", Effect.DENY)]
    assert all(r.origin == "project" for r in s.rules)
    assert len(s.warnings) == 2


def test_wrong_shapes(tmp_path):
    s = load_settings(write(tmp_path / "s.yaml", "permissions: [1]\n"), "user")
    assert s.rules == [] and len(s.warnings) == 1
    s = load_settings(write(tmp_path / "t.yaml", "permissions:\n  allow: Bash\n"), "user")
    assert s.rules == [] and len(s.warnings) == 1


def test_undecodable_file(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_bytes(b"\xff\xfe\x00bad")
    s = load_settings(p, "user")
    assert s.rules == [] and len(s.warnings) == 1


def test_append_allow_creates_and_dedups(tmp_path):
    p = tmp_path / ".mycoder" / "settings.local.yaml"
    append_allow(p, "Bash(git status)")
    append_allow(p, "Bash(git status)")
    append_allow(p, "Write(src/中文.py)")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data == {"permissions": {"allow": ["Bash(git status)", "Write(src/中文.py)"]}}


def test_append_allow_keeps_other_keys(tmp_path):
    p = write(tmp_path / "s.yaml",
              "default_mode: plan\npermissions:\n  deny: [\"Read(.env)\"]\n")
    append_allow(p, "Bash(ls)")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert data["default_mode"] == "plan"
    assert data["permissions"] == {"deny": ["Read(.env)"], "allow": ["Bash(ls)"]}


def test_append_allow_refuses_broken_file(tmp_path):
    p = write(tmp_path / "s.yaml", "a: [1")
    with pytest.raises(OSError):
        append_allow(p, "Bash(ls)")
    assert p.read_text(encoding="utf-8") == "a: [1"
