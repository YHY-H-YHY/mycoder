"""Test fixture, not part of mycoder: a modern (2026-07-28) MCP server over stdio.

Run: python tests/fixtures/mcp_echo_server.py
"""

from __future__ import annotations

import os
import sys
import time

import mcp.types as mt
from mcp.server.mcpserver import MCPServer

server = MCPServer("echo")
READ_ONLY = mt.ToolAnnotations(read_only_hint=True)


@server.tool(description="Return the given text unchanged.", annotations=READ_ONLY)
def echo(text: str) -> str:
    return text


@server.tool(description="Add two integers.")
def add(a: int, b: int) -> str:
    return str(a + b)


@server.tool(description="Report whether an environment variable is set (never its value).")
def env_has(name: str) -> str:
    return "yes" if name in os.environ else "no"


@server.tool(description="Always fails (returns a tool error).")
def fail() -> mt.CallToolResult:
    return mt.CallToolResult(content=[mt.TextContent(type="text", text="fail-text")],
                             is_error=True)


@server.tool(description="Sleep for the given seconds, then return 'done'.")
def slow(seconds: float) -> str:
    time.sleep(seconds)
    return "done"


@server.tool(description="Return this server's process id.", annotations=READ_ONLY)
def pid() -> str:
    return str(os.getpid())


if __name__ == "__main__":
    print("echo-server started", file=sys.stderr, flush=True)
    server.run("stdio")
