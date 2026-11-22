"""Tool system: the Tool abstraction, the registry and the six core tools."""

from mycoder.tools.base import Tool, ToolContext, ToolResult
from mycoder.tools.bash import BashTool
from mycoder.tools.edit import EditFileTool
from mycoder.tools.glob import GlobTool
from mycoder.tools.grep import GrepTool
from mycoder.tools.read import ReadFileTool
from mycoder.tools.registry import PreparedCall, ToolRegistry
from mycoder.tools.write import WriteFileTool


def default_registry() -> ToolRegistry:
    """The six core tools, in the order they are offered to the model."""
    registry = ToolRegistry()
    for tool in (ReadFileTool(), WriteFileTool(), EditFileTool(), BashTool(), GlobTool(),
                 GrepTool()):
        registry.register(tool)
    return registry


__all__ = [
    "PreparedCall",
    "Tool",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "default_registry",
]
