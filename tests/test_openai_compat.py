import json

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta
from mycoder.providers.errors import (
    AuthError,
    BadRequestError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    StreamInterruptedError,
)
from mycoder.providers.openai_compat import OpenAICompatProvider
from tests.conftest import load_sse, make_client, sse_response

SECRET = "sk-secret-1234567890"
CFG = ProviderConfig("t", "test", "test-model", SECRET, "https://api.example.test/v1")
MSGS = [ChatMessage("user", "你好")]
SYSTEM = "你是测试助手"


class _TestProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://default.example.test/v9"

    def thinking_params(self):
        return {"x_think": True}


async def collect(provider, thinking=False, system=SYSTEM):
    return [e async for e in provider.stream_chat(system, MSGS, thinking=thinking)]


async def run(handler, thinking=False, cfg=CFG, system=SYSTEM):
    async with make_client(handler) as client:
        return await collect(_TestProvider(cfg, client), thinking, system)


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
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "你好"},
    ]
    assert req.method == "POST"
    assert str(req.url) == "https://api.example.test/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {SECRET}"
    assert req.headers["accept"] == "text/event-stream"


async def test_empty_system_is_omitted():
    seen, handler = capture()
    await run(handler, system="")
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
        (400, '{"error":{"message":"context length exceeded"}}', BadRequestError),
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
