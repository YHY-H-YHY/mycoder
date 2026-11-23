"""ch07 acceptance helper: an HTTP MCP server on 127.0.0.1:<port> that records, per
request, the MCP method / name headers and whether the expected Authorization header
arrived (True/False only; the token itself is never written)."""

import sys

import mcp.types as mt
import uvicorn
from mcp.server.mcpserver import MCPServer

port = int(sys.argv[1])
record = sys.argv[2]
expected = sys.argv[3]  # expected Authorization header value

server = MCPServer("web")


@server.tool(description="Echo text back (HTTP server).",
             annotations=mt.ToolAnnotations(read_only_hint=True))
def web_echo(text: str) -> str:
    return text


app = server.streamable_http_app()


async def recording(scope, receive, send):
    if scope["type"] == "http":
        h = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
        line = (f"{scope['method']} method={h.get('mcp-method', '-')} "
                f"name={h.get('mcp-name', '-')} version={h.get('mcp-protocol-version', '-')} "
                f"auth_ok={h.get('authorization') == expected}\n")
        with open(record, "a", encoding="utf-8") as f:
            f.write(line)
    await app(scope, receive, send)


uvicorn.run(recording, host="127.0.0.1", port=port, log_level="warning")
