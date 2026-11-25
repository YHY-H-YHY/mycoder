"""MCP tools in the full app and the CLI entry (ch07 T8 / T9)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import mcp.types as mt
import pytest
from mcp.server.mcpserver import MCPServer

from mycoder import cli
from mycoder.config import AppConfig
from mycoder.mcp import McpConfig, McpManager, ServerConfig
from mycoder.mcp.tool import adapt_tool
from mycoder.permission import Choice, Mode
from mycoder.providers.base import TextDelta
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import AssistantMessage, ModeNotice
from tests.conftest import calls_event, engine_for, provider_cfg
from tests.test_tui import SIZE, DummyClient, plain, scripted, submit, wait_for, wait_idle

ECHO = str(Path(__file__).resolve().parent / "fixtures" / "mcp_echo_server.py")
SECRET = "SECRET-ARG-7731"


class Stub:
    def __init__(self, reply="pong", exc=None):
        self.reply, self.exc = reply, exc
        self.calls: list[tuple[str, object]] = []

    async def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        if self.exc:
            raise self.exc
        return mt.CallToolResult(content=[mt.TextContent(type="text", text=self.reply)])


def mcp_tool(name="send", read_only=False, stub=None):
    annotations = mt.ToolAnnotations(read_only_hint=True) if read_only else None
    remote = mt.Tool(name=name, description=f"{name} tool", annotations=annotations,
                     input_schema={"type": "object", "properties": {"text": {"type": "string"}}})
    tool = adapt_tool("demo", remote, stub or Stub())
    assert tool is not None
    return tool


def app_with(root, tools=(), notices=()):
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient, cwd=root,
                      permissions=engine_for(root), extra_tools=tools, notices=notices)


def call(name, text=SECRET, call_id="m1"):
    return calls_event((call_id, name, f'{{"text": "{text}"}}'))


# ---- TUI ----

async def test_tools_offered_and_notices_shown(fake_protocol, tmp_path):
    tools = [mcp_tool("send"), mcp_tool("look", read_only=True)]
    app = app_with(tmp_path, tools, ["MCP：demo 已连接（2 个工具，协议 2026-07-28）", "⚠ 某告警"])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert [plain(n) for n in app.query(ModeNotice)] == [
            "MCP：demo 已连接（2 个工具，协议 2026-07-28）", "⚠ 某告警"]
        provider = scripted(app, [TextDelta("ok")])
        await submit(pilot, "hi")
        await wait_idle(pilot)
        names = provider.tool_names[0]
        assert names[:6] == ["read_file", "write_file", "edit_file", "bash", "glob", "grep"]
        assert names[6:] == ["mcp__demo__send", "mcp__demo__look"]


async def test_plan_mode_offers_only_read_only_mcp_tools(fake_protocol, tmp_path):
    app = app_with(tmp_path, [mcp_tool("send"), mcp_tool("look", read_only=True)])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("shift+tab")
        await pilot.press("shift+tab")
        assert app.mode is Mode.PLAN
        provider = scripted(app, [TextDelta("plan")])
        await submit(pilot, "做个计划")
        await wait_idle(pilot)
        assert "mcp__demo__look" in provider.tool_names[0]
        assert "mcp__demo__send" not in provider.tool_names[0]


async def test_non_read_only_asks_with_args_and_logs_no_args(fake_protocol, tmp_path, caplog):
    stub = Stub("sent!")
    app = app_with(tmp_path, [mcp_tool("send", stub=stub)])
    caplog.set_level(logging.DEBUG, logger="mycoder")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = scripted(app, [call("mcp__demo__send")], [TextDelta("完成")])
        await submit(pilot, "发一下")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.approvals) == 1)
        [prompt] = view.approvals
        assert "需要确认：mcp__demo__send" in prompt.plain
        assert f'{{"text":"{SECRET}"}}' in prompt.plain
        assert len(prompt.request.choices) == 4
        assert stub.calls == []
        await pilot.press("1")
        await wait_idle(pilot)
        assert prompt.resolved is Choice.ALLOW_ONCE
    assert stub.calls == [("send", {"text": SECRET})]
    tool_msgs = [m for m in provider.requests[1][1] if getattr(m, "role", "") == "tool"]
    assert any("sent!" in str(m.content) for m in tool_msgs)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "mcp__demo__send" in logged
    assert SECRET not in logged and "sent!" not in logged


async def test_read_only_runs_without_prompt(fake_protocol, tmp_path):
    stub = Stub("seen")
    app = app_with(tmp_path, [mcp_tool("look", read_only=True, stub=stub)])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [call("mcp__demo__look")], [TextDelta("看完了")])
        await submit(pilot, "看看")
        await wait_idle(pilot)
        assert all(not v.approvals for v in app.query(AssistantMessage))
    assert stub.calls == [("look", {"text": SECRET})]


async def test_tool_error_fed_back_turn_continues(fake_protocol, tmp_path):
    app = app_with(tmp_path, [mcp_tool("look", read_only=True,
                                       stub=Stub(exc=ConnectionError("pipe closed")))])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = scripted(app, [call("mcp__demo__look")], [TextDelta("工具出错了")])
        await submit(pilot, "看看")
        await wait_idle(pilot)
        view = app.query_one(AssistantMessage)
        assert "工具出错了" in view.buffer
    tool_msgs = [m for m in provider.requests[1][1] if getattr(m, "role", "") == "tool"]
    assert any("调用失败" in str(m.content) and "pipe closed" in str(m.content)
               for m in tool_msgs)


async def test_allow_always_writes_mcp_rule(fake_protocol, tmp_path):
    app = app_with(tmp_path, [mcp_tool("send")])
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        scripted(app, [call("mcp__demo__send")], [TextDelta("好")])
        await submit(pilot, "发")
        view = app.query_one(AssistantMessage)
        await wait_for(pilot, lambda: len(view.approvals) == 1)
        await pilot.press("3")
        await wait_idle(pilot)
    local = (tmp_path / ".mycoder" / "settings.local.yaml").read_text(encoding="utf-8")
    assert "mcp__demo__send" in local


# ---- CLI entry ----

class FakeApp:
    instances: list[FakeApp] = []

    def __init__(self, config, *, extra_tools=(), notices=(), **ch09):
        self.config, self.extra_tools, self.notices = config, list(extra_tools), list(notices)
        self.ch09 = ch09  # instructions / memory / persist_sessions
        self.fail = False
        FakeApp.instances.append(self)

    async def run_async(self):
        if FakeApp.raise_in_run:
            raise RuntimeError("tui crashed")


FakeApp.raise_in_run = False


class SpyManager(McpManager):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.closed = 0

    async def close(self):
        self.closed += 1
        await super().close()


def inproc_factory(cfg, stack):
    server = MCPServer("x")

    @server.tool(description="echo")
    def echo(text: str) -> str:
        return text

    return server


async def test_run_app_passes_tools_and_closes(capsys):
    FakeApp.instances.clear()
    FakeApp.raise_in_run = False
    manager = SpyManager("t", server_factory=inproc_factory)
    mcp_cfg = McpConfig(servers={"demo": ServerConfig("demo", "stdio", command="x")},
                        warnings=["配置告警"])
    assert await cli.run_app("CFG", mcp_cfg, app_factory=FakeApp, manager=manager) == 0
    [app] = FakeApp.instances
    assert [t.name for t in app.extra_tools] == ["mcp__demo__echo"]
    assert app.notices[0].startswith("MCP：demo 已连接（1 个工具")
    assert app.notices[-1] == "⚠ 配置告警"
    assert manager.closed == 1
    assert "⚠ 配置告警" in capsys.readouterr().err


async def test_run_app_closes_when_tui_raises():
    FakeApp.instances.clear()
    FakeApp.raise_in_run = True
    manager = SpyManager("t", server_factory=inproc_factory)
    mcp_cfg = McpConfig(servers={"demo": ServerConfig("demo", "stdio", command="x")})
    try:
        with pytest.raises(RuntimeError):
            await cli.run_app("CFG", mcp_cfg, app_factory=FakeApp, manager=manager)
    finally:
        FakeApp.raise_in_run = False
    assert manager.closed == 1


GOOD = """\
providers:
  - name: user
    protocol: deepseek
    api_key: fake-key-for-tests
    model: deepseek-chat
