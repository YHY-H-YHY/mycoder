"""ch10: the 12 built-in commands and the dispatcher, on a UI fake (no Textual)."""

import logging
from pathlib import Path

import pytest

from mycoder.command import (
    COMMAND_FAILED,
    DO_NOTICE,
    HELP_HEADER,
    NO_MEMORY,
    NOT_WRITTEN,
    PLAN_NOTICE,
    REVIEW_DIRECTIVE,
    WAIT_FOR_TURN,
    Command,
    CommandError,
    Kind,
    build_registry,
    dispatch,
)
from mycoder.permission import Mode
from mycoder.prompt import EXECUTE_DIRECTIVE

NAMES = ["clear", "compact", "do", "exit", "help", "memory", "permission", "plan", "resume",
         "review", "session", "status"]


class FakeUI:
    def __init__(self, tmp_path: Path) -> None:
        self.notices: list[str] = []
        self.calls: list[tuple] = []
        self.busy = False
        self._mode = Mode.DEFAULT
        self.tokens = (0, 0)
        self.files: list[tuple[str, list[str]]] = []
        self.notes = 0
        self.dir = tmp_path
        self.archive = tmp_path / "conversation.jsonl"
        self.sid = "20261125-100000-abcd"

    def notice(self, text):
        self.notices.append(text)

    def is_busy(self):
        return self.busy

    def current_mode(self):
        return self._mode

    def set_permission_mode(self, mode, notice=None):
        self._mode = mode
        self.calls.append(("set_mode", mode, notice))

    def send_prompt(self, shown, text):
        self.calls.append(("send_prompt", shown, text))

    def usage(self):
        return self.tokens

    def model_name(self):
        return "deepseek-chat"

    def work_dir(self):
        return self.dir

    def tool_count(self):
        return 9

    def memory_files(self):
        return self.files

    def memory_count(self):
        return self.notes

    def session_id(self):
        return self.sid

    def session_path(self):
        return self.archive

    def exit_app(self):
        self.calls.append(("quit",))

    def compact(self):
        self.calls.append(("compact",))

    def open_resume(self):
        self.calls.append(("open_resume",))

    def new_session(self):
        self.calls.append(("new_session",))
        self.sid = "20261125-110000-beef"
        return self.sid


@pytest.fixture
def ui(tmp_path):
    return FakeUI(tmp_path)


@pytest.fixture
def reg():
    return build_registry()


def run(reg, ui, text):
    assert dispatch(reg, ui, text) is True
    return ui.notices[-1] if ui.notices else None


def test_twelve_builtins(reg):
    assert len(reg) == 12
    assert sorted(c.name for c in reg) == NAMES
    kinds = {c.name: c.kind for c in reg}
    assert {n for n, k in kinds.items() if k is Kind.LOCAL} == {
        "help", "status", "memory", "permission", "session"}
    assert {n for n, k in kinds.items() if k is Kind.PROMPT} == {"do", "review"}
    assert [c.name for c in reg if c.takes_args] == ["plan"]
    assert [c.name for c in reg if c.any_time] == ["exit"]
    assert {a: reg.lookup(a).name for a in ("h", "new", "quit")} == {
        "h": "help", "new": "clear", "quit": "exit"}


def test_help(reg, ui):
    out = run(reg, ui, "/help")
    lines = out.splitlines()
    assert lines[0] == HELP_HEADER and len(lines) == 13
    assert [x.split()[0] for x in lines[1:]] == [f"/{n}" for n in NAMES[:7]] + [
        "/plan", "/resume", "/review", "/session", "/status"]
    assert "/plan [任务]" in out
    assert run(reg, ui, "/h") == out and run(reg, ui, "/HELP") == out
    assert ui.calls == []


def test_status(reg, ui):
    ui.tokens, ui.notes, ui._mode = (1234, 56), 3, Mode.ACCEPT_EDITS
    lines = run(reg, ui, "/status").splitlines()
    assert [x.split()[0] for x in lines] == ["模式", "Token", "工具", "记忆", "模型", "目录"]
    assert lines[0].endswith("acceptEdits")
    assert lines[1].endswith("输入 1234 · 输出 56")
    assert lines[2].endswith(" 9") and lines[3].endswith("3 条")
    assert lines[4].endswith("deepseek-chat") and lines[5].endswith(str(ui.dir))
    assert len({len(x) - len(x.lstrip()) for x in lines}) == 1


