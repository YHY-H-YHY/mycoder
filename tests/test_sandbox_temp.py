"""ch15 F44: the system temp directories may be opted into the sandbox."""

import tempfile
from pathlib import Path

from mycoder.permission import PermissionEngine
from mycoder.permission.sandbox import Sandbox, temp_roots


def test_temp_roots_include_gettempdir():
    roots = [str(p) for p in temp_roots()]
    assert any(Path(tempfile.gettempdir()).resolve() == Path(r).resolve() for r in roots)


def test_sandbox_extra(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    box = Sandbox(project)
    assert box.allows(project / "a.txt") and not box.allows(other / "a.txt")
    box = Sandbox(project, [other])
    assert box.allows(other / "x" / "y.txt") and box.allows(project / "b")


def test_engine_allow_temp_dirs(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    engine = PermissionEngine.load(project, home=tmp_path / "home")
    temp_file = Path(tempfile.gettempdir()) / "mycoder-ch15-probe.txt"
    assert not engine.sandbox.allows(temp_file)  # opt-in only
    engine.allow_temp_dirs()
    assert engine.sandbox.allows(temp_file)
    view = engine.scoped(project / "wt")
    # (pytest's tmp_path itself lives in the temp directory, so only the scoped root and
    # the temp roots are checked here)
    assert view.sandbox.allows(temp_file) and view.sandbox.allows(project / "wt" / "f")
    assert view.sandbox.root == (project / "wt").resolve()
