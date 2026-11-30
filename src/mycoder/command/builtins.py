"""The 15 built-in commands (ch10 F10-F21; ch11 F18/F19: /review became a built-in Skill,
/skills lists the Skills; ch12 F31: /hooks lists the hooks; ch14 F24: /worktree;
ch15 F40-F43: /team)."""

from __future__ import annotations

from mycoder.command.model import Command, Handler, Kind, display_width, pad, two_columns
from mycoder.command.registry import Registry
from mycoder.command.team import team_command
from mycoder.command.ui import UI
from mycoder.command.worktree import worktree_command
from mycoder.hook import Event
from mycoder.permission import Mode
from mycoder.prompt import EXECUTE_DIRECTIVE

PLAN_NOTICE = "已进入计划模式：只开放只读工具，输入 /do 开始执行"
DO_NOTICE = "已切回 default 模式"
NO_SKILLS = "没有可用的 Skill"
NO_HOOKS = "没有已加载的 Hook"
HOOKS_HEADER = "已加载的 Hook："
HOOKS_SOURCES = "来源："
SKILLS_HEADER = "可用 Skill（* 已激活）："
NO_MEMORY = "没有已加载的记忆文件"
NEW_SESSION = "已开始新会话 {id}"
NOT_WRITTEN = "（尚未写入）"


def _help(registry: Registry) -> Handler:
    def run(ui: UI, args: str) -> None:
        ui.notice(registry.help_text())

    return run


def _status(ui: UI, args: str) -> None:
    tokens_in, tokens_out = ui.usage()
    rows = [
        ("模式", ui.current_mode().value),
        ("Token", f"输入 {tokens_in} · 输出 {tokens_out}"),
        ("工具", str(ui.tool_count())),
        ("记忆", f"{ui.memory_count()} 条"),
        ("模型", ui.model_name()),
        ("目录", str(ui.work_dir())),
    ]
    ui.notice("\n".join(two_columns(rows, indent="")))


def _memory(ui: UI, args: str) -> None:
    groups = [(title, items) for title, items in ui.memory_files() if items]
    if not groups:
        ui.notice(NO_MEMORY)
        return
    lines: list[str] = []
    for title, items in groups:
        lines.append(f"{title}：")
        lines += [f"  {item}" for item in items]
    ui.notice("\n".join(lines))


def _permission(ui: UI, args: str) -> None:
    ui.notice(f"当前权限模式：{ui.current_mode().value}")


def _session(ui: UI, args: str) -> None:
    path = ui.session_path()
    shown = str(path) if path.is_file() else f"{path}{NOT_WRITTEN}"
    ui.notice("\n".join(two_columns([("会话", ui.session_id()), ("存档", shown)], indent="")))


def _plan(ui: UI, args: str) -> None:
    ui.set_permission_mode(Mode.PLAN, PLAN_NOTICE)
    if args:
        ui.send_prompt(args, args)


def _do(ui: UI, args: str) -> None:
    ui.set_permission_mode(Mode.DEFAULT, DO_NOTICE)
    ui.send_prompt("/do", EXECUTE_DIRECTIVE)


def _compact(ui: UI, args: str) -> None:
    ui.compact()


def _resume(ui: UI, args: str) -> None:
    ui.open_resume()


def _clear(ui: UI, args: str) -> None:
    ui.notice(NEW_SESSION.format(id=ui.new_session()))


def _skills(ui: UI, args: str) -> None:
    skills = ui.skills()
    if not skills:
        ui.notice(NO_SKILLS)
        return
    active = set(ui.active_skills())
    cols = [(s.name, s.mode.value, s.tier.label, s.description) for s in skills]
    widths = [max(display_width(row[i]) for row in cols) + 2 for i in range(3)]
    lines = [SKILLS_HEADER]
    for skill, row in zip(skills, cols, strict=True):
        mark = "*" if skill.name in active else " "
        lines.append(mark + " " + "".join(pad(row[i], widths[i]) for i in range(3)) + row[3])
    ui.notice("\n".join(lines))


def _hooks(ui: UI, args: str) -> None:
    rules = ui.hook_rules()
    if not rules:
        ui.notice(NO_HOOKS)
        return
    rows = [(r.name, r.event.value, r.action.type, " ".join(r.flags)) for r in rules]
    widths = [max(display_width(row[i]) for row in rows) + 2 for i in range(3)]
    lines = [HOOKS_HEADER]
    for event in Event:  # grouped in lifecycle order; dispatch order within a group
        group = [row for row in rows if row[1] == event.value]
        if group:
            lines.append(event.value)
            lines += [("  " + "".join(pad(row[i], widths[i]) for i in range(3)) + row[3])
                      .rstrip() for row in group]
    lines.append(HOOKS_SOURCES + "、".join(str(p) for p in ui.hook_sources()))
    ui.notice("\n".join(lines))


def _exit(ui: UI, args: str) -> None:
    ui.exit_app()


def register_builtins(registry: Registry) -> None:
    for cmd in (
        Command("help", "列出所有命令", Kind.LOCAL, _help(registry), aliases=("h",)),
        Command("status", "查看模式、token 用量、工具数、记忆条数、模型和目录", Kind.LOCAL,
                _status),
        Command("memory", "列出已加载的项目指令文件和笔记文件", Kind.LOCAL, _memory),
        Command("permission", "查看当前权限模式", Kind.LOCAL, _permission),
        Command("session", "查看当前会话 id 和存档路径", Kind.LOCAL, _session),
        Command("plan", "进入计划模式，只开放只读工具；可带上任务直接开始", Kind.UI, _plan,
                arg_hint="[任务]"),
        Command("do", "退出计划模式，按计划开始执行", Kind.PROMPT, _do),
        Command("compact", "压缩上下文：把较早的对话总结成摘要，保留最近的内容", Kind.UI,
                _compact),
        Command("resume", "恢复历史会话：列出之前的会话，选择后接着聊", Kind.UI, _resume),
        Command("clear", "结束当前会话，开始一个新会话（旧会话可用 /resume 找回）", Kind.UI,
                _clear, aliases=("new",)),
        Command("skills", "列出可用的 Skill（* 表示已激活）", Kind.LOCAL, _skills),
        Command("hooks", "列出已加载的 Hook（按事件分组）及其配置文件", Kind.LOCAL, _hooks),
        Command("worktree", "管理 git Worktree：创建、列出、进入、退出、删除", Kind.UI,
                worktree_command, arg_hint="<create|list|enter|exit|remove> [参数]"),
        Command("team", "管理 Agent Team：列出、查看成员、删除 Team、终止队员", Kind.UI,
                team_command, arg_hint="<list|info|delete|kill> [参数]"),
        Command("exit", "退出 mycoder（也可以在空闲时按 Ctrl+C）", Kind.UI, _exit,
                aliases=("quit",), any_time=True),
    ):
        registry.register(cmd)


def build_registry() -> Registry:
    registry = Registry()
    register_builtins(registry)
    return registry