def test_memory(reg, ui):
    assert run(reg, ui, "/memory") == NO_MEMORY
    ui.files = [("项目指令", ["D:/p/MYCODER.md"]), ("项目笔记", []),
                ("用户笔记（~/.mycoder/memory）", ["MEMORY.md", "user_preference_terse.md"])]
    out = run(reg, ui, "/memory")
    assert out.splitlines() == [
        "项目指令：", "  D:/p/MYCODER.md",
        "用户笔记（~/.mycoder/memory）：", "  MEMORY.md", "  user_preference_terse.md"]


def test_permission(reg, ui):
    assert run(reg, ui, "/permission") == "当前权限模式：default"
    ui._mode = Mode.BYPASS
    assert run(reg, ui, "/permission") == "当前权限模式：bypassPermissions"


def test_session(reg, ui):
    out = run(reg, ui, "/session")
    assert ui.sid in out and str(ui.archive) in out and out.endswith(NOT_WRITTEN)
    ui.archive.write_text("{}\n", encoding="utf-8")
    assert not run(reg, ui, "/session").endswith(NOT_WRITTEN)


def test_plan_do_review(reg, ui):
    run(reg, ui, "/plan")
    assert ui.calls == [("set_mode", Mode.PLAN, PLAN_NOTICE)]
    run(reg, ui, "/plan 写个函数")
    assert ui.calls[-1] == ("send_prompt", "写个函数", "写个函数")
    ui.calls.clear()
    run(reg, ui, "/do")
    assert ui.calls == [("set_mode", Mode.DEFAULT, DO_NOTICE),
                        ("send_prompt", "/do", EXECUTE_DIRECTIVE)]
    run(reg, ui, "/review")
    assert ui.calls[-1] == ("send_prompt", "/review", REVIEW_DIRECTIVE)
    assert "审查" in REVIEW_DIRECTIVE


def test_ui_commands(reg, ui):
    for text in ("/compact", "/resume", "/exit", "/quit"):
        run(reg, ui, text)
    assert ui.calls == [("compact",), ("open_resume",), ("quit",), ("quit",)]
    assert run(reg, ui, "/clear") == "已开始新会话 20261125-110000-beef"
    assert run(reg, ui, "/new").startswith("已开始新会话")
    assert ui.calls[-2:] == [("new_session",), ("new_session",)]


def test_dispatch_messages(reg, ui):
    assert dispatch(reg, ui, "你好") is False
    assert dispatch(reg, ui, "/home/a.py 是什么") is False
    assert ui.notices == [] and ui.calls == []
    assert run(reg, ui, "/foobar") == "未知命令 /foobar，输入 /help 查看可用命令"
    assert run(reg, ui, "/status 多余") == "/status 不接受参数"
    assert ui.calls == []


def test_busy_rules(reg, ui):
    ui.busy = True
    assert run(reg, ui, "/status").splitlines()[0].startswith("模式")
    for text in ("/clear", "/review", "/resume", "/compact", "/plan", "/do", "/new"):
        assert run(reg, ui, text) == WAIT_FOR_TURN
    assert ui.calls == []
    run(reg, ui, "/exit")
    assert ui.calls == [("quit",)]


def test_failing_handler(reg, ui, caplog):
    def boom(ui, args):
        raise ValueError("secret detail")

    reg.register(Command("boom", "x", Kind.LOCAL, boom))
    with caplog.at_level(logging.INFO, logger="mycoder.command"):
        assert run(reg, ui, "/boom") == COMMAND_FAILED.format(name="boom", error="ValueError")
    assert "secret detail" not in caplog.text


def test_log_has_no_arguments(reg, ui, caplog):
    with caplog.at_level(logging.INFO, logger="mycoder.command"):
        run(reg, ui, "/plan 这是秘密任务")
    assert "command: /plan (ui)" in caplog.text
    assert "秘密任务" not in caplog.text


def test_conflict_on_builtin_registry(reg):
    with pytest.raises(CommandError, match="/help"):
        reg.register(Command("help", "again", Kind.LOCAL, lambda ui, a: None))
    with pytest.raises(CommandError, match="/quit 已被 /exit"):
        reg.register(Command("leave", "x", Kind.UI, lambda ui, a: None, aliases=("quit",)))
