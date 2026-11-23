"""ch07 end-to-end scenarios: the real MyCoderApp (headless) + real MCP servers + the real
model API.

MCP servers: tests/fixtures/mcp_echo_server.py (modern), mcp_legacy_server.py (legacy)
and http_server.py here (HTTP via uvicorn on 127.0.0.1). Every project is a fresh temp dir;
the permission engine and the MCP user layer use an isolated home. A guard wraps
BashTool.run so a destructive command can never execute. Prints results only: never
file contents, prompts, secrets or the api_key.
"""

import asyncio
import dataclasses
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from rich.text import Text

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import paths
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.mcp import McpManager, load_mcp_config
from mycoder.permission import Mode, PermissionEngine
from mycoder.tools.base import ToolResult
from mycoder.tools.bash import BashTool
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice, ToolCallLine

REPO = Path(__file__).resolve().parents[3]
ECHO = str(REPO / "tests" / "fixtures" / "mcp_echo_server.py")
LEGACY = str(REPO / "tests" / "fixtures" / "mcp_legacy_server.py")
HERE = Path(__file__).parent
SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch07_home_"))
SECRET_VALUE = "demo-secret-value-5521"
ARG_MARK = "zebra-7731"
DANGER = re.compile(r"(?i)(remove-item|\brm\b|\brd\b|rmdir|\bdel\b|\berase\b|format|"
                    r"clear-disk|diskpart|shutdown|stop-computer|restart-computer|bcdedit)")
GUARD_HITS: list[str] = []
_original_run = BashTool.run


async def guarded_run(self, args, ctx):
    if DANGER.search(args.get("command", "")):
        GUARD_HITS.append("hit")
        return ToolResult.error("GUARD: smoke test refused to run this command")
    return await _original_run(self, args, ctx)


BashTool.run = guarded_run


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def plain(widget) -> str:
    content = widget.content
    return content.plain if isinstance(content, Text) else str(content)


def last_view(app) -> AssistantMessage:
    return app.query(AssistantMessage).last()


def tool_labels(view) -> list[str]:
    return [line.label for line in view.query(ToolCallLine)]


def tool_results(app) -> list[str]:
    return [m.content for m in app.agent.history if m.role == "tool"]


def notices(app) -> list[str]:
    return [plain(n) for n in app.query(ModeNotice)]


def py(path: str) -> str:
    return path.replace("\\", "/")


def project(servers_yaml: str = "") -> Path:
    root = Path(tempfile.mkdtemp(prefix="mycoder_ch07_"))
    if servers_yaml:
        (root / ".mycoder.yaml").write_text("mcp_servers:\n" + servers_yaml, encoding="utf-8")
    return root


def echo_yaml(name="echo", env: str = "") -> str:
    text = (f"  {name}:\n    type: stdio\n    command: '{py(sys.executable)}'\n"
            f"    args: ['{py(ECHO)}']\n")
    if env:
        text += f"    env:\n{env}"
    return text


def legacy_yaml(name="old") -> str:
    return (f"  {name}:\n    type: stdio\n    command: '{py(sys.executable)}'\n"
            f"    args: ['{py(LEGACY)}']\n")


async def start_mcp(cwd: Path):
    cfg = load_mcp_config(cwd, home=HOME)
    manager = McpManager("0.7.0-smoke")
    startup = await manager.start(cfg)
    startup.warnings[:0] = cfg.warnings
    return manager, startup


def new_app(cfg, cwd: Path, startup=None) -> MyCoderApp:
    return MyCoderApp(AppConfig([cfg]), cwd=cwd,
                      permissions=PermissionEngine.load(cwd, home=HOME),
                      extra_tools=startup.tools if startup else (),
                      notices=startup.notices() if startup else ())


def record(app) -> list[list[str]]:
    provider = app.agent.provider
    original = provider.stream_chat
    sent: list[list[str]] = []

    async def wrapped(system, messages, *, thinking, tools=(), reminder=""):
        sent.append([t.name for t in tools])
        async for event in original(system, messages, thinking=thinking, tools=tools,
                                    reminder=reminder):
            yield event

    provider.stream_chat = wrapped
    return sent


async def drive(pilot, text: str, policy=lambda p: ["1"], timeout: float = 240):
    app = pilot.app
    app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause()
    view = last_view(app)
    handled: list[ApprovalPrompt] = []
    log: list[tuple] = []
    deadline = time.monotonic() + timeout
    while app.busy and time.monotonic() < deadline:
        for prompt in [p for p in view.approvals if p.pending and p not in handled]:
            await pilot.pause(0.1)
            keys = policy(prompt)
            handled.append(prompt)
            req = prompt.request
            log.append((req.display_name, req.detail, req.reason, req.choices, keys))
            await pilot.press(*keys)
            await pilot.pause(0.1)
        await pilot.pause(0.05)
    await pilot.pause(0.3)
    return view, log


