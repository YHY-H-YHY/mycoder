"""Trial: can mycoder (real model, headless) build a small project from scratch?

The project dir is a fresh temp dir and is KEPT afterwards for inspection.
All approval prompts are answered "allow once". Prints results only, never the api_key.
"""

import asyncio
import dataclasses
import tempfile
import time
from collections import Counter
from pathlib import Path

import mycoder.providers  # noqa: F401
from mycoder import paths
from mycoder.command import build_registry
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.permission import PermissionEngine
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt

HOME = Path(tempfile.mkdtemp(prefix="mycoder_trial_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_trial_todo_"))
TASK = (
    "请在当前目录从零写一个 Python 命令行待办清单工具，要求：\n"
    "1. 包结构：todo/ 包（含 __init__.py、store.py 负责 JSON 文件读写、cli.py 用 argparse），"
    "可以用 python -m todo 运行；\n"
    "2. 子命令：add <标题>、list、done <编号>、delete <编号>；数据存在当前目录的 todos.json，"
    "也可以用环境变量 TODO_FILE 指定路径；编号不存在时打印错误信息并以退出码 1 结束；\n"
    "3. 用 pytest 写测试放在 tests/ 下，覆盖 store 和 cli（用 tmp_path，不要碰真实的 todos.json）；\n"
    "4. 写一个简短的 README.md；\n"
    "5. 用 bash 工具运行 python -m pytest -q，如果失败就修改代码直到全部通过。\n"
    "完成后用几句话汇报：创建了哪些文件、测试结果。"
)


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    print(f"model: {cfg.model}\nproject dir: {CWD}", flush=True)

    asked = 0
    app = MyCoderApp(AppConfig([cfg]), cwd=CWD, permissions=PermissionEngine.load(CWD, home=HOME),
                     commands=build_registry())
    t0 = time.monotonic()
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause(0.5)
        pilot.app.prompt.text = TASK
        await pilot.press("enter")
        await pilot.pause(0.3)
        handled: list = []
        deadline = time.monotonic() + 900
        while pilot.app.busy and time.monotonic() < deadline:
            for p in pilot.app.query(ApprovalPrompt):
                if p.pending and p not in handled:
                    handled.append(p)
                    asked += 1
                    await pilot.pause(0.1)
                    p.focus()
                    await pilot.press("1")
            await pilot.pause(0.05)
        await pilot.pause(0.3)
        timed_out = pilot.app.busy
        hist = app.agent.history
        calls = [c for m in hist for c in m.tool_calls]
        errors = sum(1 for m in hist if m.role == "tool" and m.content.lstrip().startswith(("错误", "Error")))
        reply = hist[-1].content if hist and hist[-1].role == "assistant" else ""

    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    iters = raw.count(" usage: in=")
    ins = sum(int(x.split()[0]) for x in raw.split("usage: in=")[1:])
    ended = [l.split("turn ended: ", 1)[1] for l in raw.splitlines() if "turn ended: " in l]
    print(f"\n耗时 {time.monotonic() - t0:.0f}s，超时={timed_out}")
    print(f"模型请求次数 {iters}，累计输入 token ≈ {ins}")
    print(f"轮次结束状态: {ended}")
    print(f"工具调用 {len(calls)} 次: {dict(Counter(c.name for c in calls))}")
    print(f"审批弹窗 {asked} 次；疑似报错的工具结果 {errors} 次")
    print(f"api_key 出现在日志里: {config.providers[0].api_key in raw}")
    print("\n生成的文件:")
    for f in sorted(CWD.rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and ".pytest_cache" not in f.parts:
            print(f"  {f.relative_to(CWD)}  ({f.stat().st_size} B)")
    print("\n最终回复:\n" + reply[:1500])


asyncio.run(main())
