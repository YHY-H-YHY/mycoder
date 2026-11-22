import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers import registry
from mycoder.providers.base import Provider, TextDelta


class MockProvider(Provider):
    async def stream_chat(self, system, messages, *, thinking, tools=(), reminder=""):
        yield TextDelta("ok")


@pytest.fixture
def mock_protocol():
    registry.register_protocol("mock", MockProvider)
    yield "mock"
    registry._REGISTRY.pop("mock", None)


def test_register_and_create(mock_protocol):
    assert "mock" in registry.available_protocols()
    cfg = ProviderConfig("m", "mock", "model", "sk-xxxxxxxx")
    p = registry.create_provider(cfg, httpx.AsyncClient())
    assert isinstance(p, MockProvider)
    assert p.config is cfg


def test_duplicate_registration(mock_protocol):
    with pytest.raises(ValueError):
        registry.register_protocol("mock", MockProvider)


def test_unknown_protocol():
    cfg = ProviderConfig("m", "nope-proto", "model", "sk-xxxxxxxx")
    with pytest.raises(KeyError):
        registry.create_provider(cfg, httpx.AsyncClient())


def test_available_protocols_sorted(mock_protocol):
    names = registry.available_protocols()
    assert names == sorted(names)
