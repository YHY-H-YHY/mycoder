"""SubAgent roles (ch13): definitions, the three-tier catalog and fork messages.
Pure data: independent of the agent loop and the UI framework."""

from mycoder.subagent.catalog import BUILTIN_DIR, AgentCatalog, AgentRoots
from mycoder.subagent.definition import FORK_NAME, INHERIT, Definition, Source, fork_definition
from mycoder.subagent.fork import (
    FORK_BOILERPLATE,
    FORK_PLACEHOLDER,
    FORK_TAG,
    build_forked_messages,
    is_fork_context,
)
from mycoder.subagent.parser import DefinitionError, parse_definition, parse_file

__all__ = [
    "BUILTIN_DIR",
    "FORK_BOILERPLATE",
    "FORK_NAME",
    "FORK_PLACEHOLDER",
    "FORK_TAG",
    "INHERIT",
    "AgentCatalog",
    "AgentRoots",
    "Definition",
    "DefinitionError",
    "Source",
    "build_forked_messages",
    "fork_definition",
    "is_fork_context",
    "parse_definition",
    "parse_file",
]
