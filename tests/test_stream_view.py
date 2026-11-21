import io

from rich.console import Console

from mycoder.providers.errors import AuthError
from mycoder.ui.stream_view import StreamView, _split_stable


def console():
    return Console(file=io.StringIO(), force_terminal=False, width=80, color_system=None)


def output(c: Console) -> str:
    return c.file.getvalue()


def test_split_paragraphs():
    stable, tail = _split_stable("第一段\n\n第二段正在")
    assert stable == "第一段\n\n"
    assert tail == "第二段正在"


def test_split_no_blank_line():
    assert _split_stable("一行还没完") == ("", "一行还没完")
    assert _split_stable("a\nb") == ("", "a\nb")


def test_split_ignores_blank_in_code_fence():
    buf = "intro\n\n```python\ndef f():\n\n    return 1\n"
    stable, tail = _split_stable(buf)
    assert stable == "intro\n\n"
    assert tail.startswith("```python")


def test_split_after_closed_fence():
    buf = "```\ncode\n\nmore\n```\n\nnext"
    stable, tail = _split_stable(buf)
    assert stable.endswith("```\n\n")
    assert tail == "next"


def test_full_turn_output():
    c = console()
    v = StreamView(c)
    v.start(thinking=True)
    v.thinking("思考内容")
    v.thinking_done(2.4)
    v.text("# 标题\n\n")
    v.text("正文第一段\n\n")
    v.text("最后一段")
    v.finish(interrupted=True)
    out = output(c)
    assert "已思考 2 秒" in out
    assert "标题" in out
    assert "正文第一段" in out
    assert "最后一段" in out
    assert "（已中断）" in out
    assert "思考内容" not in out


def test_thinking_seconds_minimum_one():
    c = console()
    v = StreamView(c)
    v.start(thinking=True)
    v.thinking_done(0.2)
    v.finish(interrupted=False)
    assert "已思考 1 秒" in output(c)


def test_fail_output():
    c = console()
    v = StreamView(c)
    v.start(thinking=False)
    v.fail(AuthError("HTTP 401：bad [key]", 401))
    out = output(c)
    assert "认证失败" in out
    assert "bad [key]" in out
    assert "api_key" in out  # hint
