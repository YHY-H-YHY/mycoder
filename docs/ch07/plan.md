# mycoder ch07：MCP 客户端 Plan

> 技术栈：Python 3.10+。新增依赖：官方 SDK `mcp>=2.3,<3`（import 名 `mcp`）和 `httpx2>=2.10`（`mcp` 2.3 自身要求 ≥2.10；目标文档写的 2.5 不够）。
> SDK 接口已对照 `mcp` 2.3.0 wheel 核实：
> - `Client(server, mode="auto", client_info=...)`，`server` 可以是 `stdio_client(...)` / `streamable_http_client(...)` 返回的传输，也可以是进程内的 `MCPServer`（测试用）。
> - `client.protocol_version`、`list_tools()`、`call_tool(name, arguments)`。
> - 类型字段为 snake_case：`Tool.input_schema`、`Tool.annotations.read_only_hint`、`CallToolResult.is_error`、`TextContent`。
>
> 本章新增 `mycoder.mcp` 子包，并改动 cli、tui（接收外部工具）、permission（MCP 规则名）、agent（待批准块显示参数）四处。providers 和 tools 两个目录零改动。

## 架构概览

- **`mycoder.mcp` 子包（新增）**：MCP 客户端的全部职责。
  - 配置：两层加载与合并、`${VAR}` 展开、字段校验。
  - 连接：调用 SDK 建立 stdio / HTTP 连接，负责连接的生命周期。
  - 工具：把远端工具适配成 mycoder 的 `Tool`。
  - 依赖：只依赖 `mycoder.tools`、`mycoder.paths`、SDK 和标准库，不依赖 agent / tui / permission。
- **`mycoder.cli`（改）**：
  1. 加载 provider 配置、设置日志后，加载 MCP 配置；
  2. 在同一个事件循环里连接全部 server，再 `await app.run_async()`；
  3. 退出时（`finally`）关闭全部连接。
  - 这样连接和 TUI 共用一个事件循环。SDK 内部的 anyio 流绑定在创建它的循环上，所以连接不能在另一个 `asyncio.run` 里建立。
- **`mycoder.tui.app`（小改）**：
  - `MyCoderApp` 新增两个可选参数：`extra_tools`（额外注册的工具）和 `notices`（启动提示行）。
  - `_activate` 建好内置注册表后，把 `extra_tools` 注册进去；`on_mount` 把 `notices` 显示成提示行，与 ch06 显示权限告警的方式相同。
  - tui 不导入 `mycoder.mcp`。
- **`mycoder.permission`（小改，用户已同意）**：
  - 规则语法新增 MCP 工具名（精确名，或名字里带 `*`），对应新的目标类型“按工具名匹配”。
  - `rules_for` / `remember` 能为 MCP 工具生成精确名规则。
  - 黑名单、沙箱、模式兜底和内置工具的规则代码路径不变。
- **`mycoder.agent.loop`（一处小改）**：`_detail` 原来在没有 command 和 path 时用 `key_arg`。现在 `key_arg` 也为空时（MCP 工具即如此），改为显示压缩成一行的参数 JSON，并按 `DETAIL_MAX` 截断。内置工具都有 `key_arg`，不受影响。
- **providers / tools（零改）**：`Tool` 抽象和 `ToolRegistry` 本就开放，直接接收 `McpTool` 实例。

单次调用的数据流：

```
Agent._gate → PermissionEngine.check(name, args, read_only, mode)
   (MCP 名：黑名单/沙箱跳过；规则按名匹配；未命中按 read_only 走模式兜底)
 → execute_batched → ToolRegistry.execute(prepared)        [超时兜底 30s + 5s]
     → McpTool.run(args, ctx)
         → asyncio.wait_for(client.call_tool(remote, args or None), 30s)
         → 文本块拼接 / is_error 映射 / 异常转 ToolResult.error
 → ToolResult 回灌历史
```

## 核心数据结构

### `mycoder.mcp.config`

