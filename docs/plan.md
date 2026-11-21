# mycoder 阶段一：流式多轮对话 Plan

> 输入：已批准的 spec.md。本文档定义架构、核心接口与数据结构、模块交互和技术决策。
> 语言：Python 3.10+。

## 架构概览

整体分四层，依赖方向自上而下，下层不知道上层存在：

```
┌────────────────────────────────────────────────────────────┐
│ 入口层  cli.py                                             │
│   参数解析、加载配置、选择会话和供应商、启动 App            │
├────────────────────────────────────────────────────────────┤
│ 交互层  app.py + ui/ + commands.py                         │
│   输入行、流式渲染、历史回放、会话选择器、斜杠命令          │
├────────────────────────────────────────────────────────────┤
│ 会话层  conversation.py + session.py                       │
│   一轮对话的编排（流式、中断、错误、写历史）、会话持久化    │
├────────────────────────────────────────────────────────────┤
│ 供应商层  providers/                                       │
│   统一接口 Provider、协议登记表、SSE 解析、错误分类、        │
│   OpenAI 兼容实现（openai / deepseek 两个协议）            │
├────────────────────────────────────────────────────────────┤
│ 基础  config.py（配置）· paths.py（目录）· logging_setup.py │
└────────────────────────────────────────────────────────────┘
```

- **供应商层**：对上只暴露「给我消息列表和 thinking 开关，我返回一串流事件」。HTTP、SSE、各家参数差异、HTTP 错误码都在这一层消化，上层只看到 `ThinkingDelta` / `TextDelta` 事件和 `ProviderError` 异常。
- **会话层**：`Conversation` 负责一轮对话从发送到写入历史的完整生命周期，包括中断和失败时历史怎么处理。它通过 `TurnView` 协议通知界面，不依赖任何终端库，所以可以离线测试。`SessionStore` 负责会话文件的原子保存、加载和列出。
- **交互层**：`App` 是主循环，读入一行输入后分给斜杠命令或 `Conversation`。`ui/` 用 prompt_toolkit 处理输入，用 rich 渲染输出。
- **入口层**：`cli.main()` 处理启动参数、配置错误和会话选择，然后 `asyncio.run(App.run())`。

## spec 需求归属

| 需求 | 归属模块 |
|------|----------|
| F1 配置加载 | `config.py` |
| F2 启动与供应商选择 | `cli.py`、`ui/transcript.py`（欢迎信息） |
| F3 输入 | `ui/input.py` |
| F4 流式输出 | `providers/*`（产生事件）、`ui/stream_view.py`（渲染） |
| F5 多轮对话 | `conversation.py` |
| F6 扩展思考 | `providers/openai_compat.py` 等（请求参数、解析思考增量）、`conversation.py`（计时）、`ui/stream_view.py`（显示和收起） |
| F7 斜杠命令 | `commands.py` |
| F8 会话保存与恢复 | `session.py`、`cli.py`、`ui/picker.py`、`ui/transcript.py` |
| F9 中断与退出 | `app.py`（SIGINT → 取消任务）、`conversation.py`（中断时历史怎么处理）、`ui/input.py` |
| F10 错误处理 | `providers/errors.py`（分类）、`conversation.py`（不写历史）、`ui/stream_view.py`（提示） |
| N1 实时性 | `ui/stream_view.py`（每个增量都立即刷新；已完成的段落固定输出） |
| N2 可扩展 | `providers/registry.py` |
| N3 依赖约束 | 只用 httpx 做通用 HTTP；SSE 解析在 `providers/sse.py` 中自己实现 |
| N4 密钥安全 | `config.mask_key`、`logging_setup.RedactingFilter`、`providers/errors.py`（脱敏）、会话文件不含配置 |
| N5 平台兼容 | prompt_toolkit + rich（都支持 Windows）；Ctrl+C 用 `signal.signal` + `call_soon_threadsafe` 处理（Windows 可用） |
| N6 数据可靠 | `session.py`（临时文件 + `os.replace`；读取失败跳过） |
| N7 安装与启动 | `pyproject.toml` 的 `[project.scripts]` |
| N8 可离线测试 | Provider 接收外部传入的 `httpx.AsyncClient`，测试时注入 `httpx.MockTransport` |

## 核心数据结构

### ProviderConfig（config.py）

