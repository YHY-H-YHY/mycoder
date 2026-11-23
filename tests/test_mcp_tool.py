"""Remote tools as mycoder tools: naming, fields, execution (ch07 T3)."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path

import mcp.types as mt
import pytest

from mycoder.mcp import tool as mcp_tool
from mycoder.mcp.tool import McpTool, adapt_tool
from mycoder.tools import ToolContext

CTX = ToolContext(Path("."))


def remote(name="echo", description="Echo text", schema=None, annotations=None) -> mt.Tool:
    return mt.Tool(name=name, description=description,
                   input_schema=schema if schema is not None else
                   {"type": "object", "properties": {"text": {"type": "string"}}},
                   annotations=annotations)


def text(t: str) -> mt.TextContent:
    return mt.TextContent(type="text", text=t)


class Stub:
    def __init__(self, result=None, exc=None, block=False):
        self.result, self.exc, self.block = result, exc, block
        self.calls: list[tuple[str, object]] = []

    async def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        if self.block:
            await asyncio.Event().wait()
        if self.exc:
            raise self.exc
        return self.result


def make(stub, **kw) -> McpTool:
    t = adapt_tool("demo", remote(**kw), stub)
    assert t is not None
    return t


def test_naming_and_fields():
    t = make(Stub())
    assert t.name == t.display_name == "mcp__demo__echo"
    assert t.remote_name == "echo" and t.server == "demo"
    assert t.description == "Echo text"
    assert t.spec().name == "mcp__demo__echo"
    assert t.key_arg({"text": "secret"}) == ""


@pytest.mark.parametrize("server, name", [("demo", "a.b"), ("de.mo", "x"), ("demo", "a@b"),
                                          ("demo", "has space"), ("demo", "中文")])
def test_illegal_names(server, name):
    assert adapt_tool(server, remote(name=name), Stub()) is None


def test_description_fallback():
    t = make(Stub(), description="   ")
    assert "demo" in t.description and "echo" in t.description


def test_schema_passthrough_and_fallback():
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"],
              "additionalProperties": False}
    t = make(Stub(), schema=schema)
    assert t.parameters == schema and t.parameters is not schema
    assert make(Stub(), schema={}).parameters == {"type": "object", "properties": {}}


@pytest.mark.parametrize("annotations, expected", [
    (None, False),
    (mt.ToolAnnotations(read_only_hint=True), True),
    (mt.ToolAnnotations(read_only_hint=False), False),
    (mt.ToolAnnotations(), False),
    (mt.ToolAnnotations(destructive_hint=False), False),
])
def test_read_only(annotations, expected):
    assert make(Stub(), annotations=annotations).read_only is expected


async def test_text_blocks_joined_in_order():
    stub = Stub(mt.CallToolResult(content=[text("one"), text("two"), text("three")]))
    r = await make(stub).run({"text": "x"}, CTX)
    assert r.content == "one\ntwo\nthree" and not r.is_error
    assert stub.calls == [("echo", {"text": "x"})]


async def test_empty_args_become_none():
    stub = Stub(mt.CallToolResult(content=[]))
    r = await make(stub).run({}, CTX)
    assert stub.calls == [("echo", None)] and r.content == "" and not r.is_error


async def test_remote_error_mapped():
    stub = Stub(mt.CallToolResult(content=[text("bad input")], is_error=True))
    r = await make(stub).run({"text": "x"}, CTX)
    assert r.is_error and r.content == "bad input" and r.summary == "bad input"


async def test_exception_becomes_error():
    r = await make(Stub(exc=RuntimeError("boom"))).run({"text": "x"}, CTX)
    assert r.is_error and "调用失败" in r.content and "boom" in r.content


async def test_timeout_becomes_error(monkeypatch):
    monkeypatch.setattr(mcp_tool, "call_timeout", 0.2)
    started = time.monotonic()
    r = await make(Stub(block=True)).run({"text": "x"}, CTX)
    assert time.monotonic() - started < 2
    assert r.is_error and "超时" in r.content


async def test_cancel_propagates():
    task = asyncio.create_task(make(Stub(block=True)).run({"text": "x"}, CTX))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_non_text_dropped_and_warned_once(caplog):
    mcp_tool._warned_non_text.clear()
    image = mt.ImageContent(type="image", data="aGk=", mime_type="image/png")
    stub = Stub(mt.CallToolResult(content=[text("a"), image, text("b")]))
    t = make(stub)
    with caplog.at_level(logging.WARNING, logger="mycoder.mcp.tool"):
        r1 = await t.run({"text": "x"}, CTX)
        r2 = await t.run({"text": "x"}, CTX)
    assert r1.content == r2.content == "a\nb"
    assert sum("non-text" in rec.getMessage() for rec in caplog.records) == 1


async def test_long_result_truncated():
    stub = Stub(mt.CallToolResult(content=[text("x" * (mcp_tool.MAX_OUTPUT_CHARS + 100))]))
    r = await make(stub).run({"text": "x"}, CTX)
    assert len(r.content) < mcp_tool.MAX_OUTPUT_CHARS + 100 and "已截断" in r.content
