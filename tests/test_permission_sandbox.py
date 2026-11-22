import os
import sys
from pathlib import Path

import pytest

from mycoder.permission.sandbox import Sandbox

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def layout(tmp_path):
    proj = tmp_path / "proj"
    outside = tmp_path / "outside"
    (proj / "src").mkdir(parents=True)
    outside.mkdir()
    (proj / "src" / "a.py").write_text("x", encoding="utf-8")
    (outside / "x.txt").write_text("secret", encoding="utf-8")
    return proj, outside


def inside(sb: Sandbox, raw: str) -> bool:
    return sb.contains(sb.resolve(raw, sb.root))


def test_existing_file_inside(layout):
    proj, _ = layout
    assert inside(Sandbox(proj), "src/a.py")


def test_new_file_under_missing_dirs(layout):
    proj, _ = layout
    sb = Sandbox(proj)
    assert inside(sb, "a/b/c/new.txt")
    assert sb.relative(sb.resolve("a/b/c/new.txt", sb.root)) == "a/b/c/new.txt"


def test_outside_paths(layout):
    proj, outside = layout
    sb = Sandbox(proj)
    assert not inside(sb, "../outside/x.txt")
    assert not inside(sb, str(outside / "x.txt"))
    assert not inside(sb, "src/../../outside/x.txt")


def test_sibling_with_common_prefix(tmp_path, layout):
    proj, _ = layout
    sibling = tmp_path / "proj2"
    sibling.mkdir()
    assert not inside(Sandbox(proj), str(sibling / "f.txt"))


@windows_only
def test_system_file_and_other_drive(layout):
    proj, _ = layout
    sb = Sandbox(proj)
    assert not inside(sb, "C:\\Windows\\win.ini")
    other = "Z:\\x\\y.txt" if not str(proj).upper().startswith("Z:") else "Y:\\x.txt"
    assert not inside(sb, other)
    assert not inside(sb, "\\\\server\\share\\x.txt")


@windows_only
def test_case_insensitive(layout):
    proj, _ = layout
    sb = Sandbox(proj)
    assert inside(sb, str(proj).upper() + "\\SRC\\A.PY")


@windows_only
def test_junction_escape(layout):
    import _winapi

    proj, outside = layout
    _winapi.CreateJunction(str(outside), str(proj / "link"))
    sb = Sandbox(proj)
    assert not inside(sb, "link/x.txt")
    assert not inside(sb, "link/new.txt")


def test_symlink_escape(layout):
    proj, outside = layout
    try:
        os.symlink(outside, proj / "sym", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted")
    assert not inside(Sandbox(proj), "sym/x.txt")


def test_relative(layout):
    proj, _ = layout
    sb = Sandbox(proj)
    assert sb.relative(sb.root) == "."
    assert sb.relative(sb.root / "src" / "a.py") == "src/a.py"


def test_nul_rejected(layout):
    proj, _ = layout
    with pytest.raises(ValueError):
        Sandbox(proj).resolve("a\0b", Path(proj))