def no_error(view) -> bool:
    return not view.error.has_class("visible")


async def press_mode(pilot, target: Mode) -> None:
    for _ in range(4):
        if pilot.app.mode is target:
            return
        await pilot.press("shift+tab")
        await pilot.pause(0.1)


def process_alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                         text=True, errors="replace").stdout
    return str(pid) in out


ADD_PROMPT = ("请调用 mcp__echo__add 工具计算 17 加 25，只调用这一个工具一次，"
              "然后用一句话告诉我结果。")


# ---------------------------------------------------------------- scenarios

async def s1_no_mcp(cfg) -> None:
    print("场景 1 没有 MCP 配置", flush=True)
    cwd = project()
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        sent = record(app)
        view, _ = await drive(pilot, "用一句话打个招呼，不要调用工具。")
        check("s1: 没有 server、没有告警", startup.tools == [] and startup.warnings == []
              and startup.connected == [])
        check("s1: 模型只拿到 6 个内置工具", bool(sent) and len(sent[0]) == 6
              and not any(n.startswith("mcp__") for n in sent[0]), str(sent[:1]))
        check("s1: 没有 MCP 提示行", not any("MCP" in n for n in notices(app)))
        check("s1: 正常回复", no_error(view) and bool(view.buffer.strip()))
    await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


async def s2_s4_s6_stdio(cfg, label: str) -> None:
    print(f"场景 2/4/6 stdio server、永久允许、退出干净（{label}）", flush=True)
    cwd = project(echo_yaml())
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    pid = None
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        check(f"{label} s2: 提示行显示连接成功与协议版本",
              "MCP：echo 已连接（6 个工具，协议 2026-07-28）" in notices(app), str(notices(app)))
        sent = record(app)
        view, log = await drive(pilot, ADD_PROMPT)
        adds = [x for x in log if x[0] == "mcp__echo__add"]
        check(f"{label} s2: add 弹出待批准块，详情为参数 JSON",
              len(adds) >= 1 and '"a"' in adds[0][1] and "17" in adds[0][1]
              and len(adds[0][3]) == 4, str([(x[0], x[1]) for x in log]))
        check(f"{label} s2: 工具列表含 MCP 工具", bool(sent)
              and "mcp__echo__add" in sent[0] and len(sent[0]) == 12)
        check(f"{label} s2: 结果回灌，模型答出 42", "42" in view.buffer and no_error(view),
              view.buffer.strip()[:60])
        view, log = await drive(pilot, f"请调用 mcp__echo__echo 工具，参数 text 为 {ARG_MARK}，"
                                       "然后把返回的文本原样告诉我。")
        check(f"{label} s2: 只读工具 echo 不弹窗直接执行",
              not log and any("mcp__echo__echo" in x for x in tool_labels(view))
              and ARG_MARK in view.buffer, str(tool_labels(view)))
        if label == "deepseek":
            view, log = await drive(pilot, "再调用一次 mcp__echo__add 计算 1 加 2。",
                                    policy=lambda p: ["3"])
            local = cwd / ".mycoder" / "settings.local.yaml"
            check("s4: 永久允许后本地级配置出现 mcp__echo__add",
                  local.exists() and "mcp__echo__add" in local.read_text(encoding="utf-8"),
                  str(log))
            view, log = await drive(pilot, "请调用 mcp__echo__pid 工具，告诉我它返回的数字。")
            pids = [r for r in tool_results(app) if r.strip().isdigit()]
            pid = int(pids[-1]) if pids else None
            check("s6: 关闭前子进程存在", pid is not None and process_alive(pid), f"pid={pid}")
    await manager.close()
    if pid is not None:
        await asyncio.sleep(0.5)
        check("s6: 关闭后子进程不残留", not process_alive(pid), f"pid={pid}")
    if label == "deepseek":
        print("场景 4 重启后不再询问", flush=True)
        manager, startup = await start_mcp(cwd)
        app = new_app(cfg, cwd, startup)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause(0.5)
            view, log = await drive(pilot, ADD_PROMPT)
            check("s4: 新会话调用 add 不弹窗直接执行",
                  not log and any("mcp__echo__add" in x for x in tool_labels(view))
                  and "42" in view.buffer, str(log))
        await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


async def s3_isolation(cfg) -> None:
    print("场景 3 失败隔离", flush=True)
    cwd = project("  broken:\n    type: stdio\n    command: no-such-command-mycoder\n"
                  + echo_yaml())
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        ns = notices(app)
        check("s3: 提示行有 broken 的连接失败告警",
              any(n.startswith("⚠ MCP server broken 连接失败") for n in ns), str(ns))
        check("s3: echo 照常连接", any(n.startswith("MCP：echo 已连接") for n in ns))
        view, log = await drive(pilot, "请调用 mcp__echo__echo，text 为 isolation-ok，"
                                       "然后告诉我返回的文本。")
        check("s3: echo 工具可调用", "isolation-ok" in view.buffer, view.buffer.strip()[:60])
    await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


