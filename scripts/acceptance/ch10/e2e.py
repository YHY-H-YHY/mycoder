"""ch10 end-to-end scenarios: the real MyCoderApp (headless) + the real model API.

E1 local commands (no model call)   E2 completion menu      E3 /plan and /do
E4 /review                          E5 busy rules           E6 /clear then /resume
E7 unknown command / extra argument E8 name clash stops the real CLI start
The user level (~/.mycoder) is an isolated temp dir; the project is a temp dir.
Prints results only: never prompts, replies, file contents or the api_key.
"""

import asyncio
import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

from textual.widgets import Input, OptionList

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import paths
from mycoder.command import REVIEW_DIRECTIVE, WAIT_FOR_TURN
from mycoder.config import AppConfig, load_config
from mycoder.instructions import instruction_sources, load_instructions
from mycoder.logging_setup import setup_logging
from mycoder.memory import Level, MemoryManager, NoteType, UpdateAction
from mycoder.permission import Mode, PermissionEngine
from mycoder.prompt import EXECUTE_DIRECTIVE
from mycoder.tui.app import MyCoderApp
from mycoder.tui.resume import ResumeScreen
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice, UserMessage

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch10_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch10_proj_"))
CODE = "PINEAPPLE-7"
NAMES = ["/clear", "/compact", "/do", "/exit", "/help", "/memory", "/permission", "/plan",
         "/resume", "/review", "/session", "/status"]


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def prepare() -> None:
    (CWD / "MYCODER.md").write_text("回复尽量简短。\n", encoding="utf-8")
    (CWD / "calc.py").write_text("def add(a, b):\n    return a - b  # bug\n", encoding="utf-8")
    MemoryManager(paths.project_memory_dir(CWD), HOME / "memory").stores[Level.USER].apply(
        [UpdateAction("create", Level.USER, NoteType.USER_PREFERENCE, "简洁回复", "terse",
                      "不要尾部摘要", "用户偏好简洁回复。")], datetime.now().astimezone())


def new_app(cfg) -> MyCoderApp:
    return MyCoderApp(
        AppConfig([cfg]), cwd=CWD, permissions=PermissionEngine.load(CWD, home=HOME),
        instructions=load_instructions(CWD, HOME),
        memory=MemoryManager(paths.project_memory_dir(CWD), HOME / "memory"),
        persist_sessions=True,
        instruction_files=[p for p, _ in instruction_sources(CWD, HOME) if p.is_file()])


def notices(app) -> list[str]:
    return [str(n.content) for n in app.query(ModeNotice)]


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.2)


async def finish(pilot, timeout: float = 300) -> None:
    app = pilot.app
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


def archive_rows(app) -> list[dict]:
    path = app.agent.runtime.session_dir / "conversation.jsonl"
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def last_reply(app) -> str:
    views = list(app.query(AssistantMessage))
    return views[-1].buffer if views else ""


