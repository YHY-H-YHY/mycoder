from __future__ import annotations

from typing import Any

from mycoder.providers.openai_compat import OpenAICompatProvider


class OpenAIProvider(OpenAICompatProvider):
    """OpenAI Chat Completions. Reasoning content is not returned by this API."""

    DEFAULT_BASE_URL = "https://api.openai.com/v1"

    def thinking_params(self) -> dict[str, Any]:
        return {"reasoning_effort": "medium"}
