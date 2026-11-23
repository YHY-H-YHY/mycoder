"""Optional: connect mycoder's McpManager to npx @modelcontextprotocol/server-everything."""

import asyncio
import tempfile
from pathlib import Path

from mycoder.mcp import McpManager, load_mcp_config
from mycoder.mcp import manager as manager_mod


async def main() -> None:
    manager_mod.connect_timeout = 180.0
    root = Path(tempfile.mkdtemp(prefix="mycoder_ch07_every_"))
    home = Path(tempfile.mkdtemp(prefix="mycoder_ch07_home_"))
    (root / ".mycoder.yaml").write_text(
        "mcp_servers:\n  everything:\n    type: stdio\n    command: npx\n"
        "    args: ['-y', '@modelcontextprotocol/server-everything']\n", encoding="utf-8")
    cfg = load_mcp_config(root, home=home)
    manager = McpManager("0.7.0-smoke")
    startup = await manager.start(cfg)
    try:
        print("notices:", startup.notices())
        names = [t.name for t in startup.tools]
        print("tool count:", len(names))
        print("sample:", names[:8])
        echo = next((t for t in startup.tools if t.name == "mcp__everything__echo"), None)
        if echo is not None:
            r = await echo.run({"message": "everything-ok"}, None)
            print("echo is_error:", r.is_error, "has text:", "everything-ok" in r.content)
            print("echo read_only:", echo.read_only)
    finally:
        await manager.close()
    print("closed")


asyncio.run(main())
