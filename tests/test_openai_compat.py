import json

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers.base import (
    ChatMessage,
    SystemPrompt,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
    ToolSpec,
    UsageEvent,
)
from mycoder.providers.deepseek import DeepSeekProvider
from mycoder.providers.errors import (
    AuthError,
    BadRequestError,
    ContextTooLongError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    StreamInterruptedError,
)
from mycoder.providers.openai import OpenAIProvider
from mycoder.providers.openai_compat import OpenAICompatProvider
from tests.conftest import load_sse, make_client, sse_response

SECRET = "sk-secret-1234567890"
CFG = ProviderConfig("t", "test", "test-model", SECRET, "https://api.example.test/v1")
MSGS = [ChatMessage("user", "你好")]
SYSTEM_TEXT = "你是测试助手"
SYSTEM = SystemPrompt(SYSTEM_TEXT)


class _TestProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://default.example.test/v9"

    def thinking_params(self):
        return {"x_think": True}


async def collect(provider, thinking=False, system=SYSTEM, msgs=MSGS, tools=(), reminder=""):
    return [e async for e in provider.stream_chat(system, msgs, thinking=thinking, tools=tools,
                                                  reminder=reminder)]


async def run(handler, thinking=False, cfg=CFG, system=SYSTEM, msgs=MSGS, tools=(),
              provider_cls=None, reminder=""):
    async with make_client(handler) as client:
        provider = (provider_cls or _TestProvider)(cfg, client)
        return await collect(provider, thinking, system, msgs, tools, reminder)


TOOLS = [
    ToolSpec("read_file", "读文件", {"type": "object", "properties": {"path": {"type": "string"}},
                                    "required": ["path"]}),
    ToolSpec("glob", "找文件", {"type": "object", "properties": {}, "required": []}),
]


def capture(fixture="openai_text"):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return sse_response(load_sse(fixture))

    return seen, handler


# ---- request building ----

async def test_request_without_thinking():
    seen, handler = capture()
    await run(handler, thinking=False)
    req = seen[0]
    body = json.loads(req.content)
    assert "x_think" not in body
    assert body["stream"] is True
    assert body["model"] == "test-model"
    assert body["messages"] == [
        {"role": "system", "content": SYSTEM_TEXT},
        {"role": "user", "content": "你好"},
    ]
    assert req.method == "POST"
    assert str(req.url) == "https://api.example.test/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    assert req.headers["accept"] == "text/event-stream"


async def test_empty_system_is_omitted():
    seen, handler = capture()
    await run(handler, system=SystemPrompt(""))
    assert json.loads(seen[0].content)["messages"] == [{"role": "user", "content": "你好"}]


async def test_request_with_thinking():
    seen, handler = capture()
    await run(handler, thinking=True)
    assert json.loads(seen[0].content)["x_think"] is True


async def test_default_base_url_used_when_not_configured():
    cfg = ProviderConfig("t", "test", "m", SECRET)
    seen, handler = capture()
    await run(handler, cfg=cfg)
    assert str(seen[0].url) == "https://default.example.test/v9/chat/completions"


async def test_no_double_slash():
    cfg = ProviderConfig("t", "test", "m", SECRET, "https://api.example.test/")
    seen, handler = capture()
    await run(handler, cfg=cfg)
    assert str(seen[0].url) == "https://api.example.test/chat/completions"


# ---- tools and message wire format (ch03) ----

async def test_tools_are_sent_in_order():
    seen, handler = capture()
    await run(handler, tools=TOOLS)
    assert json.loads(seen[0].content)["tools"] == [
        {"type": "function", "function": {"name": "read_file", "description": "读文件",
                                           "parameters": TOOLS[0].parameters}},
        {"type": "function", "function": {"name": "glob", "description": "找文件",
                                           "parameters": TOOLS[1].parameters}},
    ]


async def test_no_tools_key_without_tools():
    seen, handler = capture()
    await run(handler)
    assert "tools" not in json.loads(seen[0].content)


