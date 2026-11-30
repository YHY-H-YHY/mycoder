"""ch13 F4/F6: parsing Agent definition files."""

from pathlib import Path

import pytest

from mycoder.permission import Mode
from mycoder.subagent import DefinitionError, Source, parse_definition, parse_file

FULL = """---
name: reviewer
description: 审查  代码
tools: [read_file, grep]
disallowedTools: bash, write_file
model: deepseek-reasoner
maxTurns: 7
permissionMode: acceptEdits
background: true
---

你是审查者。
只读。
"""


def parse(text, source=Source.PROJECT):
    return parse_definition(text, Path("x.md"), source)


def test_full():
    d, warnings = parse(FULL)
    assert warnings == []
    assert d.name == "reviewer" and d.description == "审查 代码"
    assert d.tools == ("read_file", "grep") and d.disallowed_tools == ("bash", "write_file")
    assert d.model == "deepseek-reasoner" and d.max_turns == 7
    assert d.permission_mode is Mode.ACCEPT_EDITS and not d.dont_ask and d.background
    assert d.system_prompt == "你是审查者。\n只读。"
    assert d.source is Source.PROJECT and d.is_custom and not d.is_fork


def test_minimal_defaults():
    d, warnings = parse("---\nname: Explore\ndescription: d\n---\nbody")
    assert warnings == []
    assert d.tools is None and d.disallowed_tools == () and d.model == "inherit"
    assert d.max_turns == 0 and d.permission_mode is None and not d.background
    assert d.key == "explore"


def test_dont_ask():
    d, warnings = parse("---\nname: a\ndescription: d\npermissionMode: dontAsk\n---\n")
    assert warnings == [] and d.dont_ask and d.permission_mode is None


def test_bom_and_crlf():
    d, _ = parse("﻿---\r\nname: a\r\ndescription: d\r\n---\r\nline1\r\nline2")
    assert d.system_prompt == "line1\nline2"


@pytest.mark.parametrize(("text", "reason"), [
    ("name: a\n", "缺少 frontmatter"),
    ("---\nname: a\ndescription: d\n", "没有结束标记"),
    ("---\nname: [a\n---\n", "YAML 格式错误"),
    ("---\ndescription: d\n---\n", "缺少 name"),
    ("---\nname: 1abc\ndescription: d\n---\n", "name 不合法"),
    ("---\nname: a b\ndescription: d\n---\n", "name 不合法"),
    ("---\nname: " + "a" * 33 + "\ndescription: d\n---\n", "name 不合法"),
    ("---\nname: a\n---\n", "缺少 description"),
    ("---\nname: a\ndescription: d\ntools: 3\n---\n", "tools 必须"),
    ("---\nname: a\ndescription: d\ndisallowedTools: {x: 1}\n---\n", "disallowedTools 必须"),
])
def test_fatal(text, reason):
    with pytest.raises(DefinitionError, match=reason):
        parse(text)


@pytest.mark.parametrize(("line", "field", "check"), [
    ("model: 3", "model", lambda d: d.model == "inherit"),
    ("permissionMode: sometimes", "permissionMode", lambda d: d.permission_mode is None),
    ("maxTurns: 0", "maxTurns", lambda d: d.max_turns == 0),
    ("maxTurns: lots", "maxTurns", lambda d: d.max_turns == 0),
    ("background: maybe", "background", lambda d: d.background is False),
])
def test_fallback_with_warning(line, field, check):
    d, warnings = parse(f"---\nname: a\ndescription: d\n{line}\n---\nbody")
    assert len(warnings) == 1 and field in warnings[0] and "x.md" in warnings[0]
    assert check(d) and d.system_prompt == "body"


def test_parse_file(tmp_path):
    path = tmp_path / "r.md"
    path.write_bytes(FULL.encode("utf-8"))
    d, _ = parse_file(path, Source.USER)
    assert d.path == path and d.source is Source.USER
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"---\nname: \xff\n---\n")
    with pytest.raises(DefinitionError, match="UTF-8"):
        parse_file(bad, Source.USER)
    with pytest.raises(DefinitionError, match="无法读取"):
        parse_file(tmp_path / "missing.md", Source.USER)


# ---- ch14 F21: isolation ----

ISO = "---\nname: w\ndescription: d\nisolation: {value}\n---\nbody\n"


@pytest.mark.parametrize("value", ["worktree", "Worktree", " WORKTREE "])
def test_isolation_worktree(value):
    d, warnings = parse(ISO.format(value=value))
    assert d.isolation == "worktree" and warnings == []


@pytest.mark.parametrize("value", ["docker", "1", "[a]"])
def test_isolation_bad(value):
    d, warnings = parse(ISO.format(value=value))
    assert d.isolation == "" and "isolation" in warnings[0]


def test_isolation_default():
    d, _ = parse("---\nname: w\ndescription: d\n---\nbody\n")
    assert d.isolation == ""
    d, warnings = parse(ISO.format(value='""'))
    assert d.isolation == "" and warnings == []


def test_describe_marks_isolation(tmp_path):
    from mycoder.subagent import AgentCatalog, AgentRoots

    root = tmp_path / "agents"
    root.mkdir()
    (root / "w.md").write_text(ISO.format(value="worktree"), encoding="utf-8")
    c = AgentCatalog(AgentRoots(root, tmp_path / "u"))
    c.load()
    line = next(x for x in c.describe().splitlines() if x.startswith("- w："))
    assert line.endswith("（Worktree 隔离）")
    assert "Worktree" not in next(x for x in c.describe().splitlines() if "Explore" in x)