```python
@dataclass(frozen=True)
class ProviderConfig:
    name: str            # 唯一标识
    protocol: str        # 协议名，必须已登记，如 "openai" / "deepseek"
    model: str
    base_url: str        # 已去掉末尾的 "/"
    api_key: str         # 已展开环境变量后的明文，只在内存中保留
    thinking: bool = False

    def masked_key(self) -> str: ...   # 返回 mask_key(self.api_key)
```

### AppConfig（config.py）

```python
@dataclass(frozen=True)
class AppConfig:
    default: str
    providers: dict[str, ProviderConfig]   # 按 name 索引，保留配置文件里的顺序

    def get(self, name: str) -> ProviderConfig | None: ...
    def names(self) -> list[str]: ...
    def secrets(self) -> list[str]: ...    # 所有 api_key 明文，用于日志脱敏
```

### ChatMessage（providers/base.py）—— 发给模型的消息

```python
@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str
```

### 流事件（providers/base.py）

```python
@dataclass(frozen=True)
class ThinkingDelta:
    text: str

@dataclass(frozen=True)
class TextDelta:
    text: str

StreamEvent = ThinkingDelta | TextDelta
```

流正常结束（收到 `[DONE]`）表现为异步迭代器自然耗尽，不需要单独的结束事件。

### Provider 抽象（providers/base.py）

```python
class Provider(ABC):
    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None: ...

    @property
    def config(self) -> ProviderConfig: ...

    @abstractmethod
    def stream_chat(
        self, messages: Sequence[ChatMessage], *, thinking: bool
    ) -> AsyncIterator[StreamEvent]:
        """发起一次流式请求，逐个产出事件。
        失败时抛出 ProviderError 的某个子类；调用方取消任务时会关闭连接。"""
```

Provider 不持有 client 的生命周期，client 由 App 统一创建和关闭，切换供应商时共用同一个 client。

### 协议登记表（providers/registry.py）

```python
ProviderFactory = Callable[[ProviderConfig, httpx.AsyncClient], Provider]

def register_protocol(name: str, factory: ProviderFactory) -> None: ...
def available_protocols() -> list[str]: ...
def create_provider(config: ProviderConfig, client: httpx.AsyncClient) -> Provider: ...
```

`providers/__init__.py` 在导入时登记内置的 `openai`、`deepseek` 两个协议。新增协议 = 新建一个文件 + 加一行 `register_protocol`（满足 N2）。

### 错误分类（providers/errors.py）

```python
class ProviderError(Exception):
    title: ClassVar[str]          # 给用户看的分类标题
    hint: ClassVar[str]           # 建议操作
    def __init__(self, detail: str, status: int | None = None): ...

class AuthError(ProviderError)              # 401 / 403        「认证失败」     提示检查 api_key
class NotFoundError(ProviderError)          # 404；或 400 且消息提到 model   「模型或地址不存在」
class RateLimitError(ProviderError)         # 429              「请求被限流」
class ServerError(ProviderError)            # 5xx              「服务端错误」
class BadRequestError(ProviderError)        # 其他 4xx（如上下文超长）「请求被拒绝」，附上服务端原文
class NetworkError(ProviderError)           # 连接失败、DNS 失败、连接超时、首字节前读取超时  「网络不可达」
class StreamInterruptedError(ProviderError) # 200 之后连接断开 / 没收到 [DONE] / 流中出现 error 对象  「回复中途断开」
```

`detail` 在构造时会把已知的 api_key 明文替换成掩码（`redact(text, secrets)`），保证错误信息里不出现密钥（N4）。

### SSE 事件（providers/sse.py）

```python
@dataclass(frozen=True)
class SSEEvent:
    event: str | None
    data: str

async def iter_sse(lines: AsyncIterator[str]) -> AsyncIterator[SSEEvent]:
    """按 WHATWG 规范解析：多行 data 用 \n 拼接；空行触发派发；
    以 ':' 开头的注释行（如 DeepSeek 的 ': keep-alive'）忽略；event/id/retry 字段解析后忽略 id/retry；
    兼容 \r\n；流结束时如有未派发的 data 也派发出去。"""
```

### 会话数据（session.py）