```python
@dataclass(frozen=True)
class ServerConfig:
    """单个 server 的完整定义（已展开 ${VAR}、已校验）。"""
    name: str
    type: Literal["stdio", "http"]
    command: str = ""                                   # stdio 必填
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)       # 已展开
    url: str = ""                                       # http 必填
    headers: Mapping[str, str] = field(default_factory=dict)   # 已展开

    def __repr__(self) -> str: ...   # 不打印 env / headers 的值（只列键名），防止误入日志

@dataclass
class McpConfig:
    servers: dict[str, ServerConfig] = field(default_factory=dict)   # 按名字排序
    warnings: list[str] = field(default_factory=list)                # 只含文件名/server 名/变量名
```

### `mycoder.mcp.tool`

```python
class CallerSession(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...

class McpTool(Tool):
    """一个远端工具。Tool 的 ClassVar 在这里用实例属性覆盖。"""
    def __init__(self, *, server: str, remote_name: str, description: str,
                 parameters: dict[str, Any], read_only: bool, caller: CallerSession) -> None:
        self.name = f"mcp__{server}__{remote_name}"
        self.display_name = self.name
        self.description, self.parameters, self.read_only = ...
        self.key_param = ""          # key_arg 恒为 ""：日志和调用行都不带参数
        self.timeout = call_timeout  # 30.0，取自模块变量
        self.server, self.remote_name, self.caller = ...

    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...

def adapt_tool(server: str, tool: mcp.types.Tool, caller: CallerSession) -> McpTool | None: ...
```

### `mycoder.mcp.manager`

```python
@dataclass(frozen=True)
class ServerStatus:
    name: str
    tool_count: int
    protocol_version: str

@dataclass
class McpStartup:
    """连接结束后交给 TUI 的结果。"""
    tools: list[McpTool]          # 按全名排序、已去重
    connected: list[ServerStatus]
    warnings: list[str]

    def notices(self) -> list[str]: ...
    # 例："MCP：demo 已连接（7 个工具，协议 2026-07-28）"
    #     "⚠ MCP server broken 连接失败：…"

class McpManager:
    async def start(self, cfg: McpConfig) -> McpStartup: ...   # 并发连接，全部结束后返回，不抛异常
    async def close(self) -> None: ...                         # 总兜底 5s，不抛异常
```

内部的 `_ServerRunner` 每个 server 一个，在**自己的 asyncio 任务**里持有全部上下文：

```python
class _ServerRunner:
    cfg: ServerConfig
    ready: asyncio.Future[tuple[Any, list[mcp.types.Tool]]]   # (client, tools) 或异常
    stop: asyncio.Event
    task: asyncio.Task[None]

    async def _run(self) -> None:
        try:
            async with AsyncExitStack() as stack:
                client = await stack.enter_async_context(
                    Client(self._transport(stack), mode="auto", client_info=...))
                listed = await client.list_tools()   # 分页：循环 cursor 取全
                self.ready.set_result((client, listed_tools))
                await self.stop.wait()
        except BaseException as e:     # 失败、被取消、连接中途断开
            if not self.ready.done():
                self.ready.set_exception(e)
            (CancelledError 继续上抛；其它异常记日志后吞掉)
```

**为什么每个 server 一个任务**：SDK 的 stdio / HTTP 传输内部用 anyio 任务组，任务组的 cancel scope 必须在**进入它的同一个任务**里退出。把所有上下文放进一个共享的 `AsyncExitStack`，再从另一个任务（`gather` 子任务、关闭时的主任务）退栈，会报 “cancel scope in a different task”。目标文档的写法就是这样，所以这里改为每个 server 由自己的任务进入、等待、退出。工具调用从 Agent 的任务发起是安全的：请求只是往内存流里写消息，再等待响应。

## 核心接口

