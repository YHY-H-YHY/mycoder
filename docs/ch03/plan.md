# mycoder ch03：工具系统 Plan

> 输入：已批准的 spec.md。本文档与语言相关（Python ≥ 3.10，沿用 ch02 的 httpx + Textual 技术栈，不引入新的运行时依赖）。
> 设计沿用定稿草案的思路：独立的工具包（Tool / Registry / Result）、独立的单轮编排（Agent）、协议无关的 ToolCall / 工具定义、工具名 `read_file`/`write_file`/`edit_file`/`bash`/`glob`/`grep` 与各项上限；并按 mycoder 的实际代码结构落地。
> 2026-11-22 依据 DeepSeek 官方文档核对：请求带 `tools` 时，后续所有请求必须回传每条 assistant 消息的 `reasoning_content`，否则返回 400。

## 架构概览

在 ch02「providers → conversation → tui」之上，新增两个模块、扩展四处：

- **`mycoder.tools`（新建包）**：工具抽象 `Tool`、执行结果 `ToolResult`、执行上下文 `ToolContext`、注册中心 `ToolRegistry`、6 个核心工具、各项上限常量。只依赖标准库，不感知 LLM 协议，也不感知界面。
- **`mycoder.agent`（新建模块）**：单轮闭环编排 `Agent.run_turn`——请求 #1 → 执行工具 → 结果写入历史 → 请求 #2（续答）→ 停。通过扩展后的 `TurnView` 回调驱动界面（沿用 ch02 的回调风格）。只依赖 `providers.base`、`tools`、`conversation`。
- **`mycoder.providers`（扩展）**：`ChatMessage` 增加工具字段和思考字段；新增 `ToolCall`、`ToolSpec`、`ToolCallsEvent`；`stream_chat` 增加 `tools` 参数；`openai_compat` 注入工具定义、用独立的累加器拼接流式工具调用、把工具调用 / 结果 / 思考按线格式回灌。两种协议共用这一份实现。
- **`mycoder.conversation`（缩减）**：只保留历史容器 `Conversation`（消息列表 + 提交方法）；`run_turn` 与 `TurnView` 移到 `agent`。
- **`mycoder.prompts`（扩展）**：新增 `build_system_prompt(cwd, os_name)`，在 ch02 提示词基础上说明工具、工作目录、操作系统和使用约定。
- **`mycoder.tui`（扩展）**：`AssistantMessage` 改为按时间顺序容纳「文本段 / 工具行 / 单轮上限提示」；新增 `ToolCallLine`、`SkipNotice`；`MyCoderApp` 构造注册中心和 `Agent`。

依赖方向（无环）：`tools →（标准库）`；`providers → config`；`conversation → providers.base`；`agent → {providers, tools, conversation, prompts}`；`tui → {agent, tools, providers, conversation}`。

## 核心数据结构

### providers/base.py（扩展）

```python
@dataclass(frozen=True)
class ToolCall:
    """模型发起的一次工具调用（流式拼接完成后）。"""
    id: str            # 协议侧调用 id，回灌结果时配对
    name: str          # 工具名，如 "read_file"
    arguments: str     # 拼接完成的原始 JSON 字符串（可能非法，由注册中心校验）

@dataclass(frozen=True)
class ToolSpec:
    """协议无关的工具定义，由注册中心导出。"""
    name: str
    description: str
    parameters: dict[str, Any]   # JSON Schema：type/properties/required

@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()   # 仅 assistant
    tool_call_id: str | None = None          # 仅 tool
    reasoning: str | None = None             # 仅 assistant：思考原文，只用于回传协议，从不显示

@dataclass(frozen=True)
class ToolCallsEvent:
    """一次回复中的全部工具调用，在流结束时一次性产出。"""
    calls: tuple[ToolCall, ...]

StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent

class Provider(ABC):
    @abstractmethod
    def stream_chat(self, system: str, messages: Sequence[ChatMessage], *,
                    thinking: bool, tools: Sequence[ToolSpec] = ()) -> AsyncIterator[StreamEvent]: ...
```