"""


def cli_env(home, tmp_path, monkeypatch):
    cwd = tmp_path / "work"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(GOOD, encoding="utf-8")
    seen: list[MyCoderApp] = []

    async def fake_run_async(self):
        seen.append(self)

    monkeypatch.setattr(MyCoderApp, "run_async", fake_run_async)
    return cwd, seen


def test_cli_without_mcp_config(home, tmp_path, monkeypatch, capsys):
    cwd, seen = cli_env(home, tmp_path, monkeypatch)
    assert cli.run([]) == 0
    err = capsys.readouterr().err
    assert "MCP" not in err and "正在连接" not in err
    assert seen[0]._extra_tools == () and seen[0]._notices == ()


def test_cli_with_real_stdio_server(home, tmp_path, monkeypatch, capsys):
    cwd, seen = cli_env(home, tmp_path, monkeypatch)
    (cwd / ".mycoder.yaml").write_text(
        "mcp_servers:\n"
        "  echo:\n"
        "    type: stdio\n"
        f"    command: {sys.executable!r}\n"
        f"    args: [{ECHO!r}]\n"
        "  broken:\n"
        "    type: stdio\n"
        "    command: no-such-command-mycoder\n", encoding="utf-8")
    assert cli.run([]) == 0
    err = capsys.readouterr().err
    assert "正在连接 2 个 MCP server…" in err
    assert "⚠ MCP server broken 连接失败：" in err
    [app] = seen
    names = [t.name for t in app._extra_tools]
    assert "mcp__echo__echo" in names and len(names) == 6
    assert any(n.startswith("MCP：echo 已连接（6 个工具，协议 2026-07-28）") for n in app._notices)
    assert (home / "logs" / "mcp" / "echo.log").is_file()
