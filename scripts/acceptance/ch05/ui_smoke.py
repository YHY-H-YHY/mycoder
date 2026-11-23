"""ch05 end-to-end scenarios: the real MyCoderApp (headless) against the real API.

The provider is wrapped so every request actually sent (system sections, reminder,
history) and the cache hits returned are recorded. Prints results only; never prints
file contents, prompts or the api_key.
"""

import asyncio
import dataclasses
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import date
from pathlib import Path

from rich.text import Text

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import __version__, paths
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.prompt import build_system_prompt, plan_reminder
from mycoder.prompt.reminder import PLAN_REMINDER_FULL
from mycoder.providers.base import UsageEvent
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import AssistantMessage, StopNotice, ToolCallLine

HERE = Path(__file__).parent
SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
READ_ONLY = ("Read", "Glob", "Grep")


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


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause()


async def wait_idle(pilot, timeout: float = 240) -> bool:
    ok = await wait_for(pilot, lambda: not pilot.app.busy, timeout)
    await pilot.pause(0.2)
    return ok


def last_view(app) -> AssistantMessage:
    return app.query(AssistantMessage).last()


def tool_labels(view) -> list[str]:
    return [line.label for line in view.query(ToolCallLine)]


def record(app) -> list[dict]:
    """Wrap the live provider; returns the list that fills with one dict per request."""
    provider = app.agent.provider
    original = provider.stream_chat
    sent: list[dict] = []

    async def wrapped(system, messages, *, thinking, tools=(), reminder=""):
        entry = {"system": system, "messages": list(messages), "tools": [t.name for t in tools],
                 "reminder": reminder, "in": None, "hit": None}
        sent.append(entry)
        async for event in original(system, messages, thinking=thinking, tools=tools,
                                    reminder=reminder):
            if isinstance(event, UsageEvent):
                entry["in"], entry["hit"] = event.input_tokens, event.cache_hit_tokens
            yield event

    provider.stream_chat = wrapped
    return sent


def git_only(label: str) -> bool:
    """Bash(...) 里每一段（按 ; && || | 拆分）都是 git 命令。"""
    import re
    if not (label.startswith("Bash(") and label.endswith(")")):
        return False
    parts = [p.strip() for p in re.split(r"&&|\|\||;|\|", label[5:-1])]
    return all(p.startswith("git ") for p in parts if p)


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def project(with_git: bool) -> Path:
    root = Path(tempfile.mkdtemp(prefix="mycoder_ch05_"))
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "strings.py").write_text("def shout(s):\n    return s.upper() + '!'\n",
                                     encoding="utf-8")
    (root / "main.py").write_text("from calc import add\n\nprint(add(1, 2))\n", encoding="utf-8")
    (root / "notes.txt").write_text("所有函数都要有 docstring。\n", encoding="utf-8")
    if with_git:
        git(root, "init", "-q", "-b", "feature-x")
        git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "add", ".")
        git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "commit", "-q", "-m", "init")
        (root / "notes.txt").write_text("所有函数都要有 docstring 和类型注解。\n",
                                        encoding="utf-8")
    return root


def shot(app, name: str) -> None:
    (HERE / f"{name}.svg").write_text(app.export_screenshot(), encoding="utf-8")


def hits_summary(entries: list[dict]) -> str:
    return " ".join(f"{e['hit']}/{e['in']}" for e in entries)