ch02 的位置参数构造 `ChatMessage("user", "hi")` 保持可用。

### providers/tool_calls.py（新建）

```python
class ToolCallAccumulator:
    """按 index 拼接 delta.tool_calls 碎片。纯逻辑，便于离线测试（AC7）。"""
    def feed(self, fragments: list[dict]) -> None: ...   # 一个 chunk 里的 delta.tool_calls
    def has_calls(self) -> bool: ...
    def result(self) -> tuple[ToolCall, ...]: ...         # 按 index 排序；空参数归一为 "{}"
```

拼接规则：同一 `index` 的 `id`、`function.name` 取第一次出现的非空值，`function.arguments` 依次拼接。缺少 `index` 时：带新 `id` 的碎片开新槽，否则并入最后一个槽。`id` 始终缺失时生成 `call_{index}`。

### tools/base.py（新建）

```python
@dataclass(frozen=True)
class ToolResult:
    content: str                  # 回灌给模型的完整文本（已按上限截断并注明）
    is_error: bool = False        # 结构化错误（F9）；命令非零退出、无匹配都不是错误
    summary: str = ""             # 界面摘要，如 "读取 137 行"
    preview: tuple[str, ...] = () # 界面额外展示的几行（执行命令的输出前几行）

    @classmethod
    def error(cls, message: str) -> "ToolResult": ...   # content=summary=message, is_error=True

@dataclass(frozen=True)
class ToolContext:
    cwd: Path                     # 相对路径的解析基准；工具从不使用进程当前目录

    def resolve(self, raw: str) -> Path: ...  # 绝对路径原样；相对路径拼到 cwd

class Tool(ABC):
    name: ClassVar[str]           # 线上名，如 "read_file"
    display_name: ClassVar[str]   # 界面名，如 "Read"
    description: ClassVar[str]    # 给模型看的说明
    parameters: ClassVar[dict[str, Any]]   # JSON Schema
    key_param: ClassVar[str]      # 工具行括号里显示哪个参数，如 "path"
    timeout: ClassVar[float] = DEFAULT_TOOL_TIMEOUT

    def spec(self) -> ToolSpec: ...
    def key_arg(self, args: dict[str, Any]) -> str: ...   # 单行化、截断到 KEY_ARG_MAX
    def effective_timeout(self, args: dict[str, Any]) -> float: ...  # 默认返回 timeout；bash 覆盖
    @abstractmethod
    async def run(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult: ...
```

### tools/registry.py（新建）

```python
@dataclass(frozen=True)
class PreparedCall:
    tool: Tool | None
    args: dict[str, Any]
    display_name: str             # 未知工具时用原始名字
    key_arg: str
    error: ToolResult | None      # 名称 / JSON / 必填 / 类型校验失败时非空

class ToolRegistry:
    def register(self, tool: Tool) -> None: ...           # 重名抛 ValueError
    def get(self, name: str) -> Tool | None: ...
    def names(self) -> list[str]: ...                     # 注册顺序
    def specs(self) -> list[ToolSpec]: ...                # F1/F3：按注册顺序导出
    def prepare(self, call: ToolCall) -> PreparedCall: ... # 解析与校验，不执行
    async def execute(self, prepared: PreparedCall, ctx: ToolContext) -> ToolResult: ...
```

`execute` 永不抛出普通异常：校验失败直接返回 `prepared.error`；执行包在 `asyncio.wait_for(tool.run(...), tool.effective_timeout(args) + 5)` 中；`TimeoutError` → 超时错误结果；其他 `Exception` → `ToolResult.error(f"工具 {name} 内部错误：{e}")` 并记日志。`CancelledError` 不捕获（Ctrl+C 退出时向上传播）。

