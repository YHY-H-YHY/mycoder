import codecs

import pytest

from mycoder.tools.base import ToolContext
from mycoder.tools.read import ReadFileTool


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)


async def read(ctx, **args):
    return await ReadFileTool().run(args, ctx)


async def test_numbered_lines(ctx, tmp_path):
    (tmp_path / "a.txt").write_text("alpha\nbeta\n中文\n", encoding="utf-8")
    r = await read(ctx, path="a.txt")
    assert not r.is_error
    assert r.content.splitlines() == ["     1\talpha", "     2\tbeta", "     3\t中文"]
    assert r.summary == "读取 3 行"


async def test_offset_and_limit(ctx, tmp_path):
    (tmp_path / "n.txt").write_text("".join(f"line {i}\n" for i in range(1, 31)), encoding="utf-8")
    r = await read(ctx, path="n.txt", offset=10, limit=5)
    lines = r.content.splitlines()
    assert lines[:5] == [f"{i:>6}\tline {i}" for i in range(10, 15)]
    assert "offset=15" in r.content
    assert r.summary == "读取 5 行（已截断）"


async def test_missing_file(ctx):
    r = await read(ctx, path="nothing.md")
    assert r.is_error and "文件不存在：nothing.md" in r.content


async def test_directory(ctx, tmp_path):
    (tmp_path / "d").mkdir()
    r = await read(ctx, path="d")
    assert r.is_error and "是目录" in r.content


async def test_binary(ctx, tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\x89PNG\x00\x01\x02")
    r = await read(ctx, path="b.bin")
    assert r.is_error and "不是 UTF-8 文本文件" in r.content


async def test_non_utf8(ctx, tmp_path):
    (tmp_path / "g.txt").write_bytes("中文".encode("gbk"))
    r = await read(ctx, path="g.txt")
    assert r.is_error and "不是 UTF-8 文本文件" in r.content


async def test_offset_out_of_range(ctx, tmp_path):
    (tmp_path / "a.txt").write_text("x\ny\n", encoding="utf-8")
    r = await read(ctx, path="a.txt", offset=5)
    assert r.is_error and "offset 5 超出文件行数 2" in r.content


async def test_errors_are_distinct(ctx, tmp_path):
    (tmp_path / "d").mkdir()
    (tmp_path / "b.bin").write_bytes(b"\x00")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    texts = [(await read(ctx, path=p, **kw)).content
             for p, kw in [("nope", {}), ("d", {}), ("b.bin", {}), ("a.txt", {"offset": 9})]]
    assert len(set(texts)) == 4


async def test_large_file_truncated(ctx, tmp_path):
    (tmp_path / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 5001)),
                                      encoding="utf-8")
    r = await read(ctx, path="big.txt")
    numbered = [line for line in r.content.splitlines() if "\t" in line]
    assert len(numbered) == 2000
    note = "[已截断：文件共 5000 行，本次显示第 1–2000 行，可指定 offset=2001 继续读取]"
    assert note in r.content
    assert r.summary == "读取 2000 行（已截断）"


async def test_long_line_truncated(ctx, tmp_path):
    (tmp_path / "l.txt").write_text("x" * 10000 + "\nshort\n", encoding="utf-8")
    r = await read(ctx, path="l.txt")
    first = r.content.splitlines()[0]
    assert first.endswith("…[本行已截断]")
    assert len(first) < 2100


async def test_bom_and_crlf(ctx, tmp_path):
    (tmp_path / "w.txt").write_bytes(codecs.BOM_UTF8 + "第一行\r\n第二行\r\n".encode())
    r = await read(ctx, path="w.txt")
    assert r.content.splitlines() == ["     1\t第一行", "     2\t第二行"]


async def test_empty_file(ctx, tmp_path):
    (tmp_path / "e.txt").write_text("", encoding="utf-8")
    r = await read(ctx, path="e.txt")
    assert not r.is_error and r.content == "（空文件）"


async def test_absolute_path(tmp_path):
    (tmp_path / "abs.txt").write_text("hi", encoding="utf-8")
    other = ToolContext(tmp_path / "elsewhere")
    r = await read(other, path=str(tmp_path / "abs.txt"))
    assert "hi" in r.content
