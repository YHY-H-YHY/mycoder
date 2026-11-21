import json

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers import available_protocols, create_provider
from mycoder.providers.base import ChatMessage, Provider, TextDelta, ThinkingDelta
from mycoder.providers.deepseek import DeepSeekProvider
from mycoder.providers.openai import OpenAIProvider
from tests.conftest import load_sse, make_client, sse_response

CFG = ProviderConfig("t", "mock", "m", "http://example.test", "sk-test-12345678")


# ---- T7 ----

def test_provider_is_abstract():
    with pytest.raises(TypeError):
        Provider(CFG, httpx.AsyncClient())  # type: ignore[abstract]


async def test_subclass_streams_events():
    class Two(Provider):
        async def stream_chat(self, messages, *, thinking):
            yield TextDelta("a")
            yield TextDelta("b")

    async with httpx.AsyncClient() as client:
        p = Two(CFG, client)
        assert p.config is CFG
        events = [e async for e in p.stream_chat([ChatMessage("user", "hi")], thinking=False)]
    assert events == [TextDelta("a"), TextDelta("b")]


# ---- T14 ----

def test_builtin_protocols_registered():
    protos = available_protocols()
    assert "deepseek" in protos
    assert "openai" in protos


async def body_for(protocol: str, thinking: bool, fixture="openai_text"):
    cfg = ProviderConfig("p", protocol, "m", "http://example.test", "sk-test-12345678")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return sse_response(load_sse(fixture))

    async with make_client(handler) as client:
        provider = create_provider(cfg, client)
        events = [e async for e in provider.stream_chat([ChatMessage("user", "x")],
                                                         thinking=thinking)]
    return provider, seen[0], events


async def test_deepseek_thinking_param():
    provider, body, _ = await body_for("deepseek", True)
    assert isinstance(provider, DeepSeekProvider)
    assert body["thinking"] == {"type": "enabled"}
    _, body, _ = await body_for("deepseek", False)
    assert "thinking" not in body


async def test_openai_thinking_param():
    provider, body, _ = await body_for("openai", True)
    assert isinstance(provider, OpenAIProvider)
    assert body["reasoning_effort"] == "medium"
    _, body, _ = await body_for("openai", False)
    assert "reasoning_effort" not in body


async def test_deepseek_yields_thinking():
    _, _, events = await body_for("deepseek", True, fixture="deepseek_thinking")
    assert any(isinstance(e, ThinkingDelta) for e in events)
    assert any(isinstance(e, TextDelta) for e in events)
