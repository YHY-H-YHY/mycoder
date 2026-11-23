"""Provider error taxonomy and HTTP status mapping."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import ClassVar

from mycoder.config import mask_key


def redact(text: str, secrets: Iterable[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, mask_key(secret))
    return text


class ProviderError(Exception):
    title: ClassVar[str] = "请求失败"
    hint: ClassVar[str] = ""

    def __init__(self, detail: str, status: int | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status

    def __str__(self) -> str:
        return f"{self.title}：{self.detail}"


class AuthError(ProviderError):
    title = "认证失败"
    hint = "请检查 api_key 是否正确、是否过期"


class NotFoundError(ProviderError):
    title = "模型或地址不存在"
    hint = "请检查 model 和 base_url"


class RateLimitError(ProviderError):
    title = "请求被限流"
    hint = "稍等片刻后重试"


class ServerError(ProviderError):
    title = "服务端错误"
    hint = "服务暂时不可用，稍后重试"


class BadRequestError(ProviderError):
    title = "请求被拒绝"
    hint = "查看上面的服务端信息（例如上下文过长时可使用 /compact）"


class ContextTooLongError(BadRequestError):
    """The request exceeded the model's context window (ch08 F7)."""

    title = "上下文过长"
    hint = "可以输入 /compact 压缩上下文后重试"


# OpenAI: "This model's maximum context length is ... tokens" / code context_length_exceeded;
# DeepSeek: "...maximum context length is ... Please reduce the length of the messages...".
_CONTEXT_PATTERN = re.compile(
    r"maximum context length|context_length_exceeded|context length|reduce the length"
    r"|too many tokens|prompt is too long",
    re.IGNORECASE,
)


def is_context_overflow(status: int, message: str) -> bool:
    return status in (400, 413) and bool(_CONTEXT_PATTERN.search(message))


class NetworkError(ProviderError):
    title = "网络不可达"
    hint = "请检查网络连接和 base_url"


class StreamInterruptedError(ProviderError):
    title = "回复中途断开"
    hint = "可以重新发送"


class InternalError(ProviderError):
    title = "内部错误"
    hint = "这是 mycoder 的缺陷，可以重新发送；详情见日志"


def _extract_message(body: str) -> str:
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return err["message"]
        if isinstance(err, str):
            return err
        if isinstance(data.get("message"), str):
            return data["message"]
    text = (body or "").strip()
    return text[:500] if text else "（无响应内容）"


def map_http_error(status: int, body: str, secrets: Iterable[str]) -> ProviderError:
    raw = _extract_message(body)
    message = redact(raw, list(secrets))
    detail = f"HTTP {status}：{message}"
    # Before the "model" check: overflow messages say "This model's maximum context...".
    if is_context_overflow(status, raw) or is_context_overflow(status, body or ""):
        return ContextTooLongError(detail, status)
    if status in (401, 403):
        return AuthError(detail, status)
    if status == 404:
        return NotFoundError(detail, status)
    if status == 400 and "model" in message.lower():
        return NotFoundError(detail, status)
    if status == 429:
        return RateLimitError(detail, status)
    if status >= 500:
        return ServerError(detail, status)
    return BadRequestError(detail, status)
