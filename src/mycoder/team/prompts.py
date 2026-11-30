"""Team prompt texts (ch15 F18/F19/F29/F32)."""

from __future__ import annotations

from collections.abc import Sequence

from mycoder.team.mailbox import Message, MessageType
from mycoder.team.model import Team

UPDATE_TEXT_MAX = 8000  # characters of one message in <team-update> (F32)
INCOMING_TEXT_MAX = 8000

TEAM_SUFFIX = """\
IMPORTANT: You are running as an agent in a team.
Just writing a response in text is not visible to others
on your team - you MUST use the SendMessage tool.
The user interacts primarily with the team lead.
Your work is coordinated through the task system
and teammate messaging.

# 团队协作
- 你在自己的 git Worktree 里工作，只能读写这个目录（以及系统临时目录）。完成修改后在 Worktree 里
  git add / git commit，Lead 会把你的分支合并回主线。
- 用 TeamTaskList / TeamTaskGet 查看共享任务，领取任务时用 TeamTaskUpdate 把 assignee 设为自己、
  status 设为 in_progress，完成后设为 completed。
- 需要和队友或 Lead 沟通时用 SendMessage（name 填对方成员名，lead 是负责人，* 是广播）。
- 一段工作结束时，你的最后一条回复会自动作为空闲通知转给 Lead，请在其中简要总结做了什么、
  改了哪些文件、commit 了没有。
- 收到 shutdown_request 时：同意就用 SendMessage(name="lead", type="shutdown_response",
  request_id=原样抄回, approve=true) 回复，然后结束；不同意就 approve=false 并说明原因。
- 如果你处于计划模式（只能用只读工具）：先调研并写出计划，用 SendMessage(name="lead",
  type="plan_approval_request", message=计划全文) 提交，然后结束本段，等待 Lead 审批。"""

TEAM_UPDATE_PROMPT = "[team-update] 队员发来新消息，请查看 <team-update> 并按团队流程处理。"


def _role(team: Team, agent_type: str, agent_id: str) -> str:
    if agent_id == team.lead_agent_id:
        return "lead"
    return agent_type or "fork"


def team_context(team: Team, member_name: str, agent_id: str, worktree: str) -> str:
    roster = ", ".join(f"{m.name}({_role(team, m.agent_type, m.agent_id)})"
                       for m in team.members)
    return ("<team-context>\n"
            f"team: {team.sanitized_name}\n"
            f"你的成员名: {member_name}\n"
            f"你的 agent_id: {agent_id}\n"
            f"worktree 目录: {worktree}\n"
            f"当前团队成员: {roster}\n"
            "</team-context>")


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + "…（已截断）"


def _guidance(msg: Message) -> str:
    rid = msg.request_id
    if msg.type is MessageType.SHUTDOWN_REQUEST:
        return (f"Lead 请求你结束工作（request_id={rid}）。同意：SendMessage(name=\"lead\", "
                f"type=\"shutdown_response\", request_id=\"{rid}\", approve=true, message=简短说明)"
                "，然后结束；不同意：approve=false 并在 message 里说明原因。")
    if msg.type is MessageType.PLAN_APPROVAL_RESPONSE:
        if msg.approve is True:
            return (f"Lead 已批准你的计划（request_id={rid}）。权限模式已切换到 default，"
                    "现在开始按计划执行。")
        if msg.approve is False:
            return (f"Lead 驳回了你的计划（request_id={rid}），修改意见见上文。你仍处于计划模式，"
                    "请修改计划后用 plan_approval_request 重新提交。")
    return ""


def incoming_messages(messages: Sequence[Message]) -> str:
    lines = ["<incoming-messages>", f"收到 {len(messages)} 条新消息："]
    for i, msg in enumerate(messages, 1):
        meta = f"type={msg.type.value}"
        if msg.request_id:
            meta += f"，request_id={msg.request_id}"
        if msg.approve is not None:
            meta += f"，approve={'true' if msg.approve else 'false'}"
        lines.append(f"[{i}] 来自 {msg.from_}（{meta}，ts={msg.timestamp}）：")
        body = _clip(msg.text, INCOMING_TEXT_MAX) or "（无正文）"
        lines += [f"    {line}" for line in body.splitlines()]
        guide = _guidance(msg)
        if guide:
            lines.append(f"    → {guide}")
    lines.append("</incoming-messages>")
    return "\n".join(lines)


def team_update(items: Sequence[tuple[str, Message]], limit: int = UPDATE_TEXT_MAX) -> str:
    """The lead's view of new teammate mail (F32)."""
    lines = ["<team-update>", f"收到 {len(items)} 条队员消息："]
    for i, (team, msg) in enumerate(items, 1):
        meta = f"type={msg.type.value}"
        if msg.request_id:
            meta += f"，request_id={msg.request_id}"
        if msg.approve is not None:
            meta += f"，approve={'true' if msg.approve else 'false'}"
        lines.append(f"[{i}] 团队 {team} · 来自 {msg.from_}（{meta}，ts={msg.timestamp}）：")
        body = _clip(msg.text, limit) or "（无正文）"
        lines += [f"    {line}" for line in body.splitlines()]
        if msg.type is MessageType.PLAN_APPROVAL_REQUEST:
            lines.append(
                f"    → 这是计划审批请求：用 SendMessage(name=\"{msg.from_}\", "
                f"type=\"plan_approval_response\", request_id=\"{msg.request_id}\", "
                "approve=true 或 false, message=驳回时的修改意见) 回复。")
    lines.append("</team-update>")
    return "\n".join(lines)
