import codecs

import pytest

from mycoder.tools.base import ToolContext
from mycoder.tools.edit import EditFileTool


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)


async def edit(ctx, path, old, new):
    return await EditFileTool().run({"path": path, "old_string": old, "new_string": new}, ctx)


async def test_unique_replace_keeps_rest(ctx, tmp_path):
    f = tmp_path / "README.md"
    f.write_bytes("# 标题\n项目代号是青鸟。\n结尾\n".encode())
    r = await edit(ctx, "README.md", "青鸟", "白鹭")
    assert not r.is_error and r.summary == "已替换 1 处"
    assert f.read_bytes() == "# 标题\n项目代号是白鹭。\n结尾\n".encode()


async def test_error_cases_leave_file_untouched(ctx, tmp_path):
    f = tmp_path / "notes.txt"
    original = b"TODO: fix\nkeep\nTODO: fix\n"
    f.write_bytes(original)
    results = {
        "none": await edit(ctx, "notes.txt", "absent", "x"),
        "many": await edit(ctx, "notes.txt", "TODO: fix", "DONE"),
        "empty": await edit(ctx, "notes.txt", "", "x"),
        "same": await edit(ctx, "notes.txt", "keep", "keep"),
    }
    assert all(r.is_error for r in results.values())
    assert "未找到" in results["none"].content
    assert "2 处" in results["many"].content and "上下文" in results["many"].content
    assert "不能为空" in results["empty"].content
    assert "相同" in results["same"].content
    assert len({r.content for r in results.values()}) == 4
    assert f.read_bytes() == original


async def test_missing_file(ctx):
    r = await edit(ctx, "nope.txt", "a", "b")
    assert r.is_error and "文件不存在" in r.content


async def test_crlf_file_with_lf_old_string(ctx, tmp_path):
    f = tmp_path / "w.py"
    f.write_bytes(b"def f():\r\n    return 1\r\n\r\nprint(f())\r\n")
    r = await edit(ctx, "w.py", "def f():\n    return 1", "def f():\n    return 2")
    assert not r.is_error
    assert f.read_bytes() == b"def f():\r\n    return 2\r\n\r\nprint(f())\r\n"


async def test_bom_preserved(ctx, tmp_path):
    f = tmp_path / "b.txt"
    f.write_bytes(codecs.BOM_UTF8 + b"a=1\n")
    await edit(ctx, "b.txt", "a=1", "a=2")
    assert f.read_bytes() == codecs.BOM_UTF8 + b"a=2\n"


async def test_binary_rejected(ctx, tmp_path):
    (tmp_path / "x.bin").write_bytes(b"ab\x00cd")
    r = await edit(ctx, "x.bin", "ab", "zz")
    assert r.is_error and "不是 UTF-8" in r.content


def test_description_requires_read_first():
    tool = EditFileTool()
    assert "必须先用 read_file 读取" in tool.description
    assert tool.parameters["required"] == ["path", "old_string", "new_string"]
