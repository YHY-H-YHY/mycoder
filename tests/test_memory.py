import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from mycoder.memory import (
    INDEX_MAX_BYTES,
    TRUNCATED,
    Level,
    MemoryManager,
    MemoryStore,
    NoteType,
    UpdateAction,
    has_memory_signal,
    parse_actions,
    truncate_index,
)
from mycoder.memory.prompts import MemoryParseError, build_request, render_turns
from mycoder.memory.store import parse_note
from mycoder.providers.base import ChatMessage, TextDelta, ToolCall
from mycoder.providers.errors import ServerError
from tests.conftest import HANG, FakeProvider, provider_cfg

T0 = datetime(2026, 6, 1, 10, 30, tzinfo=timezone(timedelta(hours=8)))
T1 = T0 + timedelta(hours=1)


def create(slug="terse", level=Level.USER, type_=NoteType.USER_PREFERENCE, **kw):
    return UpdateAction("create", level, type_, kw.get("title", "简洁回复"), slug,
                        kw.get("description", "不要尾部摘要"),
                        kw.get("content", "用户偏好简洁回复。"))


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "mem")


def test_create_note(store):
    assert store.apply([create()], T0) == 1
    path = store.directory / "user_preference_terse.md"
    meta, body = parse_note(path.read_text(encoding="utf-8"))
    assert meta == {"type": "user_preference", "title": "简洁回复",
                    "created": "2026-06-01T10:30:00+08:00", "updated": "2026-06-01T10:30:00+08:00"}
    assert body == "用户偏好简洁回复。"
    assert store.load_index() == \
        "- [user_preference] [简洁回复](user_preference_terse.md) — 不要尾部摘要"


def test_create_existing_becomes_update(store):
    store.apply([create()], T0)
    store.apply([create(content="新内容", description="新描述")], T1)
    meta, body = store.read_note("user_preference_terse.md")
    assert body == "新内容" and meta["created"].startswith("2026-06-01T10:30")
    assert meta["updated"].startswith("2026-06-01T11:30")
    assert store.load_index().count("\n") == 0 and "新描述" in store.load_index()


def test_update_note(store):
    store.apply([create(), create(slug="other", title="另一条")], T0)
    action = UpdateAction("update", Level.USER, title="简洁回复（更新）", description="更短",
                          content="回复要非常简洁。", filename="user_preference_terse.md")
    assert store.apply([action], T1) == 1
    meta, body = store.read_note("user_preference_terse.md")
    assert body == "回复要非常简洁。"
    assert meta["created"] == "2026-06-01T10:30:00+08:00"
    assert meta["updated"] == "2026-06-01T11:30:00+08:00"
    lines = store.load_index().splitlines()
    assert lines[0] == ("- [user_preference] [简洁回复（更新）](user_preference_terse.md) — 更短")
    assert len(lines) == 2


def test_update_missing_is_skipped(store):
    action = UpdateAction("update", Level.USER, content="x", filename="user_preference_nope.md")
    assert store.apply([action], T0) == 0
    assert not store.directory.exists() or not any(store.directory.iterdir())


def test_delete_note(store):
    store.apply([create(), create(slug="keep", title="保留")], T0)
    assert store.apply([UpdateAction("delete", Level.USER,
                                     filename="user_preference_terse.md")], T1) == 1
    assert not (store.directory / "user_preference_terse.md").exists()
    assert store.load_index().splitlines() == [
        "- [user_preference] [保留](user_preference_keep.md) — 不要尾部摘要"]


@pytest.mark.parametrize("action", [
    UpdateAction("update", Level.USER, content="x", filename="../evil.md"),
    UpdateAction("delete", Level.USER, filename="../../MEMORY.md"),
    UpdateAction("create", Level.USER, NoteType.USER_PREFERENCE, "t", "../x", "", "c"),
    UpdateAction("create", Level.USER, NoteType.USER_PREFERENCE, "t", "Bad Slug", "", "c"),
    UpdateAction("create", Level.USER, None, "t", "ok", "", "c"),
    UpdateAction("rename", Level.USER, filename="user_preference_a.md"),
])
def test_invalid_actions_skipped(store, tmp_path, action):
    assert store.apply([action], T0) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) in ([], ["mem"])
    assert not (tmp_path / "evil.md").exists() and not (tmp_path / "x.md").exists()


