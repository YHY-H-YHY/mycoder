"""ch10: the built-in commands and the dispatcher, on a UI fake (no Textual);
ch11: /skills and Skill commands; ch12: /hooks (13 built-ins)."""

import logging
from pathlib import Path

import pytest

from mycoder.command import (
    COMMAND_FAILED,
    DO_NOTICE,
    HELP_HEADER,
    NO_HOOKS,
    NO_MEMORY,
    NO_SKILLS,
    NOT_WRITTEN,
    PLAN_NOTICE,
    SKILLS_HEADER,
    WAIT_FOR_TURN,
    Command,
    CommandError,
    Kind,
    build_registry,
    dispatch,
    sync_skill_commands,
)
from mycoder.hook import Event, HookRule, PromptAction, ShellAction
from mycoder.permission import Mode
from mycoder.prompt import EXECUTE_DIRECTIVE
from mycoder.skills import ExecMode, Skill, Tier

NAMES = ["clear", "compact", "do", "exit", "help", "hooks", "memory", "permission", "plan",
         "resume", "session", "skills", "status", "team", "worktree"]


def make_skill(name, description="说明", mode=ExecMode.INLINE, tier=Tier.BUILTIN):
    return Skill(name, description, "body", Path(f"/s/{name}.md"), tier, mode=mode)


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
        self.skill_list: list[Skill] = []
        self.active: list[str] = []
        self.rules: list[HookRule] = []
        self.sources: list[Path] = []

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

    def run_skill(self, name, args):
        self.calls.append(("run_skill", name, args))

    def skills(self):
        return self.skill_list

    def active_skills(self):
        return self.active

    def hook_rules(self):
        return self.rules

    def hook_sources(self):
        return self.sources

    def worktrees(self):
        return None

    def run_async(self, coro):
        coro.close()


@pytest.fixture
def ui(tmp_path):
    return FakeUI(tmp_path)


@pytest.fixture
def reg():
    return build_registry()


def run(reg, ui, text):
    assert dispatch(reg, ui, text) is True
    return ui.notices[-1] if ui.notices else None


def test_builtins(reg):
    assert len(reg) == 15
    assert sorted(c.name for c in reg) == NAMES
    kinds = {c.name: c.kind for c in reg}
    assert {n for n, k in kinds.items() if k is Kind.LOCAL} == {
        "help", "status", "memory", "permission", "session", "skills", "hooks"}
    assert {n for n, k in kinds.items() if k is Kind.PROMPT} == {"do"}
    assert not any(c.skill for c in reg)
    assert [c.name for c in reg if c.takes_args] == ["plan", "worktree", "team"]
    assert [c.name for c in reg if c.any_time] == ["exit"]
    assert {a: reg.lookup(a).name for a in ("h", "new", "quit")} == {
        "h": "help", "new": "clear", "quit": "exit"}


def test_help(reg, ui):
    out = run(reg, ui, "/help")
    lines = out.splitlines()
    assert lines[0] == HELP_HEADER and len(lines) == 16
    assert [x.split()[0] for x in lines[1:]] == [f"/{n}" for n in NAMES]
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


def test_plan_and_do(reg, ui):
    run(reg, ui, "/plan")
    assert ui.calls == [("set_mode", Mode.PLAN, PLAN_NOTICE)]
    run(reg, ui, "/plan 写个函数")
    assert ui.calls[-1] == ("send_prompt", "写个函数", "写个函数")
    ui.calls.clear()
    run(reg, ui, "/do")
    assert ui.calls == [("set_mode", Mode.DEFAULT, DO_NOTICE),
                        ("send_prompt", "/do", EXECUTE_DIRECTIVE)]
    assert reg.lookup("review") is None  # ch11: a built-in Skill now


def test_skills_command(reg, ui):
    assert run(reg, ui, "/skills") == NO_SKILLS
    ui.skill_list = [make_skill("commit", "提交改动"),
                     make_skill("review", "审查", ExecMode.FORK, Tier.PROJECT)]
    ui.active = ["review"]
    lines = run(reg, ui, "/skills").splitlines()
    assert lines[0] == SKILLS_HEADER
    assert lines[1].split() == ["commit", "inline", "内置", "提交改动"]
    assert lines[1].startswith("  commit")
    assert lines[2].split() == ["*", "review", "fork", "项目", "审查"]
    assert lines[1].index("提交改动") == lines[2].index("审查")  # descriptions line up
    assert ui.calls == []


def test_skill_commands(reg, ui):
    skills = [make_skill("commit", "提交改动"), make_skill("help", "冒名"),
              make_skill("review", "审查", ExecMode.FORK)]
    notices = sync_skill_commands(reg, skills)
    assert len(notices) == 1 and "help" in notices[0] and "load_skill" in notices[0]
    cmd = reg.lookup("commit")
    assert cmd.skill and cmd.kind is Kind.PROMPT and cmd.description == "提交改动 [skill]"
    assert cmd.usage == "/commit [参数]"
    assert reg.lookup("help").skill is False
    assert len(reg) == 17
    run(reg, ui, "/commit 只提交文档")
    run(reg, ui, "/review")
    assert ui.calls == [("run_skill", "commit", "只提交文档"), ("run_skill", "review", "")]
    ui.busy = True
    assert run(reg, ui, "/commit") == WAIT_FOR_TURN
    # A hot update replaces the whole set.
    assert sync_skill_commands(reg, [make_skill("test")]) == []
    assert reg.lookup("commit") is None and reg.lookup("review") is None
    assert reg.lookup("test").skill and len(reg) == 16
    assert [c.name for c in reg.complete("te")] == ["team", "test"]


def test_unregister(reg):
    reg.unregister("clear")
    assert reg.lookup("clear") is None and reg.lookup("new") is None and len(reg) == 14
    reg.unregister("quit")  # an alias is not a command name
    assert reg.lookup("exit") is not None
    reg.unregister("nope")


def test_hooks_command(reg, ui, tmp_path):
    assert run(reg, ui, "/hooks") == NO_HOOKS
    project, user = tmp_path / "p" / "hooks.yaml", tmp_path / "u" / "hooks.yaml"
    ui.rules = [
        HookRule("guard", Event.PRE_TOOL_USE, ShellAction("x"), project),
        HookRule("hello", Event.SESSION_START, PromptAction("hi"), project, only_once=True),
        HookRule("audit-long-name", Event.PRE_TOOL_USE, ShellAction("y"), user,
                 is_async=True),
    ]
    ui.sources = [project, user]
    lines = run(reg, ui, "/hooks").splitlines()
    assert lines[0] == "已加载的 Hook："
    # grouped by event in lifecycle order, dispatch order inside a group
    assert lines[1] == "SessionStart" and lines[3] == "PreToolUse"
    assert lines[2].split() == ["hello", "SessionStart", "prompt", "[once]"]
    assert lines[4].split() == ["guard", "PreToolUse", "shell"]
    assert lines[5].split() == ["audit-long-name", "PreToolUse", "shell", "[async]"]
    assert lines[2].index("SessionStart") == lines[4].index("PreToolUse")  # columns line up
    assert lines[-1] == f"来源：{project}、{user}"
    ui.busy = True  # a local command, allowed during a reply
    assert run(reg, ui, "/hooks").startswith("已加载的 Hook")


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
    for text in ("/clear", "/resume", "/compact", "/plan", "/do", "/new"):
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
