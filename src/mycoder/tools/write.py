"""write_file: create or overwrite a text file, creating parent directories."""

from __future__ import annotations

import asyncio
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult


class WriteFileTool(Tool):
    name = "write_file"
    display_name = "Write"
    key_param = "path"
    description = (
        "把内容写入文件（UTF-8）。文件已存在时整个覆盖；父目录不存在时自动创建。"
        "只修改文件的一部分时请用 edit_file。相对路径基于当前工作目录。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，绝对路径或相对于工作目录的路径"},
            "content": {"type": "string", "description": "要写入的完整文件内容"},
        },
        "required": ["path", "content"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._write, args, ctx)

    def _write(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw, content = args["path"], args["content"]
        path = ctx.resolve(raw)
        if path.is_dir():
            return ToolResult.error(f"{raw} 是目录，不能写入")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
        except OSError as e:
            return ToolResult.error(f"写入 {raw} 失败：{e}")
        lines = len(content.splitlines())
        size = len(content.encode("utf-8"))
        return ToolResult(f"已写入 {raw}（{lines} 行，{size} 字节）",
                          summary=f"已写入 {lines} 行（{size} 字节）")
