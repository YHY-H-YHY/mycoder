"""The 12 built-in commands (ch10 F10-F21)."""

from __future__ import annotations

from mycoder.command.model import Command, Handler, Kind, two_columns
from mycoder.command.registry import Registry
from mycoder.command.ui import UI
from mycoder.permission import Mode
from mycoder.prompt import EXECUTE_DIRECTIVE

PLAN_NOTICE = "已进入计划模式：只开放只读工具，输入 /do 开始执行"
DO_NOTICE = "已切回 default 模式"
REVIEW_DIRECTIVE = (
    "请审查本次对话中涉及的代码改动：指出潜在的 bug 和边界问题、可读性问题，"
    "以及可以简化的地方。按严重程度从高到低列出，每条给出文件位置和修改建议；"
    "如果还没有看过相关代码，先读取再审查。"
)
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


def _review(ui: UI, args: str) -> None:
    ui.send_prompt("/review", REVIEW_DIRECTIVE)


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
        Command("review", "让模型审查本次对话中的代码改动", Kind.PROMPT, _review),
        Command("exit", "退出 mycoder（也可以在空闲时按 Ctrl+C）", Kind.UI, _exit,
                aliases=("quit",), any_time=True),
    ):
        registry.register(cmd)


def build_registry() -> Registry:
    registry = Registry()
    register_builtins(registry)
    return registry
