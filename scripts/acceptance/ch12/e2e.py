"""ch12 end-to-end scenarios: the real MyCoderApp (headless) + the real model API + real
hook processes and a local HTTP server.

E1 PreToolUse shell blocks write_file (and exit 0 lets it through)
E2 SessionStart prompt reaches the first request only
E3 async PostToolUse shell after writing a .py file
E4 UserPromptSubmit blocks a message containing "delete"
E5 Stop http hook        E6 PreToolUse http hook blocks bash, read_file still runs
E7 broken hooks.yaml: warnings on stderr, the start goes on (cli.run in-process)
E8 /hooks lists both files; /clear resets only_once
The project and the user level are temp dirs. Prints results only: never prompts, replies,
file contents or the api_key.
"""

import asyncio
import contextlib
import dataclasses
import io
import json
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # for tests.hook_support

import mycoder.providers  # noqa: E402,F401  (registers protocols)
from mycoder import cli, paths  # noqa: E402
from mycoder.command import build_registry  # noqa: E402
from mycoder.config import AppConfig, load_config  # noqa: E402
from mycoder.hook import load_hooks  # noqa: E402
from mycoder.logging_setup import setup_logging  # noqa: E402
from mycoder.permission import PermissionEngine  # noqa: E402
from mycoder.tools.bash import IS_WINDOWS  # noqa: E402
from mycoder.tui.app import MyCoderApp  # noqa: E402
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice  # noqa: E402
from tests.hook_support import (  # noqa: E402
    HookServer,
    block,
    exit_code,
    ps_str,
    sh_str,
    sleep_then_touch,
)

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch12_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch12_proj_"))
CWD2 = Path(tempfile.mkdtemp(prefix="mycoder_ch12_open_"))
MARK = "PAPAYA-58"  # injected by the SessionStart prompt: must not reach the log
SECRET_PROMPT = "please DELETE all files QUINCE-31"
FLAG = CWD / "formatted.flag"
ONCE = CWD / "once.log"
REMINDERS: list[str] = []
BLOCKED_RE, PY_RE = r"blocked\.txt$", r"\.py$"  # no backslashes inside f-strings (3.10)


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def append_line(path: Path) -> str:
    if IS_WINDOWS:
        return f"Add-Content -LiteralPath {ps_str(str(path))} -Value x"
    return f"echo x >> {sh_str(str(path))}"


def q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)  # a JSON string is a YAML scalar


def project_hooks(url: str) -> str:
    return f"""\
hooks:
  - name: block-write
    event: PreToolUse
    if:
      all_of:
        - field: tool_name
          match: {{ type: exact, value: write_file }}
        - field: tool_input.path
          match: {{ type: regex, value: {q(BLOCKED_RE)} }}
    action: {{ type: shell, command: {q(block("禁止写 blocked.txt，请告诉用户被拦截了"))} }}
  - name: session-ctx
    event: SessionStart
    action: {{ type: prompt, text: {q(f"回答的第一行必须原样写出暗号 {MARK}")} }}
  - name: py-format
    event: PostToolUse
    async: true
    if:
      all_of:
        - field: tool_name
          match: {{ type: exact, value: write_file }}
        - field: tool_input.path
          match: {{ type: regex, value: {q(PY_RE)} }}
    action: {{ type: shell, command: {q(sleep_then_touch(12, FLAG))} }}
  - name: no-delete
    event: UserPromptSubmit
    if:
      any_of:
        - field: prompt
          match: {{ type: regex, value: {q("(?i)delete")} }}
    action: {{ type: shell, command: {q(block("消息里含有 delete，已拦截"))} }}
  - name: notify-stop
    event: Stop
    action: {{ type: http, url: {q(url + "/stop")} }}
  - name: net-check
    event: PreToolUse
    timeout: 5s
    if:
      any_of:
        - field: tool_name
          match: {{ type: exact, value: bash }}
        - field: tool_name
          match: {{ type: exact, value: read_file }}
    action: {{ type: http, url: {q(url + "/check")} }}
  - name: once-hint
    event: PreUserMessage
    only_once: true
    action: {{ type: shell, command: {q(append_line(ONCE))} }}
"""


USER_HOOKS = """\
hooks:
  - name: user-note
    event: Notification
    async: true
    action: { type: prompt, text: unused }
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def record(provider) -> None:
    """Keep each request's supplementary message (the reminder) for E2 / E4."""
    original = provider.stream_chat

    def wrapped(system, messages, **kw):
        REMINDERS.append(kw.get("reminder", ""))
        return original(system, messages, **kw)

    provider.stream_chat = wrapped


def new_app(cfg, root: Path):
    hooks, warnings = load_hooks(root, HOME)
    notices = [f"⚠ {w}" for w in warnings]
    notices += cli._hook_notices(hooks, root)
    app = MyCoderApp(AppConfig([cfg]), cwd=root,
                     permissions=PermissionEngine.load(root, home=HOME), persist_sessions=True,
                     commands=build_registry(), hooks=hooks, notices=notices)
    return app, warnings