```python
@dataclass
class SessionMessage:
    role: Literal["user", "assistant"]
    content: str
    thinking_seconds: float | None = None   # 只有助手消息才有；没开思考时为 None
    interrupted: bool = False               # 只有助手消息才有

@dataclass
class Session:
    id: str                    # 形如 "20261121-153012-a1b2"，同时也是文件名
    provider: str              # 最近一次保存时使用的供应商名
    created_at: datetime
    updated_at: datetime
    messages: list[SessionMessage]

    def to_chat_messages(self) -> list[ChatMessage]: ...   # 只取 role 和 content
    def summary(self, width: int = 30) -> str: ...          # 第一条用户消息的摘要，换行替换成空格

@dataclass(frozen=True)
class SessionInfo:             # 列表展示用
    session: Session
    path: Path

class SessionStore:
    def __init__(self, directory: Path) -> None: ...         # 目录不存在时自动创建
    def new_session(self, provider: str) -> Session: ...     # 只在内存中创建，不落盘
    def save(self, session: Session) -> None: ...            # 原子写入
    def list_recent(self, limit: int = 20) -> tuple[list[SessionInfo], list[str]]:
        """返回按 updated_at 倒序排列的可用会话，以及读取失败的文件名（用于提示）"""
    def latest(self) -> tuple[Session | None, list[str]]: ...  # 最新的一个可用会话；损坏的文件跳过
```

会话文件格式（JSON，UTF-8）：

```json
{
  "version": 1,
  "id": "20261121-153012-a1b2",
  "provider": "deepseek",
  "created_at": "2026-11-21T15:30:12+08:00",
  "updated_at": "2026-11-21T15:32:40+08:00",
  "messages": [
    {"role": "user", "content": "我叫小明"},
    {"role": "assistant", "content": "你好小明！", "thinking_seconds": 3.2, "interrupted": false}
  ]
}
```

文件里不写 api_key、model、base_url，只写供应商名（N4）。

### TurnView 协议（conversation.py）—— 会话层对界面的回调

```python
class TurnView(Protocol):
    def start(self, *, thinking: bool) -> None: ...         # 请求已发出，显示等待指示或「思考中…」计时
    def thinking(self, text: str) -> None: ...              # 一段思考增量
    def thinking_done(self, seconds: float) -> None: ...    # 思考结束（第一段正文到达），收起为「已思考 N 秒」
    def text(self, text: str) -> None: ...                  # 一段正文增量
    def finish(self, *, interrupted: bool) -> None: ...     # 本轮结束（正常结束或被中断）
    def fail(self, error: ProviderError) -> None: ...       # 本轮失败
```

### Conversation（conversation.py）

```python
class Conversation:
    def __init__(self, session: Session, provider: Provider, store: SessionStore,
                 clock: Callable[[], float] = time.monotonic) -> None: ...

    session: Session
    provider: Provider
    thinking: bool                         # 本次运行的思考开关，初始值取自 provider.config.thinking
    last_save_error: str | None            # 最近一次保存失败的原因；App 提示一次后清空

    def switch_provider(self, provider: Provider) -> None: ...   # 保留历史；thinking 重置为新供应商的配置值
    def set_thinking(self, on: bool) -> None: ...
    def reset(self) -> None: ...                                  # /clear：换成一个新的空会话（不落盘）

    async def run_turn(self, user_text: str, view: TurnView) -> None:
        """完整的一轮对话，见下方「模块交互 · 一轮对话」。
        被取消时按 F9 处理历史后再抛出 CancelledError；ProviderError 在内部处理，不往外抛。"""
```

### 斜杠命令（commands.py）

```python
class Outcome(Enum):
    CONTINUE = auto()
    EXIT = auto()

@dataclass
class CommandContext:
    conversation: Conversation
    config: AppConfig
    client: httpx.AsyncClient
    console: rich.console.Console

@dataclass(frozen=True)
class Command:
    name: str                  # 不带 "/"
    usage: str                 # 如 "/thinking on|off"
    help: str
    handler: Callable[[CommandContext, str], Outcome]   # 第二个参数是命令名之后的参数字符串

class CommandRegistry:
    def register(self, command: Command) -> None: ...
    def is_command(self, text: str) -> bool: ...        # 去掉首尾空白后以 "/" 开头
    def dispatch(self, ctx: CommandContext, text: str) -> Outcome: ...   # 未知命令时提示并建议 /help
    def commands(self) -> list[Command]: ...

def build_default_registry() -> CommandRegistry: ...    # 登记 provider/thinking/clear/help/exit
```

