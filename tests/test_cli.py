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
        apps.append(self)

    apps = []

    monkeypatch.setattr(MyCoderApp, "run_async", fake_run_async)
    monkeypatch.setattr("mycoder.cli._last_apps", apps, raising=False)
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


def test_startup_loads_instructions_memory_and_cleans(env):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    (cwd / "MYCODER.md").write_text("项目规则：用中文", encoding="utf-8")
    (home / "memory").mkdir(parents=True)
    (home / "memory" / "MEMORY.md").write_text(
        "- [user_preference] [简洁](user_preference_terse.md) — 回复简洁", encoding="utf-8")
    sessions = cwd / ".mycoder" / "sessions"
    for name in ("20200101-000000-dead", "1717000000-abc12345"):
        (sessions / name).mkdir(parents=True)
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    assert "项目规则：用中文" in app.instructions
    assert "回复简洁" in app.memory.render_index()
    assert app._persist is True
    assert [p.name for p in sessions.iterdir()] == ["1717000000-abc12345"]
    assert len(app.commands) == 12  # ch10: the registry built at startup
    assert app.instruction_files == (cwd / "MYCODER.md",)


def test_command_conflict_stops_startup(env, monkeypatch, capsys):
    import mycoder.cli
    from mycoder.command import builtins

    home, _, _ = env
    write_user(home, GOOD.format(name="user"))
    original = builtins.register_builtins

    def twice(registry):
        original(registry)
        original(registry)  # every name clashes; the first is /help

    monkeypatch.setattr(builtins, "register_builtins", twice)
    assert cli.run([]) == 1
    err = capsys.readouterr().err
    assert "命令注册失败" in err and "/help" in err
    assert mycoder.cli._last_apps == []  # the TUI never started


class _NoMcp:
    async def start(self, cfg):
        from types import SimpleNamespace

        return SimpleNamespace(warnings=[], tools=[], notices=lambda: [])

    async def close(self):
        pass


async def test_run_app_cleans_in_background_and_waits_for_memory(tmp_path, monkeypatch, capsys):
    import threading
    import time

    from mycoder.mcp import McpConfig

    done = threading.Event()

    def slow_clean(path):
        time.sleep(0.3)
        done.set()
        return 0

    monkeypatch.setattr("mycoder.session.clean_expired", slow_clean)
    events = []

    class App:
        def __init__(self, config, **kw):
            self.kw = kw

        async def run_async(self):
            events.append(("app ran", done.is_set()))

        @property
        def has_background(self):
            return True

        async def wait_background(self, timeout):
            events.append(("waited", timeout))

    assert await cli.run_app("CFG", McpConfig(), app_factory=App, manager=_NoMcp(),
                             root=tmp_path) == 0
    assert events == [("app ran", False), ("waited", cli.MEMORY_EXIT_WAIT)]
    assert done.is_set()  # awaited before returning
    assert "正在保存记忆" in capsys.readouterr().err


def test_logging_redacts(env):
    home, _, _ = env
    write_user(home, GOOD.format(name="user"))
    assert cli.run([]) == 0
    log_text = (home / "logs" / "mycoder.log").read_text(encoding="utf-8")
    assert "starting" in log_text
    assert "sk-test-1234567890" not in log_text
