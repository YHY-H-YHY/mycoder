from pathlib import Path

from mycoder.context.recovery import FILE_MAX_CHARS, TRUNCATED, build_recovery


def test_files_and_tools(tmp_path: Path):
    (tmp_path / "src").mkdir()
    a = tmp_path / "src" / "a.py"
    a.write_text("print('a')\n", encoding="utf-8")
    text = build_recovery([a], ["read_file", "bash", "mcp__x__y"], tmp_path)
    assert "### src/a.py" in text
    assert "print('a')" in text
    assert "read_file, bash, mcp__x__y" in text
    assert TRUNCATED not in text


def test_long_file_truncated(tmp_path: Path):
    f = tmp_path / "big.txt"
    f.write_text("y" * (FILE_MAX_CHARS + 100), encoding="utf-8")
    text = build_recovery([f], ["glob"], tmp_path)
    assert TRUNCATED in text
    assert "y" * FILE_MAX_CHARS in text
    assert "y" * (FILE_MAX_CHARS + 1) not in text


def test_missing_and_binary_skipped(tmp_path: Path):
    b = tmp_path / "x.bin"
    b.write_bytes(b"\x00\x01\x02")
    text = build_recovery([tmp_path / "gone.py", b], ["glob"], tmp_path)
    assert "gone.py" not in text and "x.bin" not in text
    assert "最近操作的文件" not in text
    assert "glob" in text


def test_outside_root_shows_full_path(tmp_path: Path):
    other = tmp_path / "other"
    other.mkdir()
    f = other / "o.txt"
    f.write_text("o", encoding="utf-8")
    root = tmp_path / "proj"
    root.mkdir()
    assert str(f) in build_recovery([f], [], root)
