"""Built-in context-management constants (ch08; only ``context_window`` is configurable)."""

CHARS_PER_TOKEN = 3.5  # F3: rough characters per token for anything the server has not counted

# Layer 1: tool results moved out of the context (F4).
TOOL_RESULT_MAX_BYTES = 50_000  # a single result larger than this is offloaded
MESSAGE_RESULTS_MAX_BYTES = 200_000  # all results of one model reply together
PREVIEW_MAX_LINES = 20
PREVIEW_MAX_BYTES = 2048

# Layer 2: summary compaction (F5).
COMPACT_RESERVE_TOKENS = 33_000  # compact when the estimate reaches window - reserve
MIN_CONTEXT_WINDOW = 40_000  # F2-3: smaller windows cannot hold the reserve
TAIL_MIN_TOKENS = 10_000  # the recent tail kept verbatim: at least this many tokens...
TAIL_MIN_MESSAGES = 5  # ...and at least this many messages
MIN_COMPACT_TOKENS = 2000  # an old part smaller than this is not worth a summary request
PTL_SINGLE_DROPS = 3  # summary request too long: drop one oldest group this many times...
PTL_DROP_FRACTION = 0.2  # ...then this fraction (rounded up) per retry
MAX_AUTO_FAILURES = 3  # circuit breaker for automatic compaction

# Recovery after compaction (F6).
RECENT_FILES_MAX = 5
RECENT_FILE_MAX_TOKENS = 5000

DEFAULT_CONTEXT_WINDOWS = {"deepseek": 128_000, "openai": 128_000}
FALLBACK_CONTEXT_WINDOW = 128_000  # protocols without an entry (e.g. the tests' fake one)
