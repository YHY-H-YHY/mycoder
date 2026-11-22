"""Check that the prompt cache really hits (ch05 spec F4 / AC6).

Runs two turns of the real agent against your configured provider in a throw-away
directory and prints input / output / cache-hit tokens for every request. Prints no keys,
prompts or file contents.

    python scripts/cache_check.py                     # first provider in the config
    python scripts/cache_check.py --provider NAME
    python scripts/cache_check.py --protocol openai --base-url https://api.deepseek.com
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
import tempfile
from pathlib import Path

import httpx

from mycoder import __version__, paths
from mycoder.agent import Agent, TurnEnded, TurnFailed, UsageReport
from mycoder.config import load_config
from mycoder.permission import Mode, PermissionEngine
from mycoder.prompt import build_system_prompt, gather_environment
from mycoder.providers import available_protocols
from mycoder.providers.base import SystemPrompt
from mycoder.providers.registry import create_provider
from mycoder.tools import ToolContext, default_registry

TURNS = [
    "读 calc.py 和 notes.txt，在 calc.py 里加一个 subtract(a, b) 函数，"
    "然后用 python 运行一个简单的检查确认它能用。",
    "calc.py 现在有哪些函数？一句话回答。",
]

CALC = 'def add(a, b):\n    """Return a + b."""\n    return a + b\n'
NOTES = "calc.py 是一个很小的计算模块，函数都要有 docstring。\n"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="mycoder prompt-cache check")
    parser.add_argument("--config", type=Path, help="config file (default: the usual lookup)")
    parser.add_argument("--provider", help="provider name (default: the first one)")
    parser.add_argument("--protocol", help="override the provider's protocol")
    parser.add_argument("--base-url", help="override the provider's base_url")
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    config_path = args.config or paths.find_config(Path.cwd())
    if config_path is None:
        print("找不到配置文件", file=sys.stderr)
        return 1
    config = load_config(config_path, available_protocols())
    cfg = next((p for p in config.providers if p.name == args.provider), None) \
        if args.provider else config.providers[0]
    if cfg is None:
        print(f"配置里没有名为 {args.provider} 的 provider", file=sys.stderr)
        return 1
    if args.protocol or args.base_url:
        cfg = dataclasses.replace(cfg, protocol=args.protocol or cfg.protocol,
                                  base_url=args.base_url or cfg.base_url)
    print(f"provider={cfg.name} protocol={cfg.protocol} model={cfg.model}")

    rows: list[tuple[int, int, int, int, int]] = []  # turn, iteration, in, out, hit
    with tempfile.TemporaryDirectory(prefix="mycoder_cache_") as tmp:
        work = Path(tmp)
        (work / "calc.py").write_text(CALC, encoding="utf-8")
        (work / "notes.txt").write_text(NOTES, encoding="utf-8")
        env = gather_environment(work, __version__, cfg.model)
        async with httpx.AsyncClient() as client:
            # Non-interactive: bypassPermissions, so no turn waits for approval. The
            # blacklist and the sandbox (the temp dir) still apply.
            agent = Agent(create_provider(cfg, client), default_registry(), ToolContext(work),
                          system=SystemPrompt(build_system_prompt(), env.render()),
                          permissions=PermissionEngine.load(work))
            for k, text in enumerate(TURNS, 1):
                iteration = 0
                async for event in agent.start_turn(text, Mode.BYPASS).events():
                    if isinstance(event, UsageReport):
                        iteration += 1
                        rows.append((k, iteration, event.input_tokens, event.output_tokens,
                                     event.cache_hit_tokens))
                        pct = event.cache_hit_tokens * 100 // max(event.input_tokens, 1)
                        print(f"回合 {k} 迭代 {iteration}：输入 {event.input_tokens}，"
                              f"输出 {event.output_tokens}，缓存命中 {event.cache_hit_tokens}"
                              f"（{pct}%）")
                    elif isinstance(event, TurnFailed):
                        print(f"回合 {k} 出错：{event.error}")
                    elif isinstance(event, TurnEnded):
                        print(f"回合 {k} 结束：{event.reason.value}，{event.elapsed:.1f}s")

    if not rows:
        print("没有收到任何用量信息")
        return 1
    later = rows[1:]
    total_in = sum(r[2] for r in rows)
    total_hit = sum(r[4] for r in rows)
    print(f"共 {len(rows)} 次请求，输入合计 {total_in}，命中合计 {total_hit}"
          f"（{total_hit * 100 // max(total_in, 1)}%）")
    print("第 2 次及以后的请求命中 > 0：" + ("是" if later and all(r[4] > 0 for r in later)
                                       else "否"))
    return 0


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
