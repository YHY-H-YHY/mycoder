"""read_file: return a text file with line numbers, optionally a window of it."""

from __future__ import annotations

import asyncio
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import READ_MAX_LINE_CHARS, READ_MAX_LINES
from mycoder.tools.text import looks_binary, truncation_note


class ReadFileTool(Tool):
    name = "read_file"
    display_name = "Read"
    key_param = "path"
    read_only = True
    description = (
        "读取一个 UTF-8 文本文件，返回带行号的内容（格式：行号<TAB>内容）。"
        f"默认从第 1 行开始最多返回 {READ_MAX_LINES} 行；大文件可用 offset 和 limit 分段读取。"
        "相对路径基于当前工作目录。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，绝对路径或相对于工作目录的路径"},
            "offset": {"type": "integer", "description": "从第几行开始读，从 1 开始，默认 1"},
            "limit": {"type": "integer",
                      "description": f"最多读取多少行，默认且最多 {READ_MAX_LINES}"},
        },
        "required": ["path"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._read, args, ctx)

    def _read(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw = args["path"]
        path = ctx.resolve(raw)
        if not path.exists():
            return ToolResult.error(f"文件不存在：{raw}")
        if path.is_dir():
            return ToolResult.error(f"{raw} 是目录，不是文件")
        try:
            data = path.read_bytes()
        except PermissionError:
            return ToolResult.error(f"没有权限读取 {raw}")
        except OSError as e:
            return ToolResult.error(f"读取 {raw} 失败：{e}")
        if looks_binary(data):
            return ToolResult.error(f"{raw} 不是 UTF-8 文本文件")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return ToolResult.error(f"{raw} 不是 UTF-8 文本文件")

        lines = text.splitlines()
        total = len(lines)
        if total == 0:
            return ToolResult("（空文件）", summary="读取 0 行")
        offset = max(1, args.get("offset") or 1)
        limit = min(max(1, args.get("limit") or READ_MAX_LINES), READ_MAX_LINES)
        if offset > total:
            return ToolResult.error(f"offset {offset} 超出文件行数 {total}")

        end = min(total, offset + limit - 1)
        out = []
        for lineno in range(offset, end + 1):
            line = lines[lineno - 1]
            if len(line) > READ_MAX_LINE_CHARS:
                line = line[:READ_MAX_LINE_CHARS] + "…[本行已截断]"
            out.append(f"{lineno:>6}\t{line}")
        content = "\n".join(out)
        count = end - offset + 1
        summary = f"读取 {count} 行"
        if end < total:
            content += truncation_note(f"文件共 {total} 行，本次显示第 {offset}–{end} 行，"
                                       f"可指定 offset={end + 1} 继续读取")
            summary += "（已截断）"
        return ToolResult(content, summary=summary)