## 模块设计

### config.py
**职责：** 读取并校验 YAML 配置，展开环境变量，提供密钥掩码。
**对外接口：**
- `load_config(path: Path, known_protocols: Collection[str]) -> AppConfig`：任何问题都抛出 `ConfigError(message)`，message 指明具体问题和出问题的条目
- `EXAMPLE_CONFIG: str`：示例配置文本（配置文件不存在时附在提示里）
- `mask_key(key: str) -> str`：长度 ≥ 8 时保留前 3 位和后 4 位，如 `sk-****abcd`；更短时返回 `****`
**校验规则（按顺序）：** 文件存在 → YAML 能解析且顶层是映射 → `providers` 是非空列表 → 每个条目的 name/protocol/model/base_url/api_key 都是非空字符串 → protocol 在 `known_protocols` 中 → thinking 不写或为布尔值 → name 不重复 → `default` 存在且指向某个条目 → 展开 `${VAR}`。
**环境变量：** 只支持整个值都是 `${VAR}` 的写法（如 `api_key: ${DEEPSEEK_API_KEY}`），变量未设置或为空时报错。
**依赖：** PyYAML（`yaml.safe_load`）。
`known_protocols` 由调用方传入，避免 config 反过来依赖 providers 造成循环依赖。

### paths.py
**职责：** 统一管理目录：`mycoder_home()` → `~/.mycoder`，`config_path()`、`sessions_dir()`、`logs_dir()`。测试时 monkeypatch `mycoder_home` 即可隔离。

### logging_setup.py
**职责：** 把日志写到 `~/.mycoder/logs/mycoder.log`（INFO 级别，不输出到终端）；`RedactingFilter(secrets)` 在每条日志格式化后把所有 api_key 明文替换为掩码。
**会记录：** 启动参数、选用的供应商名和模型、每次请求的开始/结束/耗时、错误分类和状态码。不记录请求头和消息正文。
**对外接口：** `setup_logging(log_dir: Path, secrets: list[str]) -> None`。

### providers/sse.py
**职责：** 把文本行流解析成 `SSEEvent`。纯函数，不涉及网络。见上方接口说明。

### providers/openai_compat.py
**职责：** OpenAI Chat Completions 流式协议的通用实现，openai 和 deepseek 两个协议共用。
**对外接口：** `class OpenAICompatProvider(Provider)`，子类只需实现：
```python
def thinking_params(self) -> dict[str, Any]: ...   # thinking 开启时合并进请求体的参数
```
**请求：** `POST {base_url}/chat/completions`
- 请求头：`Authorization: Bearer <api_key>`，`Content-Type: application/json`，`Accept: text/event-stream`
- 请求体：`{"model": ..., "messages": [{"role", "content"}...], "stream": true}`；thinking 开启时合并 `thinking_params()` 的结果，关闭时什么也不加（AC10）
- 用 `client.stream("POST", ...)` 发出请求，再用 `response.aiter_lines()` → `iter_sse()` 解析

**响应处理：**
- 状态码不是 200：读取响应体，解析 `{"error": {"message": ...}}`（解析不了就用原文的前 500 个字符），按状态码映射成对应的 `ProviderError` 子类
- 每个 SSE 事件：`data == "[DONE]"` → 正常结束；否则解析 JSON：
  - 带 `error` 字段 → 抛出 `StreamInterruptedError`
  - `choices[0].delta.reasoning_content` 非空 → 产出 `ThinkingDelta`
  - `choices[0].delta.content` 非空 → 产出 `TextDelta`
  - 其余（只含 role 的首个 chunk、usage 等）忽略
- 迭代结束却没收到 `[DONE]` → `StreamInterruptedError`
- 异常映射：`httpx.ConnectError` / `ConnectTimeout` / 首字节前的 `ReadTimeout` → `NetworkError`；收到 200 之后发生的 `httpx.ReadError` / `RemoteProtocolError` / `ReadTimeout` → `StreamInterruptedError`
- 超时：连接 10 秒，读取 300 秒（推理模型思考期间可能长时间不发数据）

**依赖：** base、errors、sse、httpx。

### providers/openai.py
`class OpenAIProvider(OpenAICompatProvider)`：`thinking_params()` 返回 `{"reasoning_effort": "medium"}`。OpenAI Chat Completions 不返回思考内容，所以只会产出 `TextDelta`，界面显示「思考中…」计时。