async def test_tool_history_wire_format():
    calls = (ToolCall("c1", "read_file", '{"path": "a"}'), ToolCall("c2", "glob", ""))
    msgs = [
        ChatMessage("user", "看看"),
        ChatMessage("assistant", "好的", tool_calls=calls, reasoning="想一想"),
        ChatMessage("tool", "内容A", tool_call_id="c1"),
        ChatMessage("tool", "无匹配", tool_call_id="c2"),
        ChatMessage("assistant", "总结", reasoning="再想"),
        ChatMessage("user", "继续"),
    ]
    seen, handler = capture()
    await run(handler, msgs=msgs, tools=TOOLS)
    wire = json.loads(seen[0].content)["messages"]
    assert wire[1] == {"role": "user", "content": "看看"}
    assert wire[2] == {
        "role": "assistant",
        "content": "好的",
        "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "read_file", "arguments": '{"path": "a"}'}},
            {"id": "c2", "type": "function", "function": {"name": "glob", "arguments": "{}"}},
        ],
        "reasoning_content": "想一想",
    }
    assert wire[3] == {"role": "tool", "tool_call_id": "c1", "content": "内容A"}
    assert wire[4] == {"role": "tool", "tool_call_id": "c2", "content": "无匹配"}
    assert wire[5] == {"role": "assistant", "content": "总结", "reasoning_content": "再想"}
    assert wire[6] == {"role": "user", "content": "继续"}


async def test_assistant_with_only_tool_calls_has_null_content():
    msgs = [ChatMessage("user", "q"),
            ChatMessage("assistant", "", tool_calls=(ToolCall("c", "glob", "{}"),)),
            ChatMessage("tool", "r", tool_call_id="c")]
    seen, handler = capture()
    await run(handler, msgs=msgs)
    wire = json.loads(seen[0].content)["messages"]
    assert wire[2]["content"] is None
    assert "reasoning_content" not in wire[2]


async def test_plain_assistant_without_reasoning_is_unchanged():
    msgs = [ChatMessage("user", "q"), ChatMessage("assistant", "a"), ChatMessage("user", "q2")]
    seen, handler = capture()
    await run(handler, msgs=msgs)
    assert json.loads(seen[0].content)["messages"][2] == {"role": "assistant", "content": "a"}


async def test_both_protocols_send_identical_tools():
    bodies = []
    for cls in (DeepSeekProvider, OpenAIProvider):
        seen, handler = capture()
        await run(handler, tools=TOOLS, provider_cls=cls)
        bodies.append(json.loads(seen[0].content)["tools"])
    assert bodies[0] == bodies[1]
    assert len(bodies[0]) == 2


async def test_both_protocols_send_the_six_default_tools():
    from mycoder.tools import default_registry

    specs = default_registry().specs()
    for cls in (DeepSeekProvider, OpenAIProvider):
        seen, handler = capture()
        await run(handler, tools=specs, provider_cls=cls)
        tools = json.loads(seen[0].content)["tools"]
        assert [t["function"]["name"] for t in tools] == [
            "read_file", "write_file", "edit_file", "bash", "glob", "grep"]
        for t in tools:
            assert t["type"] == "function"
            assert t["function"]["description"]
            assert t["function"]["parameters"]["type"] == "object"


# ---- stream parsing ----

async def test_deepseek_thinking_stream():
    _, handler = capture("deepseek_thinking")
    events = await run(handler, thinking=True)
    assert events == [
        ThinkingDelta("用户问"),
        ThinkingDelta("9.11 和 9.9，"),
        ThinkingDelta("比较小数部分。"),
        TextDelta("9.9 "),
        TextDelta("更"),
        TextDelta("大。"),
    ]


async def test_openai_text_stream():
    _, handler = capture("openai_text")
    events = await run(handler)
    assert events == [TextDelta("Hello"), TextDelta(", "), TextDelta("小明"), TextDelta("!")]


