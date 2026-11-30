"""ch15 end-to-end scenarios: the real MyCoderApp (headless) + the real model API, in a
temporary git repository.

E1 TeamCreate + an in-process teammate writes and commits a file in its own Worktree;
   the lead gets an idle <team-update> automatically; a SendMessage continues the same
   conversation
E2 the lead merges the teammate's branch into main; the shared task list with a
   dependency
E3 plan approval: a plan-mode teammate submits a plan, the lead approves, the teammate
   then works in default mode
E4 shutdown_request / shutdown_response: the teammate leaves the team, its Worktree stays
E5 the Windows Terminal backend (``wt split-pane`` simulated by starting the same command
   line directly): a separate teammate process, pid file, a second message, force delete
   stops it
E6 Coordinator mode: badge, prompt suffix, no write tools for the lead, bash works
E7 /team list / info / kill, then /team delete --force cleans everything up
E8 log check
The lead runs in bypassPermissions (as if the user approved everything); teammates are
always dontAsk.
Prints results only: never prompts, replies, file contents or the api_key.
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
from mycoder import coordinator, paths
from mycoder.command import build_registry
from mycoder.config import AppConfig, load_config
from mycoder.logging_setup import setup_logging
from mycoder.permission import Mode, PermissionEngine
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.subagent import AgentCatalog, AgentRoots
from mycoder.team import BackendType, MessageType, TaskBoard
from mycoder.team.backend import new_backend, run_command
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ModeNotice
from mycoder.worktree import WorktreeManager

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch15_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch15_proj_")).resolve()
TEAMS = HOME / "teams"
WT_DIR = CWD / ".mycoder" / "worktrees"
CONFIG = Path.home() / ".mycoder" / "config.yaml"
PROBE = "PROBE-7731"  # only inside one teammate file: never in the log
MAIL: list[tuple[str, object]] = []
PANES: list[subprocess.Popen] = []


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
    write(CWD / "README.md", "# 演示项目\n这是一个用来验收 Agent Team 的小项目。\n")
    git("add", "-A")
    git("commit", "-q", "-m", "init")


def new_app(cfg, *, coordinated: bool = False) -> MyCoderApp:
    empty = HOME / "skills"
    empty.mkdir(parents=True, exist_ok=True)
    skills = Catalog(SkillRoots(CWD / ".mycoder" / "skills", empty, BUILTIN_DIR))
    skills.load()
    agents = AgentCatalog(AgentRoots(CWD / ".mycoder" / "agents", HOME / "agents"))
    agents.load()
    app = MyCoderApp(AppConfig([cfg]), cwd=CWD,
                     permissions=PermissionEngine.load(CWD, home=HOME).allow_temp_dirs(),
                     commands=build_registry(), skills=skills, agents=agents,
                     worktrees=WorktreeManager(CWD), coordinator=coordinated,
                     config_path=CONFIG, team_dir=TEAMS)
    original = app.deliver_team_mail

    def record(items):
        MAIL.extend(items)
        original(items)

    app.deliver_team_mail = record
    app.mode = Mode.BYPASS  # no one answers approval prompts in this script
    return app


def notices(app) -> list[str]:
    return [str(n.content) for n in app.query(ModeNotice)]


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.3)


async def command(pilot, text: str, timeout: float = 30) -> str:
    before = len(notices(pilot.app))
    await submit(pilot, text)
    deadline = time.monotonic() + timeout
    while len(notices(pilot.app)) <= before and time.monotonic() < deadline:
        await pilot.pause(0.1)
    shown = notices(pilot.app)
    return shown[-1] if len(shown) > before else ""


async def wait_until(pilot, pred, timeout: float = 300) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await pilot.pause(0.25)
    return bool(pred())


async def settle(pilot, timeout: float = 300) -> None:
    """Until the lead is idle, no teammate runs and no lead mail is pending."""
    app = pilot.app

    def quiet() -> bool:
        team_busy = app.tasks is not None and bool(app.tasks.running)
        return not app.busy and not team_busy

    await wait_until(pilot, quiet, timeout)
    await pilot.pause(2.5)  # one more mail poll
    await wait_until(pilot, quiet, timeout)


def tool_calls(history, start: int = 0) -> list[str]:
    return [c.name for m in history[start:] for c in m.tool_calls]


def member(app, team_name: str, name: str):
    team = app.team_manager.get(team_name)
    if team is None:
        return None
    team.reload_members_locked()
    return team.member(name)


async def simulated_wt(args: list[str]):
    """``wt -w 0 split-pane ... -- <cmd>``: start <cmd> directly (no terminal window here)."""
    if args and args[0] == "wt":
        cmd = args[args.index("--") + 1:]
        cwd = args[args.index("-d") + 1]
        log = open(HOME / f"pane-{len(PANES)}.out", "wb")  # noqa: SIM115
        PANES.append(subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=log,
                                      stderr=subprocess.STDOUT))
        return 0, "", ""
    return await run_command(args)


def idle_from(name: str) -> bool:
    return any(m.from_ == name and m.text.startswith("[idle]") for _, m in MAIL)


async def flow(cfg) -> None:
    make_repo()
    app = new_app(cfg)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        agent = app.agent
        teams = app.team_manager
        teams._detect = lambda: BackendType.IN_PROCESS
        names0 = [s.name for s in agent._tools(Mode.DEFAULT)]
        check("初始：TeamCreate 可见、TeamTask* 隐藏",
              "TeamCreate" in names0 and "TeamTaskList" not in names0)

        print("E1 TeamCreate + 同进程队员", flush=True)
        start = len(agent.history)
        await submit(pilot, (
            "请先用 TeamCreate 创建名为 demo 的团队，然后用 Agent 工具派生一名队员："
            "team_name=demo，name=alice，description=写文件，prompt 为：「在你的工作目录里用 "
            f"write_file 创建 hello.txt，内容只有一行 HELLO {PROBE}；然后用 bash 执行 "
            "git add hello.txt 和 git commit -m add-hello。完成后一句话汇报。」"
            "派完就停手，等队员汇报；收到汇报后先不要合并，一句话告诉我结果即可。"))
        ok = await wait_until(pilot, lambda: idle_from("alice"), 300)
        await settle(pilot)
        calls = tool_calls(agent.history, start)
        check("E1: 调用了 TeamCreate 和 Agent", "TeamCreate" in calls and "Agent" in calls,
              ",".join(calls[:6]))
        hello = WT_DIR / "team-demo+alice" / "hello.txt"
        check("E1: 队员在自己的 Worktree 里写了 hello.txt",
              hello.is_file() and PROBE in hello.read_text(encoding="utf-8"))
        check("E1: 队员在分支上提交了",
              "add-hello" in git("log", "--oneline", "worktree-team-demo+alice"))
        check("E1: Lead 自动收到 idle <team-update>", ok)
        m = member(app, "demo", "alice")
        check("E1: config.json 记录 alice（in-process，已空闲）",
              m is not None and m.backend_type is BackendType.IN_PROCESS and m.is_active is False)
        names1 = [s.name for s in agent._tools(Mode.DEFAULT)]
        check("E1: 建团后 TeamTask* 可见", "TeamTaskList" in names1 and "TeamTaskUpdate" in names1)

        print("E1b SendMessage 续派", flush=True)
        idles = sum(m.from_ == "alice" and m.text.startswith("[idle]") for _, m in MAIL)
        await submit(pilot, "请用 SendMessage 让 alice 在 hello.txt 末尾追加一行 world，然后 "
                            "git commit -am add-world。发完就停手；收到汇报后先不要合并。")
        again = await wait_until(pilot, lambda: sum(
            m.from_ == "alice" and m.text.startswith("[idle]") for _, m in MAIL) > idles, 300)
        await settle(pilot)
        text = hello.read_text(encoding="utf-8") if hello.is_file() else ""
        check("E1b: alice 继续工作并提交 world", again and "world" in text
              and "add-world" in git("log", "--oneline", "worktree-team-demo+alice"))
        users = [x for x in teams._agents[m.agent_id].history if x.role == "user"] if m else []
        check("E1b: 同一个对话（第二段能看到第一段）", len(users) >= 2
              and "hello.txt" in users[0].content and "<team-context>" not in users[-1].content)

        print("E2 Lead 合并队员分支", flush=True)
        if not (CWD / "hello.txt").exists():
            await submit(pilot, "请在项目根目录用 bash 执行 git merge worktree-team-demo+alice "
                                "--no-ff -m merge-alice，把 alice 的分支合并进来，然后一句话汇报。")
            await settle(pilot)
        merged = (CWD / "hello.txt").read_text(encoding="utf-8") \
            if (CWD / "hello.txt").is_file() else ""
        if "world" not in merged:
            await submit(pilot, "请在项目根目录用 bash 执行 git merge worktree-team-demo+alice "
                                "--no-ff -m merge-alice-2，把 alice 的最新提交合并进来。")
            await settle(pilot)
            merged = (CWD / "hello.txt").read_text(encoding="utf-8") \
                if (CWD / "hello.txt").is_file() else ""
        check("E2: hello.txt 已合并到主线（两行）",
              "add-world" in git("log", "--oneline") and len(merged.strip().splitlines()) == 2
              and "world" in merged)

        print("E2b 共享任务清单", flush=True)
        await submit(pilot, (
            "请用 TeamTaskCreate 在 demo 团队建两个任务：任务A「整理 README」，任务B「补充 "
            "CHANGELOG」，B 依赖 A（blocked_by 填 A 的 id），负责人都是 alice。然后用 "
            "SendMessage 告诉 alice：用 TeamTaskUpdate 把任务A 标为 completed，不需要做其他事。"
            "派完就停手。"))
        board = TaskBoard(TEAMS / "demo" / "tasks.json")

        async def ready_b() -> bool:
            try:
                items = await board.list()
            except Exception:
                return False
            done_a = [t for t, _ in items if t.status.value == "completed" and not t.blocked_by]
            return any(t.blocked_by and r for t, r in items) and bool(done_a)

        ok_tasks = False
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline and not ok_tasks:
            ok_tasks = await ready_b()
            await pilot.pause(0.5)
        await settle(pilot)
        items = await board.list()
        check("E2b: 两个任务、B 依赖 A、A 完成后 B 变为 ready", ok_tasks and len(items) == 2,
              f"{[(t.status.value, len(t.blocked_by), r) for t, r in items]}")

        print("E3 Plan 审批", flush=True)
        await submit(pilot, (
            "请用 Agent 工具派生队员：team_name=demo，name=bob，description=计划任务，"
            "plan_mode_required=true，prompt 为：「目标：在工作目录创建 plan.txt，内容 PLAN-OK，"
            "并 git add、git commit -m add-plan。先提交计划等 Lead 批准再动手。」"
            "收到 bob 的计划审批请求时，请直接用 plan_approval_response 批准（approve=true）。"
            "派完就停手。"))
        got_plan = await wait_until(pilot, lambda: any(
            m.type is MessageType.PLAN_APPROVAL_REQUEST and m.from_ == "bob" for _, m in MAIL),
            300)
        done = await wait_until(pilot, lambda: (WT_DIR / "team-demo+bob" / "plan.txt").is_file(),
                                400)
        await settle(pilot)
        check("E3: Lead 收到 bob 的 plan_approval_request", got_plan)
        bob = member(app, "demo", "bob")
        binding = teams._bindings.get(bob.agent_id) if bob else None
        check("E3: 批准后 bob 回到 default 并写出 plan.txt",
              done and binding is not None and binding.mode is Mode.DEFAULT)
        users = [r for r in teams._agents[bob.agent_id].history if r.role == "user"] if bob else []
        check("E3: bob 首段消息带 <team-context> 与 <incoming-messages>",
              bool(users) and "<team-context>" in users[0].content
              and "<incoming-messages>" in users[0].content)

        print("E4 shutdown", flush=True)
        await submit(pilot, "请用 SendMessage 给 alice 发送 type=shutdown_request 的消息，"
                            "请她收工。发完就停手。")
        gone = await wait_until(pilot, lambda: member(app, "demo", "alice") is None, 300)
        await settle(pilot)
        check("E4: alice 同意收工并离开团队", gone)
        check("E4: Lead 收到 shutdown_response 和 [shutdown] 通知",
              any(m.type is MessageType.SHUTDOWN_RESPONSE and m.approve is True
                  for _, m in MAIL)
              and any(m.text.startswith("[shutdown] alice") for _, m in MAIL))
        check("E4: alice 的 Worktree 保留", (WT_DIR / "team-demo+alice").is_dir())

        print("E7a /team kill", flush=True)
        out = await command(pilot, "/team kill bob")
        check("E7a: /team kill 移除 bob，Worktree 保留", "已终止队员 bob" in out
              and member(app, "demo", "bob") is None and (WT_DIR / "team-demo+bob").is_dir())

        print("E5 Windows Terminal 后端（独立进程）", flush=True)
        teams._detect = lambda: BackendType.WINDOWS_TERMINAL
        teams._backend_factory = lambda kind, **kw: new_backend(kind, run=simulated_wt, **kw)
        wt_team = await teams.create("pane")
        await submit(pilot, (
            "请用 Agent 工具派生队员：team_name=pane，name=carol，description=写文件，prompt 为："
            "「在工作目录用 write_file 创建 carol.txt，内容 CAROL，然后 git add carol.txt、"
            "git commit -m add-carol。完成后一句话汇报。」派完就停手；收到汇报后先不要合并。"))
        carol_ok = await wait_until(pilot, lambda: idle_from("carol"), 300)
        await settle(pilot)
        wt_team.reload_members_locked()
        carol = wt_team.member("carol")
        check("E5: carol 以 windows-terminal 后端独立运行",
              carol is not None and carol.backend_type is BackendType.WINDOWS_TERMINAL
              and carol.pane_id == f"wt:{carol.agent_id}" and len(PANES) == 1)
        check("E5: 独立进程写入并提交 carol.txt",
              (WT_DIR / "team-pane+carol" / "carol.txt").is_file()
              and "add-carol" in git("log", "--oneline", "worktree-team-pane+carol"))
        check("E5: Lead 收到 carol 的 idle 通知", carol_ok)
        alive = carol is not None and await teams.backend(carol.backend_type).alive(
            carol, wt_team.mailbox_dir)
        check("E5: pid 文件在、进程仍在等下一条消息", alive)
        idles = sum(m.from_ == "carol" and m.text.startswith("[idle]") for _, m in MAIL)
        await teams.send(app.agent, "carol", "请在 carol.txt 末尾追加一行 SECOND，然后 "
                                             "git commit -am add-second，完成后一句话汇报。")
        second = await wait_until(pilot, lambda: sum(
            m.from_ == "carol" and m.text.startswith("[idle]") for _, m in MAIL) > idles, 300)
        await settle(pilot)
        check("E5: 第二条消息也完成（同一进程）", second and len(PANES) == 1
              and "add-second" in git("log", "--oneline", "worktree-team-pane+carol"))

        print("E7 /team list / info / delete --force", flush=True)
        listing = await command(pilot, "/team list")
        check("E7: list 列出 demo 与 pane", "demo" in listing and "pane" in listing)
        info = await command(pilot, "/team info pane")
        check("E7: info 显示 carol 的 worktree、分支与窗格", "carol" in info
              and "worktree-team-pane+carol" in info and "wt:agent-" in info)
        out = await command(pilot, "/team delete pane --force")
        exited = await wait_until(pilot, lambda: bool(PANES) and PANES[0].poll() is not None,
                                  20)
        check("E5: 强制删除 Team 结束了队员进程", "已删除 Team pane" in out and exited
              and not (TEAMS / "pane").exists() and not (WT_DIR / "team-pane+carol").exists())
        out = await command(pilot, "/team delete demo --force")
        leftovers = [p.name for p in WT_DIR.iterdir() if p.name.startswith("team-")] \
            if WT_DIR.is_dir() else []
        check("E7: 全部强制删除后没有残留",
              "已删除 Team demo" in out and not any(TEAMS.iterdir()) and leftovers == [],
              ",".join(leftovers))

    print("E6 Coordinator 模式", flush=True)

    def cfg_with(flag: bool):
        return type("C", (), {"coordinator_mode": flag})()

    check("E6: 两把锁（配置 + 环境变量）",
          coordinator.is_enabled(cfg_with(True), {coordinator.ENV: "1"})
          and not coordinator.is_enabled(cfg_with(True), {})
          and not coordinator.is_enabled(cfg_with(False), {coordinator.ENV: "1"}))
    app = new_app(cfg, coordinated=True)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        mode = str(app.status.query_one("#status-mode").content)
        names = [s.name for s in app.agent._tools(Mode.DEFAULT)]
        check("E6: 状态栏显示 [COORDINATOR]", "[COORDINATOR]" in mode)
        check("E6: Lead 没有写工具", "write_file" not in names and "edit_file" not in names
              and "Agent" in names and "bash" in names)
        start = len(app.agent.history)
        await submit(pilot, "请把 notes.txt 写成一行 NOTE（如果你不能写文件，"
                            "就一句话说明你会怎么安排，这次不要真的派人）。")
        await settle(pilot, 120)
        calls = tool_calls(app.agent.history, start)
        check("E6: Lead 未调用写文件工具", "write_file" not in calls and "edit_file" not in calls
              and not (CWD / "notes.txt").exists(), ",".join(calls))
        start = len(app.agent.history)
        await submit(pilot, "请用 bash 执行 git status，一句话告诉我结果。")
        await settle(pilot, 120)
        results = [x for x in app.agent.history[start:] if x.role == "tool"]
        check("E6: bash 执行 git status 成功", "bash" in tool_calls(app.agent.history, start)
              and any("branch" in x.content.lower() or "分支" in x.content for x in results))


async def main() -> None:
    config = load_config(CONFIG, ["deepseek", "openai"])
    setup_logging(paths.logs_dir(), config.secrets())
    log_file = paths.logs_dir() / "mycoder.log"
    offset = log_file.stat().st_size if log_file.exists() else 0
    cfg = dataclasses.replace(config.providers[0], thinking=False)
    try:
        await flow(cfg)
    except Exception:
        traceback.print_exc()
        check("main: 脚本无异常", False)
    finally:
        for p in PANES:
            if p.poll() is None:
                p.kill()

    print("E8 日志检查（只输出 True/False）", flush=True)
    raw = log_file.read_bytes()[offset:].decode("utf-8", errors="replace")
    check("E8: 日志记录 Team 创建 / 队员启动 / 段落", "team demo created" in raw
          and "spawned" in raw and "segment started" in raw)
    check("E8: 日志里没有文件内容", PROBE not in raw)
    check("E8: 日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    subprocess.run(["git", "worktree", "prune"], cwd=str(CWD), capture_output=True)
    if os.environ.get("KEEP") != "1":
        for d in (HOME, CWD):
            shutil.rmtree(d, ignore_errors=True)
    sys.exit(1 if failed else 0)


asyncio.run(main())