### providers/deepseek.py
`class DeepSeekProvider(OpenAICompatProvider)`：`thinking_params()` 返回 `{"thinking": {"type": "enabled"}}`。思考内容来自 `reasoning_content`，由基类解析。回传历史时只带 content，不带 reasoning_content（DeepSeek 要求如此，也符合 F5）。

### providers/registry.py、providers/__init__.py
见上方「协议登记表」。`__init__.py` 中：
```python
register_protocol("openai", OpenAIProvider)
register_protocol("deepseek", DeepSeekProvider)
```

### session.py
**职责：** 会话的创建、原子保存、列出和加载。
**原子保存：** 先写 `<id>.json.tmp`，`flush` + `os.fsync` 之后 `os.replace` 成 `<id>.json`。列目录时只看 `*.json`，残留的 `.tmp` 文件被忽略（N6）。
**容错：** JSON 解析失败、缺字段、版本不认识都算「损坏」，记入返回的失败文件名列表，不抛出异常。
**ID 生成：** `本地时间 YYYYmmdd-HHMMSS` + `-` + 4 位随机十六进制。

### conversation.py
**职责：** 编排一轮对话，管理思考开关和当前供应商，在合适的时候保存会话。见「模块交互 · 一轮对话」。
**思考计时：** 只在 `thinking=True` 时计时，从请求发出算到第一段正文到达；如果整轮都没有正文，就算到流结束。用注入的 `clock` 计时，方便测试。

### ui/input.py
**职责：** 底部输入行。
**对外接口：**
```python
class InputReader:
    def __init__(self, input=None, output=None) -> None: ...  # PromptSession + InMemoryHistory（只在本次运行内有效）；input/output 仅供测试注入
    async def read(self) -> str | None: ...         # 返回输入文本；Ctrl+D 返回 None；Ctrl+C 清空当前行后继续等待输入
NEWLINE_KEYS: list[tuple[str, str]]                 # 供 /help 展示的快捷键说明
```
**按键：** Enter 发送；**Alt+Enter** 插入换行（prompt_toolkit 中绑定为 `escape, enter` 序列）。Windows Terminal 默认把 Alt+Enter 绑到「切换全屏」，会在到达程序之前被终端截获，README 中要说明如何在 Windows Terminal 设置里解除这个绑定。上下方向键：在多行输入中先在行间移动，到首行/末行之后再切换历史（prompt_toolkit 的默认行为）。
**空输入：** `strip()` 之后为空则不返回，继续等待输入。

### ui/stream_view.py
**职责：** `TurnView` 的终端实现，用 `rich.live.Live` 逐步渲染。
**对外接口：** `class StreamView(TurnView)`，构造参数为 `console: Console`。
**渲染策略：**
- `start`：Live 显示 spinner 和「等待回复…」；thinking 开启时显示「思考中… N 秒」（Live 每秒自动刷新若干次，让计时动起来）
- `thinking`：追加到思考缓冲区，Live 显示「思考中… N 秒」加上思考内容的最后若干行（灰色，`dim`），超出的部分不显示，避免高度超过屏幕
- `thinking_done(seconds)`：清掉 Live 里的思考内容，在上方固定输出一行灰色的「✻ 已思考 N 秒」（N 四舍五入取整，最少为 1）
- `text`：追加到正文缓冲区，**每个增量都立即 `live.update(..., refresh=True)`**（N1）。为了避免长回复反复解析整段 Markdown，并避免 Live 内容超出屏幕高度：找到缓冲区里最后一个「不在代码块内的空行」，把它之前的已完成部分用 `console.print(Markdown(...))` 固定输出，Live 里只保留还没完成的最后一段
- `finish(interrupted)`：把剩余缓冲区固定输出，停止 Live；被中断时追加一行黄色的「（已中断）」
- `fail(error)`：停止 Live（已经显示的部分回复留在屏幕上），输出红色的 `✗ {title}：{detail}` 和 `hint`

### ui/transcript.py
**职责：** 静态输出。
- `print_welcome(console, provider_cfg, thinking)`：显示供应商名、模型、thinking 状态，以及「输入 /help 查看命令」
- `print_history(console, messages)`：恢复会话时回放历史。用户消息加 `> ` 前缀，助手消息先输出「✻ 已思考 N 秒」（如果有），再用 Markdown 渲染正文，被中断的追加「（已中断）」

