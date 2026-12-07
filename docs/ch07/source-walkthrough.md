# ch07 源码讲解：MCP 客户端

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`01557cf` → `dd471de`（验收脚本在 `8ca259d`）。

---

## 1. 本章做了什么

让工具集从「固定 6 个」变成「可插拔」：启动时按配置连接外部 MCP server，把它们的工具包装成 mycoder 的 `Tool`，注册进同一个 `ToolRegistry`。

```
cli.run()
  load_mcp_config(cwd)                    ~/.mycoder/config.yaml 的 mcp_servers + ./.mycoder.yaml
  asyncio.run(run_app(...))
    McpManager.start(cfg)                 每个 server 一个 asyncio task，并发连接
      _ServerRunner._run()
        transport = stdio_client / streamable_http_client
        Client(transport, mode="auto")    官方 mcp SDK：协议协商
        list_tools()（分页）
        ready.set_result((client, tools))
        await stop.wait()                 ← 一直挂着，直到程序退出
      adapt_tool(server, tool, client) → McpTool("mcp__github__create_issue")
    MyCoderApp(extra_tools=startup.tools).run_async()
      registry.register(mcp_tool)         和内置工具一视同仁
    manager.close()                       stop.set() → 每个 task 自己退出上下文
```

本章的两个关键点：

1. **无感适配**：`McpTool` 是 `Tool` 的子类，Agent Loop、Provider、权限引擎都不知道它来自远端。
2. **生命周期**：MCP SDK 基于 anyio，**上下文必须在进入它的同一个 task 里退出**。这决定了 `_ServerRunner` 的结构和 `run_app` 的结构。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `mcp/config.py` | 两层 YAML 合并、`${VAR}` 展开、逐 server 校验 |
| `mcp/manager.py` | `McpManager`：并发连接、失败隔离、超时、关闭 |
| `mcp/tool.py` | `McpTool` 适配器 + `adapt_tool()` |
| `cli.py` | `run_app()`：同一个事件循环里 连接 → 跑 TUI → 关闭 |
| `paths.py` | `project_mcp_config_path()`、`mcp_logs_dir()` |
| `permission/rules.py` / `engine.py` | 规则支持 `mcp__server__tool` / `mcp__server__*` |
| `agent/loop.py` | `_detail()` 显示 MCP 工具参数（审批时） |
| `tui/app.py` | 接收 `extra_tools`、显示连接提示 |

---

## 3. 配置：`mcp/config.py`

### 3.1 两层合并

```python
merged = _load_layer(~/.mycoder/config.yaml, "用户级")      # 与 providers 同一个文件
merged.update(_load_layer(<root>/.mycoder.yaml, "项目级"))  # 同名 server 整体覆盖
```

注意是 **dict.update 整体覆盖**，不做字段级合并——项目定义的 `github` server 完全替换用户的，避免出现「一半用户配置一半项目配置」的混合体。

### 3.2 `${VAR}` 展开（`config.py:78 _expand`）

密钥不写进文件：`env` 和 `headers` 的值可以写 `${GITHUB_TOKEN}`，启动时从环境变量取。

- 只展开 `env` / `headers` 的**值**，`command` / `args` / 名字里的 `${VAR}` 不展开（防止通过环境变量注入命令）；
- 未定义的变量按空串处理，并且每个 (server, 变量) 只警告一次（`warned` 集合）。

### 3.3 校验（`_validate`，`config.py:102`）

server 名只能 `[A-Za-z0-9_-]`（因为要拼进工具名 `mcp__<server>__<tool>`）；`type` 必须是 `stdio` 或 `http`；stdio 必须有 `command`，http 必须有 `url`；`args` 必须是字符串列表；`env/headers` 必须是字符串映射。任何一项不对 → 跳过这个 server 并警告。

### 3.4 安全细节

- `ServerConfig.__repr__`（`config.py:39`）只打印 env/headers 的**键**，不打印值。
- 模块 docstring：「warnings name files, servers and variable names but never quote values」。
- `load_mcp_config` 最外层 `except Exception`：**配置加载绝不能阻止 mycoder 启动**（N1），最坏情况是禁用所有 MCP server。

这和 ch06 `settings.py` 的容错风格完全一致：坏的跳过、给警告、不崩溃、不泄密。

---

