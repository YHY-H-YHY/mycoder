"""Provider layer. Importing this package registers the built-in protocols."""

from mycoder.providers.deepseek import DeepSeekProvider
from mycoder.providers.openai import OpenAIProvider
from mycoder.providers.registry import available_protocols, create_provider, register_protocol

register_protocol("openai", OpenAIProvider)
register_protocol("deepseek", DeepSeekProvider)

__all__ = ["available_protocols", "create_provider", "register_protocol"]
