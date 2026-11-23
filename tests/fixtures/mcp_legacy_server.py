"""Test fixture, not part of mycoder: a legacy MCP server that only speaks the initialize
handshake (protocol 2025-06-18). It rejects ``server/discover`` with "method not found",
so a client in auto mode must fall back to ``initialize`` on the same connection.

Standard library only; one JSON-RPC message per line on stdin / stdout.
"""

from __future__ import annotations

import json
import sys

PROTOCOL = "2025-06-18"
TOOLS = [{
    "name": "legacy_echo",
    "description": "Echo text (legacy server).",
    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}},
                    "required": ["text"]},
}]


def reply(msg_id, result=None, error=None) -> None:
    out = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        out["error"] = error
    else:
        out["result"] = result
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def handle(msg: dict) -> None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:  # notifications (notifications/initialized, cancelled, ...)
        return
    params = msg.get("params") or {}
    if method == "initialize":
        reply(msg_id, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                       "serverInfo": {"name": "legacy", "version": "0.1"}})
    elif method == "ping":
        reply(msg_id, {})
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call" and params.get("name") == "legacy_echo":
        text = (params.get("arguments") or {}).get("text", "")
        reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
    else:  # includes server/discover
        reply(msg_id, error={"code": -32601, "message": f"Method not found: {method}"})


def main() -> None:
    print("legacy-server started", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if isinstance(msg, dict):
            handle(msg)


if __name__ == "__main__":
    main()
