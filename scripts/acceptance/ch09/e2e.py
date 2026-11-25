"""ch09 end-to-end scenarios: the real MyCoderApp (headless) + the real model API.

E1 cold start + archive        E2 MYCODER.md layers        E3 @include
E4 tool calls archived         E5 memory note created      E6 /resume continues
E7 memory injected next time   E8 bad line + crash tail    E9 expired-session cleanup
The user level (~/.mycoder) is an isolated temp dir; each project is a temp dir.
Prints results only: never prompts, replies, file contents or the api_key.
"""

import asyncio
import dataclasses
import json
import shutil
import sys
import tempfile
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from textual.widgets import Input, OptionList

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import cli, paths
from mycoder.config import AppConfig, load_config
from mycoder.instructions import load_instructions
from mycoder.logging_setup import setup_logging
from mycoder.memory import MemoryManager
from mycoder.permission import PermissionEngine
from mycoder.tui.app import MyCoderApp
from mycoder.tui.resume import ResumeScreen
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch09_home_"))  # stands in for ~/.mycoder
MAIN = Path(tempfile.mkdtemp(prefix="mycoder_ch09_main_"))  # project shared by E1/E4-E8
STATE: dict[str, str] = {}


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def new_app(cfg, cwd: Path) -> MyCoderApp:
    return MyCoderApp(
        AppConfig([cfg]), cwd=cwd, permissions=PermissionEngine.load(cwd, home=HOME),
        instructions=load_instructions(cwd, HOME),
        memory=MemoryManager(paths.project_memory_dir(cwd), HOME / "memory"),
        persist_sessions=True)


async def drive(pilot, text: str, timeout: float = 300):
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


def reply(view) -> str:
    return view.buffer if view is not None else ""


def archive(app) -> Path:
    return app.agent.runtime.session_dir / "conversation.jsonl"


def lines_of(path: Path) -> list[dict]:
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(raw))
        except json.JSONDecodeError:
            out.append({"_bad": True})
    return out


async def resume(pilot, session_id: str) -> bool:
    """/resume, pick ``session_id`` from the list, Enter."""
    app = pilot.app
    app.prompt.text = "/resume"
    await pilot.press("enter")
    await pilot.pause(0.5)
    screen = app.screen
    if not isinstance(screen, ResumeScreen):
        return False
    ids = [s.session_id for s in screen.shown]
    if session_id not in ids:
        return False
    options = screen.query_one(OptionList)
    options.highlighted = ids.index(session_id)
    screen.query_one(Input).focus()
    await pilot.press("enter")
    await pilot.pause(0.5)
    while app.busy:  # a compaction may run right after restoring
        await pilot.pause(0.1)
    return True


def last_notice(app) -> str:
    notices = list(app.query(ModeNotice))
    return str(notices[-1].content) if notices else ""


# ---------------------------------------------------------------- scenarios

