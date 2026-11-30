"""ch14 F1/F2: Worktree names."""

import subprocess
import sys

import pytest

from mycoder.worktree import SlugError, flat_slug, validate_slug


@pytest.mark.parametrize("name", ["alice", "team/alice", "v1.0", "a_b", "A-1/b.c/d_e",
                                  "x" * 64])
def test_valid(name):
    validate_slug(name)


@pytest.mark.parametrize(("name", "reason"), [
    ("", "不能为空"),
    ("x" * 65, "过长"),
    ("..", ". 或 .."),
    ("./x", ". 或 .."),
    ("../etc", ". 或 .."),
    ("a/..", ". 或 .."),
    ("a//b", "空的路径段"),
    ("/x", "空的路径段"),
    ("a/", "空的路径段"),
    ("a b", "字母、数字"),
    ("a;b", "字母、数字"),
    ("a\\b", "字母、数字"),
    ("名字", "字母、数字"),
])
def test_invalid(name, reason):
    with pytest.raises(SlugError, match=reason):
        validate_slug(name)
    assert issubclass(SlugError, ValueError)


def test_flat():
    assert flat_slug("team/alice") == "team+alice" and flat_slug("a") == "a"


def test_no_textual():
    code = "import sys, mycoder.worktree; print('textual' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "False"
