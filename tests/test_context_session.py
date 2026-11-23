import re
from pathlib import Path

from mycoder.context.session import SessionRuntime, new_session_id


def test_session_id_format_and_unique():
    a, b = new_session_id(), new_session_id()
    assert re.fullmatch(r"\d+-[0-9a-f]{8}", a)
    assert a != b
    assert new_session_id(1700000000.9).startswith("1700000000-")


def test_session_dir_is_not_created(tmp_path: Path):
    rt = SessionRuntime(tmp_path)
    assert rt.session_dir == tmp_path / ".mycoder" / "sessions" / rt.session_id
    assert rt.tool_results_dir == rt.session_dir / "tool-results"
    assert not (tmp_path / ".mycoder").exists()


def test_two_runtimes_differ(tmp_path: Path):
    assert SessionRuntime(tmp_path).session_id != SessionRuntime(tmp_path).session_id


def test_threshold():
    rt = SessionRuntime(Path("."))
    assert rt.threshold(64000) == 31000
    assert not rt.should_auto_compact(30999, 64000)
    assert rt.should_auto_compact(31000, 64000)


def test_circuit_breaker_and_manual_recovery():
    rt = SessionRuntime(Path("."))
    assert rt.record_auto_failure() is False
    assert rt.record_auto_failure() is False
    assert rt.record_auto_failure() is True  # third failure trips it
    assert rt.auto_disabled
    assert not rt.should_auto_compact(10**9, 64000)
    assert rt.record_auto_failure() is False  # already tripped: reported once
    rt.record_success(manual=False)
    assert rt.auto_disabled  # an automatic success cannot happen while disabled anyway
    rt.record_success(manual=True)
    assert not rt.auto_disabled and rt.auto_failures == 0
    assert rt.should_auto_compact(10**9, 64000)


def test_auto_success_resets_count():
    rt = SessionRuntime(Path("."))
    rt.record_auto_failure()
    rt.record_auto_failure()
    rt.record_success(manual=False)
    assert rt.auto_failures == 0
    assert rt.record_auto_failure() is False


def test_recent_files_order_and_dedupe():
    rt = SessionRuntime(Path("."))
    for name in "abcdefg":
        rt.touch_file(Path(name))
    rt.touch_file(Path("b"))
    assert rt.recent_files() == [Path(p) for p in ("b", "g", "f", "e", "d")]
    assert rt.recent_files(2) == [Path("b"), Path("g")]