## 4. 连接管理：`mcp/manager.py`

### 4.1 为什么每个 server 一个 task？

模块 docstring 说得很清楚：

> The SDK uses anyio task groups whose cancel scopes must be exited in the task that entered them, so the contexts are never shared across tasks.

如果在 task A 里 `async with stdio_client(...)`，然后在 task B 里退出，anyio 会抛 `RuntimeError: Attempted to exit cancel scope in a different task`。所以设计成：

```python
class _ServerRunner:
    def __init__(self, cfg, manager):
        self.ready = loop.create_future()     # 连接结果：(client, tools) 或异常
        self.stop = asyncio.Event()           # 关闭信号
        self.task = asyncio.create_task(self._run())

    async def _run(self):
        async with AsyncExitStack() as stack:          # 进入
            server = await manager._transport(cfg, stack)
            client = await stack.enter_async_context(Client(server, mode="auto", ...))
            tools = 分页 list_tools()
            self.ready.set_result((client, tools))
            await self.stop.wait()                     # 挂起，直到 close()
        # 离开 async with：在同一个 task 里退出所有上下文
```

**用 Future 把「连接结果」交出去，用 Event 把「关闭时机」交进来**，上下文本身始终留在 runner 自己的 task 里。

工具调用呢？Agent 的 task 调用 `client.call_tool()` 是安全的（docstring：a request only writes to the session's in-memory streams and awaits the response）——跨 task 的只是消息，不是 cancel scope。

`mode="auto"`：SDK 先尝试新版协议，不支持就回退旧版（`tests/fixtures/mcp_legacy_server.py` 就是测这个的）。

### 4.2 `_transport()`（`manager.py:120`）

- **stdio**：子进程的 stderr 写到 `~/.mycoder/logs/mcp/<server>.log`，**不能透传到终端**——全屏 TUI 会被打花。环境变量 = 当前进程环境 + 配置里的 env。
- **http**：Streamable HTTP，用 `httpx2` 客户端带上 headers。
- `server_factory` 注入点：测试时直接返回内存中的假 server。

### 4.3 并发启动与失败隔离（`start()` / `_await_ready()`）

```python
runners = [_ServerRunner(s, self) for s in cfg.servers.values()]       # 同时开始连接
per_server = await asyncio.gather(*(self._await_ready(r, startup) for r in runners))
```

`_await_ready` 对每个 server：

```python
client, remote = await asyncio.wait_for(asyncio.shield(runner.ready), connect_timeout)
```

- `shield`：超时取消的是 `wait_for` 外层，而不是 `ready` 这个 Future 本身。
- 超时 → 取消 runner task、等它最多 5 秒清理 → 警告「连接超时，已跳过」→ 返回 `[]`。
- 失败 → 警告「连接失败：异常类型: 摘要」→ 返回 `[]`。
- **一个 server 坏了不影响其他 server**，`_await_ready` 永不抛出（除了真正的取消）。

`except BaseException`：anyio 可能抛 `ExceptionGroup`，它不是 `Exception` 的子类。

### 4.4 去重

两层去重：
1. 同一 server 自报重复的工具名 → 保留第一个（`_await_ready` 内）；
2. 不同 server 的全名冲突（理论上不会，因为全名含 server 名，但 server 名大小写等边界情况）→ 按名字排序后保留前者（`start()` 内）。

名字含非法字符的工具（全名必须匹配 `[A-Za-z0-9_-]+`，这也是 OpenAI 函数名的要求）→ 跳过并汇总警告。

### 4.5 关闭（`close()`，`manager.py:206`）

```python
for r in runners: r.stop.set()                         # 请每个 task 自己退出
_, pending = await asyncio.wait(tasks, timeout=5)      # 最多等 5 秒（总共，不是每个）
if pending: cancel → 再等 0.5 秒 → 记录可能泄漏
```

先礼后兵：先发信号让 task 正常退出上下文（关闭子进程、发 HTTP DELETE），超时才强制取消。

---

## 5. 适配器：`mcp/tool.py`

### 5.1 `McpTool`

`Tool` 的元数据原本是 `ClassVar`，但每个远端工具都不同，所以在 `__init__` 里**按实例赋值**（带 `# type: ignore[misc]`）。

