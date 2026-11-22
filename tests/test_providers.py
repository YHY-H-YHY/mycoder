import json

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers import available_protocols, create_provider
from mycoder.providers.base import ChatMessage, Provider, SystemPrompt, TextDelta, ThinkingDelta
from mycoder.providers.deepseek import DeepSeekProvider
from mycoder.providers.openai import OpenAIProvider
from tests.conftest import load_sse, make_client, sse_response

KEY = "sk-test-12345678"
DEFAULT_SYSTEM = SystemPrompt("系统提示")


def test_provider_is_abstract():
    with pytest.raises(TypeError):
        Provider(ProviderConfig("t", "x", "m", KEY), httpx.AsyncClient())  # type: ignore[abstract]


async def test_subclass_streams_events():
    class Two(Provider):
        async def stream_chat(self, system, messages, *, thinking, tools=(), reminder=""):
            yield TextDelta("a")
            yield TextDelta("b")

    cfg = ProviderConfig("t", "x", "m", KEY)
    async with httpx.AsyncClient() as client:
        p = Two(cfg, client)
        assert p.config is cfg
        events = [e async for e in p.stream_chat(SystemPrompt("sys"), [ChatMessage("user", "hi")],
                                                 thinking=False)]
    assert events == [TextDelta("a"), TextDelta("b")]


def test_builtin_protocols_registered():
    protos = available_protocols()
    assert "deepseek" in protos
    assert "openai" in protos
    assert "anthropic" not in protos


async def request_for(protocol: str, thinking: bool, base_url=None, fixture="openai_text",
                      system=DEFAULT_SYSTEM):
    cfg = ProviderConfig("p", protocol, "m", KEY, base_url)
    seen = []

    def handler(request):
        seen.append(request)
        return sse_response(load_sse(fixture))

    async with make_client(handler) as client:
        provider = create_provider(cfg, client)
        events = [e async for e in provider.stream_chat(system, [ChatMessage("user", "x")],
                                                        thinking=thinking)]
    return provider, seen[0], events


# ---- AC6: default endpoints ----

async def test_deepseek_default_url():
    provider, req, _ = await request_for("deepseek", False)
    assert isinstance(provider, DeepSeekProvider)
    assert str(req.url) == "https://api.deepseek.com/chat/completions"


async def test_openai_default_url():
    provider, req, _ = await request_for("openai", False)
    assert isinstance(provider, OpenAIProvider)
    assert str(req.url) == "https://api.openai.com/v1/chat/completions"


async def test_configured_base_url_overrides():
    _, req, _ = await request_for("openai", False, base_url="https://api.deepseek.com")
    assert str(req.url) == "https://api.deepseek.com/chat/completions"


# ---- AC7: system prompt and thinking params ----

async def test_system_prompt_first():
    _, req, _ = await request_for("deepseek", False)
    msgs = json.loads(req.content)["messages"]
    assert msgs[0] == {"role": "system", "content": "系统提示"}
    assert msgs[1] == {"role": "user", "content": "x"}  # empty environment: not sent


@pytest.mark.parametrize("protocol", ["deepseek", "openai"])
async def test_environment_is_second_system_message(protocol):
    system = SystemPrompt("稳定", "环境")
    _, req, _ = await request_for(protocol, False, system=system)
    msgs = json.loads(req.content)["messages"]
    assert msgs[:3] == [{"role": "system", "content": "稳定"},
                        {"role": "system", "content": "环境"},
                        {"role": "user", "content": "x"}]


async def test_deepseek_thinking_param():
    _, req, _ = await request_for("deepseek", True)
    assert json.loads(req.content)["thinking"] == {"type": "enabled"}
    _, req, _ = await request_for("deepseek", False)
    body = json.loads(req.content)
    assert "thinking" not in body and "reasoning_effort" not in body


async def test_openai_thinking_param():
    _, req, _ = await request_for("openai", True)
    assert json.loads(req.content)["reasoning_effort"] == "medium"
    _, req, _ = await request_for("openai", False)
    body = json.loads(req.content)
    assert "reasoning_effort" not in body and "thinking" not in body


async def test_deepseek_yields_thinking():
    _, _, events = await request_for("deepseek", True, fixture="deepseek_thinking")
    assert any(isinstance(e, ThinkingDelta) for e in events)
    assert any(isinstance(e, TextDelta) for e in events)
