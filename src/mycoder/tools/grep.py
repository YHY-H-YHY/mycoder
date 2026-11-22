"""grep: search file contents line by line with a regular expression."""

from __future__ import annotations

import asyncio
import re
import threading
from pathlib import Path
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import (
    GREP_MAX_FILE_BYTES,
    GREP_MAX_LINE_CHARS,
    GREP_MAX_MATCHES,
    SKIP_DIRS,
)
from mycoder.tools.text import (
    display_path,
    glob_to_regex,
    is_binary_file,
    one_line,
    truncation_note,
    walk_files,
)


class GrepTool(Tool):
    name = "grep"
    display_name = "Grep"
    key_param = "pattern"
    read_only = True
    description = (
        "用正则表达式（Python re 语法，区分大小写）逐行搜索文件内容，"
        "返回「路径:行号:该行内容」（路径相对于工作目录）。"
        "可用 path 限定文件或目录，用 glob 按文件名过滤（例如 *.py）。"
        f"跳过二进制文件和 {', '.join(sorted(SKIP_DIRS))} 等目录；最多返回 {GREP_MAX_MATCHES} 条。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "正则表达式"},
            "path": {"type": "string", "description": "要搜索的文件或目录，默认是工作目录"},
            "glob": {"type": "string", "description": "文件名过滤，例如 *.py 或 src/**/*.ts"},
        },
        "required": ["pattern"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            rx = re.compile(args["pattern"])
        except re.error as e:
            return ToolResult.error(f"正则表达式非法：{e}")
        stop = threading.Event()
        try:
            return await asyncio.to_thread(self._grep, rx, args, ctx, stop)
        finally:
            stop.set()

    def _grep(self, rx: re.Pattern[str], args: dict[str, Any], ctx: ToolContext,
              stop: threading.Event) -> ToolResult:
        raw = args.get("path") or "."
        target = ctx.resolve(raw)
        if not target.exists():
            return ToolResult.error(f"路径不存在：{raw}")
        name_filter = args.get("glob") or ""
        file_rx = glob_to_regex(name_filter) if name_filter else None

        if target.is_file():
            files = [target]
        else:
            files = (p for p, rel in walk_files(target, SKIP_DIRS)
                     if file_rx is None or file_rx.match(rel if "/" in name_filter else p.name))

        hits: list[str] = []
        skipped_large: list[str] = []
        truncated = False
        for path in files:
            if stop.is_set():
                break
            try:
                if path.stat().st_size > GREP_MAX_FILE_BYTES:
                    skipped_large.append(display_path(path, ctx.cwd))
                    continue
                if is_binary_file(path):
                    continue
                truncated = self._scan(path, rx, ctx.cwd, hits)
            except OSError:
                continue
            if truncated:
                break

        if not hits:
            content = summary = "无匹配"
        else:
            content = "\n".join(hits)
            summary = f"{len(hits)} 处命中"
            if truncated:
                content += truncation_note(f"命中已达上限 {GREP_MAX_MATCHES} 条，"
                                           "可缩小 pattern、path 或 glob")
                summary += "（已截断）"
        if skipped_large:
            content += (f"\n（跳过 {len(skipped_large)} 个超过 "
                        f"{GREP_MAX_FILE_BYTES // (1024 * 1024)} MB 的文件："
                        + ", ".join(skipped_large[:5]) + "）")
        return ToolResult(content, summary=summary)

    @staticmethod
    def _scan(path: Path, rx: re.Pattern[str], cwd: Path, hits: list[str]) -> bool:
        """Append matches of one file; return True when the match limit was reached."""
        shown = display_path(path, cwd)
        with open(path, encoding="utf-8", errors="replace") as f:
            for lineno, line in enumerate(f, 1):
                if rx.search(line):
                    hits.append(f"{shown}:{lineno}:{one_line(line, GREP_MAX_LINE_CHARS)}")
                    if len(hits) >= GREP_MAX_MATCHES:
                        return True
        return False