### ui/picker.py
**职责：** `--resume` 的会话选择器。
**对外接口：** `def pick_session(items: list[SessionInfo], input=None, output=None) -> Session | None`（input/output 仅供测试注入）：一个小型 prompt_toolkit `Application`（不全屏），上下键移动，Enter 选中，Esc 或 Ctrl+C 返回 None。每行格式为 `2026-11-21 15:30  deepseek  我叫小明…`。

### commands.py
**职责：** 斜杠命令的登记和执行，见上方接口。各命令的行为：
- `/provider`：表格列出 名称 / 协议 / 模型 / 掩码后的 key，当前项标 `●`
- `/provider <name>`：`create_provider(cfg, ctx.client)` → `conversation.switch_provider(...)`，然后输出新供应商的信息；name 不存在时报错并列出可用名称
- `/thinking on|off`：`conversation.set_thinking(...)`；不带参数时显示当前状态；参数非法时提示用法
- `/clear`：`conversation.reset()`，提示已开始新会话
- `/help`：列出所有命令（由登记表生成）和快捷键（Enter、Alt+Enter、↑↓、Ctrl+C、Ctrl+D）
- `/exit`：返回 `Outcome.EXIT`

### app.py
**职责：** 主循环和中断处理。
```python
class App:
    def __init__(self, config: AppConfig, session: Session, provider_name: str,
                 store: SessionStore, console: Console, notices: list[str],
                 *, input_reader: InputReader | None = None) -> None: ...   # input_reader 仅供测试注入
    async def run(self) -> int: ...   # 返回退出码
```
**中断机制：** 运行 `run_turn` 前，先把它包装成 `asyncio.Task`，再用 `signal.signal(SIGINT, handler)` 临时替换 SIGINT 处理函数。handler 里调用 `loop.call_soon_threadsafe(task.cancel)`，这样在 Windows 上也能唤醒事件循环。本轮结束后在 `finally` 里恢复原来的处理函数。等待输入期间终端处于 prompt_toolkit 的原始模式，Ctrl+C 会作为按键被 `InputReader` 处理，不会触发 SIGINT。

### cli.py、__main__.py
**职责：** 程序入口 `main() -> None`（`sys.exit` 返回退出码）。见「模块交互 · 启动」。
**参数：** `--provider NAME`；`--continue` 和 `--resume` 放在 argparse 的互斥组里（同时给出时 argparse 报错，退出码 2）。

## 模块交互

### 启动

```
cli.main()
 ├─ argparse 解析参数（--continue 与 --resume 互斥）
 ├─ config.load_config(paths.config_path(), registry.available_protocols())
 │     └─ 出错 → 输出 ConfigError，退出码 1
 ├─ logging_setup.setup_logging(paths.logs_dir(), config.secrets())
 ├─ 检查 --provider：不存在 → 报错并列出可用名称，退出码 1
 ├─ store = SessionStore(paths.sessions_dir())
 ├─ 确定会话
 │     ├─ --continue：store.latest()；没有可用会话 → 提示后新建
 │     ├─ --resume：store.list_recent(20) → picker.pick_session()；没有可用会话或按了 Esc → 新建
 │     ├─ 默认：store.new_session(...)
 │     └─ 损坏的文件 → 在 notices 中加一条提示
 ├─ 确定供应商：--provider > 恢复的会话的 provider（已从配置中删除时提示并改用 default）> default
 └─ asyncio.run(App(...).run())
```

### 主循环

```
App.run()
 ├─ async with httpx.AsyncClient(timeout=...) as client
 ├─ provider = registry.create_provider(cfg, client)
 ├─ conversation = Conversation(session, provider, store)
 ├─ 输出 notices；transcript.print_welcome；有历史时 transcript.print_history
 └─ 循环：
      text = await input_reader.read()
      ├─ None（Ctrl+D）→ 退出
      ├─ commands.is_command(text) → commands.dispatch(...) → EXIT 时退出
      └─ 否则 → 创建 task(conversation.run_turn(text, StreamView(console)))
                临时安装 SIGINT 处理函数 → await task → 捕获 CancelledError → 恢复处理函数
```

### 一轮对话（Conversation.run_turn）

