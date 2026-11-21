import io

from rich.console import Console

from mycoder.session import SessionMessage
from mycoder.ui.transcript import print_history, print_welcome
from tests.conftest import provider_cfg


def console():
    return Console(file=io.StringIO(), force_terminal=False, width=80, color_system=None)


def test_welcome():
    c = console()
    cfg = provider_cfg("deepseek", thinking=True, key="sk-secret-abcdefgh")
    print_welcome(c, cfg, thinking=True)
    out = c.file.getvalue()
    assert "deepseek" in out
    assert "deepseek-model" in out
    assert "thinking 开" in out
    assert "/help" in out
    assert "sk-secret-abcdefgh" not in out


def test_history():
    c = console()
    print_history(c, [
        SessionMessage("user", "我叫小明"),
        SessionMessage("assistant", "你好小明", thinking_seconds=3.4),
        SessionMessage("user", "继续"),
        SessionMessage("assistant", "半截", interrupted=True),
    ])
    out = c.file.getvalue()
    assert "> 我叫小明" in out
    assert "已思考 3 秒" in out
    assert "你好小明" in out
    assert "（已中断）" in out