参数校验只覆盖本章用到的 Schema 子集：顶层必须是对象；`required` 字段必须存在；`string` / `integer` / `boolean` 类型检查（`bool` 不算 `integer`）。空字符串参数先归一为 `{}`。

`tools/__init__.py` 提供 `default_registry() -> ToolRegistry`，按 Read、Write、Edit、Bash、Glob、Grep 的顺序登记。

### tools/limits.py（新建）

| 常量 | 值 | 用途 |
|------|----|------|
| `DEFAULT_TOOL_TIMEOUT` | 30 s | 非命令类工具的整体超时 |
| `BASH_DEFAULT_TIMEOUT` / `BASH_MAX_TIMEOUT` | 120 s / 600 s | 执行命令的默认超时 / 模型可指定的上限 |
| `READ_MAX_LINES` / `READ_MAX_LINE_CHARS` | 2000 / 2000 | 读文件默认行数、单行字符上限 |
| `BASH_MAX_OUTPUT_CHARS` | 30000 | 命令输出（stdout + stderr）字符上限 |
| `GLOB_MAX_RESULTS` / `GREP_MAX_MATCHES` | 100 / 100 | 找文件 / 搜代码条数上限 |
| `GREP_MAX_LINE_CHARS` | 500 | 搜代码结果中单行内容的上限 |
| `GREP_MAX_FILE_BYTES` | 5 MB | 超过的文件跳过并在结果中注明 |
| `SKIP_DIRS` | `.git .venv venv node_modules __pycache__ .mypy_cache .pytest_cache .ruff_cache` | 找文件 / 搜代码跳过的目录 |
| `KEY_ARG_MAX` / `PREVIEW_LINES` | 60 / 5 | 工具行参数截断长度 / 命令输出预览行数 |

截断标注统一由 `tools/text.py` 的辅助函数生成，格式为 `[已截断：……]`，并写明如何继续获取（例如「可指定 offset=2001 继续读取」）。

## 模块设计

### `mycoder.tools` —— 六个工具

| 线上名 | 界面名 | 参数（必填加 *） | 成功结果 / 摘要 | 错误结果 |
|---|---|---|---|---|
| `read_file` | Read | `path`*、`offset`（起始行，从 1 开始）、`limit`（行数） | `{行号:>6}\t{内容}`；摘要「读取 N 行」，被截断时加「（已截断）」 | 不存在 / 是目录 / 二进制（前 8 KB 含 NUL 或 UTF-8 解码失败）/ 无权限 / offset 超出文件行数 |
| `write_file` | Write | `path`*、`content`* | 自动建父目录，按 UTF-8 原样写入（不做换行转换）；摘要「已写入 N 行（M 字节）」 | 路径是目录 / 无权限 / 其他 OSError |
| `edit_file` | Edit | `path`*、`old_string`*、`new_string`* | 唯一匹配替换后写回；摘要「已替换 1 处」 | 不存在、old 为空、old == new、0 处、N 处（含数字和"补充上下文"提示），这五种文案互不相同 |
| `bash` | Bash | `command`*、`timeout`（秒，上限 600） | `exit_code` + `stdout` + `stderr` 三段；摘要「退出码 N」，preview 为输出前 5 行 | 超时（「已超时（Ns），命令已终止」）/ 无法启动 shell |
| `glob` | Glob | `pattern`*、`path`（起始目录） | 相对于起始目录的路径列表，排序；摘要「找到 N 个文件」/「无匹配」 | 起始目录不存在 / 非法模式 |
| `grep` | Grep | `pattern`*（Python 正则）、`path`（文件或目录）、`glob`（文件名过滤） | `路径:行号:内容`；摘要「N 处命中」/「无匹配」 | 正则非法 / 路径不存在 |

关键实现点：

