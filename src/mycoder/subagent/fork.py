"""The fork path: cloning the parent's messages (ch13 F22/F23/F25)."""

from __future__ import annotations

from collections.abc import Sequence

from mycoder.providers.base import ChatMessage

FORK_TAG = "<fork_boilerplate>"
FORK_PLACEHOLDER = "（Fork 子 Agent 启动时此调用尚未完成，结果不可见）"

FORK_BOILERPLATE = """<fork_boilerplate>
你是一个 Fork 出来的工作进程，不是主 Agent。上面的对话是父 Agent 的历史，供你了解背景。
规则（不可协商）：
1. 不能再 Fork（调用 Agent 工具会被拦截）。
2. 不要对话、不要提问、不要请求确认。
3. 直接使用工具：读文件、搜索代码、做修改。
4. 严格限制在下面分配给你的任务范围内。
5. 最终报告以 "Scope:" 开头，500 字以内。
</fork_boilerplate>

"""


def build_forked_messages(parent: Sequence[ChatMessage]) -> list[ChatMessage]:
    """The parent's messages, with a placeholder result for every call of the last
    assistant message that has none yet, so the sequence is valid to send.

    ChatMessage is frozen, so a shallow copy of the list is a full copy."""
    out = list(parent)
    last = next((i for i in range(len(out) - 1, -1, -1) if out[i].role == "assistant"), None)
    if last is None or not out[last].tool_calls:
        return out
    answered = {m.tool_call_id for m in out[last + 1:] if m.role == "tool"}
    out.extend(ChatMessage("tool", FORK_PLACEHOLDER, tool_call_id=call.id)
               for call in out[last].tool_calls if call.id not in answered)
    return out


def is_fork_context(messages: Sequence[ChatMessage]) -> bool:
    """Fallback nesting check (F25-3): a fork child's history carries the tag."""
    return any(m.role == "user" and FORK_TAG in m.content for m in messages)
