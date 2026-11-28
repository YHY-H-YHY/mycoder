"""ch13 F5/F6/F7/F30: the three-tier Agent catalog."""

import subprocess
import sys

import pytest

from mycoder.permission import Mode
from mycoder.subagent import AgentCatalog, AgentRoots, Source


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def role(name, desc="d", extra=""):
    return f"---\nname: {name}\ndescription: {desc}\n{extra}---\nBODY-{desc}"


@pytest.fixture
def roots(tmp_path):
    return AgentRoots(tmp_path / "proj" / ".mycoder" / "agents", tmp_path / "home" / "agents")


def test_builtin(roots):
    c = AgentCatalog(roots)
    assert c.load() == []
    assert c.names() == ["Explore", "general-purpose", "Plan"]
    explore, plan, gp = c.resolve("explore"), c.resolve("Plan"), c.resolve("GENERAL-PURPOSE")
    assert explore.disallowed_tools == ("write_file", "edit_file") and explore.max_turns == 30
    assert explore.model == "inherit" and explore.permission_mode is None
    assert plan.permission_mode is Mode.PLAN and plan.max_turns == 15
    assert gp.tools is None and gp.disallowed_tools == () and gp.max_turns == 30
    assert all(d.source is Source.BUILTIN and not d.is_custom for d in c.list())
    assert "只读探索" in c.describe() or "只读代码探索" in c.describe()
    assert c.list_by_source(Source.PLUGIN) == []


@pytest.mark.parametrize(("tiers", "expected"), [
    (("project", "user"), Source.PROJECT),
    (("user",), Source.USER),
    ((), Source.BUILTIN),
])
def test_override(roots, tiers, expected):
    if "project" in tiers:
        write(roots.project / "explore.md", role("explore", "project"))
    if "user" in tiers:
        write(roots.user / "Explore.md", role("Explore", "user"))
    c = AgentCatalog(roots)
    assert c.load() == []
    d = c.resolve("Explore")
    assert d.source is expected
    assert len([x for x in c.list() if x.key == "explore"]) == 1
    if expected is Source.PROJECT:
        assert d.system_prompt == "BODY-project" and d.name == "explore"


def test_custom_and_bad_files(roots):
    write(roots.project / "a.md", role("mine", "first"))
    write(roots.project / "b.md", role("MINE", "second"))
    write(roots.project / "broken.md", "---\nname: broken\n")
    write(roots.project / "warn.md", role("warn", extra="permissionMode: nope\n"))
    write(roots.project / "notes.txt", "ignored")
    c = AgentCatalog(roots)
    warnings = c.load()
    assert any("broken.md" in w and "跳过" in w for w in warnings)
    assert any("同一层重复" in w and "b.md" in w for w in warnings)
    assert any("permissionMode" in w for w in warnings)
    assert c.resolve("mine").description == "first" and c.resolve("mine").is_custom
    assert c.resolve("warn") is not None and c.resolve("broken") is None
    assert [d.name for d in c.list_by_source(Source.PROJECT)] == ["mine", "warn"]


def test_broken_builtin_raises(tmp_path, roots):
    builtin = tmp_path / "builtin"
    write(builtin / "x.md", "no frontmatter")
    c = AgentCatalog(AgentRoots(roots.project, roots.user, builtin))
    with pytest.raises(RuntimeError, match="内置 Agent 定义损坏"):
        c.load()


def test_fork_definition(roots):
    d = AgentCatalog(roots).fork_definition()
    assert d.is_fork and d.background and d.tools is None and not d.is_custom


def test_default_roots(tmp_path, home):
    r = AgentRoots.default(tmp_path)
    assert r.project == tmp_path / ".mycoder" / "agents" and r.user == home / "agents"


def test_no_textual():
    code = "import sys, mycoder.subagent; print('textual' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "False"
