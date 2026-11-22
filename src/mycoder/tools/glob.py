"""glob: find files by name pattern."""

from __future__ import annotations

import asyncio
import re
import threading
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import GLOB_MAX_RESULTS, SKIP_DIRS
from mycoder.tools.text import display_path, glob_to_regex, truncation_note, walk_files


class GlobTool(Tool):
    name = "glob"
    display_name = "Glob"
    key_param = "pattern"
    read_only = True
    description = (
        "按 glob 模式查找文件，返回文件路径列表（相对于工作目录）。"
        "`*` 匹配文件名中的任意字符，`**` 匹配任意层目录，例如 `**/*.py`、`src/**/test_*.py`；"
        "不含 `/` 的模式（如 `*.md`）只匹配起始目录这一层。"
        f"自动跳过 {', '.join(sorted(SKIP_DIRS))} 等目录；最多返回 {GLOB_MAX_RESULTS} 个。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "glob 模式，例如 **/*.py"},
            "path": {"type": "string", "description": "起始目录，默认是工作目录"},
        },
        "required": ["pattern"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        stop = threading.Event()
        try:
            return await asyncio.to_thread(self._glob, args, ctx, stop)
        finally:
            stop.set()  # timeout / cancellation: let the worker thread wind down

    def _glob(self, args: dict[str, Any], ctx: ToolContext, stop: threading.Event) -> ToolResult:
        pattern = args["pattern"].strip()
        raw_root = args.get("path") or "."
        root = ctx.resolve(raw_root)
        if not pattern:
            return ToolResult.error("pattern 不能为空")
        if not root.is_dir():
            return ToolResult.error(f"起始目录不存在：{raw_root}")
        try:
            rx = glob_to_regex(pattern)
        except re.error as e:
            return ToolResult.error(f"非法的 glob 模式：{e}")

        matches = []
        for path, rel in walk_files(root, SKIP_DIRS):
            if stop.is_set():
                break
            if rx.match(rel):
                matches.append(display_path(path, ctx.cwd))
        if not matches:
            return ToolResult("无匹配", summary="无匹配")
        matches.sort()
        total = len(matches)
        content = "\n".join(matches[:GLOB_MAX_RESULTS])
        summary = f"找到 {total} 个文件"
        if total > GLOB_MAX_RESULTS:
            content += truncation_note(f"共 {total} 个，只显示前 {GLOB_MAX_RESULTS} 个，"
                                       "可缩小 pattern 或指定 path")
            summary += "（已截断）"
        return ToolResult(content, summary=summary)