```python
# mycoder.mcp.config
def load_mcp_config(root: Path, *, home: Path | None = None) -> McpConfig:
    """读 <home>/config.yaml（默认 ~/.mycoder）和 <root>/.mycoder.yaml，合并、展开、校验。永不抛出。"""

# mycoder.mcp.manager
connect_timeout: float = 30.0   # 模块变量，测试里 monkeypatch 改小
close_timeout: float = 5.0

class McpManager:
    def __init__(self, version: str, *,
                 http_client_factory: Callable[[Mapping[str, str]], httpx2.AsyncClient] | None = None,
                 server_factory: Callable[[ServerConfig, AsyncExitStack], Any] | None = None,
                 stderr_dir: Path | None = None) -> None:
        """
        http_client_factory: 用 headers 构造 httpx2.AsyncClient（测试注入 ASGITransport）。
        server_factory: 直接给出 Client 的 server 参数（测试注入进程内 MCPServer / 卡住的假传输）。
        stderr_dir: stdio 子进程 stderr 日志目录，默认 paths.logs_dir() / "mcp"。
        """

# mycoder.mcp.tool
call_timeout: float = 30.0

# mycoder.permission.rules（新增）
MCP_RULE = "mcp"                    # Rule.tool 的取值：pattern 存完整名字或名字通配
def parse_rule(...) -> Rule | None  # 新增：匹配 ^mcp__[A-Za-z0-9_*-]+$ → Rule(MCP_RULE, text, ...)
Rule.text                           # MCP 规则返回 pattern 本身（如 "mcp__github__*"）
Target.kind                         # 新增 "name"；新增字段 name: str = ""

# mycoder.tui.app
class MyCoderApp:
    def __init__(self, config, *, ..., extra_tools: Sequence[Tool] = (),
                 notices: Sequence[str] = ()) -> None: ...
```

## 模块设计

### `src/mycoder/mcp/config.py`

**职责**：两层 YAML → 合并 → 展开 → 校验 → `McpConfig`。

- `_load_layer(path, label, warnings) -> dict[str, Any]`：
  - 文件不存在时返回 `{}`；
  - 读取失败、YAML 错误、顶层不是映射时，告警“{label}MCP 配置无法读取/格式错误，已忽略：{path}”并返回 `{}`；
  - `mcp_servers` 缺失或为 `None` 时返回 `{}`，不是映射时告警并返回 `{}`；
  - 告警不引用文件内容。
- `_merge(user, project)`：`dict(user) | project`，同名整体覆盖。
- `_expand(value, server, warned, warnings) -> str`：
  - 用正则 `\$\{([A-Za-z_][A-Za-z0-9_]*)\}` 替换，取 `os.environ.get(var, "")`；
  - 变量未定义时，若 `(server, var)` 不在 `warned` 中，告警“MCP server {server} 引用的环境变量 ${var} 未定义，按空串处理”；
  - 只作用于 env / headers 的值。
- `_validate(name, raw, warnings) -> ServerConfig | None`，依次检查（违规时告警“跳过 MCP server {name}：{原因}”）：
  1. server 名必须匹配 `[A-Za-z0-9_-]+`。否则拼出的工具名必然非法，还会被用作 stderr 日志的文件名，因此直接跳过该 server，防止路径穿越；
  2. `raw` 必须是映射；
  3. `type` 必须是 `stdio` 或 `http`；
  4. stdio 要有非空字符串 `command`，`args` 是字符串列表（缺省为空），`env` 是值为字符串的映射；
  5. http 要有非空字符串 `url`，`headers` 是值为字符串的映射；
  6. 在类型检查之后再展开 env / headers。
- `load_mcp_config(root, home=None)`：用户层取 `(home or paths.mycoder_home()) / "config.yaml"`，项目层取 `root / ".mycoder.yaml"`；合并后逐个校验；按名字排序；整个过程包在 `try` 中兜底，永不抛出。
- `paths.py` 新增 `project_mcp_config_path(root)` 和 `mcp_logs_dir()`。

### `src/mycoder/mcp/tool.py`

**职责**：远端 `Tool` → `McpTool`，以及执行。

- `_VALID_NAME = re.compile(r"[A-Za-z0-9_-]+")`。
- `adapt_tool(server, t, caller)`：
  - 全名不满足 `fullmatch` 时，记 `log.warning` 并返回 `None`；manager 收集这些名字，统一生成告警。
  - `description`：`t.description` 去空白后为空时，用“MCP server {server} 提供的工具 {t.name}”。
  - `parameters`：`t.input_schema` 是非空 dict 时浅拷贝，否则用 `{"type": "object", "properties": {}}`。
  - `read_only`：`t.annotations is not None and t.annotations.read_only_hint is True`，严格判断 `is True`。