async def test_truncated_stream():
    _, handler = capture("truncated")
    got = []
    with pytest.raises(StreamInterruptedError):
        async with make_client(handler) as client:
            async for e in _TestProvider(CFG, client).stream_chat(SYSTEM, MSGS, thinking=False):
                got.append(e)
    assert got == [TextDelta("part one "), TextDelta("part two")]


async def test_inline_error():
    _, handler = capture("inline_error")
    with pytest.raises(StreamInterruptedError, match="overloaded"):
        await run(handler)


# ---- HTTP errors and transport failures ----

@pytest.mark.parametrize(
    ("status", "body", "cls"),
    [
        (401, '{"error":{"message":"bad key"}}', AuthError),
        (404, '{"error":{"message":"The model does not exist"}}', NotFoundError),
        (429, '{"error":{"message":"slow down"}}', RateLimitError),
        (500, '{"error":{"message":"oops"}}', ServerError),
        (400, '{"error":{"message":"context length exceeded"}}', ContextTooLongError),
        (400, '{"error":{"message":"bad temperature"}}', BadRequestError),
    ],
)
async def test_http_errors(status, body, cls):
    def handler(request):
        return httpx.Response(status, content=body.encode())

    with pytest.raises(cls):
        await run(handler)


async def test_connect_error():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(NetworkError):
        await run(handler)


async def test_read_error_mid_stream():
    first = load_sse("truncated").split("\n\n")[0] + "\n\n"

    async def body():
        yield first.encode()
        raise httpx.ReadError("connection reset")

    def handler(request):
        return httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})

    got = []
    with pytest.raises(StreamInterruptedError):
        async with make_client(handler) as client:
            async for e in _TestProvider(CFG, client).stream_chat(SYSTEM, MSGS, thinking=False):
                got.append(e)
    assert got == [TextDelta("part one ")]


async def test_key_redacted_in_http_error():
    def handler(request):
        body = json.dumps({"error": {"message": f"Incorrect API key provided: {SECRET}"}})
        return httpx.Response(401, content=body.encode())

    with pytest.raises(AuthError) as info:
        await run(handler)
    assert SECRET not in str(info.value)
    assert "sk-****7890" in str(info.value)


# ---- token usage (ch04) ----

def _sse(*chunks) -> str:
    return "".join(f"data: {c if isinstance(c, str) else json.dumps(c)}\n\n" for c in chunks)


def _text_chunk(text, usage=False):
    chunk = {"choices": [{"index": 0, "delta": {"content": text}}]}
    if usage is not False:
        chunk["usage"] = usage
    return chunk


def _usage_chunk(prompt, completion):
    return {"choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": completion}}


def serve(text):
    def handler(request):
        return sse_response(text)

    return handler


@pytest.mark.parametrize("cls", [DeepSeekProvider, OpenAIProvider])
async def test_request_enables_stream_usage(cls):
    seen, handler = capture()
    await run(handler, provider_cls=cls)
    assert json.loads(seen[0].content)["stream_options"] == {"include_usage": True}


async def test_usage_event_at_end_of_stream():
    text = _sse(_text_chunk("hi"), _usage_chunk(12, 5), "[DONE]")
    assert await run(serve(text)) == [TextDelta("hi"), UsageEvent(12, 5)]


