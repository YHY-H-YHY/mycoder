"""AC23 / scenario 4: a brand-new protocol works end-to-end without touching src/."""

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest

from mycoder import app as app_module
from mycoder import cli
from mycoder.providers import registry
from mycoder.providers.base import Provider, TextDelta, ThinkingDelta

SRC = Path(__file__).resolve().parent.parent / "src" / "mycoder"

# A made-up wire format: one JSON object per line, {"t": "think"|"say", "v": "..."}
WIRE = '{"t":"think","v":"嗯"}\n{"t":"say","v":"你好，"}\n{"t":"say","v":"我是 echo"}\n'


class EchoProvider(Provider):
    received: list = []

    def __init__(self, config, client):
        super().__init__(config, client)
        self._own = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, text=WIRE)))

    async def stream_chat(self, messages, *, thinking):
        EchoProvider.received.append(list(messages))
        async with self._own.stream("POST", f"{self.config.base_url}/echo") as resp:
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                item = json.loads(line)
                yield ThinkingDelta(item["v"]) if item["t"] == "think" else TextDelta(item["v"])


CONFIG = """\
default: echo
providers:
  - name: echo
    protocol: echo
    model: echo-1
    base_url: http://echo.test
    api_key: sk-echo-1234567890
    thinking: true
"""


class ScriptedInput:
    lines: list = []

    async def read(self):
        await asyncio.sleep(0)
        return ScriptedInput.lines.pop(0) if ScriptedInput.lines else None


def src_digest() -> str:
    h = hashlib.sha256()
    for p in sorted(SRC.rglob("*.py")):
        h.update(p.read_bytes())
    return h.hexdigest()


@pytest.fixture
def echo_env(home, monkeypatch):
    registry.register_protocol("echo", EchoProvider)
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setattr(app_module, "InputReader", ScriptedInput)
    EchoProvider.received = []
    yield home
    registry._REGISTRY.pop("echo", None)


def test_new_protocol_one_turn(echo_env):
    before = src_digest()
    ScriptedInput.lines = ["你好", "/exit"]
    assert cli.run([]) == 0
    files = list((echo_env / "sessions").glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["messages"][1]["content"] == "你好，我是 echo"
    assert data["provider"] == "echo"
    assert src_digest() == before


def test_full_flow_with_continue(echo_env):
    ScriptedInput.lines = ["第一轮", "/exit"]
    assert cli.run([]) == 0
    ScriptedInput.lines = ["第二轮", "/exit"]
    assert cli.run(["--continue"]) == 0
    files = list((echo_env / "sessions").glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert [m["content"] for m in data["messages"] if m["role"] == "user"] == ["第一轮", "第二轮"]
    second_request = EchoProvider.received[1]
    assert second_request[0].content == "第一轮"
    assert second_request[1].content == "你好，我是 echo"
