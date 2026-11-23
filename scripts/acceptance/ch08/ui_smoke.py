"""ch08 end-to-end scenarios: the real MyCoderApp (headless) + the real model API.

e1  automatic compaction with a small context_window while reading several files
e2  layer-1 offload of a large read_file result
e3  /compact and an unknown command
e4  invalid context_window rejected by the real CLI
Then the log is scanned. Every project is a fresh temp dir; the permission engine uses an
isolated home. Prints results only: never file contents, summaries, prompts or the api_key.
"""

import asyncio
import dataclasses
import os
import shutil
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
from mycoder.permission import PermissionEngine
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch08_home_"))
MARKERS = ["MarkerAlpha", "MarkerBravo", "MarkerCharlie", "MarkerDelta"]
BIG_MARK = "offload-line-mark"
SECRETS_SEEN: list[str] = []  # summary snippets that must not reach the log


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def plain(widget) -> str:
    content = widget.content
    return content.plain if isinstance(content, Text) else str(content)


def project() -> Path:
    return Path(tempfile.mkdtemp(prefix="mycoder_ch08_"))


def write_module(path: Path, marker: str, functions: int = 120) -> None:
    lines = [f'"""Generated module for the ch08 acceptance test ({marker})."""', ""]
    for i in range(functions):
        lines += [f"def helper_{i}(value):",
                  f"    # helper {i}: adds {i} and formats the result as text for the report",
                  f"    total = value + {i}",
                  f"    return f'helper {i} -> {{total}}'", ""]
    lines += [f"class {marker}:", f"    name = '{marker}'", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def new_app(cfg, cwd: Path) -> MyCoderApp:
    return MyCoderApp(AppConfig([cfg]), cwd=cwd,
                      permissions=PermissionEngine.load(cwd, home=HOME))


async def drive(pilot, text: str, timeout: float = 400):
    app = pilot.app
    app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause()
    views = list(app.query(AssistantMessage))
    view = views[-1] if views else None
    handled: list[ApprovalPrompt] = []
    deadline = time.monotonic() + timeout
    while app.busy and time.monotonic() < deadline:
        if view is not None:
            for prompt in [p for p in view.approvals if p.pending and p not in handled]:
                await pilot.pause(0.1)
                handled.append(prompt)
                await pilot.press("1")
        await pilot.pause(0.05)
    await pilot.pause(0.3)
    return view


def notices_of(view) -> list[str]:
    return [n.text for n in view.context_notices] if view is not None else []


def no_error(view) -> bool:
    return view is not None and not view.error.has_class("visible")


def remember_summary(app) -> None:
    head = app.agent.history[0].content if app.agent.history else ""
    if "<summary>" in head:
        body = head.split("<summary>", 1)[1].split("</summary>", 1)[0].strip()
        for line in body.splitlines():
            if len(line.strip()) >= 12:
                SECRETS_SEEN.append(line.strip()[:40])
                break


# ---------------------------------------------------------------- scenarios

async def e1_auto(cfg) -> None:
    print("E1 小窗口自动压缩（context_window=40000）", flush=True)
    cwd = project()
    for i, marker in enumerate(MARKERS, start=1):
        write_module(cwd / f"m{i}.py", marker)
    small = dataclasses.replace(cfg, context_window=40_000)
    app = new_app(small, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view = await drive(pilot, "请依次用 read_file 工具完整读取 m1.py、m2.py、m3.py、m4.py，"
                                  "每次只调用一个工具、不要并行。全部读完后，列出每个文件里"
                                  "以 Marker 开头的类名，格式为“文件名: 类名”。")
        ns = notices_of(view)
        compacted = [n for n in ns if n.startswith("已压缩，token 从 ")]
        check("E1: 出现「正在压缩上下文...」", "正在压缩上下文..." in ns, str(ns[:6]))
        check("E1: 出现「已压缩，token 从 X 降至 Y」且 X > Y", bool(compacted) and all(
            int(a) > int(b) for a, b in (c.removeprefix("已压缩，token 从 ").split(" 降至 ")
                                         for c in compacted)), str(compacted))
        found = [m for m in MARKERS if m in view.buffer]
        check("E1: 压缩后模型继续完成任务（答出 ≥3 个类名）", len(found) >= 3 and no_error(view),
              f"found={len(found)}")
        hist = app.agent.history
        check("E1: 历史以压缩摘要开头", hist[0].content.startswith("（之前的对话已被压缩"))
        check("E1: 恢复信息含最近文件和工具清单",
              "## 最近操作的文件" in hist[0].content and "## 当前可用工具" in hist[0].content)
        remember_summary(app)
        check("E1: 未发生落盘时没有会话目录", not (cwd / ".mycoder" / "sessions").exists())
    shutil.rmtree(cwd, ignore_errors=True)


async def e2_offload(cfg) -> None:
    print("E2 大工具结果落盘", flush=True)
    cwd = project()
    lines = [f"{BIG_MARK} {i:05d} " + "数据" * 25 for i in range(1500)]  # ~120 KB
    lines[-1] = "LAST-LINE-7Q2"
    (cwd / "big.txt").write_text("\n".join(lines), encoding="utf-8")
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        view = await drive(pilot, "请用 read_file 读取 big.txt（不要加 offset/limit，只调用一次），"
                                  "然后告诉我你收到的内容有什么特别之处，以及完整结果在哪里。")
        sid = app.agent.runtime.session_id
        results = cwd / ".mycoder" / "sessions" / sid / "tool-results"
        saved = list(results.iterdir()) if results.exists() else []
        check("E2: tool-results 下出现完整结果文件（>50000 字节）",
              bool(saved) and max(f.stat().st_size for f in saved) > 50_000,
              f"files={len(saved)}")
        tool_msgs = [m.content for m in app.agent.history if m.role == "tool"]
        check("E2: 模型收到的是预览 + 保存路径",
              any("完整内容已保存到" in t and len(t.encode("utf-8")) < 3000 for t in tool_msgs))
        check("E2: 回合正常结束", no_error(view) and bool(view.buffer.strip()))
    shutil.rmtree(cwd, ignore_errors=True)


async def e3_commands(cfg) -> None:
    print("E3 /compact 与未知命令", flush=True)
    cwd = project()
    for i, marker in enumerate(MARKERS[:3], start=1):
        write_module(cwd / f"m{i}.py", marker)
    app = new_app(cfg, cwd)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        await drive(pilot, "/compact")
        short = notices_of(app.query(AssistantMessage).last())
        check("E3: 历史太短时 /compact 提示无需压缩", short == ["上下文较短，无需压缩"], str(short))
        for i in range(1, 4):
            await drive(pilot, f"请用 read_file 完整读取 m{i}.py，"
                               "然后只回答其中 Marker 开头的类名。")
        before = len(app.agent.history)
        view = await drive(pilot, "/compact")
        ns = notices_of(view)
        compacted = [n for n in ns if n.startswith("已压缩，token 从 ")]
        check("E3: /compact 显示开始和前后 token", ns[:1] == ["正在压缩上下文..."]
              and bool(compacted), str(ns))
        check("E3: /compact 后历史变短", len(app.agent.history) < before,
              f"{before} -> {len(app.agent.history)}")
        remember_summary(app)
        view = await drive(pilot, "我们刚才读过哪些文件？只列文件名。")
        check("E3: 压缩后模型仍记得之前的工作",
              sum(f"m{i}.py" in view.buffer for i in range(1, 4)) >= 2 and no_error(view),
              view.buffer.strip()[:80])
        await drive(pilot, "/foo")
        last = plain(app.query(ModeNotice).last())
        check("E3: /foo 显示未知命令与命令列表",
              last.startswith("未知命令 /foo") and "/compact" in last and "/plan" in last)
    shutil.rmtree(cwd, ignore_errors=True)


def e4_bad_config() -> None:
    print("E4 非法 context_window 启动报错", flush=True)
    cwd = project()
    (cwd / "mycoder.yaml").write_text(
        "providers:\n  - name: probe\n    protocol: deepseek\n    api_key: sk-not-a-real-key-000\n"
        "    model: deepseek-chat\n    context_window: 39999\n", encoding="utf-8")
    exe = Path(sys.executable).with_name("mycoder.exe")
    proc = subprocess.run([str(exe)], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    err = proc.stderr
    check("E4: 退出码 1，报错指明供应商与 context_window",
          proc.returncode == 1 and "probe" in err and "context_window" in err,
          f"rc={proc.returncode}")
    check("E4: 报错不含 api_key", "sk-not-a-real-key-000" not in err + proc.stdout)
    shutil.rmtree(cwd, ignore_errors=True)


async def main() -> None:
    config_path = Path.home() / ".mycoder" / "config.yaml"
    config = load_config(config_path, ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)

    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    steps = {"e1": lambda: e1_auto(cfg), "e2": lambda: e2_offload(cfg),
             "e3": lambda: e3_commands(cfg)}
    for name, step in steps.items():
        if which in ("all", name):
            try:
                await step()
            except Exception:
                traceback.print_exc()
                check(f"{name}: 脚本无异常", False)
    if which in ("all", "e4"):
        e4_bad_config()

    print("日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    if which in ("all", "e1"):
        check("日志记录了自动压缩（触发方式与前后 token）", "compact auto ok:" in raw)
    if which in ("all", "e2"):
        check("日志记录了落盘条数与字节数", "offloaded 1 tool result(s)" in raw)
    if which != "e4":
        check("日志记录了会话 id", "session: " in raw)
    check("日志里没有 api_key", config.providers[0].api_key not in raw)
    check("日志里没有文件内容", not any(m in raw for m in MARKERS) and BIG_MARK not in raw
          and "LAST-LINE-7Q2" not in raw and "helper_1" not in raw)
    if which in ("all", "e1", "e3"):
        check("日志里没有摘要正文",
              bool(SECRETS_SEEN) and not any(s in raw for s in SECRETS_SEEN))

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    shutil.rmtree(HOME, ignore_errors=True)


asyncio.run(main())
