"""Protocol name -> provider factory registry."""

from __future__ import annotations

from collections.abc import Callable

import httpx

from mycoder.config import ProviderConfig
from mycoder.providers.base import Provider

ProviderFactory = Callable[[ProviderConfig, httpx.AsyncClient], Provider]

_REGISTRY: dict[str, ProviderFactory] = {}


def register_protocol(name: str, factory: ProviderFactory) -> None:
    if name in _REGISTRY:
        raise ValueError(f"protocol already registered: {name}")
    _REGISTRY[name] = factory


def available_protocols() -> list[str]:
    return sorted(_REGISTRY)


def create_provider(config: ProviderConfig, client: httpx.AsyncClient) -> Provider:
    try:
        factory = _REGISTRY[config.protocol]
    except KeyError:
        raise KeyError(f"unknown protocol: {config.protocol}") from None
    return factory(config, client)