async def main_flow(cfg) -> None:
    app = new_app(cfg)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)

        print("E1 纯本地命令", flush=True)
        await submit(pilot, "/help")
        lines = notices(app)[-1].splitlines()
        check("E1: /help 12 行、字典序", [x.split()[0] for x in lines[1:]] == NAMES)
        await submit(pilot, "/status")
        status = notices(app)[-1].splitlines()
        check("E1: /status 6 行、Token 为 0、工具数一致、记忆 1 条",
              [x.split()[0] for x in status] == ["模式", "Token", "工具", "记忆", "模型", "目录"]
              and status[1].endswith("输入 0 · 输出 0")
              and status[2].split()[-1] == str(len(app.agent.registry.names()))
              and status[3].endswith("1 条"), status[1])
        await submit(pilot, "/permission")
        check("E1: /permission 显示 default", notices(app)[-1] == "当前权限模式：default")
        await submit(pilot, "/session")
        check("E1: /session 尚未写入", notices(app)[-1].endswith("（尚未写入）"))
        await submit(pilot, "/memory")
        memory = notices(app)[-1]
        check("E1: /memory 列出 MYCODER.md 与笔记",
              str(CWD / "MYCODER.md") in memory and "user_preference_terse.md" in memory
              and "MEMORY.md" in memory)
        check("E1: 全程无模型请求", app.usage() == (0, 0) and app.agent.history == []
              and not app.query(UserMessage))

        print("E2 补全菜单", flush=True)
        await pilot.press("/", "s")
        await pilot.pause(0.2)
        check("E2: /s 只剩 session、status",
              [c.name for c in app.completion.items] == ["session", "status"])
        await pilot.press("down", "enter")
        await pilot.pause(0.3)
        check("E2: ↓ Enter 执行 /status", notices(app)[-1].startswith("模式")
              and app.prompt.text == "")
        await pilot.press("/", "s", "escape")
        await pilot.pause(0.2)
        check("E2: Esc 关闭菜单、保留文本",
              not app.completion.active and app.prompt.text == "/s" and app.is_running)
        app.prompt.text = ""
        await pilot.pause(0.1)

        print("E3 /plan 与 /do", flush=True)
        await submit(pilot, "/plan")
        check("E3: /plan 切到 PLAN", app.mode is Mode.PLAN)
        await submit(pilot, f"我的项目代号是 {CODE}。现在只需回复「收到」两个字。")
        await finish(pilot)
        await submit(pilot, "/do")
        await finish(pilot)
        rows = archive_rows(app)
        check("E3: /do 切回 DEFAULT 并得到回复",
              app.mode is Mode.DEFAULT and last_reply(app).strip() != "")
        check("E3: 存档有执行指令用户消息",
              any(r.get("role") == "user" and r.get("content") == EXECUTE_DIRECTIVE for r in rows))

        print("E4 /review", flush=True)
        await submit(pilot, "/review")
        await finish(pilot)
        rows = archive_rows(app)
        check("E4: 对话区显示 /review、模型有回复",
              app.query(UserMessage).last().text == "/review" and last_reply(app).strip() != "")
        check("E4: 存档新增含「审查」的用户消息",
              any(r.get("role") == "user" and r.get("content") == REVIEW_DIRECTIVE for r in rows)
              and "审查" in REVIEW_DIRECTIVE)

        print("E5 回复中的命令", flush=True)
        await submit(pilot, "请写一篇约 600 字的短文，介绍终端编程助手的发展。")
        await pilot.pause(0.3)
        busy = app.busy
        await submit(pilot, "/status")
        status_ok = notices(app)[-1].startswith("模式")
        await submit(pilot, "/clear")
        clear_refused = notices(app)[-1] == WAIT_FOR_TURN
        check("E5: 回复中 /status 输出、/clear 被拒", busy and status_ok and clear_refused,
              f"busy={busy}")
        await pilot.press("escape")
        await finish(pilot)

        print("E6 /clear 后 /resume", flush=True)
        old_id = app.agent.runtime.session_id
        await submit(pilot, "/clear")
        new_id = app.agent.runtime.session_id
        check("E6: /clear 新会话、token 归零、对话区清空",
              new_id != old_id and app.usage() == (0, 0) and app.agent.history == []
              and not app.query(UserMessage) and notices(app)[-1] == f"已开始新会话 {new_id}")
        await submit(pilot, "你好，回复一个字即可。")
        await finish(pilot)
        await submit(pilot, "/resume")
        await pilot.pause(0.5)
        listed = isinstance(app.screen, ResumeScreen) and old_id in [
            s.session_id for s in app.screen.shown]
        check("E6: /resume 列表含旧会话", listed)
        if listed:
            screen = app.screen
            screen.query_one(OptionList).highlighted = [
                s.session_id for s in screen.shown].index(old_id)
            screen.query_one(Input).focus()
            await pilot.press("enter")
            await pilot.pause(0.5)
            await finish(pilot)
            await submit(pilot, "不要读文件，直接回答：我的项目代号是什么？")
            await finish(pilot)
            check("E6: 恢复后能回答旧会话内容", CODE in last_reply(app))

        print("E7 未知命令与多余参数", flush=True)
        before = app.usage()
        await submit(pilot, "/foobar")
        unknown = notices(app)[-1] == "未知命令 /foobar，输入 /help 查看可用命令"
        await submit(pilot, "/status 参数ABC")
        extra = notices(app)[-1] == "/status 不接受参数"
        check("E7: 提示正确且无模型请求", unknown and extra and app.usage() == before)
        await app.agent.wait_memory(60)


def e8_conflict() -> None:
    print("E8 命令名冲突阻止启动（真实 cli 子进程）", flush=True)
    code = (
        "import sys\n"
        "from mycoder import cli\n"
        "from mycoder.command import builtins\n"
        "orig = builtins.register_builtins\n"
        "def twice(r):\n"
        "    orig(r); orig(r)\n"
        "builtins.register_builtins = twice\n"
        "sys.exit(cli.run([]))\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=CWD, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    check("E8: 退出码 1、报错含冲突名", proc.returncode == 1 and "命令注册失败" in proc.stderr
          and "/help" in proc.stderr, f"rc={proc.returncode}")


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    prepare()
    try:
        await main_flow(cfg)
    except Exception:
        traceback.print_exc()
        check("main: 脚本无异常", False)
    e8_conflict()

    print("日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("日志记录命令名与类型",
          "command: /help (local)" in raw and "command: /review (prompt)" in raw)
    check("日志里没有命令参数与对话正文", "参数ABC" not in raw and CODE not in raw)
    check("日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(CWD, ignore_errors=True)


asyncio.run(main())
