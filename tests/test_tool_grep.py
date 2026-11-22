import os

import pytest

from mycoder.tools.base import ToolContext
from mycoder.tools.grep import GrepTool


@pytest.fixture
def tree(tmp_path):
    files = {
        "src/a.py": "import os\nprint('hello')\n",
        "src/sub/b.py": "# TODO: fix\nprint('hello')\n",
        "README.md": "say hello\n",
        ".git/x.py": "print('hello')\n",
        "node_modules/m.js": "hello\n",
    }
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (tmp_path / "img.bin").write_bytes(b"hello\x00\x01")
    return tmp_path


async def grep(root, **args):
    return await GrepTool().run(args, ToolContext(root))


async def test_hits_format(tree):
    r = await grep(tree, pattern=r"print\(")
    assert r.content.splitlines() == [
        f"{os.path.join('src', 'a.py')}:2:print('hello')",
        f"{os.path.join('src', 'sub', 'b.py')}:2:print('hello')",
    ]
    assert r.summary == "2 处命中"


async def test_glob_filter(tree):
    r = await grep(tree, pattern="hello", glob="*.md")
    assert r.content.splitlines() == ["README.md:1:say hello"]


async def test_skips_dirs_and_binary(tree):
    r = await grep(tree, pattern="hello")
    assert ".git" not in r.content
    assert "node_modules" not in r.content
    assert "img.bin" not in r.content


async def test_no_match_is_not_error(tree):
    r = await grep(tree, pattern="nothing-here")
    assert not r.is_error and r.content == "无匹配"


async def test_invalid_regex(tree):
    r = await grep(tree, pattern="(")
    assert r.is_error and "正则表达式非法" in r.content


async def test_missing_path(tree):
    r = await grep(tree, pattern="x", path="nope")
    assert r.is_error and "路径不存在" in r.content


async def test_single_file_path(tree):
    r = await grep(tree, pattern="TODO", path="src/sub/b.py")
    assert r.content == f"{os.path.join('src', 'sub', 'b.py')}:1:# TODO: fix"


async def test_truncated(tmp_path):
    (tmp_path / "many.txt").write_text("hit\n" * 300, encoding="utf-8")
    r = await grep(tmp_path, pattern="hit")
    assert len([x for x in r.content.splitlines() if x.startswith("many.txt:")]) == 100
    assert "[已截断：命中已达上限 100 条" in r.content
    assert r.summary == "100 处命中（已截断）"


async def test_long_line_shortened(tmp_path):
    (tmp_path / "l.txt").write_text("needle " + "x" * 5000 + "\n", encoding="utf-8")
    r = await grep(tmp_path, pattern="needle")
    assert len(r.content) < 600 and r.content.endswith("…")


async def test_large_file_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr("mycoder.tools.grep.GREP_MAX_FILE_BYTES", 10)
    (tmp_path / "big.txt").write_text("needle " * 10, encoding="utf-8")
    r = await grep(tmp_path, pattern="needle")
    assert r.summary == "无匹配"
    assert "跳过 1 个" in r.content and "big.txt" in r.content
