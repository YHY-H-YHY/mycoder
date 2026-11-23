"""Streamable HTTP transport (ch07 T6): configured headers and MCP protocol headers.

The client talks to the SDK's ASGI app in-process through ``httpx2.ASGITransport``; no
port is opened.
"""

from __future__ import annotations

from pathlib import Path

import httpx2
from mcp.server.mcpserver import MCPServer

from mycoder.mcp import McpManager, load_mcp_config
from mycoder.tools import ToolContext

BASE = "http://127.0.0.1:8765"  # the SDK's DNS-rebinding guard wants host:port


def make_app():
    server = MCPServer("h")

    @server.tool(description="echo")
    def echo(text: str) -> str:
        return text

    app = server.streamable_http_app()
    seen: list[tuple[str, dict[str, str]]] = []

    async def recording(scope, receive, send):
        if scope["type"] == "http":
            seen.append((scope["method"],
                         {k.decode().lower(): v.decode() for k, v in scope["headers"]}))
        await app(scope, receive, send)

    return app, recording, seen


async def test_http_headers_and_protocol_headers(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_HTTP_T", "tok123")
    (tmp_path / ".mycoder.yaml").write_text(
        "mcp_servers:\n"
        "  web:\n"
        "    type: http\n"
        f"    url: {BASE}/mcp\n"
        "    headers:\n"
        "      Authorization: Bearer ${MCP_HTTP_T}\n", encoding="utf-8")
    cfg = load_mcp_config(tmp_path, home=tmp_path / "nohome")
    assert cfg.warnings == []

    app, recording, seen = make_app()
    given: list[dict[str, str]] = []

    def factory(headers):
        given.append(dict(headers))
        return httpx2.AsyncClient(headers=dict(headers), base_url=BASE,
                                  transport=httpx2.ASGITransport(app=recording))

    async with app.router.lifespan_context(app):
        m = McpManager("t", http_client_factory=factory)
        try:
            startup = await m.start(cfg)
            assert startup.warnings == []
            assert [t.name for t in startup.tools] == ["mcp__web__echo"]
            assert startup.connected[0].protocol_version == "2026-07-28"
            r = await startup.tools[0].run({"text": "over-http"}, ToolContext(Path(".")))
            assert r.content == "over-http" and not r.is_error
        finally:
            await m.close()

    assert given == [{"Authorization": "Bearer tok123"}]
    assert seen, "no HTTP request reached the server"
    for method, headers in seen:
        assert method == "POST"
        assert headers["authorization"] == "Bearer tok123"
        assert headers["mcp-protocol-version"] == "2026-07-28"
        assert "mcp-method" in headers
    calls = [h for _, h in seen if h["mcp-method"] == "tools/call"]
    assert len(calls) == 1 and calls[0]["mcp-name"] == "echo"
    assert {h["mcp-method"] for _, h in seen} >= {"server/discover", "tools/list", "tools/call"}


async def test_http_4xx_on_discover_counts_as_connect_failure_when_initialize_fails_too(tmp_path):
    """A server that rejects everything (here: bad Host header -> 421) is skipped cleanly."""
    app, recording, seen = make_app()

    def factory(headers):
        return httpx2.AsyncClient(headers=dict(headers), base_url="http://evil.example",
                                  transport=httpx2.ASGITransport(app=recording))

    (tmp_path / ".mycoder.yaml").write_text(
        "mcp_servers:\n  web:\n    type: http\n    url: http://evil.example/mcp\n",
        encoding="utf-8")
    async with app.router.lifespan_context(app):
        m = McpManager("t", http_client_factory=factory)
        try:
            startup = await m.start(load_mcp_config(tmp_path, home=tmp_path / "nohome"))
        finally:
            await m.close()
    assert startup.tools == []
    assert startup.warnings[0].startswith("MCP server web 连接失败：")
    # the probe was rejected, then the client fell back to initialize on the same endpoint
    assert [h.get("mcp-method") for _, h in seen][0] == "server/discover"
    assert len(seen) >= 2
