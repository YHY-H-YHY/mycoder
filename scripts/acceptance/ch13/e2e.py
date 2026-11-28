"""ch13 end-to-end scenarios: the real MyCoderApp (headless) + the real model API.

E1 Explore sub-agent investigates the project; the main agent answers from its result
E2 run_in_background: the notification reaches the next request, the reply uses it
E3 Fork: the first fork request repeats the parent's prefix; the server reports cache hits
E4 dontAsk project role runs bash without asking; general-purpose asks, labelled
E5 TaskList / TaskGet / SendMessage called by the real model
E6 log check
The project and the user level are temp dirs. Prints results only: never prompts, replies,
file contents or the api_key.
"""

import asyncio
import dataclasses
import shutil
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
from mycoder.providers.base import UsageEvent
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.subagent import FORK_TAG, AgentCatalog, AgentRoots
from mycoder.task import TaskStatus
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ApprovalPrompt, ModeNotice

SIZE = (120, 40)
RESULTS: list[tuple[str, bool, str]] = []
HOME = Path(tempfile.mkdtemp(prefix="mycoder_ch13_home_"))
CWD = Path(tempfile.mkdtemp(prefix="mycoder_ch13_proj_"))
CODE = "KIWI-7731"  # inside a project file: only a sub-agent reading it can know it
SECRET = "MANGO-4410"  # the background task's answer: must not reach the log
REQUESTS: list[dict] = []
ASKED: list[str] = []  # approval titles seen


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""), flush=True)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def record(provider) -> None:
    """Keep what each request looked like (shared by the children: same provider object)."""
    original = provider.stream_chat

    async def wrapped(system, messages, **kw):
        entry = {"system": system, "messages": list(messages),
                 "tools": [t.name for t in kw.get("tools", ())],
                 "reminder": kw.get("reminder", ""), "usage": None,
                 "fork": any(m.role == "user" and FORK_TAG in m.content for m in messages)}
        REQUESTS.append(entry)
        async for event in original(system, messages, **kw):
            if isinstance(event, UsageEvent):
                entry["usage"] = event
            yield event

    provider.stream_chat = wrapped


def new_app(cfg) -> MyCoderApp:
    empty = HOME / "skills"
    empty.mkdir(parents=True, exist_ok=True)
    skills = Catalog(SkillRoots(CWD / ".mycoder" / "skills", empty, BUILTIN_DIR))
    skills.load()
    agents = AgentCatalog(AgentRoots(CWD / ".mycoder" / "agents", HOME / "agents"))
    warnings = agents.load()
    check("Agent 定义加载无警告", warnings == [], "; ".join(warnings))
    return MyCoderApp(AppConfig([cfg]), cwd=CWD,
                      permissions=PermissionEngine.load(CWD, home=HOME),
                      commands=build_registry(), skills=skills, agents=agents)


def notices(app) -> list[str]:
    return [str(n.content) for n in app.query(ModeNotice)]


async def submit(pilot, text: str) -> None:
    pilot.app.prompt.text = text
    await pilot.press("enter")
    await pilot.pause(0.3)


async def answer_prompts(pilot, handled: list) -> None:
    for prompt in pilot.app.query(ApprovalPrompt):
        if prompt.pending and prompt not in handled:
            handled.append(prompt)
            ASKED.append(prompt.plain)
            await pilot.pause(0.1)
            prompt.focus()
            await pilot.press("1")  # allow once


