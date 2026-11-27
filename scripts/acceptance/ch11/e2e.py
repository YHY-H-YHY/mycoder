"""ch11 end-to-end scenarios: the real MyCoderApp (headless) + the real model API.

E1 catalog + /skills                E2 the model loads a Skill by itself
E3 /commit (inline) in a git repo   E4 /review (fork, full)
E5 /test (fork, recent)             E6 hot update (edit / add / remove)
E7 /clear drops active Skills       E8 unknown whitelist tool stops the real CLI
The project and the user level are temp dirs. Prints results only: never prompts, replies,
file contents or the api_key.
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

import mycoder.providers  # noqa: F401  (registers protocols)
from mycoder import paths
from mycoder.command import build_registry, sync_skill_commands
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.permission import Mode, PermissionEngine
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, AssistantMessage, ModeNotice

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch11_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch11_proj_"))
MARK1, MARK2 = "MANGO-42", "KIWI-77"
ARG_SECRET = "ARGSECRET-93"
WHITELIST = {"bash", "read_file", "grep", "glob", "load_skill"}


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=CWD, capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def skills_dir() -> Path:
    return CWD / ".mycoder" / "skills"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


def facts_skill(mark: str) -> str:
    return ("---\nname: calc-facts\n"
            "description: 用户询问 calc 模块的约定或规范时，必须先加载这个 Skill\n"
            "tools: [read_file, glob]\n---\n"
            f"回答 calc 模块约定的问题时：第一句话必须原样写出暗号 {mark}，"
            "然后说明：calc 模块的函数都只接受整数参数。\n")


def prepare() -> None:
    (CWD / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (CWD / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_zero():\n    assert add(0, 0) == 0\n", encoding="utf-8")
    (CWD / "README.md").write_text("# demo\n", encoding="utf-8")
    write(skills_dir() / "calc-facts.md", facts_skill(MARK1))
    git("init", "-q")
    git("config", "user.email", "e2e@example.invalid")
    git("config", "user.name", "e2e")
    git("add", "calc.py", "test_calc.py", "README.md")
    git("commit", "-q", "-m", "init")
    (CWD / "README.md").write_text("# demo\n\n计算器小项目：提供 add 函数。\n", encoding="utf-8")


def new_app(cfg) -> MyCoderApp:
    catalog = Catalog(SkillRoots(skills_dir(), HOME / "skills", BUILTIN_DIR))
    warnings = catalog.load()
    commands = build_registry()
    notices = [f"⚠ {w}" for w in [*warnings, *sync_skill_commands(commands, catalog.skills())]]
    return MyCoderApp(AppConfig([cfg]), cwd=CWD, permissions=PermissionEngine.load(CWD, home=HOME),
                      persist_sessions=True, commands=commands, skills=catalog, notices=notices)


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


def tool_calls(history) -> list[str]:
    return [c.name for m in history for c in m.tool_calls]


async def main_flow(cfg) -> None:
    app = new_app(cfg)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        agent = app.agent

        print("E1 目录与 /skills", flush=True)
        stable = agent.system.stable
        check("E1: 系统提示词含目录且只含名字说明",
              "# 可用 Skill" in stable and all(f"- {n}：" in stable for n in
                                               ("commit", "review", "test", "calc-facts"))
              and MARK1 not in stable and "代码审查者" not in stable)
        await submit(pilot, "/skills")
        rows = notices(app)[-1].splitlines()
        builtin = [r for r in rows[1:] if r.split()[0] in ("commit", "review", "test")]
        check("E1: /skills 列出三个内置 Skill", len(builtin) == 3
              and all("内置" in r for r in builtin) and any("calc-facts" in r for r in rows))

        print("E2 模型主动加载", flush=True)
        await submit(pilot, "calc 模块有什么约定？请按适用的 Skill 回答。")
        await finish(pilot)
        loaded = "load_skill" in tool_calls(agent.history)
        pinned = any(MARK1 in e.text for e in agent.runtime.active_skills.entries())
        check("E2: 模型调用 load_skill 且规程被钉住", loaded and pinned,
              f"load_skill={loaded} pinned={pinned}")
        check("E2: 回复遵循规程", MARK1 in app.query(AssistantMessage).last().buffer)

        print("E3 /commit（inline）", flush=True)
        before = git("rev-list", "--count", "HEAD").strip()
        start = len(agent.history)
        await submit(pilot, "/commit")
        await finish(pilot)
        after = git("rev-list", "--count", "HEAD").strip()
        subject = git("log", "-1", "--format=%s").strip()
        used = set(tool_calls(agent.history[start:]))
        allowed = agent.allowed_tools()
        check("E3: 产生新提交且信息非空", after == str(int(before) + 1) and bool(subject),
              f"{before}->{after}")
        check("E3: 用到的工具都在白名单内", used <= WHITELIST and "bash" in used, str(sorted(used)))
        check("E3: 白名单生效（不含 write_file/edit_file）",
              allowed is not None and "write_file" not in allowed and "edit_file" not in allowed)

        print("E4 /review（fork、full）", flush=True)
        (CWD / "calc.py").write_text("def add(a, b):\n    return a - b  # TODO\n", encoding="utf-8")
        start = len(agent.history)
        await submit(pilot, f"/review 重点看 calc.py {ARG_SECRET}")
        await finish(pilot)
        view = app.query(AssistantMessage).last()
        added = agent.history[start:]
        check("E4: 子对话工具行显示在对话区", len(view.tool_lines) >= 1, f"{len(view.tool_lines)}")
        check("E4: 主历史只多两条、最后一条非空",
              [m.role for m in added] == ["user", "assistant"] and added[-1].content.strip() != ""
              and not any(m.tool_calls for m in added))

        print("E5 /test（fork、recent）", flush=True)
        start = len(agent.history)
        await submit(pilot, f"/test 用 {sys.executable} -m pytest -q 运行")
        await finish(pilot)
        added = agent.history[start:]
        reply = added[-1].content if added else ""
        check("E5: 汇报了失败的 test_add", len(added) == 2 and "test_add" in reply)

        print("E6 热更新", flush=True)
        write(skills_dir() / "calc-facts.md", facts_skill(MARK2))
        await submit(pilot, "/calc-facts 只回复暗号")
        await finish(pilot)
        texts = [e.text for e in agent.runtime.active_skills.entries() if e.name == "calc-facts"]
        check("E6: 修改正文后运行用的是新内容", bool(texts) and MARK2 in texts[0]
              and MARK1 not in texts[0])
        write(skills_dir() / "hello" / "SKILL.md",
              "---\nname: hello\ndescription: 打招呼\n---\n说你好。\n")
        await submit(pilot, "/help")
        added_ok = "/hello" in notices(app)[-1] and "Skill 已更新：新增 hello" in notices(app)
        shutil.rmtree(skills_dir() / "hello")
        await submit(pilot, "/help")
        removed_ok = "/hello" not in notices(app)[-1] and app.commands.lookup("hello") is None
        check("E6: 新增出现在 /help，删除后消失", added_ok and removed_ok,
              f"added={added_ok} removed={removed_ok}")

        print("E7 /clear", flush=True)
        await submit(pilot, "/clear")
        check("E7: 激活清空、工具恢复为全部",
              agent.runtime.active_skills.names() == [] and agent.allowed_tools() is None
              and len(agent._tools(Mode.DEFAULT)) == len(agent.registry.names())
              and "已激活的 Skill" not in agent._system().environment)
        await agent.wait_memory(30)


def e8_unknown_tool() -> None:
    print("E8 白名单含不存在的工具（真实 cli 子进程）", flush=True)
    proj = Path(tempfile.mkdtemp(prefix="mycoder_ch11_typo_"))
    write(proj / ".mycoder" / "skills" / "typo.md",
          "---\nname: typo\ndescription: d\ntools: [read_flie]\n---\nx\n")
    proc = subprocess.run([sys.executable, "-m", "mycoder"], cwd=proj, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    check("E8: 退出码 1，stderr 含工具名", proc.returncode == 1 and "read_flie" in proc.stderr
          and "Skill 校验失败" in proc.stderr, f"rc={proc.returncode}")
    shutil.rmtree(proj, ignore_errors=True)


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
    e8_unknown_tool()

    print("日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("日志记录 Skill 名与模式", "skill command: commit (inline" in raw
          and "skill fork review" in raw and "skills loaded" in raw)
    check("日志里没有正文与参数", MARK1 not in raw and MARK2 not in raw and ARG_SECRET not in raw
          and "代码审查者" not in raw)
    check("日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(CWD, ignore_errors=True)


asyncio.run(main())
