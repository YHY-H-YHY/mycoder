"""The unified tool abstraction (spec F1)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from mycoder.providers.base import ToolSpec
from mycoder.tools.limits import DEFAULT_TOOL_TIMEOUT, KEY_ARG_MAX
from mycoder.tools.text import one_line


@dataclass(frozen=True)
class ToolResult:
    """Outcome of one tool call. Tools return this for every failure instead of raising."""

    content: str  # full text fed back to the model (already limited and annotated)
    is_error: bool = False  # structured failure; non-zero exit codes and "no match" are not
    summary: str = ""  # one-line UI summary, e.g. "读取 137 行"
    preview: tuple[str, ...] = ()  # extra UI lines (first lines of command output)

    @classmethod
    def error(cls, message: str) -> ToolResult:
        return cls(content=message, is_error=True, summary=message)


@dataclass(frozen=True)
class ToolContext:
    cwd: Path  # base for relative paths; tools never use the process working directory
    # ch13: the agent running this call and its event sink. Set by the agent loop for every
    # batch; the Agent tool uses them to find its parent (and refuse nesting).
    agent: Any = field(default=None, compare=False, repr=False)
    emit: Any = field(default=None, compare=False, repr=False)

    def resolve(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else self.cwd / path


class Tool(ABC):
    name: ClassVar[str]  # wire name, e.g. "read_file"
    display_name: ClassVar[str]  # UI name, e.g. "Read"
    description: ClassVar[str]  # shown to the model
    parameters: ClassVar[dict[str, Any]]  # JSON Schema
    key_param: ClassVar[str]  # argument shown in "● Read(...)"
    timeout: ClassVar[float] = DEFAULT_TOOL_TIMEOUT
    # No side effects: may run concurrently with other read-only calls and in Plan Mode.
    read_only: ClassVar[bool] = False

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.parameters)

    def key_arg(self, args: dict[str, Any]) -> str:
        value = args.get(self.key_param, "")
        return one_line(value, KEY_ARG_MAX) if value is not None else ""

    def effective_timeout(self, args: dict[str, Any]) -> float:
        return self.timeout

    @abstractmethod
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        """Execute the tool. ``args`` has already been validated against ``parameters``."""