def test_parse_actions_variants():
    reply = """好的，以下是操作：
```json
[{"action":"create","level":"project","type":"project_knowledge","title":"电商","slug":"shop",
  "description":"在写电商系统","content":"用户在写一个电商系统。"},
 {"action":"delete","level":"user","filename":"user_preference_old.md"},
 {"action":"create","level":"moon","type":"project_knowledge","title":"x","slug":"x","content":"y"},
 {"action":"update","level":"user","filename":"../x.md","content":"y"}]
```"""
    actions = parse_actions(reply)
    assert [(a.action, a.level) for a in actions] == [("create", Level.PROJECT),
                                                      ("delete", Level.USER)]
    assert actions[0].type is NoteType.PROJECT_KNOWLEDGE and actions[0].slug == "shop"
    assert parse_actions("[]") == []
    assert parse_actions('前言 [] 后记') == []
    for bad in ("没有需要记的", '{"action":"create"}', "[1, 2"):
        with pytest.raises(MemoryParseError):
            parse_actions(bad)


def test_has_memory_signal():
    for text in ("请记住我用 Python", "别忘了", "Remember this", "memo: x", "更新你的记忆"):
        assert has_memory_signal(text)
    assert not has_memory_signal("你好")


def test_render_turns_cuts_tool_results():
    msgs = [ChatMessage("user", "读文件"),
            ChatMessage("assistant", "", tool_calls=(ToolCall("c", "read_file", "{}"),)),
            ChatMessage("tool", "x" * 2000, tool_call_id="c"), ChatMessage("assistant", "好")]
    text = render_turns(msgs)
    assert "[用户]\n读文件" in text and "[助手调用工具 read_file]" in text
    assert "x" * 500 in text and "x" * 501 not in text and "已截断" in text


def test_render_index_order_and_empty(tmp_path):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    assert mgr.render_index() == ""
    mgr.stores[Level.USER].apply([create()], T0)
    mgr.stores[Level.PROJECT].apply([create(slug="shop", level=Level.PROJECT,
                                            type_=NoteType.PROJECT_KNOWLEDGE, title="电商")], T0)
    text = mgr.render_index()
    assert text.startswith("# 长期记忆")
    assert text.index("## 项目记忆") < text.index("电商") < text.index("## 用户记忆") \
        < text.index("简洁回复")
    assert str(tmp_path / "p") in text and "read_file" in text


def test_truncate_index():
    big = "\n".join(f"- [user_preference] [条目 {i}](user_preference_n{i}.md) — {'描述' * 30}"
                    for i in range(400))
    out = truncate_index(big)
    assert len(out.encode("utf-8")) <= INDEX_MAX_BYTES
    assert out.endswith(TRUNCATED)
    assert len(out.splitlines()) <= 200
    small = "a\nb"
    assert truncate_index(small) == small
    many = "\n".join("x" for _ in range(300))
    assert len(truncate_index(many).splitlines()) == 200


def test_render_index_truncated(tmp_path):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    (tmp_path / "u").mkdir()
    (tmp_path / "u" / "MEMORY.md").write_text("- " + "很长" * 20000 + "\n- 下一行",
                                              encoding="utf-8")
    text = mgr.render_index()
    assert text.endswith(TRUNCATED) and len(text.encode("utf-8")) <= INDEX_MAX_BYTES


def provider(script):
    return FakeProvider(provider_cfg(), script=script)


