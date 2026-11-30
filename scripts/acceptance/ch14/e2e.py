"""ch14 end-to-end scenarios: the real MyCoderApp (headless) + the real model API, in a
temporary git repository.

E1 isolated role (isolation: worktree, dontAsk) edits a file: the main copy is untouched,
   the Worktree copy changed, the result says where the Worktree was kept
E2 the same role only reads: no note, its Worktree is removed
E3 /worktree create / list / remove --discard
E4 change protection: exit --remove refused, --discard works
E5 /worktree enter: the main agent's read_file resolves in the Worktree; after exit it no
   longer does
E6 bad names refused; log check
Prints results only: never prompts, replies, file contents or the api_key.
"""

import asyncio
import dataclasses
import shutil
import subprocess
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
from mycoder.permission import PermissionEngine
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.subagent import AgentCatalog, AgentRoots
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ModeNotice
from mycoder.worktree import EPHEMERAL, WorktreeManager

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch14_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch14_proj_")).resolve()
WT_DIR = CWD / ".mycoder" / "worktrees"
PROBE = "PROBE-5126"  # only inside one Worktree: never in the log
ROLE = ("---\nname: worktree-writer\ndescription: 在隔离的 Worktree 副本里读写文件\n"
        "isolation: worktree\npermissionMode: dontAsk\nmaxTurns: 8\n---\n"
        "你负责按要求读写文件。完成后用一句话汇报你做了什么。\n")


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def git(*args: str, cwd: Path = CWD) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return out.stdout.strip()


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_repo() -> None:
    git("init", "-q", "-b", "main")
    for key, value in (("user.name", "e2e"), ("user.email", "e2e@example.invalid"),
                       ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        git("config", key, value)
    write(CWD / ".gitignore", ".mycoder/\n")
    write(CWD / "README.md", "# 演示项目\n这是一个用来验收 Worktree 隔离的小项目。\n")
    write(CWD / "scratch.txt", "MAIN\n")
    git("add", "-A")
    git("commit", "-q", "-m", "init")
    write(CWD / ".mycoder" / "agents" / "worktree-writer.md", ROLE)


def agent_dirs() -> list[Path]:
    return sorted(p for p in WT_DIR.iterdir() if p.is_dir() and EPHEMERAL.fullmatch(p.name))


def new_app(cfg, manager) -> MyCoderApp:
    empty = HOME / "skills"
    empty.mkdir(parents=True, exist_ok=True)
    skills = Catalog(SkillRoots(CWD / ".mycoder" / "skills", empty, BUILTIN_DIR))
    skills.load()
    agents = AgentCatalog(AgentRoots(CWD / ".mycoder" / "agents", HOME / "agents"))
    warnings = agents.load()
    check("Agent 定义加载无警告", warnings == [], "; ".join(warnings))
    return MyCoderApp(AppConfig([cfg]), cwd=CWD,
                      permissions=PermissionEngine.load(CWD, home=HOME),
                      commands=build_registry(), skills=skills, agents=agents,
                      worktrees=manager)


def notices(app) -> list[str]:
    return [str(n.content) for n in app.query(ModeNotice)]


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.3)


async def command(pilot, text: str, timeout: float = 30) -> str:
    """Run a slash command and return the notice it produced."""
    before = len(notices(pilot.app))
    await submit(pilot, text)
    deadline = time.monotonic() + timeout
    while len(notices(pilot.app)) <= before and time.monotonic() < deadline:
        await pilot.pause(0.1)
    shown = notices(pilot.app)
    return shown[-1] if len(shown) > before else ""


