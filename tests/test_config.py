from pathlib import Path

import pytest

from mycoder.config import (
    EXAMPLE_CONFIG,
    AppConfig,
    ConfigError,
    ProviderConfig,
    load_config,
    mask_key,
    missing_config_message,
)

PROTOCOLS = ["deepseek", "openai"]

VALID = """\
providers:
  - name: deepseek
    protocol: deepseek
    api_key: sk-deepseek-1234567890
    model: deepseek-chat
    thinking: true
  - name: compat
    protocol: openai
    base_url: https://api.example.com/v1/
    api_key: sk-compat-abcdefghij
    model: some-model
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def expect_error(tmp_path, text, pattern):
    with pytest.raises(ConfigError, match=pattern):
        load_config(write(tmp_path, text), PROTOCOLS)


# ---- data structures ----

def test_mask_key():
    assert mask_key("sk-1234567890abcd") == "sk-****abcd"
    assert mask_key("short") == "****"


def test_provider_repr_hides_key():
    cfg = ProviderConfig("a", "openai", "m", "sk-1234567890abcd")
    assert "sk-1234567890abcd" not in repr(cfg)
    assert "sk-****abcd" in repr(cfg)
    assert cfg.base_url is None
    assert cfg.thinking is False


def test_app_config_secrets():
    app = AppConfig([ProviderConfig("a", "openai", "m", "key-aaaaaaaa"),
                     ProviderConfig("b", "openai", "m", "key-bbbbbbbb")])
    assert app.secrets() == ["key-aaaaaaaa", "key-bbbbbbbb"]


# ---- R3: parsing and validation ----

def test_valid_config(tmp_path):
    app = load_config(write(tmp_path, VALID), PROTOCOLS)
    assert [p.name for p in app.providers] == ["deepseek", "compat"]
    ds, compat = app.providers
    assert ds.base_url is None
    assert ds.thinking is True
    assert compat.base_url == "https://api.example.com/v1"
    assert compat.thinking is False


def test_env_style_key_kept_verbatim(tmp_path):
    app = load_config(write(tmp_path, VALID.replace("sk-deepseek-1234567890", "${X}")),
                      PROTOCOLS)
    assert app.providers[0].api_key == "${X}"


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="不存在"):
        load_config(tmp_path / "nope.yaml", PROTOCOLS)


def test_yaml_error(tmp_path):
    expect_error(tmp_path, "providers: [\n  - name", "YAML 格式错误")


def test_top_level_not_mapping(tmp_path):
    expect_error(tmp_path, "- a\n- b\n", "顶层")


def test_providers_missing(tmp_path):
    expect_error(tmp_path, "foo: 1\n", "providers")


def test_providers_empty(tmp_path):
    expect_error(tmp_path, "providers: []\n", "providers")


def test_missing_api_key(tmp_path):
    expect_error(tmp_path, VALID.replace("    api_key: sk-compat-abcdefghij\n", ""),
                 "compat.*api_key")


def test_missing_model(tmp_path):
    expect_error(tmp_path, VALID.replace("    model: deepseek-chat\n", ""), "deepseek.*model")


def test_bad_protocol(tmp_path):
    expect_error(tmp_path, VALID.replace("protocol: openai", "protocol: anthropic"),
                 "'anthropic'.*deepseek, openai")


def test_empty_base_url(tmp_path):
    expect_error(tmp_path, VALID.replace("https://api.example.com/v1/", '""'), "base_url")


def test_bad_thinking(tmp_path):
    expect_error(tmp_path, VALID.replace("thinking: true", "thinking: maybe"), "thinking")


def test_duplicate_name(tmp_path):
    expect_error(tmp_path, VALID.replace("name: compat", "name: deepseek"), "重复.*deepseek")


def test_entry_not_mapping(tmp_path):
    expect_error(tmp_path, "providers:\n  - just-a-string\n", "第 1 个")


# ---- ch08 F2: context_window ----

def test_context_window_defaults(tmp_path):
    app = load_config(write(tmp_path, VALID), PROTOCOLS)
    assert [p.context_window for p in app.providers] == [None, None]
    assert [p.window for p in app.providers] == [128000, 128000]


def test_context_window_configured(tmp_path):
    text = VALID.replace("thinking: true", "thinking: true\n    context_window: 64000")
    app = load_config(write(tmp_path, text), PROTOCOLS)
    assert app.providers[0].window == 64000
    assert app.providers[1].window == 128000
    assert "context_window=64000" in repr(app.providers[0])


def test_context_window_null_means_default(tmp_path):
    text = VALID.replace("thinking: true", "thinking: true\n    context_window: null")
    assert load_config(write(tmp_path, text), PROTOCOLS).providers[0].window == 128000


@pytest.mark.parametrize("value", ["0", "-1", "39999", '"abc"', "true", "1.5", '"64000"'])
def test_context_window_invalid(tmp_path, value):
    text = VALID.replace("thinking: true", f"thinking: true\n    context_window: {value}")
    expect_error(tmp_path, text, "deepseek.*context_window")


def test_context_window_minimum_accepted(tmp_path):
    text = VALID.replace("thinking: true", "thinking: true\n    context_window: 40000")
    assert load_config(write(tmp_path, text), PROTOCOLS).providers[0].window == 40000


# ---- R4: missing-config message and example ----

def test_missing_config_message(home, tmp_path):
    msg = missing_config_message(tmp_path)
    assert str(tmp_path / "mycoder.yaml") in msg
    assert str(home / "config.yaml") in msg
    assert "providers:" in msg


def test_example_file_matches_constant():
    root = Path(__file__).resolve().parent.parent
    assert (root / "config.example.yaml").read_text(encoding="utf-8") == EXAMPLE_CONFIG


def test_example_config_is_valid(tmp_path):
    app = load_config(write(tmp_path, EXAMPLE_CONFIG), PROTOCOLS)
    assert [p.protocol for p in app.providers] == ["deepseek", "openai"]
