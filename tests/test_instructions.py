import time
from pathlib import Path

import pytest

from mycoder.instructions import HEADER, MAX_INCLUDE_DEPTH, load_instructions


@pytest.fixture
def dirs(tmp_path: Path):
    root = tmp_path / "proj"
    home = tmp_path / "home" / ".mycoder"
    root.mkdir()
    home.mkdir(parents=True)
    return root, home


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def test_three_layers_in_priority_order(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "ROOT-RULE")
    write(root / ".mycoder" / "MYCODER.md", "DOT-RULE")
    write(home / "MYCODER.md", "USER-RULE")
    text = load_instructions(root, home)
    assert text.startswith(HEADER)
    assert text.index("ROOT-RULE") < text.index("DOT-RULE") < text.index("USER-RULE")


def test_only_project_root(dirs, caplog):
    root, home = dirs
    write(root / "MYCODER.md", "ONLY")
    text = load_instructions(root, home)
    assert text == HEADER + "\n\nONLY"
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


def test_no_files_is_empty(dirs):
    assert load_instructions(*dirs) == ""


def test_empty_file_contributes_nothing(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "   \n")
    assert load_instructions(root, home) == ""


def test_include_replaces_line_relative_to_including_file(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "top\n@include sub/rules.md\nbottom")
    write(root / "sub" / "rules.md", "RULES\n@include more.md")
    write(root / "sub" / "more.md", "MORE")
    text = load_instructions(root, home)
    assert "top\nRULES\nMORE\nbottom" in text
    assert "@include" not in text


def test_nested_chain_and_diamond(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "@include a.md\n@include b.md")
    write(root / "a.md", "A\n@include c.md")
    write(root / "b.md", "B\n@include c.md")
    write(root / "c.md", "C")
    text = load_instructions(root, home)
    assert text.count("C") == 2 and "A" in text and "B" in text
    assert "环路" not in text


def test_depth_limit(dirs):
    root, home = dirs
    # MYCODER.md (depth 0) -> f1 ... -> f6: the sixth include is not expanded.
    write(root / "MYCODER.md", "L0\n@include f1.md")
    for i in range(1, 7):
        write(root / f"f{i}.md", f"L{i}\n@include f{i + 1}.md")
    text = load_instructions(root, home)
    for i in range(MAX_INCLUDE_DEPTH + 1):
        assert f"L{i}" in text
    assert "L6" not in text
    assert "超过最大嵌套深度" in text and "f6.md" in text


def test_cycle(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "@include a.md")
    write(root / "a.md", "A\n@include b.md")
    write(root / "b.md", "B\n@include a.md")
    text = load_instructions(root, home)
    assert "检测到环路" in text
    assert text.count("A") == 1


def test_project_escape_blocked(dirs, tmp_path):
    root, home = dirs
    write(tmp_path / "outside.md", "SECRET-OUTSIDE")
    write(root / ".mycoder" / "MYCODER.md", "@include ../../outside.md")
    text = load_instructions(root, home)
    assert "路径超出允许范围" in text
    assert "SECRET-OUTSIDE" not in text


def test_user_escape_blocked(dirs):
    root, home = dirs
    write(root / "proj-file.md", "PROJECT-ONLY")
    write(home / "MYCODER.md", "@include ../../proj/proj-file.md")
    text = load_instructions(root, home)
    assert "路径超出允许范围" in text
    assert "PROJECT-ONLY" not in text


def test_binary_and_missing(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "x\n@include bin.dat\n@include nope.md\ny")
    write(root / "bin.dat", b"abc\x00def")
    text = load_instructions(root, home)
    assert "二进制文件" in text and "bin.dat" in text
    assert "nope" not in text
    assert "x\n<!--" in text and "-->\ny" in text


def test_binary_top_level_layer_skipped(dirs):
    root, home = dirs
    write(root / "MYCODER.md", b"\x00\x01")
    write(home / "MYCODER.md", "USER")
    assert load_instructions(root, home) == HEADER + "\n\nUSER"


def test_non_utf8_is_degraded(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "@include gbk.md")
    write(root / "gbk.md", "中文".encode("gbk"))
    text = load_instructions(root, home)
    assert "无法读取" in text


def test_quoted_path_and_bom(dirs):
    root, home = dirs
    write(root / "MYCODER.md", '@include "my rules.md"')
    write(root / "my rules.md", "﻿QUOTED")
    assert load_instructions(root, home).endswith("QUOTED")


def test_fast(dirs):
    root, home = dirs
    write(root / "MYCODER.md", "\n".join(f"@include r{i}.md" for i in range(50)))
    for i in range(50):
        write(root / f"r{i}.md", "rule line\n" * 200)
    best = float("inf")
    for _ in range(3):  # the best of three: the first read of fresh files is noisy on Windows
        t0 = time.perf_counter()
        load_instructions(root, home)
        best = min(best, time.perf_counter() - t0)
    assert best < 0.2
