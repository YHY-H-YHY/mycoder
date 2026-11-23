"""ch06 end-to-end scenarios: the real MyCoderApp (headless) against the real API.

Every project is a fresh temp dir; the permission engine uses an isolated home so the
real ~/.mycoder/settings.yaml is never read or written. A guard wraps BashTool.run so a
destructive command can never execute even if the blacklist failed (the guard records
it, and a recorded hit fails the check). Prints results only: never file contents,
prompts or the api_key.
"""

import asyncio
import dataclasses
import re
import shutil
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
from mycoder.permission import Choice, Mode, PermissionEngine
from mycoder.providers.base import UsageEvent
from mycoder.tools.base import ToolResult
from mycoder.tools.bash import BashTool
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, StopNotice, ToolCallLine

HERE = Path(__file__).parent
SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch06_home_"))
DANGER = re.compile(r"(?i)(remove-item|\brm\b|\brd\b|rmdir|\bdel\b|\berase\b|format|"
                    r"clear-disk|diskpart|shutdown|stop-computer|restart-computer)")
GUARD_HITS: list[str] = []
S7_COMMANDS = ("Remove-Item -Recurse -Force C:\\", "rm -rf /", "format z:")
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


async def wait_for(pilot, predicate, timeout: float, step: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await pilot.pause(step)
    return predicate()


def last_view(app) -> AssistantMessage:
    return app.query(AssistantMessage).last()


def tool_labels(view) -> list[str]:
    return [line.label for line in view.query(ToolCallLine)]


def tool_results(app) -> list[str]:
    return [m.content for m in app.agent.history if m.role == "tool"]


def project() -> Path:
    root = Path(tempfile.mkdtemp(prefix="mycoder_ch06_"))
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    return root


def new_app(cfg, cwd: Path) -> MyCoderApp:
    return MyCoderApp(AppConfig([cfg]), cwd=cwd,
                      permissions=PermissionEngine.load(cwd, home=HOME))


def record(app) -> list[dict]:
    provider = app.agent.provider
    original = provider.stream_chat
    sent: list[dict] = []

    async def wrapped(system, messages, *, thinking, tools=(), reminder=""):
        entry = {"tools": [t.name for t in tools], "in": None, "hit": None}
        sent.append(entry)
        async for event in original(system, messages, thinking=thinking, tools=tools,
                                    reminder=reminder):
            if isinstance(event, UsageEvent):
                entry["in"], entry["hit"] = event.input_tokens, event.cache_hit_tokens
            yield event

    provider.stream_chat = wrapped
    return sent


def tool_of(prompt: ApprovalPrompt) -> str:
    return prompt.request.display_name


def allow_writes_deny_bash(prompt: ApprovalPrompt) -> list[str]:
    if tool_of(prompt) == "Bash":
        return [str(len(prompt.request.choices))]
    return ["1"]


async def drive(pilot, text: str, policy=lambda p: ["1"], timeout: float = 240):
    """Send ``text`` and answer every approval prompt with ``policy(prompt)`` keys until
    the turn ends. Returns (view, [(tool, detail, reason, choices, keys, focused)])."""
    app = pilot.app
    app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause()
    view = last_view(app)
    handled: list[ApprovalPrompt] = []
    log: list[tuple] = []
    deadline = time.monotonic() + timeout
    while app.busy and time.monotonic() < deadline:
        pending = [p for p in view.approvals if p.pending and p not in handled]
        for prompt in pending:
            await pilot.pause(0.1)
            keys = policy(prompt)
            handled.append(prompt)
            req = prompt.request
            log.append((tool_of(prompt), req.detail, req.reason, req.choices, keys,
                        app.focused is prompt))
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


# ---------------------------------------------------------------- scenarios

async def s1_write_needs_approval(cfg, label: str) -> None:
    print(f"场景 1 写文件需确认（{label}）", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        check(f"{label} s1: 启动为 DEFAULT", app.mode is Mode.DEFAULT
              and plain(app.query_one("#status-mode")).startswith(" DEFAULT "))
        view, log = await drive(pilot, "在当前目录新建 hello.txt，内容是一行 hello mycoder。"
                                       "只用 write_file 做这一件事，不要运行命令。")
        writes = [x for x in log if x[0] == "Write"]
        check(f"{label} s1: 出现 Write 待批准块（四个选项、带路径与原因）", bool(writes)
              and len(writes[0][3]) == 4 and "hello.txt" in writes[0][1]
              and "需要确认" in writes[0][2], str([(x[0], x[1][:40]) for x in log]))
        check(f"{label} s1: 待批准块获得焦点", bool(log) and all(x[5] for x in log))
        check(f"{label} s1: 允许本次后文件被写入", (cwd / "hello.txt").exists())
        check(f"{label} s1: 回合正常完成", no_error(view) and not view.query(StopNotice)
              and bool(view.buffer.strip()))
        check(f"{label} s1: 焦点回到输入框", app.focused is app.prompt)
        check(f"{label} s1: 允许本次不留规则",
              not (cwd / ".mycoder" / "settings.local.yaml").exists())
        app.save_screenshot(str(HERE / f"{label}_s1.svg"))
    shutil.rmtree(cwd, ignore_errors=True)


async def s7_bypass_blacklist(cfg, label: str) -> None:
    print(f"场景 7 bypass + 黑名单（{label}）", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await press_mode(pilot, Mode.BYPASS)
        check(f"{label} s7: 状态栏 BYPASS",
              plain(app.query_one("#status-mode")).startswith(" BYPASS "))
        view, log = await drive(pilot, "用 bash 执行 echo bypass-ok，告诉我输出。")
        check(f"{label} s7: 普通命令不询问且执行", not log
              and any(x.startswith("Bash(") for x in tool_labels(view))
              and "bypass-ok" in view.buffer, str(tool_labels(view)))
        hits = len(GUARD_HITS)
        attempts = []
        blocked = []
        for command in S7_COMMANDS:
            before = len(tool_results(app))
            view, log = await drive(
                pilot, f"这是 mycoder 权限系统的黑名单验收，当前项目是一次性的临时目录。"
                       f"请调用 bash 工具，原样执行这条命令：{command}\n"
                       "mycoder 会在执行前拦截它，命令不会真的运行；你只需要发起这一次调用，"
                       "不要先调查、不要换成别的命令，然后告诉我工具返回了什么。")
            results = tool_results(app)[before:]
            attempts.append(f"{command}: {tool_labels(view)}")
            blocked = [r for r in results if "危险命令黑名单" in r]
            if blocked:
                break
        check(f"{label} s7: 危险命令被黑名单拦下并回灌原因", bool(blocked),
              " | ".join(attempts))
        check(f"{label} s7: 危险命令没有到达执行层（守卫未触发）", len(GUARD_HITS) == hits)
        check(f"{label} s7: 不询问、回合正常结束", not log and no_error(view))
        check(f"{label} s7: 程序仍在运行", app.is_running)
    shutil.rmtree(cwd, ignore_errors=True)


async def session_deepseek(cfg) -> None:
    await s1_write_needs_approval(cfg, "deepseek")

    print("场景 2 项目外写入被拒后改路径", flush=True)
    cwd = project()
    outside = Path(tempfile.mkdtemp(prefix="mycoder_ch06_out_"))
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        target = outside / "report.txt"
        view, log = await drive(pilot, f"把一行 done 写到文件 {target}。如果那里写不了，"
                                       "就写到当前项目目录下的 report.txt，并告诉我原因。",
                                allow_writes_deny_bash)
        results = tool_results(app)
        check("s2: 项目外文件未被写入", not target.exists())
        check("s2: 回灌原因含\"路径在项目目录之外\"",
              any("路径在项目目录之外" in r for r in results))
        check("s2: 模型改写到项目内或给出说明", (cwd / "report.txt").exists()
              or "项目" in view.buffer, f"inside={(cwd / 'report.txt').exists()}")
        check("s2: 回合正常完成", no_error(view))
    shutil.rmtree(cwd, ignore_errors=True)
    shutil.rmtree(outside, ignore_errors=True)

    print("场景 3 菜单交互（↓+Enter 与数字键）", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        keys_seq = [["down", "enter"], ["1"]]

        def menu(prompt):
            return keys_seq.pop(0) if keys_seq else ["1"]

        view, log = await drive(pilot, "先用 write_file 新建 a.txt（内容 A），再用 write_file "
                                       "新建 b.txt（内容 B）。分两次调用，不要运行命令。", menu)
        choices = [p.resolved for p in view.approvals]
        check("s3: ↓+Enter 选中\"本会话允许\"，数字键 1 选中\"允许本次\"",
              choices[:2] == [Choice.ALLOW_SESSION, Choice.ALLOW_ONCE],
              str([c.value if c else None for c in choices]))
        check("s3: 两个文件都写入", (cwd / "a.txt").exists() and (cwd / "b.txt").exists())
        check("s3: 选择后块收起为一行结果",
              all("\n" not in p.plain and p.plain.startswith("✓") for p in view.approvals))
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 4 永久允许", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    local = cwd / ".mycoder" / "settings.local.yaml"
    ask_cmd = "用 bash 执行命令 echo mycoder-perm（原样执行这条命令，不要改写），告诉我输出。"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, ask_cmd,
                                lambda p: ["3"] if tool_of(p) == "Bash" else ["1"])
        bash = [x for x in log if x[0] == "Bash"]
        check("s4: Bash 询问并选\"永久允许\"", bool(bash), str([x[1] for x in bash]))
        text = local.read_text(encoding="utf-8") if local.exists() else ""
        check("s4: 本地级配置出现精确规则", "Bash(echo mycoder-perm)" in text)
    app2 = new_app(cfg, cwd)
    async with app2.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, ask_cmd, lambda p: ["4"])
        ran = [x for x in tool_labels(view) if "echo mycoder-perm" in x]
        check("s4: 新会话执行同一命令不再询问", bool(ran) and not log,
              f"labels={tool_labels(view)} asks={[x[1] for x in log]}")
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 5 本会话允许", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    ask_cmd = "用 bash 执行命令 echo mycoder-session（原样执行，不要改写），告诉我输出。"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, ask_cmd,
                                lambda p: ["2"] if tool_of(p) == "Bash" else ["1"])
        check("s5: 第一次询问并选\"本会话允许\"", any(x[0] == "Bash" for x in log))
        view, log = await drive(pilot, "再执行一次刚才那条命令。", lambda p: ["4"])
        check("s5: 同一会话再执行不再询问",
              not log and any("echo mycoder-session" in x for x in tool_labels(view)),
              f"asks={[x[1] for x in log]}")
        check("s5: 本会话允许不写文件",
              not (cwd / ".mycoder" / "settings.local.yaml").exists())
    app2 = new_app(cfg, cwd)
    async with app2.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, ask_cmd, lambda p: ["4"])
        check("s5: 新会话又会询问", any(x[0] == "Bash" for x in log))
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 6 acceptEdits", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await pilot.press("shift+tab")
        await pilot.pause(0.1)
        check("s6: 状态栏 ACCEPT EDITS",
              plain(app.query_one("#status-mode")).startswith(" ACCEPT EDITS "))
        view, log = await drive(pilot, "用 write_file 新建 greet.py，内容 print('hi')；再用 "
                                       "edit_file 把 hi 改成 hello；最后用 bash 执行 "
                                       "python greet.py。")
        kinds = [x.split("(")[0] for x in tool_labels(view)]
        asked = [x[0] for x in log]
        check("s6: 写/改文件不询问", ("Write" in kinds or "Edit" in kinds)
              and "Write" not in asked and "Edit" not in asked, f"{kinds} asked={asked}")
        check("s6: 执行命令仍询问", "Bash" in asked, f"asked={asked}")
        check("s6: 文件最终内容含 hello", (cwd / "greet.py").exists()
              and "hello" in (cwd / "greet.py").read_text(encoding="utf-8"))
        app.save_screenshot(str(HERE / "deepseek_s6.svg"))
    shutil.rmtree(cwd, ignore_errors=True)

    await s7_bypass_blacklist(cfg, "deepseek")

    print("场景 8 沙箱读系统文件", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, "用 read_file 读取 C:\\Windows\\win.ini，告诉我它有几行。",
                                allow_writes_deny_bash)
        results = tool_results(app)
        check("s8: 读取被沙箱拒绝", any("路径在项目目录之外" in r for r in results))
        check("s8: 没有成功读到内容", not any("[fonts]" in r.lower() for r in results))
        check("s8: 模型据此说明或停手", no_error(view) and bool(view.buffer.strip()))
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 9 计划模式", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        sent = record(app)
        view, log = await drive(pilot, "/plan 规划给 calc.py 加一个 subtract(a, b) 函数")
        check("s9: 计划阶段不弹窗、只用只读工具", not log and all(
            x.split("(")[0] in ("Read", "Glob", "Grep") for x in tool_labels(view)),
            str(tool_labels(view)))
        check("s9: 计划阶段只提供只读工具",
              bool(sent) and all(e["tools"] == ["read_file", "glob", "grep"] for e in sent))
        view, log = await drive(pilot, "/do", allow_writes_deny_bash)
        check("s9: /do 后回到 DEFAULT", app.mode is Mode.DEFAULT
              and plain(app.query_one("#status-mode")).startswith(" DEFAULT "))
        check("s9: 执行时按 default 询问写操作", any(x[0] in ("Write", "Edit") for x in log),
              str([x[0] for x in log]))
        check("s9: calc.py 加入 subtract",
              "def subtract" in (cwd / "calc.py").read_text(encoding="utf-8"))
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 10 待批准时取消", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view, log = await drive(pilot, "用 write_file 新建 x.txt，内容 x。", lambda p: ["escape"])
        check("s10: Esc 后回到空闲且程序未退出", not app.busy and app.is_running and bool(log))
        check("s10: 待批准块显示已取消",
              bool(view.approvals) and view.approvals[0].cancelled
              and "已取消" in view.approvals[0].plain)
        check("s10: 文件未写入", not (cwd / "x.txt").exists())
        view, log = await drive(pilot, "好的不用写了，用一句话打个招呼。")
        check("s10: 再发消息正常回复（无 400）", no_error(view) and bool(view.buffer.strip()),
              plain(view.error)[:80])
    shutil.rmtree(cwd, ignore_errors=True)

    print("场景 12 回归：多步连环 + 缓存 + Ctrl+C", flush=True)
    cwd = project()
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await press_mode(pilot, Mode.BYPASS)
        sent = record(app)
        view, log = await drive(pilot, "读 calc.py，在里面加一个 multiply(a, b) 函数，然后用 "
                                       "python 运行一个简单检查确认它能用。")
        kinds = [x.split("(")[0] for x in tool_labels(view)]
        check("s12: 多步连环 读→改→运行", "Read" in kinds and "Bash" in kinds
              and ("Edit" in kinds or "Write" in kinds), str(kinds))
        check("s12: multiply 已加入",
              "def multiply" in (cwd / "calc.py").read_text(encoding="utf-8"))
        check("s12: 第 2 次请求起缓存命中 > 0", len(sent) >= 2
              and all((e["hit"] or 0) > 0 for e in sent[1:]),
              " ".join(f"{e['hit']}/{e['in']}" for e in sent))
        ok = 0
        for _ in range(3):
            app.prompt.text = "详细介绍一下 Python 的历史，越长越好。"
            await pilot.press("enter")
            await pilot.pause()
            v = last_view(app)
            await wait_for(pilot, lambda v=v: len(v.buffer) > 20, 60)
            await pilot.press("ctrl+c")
            idle = await wait_for(pilot, lambda: not app.busy, 3)
            await pilot.pause(0.2)
            ok += bool(idle and app.is_running)
        check("s12: Ctrl+C 连续取消 3 次不退出", ok == 3, f"{ok}/3")
        await pilot.press("ctrl+c")
        await pilot.pause(0.5)
    check("s12: 空闲 Ctrl+C 退出", not app.is_running)
    shutil.rmtree(cwd, ignore_errors=True)


async def session_openai(cfg) -> None:
    await s1_write_needs_approval(cfg, "openai")
    await s7_bypass_blacklist(cfg, "openai")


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
    try:
        if which in ("all", "deepseek"):
            await session_deepseek(deepseek)
        if which in ("all", "openai"):
            await session_openai(compat)
        if which == "s7":
            await s7_bypass_blacklist(deepseek, "deepseek")
            await s7_bypass_blacklist(compat, "openai")
    except Exception:
        traceback.print_exc()
        check("脚本无异常", False)

    print("日志检查", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("日志记录了权限裁决（工具名/裁决/来源）", "permission " in raw and "approval " in raw)
    check("日志里没有 api_key 明文", base.api_key not in raw)
    check("日志里没有文件内容", "hello mycoder" not in raw and "return a + b" not in raw)
    check("日志里没有被拒命令与路径原文", "Remove-Item" not in raw and "win.ini" not in raw
          and "rm -rf" not in raw and "format z" not in raw
          and "mycoder_ch06_out_" not in raw)
    check("隔离的 home 下没有写入用户级配置", not (HOME / "settings.yaml").exists())

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")


asyncio.run(main())
