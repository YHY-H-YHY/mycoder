"""Built-in timeouts and size limits of the tool system (not configurable, spec N1/N5)."""

DEFAULT_TOOL_TIMEOUT = 30.0  # seconds, whole-tool guard for non-command tools
BASH_DEFAULT_TIMEOUT = 120  # seconds
BASH_MAX_TIMEOUT = 600  # seconds, upper bound the model may request

READ_MAX_LINES = 2000
READ_MAX_LINE_CHARS = 2000
BASH_MAX_OUTPUT_CHARS = 30000
GLOB_MAX_RESULTS = 100
GREP_MAX_MATCHES = 100
GREP_MAX_LINE_CHARS = 500
GREP_MAX_FILE_BYTES = 5 * 1024 * 1024

BINARY_SNIFF_BYTES = 8192

SKIP_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
})

KEY_ARG_MAX = 60  # characters shown inside "● Tool(...)"
PREVIEW_LINES = 5  # command output lines shown under the tool line