async def finish(pilot, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    while pilot.app.busy and time.monotonic() < deadline:
        await pilot.pause(0.05)
    await pilot.pause(0.3)


def tool_results(history, start: int = 0) -> list[tuple[str, str]]:
    names = {c.id: c.name for m in history for c in m.tool_calls}
    return [(names.get(m.tool_call_id, "?"), m.content) for m in history[start:]
            if m.role == "tool"]


async def flow(cfg) -> None:
    make_repo()
    manager = WorktreeManager(CWD)
    app = new_app(cfg, manager)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        agent = app.agent
        check("Agent 工具描述标注 Worktree 隔离",
              "worktree-writer：" in agent.registry.get("Agent").description
              and "（Worktree 隔离）" in agent.registry.get("Agent").description)

        print("E1 隔离子 Agent 修改文件", flush=True)
        start = len(agent.history)
        await submit(pilot, "请调用 Agent 工具，subagent_type 设为 worktree-writer，让它用 "
                            "write_file 把 scratch.txt 的全部内容改成 SUBAGENT（只有这一个单词）。"
                            "完成后用一句话告诉我结果。")
        await finish(pilot)
        sub = [c for n, c in tool_results(agent.history, start) if n == "Agent"]
        dirs = agent_dirs()
        check("E1: 主目录 scratch.txt 仍是 MAIN",
              (CWD / "scratch.txt").read_text(encoding="utf-8").strip() == "MAIN")
        changed = [d for d in dirs
                   if (d / "scratch.txt").read_text(encoding="utf-8").strip() == "SUBAGENT"]
        check("E1: Worktree 副本里是 SUBAGENT 且目录保留", len(changed) == 1,
              f"agent worktrees={len(dirs)}")
        check("E1: 结果带「Worktree 保留」说明",
              any("[Worktree 保留在" in c and "分支 worktree-agent-a" in c for c in sub))
        kept = len(dirs)

        print("E2 隔离子 Agent 只读", flush=True)
        start = len(agent.history)
        await submit(pilot, "请调用 Agent 工具，subagent_type 设为 worktree-writer，让它只读取 "
                            "README.md（不要修改任何文件），用一句话总结内容。拿到结果后转述给我。")
        await finish(pilot)
        sub = [c for n, c in tool_results(agent.history, start) if n == "Agent"]
        check("E2: 调用了隔离角色且结果不带保留说明",
              bool(sub) and all("[Worktree 保留在" not in c for c in sub), f"{len(sub)}")
        check("E2: 只读任务的 Worktree 已删除", len(agent_dirs()) == kept,
              f"{len(agent_dirs())} vs {kept}")

        print("E3 /worktree create / list / remove", flush=True)
        out = await command(pilot, "/worktree create demo-feature")
        check("E3: create 成功", "已创建 Worktree demo-feature" in out)
        listing = await command(pilot, "/worktree list")
        check("E3: list 含 demo-feature [手动]",
              any("demo-feature" in line and "[手动]" in line for line in listing.splitlines()))
        check("E3: 分支 worktree-demo-feature 存在",
              "worktree-demo-feature" in git("branch", "--format=%(refname:short)").split())
        out = await command(pilot, "/worktree remove demo-feature --discard")
        check("E3: remove --discard 后目录消失",
              "已删除" in out and not (WT_DIR / "demo-feature").exists())

        print("E4 变更保护", flush=True)
        await command(pilot, "/worktree create e4")
        write(WT_DIR / "e4" / "wip.txt", "未提交的修改\n")
        await command(pilot, "/worktree enter e4")
        out = await command(pilot, "/worktree exit --remove")
        check("E4: 有修改时 exit --remove 被拒",
              "--discard" in out and (WT_DIR / "e4").is_dir() and app.agent.ctx.cwd != CWD)
        out = await command(pilot, "/worktree exit --remove --discard")
        check("E4: --discard 后删除成功并回到项目目录",
              "并已删除" in out and not (WT_DIR / "e4").exists() and app.agent.ctx.cwd == CWD)

        print("E5 主 Agent 进入 Worktree", flush=True)
        await command(pilot, "/worktree create cwd-test")
        write(WT_DIR / "cwd-test" / "probe.txt", f"探针内容是 {PROBE}\n")
        out = await command(pilot, "/worktree enter cwd-test")
        check("E5: 进入成功，状态里的目录是 Worktree",
              "已进入" in out and app.work_dir() == WT_DIR / "cwd-test")
        start = len(agent.history)
        await submit(pilot, "请用 read_file 工具读取 probe.txt（相对路径），"
                            "把里面的探针内容告诉我。")
        await finish(pilot)
        reads = [c for n, c in tool_results(agent.history, start) if n == "read_file"]
        check("E5: 在 Worktree 中读到 probe.txt", any(PROBE in c for c in reads)
              and PROBE in agent.history[-1].content)
        await command(pilot, "/worktree exit")
        start = len(agent.history)
        await submit(pilot, "请再用 read_file 读取 probe.txt（相对路径），如实告诉我结果。")
        await finish(pilot)
        reads = [c for n, c in tool_results(agent.history, start) if n == "read_file"]
        check("E5: 退出后读不到（项目目录没有 probe.txt）",
              bool(reads) and all(PROBE not in c for c in reads), f"reads={len(reads)}")

        print("E6 名字校验", flush=True)
        bad1 = await command(pilot, "/worktree create ../etc")
        bad2 = await command(pilot, "/worktree create ..")
        good = await command(pilot, "/worktree create normal_one")
        check("E6: ../etc 与 .. 被拒", "不合法" in bad1 and "不合法" in bad2
              and not (CWD / ".mycoder" / "etc").exists())
        check("E6: normal_one 创建成功", "已创建" in good and (WT_DIR / "normal_one").is_dir())


async def main() -> None:
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    try:
        await flow(cfg)
    except Exception:
        traceback.print_exc()
        check("main: 脚本无异常", False)

    print("E6 日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("E6: 日志记录 Worktree 创建 / 删除 / 保留",
          "created (worktree-agent-a" in raw and "removed" in raw and " kept" in raw)
    check("E6: 日志里没有文件内容", PROBE not in raw and "SUBAGENT" not in raw)
    check("E6: 日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    subprocess.run(["git", "worktree", "prune"], cwd=str(CWD), capture_output=True)
    for d in (HOME, CWD):
        shutil.rmtree(d, ignore_errors=True)
    sys.exit(1 if failed else 0)


asyncio.run(main())
