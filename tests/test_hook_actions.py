"""ch12 F16-F23: the four actions, with real shell processes and a local HTTP server."""

import asyncio
import json
import logging
import time
from pathlib import Path

import pytest

from mycoder.hook import (
    SUBAGENT_PLACEHOLDER,
    Event,
    HookRule,
    HookState,
    HttpAction,
    PromptAction,
    ShellAction,
    SubagentAction,
    run_action,
)
from tests.hook_support import (
    HookServer,
    block,
    exit_code,
    save_stdin,
    sleep_then_touch,
)

PAYLOAD = {"event": "PreToolUse", "tool_name": "write_file", "session_id": "s",
           "tool_input": {"path": "src/a.py", "content": "中文内容"}, "cwd": "D:/p"}


def rule(action, event=Event.PRE_TOOL_USE, timeout=10.0, name="h"):
    return HookRule(name, event, action, Path("hooks.yaml"), timeout=timeout)


async def run(r, tmp_path, payload=PAYLOAD, state=None, blocking=None):
    blocking = r.event.blocking if blocking is None else blocking
    return await run_action(r, payload, state or HookState(), cwd=tmp_path, blocking=blocking)


# ---- shell ----

async def test_shell_receives_sorted_json(tmp_path):
    out = tmp_path / "stdin.json"
    result = await run(rule(ShellAction(save_stdin(out))), tmp_path)
    assert result.status == "ok"
    text = out.read_text(encoding="utf-8").strip()
    assert "\n" not in text and json.loads(text) == PAYLOAD
    assert text.index('"cwd"') < text.index('"event"') < text.index('"tool_input"')
    assert "中文内容" in text


async def test_shell_runs_in_project_root(tmp_path):
    result = await run(rule(ShellAction(save_stdin("relative.json"))), tmp_path)
    assert result.status == "ok" and (tmp_path / "relative.json").exists()


async def test_shell_block_on_blocking_event(tmp_path):
    result = await run(rule(ShellAction(block("blocked by hook"))), tmp_path)
    assert (result.status, result.reason) == ("blocked", "blocked by hook")


async def test_shell_block_code_on_other_event_fails(tmp_path):
    result = await run(rule(ShellAction(block("x")), Event.STOP), tmp_path)
    assert result.status == "failed" and "退出码 2" in result.reason


async def test_shell_block_without_reason(tmp_path):
    result = await run(rule(ShellAction(exit_code(2))), tmp_path)
    assert (result.status, result.reason) == ("blocked", "被 Hook 拦截")


async def test_shell_other_exit_fails(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="mycoder.hook"):
        result = await run(rule(ShellAction(exit_code(1)), name="fmt"), tmp_path)
    assert result.status == "failed" and "退出码 1" in result.reason
    assert "hook fmt PreToolUse shell" in caplog.text and "failed" in caplog.text
    assert "中文内容" not in caplog.text  # N3: no payload in the log


async def test_shell_timeout_kills(tmp_path):
    marker = tmp_path / "late.txt"
    t0 = time.monotonic()
    result = await run(rule(ShellAction(sleep_then_touch(3, marker)), timeout=0.5), tmp_path)
    assert result.status == "failed" and "超时" in result.reason
    assert time.monotonic() - t0 < 3
    await asyncio.sleep(3.5)
    assert not marker.exists()  # the process tree was killed


async def test_shell_cancel_kills(tmp_path):
    marker = tmp_path / "late.txt"
    task = asyncio.create_task(run(rule(ShellAction(sleep_then_touch(2, marker))), tmp_path))
    await asyncio.sleep(0.8)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(2.5)
    assert not marker.exists()


# ---- prompt / subagent ----

async def test_prompt_queues(tmp_path):
    state = HookState()
    result = await run(rule(PromptAction("用 zh-CN"), Event.USER_PROMPT_SUBMIT), tmp_path,
                       state=state)
    assert result.status == "ok" and state.prompts == ["用 zh-CN"]  # never blocks
    assert state.take_prompts() == ["用 zh-CN"] and state.prompts == []


async def test_subagent_placeholder(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="mycoder.hook"):
        result = await run(rule(SubagentAction("foo", "test"), name="sub"), tmp_path)
    assert result.status == "ok"
    assert SUBAGENT_PLACEHOLDER.format(name="sub") in caplog.text


async def test_crashing_action_is_a_failure(tmp_path, monkeypatch):
    import mycoder.hook.actions as actions

    async def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(actions, "run_shell", boom)
    result = await run(rule(ShellAction("x")), tmp_path)
    assert result.status == "failed" and "RuntimeError" in result.reason


# ---- http ----

async def test_http_default_json_post(tmp_path):
    with HookServer() as server:
        result = await run(rule(HttpAction(server.url + "/done"), Event.STOP), tmp_path)
    assert result.status == "ok"
    method, path, headers, body = server.requests[0]
    assert (method, path) == ("POST", "/done")
    assert headers["Content-Type"] == "application/json"
    assert '"event":"PreToolUse"' in body and json.loads(body) == PAYLOAD


async def test_http_template_and_headers(tmp_path):
    action = HttpAction("", "PUT", (("X-Token", "abc"),),
                        '{{"e": "{event}", "p": "{tool_input[path]}"}}')
    with HookServer() as server:
        action = HttpAction(server.url + "/t", "PUT", action.headers, action.body)
        result = await run(rule(action, Event.STOP), tmp_path)
    assert result.status == "ok"
    method, _, headers, body = server.requests[0]
    assert method == "PUT" and headers["X-Token"] == "abc"
    assert json.loads(body) == {"e": "PreToolUse", "p": "src/a.py"}


async def test_http_template_missing_field(tmp_path):
    with HookServer() as server:
        result = await run(rule(HttpAction(server.url, body="{nope}"), Event.STOP), tmp_path)
    assert result.status == "failed" and "模板" in result.reason and server.requests == []


@pytest.mark.parametrize(("path", "status"), [
    ("/block", "blocked"), ("/ok", "ok"), ("/text", "ok"), ("/500", "failed")])
async def test_http_block_decisions(tmp_path, path, status):
    with HookServer() as server:
        result = await run(rule(HttpAction(server.url + path)), tmp_path)
    assert result.status == status
    if status == "blocked":
        assert result.reason == "network policy"


async def test_http_block_ignored_on_other_events(tmp_path):
    with HookServer() as server:
        result = await run(rule(HttpAction(server.url + "/block"), Event.STOP), tmp_path)
    assert result.status == "ok"


async def test_http_unreachable_and_timeout(tmp_path):
    with HookServer() as server:
        url = server.url
        slow = await run(rule(HttpAction(url + "/slow"), timeout=0.3), tmp_path)
    assert slow.status == "failed" and "超时" in slow.reason
    down = await run(rule(HttpAction(url + "/x")), tmp_path)  # the server is gone
    assert down.status == "failed" and "请求失败" in down.reason