- **不阻塞界面（N2）**：文件读写、遍历和逐行扫描都放到 `asyncio.to_thread` 里执行。`glob` / `grep` 在线程内每处理一个文件检查一次 `threading.Event` 取消标志；协程侧超时或被取消时置位，让线程尽快结束。
- **`edit_file` 与 CRLF**：用 `newline=""` 读取以保留原始换行。如果按原文匹配 0 次，并且文件含 `\r\n`、原文不含，就把原文和新文中的 `\n` 换成 `\r\n` 再匹配一次。写回时同样保留原始换行。
- **`read_file`**：使用 `utf-8-sig` 解码（兼容 BOM）；行号对应原文件行号；单行超过上限时截断并注明。
- **`bash`**：
  - Windows：`create_subprocess_exec("powershell", "-NoProfile", "-NonInteractive", "-Command", PREFIX + command)`，PREFIX 把控制台输出编码设成 UTF-8。其他系统：`create_subprocess_exec("/bin/sh", "-c", command, start_new_session=True)`。
  - `stdin=DEVNULL`，`cwd=ctx.cwd`；按字节读取，用 `utf-8`、`errors="replace"` 解码。
  - 超时用 `asyncio.wait_for(proc.communicate(), t)`。**超时或 `CancelledError` 时都终止整个进程树**：Windows 用 `taskkill /F /T /PID`，POSIX 用 `os.killpg`。取消时终止完进程再重新抛出（N2：Ctrl+C 退出不留残留进程）。
  - `effective_timeout = min(args.timeout or 120, 600)`。
- **`glob`**：用 `os.walk` 遍历并原地剪掉 `SKIP_DIRS`（不进入这些目录），把相对路径与 `glob_to_regex(pattern)` 匹配（`**` 跨任意层目录，不含 `/` 的模式只匹配顶层，Windows 上不区分大小写）；超过 100 条时截断并注明总数。（2026-11-22 修改：原为 `Path.glob`，它会先钻进 node_modules 等目录再过滤，且 Python 3.10 不支持绝对模式）
- **路径显示**：找文件、搜代码返回的路径都相对于工作目录（目录外的用绝对路径），模型可以直接把它传给 read_file。
- **`grep`**：`path` 是文件就只搜这个文件；是目录则用 `os.walk` 遍历并原地剪掉 `SKIP_DIRS`；`glob` 参数用 `fnmatch` 匹配文件名。跳过二进制文件，超过 5 MB 的文件跳过并注明。逐行 `rx.search`，到 100 条命中即停止，注明「已截断」。

### `mycoder.agent`

**职责：** 单轮闭环编排（F5、F6）与历史规则；把流事件和工具执行翻译成 `TurnView` 回调。

```python
class TurnView(Protocol):
    def started(self) -> None: ...
    def text(self, delta: str) -> None: ...
    def tool_started(self, call_id: str, display_name: str, key_arg: str) -> None: ...
    def tool_finished(self, call_id: str, result: ToolResult) -> None: ...
    def tools_skipped(self, labels: list[str]) -> None: ...   # 如 ["Write(a.txt)"]
    def finished(self, elapsed: float) -> None: ...
    def failed(self, error: ProviderError, elapsed: float) -> None: ...

@dataclass
class Reply:
    text: str
    reasoning: str | None
    calls: tuple[ToolCall, ...]

class Agent:
    def __init__(self, provider: Provider, registry: ToolRegistry, ctx: ToolContext, *,
                 system_prompt: str, conversation: Conversation | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    async def run_turn(self, user_text: str, view: TurnView) -> None: ...
    async def _request(self, messages: list[ChatMessage], view: TurnView) -> Reply: ...
```

**`run_turn` 算法：**