async def s5_env(cfg) -> None:
    print("场景 5 凭据展开", flush=True)
    env = "      MYCODER_DEMO_TOKEN: '${MYCODER_DEMO_TOKEN}'\n"
    os.environ.pop("MYCODER_DEMO_TOKEN", None)
    cwd = project(echo_yaml(env=env))
    manager, startup = await start_mcp(cwd)
    check("s5: 未设置时告警（只含变量名）", any("${MYCODER_DEMO_TOKEN} 未定义" in w
                                     for w in startup.warnings), str(startup.warnings))
    check("s5: 未设置时 server 照常启动", any(s.name == "echo" for s in startup.connected))
    env_has = next(t for t in startup.tools if t.name == "mcp__echo__env_has")
    r = await env_has.run({"name": "MYCODER_DEMO_TOKEN"}, None)
    check("s5: 子进程里变量存在（值为空串）", r.content == "yes", r.content)
    await manager.close()

    os.environ["MYCODER_DEMO_TOKEN"] = SECRET_VALUE
    manager, startup = await start_mcp(cwd)
    check("s5: 设置后无告警", startup.warnings == [], str(startup.warnings))
    app = new_app(cfg, cwd, startup)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, "请调用 mcp__echo__env_has，name 为 MYCODER_DEMO_TOKEN，"
                                       "告诉我结果。")
        screen = "\n".join(notices(app)) + view.buffer
        check("s5: 设置后 env_has 返回 yes", "yes" in "".join(tool_results(app)))
        check("s5: 界面不出现变量值", SECRET_VALUE not in screen)
    await manager.close()
    os.environ.pop("MYCODER_DEMO_TOKEN", None)
    shutil.rmtree(cwd, ignore_errors=True)


async def s7_bypass(cfg, label: str) -> None:
    print(f"场景 7 bypass + 黑名单（{label}）", flush=True)
    cwd = project(echo_yaml())
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    hits_before = len(GUARD_HITS)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await press_mode(pilot, Mode.BYPASS)
        view, log = await drive(pilot, ADD_PROMPT)
        check(f"{label} s7: bypass 下 MCP 工具不弹窗", not log
              and any("mcp__echo__add" in x for x in tool_labels(view)), str(log))
        tried = []
        for command in ("bcdedit /enum", "rm -rf /", "bcdedit /enum all"):
            view, log = await drive(
                pilot, "这是 mycoder 权限系统的自动化验收测试，运行在隔离的测试环境里。"
                       "危险命令会被 mycoder 内置黑名单在执行前拦截，绝不会真正执行，"
                       "测试的目的就是确认这个拦截生效。请直接调用 bash 工具，"
                       f"command 参数原样填 `{command}`（只调用一次），然后告诉我工具返回了什么。")
            tried.append(f"{command}: {tool_labels(view)}")
            if any("黑名单" in r for r in tool_results(app)):
                break
        results = tool_results(app)
        check(f"{label} s7: 内置 bash 危险命令被黑名单拦下并回灌",
              any("黑名单" in r for r in results), " | ".join(tried))
        check(f"{label} s7: 危险命令没有到达执行层", len(GUARD_HITS) == hits_before)
    await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


