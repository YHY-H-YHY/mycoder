"""MCP connections: concurrent startup, failure isolation, clean shutdown (F4-F6, F9, F11).

Each server is owned by one asyncio task that enters the transport and the ``Client``,
lists the tools, then waits for ``stop`` and exits the contexts itself. The SDK uses anyio
task groups whose cancel scopes must be exited in the task that entered them, so the
contexts are never shared across tasks. Tool calls from the agent's tasks are fine: a
request only writes to the session's in-memory streams and awaits the response.

Logs carry server names, tool counts, protocol versions and exception type names only.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import mcp.types as mtypes
from mcp import Client, StdioServerParameters

from mycoder import paths
from mycoder.mcp.config import McpConfig, ServerConfig
from mycoder.mcp.tool import McpTool, adapt_tool
from mycoder.tools.text import one_line

log = logging.getLogger(__name__)

connect_timeout: float = 30.0  # module variables so tests can shorten them
close_timeout: float = 5.0
CANCEL_GRACE = 0.5

HttpClientFactory = Callable[[Mapping[str, str]], Any]
ServerFactory = Callable[[ServerConfig, AsyncExitStack], Any]


@dataclass(frozen=True)
class ServerStatus:
    name: str
    tool_count: int
    protocol_version: str


@dataclass
class McpStartup:
    tools: list[McpTool] = field(default_factory=list)
    connected: list[ServerStatus] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def notices(self) -> list[str]:
        lines = [f"MCP：{s.name} 已连接（{s.tool_count} 个工具，协议 {s.protocol_version}）"
                 for s in self.connected]
        return lines + [f"⚠ {w}" for w in self.warnings]


def _reason(e: BaseException) -> str:
    detail = one_line(str(e), 200)
    return f"{type(e).__name__}: {detail}" if detail else type(e).__name__


def _default_http_client(headers: Mapping[str, str]) -> Any:
    import httpx2

    return httpx2.AsyncClient(headers=dict(headers),
                              timeout=httpx2.Timeout(30.0, read=300.0))


class _ServerRunner:
    def __init__(self, cfg: ServerConfig, manager: McpManager) -> None:
        self.cfg = cfg
        self.manager = manager
        self.ready: asyncio.Future[tuple[Any, list[mtypes.Tool]]] = (
            asyncio.get_running_loop().create_future())
        self.stop = asyncio.Event()
        self.task = asyncio.create_task(self._run(), name=f"mcp-{cfg.name}")

    async def _run(self) -> None:
        try:
            async with AsyncExitStack() as stack:
                server = await self.manager._transport(self.cfg, stack)
                client = await stack.enter_async_context(Client(
                    server, mode="auto",
                    client_info=mtypes.Implementation(name="mycoder",
                                                      version=self.manager.version)))
                tools: list[mtypes.Tool] = []
                cursor: str | None = None
                while True:
                    listed = await client.list_tools(cursor=cursor)
                    tools.extend(listed.tools)
                    cursor = listed.next_cursor
                    if not cursor:
                        break
                self.ready.set_result((client, tools))
                await self.stop.wait()
        except asyncio.CancelledError:
            if not self.ready.done():
                self.ready.cancel()
            raise
        except BaseException as e:  # noqa: BLE001  (anyio may raise exception groups)
            if not self.ready.done():
                self.ready.set_exception(e)
            else:
                log.warning("mcp server %s disconnected: %s", self.cfg.name, type(e).__name__)


class McpManager:
    def __init__(self, version: str, *, http_client_factory: HttpClientFactory | None = None,
                 server_factory: ServerFactory | None = None,
                 stderr_dir: Path | None = None) -> None:
        self.version = version
        self._http_client_factory = http_client_factory or _default_http_client
        self._server_factory = server_factory
        self._stderr_dir = stderr_dir
        self._runners: list[_ServerRunner] = []

    async def _transport(self, cfg: ServerConfig, stack: AsyncExitStack) -> Any:
        if self._server_factory is not None:  # tests: in-process / fake servers
            server = self._server_factory(cfg, stack)
            if server is not None:
                return server
        if cfg.type == "stdio":
            from mcp.client.stdio import stdio_client

            log_dir = self._stderr_dir or paths.mcp_logs_dir()
            log_dir.mkdir(parents=True, exist_ok=True)
            errlog = stack.enter_context(
                open(log_dir / f"{cfg.name}.log", "a", encoding="utf-8"))  # noqa: SIM115
            params = StdioServerParameters(command=cfg.command, args=list(cfg.args),
                                           env={**os.environ, **cfg.env})
            return stdio_client(params, errlog=errlog)
        from mcp.client.streamable_http import streamable_http_client

        http_client = await stack.enter_async_context(self._http_client_factory(cfg.headers))
        return streamable_http_client(cfg.url, http_client=http_client)

    async def start(self, cfg: McpConfig) -> McpStartup:
        """Connect every server concurrently; returns when all attempts ended. Never raises."""
        startup = McpStartup()
        runners = [_ServerRunner(server, self) for server in cfg.servers.values()]
        self._runners.extend(runners)
        per_server = await asyncio.gather(*(self._await_ready(r, startup) for r in runners))

        seen: dict[str, str] = {}
        merged: list[McpTool] = []
        for tools in per_server:
            merged.extend(tools)
        for tool in sorted(merged, key=lambda t: t.name):
            if tool.name in seen:
                startup.warnings.append(
                    f"MCP 工具名 {tool.name} 重复（server {seen[tool.name]} 与 {tool.server}），"
                    f"只保留前者")
                continue
            seen[tool.name] = tool.server
            startup.tools.append(tool)
        startup.connected.sort(key=lambda s: s.name)
        return startup

    async def _await_ready(self, runner: _ServerRunner, startup: McpStartup) -> list[McpTool]:
        name = runner.cfg.name
        try:
            client, remote = await asyncio.wait_for(asyncio.shield(runner.ready),
                                                    connect_timeout)
        except asyncio.TimeoutError:
            runner.task.cancel()
            await asyncio.wait({runner.task}, timeout=close_timeout)
            startup.warnings.append(f"MCP server {name} 连接超时（{connect_timeout:g}s），已跳过")
            log.warning("mcp server %s connect timeout", name)
            return []
        except asyncio.CancelledError:
            if runner.ready.cancelled():
                startup.warnings.append(f"MCP server {name} 连接被取消，已跳过")
                return []
            raise
        except BaseException as e:  # noqa: BLE001
            await asyncio.wait({runner.task}, timeout=close_timeout)
            startup.warnings.append(f"MCP server {name} 连接失败：{_reason(e)}")
            log.warning("mcp server %s connect failed: %s", name, type(e).__name__)
            return []

        tools: list[McpTool] = []
        illegal: list[str] = []
        names: set[str] = set()
        for t in remote:
            adapted = adapt_tool(name, t, client)
            if adapted is None:
                illegal.append(t.name)
                continue
            if adapted.name in names:
                startup.warnings.append(
                    f"MCP server {name} 自报了重复的工具 {t.name}，只保留第一个")
                continue
            names.add(adapted.name)
            tools.append(adapted)
        if illegal:
            startup.warnings.append(
                f"MCP server {name} 的工具 {', '.join(illegal)} 名字含非法字符，已跳过")
        version = str(getattr(client, "protocol_version", "") or "?")
        startup.connected.append(ServerStatus(name, len(tools), version))
        log.info("mcp server %s connected: %d tools, protocol %s", name, len(tools), version)
        return tools

    async def close(self) -> None:
        """Stop every server; waits at most ``close_timeout`` overall. Never raises."""
        runners, self._runners = self._runners, []
        tasks = {r.task for r in runners if not r.task.done()}
        for r in runners:
            r.stop.set()
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=close_timeout)
        if pending:
            for task in pending:
                task.cancel()
            _, still = await asyncio.wait(pending, timeout=CANCEL_GRACE)
            log.warning("mcp close timeout, %d server(s) may leak", len(still) or len(pending))
