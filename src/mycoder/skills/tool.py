"""The system-level ``load_skill`` tool (ch11 F8/F14)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mycoder.skills.catalog import Catalog
from mycoder.skills.model import Skill
from mycoder.tools.base import Tool, ToolContext, ToolResult

log = logging.getLogger("mycoder.skills")

LOAD_SKILL = "load_skill"
SYSTEM_TOOLS = frozenset({LOAD_SKILL})  # never narrowed by a whitelist (F15)
RESOURCE_MAX_BYTES = 100 * 1024


class LoadSkillTool(Tool):
    name = LOAD_SKILL
    display_name = "Skill"
    description = (
        "加载一个 Skill（见系统提示词「可用 Skill」）。只传 name：激活它，完整规程随后出现在"
        "环境信息的「已激活的 Skill」一节。同时传 file：读取该 Skill 附带的文件（模板、清单、"
        "参考文档等），不激活。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Skill 名字"},
            "file": {"type": "string",
                     "description": "可选：附带文件的相对路径，例如 checklist.md"},
        },
        "required": ["name"],
    }
    key_param = "name"
    read_only = True

    def __init__(self, catalog: Catalog, activate: Callable[[Skill], None]) -> None:
        self.catalog = catalog
        self.activate = activate

    def key_arg(self, args: dict[str, Any]) -> str:
        name = str(args.get("name") or "")
        file = args.get("file")
        return f"{name}/{file}" if isinstance(file, str) and file else name

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        name = str(args["name"]).strip()
        skill, warning = self.catalog.fresh(name)
        if skill is None:
            names = ", ".join(self.catalog.names())
            hint = f"可用：{names}" if names else "当前没有可用的 Skill"
            return ToolResult.error(f"未知 Skill：{name}。{hint}")
        file = args.get("file")
        if isinstance(file, str) and file.strip():
            return _read_resource(skill, file.strip())
        self.activate(skill)
        log.info("skill activated by the model: %s (%s)", skill.name, skill.tier.value)
        lines = [f"已激活 Skill「{skill.name}」，完整规程已加入环境信息，请按它执行。"]
        resources = skill.resources()
        if resources:
            lines.append(f"附带文件（用 file 参数读取）：{'、'.join(resources)}")
        if warning:
            lines.append(warning)
        return ToolResult("\n".join(lines), summary=f"已激活 {skill.name}")


def _read_resource(skill: Skill, file: str) -> ToolResult:
    if not skill.is_directory:
        return ToolResult.error(f"Skill {skill.name} 是单文件型，没有附带文件")
    root = skill.directory.resolve()
    try:
        target = (root / file).resolve()
    except (OSError, ValueError):
        return ToolResult.error(f"无法解析路径：{file}")
    if Path(file).is_absolute() or (target != root and root not in target.parents):
        return ToolResult.error(f"路径不在 Skill 目录内：{file}")
    if not target.is_file():
        return ToolResult.error(f"附带文件不存在：{file}。可用：{'、'.join(skill.resources())}")
    try:
        size = target.stat().st_size
        if size > RESOURCE_MAX_BYTES:
            return ToolResult.error(f"附带文件过大（{size} 字节，上限 {RESOURCE_MAX_BYTES}）")
        text = target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return ToolResult.error(f"附带文件不是文本（UTF-8）：{file}")
    except OSError as e:
        return ToolResult.error(f"无法读取附带文件（{type(e).__name__}）")
    log.info("skill resource read: %s (%d bytes)", skill.name, size)
    return ToolResult(text, summary=f"读取附带文件 {file}")