- `McpTool.run(args, ctx)`：
  - 用 `asyncio.wait_for(self.caller.call_tool(self.remote_name, args or None), call_timeout)` 调用；
  - `TimeoutError` → `ToolResult.error(f"MCP 工具 {name} 调用超时（{call_timeout:g}s）")`；
  - `CancelledError` → 原样上抛（用户取消）；
  - 其它 `Exception` → `ToolResult.error(f"MCP 工具 {name} 调用失败：{类型名}: {消息}")`；
  - 文本块：`isinstance(block, TextContent)` 时收集 `block.text`；
  - 非文本块：每个全名第一次出现时记 `log.warning("tool %s returned non-text content (dropped)")`，用模块级集合 `_warned_non_text` 去重；
  - 返回 `ToolResult(content="\n".join(texts), is_error=bool(result.is_error), summary=…)`。summary 为错误时取首行，否则为“返回 N 行”，用于 UI 结果行。
  - 内容长度复用 tools 的 `limits` 截断，和内置工具一致，防止超长结果撑爆上下文。
- 日志不记参数和返回内容：`key_arg` 恒为 `""`，所以 executor 已有的 `tool %s(%s)` 日志行只会出现 `mcp__x__y()`。

### `src/mycoder/mcp/manager.py`

**职责**：并发连接、生命周期、关闭。

- `_transport(cfg, stack)`：
  - 有 `server_factory` 时直接用它；
  - stdio：打开 `stderr_dir / f"{name}.log"`（追加模式，`stack.enter_context`），构造 `StdioServerParameters(command, list(args), env={**os.environ, **cfg.env})`，返回 `stdio_client(params, errlog=file)`；
  - http：`http_client = stack.enter_async_context(factory(cfg.headers))`，默认工厂是 `httpx2.AsyncClient(headers=…, timeout=…)`，返回 `streamable_http_client(cfg.url, http_client=http_client)`。
- `start(cfg)`：
  1. 为每个 server 建一个 `_ServerRunner` 并启动任务；
  2. 用 `await asyncio.gather(*(self._await_ready(r) for r in runners))` 等待全部；
  3. `_await_ready`：`await asyncio.wait_for(asyncio.shield(r.ready), connect_timeout)`：
     - 超时：取消该任务，最多等 `close_timeout` 让它退出，告警“MCP server {name} 连接超时（30s），已跳过”；
     - 异常：告警“MCP server {name} 连接失败：{类型名}: {消息}”，消息截断为一行；
     - 成功：逐个 `adapt_tool`，同 server 重名的保留第一个并告警，再登记 `ServerStatus(name, n, client.protocol_version)`。
  4. 合并全部工具，按全名排序；跨 server 拼接后重名的（如 server `a__b` 的工具 `c` 和 server `a` 的工具 `b__c`）保留第一个并告警；
  5. 返回 `McpStartup`；
  6. 日志只记 server 名、工具数、协议版本、失败的异常类型名。
- `close()`：
  1. 对所有 runner 执行 `stop.set()`；
  2. `asyncio.wait(tasks, timeout=close_timeout)`；
  3. 仍未结束的任务调用 `cancel()`，再短暂等待（≤0.5s），然后记日志“close timeout, N server(s) may leak”；
  4. 可以重复调用。
- 连接中途断开（runner 任务异常结束）时只记日志。之后对它的调用会因流已关闭而抛异常，被 `McpTool.run` 转成错误结果。

### `src/mycoder/cli.py`（改）

