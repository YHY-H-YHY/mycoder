import asyncio

import pytest

from mycoder.conversation import Conversation
from mycoder.prompts import SYSTEM_PROMPT
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta
from mycoder.providers.errors import RateLimitError
from tests.conftest import HANG, FakeClock, FakeProvider, FakeView, provider_cfg


def make(script=None, thinking=False, clock=None):
    provider = FakeProvider(provider_cfg(thinking=thinking), script=script or [])
    return Conversation(provider, clock=clock or FakeClock()), provider


def test_system_prompt_mentions_mycoder():
    assert "mycoder" in SYSTEM_PROMPT
    assert "Markdown" in SYSTEM_PROMPT


async def test_single_turn():
    conv, provider = make([TextDelta("你"), TextDelta("好")])
    view = FakeView()
    await conv.run_turn("hi", view)
    assert conv.history == [ChatMessage("user", "hi"), ChatMessage("assistant", "你好")]
    assert view.kinds() == ["started", "text", "text", "finished"]
    system, messages, _ = provider.requests[0]
    assert system == SYSTEM_PROMPT
    assert messages == [ChatMessage("user", "hi")]


async def test_second_turn_carries_history():
    conv, provider = make([TextDelta("ok")])
    await conv.run_turn("我叫小明", FakeView())
    await conv.run_turn("我叫什么", FakeView())
    _, messages, _ = provider.requests[1]
    assert messages == [
        ChatMessage("user", "我叫小明"),
        ChatMessage("assistant", "ok"),
        ChatMessage("user", "我叫什么"),
    ]


async def test_thinking_dropped():
    script = [ThinkingDelta("思考甲"), ThinkingDelta("思考乙"), ThinkingDelta("思考丙"),
              TextDelta("答"), TextDelta("案")]
    conv, _ = make(script, thinking=True)
    view = FakeView()
    await conv.run_turn("q", view)
    assert [c[1] for c in view.calls if c[0] == "text"] == ["答", "案"]
    assert conv.history[1].content == "答案"
    assert all("思考" not in str(c) for c in view.calls)


async def test_elapsed_reported():
    clock = FakeClock()
    conv, _ = make([lambda: clock.advance(2.0), TextDelta("x"), lambda: clock.advance(3.0)],
                   clock=clock)
    view = FakeView()
    await conv.run_turn("q", view)
    assert view.calls[-1] == ("finished", 5.0)


async def test_failure_keeps_history_clean():
    clock = FakeClock()
    conv, provider = make([TextDelta("半截"), lambda: clock.advance(1.5),
                           RateLimitError("slow")], clock=clock)
    view = FakeView()
    await conv.run_turn("first", view)
    kind, error, elapsed = view.calls[-1]
    assert kind == "failed"
    assert isinstance(error, RateLimitError)
    assert elapsed == 1.5
    assert conv.history == []
    provider.script = [TextDelta("ok")]
    await conv.run_turn("second", FakeView())
    _, messages, _ = provider.requests[-1]
    assert messages == [ChatMessage("user", "second")]
    assert len(conv.history) == 2


async def test_cancel_propagates_and_keeps_history():
    conv, _ = make([TextDelta("part"), HANG])
    view = FakeView()
    task = asyncio.ensure_future(conv.run_turn("q", view))
    for _ in range(100):
        if "text" in view.kinds():
            break
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert conv.history == []


async def test_thinking_flag_passed_through():
    conv, provider = make([TextDelta("x")], thinking=True)
    await conv.run_turn("q", FakeView())
    assert provider.requests[0][2] is True
    conv, provider = make([TextDelta("x")], thinking=False)
    await conv.run_turn("q", FakeView())
    assert provider.requests[0][2] is False