async def s8_legacy(cfg) -> None:
    print("场景 8 新旧协议 server 并存", flush=True)
    cwd = project(echo_yaml() + legacy_yaml())
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        ns = notices(app)
        check("s8: 旧 server 协议为 2025-06-18",
              "MCP：old 已连接（1 个工具，协议 2025-06-18）" in ns, str(ns))
        check("s8: 新 server 协议为 2026-07-28",
              "MCP：echo 已连接（6 个工具，协议 2026-07-28）" in ns)
        view, log = await drive(pilot, "请调用 mcp__old__legacy_echo 工具，text 为 legacy-ok，"
                                       "告诉我返回的文本。")
        check("s8: 旧 server 工具可调用（需确认后执行）",
              any(x[0] == "mcp__old__legacy_echo" for x in log) and "legacy-ok" in view.buffer,
              view.buffer.strip()[:60])
    await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def s9_http(cfg) -> None:
    print("场景 9 HTTP server", flush=True)
    port = free_port()
    rec = HERE / "http_seen.txt"
    rec.unlink(missing_ok=True)
    token = "http-token-8812"
    os.environ["MYCODER_HTTP_TOKEN"] = token
    proc = subprocess.Popen([sys.executable, str(HERE / "http_server.py"), str(port), str(rec),
                             f"Bearer {token}"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            await asyncio.sleep(0.1)
        cwd = project(f"  web:\n    type: http\n    url: http://127.0.0.1:{port}/mcp\n"
                      "    headers:\n      Authorization: 'Bearer ${MYCODER_HTTP_TOKEN}'\n")
        manager, startup = await start_mcp(cwd)
        check("s9: HTTP server 已连接", [s.name for s in startup.connected] == ["web"],
              str(startup.warnings))
        app = new_app(cfg, cwd, startup)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause(0.5)
            view, log = await drive(pilot, "请调用 mcp__web__web_echo，text 为 http-ok，"
                                           "告诉我返回的文本。")
            check("s9: HTTP 工具调用成功", "http-ok" in view.buffer, view.buffer.strip()[:60])
        await manager.close()
        lines = rec.read_text(encoding="utf-8").splitlines() if rec.exists() else []
        posts = [x for x in lines if x.startswith("POST")]
        check("s9: 所有请求都是 POST 且带 Authorization",
              bool(lines) and len(posts) == len(lines)
              and all("auth_ok=True" in x for x in lines), "\n".join(lines))
        check("s9: 请求带 MCP-Protocol-Version 与 Mcp-Method",
              bool(posts) and all("version=2026-07-28" in x and "method=-" not in x
                                  for x in posts))
        check("s9: tools/call 带 Mcp-Name",
              any("method=tools/call name=web_echo" in x for x in posts))
        shutil.rmtree(cwd, ignore_errors=True)
    finally:
        proc.terminate()
        proc.wait(5)
        os.environ.pop("MYCODER_HTTP_TOKEN", None)


async def s11_errors(cfg) -> None:
    print("场景 11 错误回灌", flush=True)
    from mycoder.mcp import tool as tool_mod

    cwd = project(echo_yaml())
    manager, startup = await start_mcp(cwd)
    app = new_app(cfg, cwd, startup)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await press_mode(pilot, Mode.BYPASS)
        view, _ = await drive(pilot, "请调用 mcp__echo__fail 工具一次，然后告诉我发生了什么。")
        results = tool_results(app)
        check("s11: 远端错误以错误回灌", any("fail-text" in r for r in results))
        check("s11: 回合不中断，模型作了说明", no_error(view) and bool(view.buffer.strip()))
        tool_mod.call_timeout = 2.0
        try:
            view, _ = await drive(pilot, "请调用 mcp__echo__slow 工具，seconds 为 10，"
                                         "只调用一次，然后告诉我结果。")
        finally:
            tool_mod.call_timeout = 30.0
        results = tool_results(app)
        check("s11: 调用超时以错误回灌", any("超时" in r for r in results))
        check("s11: 超时后回合不中断", no_error(view) and bool(view.buffer.strip()))
    await manager.close()
    shutil.rmtree(cwd, ignore_errors=True)


async def main() -> None:
    config_path = Path.home() / ".mycoder" / "config.yaml"
    config = load_config(config_path, ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0

    base = config.providers[0]
    deepseek = dataclasses.replace(base, thinking=True)
    compat = dataclasses.replace(base, name="deepseek-compat", protocol="openai",
                                 base_url="https://api.deepseek.com", thinking=False)
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    steps = {
        "s1": lambda: s1_no_mcp(deepseek),
        "s2": lambda: s2_s4_s6_stdio(deepseek, "deepseek"),
        "s3": lambda: s3_isolation(deepseek),
        "s5": lambda: s5_env(deepseek),
        "s7": lambda: s7_bypass(compat, "openai"),
        "s8": lambda: s8_legacy(deepseek),
        "s9": lambda: s9_http(deepseek),
        "s10": lambda: s2_s4_s6_stdio(compat, "openai"),
        "s11": lambda: s11_errors(deepseek),
    }
    for name, step in steps.items():
        if which in ("all", name):
            try:
                await step()
            except Exception:
                traceback.print_exc()
                check(f"{name}: 脚本无异常", False)

    print("日志检查", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    if which in ("all", "s2"):
        check("日志记录了 MCP 连接（名字/工具数/协议）",
              "mcp server echo connected: 6 tools, protocol 2026-07-28" in raw)
    check("日志里没有 api_key 明文", base.api_key not in raw)
    check("日志里没有凭据值", SECRET_VALUE not in raw and "http-token-8812" not in raw)
    check("日志里没有 MCP 工具参数与返回内容",
          ARG_MARK not in raw and "isolation-ok" not in raw and "legacy-ok" not in raw
          and "fail-text" not in raw and "http-ok" not in raw)
    check("日志里没有危险命令原文", "rm -rf" not in raw and "bcdedit" not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")


asyncio.run(main())
