"""The four hook actions (ch12 F16-F23). A failure is an Outcome, never an exception
(except cancellation, which always propagates so a cancelled turn never waits, F30)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from mycoder.hook.model import (
    DEFAULT_REASON,
    REASON_MAX,
    HookRule,
    HookState,
    HttpAction,
    Payload,
    PromptAction,
    ShellAction,
    SubagentAction,
    payload_json,
)
from mycoder.tools.bash import IS_WINDOWS, kill_tree

log = logging.getLogger("mycoder.hook")

LOG_REASON_MAX = 200
SUBAGENT_PLACEHOLDER = "[hook subagent] not yet implemented, skipped: {name}"
BLOCK_EXIT_CODE = 2
# UTF-8 both ways, so a Chinese payload on stdin and Chinese output both survive (N6).
PS_PREFIX = (
    "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
    "[Console]::InputEncoding=[Text.UTF8Encoding]::new($false);"
    "$OutputEncoding=[Console]::OutputEncoding;"
)

Status = Literal["ok", "blocked", "failed"]


@dataclass(frozen=True)
class Outcome:
    status: Status
    reason: str = ""


OK = Outcome("ok")


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "…"


def _reason(text: str) -> str:
    text = text.strip()
    if not text:
        return DEFAULT_REASON
    return text if len(text) <= REASON_MAX else text[:REASON_MAX] + "…"


async def run_action(rule: HookRule, payload: Payload, state: HookState, *, cwd: Path,
                     blocking: bool) -> Outcome:
    """Run one rule's action and log the result (N3). Never raises, except on cancel."""
    t0 = time.monotonic()
    try:
        outcome = await _run(rule, payload, state, cwd=cwd, blocking=blocking)
    except asyncio.CancelledError:
        log.info("hook %s %s %s cancelled", rule.name, rule.event.value, rule.action.type)
        raise
    except Exception as e:  # a bug in an action must never reach the agent (N1)
        log.exception("hook %s crashed", rule.name)
        outcome = Outcome("failed", f"{type(e).__name__}: {e}")
    elapsed = time.monotonic() - t0
    if outcome.status == "failed":
        log.warning("hook %s %s %s %.2fs failed: %s", rule.name, rule.event.value,
                    rule.action.type, elapsed, _short(outcome.reason, LOG_REASON_MAX))
    else:
        log.info("hook %s %s %s %.2fs %s", rule.name, rule.event.value, rule.action.type,
                 elapsed, outcome.status)
    return outcome


async def _run(rule: HookRule, payload: Payload, state: HookState, *, cwd: Path,
               blocking: bool) -> Outcome:
    action = rule.action
    if isinstance(action, PromptAction):
        state.prompts.append(action.text)  # never blocks (F19)
        return OK
    if isinstance(action, SubagentAction):
        log.info(SUBAGENT_PLACEHOLDER.format(name=rule.name))
        return OK
    if isinstance(action, ShellAction):
        return await run_shell(action.command, payload_json(payload).encode("utf-8"), cwd,
                               rule.timeout, blocking)
    if isinstance(action, HttpAction):
        return await run_http(action, payload, rule.timeout, blocking)
    return Outcome("failed", f"未知动作类型 {type(action).__name__}")


# ---- shell ----

async def _spawn(command: str, cwd: Path) -> asyncio.subprocess.Process:
    common: dict[str, Any] = {
        "stdin": asyncio.subprocess.PIPE,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "cwd": str(cwd),
    }
    if IS_WINDOWS:
        return await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-NonInteractive", "-Command", PS_PREFIX + command,
            **common)
    return await asyncio.create_subprocess_exec("/bin/sh", "-c", command,
                                                start_new_session=True, **common)


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace").replace("\r\n", "\n")


async def run_shell(command: str, stdin: bytes, cwd: Path, timeout: float,
                    blocking: bool) -> Outcome:
    """F17/F18: exit 0 ok; exit 2 blocks (blocking events only); anything else fails."""
    try:
        proc = await _spawn(command, cwd)
    except OSError as e:
        return Outcome("failed", f"无法启动 shell：{e}")
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        kill_tree(proc)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), 5)
        return Outcome("failed", f"超时（{timeout:g}s），已终止")
    except asyncio.CancelledError:
        kill_tree(proc)
        raise
    code = proc.returncode
    out, err = _decode(out_b), _decode(err_b)
    if code == 0:
        return OK
    if code == BLOCK_EXIT_CODE and blocking:
        return Outcome("blocked", _reason(err if err.strip() else out))
    return Outcome("failed", f"退出码 {code}：{err.strip() or out.strip()}")


# ---- http ----

def render_body(template: str, payload: Payload) -> str:
    return template.format_map(payload)


LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_loopback(url: str) -> bool:
    try:
        host = httpx.URL(url).host
    except Exception:
        return False
    return host in LOOPBACK_HOSTS or host.startswith("127.")


async def run_http(action: HttpAction, payload: Payload, timeout: float,
                   blocking: bool) -> Outcome:
    """F20/F21: 2xx + {"decision": "block"} blocks; other 2xx pass; the rest fails."""
    headers = dict(action.headers)
    if action.body is None:
        content = payload_json(payload)
        if not any(k.lower() == "content-type" for k in headers):
            headers["Content-Type"] = "application/json"
    else:
        try:
            content = render_body(action.body, payload)
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as e:
            return Outcome("failed", f"body 模板渲染失败：{type(e).__name__} {e}")
    try:
        # A local endpoint never goes through a system proxy (it would answer 502).
        async with httpx.AsyncClient(timeout=timeout,
                                     trust_env=not _is_loopback(action.url)) as client:
            resp = await client.request(action.method, action.url,
                                        content=content.encode("utf-8"), headers=headers)
    except httpx.TimeoutException:
        return Outcome("failed", f"超时（{timeout:g}s）")
    except httpx.HTTPError as e:
        return Outcome("failed", f"请求失败：{type(e).__name__}")
    if not 200 <= resp.status_code < 300:
        return Outcome("failed", f"HTTP {resp.status_code}")
    if not blocking:
        return OK
    try:
        data = json.loads(resp.text) if resp.text.strip() else None
    except ValueError:
        return OK  # a 2xx that is not JSON simply does not block
    if isinstance(data, dict) and data.get("decision") == "block":
        reason = data.get("reason")
        return Outcome("blocked", _reason(reason if isinstance(reason, str) else ""))
    return OK
