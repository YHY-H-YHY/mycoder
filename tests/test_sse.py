from mycoder.providers.sse import SSEEvent, iter_sse


async def async_lines(*lines):
    for line in lines:
        yield line


async def collect(*lines):
    return [e async for e in iter_sse(async_lines(*lines))]


async def test_single_event():
    assert await collect("data: hello", "") == [SSEEvent(None, "hello")]


async def test_multiple_events():
    events = await collect("data: a", "", "data: b", "")
    assert [e.data for e in events] == ["a", "b"]


async def test_multiline_data():
    assert await collect("data: one", "data: two", "") == [SSEEvent(None, "one\ntwo")]


async def test_comment_skipped():
    events = await collect(": keep-alive", "", "data: x", "")
    assert events == [SSEEvent(None, "x")]


async def test_crlf_line_endings():
    events = await collect("data: x\r\n", "\r\n", "data: y\r", "\r")
    assert [e.data for e in events] == ["x", "y"]


async def test_no_space_after_colon():
    assert await collect("data:x", "") == [SSEEvent(None, "x")]


async def test_event_field():
    events = await collect("event: error", "data: bad", "")
    assert events == [SSEEvent("error", "bad")]


async def test_event_resets_after_dispatch():
    events = await collect("event: error", "data: a", "", "data: b", "")
    assert events[1] == SSEEvent(None, "b")


async def test_trailing_event_without_blank_line():
    assert await collect("data: tail") == [SSEEvent(None, "tail")]


async def test_id_retry_ignored_and_field_without_colon():
    events = await collect("id: 1", "retry: 100", "data", "")
    assert events == [SSEEvent(None, "")]


async def test_blank_lines_without_data_dispatch_nothing():
    assert await collect("", "", ": c", "") == []
