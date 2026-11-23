"""Does the model answer environment questions from the environment section, without tools?

Fresh sessions (question first) and sessions where a file was edited first.
Prints tool labels and whether dir/date/branch were answered; no prompts, no keys.
"""

import asyncio
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

import httpx

import mycoder.providers  # noqa: F401
from mycoder import __version__
from mycoder.agent import Agent, TextChunk, ToolStarted
from mycoder.config import load_config
from mycoder.prompt import build_system_prompt, gather_environment
from mycoder.providers.base import SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.tools import ToolContext, default_registry

Q = "我现在在哪个目录？什么操作系统？今天几号？当前 git 分支叫什么？"


def project() -> Path:
    root = Path(tempfile.mkdtemp(prefix="mycoder_env_"))
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    g = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", "-b", "feature-x"], cwd=root, check=True)
    subprocess.run([*g, "add", "."], cwd=root, check=True)
    subprocess.run([*g, "commit", "-q", "-m", "init"], cwd=root, check=True)
    return root


async def turn(agent, text):
    tools, chunks = [], []
    async for ev in agent.start_turn(text).events():
        if isinstance(ev, ToolStarted):
            tools.append(f"{ev.display_name}({ev.key_arg})")
        elif isinstance(ev, TextChunk):
            chunks.append(ev.text)
    return tools, "".join(chunks)


async def session(cfg, edit_first: bool):
    cwd = project()
    try:
        env = gather_environment(cwd, __version__, cfg.model)
        async with httpx.AsyncClient() as client:
            agent = Agent(create_provider(cfg, client), default_registry(), ToolContext(cwd),
                          system=SystemPrompt(build_system_prompt(), env.render()))
            if edit_first:
                await turn(agent, "在 calc.py 里加一个 subtract(a, b) 函数。")
            tools, answer = await turn(agent, Q)
    finally:
        shutil.rmtree(cwd, ignore_errors=True)
    today = date.today()
    ok = {"dir": cwd.name in answer, "date": any(s in answer for s in (
        today.isoformat(), f"{today.month}月{today.day}日", f"{today.month} 月 {today.day} 日")),
        "branch": "feature-x" in answer}
    non_git = [t for t in tools if not (t.startswith("Bash(git ") and ";" not in t)]
    return tools, ok, non_git


async def main():
    cfg = load_config(Path.home() / ".mycoder" / "config.yaml", ["deepseek", "openai"]).providers[0]
    for edit_first, n in ((False, 6), (True, 3)):
        for i in range(n):
            tools, ok, non_git = await session(cfg, edit_first)
            tag = "改文件后" if edit_first else "新会话"
            print(f"{tag} #{i + 1}: 工具={tools} 非git工具={len(non_git)} "
                  f"答对={','.join(k for k, v in ok.items() if v)}", flush=True)


asyncio.run(main())
