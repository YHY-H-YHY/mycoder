import asyncio

import pytest

from mycoder.agent.collector import collect
from mycoder.agent.events import TextChunk
from mycoder.providers.base import (
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
    UsageEvent,
)
from mycoder.providers.errors import StreamInterruptedError


async def stream_of(*items):
    for item in items:
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, asyncio.Event):
            await item.wait()
            continue
        yield item


async def test_reply_fields_and_thinking_not_emitted():
    emitted = []
    call = ToolCall("c1", "glob", '{"pattern": "*"}')
    reply = await collect(stream_of(
        ThinkingDelta("想"), TextDelta("先"), ThinkingDelta("想"), TextDelta("看看"),
        ToolCallsEvent((call,)), UsageEvent(10, 3),
    ), emitted.append)
    assert reply.text == "先看看"
    assert reply.reasoning == "想想"
    assert reply.calls == (call,)
    assert reply.usage == UsageEvent(10, 3)
    assert emitted == [TextChunk("先"), TextChunk("看看")]


async def test_empty_reply():
    reply = await collect(stream_of(), lambda e: None)
    assert (reply.text, reply.reasoning, reply.calls, reply.usage) == ("", None, (), None)


async def test_text_is_forwarded_before_the_stream_ends():
    emitted = []
    gate = asyncio.Event()
    task = asyncio.create_task(
        collect(stream_of(TextDelta("一"), gate, TextDelta("二")), emitted.append))
    for _ in range(5):
        await asyncio.sleep(0)
    assert emitted == [TextChunk("一")]
    assert not task.done()
    gate.set()
    reply = await task
    assert reply.text == "一二"
    assert emitted == [TextChunk("一"), TextChunk("二")]


async def test_errors_propagate_after_partial_text():
    emitted = []
    with pytest.raises(StreamInterruptedError):
        await collect(stream_of(TextDelta("半"), StreamInterruptedError("断了")), emitted.append)
    assert emitted == [TextChunk("半")]
