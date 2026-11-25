"""ch10: command registry and parser."""

import subprocess
import sys

import pytest

from mycoder.command import (
    HELP_HEADER,
    Command,
    CommandError,
    Kind,
    Registry,
    display_width,
    pad,
    parse,
)


def noop(ui, args):
    pass


def cmd(name, *aliases, hidden=False, description="说明", arg_hint=None):
    return Command(name, description, Kind.LOCAL, noop, aliases=aliases, hidden=hidden,
                   arg_hint=arg_hint)


@pytest.fixture
def reg():
    r = Registry()
    r.register(cmd("status"))
    r.register(cmd("session"))
    r.register(cmd("help", "h"))
    return r


@pytest.mark.parametrize(("new", "clash"), [
    (cmd("status"), "/status 已被 /status"),
    (cmd("quit", "status"), "/status 已被 /status"),
    (cmd("hh", "h"), "/h 已被 /help"),
    (cmd("h"), "/h 已被 /help"),
    (cmd("exit", "q", "q"), "/q 在 /exit 中重复"),
    (cmd("exit", "exit"), "/exit 在 /exit 中重复"),
])
def test_conflicts(reg, new, clash):
    with pytest.raises(CommandError) as e:
        reg.register(new)
    assert clash in str(e.value)
    assert len(reg) == 3  # nothing of the rejected command was registered
    assert [c.name for c in reg.visible()] == ["help", "session", "status"]
    assert reg.lookup("h").name == "help"


@pytest.mark.parametrize("bad", ["Help", "1x", "a b", "", "-x", "x/y"])
def test_invalid_names(bad):
    with pytest.raises(CommandError) as e:
        Registry().register(cmd(bad))
    assert "不合法" in str(e.value)
    with pytest.raises(CommandError):
        Registry().register(cmd("ok", bad))


def test_lookup_case_and_alias(reg):
    assert reg.lookup("HELP").name == "help"
    assert reg.lookup("H").name == "help"
    assert reg.lookup("nope") is None


def test_hidden(reg):
    reg.register(cmd("secret", hidden=True))
    assert reg.lookup("secret").name == "secret"
    assert "secret" not in [c.name for c in reg.visible()]
    assert reg.complete("se") == [reg.lookup("session")]
    assert "/secret" not in reg.help_text()


def test_complete_by_name_only(reg):
    assert [c.name for c in reg.complete("s")] == ["session", "status"]
    assert [c.name for c in reg.complete("S")] == ["session", "status"]
    assert reg.complete("h") == [reg.lookup("help")]
    reg.register(cmd("exit", "quit"))
    assert reg.complete("q") == []  # aliases are not completion candidates
    assert [c.name for c in reg.complete("")] == ["exit", "help", "session", "status"]


def test_help_text_sorted_and_aligned():
    r = Registry()
    r.register(cmd("zeta", description="最后"))
    r.register(cmd("plan", description="计划", arg_hint="[任务]"))
    r.register(cmd("do", "d", description="执行"))
    lines = r.help_text().splitlines()
    assert lines[0] == HELP_HEADER
    assert [x.split()[0] for x in lines[1:]] == ["/do", "/plan", "/zeta"]
    assert "/d " not in r.help_text()  # no aliases
    descriptions = ["执行", "计划", "最后"]
    starts = {display_width(x[: x.index(d)]) for x, d in zip(lines[1:], descriptions, strict=True)}
    assert len(starts) == 1  # the description column lines up (CJK hint counted wide)


def test_pad_counts_wide_characters():
    assert display_width("模式") == 4
    assert pad("模式", 6) == "模式  "
    assert pad("Token", 6) == "Token "


@pytest.mark.parametrize(("text", "name", "args"), [
    ("/help", "help", ""),
    ("/Help", "help", ""),
    ("  /do  ", "do", ""),
    ("/plan 写个函数", "plan", "写个函数"),
    ("/plan   多个   空格  ", "plan", "多个   空格"),
    ("/status\tx", "status", "x"),
    ("/new-session_2", "new-session_2", ""),
])
def test_parse(text, name, args):
    parsed = parse(text)
    assert parsed is not None and (parsed.name, parsed.args) == (name, args)


@pytest.mark.parametrize("text", ["", "   ", "hello", "/", "/ help", "/home/a.py 是什么",
                                  "/1x", "a /help", "//help", "/help/"])
def test_not_a_command(text):
    assert parse(text) is None


def test_command_package_has_no_ui_framework():
    code = "import sys, mycoder.command; print('textual' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.strip() == "False"
