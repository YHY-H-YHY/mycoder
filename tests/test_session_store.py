import json
import statistics
import threading
import time
from pathlib import Path

import pytest

from mycoder.providers.base import ChatMessage, ToolCall
from mycoder.session import (
    ARCHIVE_NAME,
    INTERRUPTED_NOTE,
    SessionWriter,
    decode,
    encode,
    format_duration,
    gap_messages,
    load_session,
    repair,
)

U = ChatMessage("user", "读一下 a.py")
CALL = ChatMessage("assistant", "", tool_calls=(ToolCall("c1", "read_file", '{"path":"a.py"}'),
                                                ToolCall("c2", "glob", '{"pattern":"*"}')),
                   reasoning="想一想")
R1 = ChatMessage("tool", "print(1)", tool_call_id="c1")
R2 = ChatMessage("tool", "a.py", tool_call_id="c2")
A = ChatMessage("assistant", "读完了")


def lines_of(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def writer(tmp_path: Path, model: str = "deepseek-chat", t: float = 1000.0) -> SessionWriter:
    return SessionWriter(tmp_path / "s" / ARCHIVE_NAME, model, clock=lambda: t)


def test_encode_decode_roundtrip():
    lines = encode([U, CALL, R1, R2, A], 7)
    assert [x["role"] for x in lines] == ["user", "assistant", "tool", "assistant"]
    assert lines[1]["tool_calls"][0] == {"id": "c1", "name": "read_file",
                                         "arguments": '{"path":"a.py"}'}
    assert lines[1]["reasoning"] == "想一想"
    assert lines[2]["tool_results"] == [{"tool_call_id": "c1", "content": "print(1)"},
                                        {"tool_call_id": "c2", "content": "a.py"}]
    assert all(x["ts"] == 7 for x in lines)
    assert "tool_calls" not in lines[0] and "reasoning" not in lines[3]
    assert decode(lines) == [U, CALL, R1, R2, A]


def test_decode_skips_markers_and_malformed():
    lines = [{"type": "compact", "ts": 1}, {"role": "user"}, {"role": "x", "content": "y"},
             {"role": "tool", "tool_results": "bad"}, {"role": "user", "content": 3},
             {"role": "assistant", "content": "ok", "tool_calls": [{"id": 1}]}]
    assert decode(lines) == [ChatMessage("user", "")]


def test_lazy_creation_and_model_on_first_line_only(tmp_path):
    w = writer(tmp_path)
    assert not (tmp_path / "s").exists()
    w.append([U, A])
    w.append([U, A])
    w.close()
    lines = lines_of(w.path)
    assert len(lines) == 4
    assert lines[0]["model"] == "deepseek-chat"
    assert all("model" not in x for x in lines[1:])
    for x in lines:
        assert {"role", "content", "ts"} <= set(x)


def test_reopen_existing_file_has_no_second_model(tmp_path):
    w = writer(tmp_path)
    w.append([U, A])
    w.close()
    w2 = writer(tmp_path, model="other")
    w2.append([U, A])
    w2.close()
    lines = lines_of(w.path)
    assert [("model" in x) for x in lines] == [True, False, False, False]


def test_visible_immediately_without_close(tmp_path):
    w = writer(tmp_path)
    w.append([U])
    assert len(lines_of(w.path)) == 1  # read by another handle while still open
    w.append([A])
    assert len(lines_of(w.path)) == 2
    w.close()


def test_compact_marker_then_only_new_history_loaded(tmp_path):
    w = writer(tmp_path)
    w.append([U, A])
    w.compacted([ChatMessage("user", "摘要"), ChatMessage("assistant", "好的")])
    w.append([ChatMessage("user", "继续"), ChatMessage("assistant", "嗯")])
    w.close()
    lines = lines_of(w.path)
    assert lines[2] == {"type": "compact", "ts": 1000}
    loaded = load_session(w.path.parent)
    assert [m.content for m in loaded.messages] == ["摘要", "好的", "继续", "嗯"]
    assert loaded.last_ts == 1000 and not loaded.repaired


def test_bad_line_and_half_line_skipped(tmp_path):
    w = writer(tmp_path)
    w.append([U, CALL, R1, R2, A])
    w.close()
    text = w.path.read_text(encoding="utf-8").splitlines()
    text.insert(2, "{invalid json")
    w.path.write_text("\n".join(text) + '\n{"role":"user","cont', encoding="utf-8")
    loaded = load_session(w.path.parent)
    assert loaded.messages == [U, CALL, R1, R2, A]
    assert loaded.bad_lines == 2


def test_orphaned_tool_calls_are_cut():
    msgs, repaired = repair([U, A, U, CALL])
    assert repaired
    assert msgs == [U, A, U, ChatMessage("assistant", INTERRUPTED_NOTE)]
    assert not msgs[-1].tool_calls


def test_partial_results_are_cut():
    msgs, repaired = repair([U, CALL, R1])
    assert repaired and msgs == [U, ChatMessage("assistant", INTERRUPTED_NOTE)]


def test_stray_tool_result_is_cut():
    msgs, repaired = repair([U, A, R1, U, A])
    assert repaired and msgs == [U, A]


def test_complete_history_untouched():
    msgs = [U, CALL, R1, R2, A]
    assert repair(list(msgs)) == (msgs, False)


def test_concurrent_appends(tmp_path):
    w = writer(tmp_path)

    def work(n: int) -> None:
        for i in range(50):
            w.append([ChatMessage("user", f"t{n}-{i}"), ChatMessage("assistant", "x" * 300)])

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    w.close()
    lines = lines_of(w.path)  # every line parses
    assert len(lines) == 8 * 50 * 2
    users = [x["content"] for x in lines if x["role"] == "user"]
    assert len(set(users)) == 400
    # segments are never interleaved: each user line is followed by its assistant line
    assert all(lines[i]["role"] == "user" and lines[i + 1]["role"] == "assistant"
               for i in range(0, len(lines), 2))


def test_unwritable_directory_is_logged(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    w = SessionWriter(blocker / "s" / ARCHIVE_NAME, "m")
    w.append([U, A])  # must not raise
    w.close()
    assert "session archive write failed" in caplog.text


def test_write_after_close_is_ignored(tmp_path):
    w = writer(tmp_path)
    w.append([U])
    w.close()
    w.close()
    w.append([A])
    assert len(lines_of(w.path)) == 1


def test_append_is_fast(tmp_path):
    w = writer(tmp_path)
    times = []
    for _ in range(30):
        t0 = time.perf_counter()
        w.append([U, A])
        times.append(time.perf_counter() - t0)
    w.close()
    assert statistics.median(times) < 0.01


@pytest.mark.parametrize(("seconds", "text"), [
    (7 * 3600 + 5 * 60, "7 小时 5 分钟"), (3600 * 6, "6 小时"),
    (86400 * 2 + 3600 * 3, "2 天 3 小时"), (86400, "1 天"), (125, "2 分钟"),
])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_gap_messages():
    now = 1_000_000.0
    assert gap_messages(None, now) == []
    assert gap_messages(int(now - 6 * 3600), now) == []
    msgs = gap_messages(int(now - 7 * 3600), now)
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert "暂停 7 小时" in msgs[0].content and msgs[0].content.startswith("[系统提示]")


def test_writer_after_crash_does_not_glue_onto_half_line(tmp_path):
    from mycoder.session import SessionWriter, load_session

    path = tmp_path / "s" / "conversation.jsonl"
    path.parent.mkdir()
    path.write_bytes(b'{"role":"user","content":"a","ts":1}\n'
                     b'{"role":"assistant","content":"b","ts":1}\n{"role":"user","cont')
    with SessionWriter(path, "m") as w:
        w.append([ChatMessage("user", "after crash"), ChatMessage("assistant", "ok")])
    loaded = load_session(path.parent)
    assert [m.content for m in loaded.messages] == ["a", "b", "after crash", "ok"]
    assert loaded.bad_lines == 1