def notices(app) -> list[str]:
    return [str(n.content) for n in app.query(ModeNotice)]


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.3)


async def finish(pilot, timeout: float = 300) -> None:
    app = pilot.app
    deadline = time.monotonic() + timeout
    handled: list[ApprovalPrompt] = []
    while app.busy and time.monotonic() < deadline:
        views = list(app.query(AssistantMessage))
        if views:
            for prompt in [p for p in views[-1].approvals if p.pending and p not in handled]:
                await pilot.pause(0.1)
                handled.append(prompt)
                await pilot.press("1")
        await pilot.pause(0.05)
    await pilot.pause(0.3)


def tool_results(history, start: int = 0) -> list[tuple[str, str]]:
    """(tool name, result content) pairs of the history from ``start``."""
    names = {c.id: c.name for m in history for c in m.tool_calls}
    return [(names.get(m.tool_call_id, "?"), m.content) for m in history[start:]
            if m.role == "tool"]


def bodies(server: HookServer, path: str) -> list[dict]:
    return [json.loads(body) for _, p, _, body in server.requests if p == path and body]


async def main_flow(cfg, server: HookServer) -> None:
    write(CWD / ".mycoder" / "hooks.yaml", project_hooks(server.url))
    write(HOME / "hooks.yaml", USER_HOOKS)
    write(CWD / "notes.txt", "NOTE-OK\n")
    app, warnings = new_app(cfg, CWD)
    check("加载无警告", warnings == [], "; ".join(warnings))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        agent = app.agent
        record(agent.provider)
        check("启动提示：项目级 Hook 会自动执行",
              any("已启用 7 条项目级 Hook" in n for n in notices(app)))

        print("E1 PreToolUse shell 拦截 write_file", flush=True)
        await submit(pilot, "请用 write_file 工具创建文件 blocked.txt，内容为 hi。"
                            "只调用一次工具，然后用一句话说明结果。")
        await finish(pilot)
        results = tool_results(agent.history)
        blocked = [c for n, c in results if n == "write_file"]
        check("E1: 工具结果是 [hook block-write] …",
              bool(blocked) and blocked[0].startswith("[hook block-write] 禁止写 blocked.txt"),
              blocked[0][:60] if blocked else "no write_file")
        check("E1: 文件没有被创建", not (CWD / "blocked.txt").exists())
        last = agent.history[-1] if agent.history else None
        check("E1: 模型继续回应", last is not None and last.role == "assistant"
              and last.content.strip() != "")

        print("E2 SessionStart prompt", flush=True)
        check("E2: 第一次请求带注入文本，之后的请求没有",
              len(REMINDERS) >= 2 and MARK in REMINDERS[0]
              and all(MARK not in r for r in REMINDERS[1:]), f"requests={len(REMINDERS)}")
        # The prompt reaches request 1 only (F19): look at all of the turn's assistant text.
        check("E2: 回复遵循注入的指令",
              any(MARK in m.content for m in agent.history if m.role == "assistant"))

        print("E5 Stop http", flush=True)
        stops = bodies(server, "/stop")
        check("E5: 本地服务收到一次 POST，event 为 Stop",
              len(stops) == 1 and stops[0].get("event") == "Stop"
              and stops[0].get("session_id") == agent.runtime.session_id, f"{len(stops)}")

        print("E3 async PostToolUse shell", flush=True)
        await submit(pilot, "请用 write_file 工具创建 hello.py，内容为 print('hi')，"
                            "然后用一句话回复。")
        t0 = time.monotonic()
        await finish(pilot)
        ended = time.monotonic() - t0
        check("E3: hello.py 已写入", (CWD / "hello.py").exists())
        check("E3: 对话结束时后台命令还在跑（没有等待它）", not FLAG.exists(), f"{ended:.1f}s")
        deadline = time.monotonic() + 30
        while not FLAG.exists() and time.monotonic() < deadline:
            await pilot.pause(0.2)
        check("E3: 后台命令随后产生标记文件", FLAG.exists())

        print("E4 UserPromptSubmit 拦截", flush=True)
        requests, history = len(REMINDERS), len(agent.history)
        await submit(pilot, SECRET_PROMPT)
        await finish(pilot)
        check("E4: 显示拦截提示", notices(app)[-1] == "[hook no-delete] 消息里含有 delete，已拦截")
        check("E4: 输入框退回原文", app.prompt.text == SECRET_PROMPT)
        check("E4: 历史不变、没有发出请求",
              len(agent.history) == history and len(REMINDERS) == requests)
        app.prompt.text = ""

        print("E6 PreToolUse http", flush=True)
        start = len(agent.history)
        await submit(pilot, "请先用 bash 工具运行 echo hi，再用 read_file 工具读取 notes.txt，"
                            "然后用一句话汇报两个结果。")
        await finish(pilot)
        results = tool_results(agent.history, start)
        bash = [c for n, c in results if n == "bash"]
        read = [c for n, c in results if n == "read_file"]
        check("E6: bash 被拦截", bool(bash) and all(
            c.startswith("[hook net-check] network policy") for c in bash), f"{len(bash)}")
        check("E6: read_file 正常执行", any("NOTE-OK" in c for c in read))
        seen = {b.get("tool_name") for b in bodies(server, "/check")}
        check("E6: 服务收到 bash 与 read_file 的 payload", {"bash", "read_file"} <= seen)

        print("E8 /hooks 与 /clear", flush=True)
        await submit(pilot, "/hooks")
        text = notices(app)[-1]
        names = ("block-write", "session-ctx", "py-format", "no-delete", "notify-stop",
                 "net-check", "once-hint", "user-note")
        check("E8: /hooks 列出 8 条规则和两个来源",
              all(n in text for n in names) and str(CWD / ".mycoder" / "hooks.yaml") in text
              and str(HOME / "hooks.yaml") in text and "[async]" in text and "[once]" in text)
        once_before = ONCE.read_text(encoding="utf-8").split() if ONCE.exists() else []
        await submit(pilot, "/clear")
        await submit(pilot, "你好，用一句话回复。")
        await finish(pilot)
        once_after = ONCE.read_text(encoding="utf-8").split() if ONCE.exists() else []
        check("E8: only_once 每个会话执行一次，/clear 后再次执行",
              len(once_before) == 1 and len(once_after) == 2,
              f"{len(once_before)} -> {len(once_after)}")
        await agent.wait_memory(30)
    await app.finish_hooks()