```python
def run(argv=None) -> int:
    ...  # 原有：解析参数、加载 provider 配置、setup_logging
    mcp_cfg = load_mcp_config(cwd)
    if mcp_cfg.servers:
        print(f"正在连接 {len(mcp_cfg.servers)} 个 MCP server…", file=sys.stderr)
    return asyncio.run(_run_app(config, mcp_cfg, cwd))

async def _run_app(config, mcp_cfg, cwd) -> int:
    manager = McpManager(__version__)
    try:
        startup = await manager.start(mcp_cfg)
        startup.warnings[:0] = mcp_cfg.warnings          # 配置告警排在连接告警前
        for w in startup.warnings:
            print(f"⚠ {w}", file=sys.stderr)   # 进入 TUI 前可见
        app = MyCoderApp(config, extra_tools=startup.tools, notices=startup.notices())
        await app.run_async()
    finally:
        await manager.close()
    return 0
```

- 没有 MCP 配置时 `start` 立即返回空结果，行为与 ch06 一致，只是 TUI 改为在 `asyncio.run` 里以 `run_async` 运行。
- 退出路径：
  - `/exit`、Ctrl+C 空闲退出：`run_async` 返回后进入 `finally`；
  - 未捕获异常：同样进入 `finally`。

### `src/mycoder/permission/rules.py` 与 `engine.py`（改）

- `rules.py`：
  - 新增 `MCP_RULE = "mcp"` 和 `_MCP_RULE_RE = re.compile(r"^mcp__[A-Za-z0-9_*-]+$")`。
  - `parse_rule` 先试原有正则，不匹配时再试 MCP 正则，匹配则返回 `Rule(MCP_RULE, text, effect, origin)`。带括号的 `mcp__x(…)` 两个正则都不匹配，返回 `None`，由 settings 按现有逻辑告警。
  - `Rule.text`：`tool == MCP_RULE` 时返回 `pattern`。
  - `Target` 新增 `kind="name"` 和字段 `name: str = ""`。`_hits_whole` 对 `name` 类型用 `match_command(rule.pattern, target.name)`，复用 `*` 转 `.*` 的整串匹配；工具名不含空格和分隔符，不会出现跨段问题。
- `engine.py`：
  - 新增 `_rule_name(tool_name)`：先查 `RULE_NAMES`，否则以 `mcp__` 开头时返回 `MCP_RULE`，再否则返回 `None`。
  - `_target`：MCP 名返回 `Target("name", name=tool_name)`，没有错误。黑名单只看 `command`，沙箱只看 `path`，所以自然跳过。
  - `_check` 第 3 步改用 `_rule_name`。
  - `rules_for`：MCP 名返回 `[tool_name]`。名字已经校验过，不含 `*` 和 `\`。
  - `remember`：改为对每条规则文本 `parse_rule(text, Effect.ALLOW, "session")` 后加入规则集，不再手工切字符串，内置工具结果不变。
- `categorize` 和 `mode_fallback` 不改：未知工具按 `read_only` 分类，ch06 已有此行为。

### `src/mycoder/agent/loop.py`（改一处）

`_detail(p)`：在原有逻辑末尾，`key_arg` 为空且 `p.args` 非空时，返回 `json.dumps(p.args, ensure_ascii=False, separators=(",", ":"))`，按 `DETAIL_MAX` 截断。

## 模块交互

```
cli.run
 ├─ load_config(provider) / setup_logging                      (原有)
 ├─ mcp.load_mcp_config(cwd)                                   两层 YAML + ${VAR} + 校验
 └─ asyncio.run(_run_app)
      ├─ McpManager.start(cfg)        每 server 一个任务，并发；每个 ≤30s
      │    └─ _ServerRunner._run: 传输 → Client(mode="auto")
      │          → server/discover 探测；被拒/4xx/stdio 10s 无响应 → 同连接回退 initialize
      │          → list_tools → ready → 等 stop
      ├─ 告警打印到 stderr
      ├─ MyCoderApp(config, extra_tools, notices).run_async()
      │    ├─ on_mount: 显示权限告警 + MCP 提示行
      │    └─ _activate: default_registry() + 注册 extra_tools → Agent
      └─ finally: McpManager.close()   stop → 等 5s → 取消残余
