import os

import pytest

from mycoder.tools.base import ToolContext
from mycoder.tools.glob import GlobTool
from mycoder.tools.text import glob_to_regex


@pytest.fixture
def tree(tmp_path):
    for rel in ["src/a.py", "src/sub/b.py", "README.md", "docs/x.md",
                ".git/x.py", ".venv/lib/c.py", "node_modules/m/d.py", "src/__pycache__/a.pyc"]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("print('hello')\n", encoding="utf-8")
    return tmp_path


async def glob(root, **args):
    return await GlobTool().run(args, ToolContext(root))


def lines(result):
    return result.content.splitlines()


async def test_recursive_py(tree):
    r = await glob(tree, pattern="**/*.py")
    assert lines(r) == [os.path.join("src", "a.py"), os.path.join("src", "sub", "b.py")]
    assert r.summary == "找到 2 个文件"


async def test_skip_dirs_never_match(tree):
    r = await glob(tree, pattern="**/*")
    text = r.content
    for skipped in (".git", ".venv", "node_modules", "__pycache__"):
        assert skipped not in text


async def test_top_level_only_without_slash(tree):
    assert lines(await glob(tree, pattern="*.md")) == ["README.md"]


async def test_path_argument(tree):
    r = await glob(tree, pattern="*.py", path="src")
    assert lines(r) == [os.path.join("src", "a.py")]


async def test_no_match_is_not_error(tree):
    r = await glob(tree, pattern="**/*.rs")
    assert not r.is_error
    assert r.content == "无匹配" and r.summary == "无匹配"


async def test_missing_root(tree):
    r = await glob(tree, pattern="*", path="nope")
    assert r.is_error and "起始目录不存在" in r.content


async def test_truncated(tmp_path):
    for i in range(150):
        (tmp_path / f"f{i:03}.txt").write_text("x", encoding="utf-8")
    r = await glob(tmp_path, pattern="*.txt")
    assert len([x for x in lines(r) if x.endswith(".txt")]) == 100
    assert "[已截断：共 150 个，只显示前 100 个" in r.content
    assert r.summary == "找到 150 个文件（已截断）"


def test_glob_to_regex():
    rx = glob_to_regex("src/**/test_*.py")
    assert rx.match("src/test_a.py")
    assert rx.match("src/x/y/test_b.py")
    assert not rx.match("lib/test_a.py")
    assert not rx.match("src/test_a.pyc")
    assert glob_to_regex("*.md").match("a.md")
    assert not glob_to_regex("*.md").match("d/a.md")
    assert glob_to_regex("f?.[ch]").match("f1.c")
