import pytest

from mycoder import __version__, cli
from mycoder.tui.app import MyCoderApp

GOOD = """\
providers:
  - name: {name}
    protocol: deepseek
    api_key: sk-test-1234567890
    model: deepseek-chat
"""


@pytest.fixture
def env(home, tmp_path, monkeypatch):
    cwd = tmp_path / "work"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    seen = []

    async def fake_run_async(self):  # ch07: the app runs inside asyncio.run(run_app(...))
        seen.append(self.config)

    monkeypatch.setattr(MyCoderApp, "run_async", fake_run_async)
    return home, cwd, seen


def write_user(home, text):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(text, encoding="utf-8")


def test_version(capsys):
    with pytest.raises(SystemExit) as info:
        cli.run(["--version"])
    assert info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_missing_config(env, capsys):
    home, cwd, seen = env
    assert cli.run([]) == 1
    err = capsys.readouterr().err
    assert str(cwd / "mycoder.yaml") in err
    assert str(home / "config.yaml") in err
    assert "providers:" in err
    assert seen == []


@pytest.mark.parametrize(("text", "needle"), [
    ("providers: [\n  - name", "YAML"),
    (GOOD.format(name="a").replace("    api_key: sk-test-1234567890\n", ""), "api_key"),
    (GOOD.format(name="a").replace("protocol: deepseek", "protocol: nope"), "protocol"),
    (GOOD.format(name="a") + GOOD.format(name="a").replace("providers:\n", ""), "重复"),
])
def test_config_errors(env, capsys, text, needle):
    home, _, seen = env
    write_user(home, text)
    assert cli.run([]) == 1
    err = capsys.readouterr().err
    assert "配置错误" in err and needle in err
    assert "Traceback" not in err
    assert "sk-test-1234567890" not in err
    assert seen == []


def test_user_config_used(env):
    home, _, seen = env
    write_user(home, GOOD.format(name="user"))
    assert cli.run([]) == 0
    assert [p.name for p in seen[0].providers] == ["user"]


def test_local_config_preferred(env):
    home, cwd, seen = env
    write_user(home, GOOD.format(name="user"))
    (cwd / "mycoder.yaml").write_text(GOOD.format(name="local"), encoding="utf-8")
    assert cli.run([]) == 0
    assert [p.name for p in seen[0].providers] == ["local"]


def test_logging_redacts(env):
    home, _, _ = env
    write_user(home, GOOD.format(name="user"))
    assert cli.run([]) == 0
    log_text = (home / "logs" / "mycoder.log").read_text(encoding="utf-8")
    assert "starting" in log_text
    assert "sk-test-1234567890" not in log_text
