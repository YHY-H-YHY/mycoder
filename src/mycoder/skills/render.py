"""Turning Skills into prompt text (ch11 F3/F7/F9/F11/F12)."""

from __future__ import annotations

from collections.abc import Sequence

from mycoder.skills.active import ActiveSkill
from mycoder.skills.model import Skill

ARGS_PLACEHOLDER = "$ARGUMENTS"
DIR_PLACEHOLDER = "$SKILL_DIR"
USER_INPUT_HEADING = "## 用户输入"

CATALOG_HEADING = "# 可用 Skill"
CATALOG_INTRO = (
    "Skill 是预先写好的操作规程（SOP）。下面只列出名字和用途。当用户的请求与某个 Skill "
    "匹配时，先调用 load_skill 工具加载它：完整规程会出现在环境信息的「已激活的 Skill」"
    "一节，然后按规程执行。用户也可以输入 /名字 直接运行。"
)
ACTIVE_HEADING = "# 已激活的 Skill"
ACTIVE_INTRO = "以下规程已激活，按它们完成相关任务；与一般约定冲突时以规程为准。"

# Sent as the user message after an inline Skill is activated by its slash command.
INLINE_TRIGGER = "请按已激活的 Skill「{name}」执行。"
# Appended to the SOP sent to a fork sub-conversation.
FORK_SUFFIX = (
    "\n\n---\n你在一个独立的子对话中执行上面的 Skill，用户看不到中间过程。"
    "完成后，最后一条回复写成简洁的结果摘要（结论、关键发现、做了哪些改动），"
    "它会被原样带回主对话。不要向用户提问。"
)
# The two messages a fork Skill leaves in the main history.
FORK_REQUEST = "（已在独立对话中执行 Skill「{name}」{args}）"
FORK_FAILED = "（Skill「{name}」未完成：{reason}）"


def render_body(skill: Skill, args: str) -> str:
    args = args.strip()
    body = skill.body.replace(DIR_PLACEHOLDER, str(skill.directory))
    if ARGS_PLACEHOLDER in body:
        return body.replace(ARGS_PLACEHOLDER, args)
    if args:
        return f"{body}\n\n{USER_INPUT_HEADING}\n\n{args}"
    return body


def active_entry(skill: Skill, args: str = "") -> ActiveSkill:
    return ActiveSkill(
        name=skill.name,
        text=render_body(skill, args),
        tools=skill.tools,
        directory=skill.directory if skill.is_directory else None,
        resources=tuple(skill.resources()),
    )


def catalog_section(skills: Sequence[Skill]) -> str:
    if not skills:
        return ""
    lines = [CATALOG_HEADING, CATALOG_INTRO, ""]
    lines += [f"- {s.name}：{s.description}" for s in skills]
    return "\n".join(lines)


def active_section(entries: Sequence[ActiveSkill]) -> str:
    if not entries:
        return ""
    parts = [f"{ACTIVE_HEADING}\n{ACTIVE_INTRO}"]
    for e in entries:
        head = f"## Skill：{e.name}"
        if e.directory is not None:
            head += f"\n（目录：{e.directory}"
            if e.resources:
                head += (f"；附带文件：{'、'.join(e.resources)}，"
                         f"用 load_skill(name=\"{e.name}\", file=\"…\") 读取")
            head += "）"
        parts.append(f"{head}\n\n{e.text.strip()}")
    return "\n\n".join(parts)


def fork_request(name: str, args: str) -> str:
    args = args.strip()
    return FORK_REQUEST.format(name=name, args=f"：{args}" if args else "")