```

依赖方向（无环）：`cli → {mcp, tui}`；`mcp → {tools, paths, SDK}`；`tui → {agent, tools, permission}`；`agent → {permission, tools}`。

## 测试策略

- **配置**：`tmp_path` 写两层 YAML，`home` 参数隔离用户层。
- **工具适配**：用 stub `CallerSession` 返回构造好的 `CallToolResult`、抛异常、或永远阻塞（配合 monkeypatch 改小 `call_timeout`）。
- **manager**：
  - 进程内 `MCPServer`：经 `server_factory` 注入，测成功连接、列工具、调用；
  - 卡住的假传输：测超时；
  - 退出时阻塞的假传输：测关闭兜底；
  - 不存在的 command：测失败隔离；
  - **真实 stdio 子进程**，两个测试夹具：
    - `tests/fixtures/mcp_echo_server.py`：用 SDK 的 `MCPServer` 写，新协议。提供 `echo` 工具（只读）、`add` 工具（非只读）、`whoami_env` 工具（返回指定环境变量是否存在），并往 stderr 打一行；
    - `tests/fixtures/mcp_legacy_server.py`：约 60 行原始 JSON-RPC 实现，对 `server/discover` 返回 -32601，只认 `initialize`、`notifications/initialized`、`tools/list`、`tools/call`，协议版本 `2025-06-18`。
  - 子进程走管道，不走网络，断网插件下也能跑。
- **HTTP**：`httpx2.ASGITransport` 把客户端直接接到 SDK 的 streamable HTTP ASGI 应用上，不开端口；外层套一个记录请求头的 ASGI 中间件，断言 `Authorization`、`MCP-Protocol-Version`、`Mcp-Method`、`Mcp-Name`。若 ASGITransport 不支持该应用的流式响应，退而在验收脚本里用 uvicorn 起本地端口实测，单测只覆盖请求头注入。
- **权限**：直接对 `PermissionEngine` 断言；ch06 的测试文件不改。
- **TUI**：用 `run_test` 配合假 provider，验证 `extra_tools` 被注册、提示行显示、MCP 工具的待批准块显示参数 JSON。

## 文件组织

```
mycoder/
├── pyproject.toml                    — 改：依赖加 mcp>=2.3,<3、httpx2>=2.10；版本 0.7.0
├── src/mycoder/
│   ├── __init__.py                   — 改：__version__ = "0.7.0"
│   ├── paths.py                      — 改：project_mcp_config_path、mcp_logs_dir
│   ├── cli.py                        — 改：加载 MCP 配置、asyncio.run(_run_app)、finally 关闭
│   ├── mcp/
│   │   ├── __init__.py               — 新：导出 McpConfig/ServerConfig/load_mcp_config/McpManager/McpStartup/McpTool
│   │   ├── config.py                 — 新：两层加载、合并、展开、校验
│   │   ├── tool.py                   — 新：CallerSession、McpTool、adapt_tool
│   │   └── manager.py                — 新：_ServerRunner、McpManager、ServerStatus、McpStartup
│   ├── permission/rules.py           — 改：MCP 规则名、Target "name"
│   ├── permission/engine.py          — 改：_rule_name、_target、rules_for、remember
│   ├── agent/loop.py                 — 改：_detail 显示参数 JSON
│   └── tui/app.py                    — 改：extra_tools / notices
├── tests/
│   ├── fixtures/mcp_echo_server.py   — 新：新协议 stdio 测试 server（SDK MCPServer）
│   ├── fixtures/mcp_legacy_server.py — 新：只认 initialize 的旧协议 stdio 测试 server
│   ├── test_mcp_config.py            — 新
│   ├── test_mcp_tool.py              — 新
│   ├── test_mcp_manager.py           — 新（含真实子进程、回退、HTTP 头）
│   ├── test_mcp_permission.py        — 新：MCP 规则、记住批准、黑名单/沙箱跳过
│   ├── test_mcp_integration.py       — 新：cli/_run_app 与 TUI 接线、待批准块参数、计划模式只读过滤
│   └── test_cli.py                   — 改（如需）：适配 asyncio.run 入口
├── docs/ch07/
│   ├── spec.md / plan.md / task.md / checklist.md
│   └── mcp-servers.example.yaml      — 新：stdio + http 示例，密钥用 ${VAR}
├── .gitignore                        — 不改（.mycoder.yaml 应可提交）
└── README.md                         — 改：MCP 一节、版本 0.7.0
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| 协议层 | 官方 SDK `mcp>=2.3,<3` | 目标文档指定；已核实 2.3 提供 `mode="auto"` 双栈、stdio、streamable HTTP；锁住大版本防止接口变化 |
| 协议协商 | `Client(..., mode="auto")` | 先探测 `2026-07-28`，被拒、4xx 或 stdio 10s 无响应时同连接回退握手，全部由 SDK 完成 |
| 连接生命周期 | 每个 server 一个 owner 任务，在任务内进入、等待、退出上下文 | anyio cancel scope 必须在同一任务内退出；目标文档的“共享 AsyncExitStack + gather”在关闭时会报错 |
| 事件循环 | cli 用 `asyncio.run`，连接后在同一循环 `await app.run_async()` | SDK 的流绑定创建它的循环；Textual 支持 `run_async` |
| 工具接入 TUI | `MyCoderApp(extra_tools=…)`，在 `_activate` 里注册 | 注册表在 TUI 内创建；用参数传入，tui 不依赖 mcp 包 |
| 配置位置 | `~/.mycoder/config.yaml` 的 `mcp_servers` 段 + `<root>/.mycoder.yaml` | 用户选择照目标文档；现有 provider 加载只读 `providers`，互不干扰 |
| 合并语义 | 按 server 名整体覆盖 | 避免字段级半合并产生畸形 server |
| server 名校验 | 必须匹配 `[A-Za-z0-9_-]+`，否则跳过 | 否则工具名必然非法；server 名还用作 stderr 日志文件名，防止路径穿越 |
| 变量展开 | 只展开 env / headers 的值；未定义的展开为空串并告警 | 照目标文档；告警只含变量名 |
| 子进程环境 | `{**os.environ, **env}` | 照目标文档（SDK 默认只给一小部分安全变量，`npx` 等需要完整 PATH 和用户目录） |
| 子进程 stderr | 写入 `~/.mycoder/logs/mcp/<server>.log` | 全屏 TUI 下直接透传会弄花界面 |
| 告警展示 | 进入 TUI 前打印到 stderr，进入后显示为提示行 | 全屏 TUI 使用备用屏幕，之前的 stderr 被遮住；沿用 ch06 显示权限告警的做法 |
| 运行中告警（非文本块） | 只写日志 | TUI 运行时没有 stderr 可写，日志是唯一可靠渠道 |
| 只读判定 | 只认 `read_only_hint is True` | 安全默认 |
| 调用超时 | McpTool 内 30s `wait_for`；注册表外层兜底 30+5s | 与内置工具的超时机制一致 |
| 结果长度 | 复用 tools 的截断上限 | 远端结果可能很大，与内置工具一致 |
| 日志内容 | MCP 工具 `key_arg` 恒为空；manager 只记名字、数量、版本、异常类型 | 日志不得含参数、文件内容和凭据 |
| 待批准块 | 没有 command / path / key_arg 时显示参数 JSON（截断） | 用户要看清批准的内容，同时参数不进日志 |
| MCP 规则语法 | 裸名或带 `*` 的名字，不带括号 | MCP 工具没有统一的“目标参数”；按名匹配最直观，与目标文档一致 |
| 规则匹配实现 | 新增 `Target("name")`，复用 `match_command` 的整串通配 | 改动最小；内置工具的路径和命令分支一字不动 |
| 跨 server 拼接重名 | 按全名排序后保留第一个并告警 | 注册表遇到重名会抛 ValueError，必须在注册前去重 |
| 测试 HTTP | `httpx2.ASGITransport` 接 SDK ASGI 应用 | 不开端口，断网也能跑；不行则退到验收脚本用 uvicorn |
| 测试旧协议 | 自写约 60 行原始 JSON-RPC stdio server | 确定性地拒绝 `server/discover`，不依赖外部包 |
| ruff format / mypy | 不用 | 项目只用 `ruff check`（沿用前几章约定） |
