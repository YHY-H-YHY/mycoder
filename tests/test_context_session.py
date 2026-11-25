import re
from datetime import datetime
from pathlib import Path

import pytest

from mycoder.context.session import SessionRuntime, new_session_id, parse_session_time


def test_session_id_format_and_unique():
    ids = {new_session_id() for _ in range(20)}
    assert all(re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", i) for i in ids)
    assert len(ids) >= 19  # 4 random hex digits: same-second collisions are very rare
    assert new_session_id(datetime(2026, 6, 1, 14, 30, 22)).startswith("20260601-143022-")


def test_parse_session_time():
    assert parse_session_time("20260601-143022-a1b2") == datetime(2026, 6, 1, 14, 30, 22)
    sid = new_session_id()
    assert parse_session_time(sid) is not None


@pytest.mark.parametrize("bad", ["1717000000-abc12345", "20261340-000000-abcd",
                                 "20260601-143022-A1B2", "20260601-143022-a1b", "x"])
def test_parse_session_time_rejects(bad):
    assert parse_session_time(bad) is None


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
