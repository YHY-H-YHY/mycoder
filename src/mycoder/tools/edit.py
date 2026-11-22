"""edit_file: replace one exact, unique occurrence of a text fragment."""

from __future__ import annotations

import asyncio
import codecs
from typing import Any

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.text import looks_binary


class EditFileTool(Tool):
    name = "edit_file"
    display_name = "Edit"
    key_param = "path"
    description = (
        "在文件中把 old_string 精确替换为 new_string。old_string 必须从文件中逐字复制"
        "（包括缩进和空白），并且在文件中只出现一次；不唯一时请加入更多上下文。"
        "修改前必须先用 read_file 读取该文件（注意不要把行号前缀复制进 old_string）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，绝对路径或相对于工作目录的路径"},
            "old_string": {"type": "string", "description": "要被替换的原文，必须唯一匹配"},
            "new_string": {"type": "string", "description": "替换后的新文本"},
        },
        "required": ["path", "old_string", "new_string"],
    }

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        return await asyncio.to_thread(self._edit, args, ctx)

    def _edit(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        raw, old, new = args["path"], args["old_string"], args["new_string"]
        if old == "":
            return ToolResult.error("old_string 不能为空")
        if old == new:
            return ToolResult.error("old_string 与 new_string 相同，无需修改")
        path = ctx.resolve(raw)
        if not path.exists():
            return ToolResult.error(f"文件不存在：{raw}")
        if path.is_dir():
            return ToolResult.error(f"{raw} 是目录，不是文件")
        try:
            data = path.read_bytes()
        except OSError as e:
            return ToolResult.error(f"读取 {raw} 失败：{e}")
        bom = data.startswith(codecs.BOM_UTF8)
        if looks_binary(data):
            return ToolResult.error(f"{raw} 不是 UTF-8 文本文件")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return ToolResult.error(f"{raw} 不是 UTF-8 文本文件")

        count = text.count(old)
        if count == 0 and "\r\n" in text and "\r\n" not in old and "\n" in old:
            # Windows files: the model almost always sends "\n" line endings.
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
            count = text.count(old)
        if count == 0:
            return ToolResult.error("未找到 old_string，请先用 read_file 查看文件当前内容")
        if count > 1:
            return ToolResult.error(f"old_string 匹配到 {count} 处，不唯一；"
                                    "请在 old_string 中加入更多上下文使其只匹配一处")

        updated = text.replace(old, new, 1)
        try:
            payload = (codecs.BOM_UTF8 if bom else b"") + updated.encode("utf-8")
            path.write_bytes(payload)
        except OSError as e:
            return ToolResult.error(f"写入 {raw} 失败：{e}")
        return ToolResult(f"已在 {raw} 中替换 1 处", summary="已替换 1 处")