async def plan_turns(pilot, sent: list[dict], cwd: Path, label: str) -> None:
    app = pilot.app
    print(f"场景 3/4 Plan Mode 按轮次（{label}）", flush=True)
    originals = {p.name: p.read_text(encoding="utf-8") for p in cwd.glob("*.py")}
    start = len(sent)
    await submit(pilot, "/plan 先逐个读 notes.txt 和每个 .py 文件，然后规划怎样给每个函数补上 "
                        "docstring 和类型注解")
    await wait_idle(pilot)
    view = last_view(app)
    plan_reqs = sent[start:]
    labels = tool_labels(view)
    check(f"{label}: 计划阶段只用只读工具", bool(labels)
          and all(x.split("(")[0] in READ_ONLY for x in labels), str(labels))
    check(f"{label}: 计划阶段文件未改动",
          all(p.read_text(encoding="utf-8") == originals[p.name] for p in cwd.glob("*.py")))
    expected = [plan_reminder(n) for n in range(1, len(plan_reqs) + 1)]
    check(f"{label}: 计划回合有多次迭代", len(plan_reqs) >= 2, f"{len(plan_reqs)} 次请求")
    check(f"{label}: 每次请求的 reminder 符合节奏（1/5/9 完整，其余精简）",
          [e["reminder"] for e in plan_reqs] == expected,
          " ".join("完整" if r == plan_reminder(1) else "精简" for r in
                   (e["reminder"] for e in plan_reqs)))
    check(f"{label}: 计划模式只提供只读工具",
          all(e["tools"] == ["read_file", "glob", "grep"] for e in plan_reqs))
    check(f"{label}: 发出的历史里没有 system-reminder",
          not any("system-reminder" in m.content for e in plan_reqs for m in e["messages"]))
    check(f"{label}: 对话历史里没有 system-reminder",
          not any("system-reminder" in m.content for m in app.agent.history))
    reply = view.buffer
    check(f"{label}: 回复不复述/回应 reminder",
          "system-reminder" not in reply and "reminder" not in reply.lower()
          and PLAN_REMINDER_FULL[:20] not in reply, reply[:0])
    check(f"{label}: 给出了计划文字", len(reply.strip()) > 20)
    shot(app, f"{label}_plan")

    start = len(sent)
    await submit(pilot, "/do")
    await wait_idle(pilot)
    view = last_view(app)
    do_reqs = sent[start:]
    labels = tool_labels(view)
    check(f"{label}: /do 后用写/执行类工具",
          any(x.split("(")[0] in ("Edit", "Write", "Bash") for x in labels), str(labels))
    check(f"{label}: /do 后文件被修改",
          any(p.read_text(encoding="utf-8") != originals[p.name] for p in cwd.glob("*.py")))
    check(f"{label}: /do 后不再附 reminder、工具恢复 6 个",
          all(e["reminder"] == "" and len(e["tools"]) == 6 for e in do_reqs))
    check(f"{label}: 计划与执行模式发送的系统提示完全相同",
          all(e["system"] == plan_reqs[0]["system"] for e in do_reqs))
    shot(app, f"{label}_do")


async def cancel_mid_plan(pilot, sent: list[dict], label: str) -> None:
    app = pilot.app
    print(f"场景 5 计划模式中途取消后继续（{label}）", flush=True)
    await submit(pilot, "/plan 逐个读每个 .py 文件，然后规划如何加单元测试")
    view = last_view(app)
    got_tool = await wait_for(pilot, lambda: bool(view.query(ToolCallLine)), 120)
    await pilot.pause(0.3)
    await pilot.press("escape")
    idle = await wait_for(pilot, lambda: not app.busy, 5)
    check(f"{label}: 计划多步中途 Esc 回到空闲", got_tool and idle)
    check(f"{label}: 出现 ⚠ 已取消", [plain(n) for n in view.query(StopNotice)] == ["⚠ 已取消"])
    start = len(sent)
    await submit(pilot, "好的，先不做了。用一句话说说刚才看到了哪些文件。")
    await wait_idle(pilot)
    after = last_view(app)
    check(f"{label}: 取消后继续对话正常（无 400）",
          not after.error.has_class("visible") and bool(after.buffer.strip()),
          plain(after.error)[:80])
    check(f"{label}: 取消后新回合第 1 次请求附完整提醒",
          bool(sent[start:]) and sent[start]["reminder"] == plan_reminder(1))
    await submit(pilot, "/do")  # leave plan mode (also executes; harmless in the temp dir)
    await wait_idle(pilot)


