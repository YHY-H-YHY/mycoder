import json
from datetime import timedelta

import pytest

from mycoder.providers.base import ChatMessage
from mycoder.session import (
    Session,
    SessionMessage,
    SessionStore,
    _from_dict,
    _to_dict,
    now,
)


def sample(store: SessionStore, provider="deepseek", first="我叫小明") -> Session:
    s = store.new_session(provider)
    s.messages = [
        SessionMessage("user", first),
        SessionMessage("assistant", "你好小明！", thinking_seconds=3.2),
        SessionMessage("user", "继续"),
        SessionMessage("assistant", "半截", interrupted=True),
    ]
    return s


# ---- T15 ----

def test_roundtrip(tmp_path):
    s = sample(SessionStore(tmp_path))
    assert _from_dict(json.loads(json.dumps(_to_dict(s)))) == s


def test_to_chat_messages_has_no_thinking(tmp_path):
    s = sample(SessionStore(tmp_path))
    msgs = s.to_chat_messages()
    assert msgs[0] == ChatMessage("user", "我叫小明")
    assert msgs[1] == ChatMessage("assistant", "你好小明！")
    assert len(msgs) == 4


def test_summary(tmp_path):
    store = SessionStore(tmp_path)
    s = store.new_session("x")
    assert s.summary() == "(空会话)"
    s.messages = [SessionMessage("user", "第一行\n第二行")]
    assert s.summary() == "第一行 第二行"
    s.messages = [SessionMessage("user", "a" * 40)]
    assert s.summary(width=30) == "a" * 30 + "…"


def test_from_dict_rejects_bad_data(tmp_path):
    d = _to_dict(sample(SessionStore(tmp_path)))
    del d["messages"]
    with pytest.raises(ValueError):
        _from_dict(d)
    d = _to_dict(sample(SessionStore(tmp_path)))
    d["version"] = 99
    with pytest.raises(ValueError):
        _from_dict(d)


# ---- T16 ----

def test_store_creates_dir(tmp_path):
    d = tmp_path / "a" / "sessions"
    SessionStore(d)
    assert d.is_dir()


def test_new_session_not_written(tmp_path):
    store = SessionStore(tmp_path)
    store.new_session("x")
    assert list(tmp_path.iterdir()) == []


def test_save_atomic_and_overwrite(tmp_path):
    store = SessionStore(tmp_path)
    s = sample(store)
    store.save(s)
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == [f"{s.id}.json"]
    s.messages.append(SessionMessage("user", "再来"))
    store.save(s)
    assert sorted(p.name for p in tmp_path.iterdir()) == [f"{s.id}.json"]
    text = (tmp_path / f"{s.id}.json").read_text(encoding="utf-8")
    assert "再来" in text  # not escaped as \uXXXX
    assert "我叫小明" in text


# ---- T17 ----

def make_three(store: SessionStore) -> list[Session]:
    base = now()
    out = []
    for i in range(3):
        s = sample(store, first=f"会话{i}")
        s.id = f"s{i}"
        s.updated_at = base + timedelta(minutes=i)
        store.save(s)
        out.append(s)
    return out


def test_list_recent_order_and_limit(tmp_path):
    store = SessionStore(tmp_path)
    make_three(store)
    items, bad = store.list_recent()
    assert [i.session.id for i in items] == ["s2", "s1", "s0"]
    assert bad == []
    items, _ = store.list_recent(limit=2)
    assert len(items) == 2


def test_corrupt_file_skipped(tmp_path):
    store = SessionStore(tmp_path)
    make_three(store)
    (tmp_path / "s1.json").write_text("{broken", encoding="utf-8")
    items, bad = store.list_recent()
    assert [i.session.id for i in items] == ["s2", "s0"]
    assert bad == ["s1.json"]


def test_latest_falls_back(tmp_path):
    store = SessionStore(tmp_path)
    make_three(store)
    (tmp_path / "s2.json").write_text("{broken", encoding="utf-8")
    session, bad = store.latest()
    assert session.id == "s1"
    assert bad == ["s2.json"]


def test_tmp_files_ignored(tmp_path):
    store = SessionStore(tmp_path)
    make_three(store)
    (tmp_path / "s9.json.tmp").write_text("{half", encoding="utf-8")
    items, bad = store.list_recent()
    assert len(items) == 3
    assert bad == []


def test_empty_dir(tmp_path):
    session, bad = SessionStore(tmp_path).latest()
    assert session is None
    assert bad == []