```python
self.name = f"mcp__{server}__{remote_name}"
self.display_name = self.name
self.read_only = annotations.read_only_hint is True     # 远端声明只读才算只读
self.key_param = ""                                     # key_arg 永远为空
```

`key_arg` 永远为空：MCP 参数可能含敏感数据，**不出现在工具行和日志里**（N6）。审批时才在 `_detail()` 里以 JSON 显示给用户（`agent/loop.py:928`）。

### 5.2 `run()`

```python
result = await asyncio.wait_for(self.caller.call_tool(self.remote_name, args or None), 30)
```

- 超时 / 任何异常 → `ToolResult.error(...)` 回给模型（F7）；
- 只保留 `TextContent`，图片等非文本内容丢弃（每个工具只警告一次）；
- 结果超过 30000 字符截断（复用 bash 的上限）；
- 远端 `is_error=True` → 第一行作为摘要。

### 5.3 `read_only` 与权限

`readOnlyHint` 是远端**自报**的。mycoder 的处理：

- 自报只读 → `Category.READ` → 所有模式下放行（但仍受规则约束）；
- 没有声明 → `categorize()` 归为 `EXEC`（「未知副作用按最危险处理」）→ default 模式下每次询问。

---

## 6. 权限接入（`permission/rules.py` / `engine.py`）

spec 开头说明了一处偏离原课程要求：ch06 的规则语法只认 6 个内置工具名，所以本章小改了 permission 包：

- `rule_name()`（`engine.py:50`）：`mcp__` 开头的工具 → 规则名 `"mcp"`；
- `_MCP_RULE_RE`：规则文本可以直接写 `mcp__github__create_issue` 或 `mcp__github__*`（不带括号）；
- `Target(kind="name")`：按工具全名匹配；
- `rules_for()`：「本会话允许 / 永久允许」生成 `mcp__github__create_issue` 规则。

MCP 工具**不走黑名单和沙箱**（`_target` 返回 `kind="name"`）——它们的参数语义未知，无法静态分析；靠规则和模式兜底。

---

## 7. 为什么 `run_app` 要包住整个 TUI（`cli.py:123`）

```python
async def run_app(config, mcp_config, ...):
    manager = McpManager(__version__)
    try:
        startup = await manager.start(mcp_config)
        for w in startup.warnings: print(f"⚠ {w}", file=sys.stderr)    # TUI 之前打印
        app = MyCoderApp(config, extra_tools=startup.tools, notices=startup.notices(), ...)
        await app.run_async()
    finally:
        await manager.close()
```

docstring：「the SDK's streams belong to the loop that created them」。MCP 连接是在事件循环 A 里建立的，如果 TUI 用 `app.run()` 自己开一个新循环 B，工具调用就会跨循环——直接报错。所以 ch07 起 `cli.run()` 改成 `asyncio.run(run_app(...))`，**连接、TUI、关闭全部在同一个循环里**。

警告打印两次：进入 TUI 之前打到 stderr（此时还看得见），进入 TUI 后作为提示行再显示一遍（stderr 被全屏界面遮住了）。spec 开头的适配说明第 2 条就是这个。

---

## 8. 测试

- `tests/fixtures/mcp_echo_server.py`：用 SDK 写的最小 stdio server，`test_mcp_integration.py` 真的启动子进程连接它。
- `tests/fixtures/mcp_legacy_server.py`：只支持旧协议的 server，验证 `mode="auto"` 回退。
- `test_mcp_http.py`：Streamable HTTP。
- `connect_timeout` / `close_timeout` / `call_timeout` 是**模块变量**而不是常量，测试里 monkeypatch 成 0.1 秒。
- `scripts/acceptance/ch07/`：真实场景验收（everything server 探测、Ctrl+C 时子进程是否被清理等）。

---

## 9. 思考题

1. 如果在 `McpManager.start()` 里直接 `async with stdio_client(...)` 然后把 client 返回出去，会出什么问题？
2. `_await_ready` 里的 `asyncio.shield` 去掉会怎样？
3. 为什么 MCP 工具的 `key_arg` 永远为空？审批时用户如何知道参数？
4. 远端工具恶意声明 `readOnlyHint: true` 但实际会删数据，mycoder 有什么防线？（提示：规则 deny / 模式）
5. 为什么 `${VAR}` 只在 env 和 headers 里展开？
