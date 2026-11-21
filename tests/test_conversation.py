import asyncio
import json

import pytest

from mycoder.conversation import Conversation
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta
from mycoder.providers.errors import RateLimitError
from mycoder.session import SessionStore
from tests.conftest import HANG, FakeClock, FakeProvider, FakeView, provider_cfg


def make(tmp_path, script=None, thinking=False, clock=None):
    store = SessionStore(tmp_path)
    provider = FakeProvider(provider_cfg(thinking=thinking), script=script or [])
    conv = Conversation(store.new_session("fake"), provider, store,
                        clock=clock or FakeClock())
    return conv, provider, store


def saved(store, conv):
    return json.loads(store.path_for(conv.session).read_text(encoding="utf-8"))


async def wait_for(pred):
    for _ in range(1000):
        if pred():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


# ---- T18 ----

async def test_single_turn(tmp_path):
    conv, _, store = make(tmp_path, [TextDelta("你"), TextDelta("好")])
    view = FakeView()
    await conv.run_turn("hi", view)
    assert [(m.role, m.content) for m in conv.session.messages] == [
        ("user", "hi"), ("assistant", "你好")]
    assert view.kinds() == ["start", "text", "text", "finish"]
    assert view.calls[-1] == ("finish", False)
    assert saved(store, conv)["messages"][1]["content"] == "你好"


async def test_multi_turn_sends_history(tmp_path):
    conv, provider, _ = make(tmp_path, [TextDelta("ok")])
    await conv.run_turn("我叫小明", FakeView())
    await conv.run_turn("我叫什么", FakeView())
    msgs, _ = provider.requests[1]
    assert msgs == [
        ChatMessage("user", "我叫小明"),
        ChatMessage("assistant", "ok"),
        ChatMessage("user", "我叫什么"),
    ]


# ---- T19 ----

async def test_thinking_timing(tmp_path):
    clock = FakeClock()
    script = [ThinkingDelta("思考甲"), ThinkingDelta("思考乙"), lambda: clock.advance(3.0),
              TextDelta("answer")]
    conv, provider, store = make(tmp_path, script, thinking=True, clock=clock)
    view = FakeView()
    await conv.run_turn("q", view)
    assert ("thinking_done", 3.0) in view.calls
    assert view.kinds().index("thinking_done") < view.kinds().index("text")
    assert conv.session.messages[1].thinking_seconds == 3.0
    assert provider.requests[0][1] is True
    data = saved(store, conv)
    assert data["messages"][1]["thinking_seconds"] == 3.0
    text = store.path_for(conv.session).read_text(encoding="utf-8")
    assert "思考甲" not in text and "思考乙" not in text


async def test_thinking_timing_without_thinking_content(tmp_path):
    clock = FakeClock()
    conv, _, _ = make(tmp_path, [lambda: clock.advance(5.0), TextDelta("x")],
                      thinking=True, clock=clock)
    view = FakeView()
    await conv.run_turn("q", view)
    assert ("thinking_done", 5.0) in view.calls


async def test_thinking_off(tmp_path):
    conv, provider, _ = make(tmp_path, [TextDelta("x")], thinking=False)
    view = FakeView()
    await conv.run_turn("q", view)
    assert "thinking_done" not in view.kinds()
    assert conv.session.messages[1].thinking_seconds is None
    assert provider.requests[0][1] is False


async def test_thinking_without_any_text(tmp_path):
    clock = FakeClock()
    conv, _, _ = make(tmp_path, [ThinkingDelta("t"), lambda: clock.advance(2.0)],
                      thinking=True, clock=clock)
    view = FakeView()
    await conv.run_turn("q", view)
    assert "thinking_done" not in view.kinds()
    assert conv.session.messages[1].thinking_seconds == 2.0


# ---- T20 ----

async def test_cancel_after_text_keeps_partial(tmp_path):
    conv, _, store = make(tmp_path, [TextDelta("part1 "), TextDelta("part2"), HANG])
    view = FakeView()
    task = asyncio.ensure_future(conv.run_turn("q", view))
    await wait_for(lambda: view.kinds().count("text") == 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    last = conv.session.messages[-1]
    assert last.content == "part1 part2"
    assert last.interrupted is True
    assert view.calls[-1] == ("finish", True)
    assert saved(store, conv)["messages"][-1]["interrupted"] is True


async def test_cancel_during_thinking_discards_turn(tmp_path):
    conv, _, store = make(tmp_path, [ThinkingDelta("hmm"), HANG], thinking=True)
    view = FakeView()
    task = asyncio.ensure_future(conv.run_turn("q", view))
    await wait_for(lambda: "thinking" in view.kinds())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conv.session.messages == []
    assert not store.path_for(conv.session).exists()


async def test_provider_error_not_recorded(tmp_path):
    conv, provider, _ = make(tmp_path, [TextDelta("half"), RateLimitError("slow")])
    view = FakeView()
    await conv.run_turn("first", view)
    assert view.kinds()[-1] == "fail"
    assert isinstance(view.calls[-1][1], RateLimitError)
    assert conv.session.messages == []
    provider.script = [TextDelta("ok")]
    await conv.run_turn("second", FakeView())
    msgs, _ = provider.requests[-1]
    assert msgs == [ChatMessage("user", "second")]
    assert len(conv.session.messages) == 2


async def test_save_failure_is_reported_not_raised(tmp_path):
    conv, _, store = make(tmp_path, [TextDelta("x")])

    def boom(_session):
        raise OSError("disk full")

    store.save = boom
    await conv.run_turn("q", FakeView())
    assert conv.last_save_error == "disk full"
    assert len(conv.session.messages) == 2


# ---- T21 ----

async def test_switch_provider_keeps_history(tmp_path):
    conv, _, _ = make(tmp_path, [TextDelta("a")])
    await conv.run_turn("我叫小明", FakeView())
    other = FakeProvider(provider_cfg("other", thinking=True), script=[TextDelta("b")])
    conv.switch_provider(other)
    assert conv.thinking is True
    await conv.run_turn("我叫什么", FakeView())
    msgs, thinking = other.requests[0]
    assert msgs[0] == ChatMessage("user", "我叫小明")
    assert thinking is True
    assert conv.session.provider == "other"


async def test_set_thinking(tmp_path):
    conv, provider, _ = make(tmp_path, [TextDelta("a")], thinking=True)
    conv.set_thinking(False)
    await conv.run_turn("q", FakeView())
    assert provider.requests[0][1] is False


async def test_reset(tmp_path):
    conv, _, store = make(tmp_path, [TextDelta("a")])
    await conv.run_turn("q", FakeView())
    old_id = conv.session.id
    old_path = store.path_for(conv.session)
    conv.reset()
    assert conv.session.id != old_id
    assert conv.session.messages == []
    assert old_path.exists()
    await conv.run_turn("q2", FakeView())
    assert len(list(tmp_path.glob("*.json"))) == 2
