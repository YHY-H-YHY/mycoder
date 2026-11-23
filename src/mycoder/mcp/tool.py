"""Remote MCP tools wrapped as mycoder tools (F7, F8, F10).

The agent, the permission engine and the providers see an ``McpTool`` like any built-in
tool. Every failure becomes an error ``ToolResult``; only cancellation propagates.
Nothing here logs arguments or results (N6).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Protocol

import mcp.types as mtypes

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import BASH_MAX_OUTPUT_CHARS
from mycoder.tools.text import one_line, truncate_chars, truncation_note

log = logging.getLogger(__name__)

call_timeout: float = 30.0  # module variable so tests can shorten it
MAX_OUTPUT_CHARS = BASH_MAX_OUTPUT_CHARS
TOOL_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")
EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}

_warned_non_text: set[str] = set()


class CallerSession(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...


def full_name(server: str, tool: str) -> str:
    return f"mcp__{server}__{tool}"


class McpTool(Tool):
    """One remote tool. The ``Tool`` class attributes are set per instance here."""

    def __init__(self, *, server: str, remote_name: str, description: str,
                 parameters: dict[str, Any], read_only: bool, caller: CallerSession) -> None:
        self.name = full_name(server, remote_name)  # type: ignore[misc]
        self.display_name = self.name  # type: ignore[misc]
        self.description = description  # type: ignore[misc]
        self.parameters = parameters  # type: ignore[misc]
        self.read_only = read_only  # type: ignore[misc]
        self.key_param = ""  # type: ignore[misc]  # key_arg is always "": no args in logs
        self.timeout = call_timeout  # type: ignore[misc]
        self.server = server
        self.remote_name = remote_name
        self.caller = caller

    def key_arg(self, args: dict[str, Any]) -> str:
        return ""

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        try:
            result = await asyncio.wait_for(
                self.caller.call_tool(self.remote_name, args or None), call_timeout)
        except asyncio.TimeoutError:
            return ToolResult.error(f"MCP 工具 {self.name} 调用超时（{call_timeout:g}s）")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # protocol / transport errors go back to the model (F7)
            detail = one_line(str(e), 300)
            reason = f"{type(e).__name__}: {detail}" if detail else type(e).__name__
            return ToolResult.error(f"MCP 工具 {self.name} 调用失败：{reason}")

        texts: list[str] = []
        dropped = False
        for block in getattr(result, "content", None) or []:
            if isinstance(block, mtypes.TextContent):
                texts.append(block.text)
            else:
                dropped = True
        if dropped and self.name not in _warned_non_text:
            _warned_non_text.add(self.name)
            log.warning("tool %s returned non-text content (dropped)", self.name)

        content = "\n".join(texts)
        content, cut = truncate_chars(content, MAX_OUTPUT_CHARS)
        if cut:
            content += truncation_note(f"结果超过 {MAX_OUTPUT_CHARS} 字符")
        is_error = bool(getattr(result, "is_error", False))
        if is_error:
            first = content.strip().splitlines()[0] if content.strip() else "远端返回错误"
            summary = one_line(first, 80)
        else:
            lines = len(content.splitlines()) if content else 0
            summary = f"返回 {lines} 行"
        return ToolResult(content=content, is_error=is_error, summary=summary)


def adapt_tool(server: str, tool: mtypes.Tool, caller: CallerSession) -> McpTool | None:
    """Wrap one remote tool, or None when its full name has illegal characters."""
    name = full_name(server, tool.name)
    if not TOOL_NAME_RE.fullmatch(name):
        return None
    description = (tool.description or "").strip() or f"MCP server {server} 提供的工具 {tool.name}"
    schema = tool.input_schema
    parameters = dict(schema) if isinstance(schema, dict) and schema else dict(EMPTY_SCHEMA)
    annotations = tool.annotations
    read_only = annotations is not None and annotations.read_only_hint is True
    return McpTool(server=server, remote_name=tool.name, description=description,
                   parameters=parameters, read_only=read_only, caller=caller)
