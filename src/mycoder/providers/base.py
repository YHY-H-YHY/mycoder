"""The unified provider interface every backend implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import ClassVar, Literal

import httpx

from mycoder.config import ProviderConfig


@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class ThinkingDelta:
    text: str


@dataclass(frozen=True)
class TextDelta:
    text: str


StreamEvent = ThinkingDelta | TextDelta


class Provider(ABC):
    DEFAULT_BASE_URL: ClassVar[str] = ""

    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None:
        self._config = config
        self._client = client

    @property
    def config(self) -> ProviderConfig:
        return self._config

    @property
    def base_url(self) -> str:
        return (self._config.base_url or self.DEFAULT_BASE_URL).rstrip("/")

    @abstractmethod
    def stream_chat(
        self, system: str, messages: Sequence[ChatMessage], *, thinking: bool
    ) -> AsyncIterator[StreamEvent]:
        """Send one streaming request and yield events as they arrive.

        Raises a ProviderError subclass on failure. Cancelling the consuming task
        closes the connection.
        """
