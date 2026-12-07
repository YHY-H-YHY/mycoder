"""Central tool registry: register, look up, export definitions, validate and execute."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from mycoder.providers.base import ToolCall, ToolSpec
from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.limits import KEY_ARG_MAX
from mycoder.tools.text import one_line

log = logging.getLogger("mycoder.tools")

TIMEOUT_GRACE = 5.0  # tools enforce their own timeout first; this is the registry's backstop

_JSON_TYPES: dict[str, str] = {"string": "字符串", "integer": "整数", "boolean": "布尔值"}


@dataclass(frozen=True)
class PreparedCall:
    call: ToolCall
    tool: Tool | None
    args: dict[str, Any] = field(default_factory=dict)
    display_name: str = ""
    key_arg: str = ""
    error: ToolResult | None = None

    @property
    def label(self) -> str:
        return f"{self.display_name}({self.key_arg})"

    @property
    def concurrent_safe(self) -> bool:
        """Read-only tools, and calls that already failed preparation (they never run)."""
        return self.error is not None or (self.tool is not None and self.tool.read_only)


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}  # dicts keep insertion order

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"tool already registered: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self, *, read_only: bool = False, allowed: Collection[str] | None = None,
              always: Collection[str] = ()) -> list[ToolSpec]:
        """Tool specs in registration order; ``read_only=True`` keeps only read-only tools.
        ``allowed`` (ch11 F15) keeps only those names, plus the ``always`` ones."""
        return [t.spec() for t in self._tools.values()
                if (t.read_only or not read_only)
                and (allowed is None or t.name in allowed or t.name in always)]

    def prepare(self, call: ToolCall) -> PreparedCall:
        """Parse and validate a call without running it. Problems become ``error``."""
        tool = self.get(call.name)
        if tool is None:
            available = ", ".join(self.names())
            return PreparedCall(call, None, display_name=call.name or "?",
                                error=ToolResult.error(f"未知工具：{call.name}。可用工具：{available}"))

        display = tool.display_name
        raw = call.arguments.strip() or "{}"
        try:
            args = json.loads(raw)
        except ValueError as e:
            return PreparedCall(call, tool, display_name=display,
                                key_arg=_guess_key_arg(raw, tool.key_param),
                                error=ToolResult.error(f"参数不是合法 JSON：{e}"))
        if not isinstance(args, dict):
            return PreparedCall(call, tool, display_name=display,
                                error=ToolResult.error("参数必须是 JSON 对象"))

        key_arg = tool.key_arg(args)
        problem = _validate(args, tool.parameters)
        if problem:
            return PreparedCall(call, tool, args, display, key_arg, ToolResult.error(problem))
        return PreparedCall(call, tool, args, display, key_arg)

    async def execute(self, prepared: PreparedCall, ctx: ToolContext) -> ToolResult:
        """Run a prepared call. Never raises except CancelledError (app exit)."""
        if prepared.error is not None or prepared.tool is None:
            return prepared.error or ToolResult.error("未知工具")
        tool = prepared.tool
        limit = tool.effective_timeout(prepared.args)
        try:
            return await asyncio.wait_for(tool.run(prepared.args, ctx), limit + TIMEOUT_GRACE)
        except asyncio.TimeoutError:
            return ToolResult.error(f"工具 {tool.display_name} 执行超时（{limit:g}s）")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # a tool bug must not crash the session (spec N4)
            log.exception("tool %s crashed", tool.name)
            return ToolResult.error(f"工具 {tool.display_name} 内部错误：{e}")


def _validate(args: dict[str, Any], schema: dict[str, Any]) -> str | None:
    for name in schema.get("required", []):
        if name not in args or args[name] is None:
            return f"缺少必填参数：{name}"
    for name, prop in schema.get("properties", {}).items():
        if name not in args or args[name] is None:
            continue
        expected = prop.get("type")
        value = args[name]
        # JSON Schema allows a list of types (e.g. ["boolean", "string"]): any match is ok
        options = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(value, t) for t in options):
            shown = "或".join(_JSON_TYPES.get(t, str(t)) for t in options)
            return f"参数 {name} 应为{shown}"
    return None


def _type_ok(value: Any, expected: Any) -> bool:
    if not isinstance(expected, str):
        return True
    return {
        "string": isinstance(value, str),
        "integer": isinstance(value, int) and not isinstance(value, bool),
        "boolean": isinstance(value, bool),
    }.get(expected, True)


def _guess_key_arg(raw: str, key: str) -> str:
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"((?:[^"\\]|\\.)*)', raw)
    return one_line(match.group(1), KEY_ARG_MAX) if match else ""