```
messages = session.to_chat_messages() + [ChatMessage("user", text)]
view.start(thinking=self.thinking); t0 = clock()
text_buf = ""; thinking_seconds = None
try:
    async for ev in provider.stream_chat(messages, thinking=self.thinking):
        ThinkingDelta → view.thinking(ev.text)
        TextDelta     → 如果是第一段正文且 thinking 开启：
                            thinking_seconds = clock() - t0; view.thinking_done(thinking_seconds)
                        text_buf += ev.text; view.text(ev.text)
    （thinking 开启但整轮没有正文时：thinking_seconds = clock() - t0）
    提交 user + assistant(text_buf, thinking_seconds) → store.save(session)
    view.finish(interrupted=False)
except CancelledError:
    text_buf 非空 → 提交 user + assistant(text_buf, thinking_seconds, interrupted=True) → save
    text_buf 为空 → 什么都不写
    view.finish(interrupted=True); raise
except ProviderError as e:
    什么都不写；log；view.fail(e)
```

「提交」= 把消息追加到 `session.messages`，更新 `updated_at` 和 `provider`。保存失败（磁盘问题）时只记日志并在终端提示一次，不中断对话。

### 依赖关系（无环）

```
cli ──→ app ──→ commands ──→ conversation ──→ session
 │       │  └──→ ui/* ──────────┘    │            │
 │       │                           └──→ providers (base/registry/errors)
 │       └──→ providers.registry           providers/openai_compat ──→ sse, errors, base
 └──→ config, paths, logging_setup        providers/* ──→ config (只用 ProviderConfig)
```

## 文件组织

```
mycoder/
├── pyproject.toml              — 项目元数据、依赖、mycoder 命令入口、pytest/ruff 配置
├── README.md                   — 安装、配置、使用说明（含 Windows Terminal 解除 Alt+Enter 全屏绑定的步骤）
├── config.example.yaml         — 示例配置（内容与 EXAMPLE_CONFIG 一致）
├── docs/                       — spec / plan / task / checklist
├── src/mycoder/
│   ├── __init__.py             — __version__
│   ├── __main__.py             — 支持 python -m mycoder
│   ├── cli.py                  — 参数解析、启动流程、main()
│   ├── app.py                  — App 主循环、SIGINT 取消
│   ├── paths.py                — ~/.mycoder 下的各个路径
│   ├── config.py               — ProviderConfig、AppConfig、load_config、mask_key、ConfigError
│   ├── logging_setup.py        — 日志文件、RedactingFilter
│   ├── conversation.py         — Conversation、TurnView
│   ├── session.py              — Session、SessionMessage、SessionStore
│   ├── commands.py             — Command、CommandRegistry、内置命令
│   ├── providers/
│   │   ├── __init__.py         — 登记内置协议
│   │   ├── base.py             — Provider、ChatMessage、ThinkingDelta、TextDelta
│   │   ├── registry.py         — register_protocol、create_provider、available_protocols
│   │   ├── errors.py           — ProviderError 及其子类、redact、HTTP 状态码映射
│   │   ├── sse.py              — SSEEvent、iter_sse
│   │   ├── openai_compat.py    — OpenAICompatProvider
│   │   ├── openai.py           — OpenAIProvider
│   │   └── deepseek.py         — DeepSeekProvider
│   └── ui/
│       ├── __init__.py
│       ├── input.py            — InputReader、按键绑定
│       ├── stream_view.py      — StreamView
│       ├── transcript.py       — 欢迎信息、历史回放
│       └── picker.py           — 会话选择器
└── tests/
    ├── conftest.py             — 临时 mycoder_home、MockTransport 辅助函数、FakeView、FakeClock
    ├── fixtures/sse/           — 预先录制的 SSE 响应文本（deepseek 思考流、openai 流、半截断开、流中 error 等）
    ├── test_config.py
    ├── test_sse.py
    ├── test_providers.py
    ├── test_registry.py
    ├── test_session.py
    ├── test_conversation.py
    ├── test_commands.py
    ├── test_cli.py
    └── test_redaction.py
```

示例配置：