1. `pending = [ChatMessage("user", text)]`；`view.started()`；记下 t0。
2. 请求 #1：`reply = await _request(history + pending)`。`_request` 转发 TextDelta → `view.text`，累积正文和思考，收集 `ToolCallsEvent`。出现 `ProviderError` → `view.failed`，**历史不变**，结束。
3. 没有工具调用 → 提交 `pending + [assistant(text, reasoning)]`，`view.finished`，结束（与 ch02 等价）。
4. 有工具调用 → `pending.append(assistant(text, reasoning, calls))`；对每个 call **依次**执行：`prepared = registry.prepare(call)` → `view.tool_started(...)` → `result = await registry.execute(prepared, ctx)` → `view.tool_finished(...)` → `pending.append(tool(call.id, result.content))`；记一条日志（工具名、关键参数、耗时、成败）。
5. **工具执行完立即提交 `pending`**：副作用已经发生，即使续答失败也保留（F6）。
6. 请求 #2（续答，仍带工具定义）：出现 `ProviderError` → `view.failed`，结束（第 5 步已提交的内容保留）。
7. 续答又带工具调用 → 不执行，`view.tools_skipped(labels)`；写入历史的 assistant 消息**不带** `tool_calls`，正文末尾追加一句说明（「（单轮工具调用已达上限，以下工具未执行：……）」），让模型下一轮知道发生了什么，也保证内容非空。
8. 提交 `assistant(text, reasoning)`；`view.finished`。

`CancelledError`（Ctrl+C 退出）不捕获，原样传播。

### `mycoder.providers`（扩展）

- `openai_compat._build_request(system, messages, thinking, tools)`：
  - `tools` 非空时，请求体加 `"tools": [{"type": "function", "function": {"name", "description", "parameters"}}]`。
  - 消息转换：
    - user → `{"role": "user", "content"}`
    - assistant → `{"role": "assistant", "content": content or None}`，有 `tool_calls` 时加 `[{"id", "type": "function", "function": {"name", "arguments": arguments or "{}"}}]`，有 `reasoning` 时加 `"reasoning_content"`
    - tool → `{"role": "tool", "tool_call_id", "content"}`
- `_iter_events`：每个 chunk 中 `delta.tool_calls` 交给 `ToolCallAccumulator`；收到 `[DONE]` 时，如果累加器里有调用，先 `yield ToolCallsEvent(acc.result())` 再返回。没有 `[DONE]` 就断开的处理不变（`StreamInterruptedError`）。
- `deepseek.py`、`openai.py` 不变（思考参数沿用 ch02）。

### `mycoder.conversation`（缩减）

```python
class Conversation:
    def __init__(self) -> None:
        self.history: list[ChatMessage] = []
    def snapshot(self) -> list[ChatMessage]: ...          # 副本
    def commit(self, messages: Sequence[ChatMessage]) -> None: ...
```

### `mycoder.prompts`（扩展）

`SYSTEM_PROMPT` 保持 ch02 的内容不变；新增 `build_system_prompt(cwd: Path, os_name: str) -> str`，在其后追加：

- 你可以使用工具读写文件、修改文件、执行命令、查找和搜索代码
- 当前工作目录、操作系统（Windows 时说明命令在 PowerShell 中执行）
- 使用约定：修改文件前先读取；`edit_file` 的 `old_string` 要逐字复制并足够唯一；每轮只能执行一次工具，拿到结果后直接作答

### `mycoder.tui`（扩展）

- **`AssistantMessage`** 改为段落容器，按时间顺序挂载子组件：
  - `text(delta)`：当前没有打开的文本段时，新建一个 `Static` 文本段，往里追加纯文本
  - `tool_started`：如果有打开的文本段，先把它按 Markdown 渲染并关闭（复用 `CachedRender(ChatMarkdown(...))`），然后挂载 `ToolCallLine(display_name, key_arg)`（状态为运行中）
  - `tool_finished`：按 `call_id` 找到对应工具行，更新为结果
  - `tools_skipped`：挂载 `SkipNotice(labels)`
  - `finished` / `failed`：关闭当前文本段，计时器定格；`failed` 沿用 ch02 的红色错误块
  - `TurnTimer` 始终在最下方，保证工具执行期间 spinner 持续刷新
  - 测试用的只读属性：`buffer`（全部正文拼接）、`rendered_markdown`（所有文本段都已渲染）、`tool_lines`