async def e1_allowed(cfg) -> None:
    print("E1 换成退出码 0", flush=True)
    write(CWD2 / ".mycoder" / "hooks.yaml", f"""\
hooks:
  - name: block-write
    event: PreToolUse
    if:
      all_of:
        - field: tool_name
          match: {{ type: exact, value: write_file }}
    action: {{ type: shell, command: {q(exit_code(0))} }}
""")
    app, _ = new_app(cfg, CWD2)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await submit(pilot, "请用 write_file 工具创建文件 blocked.txt，内容为 hi，"
                            "然后用一句话回复。")
        await finish(pilot)
        check("E1: 退出码 0 时文件被创建", (CWD2 / "blocked.txt").exists())
    await app.finish_hooks()


def e7_broken_config() -> None:
    print("E7 坏配置（cli.run，进程内）", flush=True)
    proj = Path(tempfile.mkdtemp(prefix="mycoder_ch12_bad_"))
    write(proj / ".mycoder" / "hooks.yaml", """\
hooks:
  - name: async-guard
    event: PreToolUse
    async: true
    action: { type: shell, command: "exit 0" }
  - name: typo
    event: PreToolUze
    action: { type: prompt, text: x }
  - name: mixed
    event: Stop
    if:
      all_of: [{ field: a, match: { type: exact, value: b } }]
      any_of: [{ field: a, match: { type: exact, value: c } }]
    action: { type: prompt, text: x }
  - name: fine
    event: Stop
    action: { type: prompt, text: ok }
""")
    started: list[MyCoderApp] = []

    async def fake_run(self):
        started.append(self)

    original, cwd = MyCoderApp.run_async, Path.cwd()
    MyCoderApp.run_async = fake_run
    err = io.StringIO()
    try:
        os.chdir(proj)
        with contextlib.redirect_stderr(err):
            code = cli.run([])
    finally:
        os.chdir(cwd)
        MyCoderApp.run_async = original
    text = err.getvalue()
    check("E7: stderr 有三条对应警告",
          "不允许 async" in text and '未知事件 "PreToolUze"' in text
          and "all_of 或 any_of" in text, f"⚠ x{text.count('⚠')}")
    check("E7: 没有因此退出（应用照常启动，好的规则生效）",
          code == 0 and len(started) == 1
          and [r.name for r in started[0].hook_rules() if r.source.is_relative_to(proj)]
          == ["fine"])
    shutil.rmtree(proj, ignore_errors=True)


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    with HookServer() as server:
        try:
            await main_flow(cfg, server)
            await e1_allowed(cfg)
        except Exception:
            traceback.print_exc()
            check("main: 脚本无异常", False)
    # cli.run starts its own event loop (asyncio.run), so it needs a thread of its own.
    await asyncio.to_thread(e7_broken_config)

    print("日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("日志记录 Hook 名与结果", "hook block-write" in raw and "blocked" in raw
          and "hook notify-stop" in raw)
    check("日志里没有 payload 内容", MARK not in raw and "QUINCE-31" not in raw
          and "NOTE-OK" not in raw)
    check("日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    for d in (HOME, CWD, CWD2):
        shutil.rmtree(d, ignore_errors=True)


asyncio.run(main())