```yaml
default: deepseek
providers:
  - name: deepseek
    protocol: deepseek
    model: deepseek-chat
    base_url: https://api.deepseek.com
    api_key: ${DEEPSEEK_API_KEY}
    thinking: true
  - name: openai
    protocol: openai
    model: gpt-5-mini
    base_url: https://api.openai.com/v1
    api_key: ${OPENAI_API_KEY}
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| HTTP 客户端 | httpx（AsyncClient） | 通用 HTTP 库，不是厂商 SDK，符合 N3；原生支持异步流式读取；自带 `MockTransport`，离线测试不需要额外的库（N8） |
| SSE 解析 | 自己实现 `iter_sse` | N3 要求；逻辑简单，可以完全用单元测试覆盖 |
| 并发模型 | asyncio 全异步 | prompt_toolkit 的 `prompt_async`、httpx 的异步流、任务取消（Ctrl+C）都能自然地放在一个事件循环里 |
| 输入 | prompt_toolkit | 跨平台（包括 Windows），自带历史、多行编辑、自定义按键、中文宽字符 |
| 输出渲染 | rich（Live + Markdown） | 跨平台 Markdown 渲染和动态刷新；用「已完成段落固定输出、Live 只保留最后一段」解决长回复的性能和超出屏幕的问题 |
| 换行键 | Alt+Enter | 用户指定。Shift+Enter 在多数终端里和 Enter 无法区分；Alt+Enter 在终端里表现为 ESC + CR，能可靠识别。代价：Windows Terminal 默认把它绑到全屏切换，需要用户在设置中解除（写进 README） |
| Ctrl+C 中断 | 生成期间临时安装 `signal.signal` 处理函数，用 `call_soon_threadsafe(task.cancel)` 取消任务 | Windows 不支持 `loop.add_signal_handler`；这种做法在三个平台上行为一致；取消任务会关闭 httpx 流，立即停止接收 |
| OpenAI 接口 | Chat Completions，thinking 用 `reasoning_effort: "medium"` | spec 明确不做 Responses API；Chat Completions 和 DeepSeek 格式一致，可以共用一个实现 |
| DeepSeek 思考参数 | `thinking: {"type": "enabled"}`；思考内容来自 `delta.reasoning_content` | 同一个模型可以通过参数开关思考，与配置里的 thinking 字段对应。注意：如果模型配成 `deepseek-reasoner`，服务端会始终思考，与 thinking 字段无关 |
| 协议实现复用 | openai/deepseek 共用 `OpenAICompatProvider`，子类只提供 `thinking_params()` | 两家流格式相同，只有思考参数不同；基类顺带支持其他返回 `reasoning_content` 的 OpenAI 兼容服务 |
| 协议校验与登记表解耦 | `load_config` 通过参数接收 `known_protocols` | 避免 config ↔ providers 循环依赖；测试时可以传入模拟协议（AC23） |
| 切换供应商时的 thinking | 重置为新供应商配置里的值 | spec 中 `/thinking` 只说「当前会话内」。各家的思考能力不同，沿用旧开关可能对新后端无意义；切换后欢迎信息会显示新的 thinking 状态，避免误会 |
| 思考耗时 | 从请求发出到第一段正文到达，由 Conversation 用可注入的时钟计算 | 两种后端口径一致（OpenAI 拿不到思考的开始时间）；可测试；会话文件要保存这个值 |
| 会话文件 | 每个会话一个 JSON 文件，临时文件 + `os.replace` 原子替换 | 简单可读；`os.replace` 在 Windows/POSIX 上都是原子的（N6） |
| 会话何时落盘 | 第一轮成功（或带正文的中断）之后才创建文件 | 避免产生空会话文件；`/clear` 后聊一轮才新增文件，符合 AC13 |
| 环境变量写法 | 只支持整个值都是 `${VAR}` | 满足 spec，实现和报错都简单；不做字符串内插（YAGNI） |
| 日志 | 写文件，INFO 级别，用 RedactingFilter 脱敏 | 方便排查问题；AC25 要求日志中没有密钥明文 |
| 打包 | pyproject + hatchling，src 布局，`[project.scripts] mycoder = "mycoder.cli:main"` | 可以用 `pip install -e .` 或 `pipx install .` / `uv tool install .` 安装为全局命令（N7） |
| 运行依赖 | httpx、prompt_toolkit、rich、PyYAML | 每个都只承担一项职责，没有厂商 SDK 或多后端统一库（AC24） |
| 开发依赖 | pytest、pytest-asyncio、ruff | 异步测试和 lint |
