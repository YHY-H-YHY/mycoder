"""ch14 F17-F19: permission checks relative to the caller's cwd, and Worktree views."""

import os

import pytest
import yaml

from mycoder.permission import Choice, Decision, Mode, PermissionEngine, Source


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("x", encoding="utf-8")
    wt = root / ".mycoder" / "worktrees" / "w"
    (wt / "src").mkdir(parents=True)
    (wt / "src" / "a.py").write_text("y", encoding="utf-8")
    return root


@pytest.fixture
def engine(proj, tmp_path):
    return PermissionEngine.load(proj, home=tmp_path / "home")


def wt_of(e):
    return e.root / ".mycoder" / "worktrees" / "w"


def write(e, path, cwd=None, mode=Mode.DEFAULT):
    return e.check("write_file", {"path": path, "content": "x"}, False, mode, cwd=cwd)


def test_relative_to_cwd(engine):
    # From a sub directory "../../a.py" leaves it, but stays inside the project.
    sub = engine.root / "src"
    assert write(engine, "a.py", cwd=sub, mode=Mode.ACCEPT_EDITS).decision is Decision.ALLOW
    assert write(engine, "../../../x", cwd=sub).source is Source.SANDBOX
    assert write(engine, "../x", cwd=engine.root).source is Source.SANDBOX
    # cwd=None keeps the ch06 behaviour (project root).
    assert write(engine, "src/a.py", mode=Mode.ACCEPT_EDITS).decision is Decision.ALLOW


def test_scoped_sandbox(engine):
    wt = wt_of(engine)
    view = engine.scoped(wt)
    assert view.root == wt.resolve() and engine.root != view.root
    assert write(view, "src/a.py", cwd=wt, mode=Mode.ACCEPT_EDITS).decision is Decision.ALLOW
    main_file = str(engine.root / "src" / "a.py")
    denied = write(view, main_file, cwd=wt)
    assert denied.decision is Decision.DENY and denied.source is Source.SANDBOX
    assert str(wt.resolve()) in denied.reason
    assert write(view, "../../../src/a.py", cwd=wt).source is Source.SANDBOX
    # The main engine is untouched.
    assert write(engine, main_file, mode=Mode.ACCEPT_EDITS).decision is Decision.ALLOW


def test_rules_relative_to_view(proj, tmp_path):
    (proj / ".mycoder" / "settings.yaml").write_text(
        yaml.safe_dump({"permissions": {"allow": ["Write(src/**)"]}}), encoding="utf-8")
    e = PermissionEngine.load(proj, home=tmp_path / "home")
    wt = wt_of(e)
    view = e.scoped(wt)
    hit = write(view, "src/a.py", cwd=wt)
    assert hit.decision is Decision.ALLOW and hit.source is Source.RULE


def test_remember_shared_and_written_to_main(engine):
    wt = wt_of(engine)
    view = engine.scoped(wt)
    assert write(view, "src/new.py", cwd=wt).decision is Decision.ASK
    view.remember("write_file", {"path": "src/new.py"}, Choice.ALLOW_ALWAYS, cwd=wt)
    assert write(view, "src/new.py", cwd=wt).source is Source.RULE
    assert write(engine, "src/new.py").source is Source.RULE  # same rule set
    local = engine.root / ".mycoder" / "settings.local.yaml"
    assert view.local_path == local and "src/new.py" in local.read_text(encoding="utf-8")
    assert not os.path.exists(wt / ".mycoder" / "settings.local.yaml")
