"""ch15 F34-F39: Coordinator mode's two locks, whitelist, prompt and lead tool filter."""

import pytest

from mycoder import coordinator
from mycoder.config import AppConfig


class Cfg:
    def __init__(self, on):
        self.coordinator_mode = on


@pytest.mark.parametrize("flag,env,expected", [
    (True, {"MYCODER_COORDINATOR_MODE": "1"}, True),
    (True, {"MYCODER_COORDINATOR_MODE": "TRUE"}, True),
    (True, {"MYCODER_COORDINATOR_MODE": " yes "}, True),
    (True, {"MYCODER_COORDINATOR_MODE": "0"}, False),
    (True, {"MYCODER_COORDINATOR_MODE": "on"}, False),
    (True, {}, False),
    (False, {"MYCODER_COORDINATOR_MODE": "1"}, False),
])
def test_two_locks(flag, env, expected):
    assert coordinator.is_enabled(Cfg(flag), env) is expected


def test_whitelist():
    names = coordinator.allowed_tools()
    for name in ("Agent", "TeamCreate", "TeamTaskUpdate", "SendMessage", "bash", "read_file"):
        assert name in names and coordinator.allowed(name)
    for name in ("write_file", "edit_file", "web_fetch"):
        assert not coordinator.allowed(name)
    assert coordinator.allowed("load_skill")


def test_prompt():
    text = coordinator.system_prompt_suffix()
    for word in ("Research", "Synthesis", "Implementation", "Verification", "git merge",
                 "立刻停手", "<team-update>"):
        assert word in text


def test_features_config(tmp_path):
    from mycoder.config import ConfigError, load_config

    def cfg(extra):
        path = tmp_path / "c.yaml"
        path.write_text("providers:\n  - name: ds\n    protocol: deepseek\n    model: m\n"
                        "    api_key: sk-1234567890\n" + extra, encoding="utf-8")
        return load_config(path, ["deepseek", "openai"])

    c = cfg("")
    assert isinstance(c, AppConfig) and c.coordinator_mode is False and c.fork_teammate is False
    c = cfg("features:\n  coordinator_mode: true\n  fork_teammate: true\n")
    assert c.coordinator_mode is True and c.fork_teammate is True
    with pytest.raises(ConfigError):
        cfg("features:\n  coordinator_mode: 'yes'\n")
    with pytest.raises(ConfigError):
        cfg("features: [1]\n")
