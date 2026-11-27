"""ch11 F8: the load_skill tool."""

import logging

import pytest

from mycoder.skills import LOAD_SKILL, SYSTEM_TOOLS, Catalog, LoadSkillTool, SkillRoots
from mycoder.skills.tool import RESOURCE_MAX_BYTES
from mycoder.tools.base import ToolContext


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8")
    return path


@pytest.fixture
def setup(tmp_path):
    project = tmp_path / "project"
    write(project / "single.md", "---\nname: single\ndescription: 单文件\n---\nSINGLE-BODY")
    write(project / "pack" / "SKILL.md", "---\nname: pack\ndescription: 目录型\n---\nPACK-BODY")
    write(project / "pack" / "checklist.md", "清单内容")
    write(project / "pack" / "sub" / "t.md", "模板")
    write(project / "pack" / "big.txt", "x" * (RESOURCE_MAX_BYTES + 1))
    write(project / "pack" / "bin.dat", b"\xff\xfe\x00\x01")
    write(tmp_path / "outside.txt", "secret")
    catalog = Catalog(SkillRoots(project, tmp_path / "user", tmp_path / "builtin"))
    catalog.load()
    activated = []
    tool = LoadSkillTool(catalog, activated.append)
    return tool, activated, ToolContext(tmp_path), catalog


async def test_activates_without_returning_body(setup, caplog):
    tool, activated, ctx, _ = setup
    with caplog.at_level(logging.INFO, logger="mycoder.skills"):
        result = await tool.run({"name": "pack"}, ctx)
    assert not result.is_error and "已激活 Skill「pack」" in result.content
    assert "PACK-BODY" not in result.content
    assert "big.txt" in result.content and "checklist.md" in result.content
    assert "sub/t.md" in result.content
    assert [s.name for s in activated] == ["pack"]
    assert "PACK-BODY" not in caplog.text
    single = await tool.run({"name": "single"}, ctx)
    assert "附带文件" not in single.content and activated[-1].name == "single"


async def test_rereads_on_activation(setup):
    tool, activated, ctx, catalog = setup
    write(catalog.get("single").path, "---\nname: single\ndescription: 单文件\n---\nNEW-BODY")
    await tool.run({"name": "single"}, ctx)
    assert activated[-1].body == "NEW-BODY"


async def test_unknown_name(setup, tmp_path):
    tool, activated, ctx, _ = setup
    result = await tool.run({"name": "nope"}, ctx)
    assert result.is_error and "未知 Skill：nope" in result.content
    assert "pack, single" in result.content and activated == []
    empty = Catalog(SkillRoots(tmp_path / "x", tmp_path / "y", tmp_path / "z"))
    empty.load()
    result = await LoadSkillTool(empty, activated.append).run({"name": "a"}, ctx)
    assert "没有可用的 Skill" in result.content


async def test_read_resource(setup):
    tool, activated, ctx, _ = setup
    result = await tool.run({"name": "pack", "file": "checklist.md"}, ctx)
    assert not result.is_error and result.content == "清单内容"
    assert result.summary == "读取附带文件 checklist.md"
    assert (await tool.run({"name": "pack", "file": "sub/t.md"}, ctx)).content == "模板"
    assert activated == []  # reading a file does not activate


@pytest.mark.parametrize(("file", "reason"), [
    ("../../outside.txt", "不在 Skill 目录内"),
    ("missing.md", "附带文件不存在"),
    ("big.txt", "附带文件过大"),
    ("bin.dat", "不是文本"),
])
async def test_resource_errors(setup, file, reason):
    tool, _, ctx, _ = setup
    result = await tool.run({"name": "pack", "file": file}, ctx)
    assert result.is_error and reason in result.content


async def test_absolute_path_and_single_file(setup, tmp_path):
    tool, _, ctx, _ = setup
    result = await tool.run({"name": "pack", "file": str(tmp_path / "outside.txt")}, ctx)
    assert result.is_error and "secret" not in result.content
    result = await tool.run({"name": "single", "file": "x.md"}, ctx)
    assert result.is_error and "单文件型" in result.content


def test_tool_metadata(setup):
    tool = setup[0]
    assert tool.name == LOAD_SKILL and LOAD_SKILL in SYSTEM_TOOLS
    assert tool.read_only and tool.spec().parameters["required"] == ["name"]
    assert tool.key_arg({"name": "pack", "file": "a.md"}) == "pack/a.md"
    assert tool.key_arg({"name": "pack"}) == "pack"
