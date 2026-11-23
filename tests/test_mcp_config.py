"""MCP configuration: layers, merge, ${VAR} expansion, validation (ch07 T2)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from mycoder.config import load_config
from mycoder.mcp import ServerConfig, load_mcp_config

EXAMPLE = Path(__file__).resolve().parent.parent / "docs" / "ch07" / "mcp-servers.example.yaml"


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "home"
    d.mkdir()
    return d


@pytest.fixture
def root(tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return d


def write(path: Path, data) -> None:
    text = data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True)
    path.write_text(text, encoding="utf-8")


def user(home, servers, **extra):
    write(home / "config.yaml", {"mcp_servers": servers, **extra})


def project(root, servers):
    write(root / ".mycoder.yaml", {"mcp_servers": servers})


def stdio(command="python", **kw):
    return {"type": "stdio", "command": command, **kw}


def test_no_files(home, root):
    cfg = load_mcp_config(root, home=home)
    assert cfg.servers == {} and cfg.warnings == []


def test_empty_or_missing_section(home, root):
    write(home / "config.yaml", {"providers": []})
    write(root / ".mycoder.yaml", "mcp_servers:\n")
    cfg = load_mcp_config(root, home=home)
    assert cfg.servers == {} and cfg.warnings == []


def test_user_only_and_project_only(home, root):
    user(home, {"u": stdio("u-cmd")})
    cfg = load_mcp_config(root, home=home)
    assert list(cfg.servers) == ["u"] and cfg.servers["u"].command == "u-cmd"

    (home / "config.yaml").unlink()
    project(root, {"p": {"type": "http", "url": "http://x/mcp"}})
    cfg = load_mcp_config(root, home=home)
    assert list(cfg.servers) == ["p"] and cfg.servers["p"].url == "http://x/mcp"


def test_project_replaces_user_server_whole(home, root, monkeypatch):
    monkeypatch.setenv("UTOK", "u")
    user(home, {"same": stdio("user-cmd", args=["-u"], env={"ONLY_USER": "${UTOK}"}),
                "keep": stdio("keep-cmd")})
    project(root, {"same": stdio("proj-cmd")})
    cfg = load_mcp_config(root, home=home)
    assert sorted(cfg.servers) == ["keep", "same"]
    same = cfg.servers["same"]
    assert same.command == "proj-cmd" and same.args == () and dict(same.env) == {}
    assert cfg.servers["keep"].command == "keep-cmd"


def test_providers_still_load_with_mcp_section(home):
    write(home / "config.yaml", {
        "providers": [{"name": "d", "protocol": "deepseek", "model": "deepseek-chat",
                       "api_key": "k-1234567890"}],
        "mcp_servers": {"x": stdio()},
    })
    app_cfg = load_config(home / "config.yaml", ["deepseek", "openai"])
    assert [p.name for p in app_cfg.providers] == ["d"]


@pytest.mark.parametrize("text", [
    "mcp_servers: [unclosed\n",
    "- a\n- b\n",
    "mcp_servers: just-a-string\n",
])
def test_bad_layer_is_skipped(home, root, text):
    write(home / "config.yaml", text)
    project(root, {"ok": stdio()})
    cfg = load_mcp_config(root, home=home)
    assert list(cfg.servers) == ["ok"]
    assert len(cfg.warnings) == 1 and "用户级" in cfg.warnings[0]


def test_expansion(home, root, monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "secret-value-123")
    monkeypatch.delenv("NOPE_VAR", raising=False)
    project(root, {
        "s": stdio("${MY_TOKEN}", args=["${MY_TOKEN}"],
                   env={"T": "${MY_TOKEN}", "U": "a-${NOPE_VAR}-b", "V": "${NOPE_VAR}"}),
        "h": {"type": "http", "url": "http://x/${MY_TOKEN}",
              "headers": {"Authorization": "Bearer ${MY_TOKEN}", "X": "${NOPE_VAR}"}},
    })
    cfg = load_mcp_config(root, home=home)
    s, h = cfg.servers["s"], cfg.servers["h"]
    assert dict(s.env) == {"T": "secret-value-123", "U": "a--b", "V": ""}
    assert s.command == "${MY_TOKEN}" and s.args == ("${MY_TOKEN}",)  # never expanded
    assert h.url == "http://x/${MY_TOKEN}"
    assert dict(h.headers) == {"Authorization": "Bearer secret-value-123", "X": ""}
    # one warning per (server, variable), naming the variable, never a value
    assert sorted(cfg.warnings) == sorted([
        "MCP server h 引用的环境变量 ${NOPE_VAR} 未定义，按空串处理",
        "MCP server s 引用的环境变量 ${NOPE_VAR} 未定义，按空串处理",
    ])
    assert "secret-value-123" not in " ".join(cfg.warnings)
    assert "secret-value-123" not in repr(s) + repr(h)


@pytest.mark.parametrize("bad, reason", [
    ({"command": "x"}, "type"),
    ({"type": "sse", "url": "http://x"}, "type"),
    ({"type": "stdio"}, "command"),
    ({"type": "stdio", "command": "  "}, "command"),
    ({"type": "http"}, "url"),
    ({"type": "stdio", "command": "x", "args": "a b"}, "args"),
    ({"type": "stdio", "command": "x", "args": [1]}, "args"),
    ({"type": "stdio", "command": "x", "env": {"A": 1}}, "env"),
    ({"type": "http", "url": "http://x", "headers": ["a"]}, "headers"),
    ("not-a-map", "映射"),
])
def test_invalid_server_skipped(home, root, bad, reason):
    project(root, {"bad": bad, "good": stdio()})
    cfg = load_mcp_config(root, home=home)
    assert list(cfg.servers) == ["good"]
    assert len(cfg.warnings) == 1
    assert cfg.warnings[0].startswith("跳过 MCP server bad：") and reason in cfg.warnings[0]


@pytest.mark.parametrize("name", ["a.b", "../x", "has space", "名字"])
def test_bad_server_name_skipped(home, root, name):
    project(root, {name: stdio(), "good": stdio()})
    cfg = load_mcp_config(root, home=home)
    assert list(cfg.servers) == ["good"]
    assert "名字只能包含" in cfg.warnings[0]


def test_repr_hides_values():
    s = ServerConfig("s", "stdio", command="c", env={"TOKEN": "zzz-secret"})
    h = ServerConfig("h", "http", url="http://x", headers={"Authorization": "Bearer zzz-secret"})
    assert "zzz-secret" not in repr(s) and "TOKEN" in repr(s)
    assert "zzz-secret" not in repr(h) and "Authorization" in repr(h)


def test_example_file_parses(home, root, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setenv("EXAMPLE_TOKEN", "y")
    shutil.copy(EXAMPLE, root / ".mycoder.yaml")
    cfg = load_mcp_config(root, home=home)
    assert sorted(cfg.servers) == ["example-http", "github", "local-echo"]
    assert cfg.warnings == []
