"""Real MCP servers, step 1: connect with mycoder's McpManager and call each server directly.

Reads only the project-level <root>/.mycoder.yaml (the user level is a temp dir), so the
result shows exactly the servers configured for this project. No model is involved.
Run from the project root:  .venv\\Scripts\\python scripts\\acceptance\\mcp_real\\probe.py
"""

import asyncio
import tempfile
import time
from pathlib import Path

from mycoder.mcp import McpManager, load_mcp_config
from mycoder.mcp import manager as manager_mod

ROOT = Path(__file__).resolve().parents[3]
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def short(text: object, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "…"


# (tool full name, arguments, text that must appear in the result)
CALLS = [
    ("mcp__time__get_current_time", {"timezone": "Asia/Shanghai"}, "Asia/Shanghai"),
    ("mcp__time__convert_time", {"source_timezone": "Asia/Shanghai", "time": "14:00",
                                  "target_timezone": "America/New_York"}, "America/New_York"),
    ("mcp__fetch__fetch", {"url": "https://example.com", "max_length": 600}, "Example Domain"),
    ("mcp__git__git_status", {"repo_path": str(ROOT)}, "branch"),
    ("mcp__git__git_log", {"repo_path": str(ROOT), "max_count": 3}, "ch15"),
    ("mcp__thinking__sequentialthinking", {"thought": "第一步：确认工具可用。",
                                           "thoughtNumber": 1, "totalThoughts": 1,
                                           "nextThoughtNeeded": False}, "thoughtNumber"),
]


async def main() -> None:
    manager_mod.connect_timeout = 180.0  # the first run may download packages
    home = Path(tempfile.mkdtemp(prefix="mycoder_mcp_home_"))
    cfg = load_mcp_config(ROOT, home=home)
    print(f"project: {ROOT}")
    print(f"configured servers: {', '.join(cfg.servers) or '(none)'}", flush=True)
    check("配置无警告", not cfg.warnings, "; ".join(cfg.warnings))

    manager = McpManager("mcp-real-probe")
    t0 = time.monotonic()
    startup = await manager.start(cfg)
    print(f"startup took {time.monotonic() - t0:.1f}s")
    try:
        for line in startup.notices():
            print("  " + line)
        connected = {s.name for s in startup.connected}
        for name in cfg.servers:
            check(f"{name} 已连接", name in connected)

        print("\n工具清单（[RO] = 声明只读，调用时不弹审批）")
        for t in startup.tools:
            required = (t.parameters or {}).get("required", [])
            print(f"  {'[RO]' if t.read_only else '    '} {t.name}  required={required}")

        print("\n直接调用（不经过模型）")
        tools = {t.name: t for t in startup.tools}
        for name, args, expect in CALLS:
            tool = tools.get(name)
            if tool is None:
                check(f"调用 {name}", False, "工具不存在")
                continue
            t1 = time.monotonic()
            try:
                r = await asyncio.wait_for(tool.run(args, None), 90)
            except Exception as e:  # report and keep going
                check(f"调用 {name}", False, f"{type(e).__name__}: {short(e)}")
                continue
            ok = not r.is_error and expect in r.content
            check(f"调用 {name}", ok, f"{time.monotonic() - t1:.1f}s · {short(r.content)}")
    finally:
        await manager.close()

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")


asyncio.run(main())
