"""ch11 F1-F4: parsing Skill files, layouts and attached files."""

import subprocess
import sys

import pytest

from mycoder.command.registry import NAME_RE as COMMAND_NAME_RE
from mycoder.skills import (
    MAX_SKILL_BYTES,
    NAME_RE,
    ExecMode,
    ForkContext,
    SkillParseError,
    Tier,
    parse_skill,
    split_frontmatter,
)

GOOD = """---
name: commit
description: 提交改动
tools: [bash, read_file]
mode: fork
context: recent
model: deepseek-reasoner
extra: ignored
---
第一步。
第二步：$ARGUMENTS
"""


def write(path, text, encoding="utf-8"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding) if isinstance(text, str) else text)
    return path


def test_parse_all_fields(tmp_path):
    skill = parse_skill(write(tmp_path / "commit.md", GOOD), Tier.USER)
    assert skill.name == "commit" and skill.description == "提交改动"
    assert skill.tools == ("bash", "read_file")
    assert skill.mode is ExecMode.FORK and skill.context is ForkContext.RECENT
    assert skill.model == "deepseek-reasoner"
    assert skill.body == "第一步。\n第二步：$ARGUMENTS"
    assert skill.tier is Tier.USER and not skill.is_directory and skill.resources() == []


def test_defaults_and_tools_as_string(tmp_path):
    text = "---\nname: a\ndescription: d\ntools: bash, read_file ,\n---\nbody"
    skill = parse_skill(write(tmp_path / "a.md", text), Tier.PROJECT)
    assert skill.tools == ("bash", "read_file")
    assert skill.mode is ExecMode.INLINE and skill.context is ForkContext.NONE
    assert skill.model is None
    plain = parse_skill(write(tmp_path / "b.md", "---\nname: b\ndescription: d\n---\nx"),
                        Tier.PROJECT)
    assert plain.tools is None
    empty = parse_skill(write(tmp_path / "c.md", "---\nname: c\ndescription: d\ntools: []\n---"),
                        Tier.PROJECT)
    assert empty.tools == () and empty.body == ""


def test_bom_crlf_and_multiline_description(tmp_path):
    text = "﻿---\r\nname: a\r\ndescription: |\r\n  两行\r\n  说明\r\n---\r\nbody\r\n"
    skill = parse_skill(write(tmp_path / "a.md", text), Tier.USER)
    assert skill.description == "两行 说明" and skill.body == "body"


@pytest.mark.parametrize(("text", "reason"), [
    ("name: a\n", "缺少 frontmatter"),
    ("---\nname: a\ndescription: d\n", "没有结束标记"),
    ("---\nname: [a\n---\n", "YAML 格式错误"),
    ("---\n- a\n- b\n---\n", "键值映射"),
    ("---\ndescription: d\n---\n", "缺少 name"),
    ("---\nname: Bad Name\ndescription: d\n---\n", "name 不合法"),
    ("---\nname: 1x\ndescription: d\n---\n", "name 不合法"),
    ("---\nname: a\n---\n", "缺少 description"),
    ("---\nname: a\ndescription: 3\n---\n", "缺少 description"),
    ("---\nname: a\ndescription: d\nmode: parallel\n---\n", "mode 取值非法"),
    ("---\nname: a\ndescription: d\ncontext: half\n---\n", "context 取值非法"),
    ("---\nname: a\ndescription: d\ntools: 3\n---\n", "tools 必须是"),
    ("---\nname: a\ndescription: d\ntools: [bash, 2]\n---\n", "tools 必须是"),
    ("---\nname: a\ndescription: d\nmodel: [x]\n---\n", "model 必须是"),
])
def test_parse_errors(tmp_path, text, reason):
    with pytest.raises(SkillParseError, match=reason):
        parse_skill(write(tmp_path / "a.md", text), Tier.USER)


def test_not_utf8_and_too_large(tmp_path):
    with pytest.raises(SkillParseError, match="UTF-8"):
        parse_skill(write(tmp_path / "a.md", "---\nname: 名\n---".encode("gbk")), Tier.USER)
    big = "---\nname: a\ndescription: d\n---\n" + "x" * MAX_SKILL_BYTES
    with pytest.raises(SkillParseError, match="文件过大"):
        parse_skill(write(tmp_path / "b.md", big), Tier.USER)
    with pytest.raises(SkillParseError, match="无法读取"):
        parse_skill(tmp_path / "missing.md", Tier.USER)


def test_split_frontmatter_empty_head():
    assert split_frontmatter("---\n---\nbody") == ({}, "body")


def test_directory_resources(tmp_path):
    root = tmp_path / "pack"
    entry = write(root / "SKILL.md", "---\nname: pack\ndescription: d\n---\nbody")
    write(root / "template.md", "t")
    write(root / "scripts" / "run.py", "r")
    write(root / "a" / "b" / "deep.txt", "level 3")
    write(root / "a" / "b" / "c" / "too-deep.txt", "level 4")
    write(root / ".hidden", "h")
    write(root / ".git" / "x", "h")
    write(root / "__pycache__" / "x.pyc", "h")
    skill = parse_skill(entry, Tier.PROJECT, is_directory=True)
    assert skill.is_directory and skill.directory == root
    assert skill.resources() == ["a/b/deep.txt", "scripts/run.py", "template.md"]


def test_resources_capped_at_fifty(tmp_path):
    root = tmp_path / "many"
    entry = write(root / "SKILL.md", "---\nname: many\ndescription: d\n---\n")
    for i in range(60):
        write(root / f"f{i:02d}.txt", "x")
    resources = parse_skill(entry, Tier.USER, is_directory=True).resources()
    assert len(resources) == 50 and resources[0] == "f00.txt"


def test_name_rule_matches_commands():
    assert NAME_RE.pattern == COMMAND_NAME_RE.pattern


def test_skills_package_does_not_import_textual():
    code = "import sys, mycoder.skills; print('textual' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True).stdout.strip()
    assert out == "False"
