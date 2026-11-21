from datetime import datetime, timedelta

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from mycoder.session import Session, SessionInfo, SessionMessage
from mycoder.ui.picker import format_item, pick_session


def items(tmp_path):
    base = datetime(2026, 11, 21, 15, 30).astimezone()
    out = []
    for i in range(3):
        s = Session(f"s{i}", "deepseek", base, base - timedelta(minutes=i),
                    [SessionMessage("user", f"消息{i}")])
        out.append(SessionInfo(s, tmp_path / f"s{i}.json"))
    return out


def test_format_item(tmp_path):
    assert format_item(items(tmp_path)[0]) == "2026-11-21 15:30  deepseek  消息0"


def test_pick_second(tmp_path):
    with create_pipe_input() as inp:
        inp.send_text("\x1b[B\r")
        chosen = pick_session(items(tmp_path), input=inp, output=DummyOutput())
    assert chosen.id == "s1"


def test_escape_cancels(tmp_path):
    with create_pipe_input() as inp:
        inp.send_text("\x1b")
        chosen = pick_session(items(tmp_path), input=inp, output=DummyOutput())
    assert chosen is None


def test_empty_list():
    assert pick_session([]) is None
