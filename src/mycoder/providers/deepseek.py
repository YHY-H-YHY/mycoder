from __future__ import annotations

from typing import Any

from mycoder.providers.openai_compat import OpenAICompatProvider


class DeepSeekProvider(OpenAICompatProvider):
    """DeepSeek chat API. Thinking content arrives as delta.reasoning_content."""

    DEFAULT_BASE_URL = "https://api.deepseek.com"

    def thinking_params(self) -> dict[str, Any]:
        return {"thinking": {"type": "enabled"}}
