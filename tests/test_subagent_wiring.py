"""ch13 F6/F32: config flag and cli loading of Agent roles."""

import pytest

from mycoder import cli
from mycoder.config import ConfigError, load_config
from tests.test_cli import GOOD, env, write_user  # noqa: F401  (env is a fixture)


def write_config(tmp_path, extra):
    path = tmp_path / "c.yaml"
    path.write_text(GOOD.format(name="a") + extra, encoding="utf-8")
    return path


@pytest.mark.parametrize(("extra", "expected"), [
    ("", True), ("enable_subagent_background: false\n", False),
    ("enable_subagent_background: true\n", True), ("enable_subagent_background:\n", True),
])
def test_config_flag(tmp_path, extra, expected):
    assert load_config(write_config(tmp_path, extra), ["deepseek"]).subagent_background \
        is expected


def test_config_flag_invalid(tmp_path):
    with pytest.raises(ConfigError, match="enable_subagent_background"):
        load_config(write_config(tmp_path, "enable_subagent_background: sometimes\n"),
                    ["deepseek"])


def test_cli_loads_agents_and_warns(env, capsys):  # noqa: F811
    import mycoder.cli

    home, cwd, _ = env
    write_user(home, GOOD.format(name="user"))
    agents = cwd / ".mycoder" / "agents"
    agents.mkdir(parents=True)
    (agents / "broken.md").write_text("---\nname: broken\n", encoding="utf-8")
    (agents / "mine.md").write_text("---\nname: mine\ndescription: 我的\n---\nMINE",
                                    encoding="utf-8")
    assert cli.run([]) == 0
    [app] = mycoder.cli._last_apps
    assert app.agent_catalog.resolve("mine").system_prompt == "MINE"
    assert app.agent_catalog.resolve("Explore") is not None
    assert any(n.startswith("⚠ 跳过 Agent 定义文件") and "broken.md" in n
               for n in app._notices)
    assert "broken.md" in capsys.readouterr().err


async def test_skill_whitelist_may_name_subagent_tools(tmp_path):
    from mycoder.mcp import McpConfig
    from mycoder.skills import Catalog, SkillRoots
    from mycoder.subagent import AgentCatalog, AgentRoots
    from tests.test_cli import _NoMcp, write_skill

    write_skill(tmp_path / "p" / "boss.md",
                "---\nname: boss\ndescription: d\ntools: [Agent, TaskList]\n---\nx")
    skills = Catalog(SkillRoots(tmp_path / "p", tmp_path / "u", tmp_path / "b"))
    skills.load()
    agents = AgentCatalog(AgentRoots(tmp_path / "ap", tmp_path / "au"))
    agents.load()
    made = []

    class App:
        def __init__(self, config, **kw):
            made.append(kw)

        async def run_async(self):
            pass

    assert await cli.run_app("CFG", McpConfig(), app_factory=App, manager=_NoMcp(),
                             skills=skills, agents=agents, agent_warnings=["坏角色"]) == 0
    assert made[0]["agents"] is agents and "⚠ 坏角色" in made[0]["notices"]
    assert await cli.run_app("CFG", McpConfig(), app_factory=App, manager=_NoMcp(),
                             skills=skills) == 1  # without sub-agents the names are unknown
