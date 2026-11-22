import pytest

from mycoder.tools.base import ToolContext
from mycoder.tools.write import WriteFileTool


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)


async def write(ctx, path, content):
    return await WriteFileTool().run({"path": path, "content": content}, ctx)


async def test_new_file_exact_bytes(ctx, tmp_path):
    content = "你好\n世界\r\n第三行"
    r = await write(ctx, "hello.txt", content)
    assert not r.is_error
    assert (tmp_path / "hello.txt").read_bytes() == content.encode("utf-8")
    assert r.summary == f"已写入 3 行（{len(content.encode())} 字节）"


async def test_overwrite(ctx, tmp_path):
    await write(ctx, "a.txt", "first")
    await write(ctx, "a.txt", "second")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "second"


async def test_creates_parent_dirs(ctx, tmp_path):
    r = await write(ctx, "a/b/c/x.txt", "deep")
    assert not r.is_error
    assert (tmp_path / "a" / "b" / "c" / "x.txt").read_text(encoding="utf-8") == "deep"


async def test_directory_target_is_error(ctx, tmp_path):
    (tmp_path / "d").mkdir()
    r = await write(ctx, "d", "x")
    assert r.is_error and "是目录" in r.content


async def test_empty_content(ctx, tmp_path):
    r = await write(ctx, "empty.txt", "")
    assert not r.is_error
    assert (tmp_path / "empty.txt").read_bytes() == b""