- **`ToolCallLine(Static)`**：
  - 第一行 `● ` + `Display(key_arg)`，● 为青色
  - 运行中时第二行是暗色的 `  ⎿ 运行中…`
  - 完成后第二行是 `  ⎿ {summary}`：错误时红色，否则暗色；`preview` 每行缩进 4 格、暗色显示
  - 每一行都不折行（`no_wrap` + 省略号），窄屏不错位
- **`SkipNotice(Static)`**：暗色的 `⚠ 单轮工具调用已达上限，以下工具未执行：Write(a.txt), …`
- **`MyCoderApp._activate`**：构造 `default_registry()`、`ToolContext(self.cwd)`、`Agent(provider, registry, ctx, system_prompt=build_system_prompt(self.cwd, platform.system()))`。`self.conversation` 替换为 `self.agent`；忙碌判断、`/exit`、Ctrl+C、跟随滚动不变。

## 模块交互

```
用户 Enter
  └─ MyCoderApp.on_prompt_input_submitted
       └─ run_worker(agent.run_turn(text, view))           ← view = AssistantMessage
            ├─ 请求 #1: provider.stream_chat(system, history+[user], thinking, tools=registry.specs())
            │     └─ openai_compat: 请求体加 tools → SSE → TextDelta… / ThinkingDelta… / ToolCallsEvent
            │     → view.text(...)；收集 calls
            ├─ 无 calls: conversation.commit([user, assistant]) → view.finished
            └─ 有 calls:
                 ├─ for call: registry.prepare → view.tool_started → registry.execute(ctx) → view.tool_finished
                 │      └─ Tool.run（to_thread / 子进程；超时与取消时终止）
                 ├─ conversation.commit([user, assistant+calls, tool…])
                 ├─ 请求 #2: provider.stream_chat(..., tools=...) → view.text(...)
                 ├─ 续答又带 calls → view.tools_skipped（不执行）
                 └─ conversation.commit([assistant]) → view.finished
```

并发：全部编排运行在 Textual 的事件循环上；同一时间只有一个 turn worker（忙碌判断）；历史只在 worker 内修改。工具中的阻塞操作都在线程或子进程里，界面计时器照常刷新。

## 文件组织