async def e1_e4_e5(cfg) -> None:
    print("E1/E4/E5 冷启动、工具记录、记忆", flush=True)
    (MAIN / "pyproject.toml").write_text('[project]\nname = "shop"\nversion = "0.1.0"\n',
                                         encoding="utf-8")
    app = new_app(cfg, MAIN)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        sid = app.agent.runtime.session_id
        STATE["s1"] = sid
        import re
        check("E1: 会话 id 为新格式", bool(re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{4}", sid)), sid)
        view = await drive(pilot, "你好")
        rows = lines_of(archive(app))
        check("E1: 收到回复", bool(reply(view).strip()))
        check("E1: JSONL ≥2 行、均可解析、首行有 model",
              len(rows) >= 2 and not any("_bad" in r for r in rows) and "model" in rows[0],
              f"lines={len(rows)}")

        before = len(rows)
        view = await drive(pilot, "请用 read_file 工具读取 pyproject.toml，告诉我项目名。")
        rows = lines_of(archive(app))
        new = rows[before:]
        check("E4: 新增 ≥4 行，含 tool_calls 与 tool_results",
              len(new) >= 4 and any("tool_calls" in r for r in new)
              and any("tool_results" in r for r in new), f"new={len(new)}")
        check("E4: 回复含项目名 shop", "shop" in reply(view))

        await drive(pilot, "记住：我在写一个电商系统，后端用 FastAPI。")
        t0 = time.monotonic()
        await app.agent.wait_memory(180)
        notes = [p for d in (MAIN / ".mycoder" / "memory", HOME / "memory") if d.is_dir()
                 for p in d.glob("*.md") if p.name != "MEMORY.md"]
        indexes = "".join(p.read_text(encoding="utf-8") for d in
                          (MAIN / ".mycoder" / "memory", HOME / "memory")
                          if (p := d / "MEMORY.md").is_file())
        check("E5: 生成笔记文件且 MEMORY.md 有对应行",
              bool(notes) and ("电商" in indexes or "FastAPI" in indexes),
              f"notes={len(notes)} wait={time.monotonic() - t0:.1f}s")
        check("E5: 系统提示已带上新索引", "电商" in app.agent.system.stable
              or "FastAPI" in app.agent.system.stable)
    check("E1: 退出后会话目录保留", (MAIN / ".mycoder" / "sessions" / sid).is_dir())


async def e6_resume(cfg) -> None:
    print("E6 /resume 恢复并继续", flush=True)
    s1 = STATE["s1"]
    path = MAIN / ".mycoder" / "sessions" / s1 / "conversation.jsonl"
    app = new_app(cfg, MAIN)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        before = len(lines_of(path))
        ok = await resume(pilot, s1)
        check("E6: 列表含上一会话并恢复", ok and app.agent.runtime.session_id == s1)
        check("E6: 显示「已恢复会话」", last_notice(app).startswith(f"已恢复会话 {s1}"),
              last_notice(app)[:40])
        view = await drive(pilot, "我在写什么系统？只回答系统类型。")
        check("E6: 回答含「电商」", "电商" in reply(view))
        check("E6: 被恢复会话的 JSONL 行数增加", len(lines_of(path)) > before)


async def e7_memory(cfg) -> None:
    print("E7 新会话的记忆注入", flush=True)
    app = new_app(cfg, MAIN)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        check("E7: 启动时系统提示带记忆索引", "长期记忆" in app.agent.system.stable)
        view = await drive(pilot, "不要读任何文件，直接回答：你还记得我在做什么项目吗？")
        check("E7: 回答含「电商」", "电商" in reply(view))
        await app.agent.wait_memory(120)


async def e8_bad_lines(cfg) -> None:
    print("E8 坏行与崩溃尾行", flush=True)
    s1 = STATE["s1"]
    path = MAIN / ".mycoder" / "sessions" / s1 / "conversation.jsonl"
    raw = path.read_text(encoding="utf-8").splitlines(keepends=True)
    raw.insert(2, "{this is bad json\n")
    path.write_text("".join(raw) + '{"role":"user","content":"半', encoding="utf-8")
    app = new_app(cfg, MAIN)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        ok = await resume(pilot, s1)
        check("E8: 含坏行的会话恢复成功", ok and app.agent.runtime.session_id == s1)
        view = await drive(pilot, "用一句话回答：后端用的什么框架？")
        check("E8: 恢复后能继续对话", "FastAPI" in reply(view) or "fastapi" in reply(view).lower())
    rows = lines_of(path)
    check("E8: 新消息另起一行（不粘在半行上），只有两行坏行",
          sum("_bad" in r for r in rows) == 2 and rows[-1].get("role") == "assistant")


async def e2_e3_instructions(cfg) -> None:
    print("E2/E3 项目指令与 @include", flush=True)
    cwd = Path(tempfile.mkdtemp(prefix="mycoder_ch09_inst_"))
    (cwd / "MYCODER.md").write_text(
        "所有回复必须以「喵~」开头。\n\n@include .mycoder/rules/style.md\n", encoding="utf-8")
    (cwd / ".mycoder" / "rules").mkdir(parents=True)
    (cwd / ".mycoder" / "rules" / "style.md").write_text(
        "每条回复的最后一行必须是暗号 ZEBRA-42。\n", encoding="utf-8")
    (HOME / "MYCODER.md").write_text("回复使用英文。\n", encoding="utf-8")
    try:
        app = new_app(cfg, cwd)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause(0.5)
            stable = app.agent.system.stable
            check("E2: 项目级排在用户级前面", 0 <= stable.find("喵~") < stable.find("回复使用英文"))
            view = await drive(pilot, "你好")
            text = reply(view).strip()
            check("E2: 回复以「喵~」开头", text.startswith("喵~") or text.startswith("喵～"),
                  text[:6])
            check("E3: @include 的暗号规则被遵守", "ZEBRA-42" in text)
            await app.agent.wait_memory(60)
    finally:
        (HOME / "MYCODER.md").unlink(missing_ok=True)
        shutil.rmtree(cwd, ignore_errors=True)


class _NoMcp:
    async def start(self, cfg):
        from types import SimpleNamespace

        return SimpleNamespace(warnings=[], tools=[], notices=lambda: [])

    async def close(self):
        pass


async def e9_cleanup(cfg) -> None:
    print("E9 过期会话清理（经 cli.run_app 启动路径）", flush=True)
    from mycoder.mcp import McpConfig

    cwd = Path(tempfile.mkdtemp(prefix="mycoder_ch09_clean_"))
    sessions = cwd / ".mycoder" / "sessions"
    old = (datetime.now() - timedelta(days=31)).strftime("%Y%m%d-%H%M%S") + "-dead"
    fresh = (datetime.now() - timedelta(days=1)).strftime("%Y%m%d-%H%M%S") + "-beef"
    for name in (old, fresh, "1717000000-abc12345"):
        (sessions / name / "tool-results").mkdir(parents=True)
        (sessions / name / "conversation.jsonl").write_text("{}\n", encoding="utf-8")
    started = []

    def factory(config, **kw):
        app = new_app(cfg, cwd)
        original = app.run_async

        async def run_and_quit():
            started.append(time.monotonic())
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause(0.3)

        app.run_async = run_and_quit  # headless instead of the real terminal
        del original
        return app

    t0 = time.monotonic()
    await cli.run_app("CFG", McpConfig(), app_factory=factory, manager=_NoMcp(), root=cwd)
    names = {p.name for p in sessions.iterdir()}
    check("E9: 31 天前的目录被删除", old not in names)
    check("E9: 1 天前的目录与旧格式目录保留", fresh in names and "1717000000-abc12345" in names)
    check("E9: 启动不等待清理（秒级）", bool(started) and started[0] - t0 < 3,
          f"{(started[0] - t0) if started else -1:.2f}s")
    shutil.rmtree(cwd, ignore_errors=True)


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)

    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    steps = [("main", lambda: e1_e4_e5(cfg)), ("main", lambda: e6_resume(cfg)),
             ("main", lambda: e7_memory(cfg)), ("main", lambda: e8_bad_lines(cfg)),
             ("inst", lambda: e2_e3_instructions(cfg)), ("clean", lambda: e9_cleanup(cfg))]
    for group, step in steps:
        if which in ("all", group):
            try:
                await step()
            except Exception:
                traceback.print_exc()
                check(f"{group}: 脚本无异常", False)

    print("日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    if which in ("all", "main"):
        check("日志记录了会话恢复", "session resumed: " in raw)
        check("日志里没有对话正文", "电商系统" not in raw and "FastAPI" not in raw)
    check("日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(MAIN, ignore_errors=True)


asyncio.run(main())
