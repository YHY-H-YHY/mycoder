"""MCP connection manager (ch07 T5): in-process and real stdio servers, fallback,
isolation, timeouts and shutdown."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
from pathlib import Path

import mcp.types as mt
import pytest
from mcp.server.mcpserver import MCPServer

from mycoder.mcp import McpConfig, McpManager, ServerConfig
from mycoder.mcp import manager as mgr_mod
from mycoder.mcp import tool as tool_mod
from mycoder.tools import ToolContext

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ECHO = str(FIXTURES / "mcp_echo_server.py")
LEGACY = str(FIXTURES / "mcp_legacy_server.py")
CTX = ToolContext(Path("."))


def cfg(*servers: ServerConfig) -> McpConfig:
    return McpConfig(servers={s.name: s for s in servers})


def stdio(name: str, script: str = ECHO, **kw) -> ServerConfig:
    return ServerConfig(name, "stdio", command=sys.executable, args=(script,), **kw)


def fake(name: str) -> ServerConfig:  # resolved by a server_factory in the test
    return ServerConfig(name, "stdio", command="unused")


def inproc(*tool_names: str, name: str = "inproc") -> MCPServer:
    server = MCPServer(name)
    for tool_name in tool_names:
        def make(n: str):
            def fn(text: str = "") -> str:
                return f"{n}:{text}"
            return fn
        server.tool(name=tool_name, description=f"tool {tool_name}")(make(tool_name))
    return server


class Hang:
    """A transport whose __aenter__ never finishes."""

    async def __aenter__(self):
        await asyncio.Event().wait()

    async def __aexit__(self, *exc):
        return False


async def hang_forever(*exc):
    await asyncio.Event().wait()


def process_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                         text=True, errors="replace").stdout
    return str(pid) in out


def tool_by(startup, name):
    return next(t for t in startup.tools if t.name == name)


async def test_empty_config():
    m = McpManager("t")
    startup = await m.start(McpConfig())
    assert startup.tools == [] and startup.connected == [] and startup.warnings == []
    started = time.monotonic()
    await m.close()
    assert time.monotonic() - started < 0.5


async def test_in_process_server():
    m = McpManager("t", server_factory=lambda c, s: inproc("echo", "ping"))
    try:
        startup = await m.start(cfg(fake("demo")))
        assert [t.name for t in startup.tools] == ["mcp__demo__echo", "mcp__demo__ping"]
        assert startup.connected[0].name == "demo" and startup.connected[0].tool_count == 2
        r = await tool_by(startup, "mcp__demo__echo").run({"text": "hi"}, CTX)
        assert r.content == "echo:hi" and not r.is_error
        assert startup.notices()[0].startswith("MCP：demo 已连接（2 个工具，协议 ")
    finally:
        await m.close()


async def test_failure_isolation(tmp_path):
    m = McpManager("t", stderr_dir=tmp_path,
                   server_factory=lambda c, s: inproc("echo") if c.name == "good" else None)
    try:
        missing = ServerConfig("broken", "stdio", command=str(tmp_path / "no-such-bin.exe"))
        startup = await m.start(cfg(missing, fake("good")))
        assert [t.name for t in startup.tools] == ["mcp__good__echo"]
        assert [s.name for s in startup.connected] == ["good"]
        assert len(startup.warnings) == 1
        assert startup.warnings[0].startswith("MCP server broken 连接失败：")
        assert startup.notices()[-1].startswith("⚠ MCP server broken 连接失败：")
    finally:
        await m.close()


async def test_connect_timeout_is_concurrent(monkeypatch):
    monkeypatch.setattr(mgr_mod, "connect_timeout", 0.3)
    m = McpManager("t", server_factory=lambda c, s: Hang() if c.name == "stuck" else inproc("x"))
    started = time.monotonic()
    startup = await m.start(cfg(fake("stuck"), fake("ok")))
    elapsed = time.monotonic() - started
    try:
        assert elapsed < 2
        assert [t.name for t in startup.tools] == ["mcp__ok__x"]
        assert startup.warnings == ["MCP server stuck 连接超时（0.3s），已跳过"]
    finally:
        await m.close()


async def test_close_timeout(monkeypatch):
    monkeypatch.setattr(mgr_mod, "close_timeout", 0.3)

    def factory(c, stack):
        stack.push_async_exit(hang_forever)  # exiting this server's stack never finishes
        return inproc("x")
    m = McpManager("t", server_factory=factory)
    startup = await m.start(cfg(fake("demo")))
    assert startup.tools
    started = time.monotonic()
    await m.close()
    assert time.monotonic() - started < 2


async def test_real_modern_stdio_server(tmp_path, monkeypatch):
    m = McpManager("t", stderr_dir=tmp_path)
    try:
        startup = await m.start(cfg(stdio("echo", env={"MYCODER_T": "1"})))
        assert startup.warnings == []
        status = startup.connected[0]
        assert status.protocol_version == "2026-07-28" and status.tool_count == 6
        names = {t.name for t in startup.tools}
        assert names == {f"mcp__echo__{n}" for n in
                         ("echo", "add", "env_has", "fail", "slow", "pid")}
        assert tool_by(startup, "mcp__echo__echo").read_only is True
        assert tool_by(startup, "mcp__echo__add").read_only is False

        env_has = tool_by(startup, "mcp__echo__env_has")
        assert (await env_has.run({"name": "MYCODER_T"}, CTX)).content == "yes"
        add = await tool_by(startup, "mcp__echo__add").run({"a": 2, "b": 40}, CTX)
        assert add.content == "42"

        fail = await tool_by(startup, "mcp__echo__fail").run({}, CTX)
        assert fail.is_error and fail.content == "fail-text"

        monkeypatch.setattr(tool_mod, "call_timeout", 0.3)
        slow = await tool_by(startup, "mcp__echo__slow").run({"seconds": 3}, CTX)
        assert slow.is_error and "超时" in slow.content
        monkeypatch.setattr(tool_mod, "call_timeout", 30.0)
        again = await tool_by(startup, "mcp__echo__echo").run({"text": "still"}, CTX)
        assert again.content == "still"

        pid = int((await tool_by(startup, "mcp__echo__pid").run({}, CTX)).content)
        assert process_alive(pid)
    finally:
        await m.close()
    assert "echo-server started" in (tmp_path / "echo.log").read_text(encoding="utf-8")
    for _ in range(30):
        if not process_alive(pid):
            break
        await asyncio.sleep(0.1)
    assert not process_alive(pid)


async def test_real_legacy_server_falls_back(tmp_path):
    m = McpManager("t", stderr_dir=tmp_path)
    try:
        startup = await m.start(cfg(stdio("old", LEGACY)))
        assert startup.warnings == []
        assert startup.connected[0].protocol_version == "2025-06-18"
        assert [t.name for t in startup.tools] == ["mcp__old__legacy_echo"]
        r = await startup.tools[0].run({"text": "from-legacy"}, CTX)
        assert r.content == "from-legacy" and not r.is_error
    finally:
        await m.close()


async def test_modern_and_legacy_together(tmp_path):
    m = McpManager("t", stderr_dir=tmp_path)
    try:
        startup = await m.start(cfg(stdio("new"), stdio("old", LEGACY)))
        versions = {s.name: s.protocol_version for s in startup.connected}
        assert versions == {"new": "2026-07-28", "old": "2025-06-18"}
    finally:
        await m.close()


async def test_same_tool_name_on_two_servers():
    m = McpManager("t", server_factory=lambda c, s: inproc("search"))
    try:
        startup = await m.start(cfg(fake("a"), fake("b")))
        assert [t.name for t in startup.tools] == ["mcp__a__search", "mcp__b__search"]
    finally:
        await m.close()


async def test_cross_server_name_collision():
    servers = {"a__b": ("c",), "a": ("b__c",)}
    m = McpManager("t", server_factory=lambda c, s: inproc(*servers[c.name]))
    try:
        startup = await m.start(cfg(fake("a__b"), fake("a")))
        assert [t.name for t in startup.tools] == ["mcp__a__b__c"]
        assert any("重复" in w for w in startup.warnings)
    finally:
        await m.close()


async def test_illegal_tool_names_skipped():
    m = McpManager("t", server_factory=lambda c, s: inproc("ok", "bad.name"))
    try:
        startup = await m.start(cfg(fake("demo")))
        assert [t.name for t in startup.tools] == ["mcp__demo__ok"]
        assert startup.warnings == ["MCP server demo 的工具 bad.name 名字含非法字符，已跳过"]
    finally:
        await m.close()


async def test_no_leftover_tasks():
    m = McpManager("t", server_factory=lambda c, s: inproc("x"))
    await m.start(cfg(fake("one"), fake("two")))
    await m.close()
    await asyncio.sleep(0)
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    assert others == []


@pytest.mark.parametrize("annotations, read_only",
                         [(mt.ToolAnnotations(read_only_hint=True), True), (None, False)])
async def test_read_only_from_annotations(annotations, read_only):
    server = MCPServer("ro")

    @server.tool(description="d", annotations=annotations)
    def look() -> str:
        return "x"

    m = McpManager("t", server_factory=lambda c, s: server)
    try:
        startup = await m.start(cfg(fake("ro")))
        assert startup.tools[0].read_only is read_only
    finally:
        await m.close()
