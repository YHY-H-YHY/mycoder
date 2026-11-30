"""ch15 F26/F27: mailbox files and the cross-process lock."""

import asyncio
import json
import os
import subprocess
import sys
import time

import pytest

from mycoder.team import LockTimeout, Mailbox, Message, MessageType, file_lock


async def test_write_read_take(tmp_path):
    box = Mailbox(tmp_path / "mailbox")
    assert await box.read("a1") == [] and not box.has_unread("a1")
    await box.write("a1", Message("lead", "第一行\n第二行"))
    await box.write("a1", Message("bob", "x", type=MessageType.SHUTDOWN_REQUEST,
                                  request_id="req-1"))
    assert box.has_unread("a1")
    raw = json.loads(box.path("a1").read_text("utf-8"))
    assert raw[0] == {"from": "lead", "text": "第一行\n第二行", "timestamp": raw[0]["timestamp"],
                      "read": False, "summary": "第一行"}
    assert raw[1]["type"] == "shutdown_request" and raw[1]["requestId"] == "req-1"
    assert raw[1]["approve"] is None
    taken = await box.take_unread("a1")
    assert [m.from_ for m in taken] == ["lead", "bob"] and not any(m.read for m in taken)
    assert taken[1].type is MessageType.SHUTDOWN_REQUEST
    assert not box.has_unread("a1")
    assert await box.take_unread("a1") == []
    assert all(m.read for m in await box.read("a1"))  # kept, marked read


async def test_read_unread_and_mark(tmp_path):
    box = Mailbox(tmp_path)
    for i in range(3):
        await box.write("x", Message("lead", f"m{i}"))
    idx, msgs = await box.read_unread("x")
    assert idx == [0, 1, 2] and [m.text for m in msgs] == ["m0", "m1", "m2"]
    await box.mark_read("x", [0, 2, 99])
    idx, msgs = await box.read_unread("x")
    assert idx == [1] and msgs[0].text == "m1"


def test_summary_is_capped():
    assert Message("a", "x" * 200).summary == "x" * 80 + "…"
    assert Message("a", "  ").summary == ""


async def test_corrupt_file_moved_aside(tmp_path):
    box = Mailbox(tmp_path)
    box.path("a").write_text("not json", encoding="utf-8")
    assert not box.has_unread("a")
    await box.write("a", Message("lead", "hi"))
    assert (tmp_path / "a.json.bad").read_text("utf-8") == "not json"
    assert [m.text for m in await box.read("a")] == ["hi"]


async def test_concurrent_writes_keep_everything(tmp_path):
    box = Mailbox(tmp_path)
    await asyncio.gather(*(box.write("a", Message(f"s{i}", str(i))) for i in range(30)))
    assert sorted(int(m.text) for m in await box.read("a")) == list(range(30))
    assert not list(tmp_path.glob("*.lock"))


WRITER = """
import asyncio, sys
from pathlib import Path
from mycoder.team import Mailbox, Message
async def main():
    box = Mailbox(Path(sys.argv[1]))
    for i in range(15):
        await box.write("a", Message(sys.argv[2], str(i)))
asyncio.run(main())
"""


def test_two_processes(tmp_path):
    """N3: two processes writing the same mailbox lose nothing."""
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(tmp_path), who])
             for who in ("p1", "p2")]
    assert [p.wait(60) for p in procs] == [0, 0]
    msgs = json.loads((tmp_path / "a.json").read_text("utf-8"))
    assert len(msgs) == 30
    assert sorted(m["from"] for m in msgs) == ["p1"] * 15 + ["p2"] * 15


async def test_held_lock_fails_write_and_keeps_old_mail(tmp_path, monkeypatch):
    box = Mailbox(tmp_path)
    await box.write("a", Message("lead", "old"))
    (tmp_path / "a.lock").write_text("999")  # held by someone else, fresh
    monkeypatch.setattr("mycoder.team.filelock.LOCK_BACKOFF", (0.001, 0.002))
    with pytest.raises(LockTimeout):
        await box.write("a", Message("lead", "new"))
    (tmp_path / "a.lock").unlink()
    assert [m.text for m in await box.read("a")] == ["old"]


async def test_lock_timeout_and_stale(tmp_path):
    lock = tmp_path / "x.lock"
    lock.write_text("123")
    with pytest.raises(LockTimeout):
        async with file_lock(lock, retries=3, backoff=(0.001, 0.002)):
            pass
    assert lock.exists()  # a live lock is not ours to remove
    old = time.time() - 60
    os.utime(lock, (old, old))
    async with file_lock(lock, retries=3, backoff=(0.001, 0.002)):
        assert lock.read_text() == str(os.getpid())
    assert not lock.exists()
