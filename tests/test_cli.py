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
    # ch10: 12 built-ins; ch11: plus the three built-in Skills; ch12: /hooks; ch14: /worktree
    assert len(app.commands) == 18  # ch15: /team
    assert sorted(c.name for c in app.commands if c.skill) == ["commit", "review", "test"]
    assert app.skill_catalog.names() == ["commit", "review", "test"]
    assert app.instruction_files == (cwd / "MYCODER.md",)


def write_skill(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_skill_warnings_become_notices(env):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    skills = cwd / ".mycoder" / "skills"
    write_skill(skills / "broken.md", "---\nname: broken\n")
    write_skill(skills / "help.md", "---\nname: help\ndescription: 冒名\n---\nx")
    write_skill(home / "skills" / "mine.md", "---\nname: mine\ndescription: 我的\n---\nx")
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    notices = app._notices
    assert any("broken.md" in n and n.startswith("⚠") for n in notices)
    assert any("与内置命令 /help 同名" in n for n in notices)
    assert app.commands.lookup("help").skill is False
    assert app.commands.lookup("mine").skill
    assert "help" in app.skill_catalog.names()  # still loadable by the model


def test_unknown_whitelist_tool_stops_startup(env, capsys):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    path = cwd / ".mycoder" / "skills" / "typo.md"
    write_skill(path, "---\nname: typo\ndescription: d\ntools: [read_flie]\n---\nx")
    assert cli.run([]) == 1
    err = capsys.readouterr().err
    assert "Skill 校验失败" in err and "typo" in err and "read_flie" in err
    assert str(path) in err and "read_file" in err
    assert mycoder.cli._last_apps == []  # the TUI never started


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
    def __init__(self, tools=()):
        self.tools = list(tools)

    async def start(self, cfg):
        from types import SimpleNamespace

        return SimpleNamespace(warnings=[], tools=self.tools, notices=lambda: [])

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


async def test_mcp_tools_count_as_known(tmp_path):
    from types import SimpleNamespace

    from mycoder.command import build_registry
    from mycoder.mcp import McpConfig
    from mycoder.skills import Catalog, SkillRoots

    write_skill(tmp_path / "p" / "web.md",
                "---\nname: web\ndescription: d\ntools: [mcp__web__fetch, load_skill]\n---\nx")
    catalog = Catalog(SkillRoots(tmp_path / "p", tmp_path / "u", tmp_path / "b"))
    catalog.load()
    made = []

    class App:
        def __init__(self, config, **kw):
            made.append(kw)

        async def run_async(self):
            pass

    commands = build_registry()
    tool = SimpleNamespace(name="mcp__web__fetch")
    assert await cli.run_app("CFG", McpConfig(), app_factory=App, manager=_NoMcp([tool]),
                             commands=commands, skills=catalog,
                             skill_warnings=["坏文件"]) == 0
    assert made[0]["skills"] is catalog and commands.lookup("web").skill
    assert made[0]["notices"] == ["⚠ 坏文件"]
    assert await cli.run_app("CFG", McpConfig(), app_factory=App, manager=_NoMcp(),
                             commands=build_registry(), skills=catalog) == 1


def test_logging_redacts(env):
    home, _, _ = env
    write_user(home, GOOD.format(name="user"))
    assert cli.run([]) == 0
    log_text = (home / "logs" / "mycoder.log").read_text(encoding="utf-8")
    assert "starting" in log_text
    assert "sk-test-1234567890" not in log_text


HOOKS = """\
hooks:
  - name: guard
    event: PreToolUse
    action: { type: shell, command: "exit 2" }
  - name: broken
    event: NoSuchEvent
    action: { type: prompt, text: x }
"""


def test_hooks_loaded_with_warnings_and_notice(env, capsys, monkeypatch):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    write_skill(cwd / ".mycoder" / "hooks.yaml", HOOKS)
    write_skill(home / "hooks.yaml", "hooks:\n  - name: mine\n    event: Stop\n"
                "    action: { type: prompt, text: y }\n")
    finished = []

    async def fake_finish(self, timeout=5.0):
        finished.append(self)

    monkeypatch.setattr(MyCoderApp, "finish_hooks", fake_finish)
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    assert [r.name for r in app.hooks.rules] == ["guard", "mine"]
    assert app.hook_sources() == [cwd / ".mycoder" / "hooks.yaml", home / "hooks.yaml"]
    err = capsys.readouterr().err
    assert "未知事件" in err and 'Hook "broken"' in err
    notices = app._notices
    assert any(n.startswith("⚠") and "未知事件" in n for n in notices)
    assert any("已启用 1 条项目级 Hook" in n and "它们会自动执行" in n for n in notices)
    assert finished == [app]  # SessionEnd and background hooks get their chance on exit


def test_user_hooks_only_no_project_notice(env):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    write_skill(home / "hooks.yaml", "hooks:\n  - name: mine\n    event: Stop\n"
                "    action: { type: prompt, text: y }\n")
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    assert [r.name for r in app.hook_rules()] == ["mine"]
    assert not any("项目级 Hook" in n for n in app._notices)


def test_no_hooks_files(env):
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    assert app.hook_rules() == [] and app.hook_sources() == []
