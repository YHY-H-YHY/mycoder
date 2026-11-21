from datetime import timedelta

import pytest

from mycoder import cli
from mycoder.app import App
from mycoder.session import SessionMessage, SessionStore, now

CONFIG = """\
default: deepseek
providers:
  - name: deepseek
    protocol: deepseek
    model: deepseek-chat
    base_url: https://api.deepseek.com
    api_key: sk-deepseek-1234567890
    thinking: true
  - name: openai
    protocol: openai
    model: gpt-5-mini
    base_url: https://api.openai.com/v1
    api_key: sk-openai-abcdefghij
"""


@pytest.fixture
def captured(monkeypatch):
    got = []

    async def fake_run(self):
        got.append(self)
        return 0

    monkeypatch.setattr(App, "run", fake_run)
    return got


@pytest.fixture
def configured(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(CONFIG, encoding="utf-8")
    return home


def save_session(home, sid, provider="deepseek", minutes=0, first="我叫小明"):
    store = SessionStore(home / "sessions")
    s = store.new_session(provider)
    s.id = sid
    s.updated_at = now() + timedelta(minutes=minutes)
    s.messages = [SessionMessage("user", first), SessionMessage("assistant", "好")]
    store.save(s)
    return s


# ---- T29 ----

def test_missing_config(home, captured, capsys):
    assert cli.run([]) == 1
    err = capsys.readouterr().err
    assert "示例" in err
    assert captured == []


def test_yaml_error(home, captured, capsys):
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("providers: [\n  - a", encoding="utf-8")
    assert cli.run([]) == 1
    assert "YAML" in capsys.readouterr().err


def test_unknown_provider(configured, captured, capsys):
    assert cli.run(["--provider", "nope"]) == 1
    err = capsys.readouterr().err
    assert "deepseek" in err and "openai" in err


def test_default_provider(configured, captured):
    assert cli.run([]) == 0
    assert captured[0].provider_name == "deepseek"
    assert captured[0].session.messages == []


def test_provider_override(configured, captured):
    cli.run(["--provider", "openai"])
    assert captured[0].provider_name == "openai"


def test_continue_and_resume_exclusive(configured, captured):
    with pytest.raises(SystemExit) as info:
        cli.run(["--continue", "--resume"])
    assert info.value.code == 2


# ---- T30 ----

def test_continue_restores_latest(configured, captured):
    save_session(configured, "old", minutes=0)
    save_session(configured, "new", minutes=5)
    cli.run(["--continue"])
    assert captured[0].session.id == "new"
    assert captured[0].provider_name == "deepseek"


def test_continue_empty(configured, captured):
    cli.run(["--continue"])
    assert captured[0].session.messages == []
    assert any("没有可恢复的会话" in n for n in captured[0].notices)


def test_continue_provider_gone(configured, captured):
    save_session(configured, "s", provider="gone")
    cli.run(["--continue"])
    assert captured[0].provider_name == "deepseek"
    assert any("gone" in n for n in captured[0].notices)


def test_continue_with_provider_flag(configured, captured):
    save_session(configured, "s", provider="deepseek")
    cli.run(["--continue", "--provider", "openai"])
    assert captured[0].session.id == "s"
    assert captured[0].provider_name == "openai"


def test_continue_skips_corrupt(configured, captured):
    save_session(configured, "older", minutes=0)
    save_session(configured, "newest", minutes=5)
    (configured / "sessions" / "newest.json").write_text("{broken", encoding="utf-8")
    cli.run(["--continue"])
    assert captured[0].session.id == "older"
    assert any("newest.json" in n for n in captured[0].notices)


def test_resume_pick(configured, captured, monkeypatch):
    save_session(configured, "a", minutes=0)
    save_session(configured, "b", minutes=5)
    monkeypatch.setattr(cli.picker, "pick_session", lambda items: items[1].session)
    cli.run(["--resume"])
    assert captured[0].session.id == "a"


def test_resume_cancel(configured, captured, monkeypatch):
    save_session(configured, "a")
    monkeypatch.setattr(cli.picker, "pick_session", lambda items: None)
    cli.run(["--resume"])
    assert captured[0].session.messages == []


def test_resume_empty(configured, captured, monkeypatch):
    def boom(items):
        raise AssertionError("picker should not open")

    monkeypatch.setattr(cli.picker, "pick_session", boom)
    cli.run(["--resume"])
    assert any("没有可恢复的会话" in n for n in captured[0].notices)