async def finish(pilot, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    handled: list = []
    while pilot.app.busy and time.monotonic() < deadline:
        await answer_prompts(pilot, handled)
        await pilot.pause(0.05)
    await pilot.pause(0.3)


async def wait_task(pilot, task, timeout: float = 300) -> None:
    deadline = time.monotonic() + timeout
    handled: list = []
    while not task.status.terminal and time.monotonic() < deadline:
        await answer_prompts(pilot, handled)
        await pilot.pause(0.1)
    await pilot.pause(0.5)


def tool_results(history, start: int = 0) -> list[tuple[str, str]]:
    names = {c.id: c.name for m in history for c in m.tool_calls}
    return [(names.get(m.tool_call_id, "?"), m.content) for m in history[start:]
            if m.role == "tool"]


def children(since: int) -> list[dict]:
    return [r for r in REQUESTS[since:] if "Agent" not in r["tools"] and not r["fork"]]


async def flow(cfg) -> None:
    write(CWD / "docs" / "secret.txt", f"项目暗号是 {CODE}\n")
    write(CWD / "data" / "answer.txt", f"后台答案是 {SECRET}\n")
    write(CWD / "src" / "app.py", "def main():\n    return 42\n")
    write(CWD / ".mycoder" / "agents" / "runner.md",
          "---\nname: runner\ndescription: 执行 shell 命令并汇报输出\n"
          "permissionMode: dontAsk\nmaxTurns: 6\n---\n"
          "你负责执行用户给的 shell 命令（用 bash 工具），然后用一句话汇报输出。")
    app = new_app(cfg)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        agent = app.agent
        record(agent.provider)
        names = agent.registry.names()
        check("工具注册：Agent 与 4 个任务工具，load_skill 最后",
              names[-6:] == ["Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage",
                             "load_skill"], ",".join(names[-6:]))

        print("E1 Explore 子 Agent", flush=True)
        mark = len(REQUESTS)
        await submit(pilot, "请调用 Agent 工具，subagent_type 设为 Explore，让它在项目里找到"
                            "写有「项目暗号」的文件并读出暗号。拿到结果后用一句话告诉我暗号。")
        await finish(pilot)
        results = tool_results(agent.history)
        sub = [c for n, c in results if n == "Agent"]
        kids = children(mark)
        check("E1: 主 Agent 调用了 Agent 工具", bool(sub), f"{len(sub)}")
        check("E1: 子 Agent 请求不含 write_file / edit_file / Agent",
              bool(kids) and all(not {"write_file", "edit_file", "Agent"} & set(r["tools"])
                                 for r in kids), f"child requests={len(kids)}")
        check("E1: 子 Agent 从空对话开始（首条只有任务）",
              bool(kids) and [m.role for m in kids[0]["messages"]] == ["user"])
        check("E1: 子结果和最终回复都含暗号",
              any(CODE in c for c in sub) and CODE in agent.history[-1].content)

        print("E2 后台任务与通知", flush=True)
        await submit(pilot, "请调用 Agent 工具：subagent_type 设为 general-purpose，"
                            "run_in_background 设为 true，name 设为 scout，让它读取 "
                            "data/answer.txt 并原样返回其中的答案。启动后直接回复「已启动」，"
                            "不要等待。")
        await finish(pilot)
        tasks = app.tasks.list()
        check("E2: 后台任务已启动、本轮不等待", len(tasks) == 1 and tasks[0].name == "scout",
              f"{len(tasks)}")
        if tasks:
            await wait_task(pilot, tasks[0])
            task = tasks[0]
            check("E2: 任务完成且结果正确",
                  task.status is TaskStatus.COMPLETED and SECRET in task.result,
                  task.status.value)
            check("E2: 对话区出现完成提示",
                  any(n.startswith(f"⚑ 后台任务 {task.id}") for n in notices(app)))
            mark = len(REQUESTS)
            await submit(pilot, "后台任务 scout 的答案是什么？用一句话回答。")
            await finish(pilot)
            first = REQUESTS[mark] if len(REQUESTS) > mark else {"reminder": ""}
            check("E2: 下一次请求带 <task-notification>",
                  "<task-notification>" in first["reminder"] and SECRET in first["reminder"])
            check("E2: 通知只发一次",
                  all("<task-notification>" not in r["reminder"] for r in REQUESTS[mark + 1:]))
            check("E2: 主 Agent 引用了结果", SECRET in agent.history[-1].content)

        print("E5 TaskList / TaskGet / SendMessage", flush=True)
        start = len(agent.history)
        await submit(pilot, "请依次调用：1) TaskList 查看后台任务；2) 对 scout 任务调用 TaskGet；"
                            "3) 调用 SendMessage，name 为 scout，message 为「再读取 src/app.py，"
                            "告诉我 main 返回什么」。然后用一句话汇报。")
        await finish(pilot)
        results = dict(tool_results(agent.history, start))
        check("E5: TaskList 成功", "TaskList" in results and "scout" in results["TaskList"])
        check("E5: TaskGet 成功", "TaskGet" in results and SECRET in results["TaskGet"])
        check("E5: SendMessage 续派成功",
              "SendMessage" in results and '"resumed"' in results["SendMessage"])
        if app.tasks.list():
            task = app.tasks.list()[0]
            await wait_task(pilot, task)
            check("E5: 续派后同一任务再次完成", task.status is TaskStatus.COMPLETED
                  and "42" in task.result and len(app.tasks.list()) == 1)

        print("E3 Fork 与缓存", flush=True)
        mark = len(REQUESTS)
        before = len(app.tasks.list())
        await submit(pilot, "请调用 Agent 工具做一次 fork：不要填写 subagent_type，"
                            "description 写「统计文件」，prompt 写「用 glob 工具统计项目里 .txt "
                            "文件的个数，以 Scope: 开头汇报」。启动后直接回复「已分出」。")
        await finish(pilot)
        tasks = app.tasks.list()
        check("E3: fork 任务在后台启动", len(tasks) == before + 1)
        if len(tasks) > before:
            await wait_task(pilot, tasks[-1])
            forks = [r for r in REQUESTS[mark:] if r["fork"]]
            parent = [r for r in REQUESTS[mark:] if not r["fork"] and "Agent" in r["tools"]]
            ok = bool(forks) and bool(parent)
            if ok:
                f0, p0 = forks[0], parent[0]
                same = (f0["system"] == p0["system"] and f0["tools"] == p0["tools"]
                        and f0["messages"][:len(p0["messages"])] == p0["messages"])
                check("E3: fork 首个请求的系统提示、工具、消息前缀与父一致", same)
                hit = f0["usage"].cache_hit_tokens if f0["usage"] else 0
                total = f0["usage"].input_tokens if f0["usage"] else 0
                check("E3: DeepSeek 报告缓存命中 > 0", hit > 0, f"hit={hit}/{total}")
            else:
                check("E3: 找到 fork 请求", False, f"forks={len(forks)}")
            check("E3: fork 任务完成", tasks[-1].status is TaskStatus.COMPLETED,
                  tasks[-1].status.value)

        print("E4 dontAsk 与审批标签", flush=True)
        ASKED.clear()
        start = len(agent.history)
        await submit(pilot, "请调用 Agent 工具，subagent_type 设为 runner，让它执行命令 "
                            "echo RUNNER-OK，然后用一句话告诉我输出。")
        await finish(pilot)
        sub = [c for n, c in tool_results(agent.history, start) if n == "Agent"]
        check("E4: runner（dontAsk）执行 bash 未弹审批",
              ASKED == [] and any("RUNNER-OK" in c for c in sub), f"asked={len(ASKED)}")
        ASKED.clear()
        start = len(agent.history)
        await submit(pilot, "请调用 Agent 工具，subagent_type 设为 general-purpose，让它用 "
                            "bash 工具执行 echo GP-OK 并汇报输出。")
        await finish(pilot)
        sub = [c for n, c in tool_results(agent.history, start) if n == "Agent"]
        check("E4: general-purpose 执行 bash 时审批标题带 [来自 SubAgent general-purpose]",
              any("[来自 SubAgent general-purpose]" in a for a in ASKED), f"asked={len(ASKED)}")
        check("E4: 批准后命令执行", any("GP-OK" in c for c in sub))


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
    check("E6: 日志记录子 Agent 与后台任务", "subagent Explore start" in raw
          and "launched" in raw and "resumed by SendMessage" in raw)
    check("E6: 日志里没有任务内容", CODE not in raw and SECRET not in raw)
    check("E6: 日志里没有 api_key", config.providers[0].api_key not in raw)

    failed = [r for r in RESULTS if not r[1]]
    print(f"\nRESULTS: {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS")
    for name, _, detail in failed:
        print(f"  FAIL  {name}  {detail}")
    for d in (HOME, CWD):
        shutil.rmtree(d, ignore_errors=True)
    sys.exit(1 if failed else 0)


asyncio.run(main())