async def test_usage_comes_before_tool_calls():
    calls = {"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 0, "id": "c1", "function": {"name": "glob", "arguments": "{}"}}]}}]}
    text = _sse(calls, _usage_chunk(30, 7), "[DONE]")
    events = await run(serve(text))
    assert events == [UsageEvent(30, 7), ToolCallsEvent((ToolCall("c1", "glob", "{}"),))]


async def test_null_usage_in_every_chunk_keeps_last_real_value():
    text = _sse(_text_chunk("a", None), _text_chunk("b", None), _usage_chunk(3, 2), "[DONE]")
    events = await run(serve(text))
    assert [e for e in events if isinstance(e, UsageEvent)] == [UsageEvent(3, 2)]


async def test_no_usage_reported():
    text = _sse(_text_chunk("a"), "[DONE]")
    assert await run(serve(text)) == [TextDelta("a")]


async def test_malformed_usage_counts_as_zero():
    text = _sse({"choices": [], "usage": {"prompt_tokens": "x", "completion_tokens": True}},
                "[DONE]")
    assert await run(serve(text)) == [UsageEvent(0, 0)]


# ---- ch05: system sections, reminder and cache hits ----

TOOL_HISTORY = [
    ChatMessage("user", "读 a.txt"),
    ChatMessage("assistant", "", tool_calls=(ToolCall("c1", "read_file", '{"path": "a.txt"}'),)),
    ChatMessage("tool", "1\thello", tool_call_id="c1"),
]
REMINDER = "<system-reminder>\n仍处于计划模式\n</system-reminder>"


async def test_reminder_is_last_user_message_after_tool_results():
    seen, handler = capture()
    await run(handler, system=SystemPrompt("稳定", "环境"), msgs=TOOL_HISTORY, tools=TOOLS,
              reminder=REMINDER)
    msgs = json.loads(seen[0].content)["messages"]
    assert [m["role"] for m in msgs] == ["system", "system", "user", "assistant", "tool", "user"]
    assert msgs[-1] == {"role": "user", "content": REMINDER}


async def test_no_reminder_appends_nothing():
    seen, handler = capture()
    await run(handler, msgs=TOOL_HISTORY, tools=TOOLS)
    msgs = json.loads(seen[0].content)["messages"]
    assert msgs[-1]["role"] == "tool"


async def test_both_protocols_send_identical_messages_and_tools():
    bodies = []
    for cls in (DeepSeekProvider, OpenAIProvider):
        seen, handler = capture()
        await run(handler, provider_cls=cls, system=SystemPrompt("稳定", "环境"),
                  msgs=TOOL_HISTORY, tools=TOOLS, reminder=REMINDER)
        bodies.append(json.loads(seen[0].content))
    assert bodies[0]["messages"] == bodies[1]["messages"]
    assert bodies[0]["tools"] == bodies[1]["tools"]


async def test_prefix_is_byte_identical_across_requests():
    first, h1 = capture()
    await run(h1, system=SystemPrompt("稳定", "环境"), tools=TOOLS)
    second, h2 = capture()
    await run(h2, system=SystemPrompt("稳定", "环境"), msgs=TOOL_HISTORY, tools=TOOLS,
              reminder=REMINDER)
    a, b = json.loads(first[0].content), json.loads(second[0].content)
    assert json.dumps(a["tools"]) == json.dumps(b["tools"])
    assert a["messages"][:2] == b["messages"][:2]


@pytest.mark.parametrize(("usage", "hit"), [
    ({"prompt_cache_hit_tokens": 8, "prompt_cache_miss_tokens": 2}, 8),
    ({"prompt_tokens_details": {"cached_tokens": 6}}, 6),
    ({"prompt_cache_hit_tokens": 8, "prompt_tokens_details": {"cached_tokens": 6}}, 8),
    ({}, 0),
    ({"prompt_cache_hit_tokens": None}, 0),
    ({"prompt_cache_hit_tokens": "8"}, 0),
    ({"prompt_cache_hit_tokens": True}, 0),
    ({"prompt_tokens_details": None}, 0),
    ({"prompt_tokens_details": {"cached_tokens": "6"}}, 0),
    ({"prompt_tokens_details": []}, 0),
])
async def test_cache_hit_parsing(usage, hit):
    raw = {"prompt_tokens": 10, "completion_tokens": 2, **usage}
    text = _sse(_text_chunk("a"), {"choices": [], "usage": raw}, "[DONE]")
    assert await run(serve(text)) == [TextDelta("a"), UsageEvent(10, 2, hit)]
