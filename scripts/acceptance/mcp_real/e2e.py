"""Real MCP servers, step 2: the real MyCoderApp (headless) + the real model + real MCP tools.

M1 time    : the model looks up Shanghai / New York time with MCP tools
M2 git     : the model reads this repo's log / status with git MCP tools (not bash)
M3 fetch   : the model fetches a web page with the fetch MCP tool
M4 thinking: the model uses sequentialthinking (not read-only -> approval prompt)
M5 log check
MCP servers come from the project-level .mycoder.yaml; the user level / project dir of the
app are temp dirs. Prints results only, never the api_key.
"""

import asyncio
import dataclasses
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import paths
from mycoder.command import build_registry
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.mcp import McpManager, load_mcp_config
from mycoder.mcp import manager as manager_mod
from mycoder.permission import PermissionEngine
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt

ROOT = Path(__file__).resolve().parents[3]
SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_mcpe2e_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_mcpe2e_proj_"))
ASKED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def short(text: object, n: int = 220) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "…"


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.3)


async def finish(pilot, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    handled: list = []
    while pilot.app.busy and time.monotonic() < deadline:
        for prompt in pilot.app.query(ApprovalPrompt):
            if prompt.pending and prompt not in handled:
                handled.append(prompt)
                ASKED.append(prompt.plain)
                await pilot.pause(0.1)
                prompt.focus()
                await pilot.press("1")  # allow once
        await pilot.pause(0.05)
    await pilot.pause(0.3)


async def turn(pilot, label: str, text: str) -> tuple[list[str], list[tuple[str, str]], str]:
    """Run one user turn; return (tool names called, (name, result) pairs, final reply)."""
    agent = pilot.app.agent
    start = len(agent.history)
    ASKED.clear()
    t0 = time.monotonic()
    await submit(pilot, text)
    await finish(pilot)
    new = agent.history[start:]
    calls = [c.name for m in new for c in m.tool_calls]
    ids = {c.id: c.name for m in new for c in m.tool_calls}
    results = [(ids.get(m.tool_call_id, "?"), m.content) for m in new if m.role == "tool"]
    reply = new[-1].content if new and new[-1].role == "assistant" else ""
    print(f"{label}  ({time.monotonic() - t0:.1f}s)")
    print(f"    调用的工具: {calls}")
    print(f"    审批弹窗: {len(ASKED)} 次" + (f" {[short(a, 80) for a in ASKED]}" if ASKED else ""))
    for name, content in results:
        print(f"    结果 {name}: {short(content, 140)}")
    print(f"    最终回复: {short(reply, 300)}", flush=True)
    return calls, results, reply


async def flow(cfg, tools, notices) -> None:
    app = MyCoderApp(AppConfig([cfg]), cwd=CWD,
                     permissions=PermissionEngine.load(CWD, home=HOME),
                     commands=build_registry(), extra_tools=tools, notices=notices)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        names = app.agent.registry.names()
        mcp_names = [n for n in names if n.startswith("mcp__")]
        check("MCP 工具注册进 Agent", len(mcp_names) == len(tools), f"{len(mcp_names)} 个")

        calls, res, reply = await turn(
            pilot, "M1 time",
            "请用工具查询现在上海的时间，再把上海时间今天 20:00 换算成纽约时间，用两句话告诉我。")
        check("M1: 调用了 time MCP 工具", any(c.startswith("mcp__time__") for c in calls))
        check("M1: 只读工具未弹审批", ASKED == [])
        check("M1: 回复提到纽约", "纽约" in reply or "New York" in reply)

        calls, res, reply = await turn(
            pilot, "M2 git",
            f"请用 git 相关的 MCP 工具（不要用 bash）查看仓库 {ROOT} 最近 3 条提交和当前状态，"
            "告诉我最新一条提交的标题，以及有多少个未跟踪的文件或目录。")
        check("M2: 调用了 git MCP 工具", any(c.startswith("mcp__git__") for c in calls))
        check("M2: 没有用 bash", "bash" not in calls)
        check("M2: 回复包含 ch15", "ch15" in reply)

        calls, res, reply = await turn(
            pilot, "M3 fetch", "请抓取网页 https://example.com ，告诉我它的标题是什么。")
        check("M3: 调用了 fetch MCP 工具", "mcp__fetch__fetch" in calls)
        check("M3: 抓取结果含 Example Domain",
              any(n == "mcp__fetch__fetch" and "Example Domain" in c for n, c in res))
        check("M3: 回复包含 Example Domain", "Example Domain" in reply)

        calls, res, reply = await turn(
            pilot, "M4 thinking",
            "请使用 sequentialthinking 工具分 3 步思考：如果要给本项目加一个 /cost 命令显示本次会话"
            "花费，应该怎么做。思考完用三句话总结。")
        n = calls.count("mcp__thinking__sequentialthinking")
        check("M4: 调用了 sequentialthinking", n >= 1, f"{n} 次")
        check("M4: 非只读工具弹了审批（并被批准）", len(ASKED) >= 1, f"{len(ASKED)} 次")
        check("M4: 工具调用没有报错",
              all("error" not in c.lower()[:80] for nm, c in res if nm.startswith("mcp__thinking")))


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    print(f"model: {cfg.model}", flush=True)

    manager_mod.connect_timeout = 180.0
    mcp_cfg = load_mcp_config(ROOT, home=HOME)
    manager = McpManager("mcp-real-e2e")
    startup = await manager.start(mcp_cfg)  # same event loop as the app
    for line in startup.notices():
        print("  " + line)
    check("4 个 MCP server 全部连接", len(startup.connected) == 4,
          ", ".join(s.name for s in startup.connected))
    try:
        await flow(cfg, startup.tools, startup.notices())
    except Exception:
        traceback.print_exc()
        check("main: 脚本无异常", False)
    finally:
        await manager.close()

    print("M5 日志检查", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("M5: 日志记录了 MCP 连接", "mcp server" in raw and "connected" in raw)
    check("M5: 日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    for d in (HOME, CWD):
        shutil.rmtree(d, ignore_errors=True)
    sys.exit(1 if failed else 0)


asyncio.run(main())