async def session_deepseek(cfg) -> None:
    cwd = project(with_git=True)
    app = MyCoderApp(AppConfig([cfg]), cwd=cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        sent = record(app)
        env_text = app.agent.system.environment

        print("环境段（git 项目）", flush=True)
        check("环境段含工作目录", f"- 工作目录：{cwd}" in env_text)
        check("环境段含系统与 PowerShell", "Windows（命令在 PowerShell 中执行）" in env_text)
        check("环境段含今天日期", f"- 日期：{date.today().isoformat()}" in env_text)
        check("环境段含 git 分支与改动数",
              "- git：分支 feature-x，1 个文件有未提交的改动" in env_text)
        check("环境段含版本与模型", f"- mycoder 版本：{__version__}" in env_text
              and f"- 模型：{cfg.model}" in env_text)
        check("环境段注明快照", "会话开始时的快照" in env_text)
        check("稳定系统提示即 build_system_prompt()",
              app.agent.system.stable == build_system_prompt())

        print("场景 1 缓存命中 + 场景 7 多步连环（读 → 改 → 运行）", flush=True)
        await submit(pilot, "读 calc.py 和 notes.txt，在 calc.py 里加一个 subtract(a, b) 函数，"
                            "然后用 python 运行一个简单的检查确认它能用。")
        await wait_idle(pilot)
        turn1 = list(sent)
        labels = tool_labels(last_view(app))
        kinds = [x.split("(")[0] for x in labels]
        check("多步连环：先 Read 后 Edit/Write，再 Bash 验证",
              "Read" in kinds and any(k in kinds for k in ("Edit", "Write")) and "Bash" in kinds
              and kinds.index("Read") < min(kinds.index(k) for k in ("Edit", "Write")
                                            if k in kinds), str(labels))
        check("改之前先读（Edit 之前有 Read(calc.py)）",
              any(x.startswith("Read(") and "calc.py" in x for x in
                  labels[:next((i for i, k in enumerate(kinds) if k in ("Edit", "Write")),
                               len(labels))]), str(labels))
        check("没用 bash 读文件", not any(x.startswith("Bash(") and any(
            w in x.lower() for w in ("cat ", "type ", "get-content")) for x in labels),
            str(labels))
        check("calc.py 新增 subtract", "def subtract" in (cwd / "calc.py").read_text("utf-8"))
        check("回合 1 有多次请求", len(turn1) >= 2, f"{len(turn1)} 次")
        check("第 2 次起每次请求缓存命中 > 0", all((e["hit"] or 0) > 0 for e in turn1[1:]),
              hits_summary(turn1))
        check("回合内命中数不减", all((b["hit"] or 0) >= (a["hit"] or 0)
                                       for a, b in zip(turn1[1:], turn1[2:], strict=False)),
              hits_summary(turn1))
        check("每次请求的系统提示两段完全相同", all(e["system"] == turn1[0]["system"]
                                                   for e in turn1))
        check("普通模式不附 reminder", all(e["reminder"] == "" for e in turn1))

        await submit(pilot, "calc.py 现在有哪些函数？一句话回答。")
        await wait_idle(pilot)
        turn2 = sent[len(turn1):]
        check("回合 2 命中覆盖回合 1 的历史",
              bool(turn2) and (turn2[0]["hit"] or 0) > (turn1[0]["hit"] or 0),
              f"回合1首次 {turn1[0]['hit']} → 回合2首次 {turn2[0]['hit'] if turn2 else None}")
        status = plain(app.query_one("#status-usage")).strip()
        check("状态栏只显示 ↑↓ 总数", status.startswith("↑") and "命中" not in status
              and "cache" not in status.lower(), status)

        print("场景 2 环境感知", flush=True)
        await submit(pilot, "我现在在哪个目录？什么操作系统？今天几号？当前 git 分支叫什么？")
        await wait_idle(pilot)
        view = last_view(app)
        answer = view.buffer
        today = date.today()
        date_ok = any(s in answer for s in (today.isoformat(),
                                            f"{today.month}月{today.day}日",
                                            f"{today.month} 月 {today.day} 日"))
        check("答出目录", cwd.name in answer, cwd.name)
        check("答出 Windows", "Windows" in answer)
        check("答出今天日期", date_ok)
        check("答出分支 feature-x", "feature-x" in answer)
        non_git = [x for x in tool_labels(view) if not git_only(x)]
        check("目录/系统/日期不靠工具（至多用 git 命令查分支）", not non_git,
              str(tool_labels(view)))

        await plan_turns(pilot, sent, cwd, "deepseek")
        await cancel_mid_plan(pilot, sent, "deepseek")

        print("场景 7 Ctrl+C 连续取消 / 空闲退出", flush=True)
        ok_count = 0
        for _ in range(3):
            await submit(pilot, "详细介绍一下 Python 的历史，越长越好。")
            view = last_view(app)
            await wait_for(pilot, lambda v=view: len(v.buffer) > 20, 60)
            await pilot.press("ctrl+c")
            idle = await wait_for(pilot, lambda: not app.busy, 3)
            await pilot.pause(0.2)
            ok_count += bool(idle and app.is_running)
        check("Ctrl+C 连续取消 3 次都不退出", ok_count == 3, f"{ok_count}/3")
        await pilot.press("ctrl+c")
        await pilot.pause(0.5)
    check("空闲 Ctrl+C 退出程序", not app.is_running)
    shutil.rmtree(cwd, ignore_errors=True)


async def session_openai(cfg) -> None:
    cwd = project(with_git=False)
    app = MyCoderApp(AppConfig([cfg]), cwd=cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        sent = record(app)
        print("场景 6 非 git 目录 + openai 协议", flush=True)
        env_text = app.agent.system.environment
        check("非 git 目录：环境段没有 git 行", "git：" not in env_text
              and f"- 工作目录：{cwd}" in env_text)
        await submit(pilot, "读 calc.py 然后告诉我有哪些函数。")
        await wait_idle(pilot)
        view = last_view(app)
        check("openai: 正常对话（Read 后回答）",
              any(x.startswith("Read(") for x in tool_labels(view)) and "add" in view.buffer
              and not view.error.has_class("visible"), str(tool_labels(view)))
        check("openai: 第 2 次起缓存命中 > 0", len(sent) >= 2
              and all((e["hit"] or 0) > 0 for e in sent[1:]), hits_summary(sent))
        await plan_turns(pilot, sent, cwd, "openai")
        await cancel_mid_plan(pilot, sent, "openai")
        await pilot.press("ctrl+c")
        await pilot.pause(0.5)
    check("openai: 空闲 Ctrl+C 退出", not app.is_running)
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
    try:
        if which in ("all", "deepseek"):
            await session_deepseek(deepseek)
        if which in ("all", "openai"):
            await session_openai(compat)
    except Exception:
        traceback.print_exc()
        check("脚本无异常", False)

    print("日志检查", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    usage_lines = [x for x in raw.splitlines() if "usage:" in x]
    check("每次请求的用量行带 cache_hit", bool(usage_lines)
          and all("cache_hit=" in x for x in usage_lines), f"{len(usage_lines)} 行")
    check("日志记录了 environment gathered", "environment gathered: git=True" in raw
          and "environment gathered: git=False" in raw)
    check("日志里没有 api_key 明文", base.api_key not in raw)
    check("日志里没有系统提示与环境段正文", "你是 mycoder" not in raw and "# 环境信息" not in raw
          and "system-reminder" not in raw)
    check("日志里没有文件内容", "return a + b" not in raw and "docstring 和类型注解" not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")


asyncio.run(main())
