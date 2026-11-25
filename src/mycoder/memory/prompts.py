"""The memory-update request and the parsing of the model's reply (ch09 F30-F32)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from mycoder.memory.types import ACTIONS, FILENAME_RE, SLUG_RE, Level, NoteType, UpdateAction
from mycoder.providers.base import ChatMessage

MEMORY_KEYWORDS = ("记住", "记忆", "别忘", "remember", "memo")
RESULT_LIMIT = 500


class MemoryParseError(Exception):
    """The reply is not a JSON array of operations."""


MEMORY_SYSTEM = """\
你是 mycoder 的记忆整理助手。你的任务是阅读一段编程助手与用户的对话，决定是否需要新增、\
更新或删除长期记忆笔记，供以后的会话使用。不要调用任何工具，只输出 JSON。

笔记类型（type）：
- user_preference：用户的偏好与习惯（语言、回复风格、工作方式）
- correction_feedback：用户纠正过助手的地方，或明确要求以后坚持/避免的做法
- project_knowledge：当前项目的事实：技术栈、架构、约定、正在做的事、注意事项
- reference_material：外部资源的指引：文档链接、看板、工单、接口地址

级别（level）：
- user：跨项目通用的信息（通常是 user_preference、correction_feedback）
- project：只与当前项目相关的信息（通常是 project_knowledge、reference_material）

规则：
1. 只记以后的会话仍然有用、且无法从代码或 git 历史直接得到的信息；不记一次性的任务细节、\
临时状态或大段代码。
2. 用户明确要求记住的内容必须记下。
3. 先看现有索引：已有相似笔记时用 update 合并，不要重复创建；与新信息矛盾或已过时的笔记用 \
update 修正或 delete 删除。
4. 每级索引不超过 200 行；接近上限时合并或删除价值低的旧笔记。
5. 不要记录 API 密钥、密码等敏感信息。
6. 没有值得记的内容时输出 []。

输出：只输出一个 JSON 数组（可以放在 ```json 代码块中），元素为以下三种之一：
{"action":"create","level":"project 或 user","type":"<类型>","title":"简短标题",\
"slug":"小写字母数字下划线","description":"一句话描述","content":"笔记正文"}
{"action":"update","level":"project 或 user","filename":"<现有文件名>","title":"标题",\
"description":"一句话描述","content":"完整的新正文"}
{"action":"delete","level":"project 或 user","filename":"<现有文件名>"}"""

_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def has_memory_signal(text: str) -> bool:
    lowered = text.lower()
    return any(k in lowered for k in MEMORY_KEYWORDS)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + f"…（共 {len(text)} 字符，已截断）"


def render_turns(messages: Sequence[ChatMessage], result_limit: int = RESULT_LIMIT) -> str:
    """The conversation as plain text; tool results cut to ``result_limit`` characters."""
    lines: list[str] = []
    for m in messages:
        if m.role == "user":
            lines.append(f"[用户]\n{m.content}")
        elif m.role == "assistant":
            if m.content:
                lines.append(f"[助手]\n{m.content}")
            for call in m.tool_calls:
                lines.append(f"[助手调用工具 {call.name}] {_cut(call.arguments, result_limit)}")
        else:
            lines.append(f"[工具结果]\n{_cut(m.content, result_limit)}")
    return "\n\n".join(lines)


def build_request(indexes: Mapping[Level, str], messages: Sequence[ChatMessage]) -> str:
    return (
        "## 现有项目级索引\n" + (indexes.get(Level.PROJECT) or "（空）")
        + "\n\n## 现有用户级索引\n" + (indexes.get(Level.USER) or "（空）")
        + "\n\n## 最近的对话\n\n" + render_turns(messages)
        + "\n\n请按规则只输出 JSON 数组。"
    )


def _text(item: Mapping[str, Any], key: str) -> str:
    value = item.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def _action(item: Any) -> UpdateAction | None:
    if not isinstance(item, dict):
        return None
    action = _text(item, "action")
    try:
        level = Level(_text(item, "level"))
    except ValueError:
        return None
    if action not in ACTIONS:
        return None
    if action == "create":
        try:
            note_type = NoteType(_text(item, "type"))
        except ValueError:
            return None
        slug = _text(item, "slug")
        if not SLUG_RE.match(slug) or not _text(item, "title") or not _text(item, "content"):
            return None
        return UpdateAction("create", level, note_type, _text(item, "title"), slug,
                            _text(item, "description"), _text(item, "content"))
    filename = _text(item, "filename")
    if not FILENAME_RE.match(filename):
        return None
    if action == "update":
        if not _text(item, "content"):
            return None
        return UpdateAction("update", level, title=_text(item, "title"),
                            description=_text(item, "description"),
                            content=_text(item, "content"), filename=filename)
    return UpdateAction("delete", level, filename=filename)


def parse_actions(text: str) -> list[UpdateAction]:
    """Operations from the reply; invalid items are dropped. Raises MemoryParseError when
    the reply holds no JSON array."""
    fenced = _FENCE.search(text)
    body = fenced.group(1) if fenced else text
    start, end = body.find("["), body.rfind("]")
    if start == -1 or end < start:
        raise MemoryParseError("no JSON array")
    try:
        data = json.loads(body[start:end + 1])
    except ValueError:
        raise MemoryParseError("invalid JSON") from None
    if not isinstance(data, list):
        raise MemoryParseError("not an array")
    return [a for a in (_action(item) for item in data) if a is not None]