async def test_update_creates_note_without_tools(tmp_path):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    mgr.stores[Level.USER].apply([create()], T0)
    reply = ('[{"action":"create","level":"project","type":"project_knowledge","title":"电商系统",'
             '"slug":"shop","description":"用户在写电商系统","content":"用户正在写一个电商系统。"}]')
    p = provider([TextDelta(reply[:20]), TextDelta(reply[20:])])
    msgs = [ChatMessage("user", "记住：我在写一个电商系统"), ChatMessage("assistant", "好的")]
    assert await mgr.update(p, msgs) is True
    assert (tmp_path / "p" / "project_knowledge_shop.md").is_file()
    assert "电商系统" in mgr.stores[Level.PROJECT].load_index()
    system, sent, thinking = p.requests[0]
    assert p.tool_names[0] == [] and thinking is False
    assert "记忆整理助手" in system.stable
    assert "简洁回复" in sent[0].content and "我在写一个电商系统" in sent[0].content


async def test_update_nothing_to_do(tmp_path):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    assert await mgr.update(provider([TextDelta("[]")]), [ChatMessage("user", "hi")]) is False
    assert await mgr.update(provider([]), []) is False


@pytest.mark.parametrize("script", [[ServerError("boom")], [TextDelta("我觉得不需要")]])
async def test_update_failures_are_silent(tmp_path, caplog, script):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    msgs = [ChatMessage("user", "机密正文 记住它")]
    assert await mgr.update(provider(script), msgs) is False
    assert "memory update failed" in caplog.text
    assert "机密正文" not in caplog.text


async def test_updates_run_one_at_a_time(tmp_path):
    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    slow = provider([HANG])
    first = asyncio.create_task(mgr.update(slow, [ChatMessage("user", "a")]))
    await asyncio.sleep(0.05)
    fast = provider([TextDelta("[]")])
    second = asyncio.create_task(mgr.update(fast, [ChatMessage("user", "b")]))
    await asyncio.sleep(0.05)
    assert fast.requests == []  # queued behind the first update
    first.cancel()
    assert await second is False
    assert len(fast.requests) == 1


def test_build_request_marks_empty_indexes():
    text = build_request({}, [ChatMessage("user", "hi")])
    assert text.count("（空）") == 2 and "[用户]\nhi" in text


def test_note_file_has_frontmatter(tmp_path):
    store = MemoryStore(tmp_path)
    store.apply([create()], T0)
    text = (tmp_path / "user_preference_terse.md").read_text(encoding="utf-8")
    assert text.startswith("---\ntype: user_preference\ntitle: 简洁回复\n")
    assert "\n---\n用户偏好简洁回复。\n" in text


def test_hand_edited_unquoted_created_is_kept(tmp_path):
    store = MemoryStore(tmp_path)
    (tmp_path / "user_preference_x.md").write_text(
        "---\ntype: user_preference\ntitle: X\ncreated: 2026-01-01T00:00:00+08:00\n---\nold\n",
        encoding="utf-8")
    store.apply([UpdateAction("update", Level.USER, content="new",
                              filename="user_preference_x.md")], T1)
    meta, _ = store.read_note("user_preference_x.md")
    assert meta["created"].startswith("2026-01-01T00:00:00")
    assert Path(tmp_path / "MEMORY.md").read_text(encoding="utf-8").startswith(
        "- [user_preference] [X](user_preference_x.md) — new")


def test_note_files_and_entry_count(tmp_path):
    from datetime import datetime as _dt

    mgr = MemoryManager(tmp_path / "p", tmp_path / "u")
    assert mgr.note_files() == {Level.PROJECT: [], Level.USER: []}
    assert mgr.entry_count() == 0
    mgr.stores[Level.USER].apply([create()], _dt.now().astimezone())
    mgr.stores[Level.PROJECT].apply([create("api", Level.PROJECT, NoteType.PROJECT_KNOWLEDGE)],
                                    _dt.now().astimezone())
    files = mgr.note_files()
    assert files[Level.USER] == ["MEMORY.md", "user_preference_terse.md"]
    assert files[Level.PROJECT] == ["MEMORY.md", "project_knowledge_api.md"]
    assert mgr.entry_count() == 2
