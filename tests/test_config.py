from pathlib import Path

import pytest

from mycoder.config import (
    EXAMPLE_CONFIG,
    AppConfig,
    ConfigError,
    ProviderConfig,
    load_config,
    mask_key,
)

PROTOCOLS = ["deepseek", "openai"]

VALID = """\
default: deepseek
providers:
  - name: deepseek
    protocol: deepseek
    model: deepseek-chat
    base_url: https://api.deepseek.com/
    api_key: sk-deepseek-1234567890
    thinking: true
  - name: openai
    protocol: openai
    model: gpt-5-mini
    base_url: https://api.openai.com/v1
    api_key: sk-openai-abcdefghij
"""


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(text, encoding="utf-8")
    return p


# ---- T3: data structures and masking ----

def test_mask_key():
    assert mask_key("sk-1234567890abcd") == "sk-****abcd"
    assert mask_key("short") == "****"
    assert mask_key("") == "****"


def test_provider_repr_hides_key():
    cfg = ProviderConfig("a", "openai", "m", "http://x", "sk-1234567890abcd")
    assert "sk-1234567890abcd" not in repr(cfg)
    assert "sk-****abcd" in repr(cfg)
    assert cfg.masked_key() == "sk-****abcd"


def test_app_config_helpers():
    a = ProviderConfig("a", "openai", "m", "http://x", "key-aaaaaaaa")
    b = ProviderConfig("b", "openai", "m", "http://x", "key-bbbbbbbb")
    app = AppConfig(default="a", providers={"a": a, "b": b})
    assert app.names() == ["a", "b"]
    assert app.get("b") is b
    assert app.get("zzz") is None
    assert app.secrets() == ["key-aaaaaaaa", "key-bbbbbbbb"]


# ---- T4: parsing and validation ----

def test_valid_config(tmp_path):
    app = load_config(write(tmp_path, VALID), PROTOCOLS)
    assert app.default == "deepseek"
    assert app.names() == ["deepseek", "openai"]
    ds = app.get("deepseek")
    assert ds.base_url == "https://api.deepseek.com"
    assert ds.thinking is True
    assert app.get("openai").thinking is False


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="配置文件不存在"):
        load_config(tmp_path / "nope.yaml", PROTOCOLS)


def test_yaml_syntax_error(tmp_path):
    with pytest.raises(ConfigError, match="YAML 格式错误"):
        load_config(write(tmp_path, "default: a\nproviders: [\n  - name"), PROTOCOLS)


def test_top_level_not_mapping(tmp_path):
    with pytest.raises(ConfigError, match="顶层"):
        load_config(write(tmp_path, "- a\n- b\n"), PROTOCOLS)


def test_providers_missing(tmp_path):
    with pytest.raises(ConfigError, match="providers"):
        load_config(write(tmp_path, "default: a\n"), PROTOCOLS)


def test_missing_model(tmp_path):
    text = VALID.replace("    model: gpt-5-mini\n", "")
    with pytest.raises(ConfigError, match="openai.*model"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_empty_api_key(tmp_path):
    text = VALID.replace("api_key: sk-openai-abcdefghij", 'api_key: ""')
    with pytest.raises(ConfigError, match="api_key"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_bad_protocol(tmp_path):
    text = VALID.replace("protocol: openai", "protocol: foo")
    with pytest.raises(ConfigError, match="'foo'.*deepseek, openai"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_bad_thinking(tmp_path):
    text = VALID.replace("thinking: true", "thinking: maybe")
    with pytest.raises(ConfigError, match="thinking"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_duplicate_name(tmp_path):
    text = VALID.replace("- name: openai", "- name: deepseek")
    with pytest.raises(ConfigError, match="重复.*deepseek"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_bad_default(tmp_path):
    text = VALID.replace("default: deepseek", "default: nope")
    with pytest.raises(ConfigError, match="'nope'.*deepseek, openai"):
        load_config(write(tmp_path, text), PROTOCOLS)


# ---- T5: env vars and example config ----

def test_env_var_expansion(tmp_path, monkeypatch):
    monkeypatch.setenv("MYCODER_TEST_KEY", "sk-from-env-12345")
    text = VALID.replace("sk-deepseek-1234567890", "${MYCODER_TEST_KEY}")
    app = load_config(write(tmp_path, text), PROTOCOLS)
    assert app.get("deepseek").api_key == "sk-from-env-12345"


def test_env_var_missing(tmp_path, monkeypatch):
    monkeypatch.delenv("MYCODER_TEST_KEY", raising=False)
    text = VALID.replace("sk-deepseek-1234567890", "${MYCODER_TEST_KEY}")
    with pytest.raises(ConfigError, match="MYCODER_TEST_KEY"):
        load_config(write(tmp_path, text), PROTOCOLS)


def test_missing_file_shows_example(tmp_path):
    with pytest.raises(ConfigError) as info:
        load_config(tmp_path / "nope.yaml", PROTOCOLS)
    assert "providers:" in str(info.value)
    assert "示例" in str(info.value)


def test_example_file_matches_constant():
    root = Path(__file__).resolve().parent.parent
    text = (root / "config.example.yaml").read_text(encoding="utf-8")
    assert text == EXAMPLE_CONFIG


def test_example_config_is_valid(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-aaaaaaaaaaaa")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-bbbbbbbbbbbb")
    app = load_config(write(tmp_path, EXAMPLE_CONFIG), PROTOCOLS)
    assert app.names() == ["deepseek", "openai"]
