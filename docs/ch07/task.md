# mycoder ch07：MCP 客户端 Tasks

> 命令都在项目根目录（`D:\AI_learning\05_项目\mycoder`）的 cmd 下执行，`py` 指 `.venv\Scripts\python.exe`。
> 每组任务完成后提交一次，提交信息以 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` 结尾。
> 全程不得改动 `src/mycoder/providers` 和 `src/mycoder/tools`：`git diff 86042aa -- src/mycoder/providers src/mycoder/tools` 必须为空。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 改 | `pyproject.toml`、`uv.lock` | 依赖加 `mcp>=2.3,<3`、`httpx2>=2.10`；版本 0.7.0 |
| 改 | `src/mycoder/__init__.py` | `__version__ = "0.7.0"` |
| 改 | `src/mycoder/paths.py` | `project_mcp_config_path`、`mcp_logs_dir` |
| 新建 | `src/mycoder/mcp/__init__.py` | 对外导出 |
| 新建 | `src/mycoder/mcp/config.py` | 两层加载、合并、展开、校验 |
| 新建 | `src/mycoder/mcp/tool.py` | `CallerSession`、`McpTool`、`adapt_tool` |
| 新建 | `src/mycoder/mcp/manager.py` | `_ServerRunner`、`McpManager`、`ServerStatus`、`McpStartup` |
| 改 | `src/mycoder/permission/rules.py` | MCP 规则名、`Target("name")` |
| 改 | `src/mycoder/permission/engine.py` | `_rule_name`、`_target`、`rules_for`、`remember` |
| 改 | `src/mycoder/agent/loop.py` | `_detail` 显示参数 JSON |
| 改 | `src/mycoder/tui/app.py` | `extra_tools` / `notices` |
| 改 | `src/mycoder/cli.py` | `asyncio.run(_run_app)`，连接、运行、关闭 |
| 新建 | `tests/fixtures/mcp_echo_server.py` | 新协议 stdio 测试 server |
| 新建 | `tests/fixtures/mcp_legacy_server.py` | 只认 `initialize` 的旧协议 stdio 测试 server |
| 新建 | `tests/test_mcp_config.py`、`test_mcp_tool.py`、`test_mcp_manager.py`、`test_mcp_http.py`、`test_mcp_permission.py`、`test_mcp_integration.py` | 测试 |
| 新建 | `docs/ch07/mcp-servers.example.yaml` | 配置示例 |
| 改 | `README.md` | MCP 一节、版本号 |

---

## T1：依赖与版本

**文件**：`pyproject.toml`、`uv.lock`、`src/mycoder/__init__.py`
**依赖**：无
**步骤**：
1. 在 `[project].dependencies` 末尾加上 `"mcp>=2.3,<3"` 和 `"httpx2>=2.10"`。
2. 把 `version` 和 `__version__` 都改为 `0.7.0`。
3. 在 cmd 下执行 `uv sync --extra dev`。PowerShell 会把 uv 的 stderr 当成错误，所以用 cmd。
4. 运行试导入：
   `py -c "import httpx2, mcp.types as t; from mcp import Client, StdioServerParameters; from mcp.client.stdio import stdio_client; from mcp.client.streamable_http import streamable_http_client; from mcp.server.mcpserver import MCPServer; print('ok')"`

**验证**：试导入输出 `ok`；`py -m pytest -q` 仍是 520 passed、1 skipped；`py -m mycoder --version` 输出 `mycoder 0.7.0`（`test_cli` 若断言了版本号，同步更新）。

## T2：配置加载（config.py）

**文件**：`src/mycoder/paths.py`、`src/mycoder/mcp/__init__.py`、`src/mycoder/mcp/config.py`、`tests/test_mcp_config.py`
**依赖**：T1
**步骤**：
1. `paths.py` 新增：
   - `project_mcp_config_path(root)`：返回 `root / ".mycoder.yaml"`；
   - `mcp_logs_dir()`：返回 `logs_dir() / "mcp"`。
2. `config.py` 定义 `ServerConfig`（frozen dataclass，字段见 plan）和 `McpConfig`：
   - `ServerConfig.__repr__` 只列 env / headers 的键名，不打印值；
   - `McpConfig` 含 `servers: dict` 和 `warnings: list[str]`。
3. 实现 `_load_layer(path, label, warnings)`：
   - 文件不存在时返回 `{}`；
   - 读取失败（`OSError` / `UnicodeDecodeError`）、`yaml.YAMLError`、顶层不是映射时，告警“{label}MCP 配置……已忽略：{path}”并返回 `{}`；
   - `mcp_servers` 缺失或为 `None` 时返回 `{}`，不是映射时告警并返回 `{}`。
4. 实现 `_expand(value, server, warned, warnings)`：
   - 正则 `\$\{([A-Za-z_][A-Za-z0-9_]*)\}`，值取 `os.environ.get(var, "")`；
   - 变量未定义且 `(server, var)` 不在 `warned` 中时，告警“MCP server {server} 引用的环境变量 ${var} 未定义，按空串处理”，并把 `(server, var)` 加入 `warned`。
5. 实现 `_validate(name, raw, warnings) -> ServerConfig | None`，按 plan 的顺序检查：server 名格式 → 映射 → `type` → stdio 字段或 http 字段 → 展开 env / headers。违规时告警“跳过 MCP server {name}：{原因}”，原因中不含任何值。
6. 实现 `load_mcp_config(root, *, home=None)`：
   - 用户层取 `(home or paths.mycoder_home()) / "config.yaml"`，标签“用户级”；项目层取 `project_mcp_config_path(root)`，标签“项目级”；
   - 按 server 名合并，同名时项目级整体覆盖；
   - 逐个校验，结果按名字排序；
   - 最外层 `try/except Exception` 兜底，出错时返回带告警的空配置，永不抛出。
7. `__init__.py` 导出 `McpConfig`、`ServerConfig`、`load_mcp_config`。
8. 在 `tests/test_mcp_config.py` 中，用 `tmp_path` 分别作 `home` 和 `root`、`monkeypatch.setenv` / `delenv` 控制环境变量，写以下用例：
   - 两个文件都缺失 → 没有 server，也没有告警；
   - 只有用户级 / 只有项目级 / 两层都有：同名 server 的字段全部来自项目级（用户级独有的 `env` 键不残留）；
   - 用户级文件同时含 `providers` 和 `mcp_servers` → `mycoder.config.load_config` 照常解析 providers；
   - YAML 非法、顶层是列表、`mcp_servers` 是字符串 → 跳过该层并告警，另一层照常加载；
   - `${VAR}` 已定义 → 展开；未定义 → 空串，且只告警一次（同一变量在 env 和 headers 中各出现一次也只告警一次）；
   - 告警中不出现已定义变量的值；
   - `command: ${X}`、`args: ["${X}"]` 保留字面量；
   - 缺 `type`、`type: sse`、stdio 缺 `command`、http 缺 `url`、`args` 不是列表、`env` 值不是字符串、server 名为 `a.b` / `../x` → 各自被跳过，并且同文件里的合法 server 仍在；
   - `repr(ServerConfig)` 不含 env / headers 的值。

**验证**：`py -m pytest -q tests\test_mcp_config.py` 全部通过；`py -m ruff check .` 无告警。

## T3：工具适配（tool.py）

**文件**：`src/mycoder/mcp/tool.py`、`tests/test_mcp_tool.py`
**依赖**：T1
**步骤**：
1. 定义模块变量 `call_timeout: float = 30.0`、集合 `_warned_non_text: set[str]`、正则 `_VALID_NAME = re.compile(r"[A-Za-z0-9_-]+")`。
2. 定义 `CallerSession`（Protocol）。
3. 实现 `McpTool(Tool)`，`__init__` 设置以下实例属性：
   - `name` 和 `display_name` 都是 `mcp__{server}__{remote}`；
   - `description`、`parameters`、`read_only`；
   - `key_param = ""`；
   - `timeout = call_timeout`（构造时读取）；
   - `server`、`remote_name`、`caller`。
4. 实现 `run(args, ctx)`：
   - 调用：`await asyncio.wait_for(self.caller.call_tool(self.remote_name, args or None), call_timeout)`；
   - 异常处理：
     - `asyncio.TimeoutError` → `ToolResult.error("MCP 工具 X 调用超时（30s）")`；
     - `CancelledError` → 原样上抛；
     - 其它 `Exception` → `ToolResult.error("MCP 工具 X 调用失败：{type(e).__name__}: {一行消息}")`；
   - 结果拼接：
     - 收集 `mcp.types.TextContent` 的 `text`；
     - 遇到非文本块时，全名不在 `_warned_non_text` 中则记 `log.warning("tool %s returned non-text content (dropped)", name)` 并加入集合；
     - 内容用 `"\n".join(texts)`，再用 `mycoder.tools.limits` 中现有的输出上限截断（先查看该文件，复用其中的常量和函数，不新增上限）；
   - summary：错误时取内容首行（为空则“远端返回错误”），否则为“返回 N 行”；
   - 返回 `ToolResult(content, is_error=bool(result.is_error), summary=…)`。
5. 实现 `adapt_tool(server, t, caller)`：
   - 全名不满足 `fullmatch` 时返回 `None`；
   - 描述为空时用兜底文案；
   - `input_schema` 不是非空 dict 时用 `{"type": "object", "properties": {}}` 兜底，否则浅拷贝；
   - `read_only = t.annotations is not None and t.annotations.read_only_hint is True`。
6. `__init__.py` 追加导出 `McpTool`。
7. 在 `tests/test_mcp_tool.py` 中，用 `mcp.types.Tool(...)`、`CallToolResult(...)`、`TextContent(type="text", text=...)`、`ImageContent(...)` 构造输入，写以下用例：
   - 命名：合法名 → 全名正确；server 或工具名含 `.`、`@`、空格 → 返回 `None`；
   - 描述：为空时兜底文案含 server 名和工具名；
   - schema：透传后与原对象相等但不是同一个对象；为空时得到兜底值；
   - 只读：`annotations=None` → `False`；`read_only_hint=True` → `True`；`False` / `None` → `False`；
   - 执行：
     - 多个文本块按顺序以换行拼接；
     - `is_error=True` → `is_error`，内容是远端文本；
     - stub 抛 `RuntimeError("boom")` → `is_error`，内容含“调用失败”和 `boom`；
     - stub 永远阻塞，同时 monkeypatch `call_timeout=0.2` → 约 0.2s 内返回，`is_error`，内容含“超时”；
     - 混合块只保留文本；同一工具调用两次只告警一次（用 caplog 计数，测试前清空 `_warned_non_text`）；
     - `args={}` 时 stub 收到 `None`；
     - `key_arg({...})` 为 `""`。

**验证**：`py -m pytest -q tests\test_mcp_tool.py` 全部通过；ruff 无告警。

**提交**：T1–T3 完成后提交 `ch07: mcp config loading and tool adapter`。

## T4：测试用 stdio server

**文件**：`tests/fixtures/mcp_echo_server.py`、`tests/fixtures/mcp_legacy_server.py`
**依赖**：T1
**步骤**：
1. `mcp_echo_server.py`：用 SDK 的 `MCPServer("echo")` 写，新协议，启动时先往 stderr 打一行 `echo-server started`，然后以 stdio 方式运行。提供以下工具：
   - `echo(text: str) -> str`：只读，`read_only_hint=True`，原样返回；
   - `add(a: int, b: int) -> str`：不设注解；
   - `env_has(name: str) -> str`：返回 `"yes"` / `"no"`，只报告变量是否存在，不返回值；
   - `fail() -> ...`：返回远端错误（`is_error=True`，文本 `"fail-text"`）；
   - `slow(seconds: float) -> str`：先 sleep，再返回 `"done"`；
   - `pid() -> str`：只读，返回自身进程号，供测试检查退出后子进程是否残留。
2. `mcp_legacy_server.py`：只用标准库，逐行读 stdin 上的 JSON-RPC，往 stdout 写响应：
   - `server/discover` → `{"error": {"code": -32601, "message": "Method not found"}}`；
   - `initialize` → `protocolVersion: "2025-06-18"`、`capabilities: {"tools": {}}`、`serverInfo`；
   - `notifications/initialized` → 不回应；
   - `tools/list` → 一个工具 `legacy_echo`，schema 为 `{"type":"object","properties":{"text":{"type":"string"}},"required":["text"]}`；
   - `tools/call` → `content: [{"type":"text","text": text}]`；
   - 其它带 id 的请求 → -32601；
   - stdin 关闭时退出。
3. 两个文件顶部都注明“测试夹具，不属于 mycoder”。

**验证**：
- `py tests\fixtures\mcp_legacy_server.py`：手动喂 discover、initialize、tools/list 三行 JSON，看到预期响应；
- `py -c "...Client(stdio_client(StdioServerParameters(command=sys.executable, args=['tests/fixtures/mcp_echo_server.py'])))..."` 能列出 6 个工具，`protocol_version == "2026-07-28"`。

## T5：连接管理器（manager.py）

**文件**：`src/mycoder/mcp/manager.py`、`src/mycoder/mcp/__init__.py`、`tests/test_mcp_manager.py`
**依赖**：T2、T3、T4
**步骤**：
1. 定义模块变量 `connect_timeout = 30.0`、`close_timeout = 5.0`；定义 dataclass `ServerStatus` 和 `McpStartup`。
2. `McpStartup.notices()` 生成提示行：
   - 每个已连接的 server：“MCP：{name} 已连接（{n} 个工具，协议 {ver}）”；
   - 每条告警：“⚠ {w}”。
3. 实现 `_ServerRunner(cfg, manager)`：
   - 字段 `ready`（Future）、`stop`（Event）、`task`；
   - `_run` 的写法见 plan：在 `AsyncExitStack` 内进入传输和 `Client(mode="auto", client_info=Implementation(name="mycoder", version=...))`；
   - 分页取全部工具（`cursor = listed.next_cursor`，直到为空）；
   - 取完后 `ready.set_result((client, tools))`，然后 `await stop.wait()`；
   - 异常处理：未就绪时把异常交给 `ready`；`CancelledError` 继续上抛；就绪后的意外结束记 `log.warning("mcp server %s disconnected: %s", name, type(e).__name__)`。
4. 实现 `McpManager.__init__(version, *, http_client_factory=None, server_factory=None, stderr_dir=None)` 和 `_transport(cfg, stack)`：
   - stdio：先 `mkdir(parents=True, exist_ok=True)`，再以追加方式、utf-8 编码打开 `<stderr_dir>/<name>.log`，`stack.enter_context(file)`；`env={**os.environ, **cfg.env}`；返回 `stdio_client(params, errlog=file)`；
   - http：先 `await stack.enter_async_context(factory(dict(cfg.headers)))`，再返回 `streamable_http_client(cfg.url, http_client=…)`；
   - 有 `server_factory` 时直接返回它的结果。
5. 实现 `start(cfg)`：
   - 为每个 server 建 runner 并启动任务，再 `gather` 各自的 `_await_ready`；
   - `_await_ready`：`wait_for(shield(ready), connect_timeout)`：
     - 超时：`task.cancel()`，最多等 `close_timeout` 让任务退出，告警“MCP server {name} 连接超时（{connect_timeout:g}s），已跳过”；
     - 异常：告警“MCP server {name} 连接失败：{类型名}: {一行消息}”；
     - 成功：逐个 `adapt_tool`；非法名字汇总为一条告警“MCP server {name} 的工具 {名单} 名字含非法字符，已跳过”；同 server 重名保留第一个并告警；最后登记 `ServerStatus`。
   - 合并后按全名排序；跨 server 重名保留第一个并告警。
   - 日志：`log.info("mcp server %s connected: %d tools, protocol %s", …)`，失败时只记异常类型名。
6. 实现 `close()`：
   - 对所有 runner 执行 `stop.set()`，然后 `asyncio.wait(tasks, timeout=close_timeout)`；
   - 剩余任务调用 `cancel()`，再 `asyncio.wait(rest, timeout=0.5)`；
   - 有残余时记 `log.warning("mcp close timeout, %d server(s) may leak", n)`；
   - 可以重复调用。
7. `__init__.py` 追加导出 `McpManager`、`McpStartup`、`ServerStatus`。
8. 在 `tests/test_mcp_manager.py` 中写以下用例（stdio 用 `sys.executable` 加 fixture 路径，`stderr_dir=tmp_path`）：
   - 空配置 → 空结果，`close()` 立即返回；
   - 进程内 `MCPServer`（经 `server_factory` 注入）→ 工具注册，全名正确，调用 `echo` 能返回结果；
   - 失败隔离：一个 `command` 不存在的 stdio server 加一个进程内 server → 后者的工具在，前者产生“连接失败”告警；
   - 超时：`server_factory` 返回一个 `__aenter__` 永远阻塞的假传输，monkeypatch `connect_timeout=0.3` → `start` 在 2s 内返回，带超时告警，并发跑另一个正常 server 也照样连上；
   - 关闭兜底：假传输的 `__aexit__` 永远阻塞，monkeypatch `close_timeout=0.3` → `close()` 在 2s 内返回；
   - 真实新协议子进程：`protocol_version == "2026-07-28"`；6 个工具；`echo` 是只读的，`add` 不是；配置 `env={"MYCODER_T":"1"}` 时 `env_has` 返回 `yes`；stderr 日志文件含 `echo-server started`；关闭前先调 `pid` 拿到子进程号，`close()` 后用 `tasklist /FI "PID eq <pid>"` 确认该进程已不存在；
   - 真实旧协议子进程：连接成功，`protocol_version == "2025-06-18"`，`legacy_echo` 调用返回原文；
   - 工具调用：`fail` → `is_error`，内容为 `fail-text`；`slow`，monkeypatch `call_timeout=0.3` → 超时错误，之后 `echo` 仍可用；
   - 重名：两个进程内 server，名字分别为 `a__b`（工具 `c`）和 `a`（工具 `b__c`）→ 只保留一个，并有告警；
   - 结束后不残留任务：`asyncio.all_tasks()` 中只剩当前任务。

**验证**：`py -m pytest -q tests\test_mcp_manager.py` 全部通过，没有 `RuntimeWarning: coroutine ... was never awaited`；加 `-W error::RuntimeWarning` 再跑一次也通过。

## T6：HTTP 传输测试

**文件**：`tests/test_mcp_http.py`
**依赖**：T5
**步骤**：
1. 用 `MCPServer` 定义一个 `echo` 工具，取得它的 streamable HTTP ASGI 应用（按 SDK 实际方法名，如 `streamable_http_app()`）。
2. 写一个 ASGI 中间件，把每个请求的方法和请求头追加到列表 `seen`。
3. 构造 `McpManager(http_client_factory=lambda h: httpx2.AsyncClient(headers=h, transport=httpx2.ASGITransport(app=wrapped), base_url="http://test"))`，配置一个 http server：`url="http://test/mcp"`，`headers={"Authorization": "Bearer ${MCP_T}"}`，并 `monkeypatch.setenv("MCP_T","tok123")`。
4. 断言：
   - 连接成功，工具已注册；
   - 调用 `echo` 返回原文；
   - `seen` 中所有 POST 都带 `authorization: Bearer tok123`、`mcp-protocol-version`、`mcp-method`；
   - `tools/call` 那次另带 `mcp-name: echo`。
5. 若 ASGITransport 无法驱动该应用（流式响应卡住或报错）：本文件只保留“`headers` 被交给 `http_client_factory`”的断言，并在测试中注明原因；完整的 HTTP 验证移到验收脚本，用 uvicorn 在 127.0.0.1 上实测，并在 checklist 中记录。

**验证**：`py -m pytest -q tests\test_mcp_http.py` 通过。

**提交**：T4–T6 完成后提交 `ch07: mcp connection manager (stdio, http, fallback)`。

## T7：权限规则支持 MCP 工具名

**文件**：`src/mycoder/permission/rules.py`、`src/mycoder/permission/engine.py`、`tests/test_mcp_permission.py`
**依赖**：无（可与 T2–T6 并行）
**步骤**：
1. `rules.py`：
   - 新增 `MCP_RULE = "mcp"`、`_MCP_RULE_RE = re.compile(r"^mcp__[A-Za-z0-9_*-]+$")`；
   - `parse_rule`：原正则不匹配时，对去空白后的文本试 `_MCP_RULE_RE`，匹配则返回 `Rule(MCP_RULE, text, effect, origin)`；
   - `Rule.text`：`tool == MCP_RULE` 时返回 `pattern`；
   - `Target.kind` 增加 `"name"`，新增字段 `name: str = ""`；
   - `_hits_whole`：`kind == "name"` 时返回 `match_command(rule.pattern, target.name)`。
2. `engine.py`：
   - 新增 `_rule_name(tool_name)`；
   - `_target`：MCP 名返回 `(Target("name", name=tool_name), None)`；
   - `_check` 第 3 步改用 `_rule_name`；
   - `rules_for`：MCP 名返回 `[tool_name]`；
   - `remember`：改为 `rule = parse_rule(text, Effect.ALLOW, "session")`，非空则 `self.rules.add(rule)`。
3. 在 `tests/test_mcp_permission.py` 中，沿用 `test_permission_engine.py` 的 proj / home 写法，写以下用例：
   - 解析：`mcp__github__create_issue`、`mcp__github__*` → MCP 规则，`text` 与原文一致；`mcp__x(y)`、`mcp_x`、`mcp__a b` → `None`；
   - settings 文件 allow 中写 `mcp__github__*` 不产生告警；写 `mcp__x(y)` 产生“非法规则”告警；
   - 没有规则时：只读 MCP 工具 default 下 ALLOW；非只读的 default 和 acceptEdits 下 ASK，bypass 下 ALLOW；
   - `allow: [mcp__github__*]` → `mcp__github__create_issue` ALLOW（来源 RULE），`mcp__gitlab__x` 仍 ASK；
   - `deny: [mcp__github__delete_*]` 在 bypass 下仍 DENY；`ask` 规则在 bypass 下 ASK；deny 优先于 allow；
   - 黑名单和沙箱不误伤：参数 `{"command": "rm -rf /", "path": "C:\\Windows\\win.ini"}` 的 MCP 调用在 bypass 下 ALLOW；
   - 记住批准：`remember(..., ALLOW_SESSION)` 后同名 ALLOW，其它 MCP 工具不受影响；`ALLOW_ALWAYS` 后 `settings.local.yaml` 的 allow 列表含精确名，新建引擎后 ALLOW；
   - `rules_for` 对内置 bash、write 的结果与改动前一致，确认 `remember` 重写没有改变内置工具的行为。

**验证**：`py -m pytest -q tests\test_mcp_permission.py tests\test_permission_*.py` 全部通过，ch06 的测试文件没有改动（`git diff --stat tests/test_permission_*` 为空）。

## T8：待批准块显示参数，TUI 接收外部工具

**文件**：`src/mycoder/agent/loop.py`、`src/mycoder/tui/app.py`、`tests/test_mcp_integration.py`
**依赖**：T3、T7
**步骤**：
1. `loop._detail`：在末尾 `return p.key_arg` 之前，若 `not p.key_arg and p.args`，返回 `json.dumps(p.args, ensure_ascii=False, separators=(",", ":"))`，长度超过 `DETAIL_MAX` 时截断并加“…”。
2. `MyCoderApp.__init__` 新增关键字参数 `extra_tools: Sequence[Tool] = ()` 和 `notices: Sequence[str] = ()`，分别保存为 `self._extra_tools`（tuple）和 `self._notices`。
3. `on_mount`：显示完权限告警后，对 `self._notices` 逐条 `self.chat.mount(ModeNotice(text))`。
4. `_activate`：`registry = default_registry()`，对每个额外工具执行 `registry.register(tool)`；遇到 `ValueError`（重名）时记日志并跳过；然后把 `registry` 传给 Agent。
5. 在 `tests/test_mcp_integration.py` 中，复用 `test_tui_permission.py` 的假 provider 写法，用 stub `CallerSession` 构造 `McpTool`，写以下用例：
   - `extra_tools` 中的工具出现在 Agent 注册表和第一次请求的 tools 列表中；
   - 计划模式下只提供只读的 MCP 工具；
   - `notices` 中的文本显示为提示行；
   - 模型调用非只读 MCP 工具时：弹出待批准块，详情是参数 JSON；按 1 后 stub 被调用；结果回灌；日志中没有参数里的字符串（caplog）；
   - 模型调用只读 MCP 工具时不弹待批准块，直接执行；
   - stub 抛异常时：工具结果为错误，回合继续，模型的下一次请求能看到错误内容。

**验证**：`py -m pytest -q tests\test_mcp_integration.py tests\test_tui*.py tests\test_loop*.py` 全部通过。

**提交**：T7–T8 完成后提交 `ch07: permission rules for mcp tools, wire mcp tools into the tui`。

## T9：cli 接线

**文件**：`src/mycoder/cli.py`、`tests/test_cli.py`（如需）、`tests/test_mcp_integration.py`
**依赖**：T5、T8
**步骤**：
1. `run()`：在 `setup_logging` 之后执行 `mcp_cfg = load_mcp_config(cwd)`；有 server 时往 stderr 打印“正在连接 N 个 MCP server…”；然后 `return asyncio.run(_run_app(config, mcp_cfg))`。
2. `_run_app`：按 plan 的写法实现，`finally` 中 `await manager.close()`；配置告警排在连接告警之前，全部打印到 stderr，再作为 notices 传给 App。
3. 让 `_run_app` 可测试：增加关键字参数 `app_factory=MyCoderApp` 和 `manager=None`。
4. 在 `tests/test_mcp_integration.py` 中补充用例：
   - `_run_app` 配一个假 App（`run_async` 立即返回）加一个进程内 server → 假 App 收到 MCP 工具和提示行，`close` 被调用；
   - 假 App 的 `run_async` 抛异常 → `close` 仍被调用（finally）；
   - 没有 MCP 配置时 `start` 返回空结果，stderr 不打印“正在连接”，也没有 MCP 告警。
5. 若 `test_cli.py` 中有 monkeypatch `MyCoderApp.run` 的用例，改为 patch `run_async` 或 `_run_app`，只做适配，不改断言含义。

**验证**：`py -m pytest -q tests\test_cli.py tests\test_mcp_integration.py` 通过。手动在项目根放一个 `.mycoder.yaml`，指向 `tests/fixtures/mcp_echo_server.py` 和一个不存在的命令，运行 `py -m mycoder`：stderr 依次出现“正在连接 2 个 MCP server…”和失败告警；进入 TUI 后有两条提示行；退出后 `tasklist` 中没有残留的 python 子进程。最后删除这个临时文件。

## T10：配置示例与 README

**文件**：`docs/ch07/mcp-servers.example.yaml`、`README.md`、`tests/test_mcp_config.py`
**依赖**：T2
**步骤**：
1. 写示例文件：注释说明放置位置、覆盖语义、`${VAR}` 规则、权限规则写法（`mcp__github__*`）；包含三个 server：`github`（stdio + npx，`env.GITHUB_TOKEN: ${GITHUB_TOKEN}`）、`local-echo`（stdio + python 测试夹具）、`example-http`（http，`Authorization: Bearer ${EXAMPLE_TOKEN}`）。
2. `test_mcp_config.py` 增加用例：把示例文件复制为 `<root>/.mycoder.yaml` 并 setenv 两个变量后加载，三个 server 都解析成功。
3. README：版本行改为 ch07 / 0.7.0；新增“MCP 客户端”一节，包含：
   - 配置文件位置和合并规则；
   - 字段表；
   - `${VAR}`；
   - 启动时的提示；
   - 工具命名；
   - 权限（默认询问、只读放行、规则写法、永久允许）；
   - server stderr 日志的位置；
   - 不做的事；
   - docs 指向改为 `docs/ch07/`。

**验证**：`py -m pytest -q tests\test_mcp_config.py` 通过；`git grep -nE "(Bearer|sk-|ghp_|github_pat_)[A-Za-z0-9_-]{16,}"` 无输出。

**提交**：T9–T10 完成后提交 `ch07: cli wiring, mcp config example, README, 0.7.0`。

## T11：全量检查

**文件**：无
**依赖**：T1–T10
**步骤**：
1. `py -m ruff check .`
2. `py -m pytest -q`
3. 断网运行：`set PYTHONPATH=%TEMP%\mycoder_ch05_smoke&& py -m pytest -q -p nonet`。若 nonet 插件拦截了子进程管道（预期不会），在 checklist 中记录原因，并给相关用例加标记。
4. `py -m pytest -q -W error::RuntimeWarning tests\test_mcp_manager.py tests\test_mcp_tool.py`
5. `git diff 86042aa --stat -- src/mycoder/providers src/mycoder/tools`：应为空。
6. `git diff 86042aa --stat -- tests/test_permission_*.py`：应为空。
7. `git grep -nE "(Bearer|sk-|ghp_|github_pat_)[A-Za-z0-9_-]{16,}"`：应无输出。

**验证**：以上全部符合预期。端到端场景（真实接口、真实终端）留到验收阶段，按 checklist 执行。

## 执行顺序

```
T1 ─┬─ T2 ─┬──────────────┬─ T10
    ├─ T3 ─┤              │
    └─ T4 ─┴─ T5 ─ T6     │
T7（独立）──── T8 ─────── T9 ─ T11
         (T8 依赖 T3、T7；T9 依赖 T5、T8)
```

依赖：T2、T3、T4 ← T1；T5 ← T2、T3、T4；T6 ← T5；T8 ← T3、T7；T9 ← T5、T8；T10 ← T2；T11 ← 全部。