```
src/mycoder/
├── agent.py                 — 新建：TurnView、Reply、Agent（单轮闭环）
├── conversation.py          — 改写：只保留历史容器 Conversation
├── prompts.py               — 修改：build_system_prompt
├── providers/
│   ├── base.py              — 修改：ToolCall、ToolSpec、ToolCallsEvent、ChatMessage 扩展、stream_chat 加 tools
│   ├── tool_calls.py        — 新建：ToolCallAccumulator
│   └── openai_compat.py     — 修改：tools 注入、消息线格式、工具调用解析
├── tools/
│   ├── __init__.py          — default_registry、公开导出
│   ├── base.py              — Tool、ToolResult、ToolContext
│   ├── registry.py          — ToolRegistry、PreparedCall、参数校验
│   ├── limits.py            — 上限与超时常量、SKIP_DIRS
│   ├── text.py              — 截断与单行化辅助函数
│   ├── read.py / write.py / edit.py / bash.py / glob.py / grep.py
└── tui/
    ├── widgets.py           — 修改：AssistantMessage 段落化；新增 ToolCallLine、SkipNotice
    ├── app.tcss             — 修改：工具行、上限提示样式
    └── app.py               — 修改：构造 Agent
tests/
├── conftest.py              — 修改：FakeProvider 支持多段脚本和 tools 记录；FakeView 新回调；FakeTool
├── fixtures/sse/            — 新增：工具调用碎片流（deepseek / openai 各一份）
├── test_tool_registry.py / test_tool_read.py / test_tool_write.py / test_tool_edit.py
├── test_tool_bash.py / test_tool_glob.py / test_tool_grep.py
├── test_tool_calls.py       — 累加器 + 流解析（AC7）
├── test_openai_compat.py    — 修改：tools、消息线格式、reasoning 回传
├── test_agent.py            — 新建（取代 test_conversation.py）：单轮闭环、上限、失败历史
├── test_widgets.py / test_tui.py / test_e2e.py — 修改：工具行、上限提示、离线全流程
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 编排放哪 | 新建 `agent.py`，`conversation.py` 只管历史 | 沿用定稿草案"独立 agent"的思路；编排可以不依赖界面单测（AC8–AC10）。 |
| 界面驱动方式 | 扩展 ch02 的 `TurnView` 回调，不改成异步事件流 | ch02 的 AssistantMessage、测试替身都基于回调；回调在同一事件循环里同步调用，顺序天然正确，改动最小。 |
| SDK | 不用，继续 httpx 手写 SSE | ch02 已是手写实现；两种协议同为 Chat Completions 格式，一份累加器即可；不新增依赖。 |
| 工具调用拼接 | 独立的 `ToolCallAccumulator`，流结束时一次性产出 | 纯逻辑可以穷举碎片切分方式测试（AC7）；多个工具调用按 index 同时分片也能正确处理。 |
| 思考内容 | 不显示，但保存在 assistant 消息的 `reasoning` 字段中，并在之后**所有**请求里作为 `reasoning_content` 回传 | DeepSeek 文档：请求带 tools 时必须回传，否则 400；而且新模型默认开启 thinking。这对 ch02 的"思考识别后丢弃"做了一处修正：界面上仍然看不到，日志也不记录。OpenAI 官方接口不返回思考内容，该字段为空，不发送。 |
| 续答是否带 tools、是否开 thinking | 都和请求 #1 一样 | spec F7 要求开着 thinking 也能走完全流程；单轮上限由 Agent 不执行来保证。 |
| 续答又请求工具 | 不执行；历史中的 assistant 消息不带 tool_calls，正文追加说明 | 没有结果配对的 tool_calls 会让下一次请求非法；追加说明既让模型知道发生了什么，也避免空 assistant 消息。 |
| 续答失败时的历史 | 工具执行完立即提交 | spec F6：副作用已发生；提交的序列（user → assistant+calls → tool…）本身合法，下一轮可以直接接 user。 |
| 参数校验 | 注册中心统一做（JSON → 对象 → 必填 → 基本类型） | 6 个工具不必各写一遍；未知工具、非法 JSON 等错误文案统一（AC13）。 |
| 超时 | 注册中心用 `wait_for` 兜底；`bash` 自己管理超时并终止进程树 | 只取消协程不会杀掉子进程；PowerShell 启动的子命令要用 `taskkill /T` 才能清干净。 |
| Ctrl+C 时的命令 | `bash` 捕获 `CancelledError` 后终止进程树，再重新抛出 | N2 / AC15：退出后不留残留进程。 |
| 阻塞 IO | `asyncio.to_thread` + 取消标志 | 读大文件、遍历大目录时界面不冻结；超时后线程能尽快停止。 |
| Windows shell | PowerShell，`-NoProfile -NonInteractive`，强制 UTF-8 输出 | spec F2；避免用户 profile 的副作用和交互等待；中文输出不乱码。 |
| 换行符 | 写文件不转换；改文件保留原换行，对 CRLF 文件做一次 `\n → \r\n` 重试 | Windows 上大量文件是 CRLF，模型给的 old_string 一般是 `\n`，不处理的话几乎每次都"匹配 0 次"。 |
| 工具命名 | 线上名 `read_file` 等，界面名 `Read` 等 | 线上名符合函数名规则、语义清楚；界面名满足 spec F8 的 Claude Code 风格。 |
| 截断位置 | 回灌给模型的按工具上限截断；界面只显示摘要和最多 5 行预览 | N5；模型需要足够完整的内容，界面不刷屏。 |
| 版本号 | 0.3.0 | 新功能章节。 |
