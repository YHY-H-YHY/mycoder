import json
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path

from mycoder.session import (
    ARCHIVE_NAME,
    clean_expired,
    format_size,
    list_sessions,
    make_title,
    relative_time,
)


def make_session(root: Path, sid: str, first_user: str | None = "你好", model: str = "m1",
                 mtime: float | None = None) -> Path:
    d = root / sid
    d.mkdir(parents=True)
    lines = []
    if first_user is not None:
        lines.append({"role": "user", "content": first_user, "ts": 1, "model": model})
        lines.append({"role": "assistant", "content": "hi", "ts": 2})
    else:
        lines.append({"type": "compact", "ts": 1})
    archive = d / ARCHIVE_NAME
    archive.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n",
                       encoding="utf-8")
    if mtime is not None:
        os.utime(archive, (mtime, mtime))
    return d


def test_list_sessions_filters_and_orders(tmp_path):
    now = time.time()
    make_session(tmp_path, "20261101-100000-aaaa", "第一个", mtime=now - 300)
    make_session(tmp_path, "20261102-100000-bbbb", "第二个", model="m2", mtime=now - 100)
    make_session(tmp_path, "20261103-100000-cccc", "第三个", mtime=now - 200)
    make_session(tmp_path, "1717000000-abc12345", "旧格式")
    make_session(tmp_path, "20261104-100000-dddd", "当前")
    make_session(tmp_path, "20261105-100000-eeee", None)  # no user message
    (tmp_path / "20261106-100000-ffff").mkdir()  # no archive
    infos = list_sessions(tmp_path, exclude="20261104-100000-dddd")
    assert [i.title for i in infos] == ["第二个", "第三个", "第一个"]
    second = infos[0]
    assert second.model == "m2" and second.size > 0
    assert second.directory == tmp_path / "20261102-100000-bbbb"


def test_list_sessions_missing_dir(tmp_path):
    assert list_sessions(tmp_path / "nope") == []


def test_title_from_first_user_line_even_after_bad_lines(tmp_path):
    d = tmp_path / "20261101-100000-aaaa"
    d.mkdir()
    (d / ARCHIVE_NAME).write_text('{bad\n{"role":"user","content":"  多行\\n 标题  ","ts":1}\n',
                                  encoding="utf-8")
    [info] = list_sessions(tmp_path)
    assert info.title == "多行 标题"
    assert info.model == ""


def test_make_title():
    assert make_title("短") == "短"
    long = "字" * 60
    assert make_title(long) == "字" * 49 + "…"
    assert len(make_title(long)) == 50
    assert make_title("a\n\tb   c") == "a b c"


def test_relative_time_and_size():
    assert relative_time(5) == "刚刚"
    assert relative_time(180) == "3 分钟前"
    assert relative_time(3 * 3600 + 10) == "3 小时前"
    assert relative_time(2 * 86400) == "2 天前"
    assert format_size(512) == "512 B"
    assert format_size(1331) == "1.3 KB"
    assert format_size(2 * 1024 * 1024) == "2.0 MB"


def test_list_fifty_sessions_fast(tmp_path):
    for i in range(50):
        d = make_session(tmp_path, f"20261101-10{i:02d}00-{i:04x}", f"会话 {i}")
        with open(d / ARCHIVE_NAME, "a", encoding="utf-8") as f:
            for _ in range(200):
                f.write(json.dumps({"role": "assistant", "content": "x" * 500, "ts": 3}) + "\n")
    # Warm-up: on Windows the first open of a just-written file waits for the antivirus
    # scan (~50 ms per file), which says nothing about the scan itself.
    assert len(list_sessions(tmp_path)) == 50
    t0 = time.perf_counter()
    assert len(list_sessions(tmp_path)) == 50
    assert time.perf_counter() - t0 < 0.5


def test_clean_expired(tmp_path):
    now = datetime(2026, 11, 25, 12, 0, 0)
    old = now - timedelta(days=31)
    recent = now - timedelta(days=1)
    old_id = old.strftime("%Y%m%d-%H%M%S") + "-dead"
    recent_id = recent.strftime("%Y%m%d-%H%M%S") + "-beef"
    current_id = now.strftime("%Y%m%d-%H%M%S") + "-0001"
    for sid in (old_id, recent_id, current_id, "1717000000-abc12345"):
        make_session(tmp_path, sid)
    (tmp_path / old_id / "tool-results").mkdir()
    assert clean_expired(tmp_path, now=now) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [recent_id, current_id, "1717000000-abc12345"])


def test_clean_expired_continues_after_failure(tmp_path, monkeypatch, caplog):
    now = datetime(2026, 11, 25)
    ids = [(now - timedelta(days=40 + i)).strftime("%Y%m%d-%H%M%S") + "-000" + str(i)
           for i in range(3)]
    for sid in ids:
        make_session(tmp_path, sid)
    real = shutil.rmtree

    def flaky(path, *a, **k):
        if Path(path).name == ids[1]:
            raise PermissionError("busy")
        real(path, *a, **k)

    monkeypatch.setattr("mycoder.session.cleanup.shutil.rmtree", flaky)
    assert clean_expired(tmp_path, now=now) == 2
    assert [p.name for p in tmp_path.iterdir()] == [ids[1]]
    assert "could not remove expired session" in caplog.text


def test_clean_expired_missing_dir(tmp_path):
    assert clean_expired(tmp_path / "nope") == 0
