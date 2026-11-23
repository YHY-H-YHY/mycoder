"""Layer 2: summarize old history with the model, keep the recent tail (ch08 F5)."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from enum import Enum

from mycoder.context.limits import (
    MIN_COMPACT_TOKENS,
    PTL_DROP_FRACTION,
    PTL_SINGLE_DROPS,
    TAIL_MIN_MESSAGES,
    TAIL_MIN_TOKENS,
)
from mycoder.context.recovery import BOUNDARY_NOTICE
from mycoder.context.tokens import chars_to_tokens, message_chars
from mycoder.providers.base import ChatMessage, Provider, SystemPrompt, TextDelta, UsageEvent
from mycoder.providers.errors import ContextTooLongError, ProviderError


class Trigger(Enum):
    AUTO = "auto"  # the estimate reached the threshold before a request
    MANUAL = "manual"  # /compact
    EMERGENCY = "emergency"  # a request failed with "context too long"


class CompactError(Exception):
    """Compaction failed; the message is the reason shown to the user (never a secret)."""


SUMMARY_SYSTEM = (
    "你是 mycoder 的对话压缩助手。你的唯一任务是把一段编程助手与用户的对话记录总结成"
    "结构化摘要，供助手在上下文被压缩后继续工作。不要调用任何工具，不要继续执行任务。"
)

SUMMARY_SECTIONS = (
    "用户的主要请求与意图",
    "关键技术概念",
    "涉及的文件与代码片段",
    "遇到的错误与修复",
    "问题解决过程",
    "用户的全部消息",
    "待办事项",
    "当前正在做的工作",
    "建议的下一步",
)

SUMMARY_INSTRUCTION = (
    "请总结上面的对话记录。\n\n"
    "先在 <analysis></analysis> 中按时间顺序梳理对话：用户每次要求了什么、助手做了什么、"
    "改了哪些文件、遇到了什么错误、用户给过哪些反馈。\n\n"
    "然后在 <summary></summary> 中输出摘要，包含以下 9 个小节（每节用编号标题）：\n"
    + "\n".join(f"{i}. {title}" for i, title in enumerate(SUMMARY_SECTIONS, start=1))
    + "\n\n要求：文件路径、函数名、命令、错误信息保持原文；「用户的全部消息」逐条列出"
    "用户说过的话的要点（不含工具结果）；「当前正在做的工作」和「建议的下一步」"
    "要具体到可以直接接着做。只输出 <analysis> 和 <summary> 两部分。"
)

ACK_TEXT = "好的，我已了解之前的进展，会基于摘要继续。"
TRANSCRIPT_HEADER = "以下是需要总结的对话记录：\n\n"

_SUMMARY_RE = re.compile(r"<summary>(.*?)(?:</summary>|\Z)", re.DOTALL)
_ANALYSIS_RE = re.compile(r"<analysis>.*?(?:</analysis>|\Z)", re.DOTALL)


def group_messages(history: Sequence[ChatMessage]) -> list[list[ChatMessage]]:
    """An assistant message with tool calls and the tool results after it form one group;
    every other message is a group of its own. Groups are the only legal cut points."""
    groups: list[list[ChatMessage]] = []
    for m in history:
        if m.role == "tool" and groups and (groups[-1][0].tool_calls):
            groups[-1].append(m)
        else:
            groups.append([m])
    return groups


def is_compaction_head(m: ChatMessage) -> bool:
    """The summary message or the acknowledgement written by an earlier compaction."""
    if m.role == "user":
        return m.content.startswith(BOUNDARY_NOTICE)
    return m.role == "assistant" and not m.tool_calls and m.content == ACK_TEXT


def split_history(history: Sequence[ChatMessage]
                  ) -> tuple[list[ChatMessage], list[ChatMessage]] | None:
    """``(old, tail)``: the shortest group-aligned tail with at least 10000 tokens and at
    least 5 messages is kept verbatim. None when nothing would be left to summarize, when
    the old part is under 2000 tokens (a summary would not be smaller), or when it is only
    the previous compaction's summary (re-summarizing it would gain nothing and, with a
    small window, repeat on every request)."""
    groups = group_messages(history)
    tokens = 0
    count = 0
    cut = len(groups)
    while cut > 0 and (tokens < TAIL_MIN_TOKENS or count < TAIL_MIN_MESSAGES):
        cut -= 1
        tokens += chars_to_tokens(sum(message_chars(m) for m in groups[cut]))
        count += len(groups[cut])
    if cut == 0:
        return None
    old = [m for g in groups[:cut] for m in g]
    if all(is_compaction_head(m) for m in old):
        return None
    if chars_to_tokens(sum(message_chars(m) for m in old)) < MIN_COMPACT_TOKENS:
        return None
    tail = [m for g in groups[cut:] for m in g]
    return old, tail


def render_transcript(messages: Sequence[ChatMessage]) -> str:
    """Old history as plain text (thinking is left out)."""
    lines: list[str] = []
    for m in messages:
        if m.role == "user":
            lines.append(f"[用户]\n{m.content}")
        elif m.role == "assistant":
            if m.content:
                lines.append(f"[助手]\n{m.content}")
            for call in m.tool_calls:
                lines.append(f"[助手调用工具 {call.name}] {call.arguments}")
        else:
            lines.append(f"[工具结果]\n{m.content}")
    return "\n\n".join(lines)


def parse_summary(text: str) -> str:
    match = _SUMMARY_RE.search(text)
    summary = match.group(1) if match else _ANALYSIS_RE.sub("", text)
    summary = summary.strip()
    if not summary:
        raise CompactError("模型没有返回摘要")
    return summary


def _drop_count(attempt: int, groups: int) -> int:
    """Groups to drop after the ``attempt``-th (1-based) too-long summary request."""
    if attempt <= PTL_SINGLE_DROPS:
        return 1
    return max(1, math.ceil(groups * PTL_DROP_FRACTION))


async def summarize(provider: Provider, old: Sequence[ChatMessage]
                    ) -> tuple[str, list[UsageEvent]]:
    """Ask the model (no tools) for the summary of ``old``. If the summary request itself is
    too long, drop the oldest group three times, then 20% per retry (F5-5).
    Returns the summary and the usage of every request made."""
    groups = group_messages(old)
    usages: list[UsageEvent] = []
    attempt = 0
    while groups:
        transcript = render_transcript([m for g in groups for m in g])
        request = [ChatMessage("user", TRANSCRIPT_HEADER + transcript + "\n\n"
                               + SUMMARY_INSTRUCTION)]
        # Collected here rather than with agent.collector: mycoder.agent imports this module.
        text: list[str] = []
        usage: UsageEvent | None = None
        try:
            async for event in provider.stream_chat(SystemPrompt(SUMMARY_SYSTEM), request,
                                                    thinking=False, tools=()):
                if isinstance(event, TextDelta):
                    text.append(event.text)
                elif isinstance(event, UsageEvent):
                    usage = event
        except ContextTooLongError:
            attempt += 1
            groups = groups[_drop_count(attempt, len(groups)):]
            continue
        except ProviderError as e:
            raise CompactError(f"{e.title}：{e.detail}") from None
        if usage is not None:
            usages.append(usage)
        return parse_summary("".join(text)), usages
    raise CompactError("摘要请求超出上下文，已无可丢弃的历史")


def assemble(summary: str, recovery: str, tail: Sequence[ChatMessage]) -> list[ChatMessage]:
    """The new history: one user message (boundary notice, summary, recovery), an
    acknowledgement when the tail starts with a user message (no two user messages in a
    row), then the tail verbatim."""
    head = f"{BOUNDARY_NOTICE}\n\n<summary>\n{summary}\n</summary>"
    if recovery:
        head += f"\n\n{recovery}"
    out = [ChatMessage("user", head)]
    if not tail or tail[0].role == "user":
        out.append(ChatMessage("assistant", ACK_TEXT))
    out.extend(tail)
    return out
