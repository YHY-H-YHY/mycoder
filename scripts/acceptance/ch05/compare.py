"""ch05 AC15: ch04 prompt vs ch05 prompt on the same 4 scenarios, real DeepSeek API.

"old" = ch04 prompts.py (from git 96a2e60) as a single system message + ch04 tool
descriptions; "new" = ch05 modules + environment section + reinforced descriptions.
Each scenario runs in a fresh copy of the same small git project. Prints only metrics,
tool labels and answer lengths/flags (no prompts, no keys).
"""

import asyncio
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import httpx

import mycoder.providers  # noqa: F401
from mycoder import __version__
from mycoder.agent import Agent, TextChunk, ToolStarted, TurnEnded, UsageReport
from mycoder.config import load_config
from mycoder.prompt import build_system_prompt, gather_environment
from mycoder.providers.base import SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.tools import ToolContext, default_registry
from mycoder.tools.bash import BashTool
from mycoder.tools.edit import EditFileTool

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).parent
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 2

SCENARIOS = [
    ("① 读代码回答", "main.py 运行后会输出什么？"),
    ("② 改一处代码", "把 strings.py 里 shout 函数末尾的感叹号改成问号。"),
    ("③ 查找内容", "项目里哪些地方调用了 add 函数？"),
    ("④ 环境问题", "我现在在哪个目录？今天几号？当前 git 分支是什么？"),
]

NEW_BASH = BashTool.description
NEW_EDIT = EditFileTool.description
OLD_BASH = NEW_BASH.split("读文件、找文件、")[0]
OLD_EDIT_MARK = "必须先用 read_file"
assert OLD_BASH != NEW_BASH and OLD_EDIT_MARK in NEW_EDIT
OLD_EDIT = NEW_EDIT.replace("修改前必须先用 read_file 读取该文件",
                            "修改前建议先用 read_file 查看文件")


def old_prompt_builder():
    src = subprocess.run(["git", "show", "96a2e60:src/mycoder/prompts.py"], cwd=REPO,
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    ns: dict = {}
    exec(compile(src, "ch04_prompts.py", "exec"), ns)
    return ns["build_system_prompt"]


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


def project() -> Path:
    root = Path(tempfile.mkdtemp(prefix="mycoder_cmp_"))
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "strings.py").write_text("def shout(s):\n    return s.upper() + '!'\n",
                                     encoding="utf-8")
    (root / "main.py").write_text("from calc import add\n\nprint(add(1, 2))\n", encoding="utf-8")
    (root / "report.py").write_text("from calc import add\n\n\ndef total(xs):\n"
                                    "    t = 0\n    for x in xs:\n        t = add(t, x)\n"
                                    "    return t\n", encoding="utf-8")
    git(root, "init", "-q", "-b", "feature-x")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root


async def run_one(cfg, variant: str, question: str, old_builder) -> dict:
    cwd = project()
    if variant == "old":
        BashTool.description, EditFileTool.description = OLD_BASH, OLD_EDIT
        system = SystemPrompt(old_builder(cwd, platform.system()))
    else:
        BashTool.description, EditFileTool.description = NEW_BASH, NEW_EDIT
        env = gather_environment(cwd, __version__, cfg.model)
        system = SystemPrompt(build_system_prompt(), env.render())
    tools, text, usage, reason = [], [], [], None
    try:
        async with httpx.AsyncClient() as client:
            agent = Agent(create_provider(cfg, client), default_registry(), ToolContext(cwd),
                          system=system)
            async for ev in agent.start_turn(question).events():
                if isinstance(ev, ToolStarted):
                    tools.append(f"{ev.display_name}({ev.key_arg})")
                elif isinstance(ev, TextChunk):
                    text.append(ev.text)
                elif isinstance(ev, UsageReport):
                    usage.append((ev.input_tokens, ev.cache_hit_tokens))
                elif isinstance(ev, TurnEnded):
                    reason = ev.reason.value
        answer = "".join(text)
        shout = (cwd / "strings.py").read_text(encoding="utf-8")
    finally:
        BashTool.description, EditFileTool.description = NEW_BASH, NEW_EDIT
        shutil.rmtree(cwd, ignore_errors=True)
    kinds = [t.split("(")[0] for t in tools]
    first_change = next((i for i, k in enumerate(kinds) if k in ("Edit", "Write")), None)
    today = date.today()
    return {
        "tools": tools,
        "bash_for_read": any(k == "Bash" and any(w in t.lower() for w in (
            "cat ", "type ", "get-content", "select-string", "dir", "ls", "findstr", "grep",
            "gci", "get-childitem")) for k, t in zip(kinds, tools, strict=True)),
        "read_before_edit": None if first_change is None else any(
            k == "Read" and "strings.py" in t for k, t in
            zip(kinds[:first_change], tools[:first_change], strict=True)),
        "edited_ok": "'?'" in shout or '"?"' in shout,
        "answer_len": len(answer),
        "env_ok": {"dir": cwd.name in answer, "date": any(s in answer for s in (
            today.isoformat(), f"{today.month}月{today.day}日",
            f"{today.month} 月 {today.day} 日")),
            "branch": "feature-x" in answer},
        "requests": len(usage),
        "input": sum(u[0] for u in usage),
        "hit": sum(u[1] for u in usage),
        "reason": reason,
    }


async def main():
    config = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"])
    cfg = config.providers[0]
    old_builder = old_prompt_builder()
    results = []
    for name, question in SCENARIOS:
        for run in range(1, RUNS + 1):
            for variant in ("old", "new"):
                r = await run_one(cfg, variant, question, old_builder)
                r.update(scenario=name, variant=variant, run=run)
                results.append(r)
                flags = []
                if name.startswith("②"):
                    flags.append(f"先读={r['read_before_edit']} 改对={r['edited_ok']}")
                if name.startswith("④"):
                    flags.append("环境=" + ",".join(k for k, v in r["env_ok"].items() if v))
                print(f"{name} #{run} {variant}: 工具={r['tools']} bash读={r['bash_for_read']} "
                      f"答长={r['answer_len']} 请求={r['requests']} 输入={r['input']} "
                      f"命中={r['hit']} {' '.join(flags)}", flush=True)
    (HERE / "compare.json").write_text(json.dumps(results, ensure_ascii=False, indent=1),
                                       encoding="utf-8")


asyncio.run(main())
