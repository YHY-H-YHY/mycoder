# mycoder 阶段一（修订版）：多协议 LLM 终端对话客户端 Plan

> 输入：已批准的 spec.md（修订版）。本文档定义架构、核心接口和数据结构、模块交互以及技术决策。
> 语言：Python 3.10+。本版在上一版代码的基础上改造：保留并调整 providers（deepseek / openai）/ config / errors / sse，
> 界面层整体重写为 Textual 全屏应用，删除会话保存、命令系统和旧的命令行界面。

## 架构概览

```
┌───────────────────────────────────────────────────────────────┐
│ 入口层  cli.py                                                │
│   查找配置文件 → 加载并校验 → 初始化日志 → 运行 MyCoderApp     │
├───────────────────────────────────────────────────────────────┤
│ 界面层  tui/ （Textual）                                       │
│   MyCoderApp：横幅、对话区、输入框、状态栏、provider 选择界面   │
│   AssistantMessage 实现 TurnView：流式纯文本 → 结束后渲染 Markdown │
├───────────────────────────────────────────────────────────────┤
│ 对话层  conversation.py + prompts.py                          │
│   内存中的对话历史、系统提示词、单轮编排（计时、丢弃思考、失败不入历史）│
├───────────────────────────────────────────────────────────────┤
│ 供应商层  providers/                                          │
│   Provider 统一接口 · 协议登记表 · SSE 解析 · 错误分类          │
│   openai_compat.py → openai.py · deepseek.py                  │
├───────────────────────────────────────────────────────────────┤
│ 基础  config.py · paths.py · logging_setup.py                  │
└───────────────────────────────────────────────────────────────┘
```

- **供应商层**：对上只提供 `stream_chat(system, messages, thinking)`，产出 `ThinkingDelta` / `TextDelta` 事件，失败时抛出 `ProviderError` 的子类。两种协议的差异（默认地址、思考参数）都在这一层消化掉。
- **对话层**：`Conversation` 在内存中保存历史，负责一轮对话的完整流程：拼接系统提示词和历史、丢弃思考增量、计时、成功后写入历史、失败时不写入。它通过 `TurnView` 协议通知界面，不依赖 Textual，所以可以离线测试。
- **界面层**：Textual 全屏应用。启动时，如果有多个 provider，先显示选择界面；对话期间用 Textual worker 在同一个事件循环里异步执行 `run_turn`，界面始终可以响应（N1）。
- **入口层**：处理配置错误（只输出可读的提示，不出现异常堆栈），然后启动应用。

## spec 需求归属

| 需求 | 归属模块 |
|------|----------|
| F1 配置加载 | `paths.py`（查找顺序）、`config.py`（解析和校验） |
| F2 provider 选择 | `tui/select_provider.py`、`tui/app.py` |
| F3 多协议 | `providers/openai_compat.py`、`providers/openai.py`、`providers/deepseek.py`、`providers/registry.py` |
| F4 请求内容 | `prompts.py`（系统提示词）、`conversation.py`（拼接历史）、各协议实现（思考参数） |
| F5 流式接收 | 各协议实现（解析出思考和正文增量）、`conversation.py`（丢弃思考增量） |
| F6 多轮上下文 | `conversation.py` |
| F7 界面布局 | `tui/app.py`、`tui/widgets.py`、`tui/banner.py`、`tui/app.tcss` |
| F8 流式呈现与渲染 | `tui/widgets.py` 中的 `AssistantMessage` |
| F9 输入与提交 | `tui/widgets.py` 中的 `PromptInput`、`tui/app.py`（忙碌状态） |
| F10 退出 | `tui/app.py`（Ctrl+C 绑定、`/exit`） |
| F11 错误反馈 | `providers/errors.py`（分类）、`conversation.py`（不写入历史）、`AssistantMessage.failed` |
| F12 响应计时 | `tui/widgets.py` 中的 `TurnTimer`、`conversation.py`（总耗时） |
| N1 界面不阻塞 | Textual 异步 worker + httpx 异步流 |
| N2 实时性 | 每个增量到达后立即 `update` |
| N3 跨协议一致 | 统一的 Provider 接口；界面层不知道具体协议 |
| N4 配置健壮 | `config.py` + `cli.py` |
| N5 密钥安全 | `ProviderConfig.__repr__` 掩码、`errors.redact`、`RedactingFilter`、界面不显示 key |
| N6 终端自适应 | Textual 布局 + rich Markdown，窗口大小变化时自动重排 |
| N7 退出整洁 | Textual 负责恢复终端状态 |
| N8 可离线测试 | Provider 接收注入的 `httpx.AsyncClient`（MockTransport）；界面用 Textual 的 `run_test()` 和 Pilot 测试 |

## 核心数据结构

### ProviderConfig / AppConfig（config.py）

```python
@dataclass(frozen=True)
class ProviderConfig:
    name: str
    protocol: str              # "deepseek" | "openai"（以登记表为准）
    model: str
    api_key: str               # repr 中显示为掩码
    base_url: str | None = None   # 去掉末尾的 "/"；None 表示使用协议的默认地址
    thinking: bool = False

@dataclass(frozen=True)
class AppConfig:
    providers: list[ProviderConfig]   # 保持配置文件中的顺序，至少一项
    def secrets(self) -> list[str]: ...
```

### 消息与流事件（providers/base.py，与上一版相同）

```python
@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str

@dataclass(frozen=True)
class ThinkingDelta: text: str
@dataclass(frozen=True)
class TextDelta: text: str
StreamEvent = ThinkingDelta | TextDelta
```

### Provider 抽象（providers/base.py，接口调整）

```python
class Provider(ABC):
    DEFAULT_BASE_URL: ClassVar[str]

    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient) -> None: ...

    @property
    def config(self) -> ProviderConfig: ...

    @property
    def base_url(self) -> str:            # config.base_url 或 DEFAULT_BASE_URL
        ...

    @abstractmethod
    def stream_chat(self, system: str, messages: Sequence[ChatMessage], *,
                    thinking: bool) -> AsyncIterator[StreamEvent]: ...
```

与上一版相比，`stream_chat` 新增了 `system` 参数，`base_url` 改为有默认值。

### 协议登记表（providers/registry.py，不变）

`register_protocol(name, factory)`、`available_protocols()`、`create_provider(config, client)`。
`providers/__init__.py` 登记 `openai` 和 `deepseek` 两个协议。

### 错误分类（providers/errors.py，基本不变）

`ProviderError`（含 `title`、`hint`、`detail`、`status`）及其子类：
`AuthError`、`NotFoundError`、`RateLimitError`、`ServerError`、`BadRequestError`、`NetworkError`、`StreamInterruptedError`；
另外保留 `map_http_error(status, body, secrets)` 和 `redact(text, secrets)`。
不需要改动。

### TurnView 协议（conversation.py，重新定义）

```python
class TurnView(Protocol):
    def started(self) -> None: ...                                  # 请求已发出：开始计时，显示 Imagining…
    def text(self, delta: str) -> None: ...                         # 一段正文增量
    def finished(self, elapsed: float) -> None: ...                 # 成功结束：渲染 Markdown，定格总耗时
    def failed(self, error: ProviderError, elapsed: float) -> None: ...  # 失败：显示红色错误，定格总耗时
```

思考增量不经过 TurnView，在 Conversation 中直接丢弃（F5）。

### Conversation（conversation.py，重写）

```python
class Conversation:
    def __init__(self, provider: Provider, *, system_prompt: str = SYSTEM_PROMPT,
                 clock: Callable[[], float] = time.monotonic) -> None: ...

    provider: Provider
    history: list[ChatMessage]          # 只在内存中保存，进程退出即丢失（F6）

    async def run_turn(self, user_text: str, view: TurnView) -> None:
        """一轮对话。成功时把 user 和 assistant 两条消息追加到历史；
        失败时不改动历史，调用 view.failed；被取消（程序退出）时不改动历史，异常继续向外抛出。"""
```

### 界面组件（tui/）

```python
class MyCoderApp(App[None]):
    def __init__(self, config: AppConfig, *,
                 client_factory: Callable[[], httpx.AsyncClient] = httpx.AsyncClient,
                 cwd: Path | None = None) -> None: ...
    # 运行时状态
    provider_config: ProviderConfig | None   # 选定之前为 None
    conversation: Conversation | None
    busy: bool                               # 等待或流式期间为 True，此时 Enter 不提交（F9）

class ProviderSelectScreen(Screen[ProviderConfig]):   # OptionList，每行显示「名称  模型」
    ...

class Banner(Static): ...           # YHY 块状字图案（青色）+ 应用名和版本 + 工作目录
class ReadyLine(Static): ...        # 就绪提示
class UserMessage(Static): ...      # 「❯ 用户输入」
class AssistantMessage(Vertical):   # 实现 TurnView
    # 子组件：body（Static，流式期间显示纯文本，结束后显示 Markdown）
    #         timer（TurnTimer）
    #         error（Static，红色，默认隐藏）
class TurnTimer(Static): ...        # 每 0.1 秒刷新一次：首字前显示「⠋ Imagining… (Ns)」，之后显示「(Ns)」，结束后定格
class PromptInput(TextArea): ...    # Enter 发送 Submitted 消息；Alt+Enter 插入换行；占位文字 "Send a message..."
class StatusBar(Horizontal): ...    # 左：provider 名称，右：模型名
```

## 模块设计

### paths.py
- `user_config_path() -> Path`：`~/.mycoder/config.yaml`
- `local_config_path(cwd: Path) -> Path`：`cwd / "mycoder.yaml"`
- `find_config(cwd: Path) -> Path | None`：先找本地配置，再找用户配置，都不存在时返回 None
- `logs_dir() -> Path`：`~/.mycoder/logs`
- 删除 `sessions_dir()`

### config.py
**对外接口：**
- `load_config(path: Path, known_protocols: Collection[str]) -> AppConfig`
- `missing_config_message(cwd: Path) -> str`：列出两个查找位置并附上示例配置
- `EXAMPLE_CONFIG: str`、`mask_key(key)`、`ConfigError`

**校验顺序：** YAML 能解析 → 顶层是映射 → `providers` 是非空列表 → 每一项是映射 → name/protocol/model/api_key 都是非空字符串 → protocol 已登记 → base_url 不写或为非空字符串 → thinking 不写或为布尔值 → name 不重复。

**删除：** `default` 字段、`${VAR}` 环境变量展开。

**示例配置：**
```yaml
providers:
  - name: deepseek
    protocol: deepseek
    api_key: sk-你的密钥
    model: deepseek-chat
    thinking: true
  - name: openai
    protocol: openai
    api_key: sk-你的密钥
    model: gpt-5-mini
```

### logging_setup.py（不变）
日志写到 `~/.mycoder/logs/mycoder.log`，用 RedactingFilter 脱敏，不输出到终端（全屏界面下输出到终端会破坏画面）。

### prompts.py（新建）
`SYSTEM_PROMPT: str`，内容大意：你是 mycoder，一个运行在用户终端里的 AI 编程助手；用用户使用的语言回答；需要格式化时使用 Markdown；回答简洁准确。

### providers/sse.py（不变）

### providers/openai_compat.py（调整）
`OpenAICompatProvider(Provider)`，两种协议共用的 Chat Completions 流式实现，子类只提供 `DEFAULT_BASE_URL` 和 `thinking_params()`。
- 请求：`POST {base_url}/chat/completions`；请求头 `Authorization: Bearer <key>`、`Content-Type: application/json`、`Accept: text/event-stream`
- 请求体：`{"model", "messages": [{"role":"system","content":system}, ...历史], "stream": true}`；thinking 开启时合并 `thinking_params()`，关闭时什么都不加
- 响应：沿用上一版的解析逻辑（`[DONE]` 表示结束；`delta.reasoning_content` → ThinkingDelta；`delta.content` → TextDelta；流中出现 `error` 对象或没有收到 `[DONE]` → StreamInterruptedError）
- 异常映射沿用上一版（连接失败 → NetworkError；收到 200 之后读取出错 → StreamInterruptedError）
- 与上一版的区别：增加 `system` 参数；URL 使用 `self.base_url`（配置了就用配置，否则用 `DEFAULT_BASE_URL`）

### providers/openai.py（调整）
`OpenAIProvider(OpenAICompatProvider)`：`DEFAULT_BASE_URL = "https://api.openai.com/v1"`；`thinking_params()` 返回 `{"reasoning_effort": "medium"}`。

### providers/deepseek.py（调整）
`DeepSeekProvider(OpenAICompatProvider)`：`DEFAULT_BASE_URL = "https://api.deepseek.com"`；`thinking_params()` 返回 `{"thinking": {"type": "enabled"}}`（上一版已用真实 key 验证：开启时返回 reasoning_content，关闭时不返回）。

### providers/registry.py、providers/__init__.py
登记 `openai` → OpenAIProvider，`deepseek` → DeepSeekProvider（与上一版相同）。

### conversation.py
**run_turn 流程：**
```
messages = history + [ChatMessage("user", text)]
view.started(); t0 = clock(); reply = []
try:
    async for ev in provider.stream_chat(system_prompt, messages, thinking=provider.config.thinking):
        ThinkingDelta → 丢弃
        TextDelta     → reply.append; view.text(ev.text)
except ProviderError as e:
    log；view.failed(e, clock() - t0)；return        # 历史不变
（CancelledError 不捕获：程序退出时直接向外抛出，历史不变）
history += [user, assistant("".join(reply))]
view.finished(clock() - t0)
```

### tui/banner.py
- `YHY_ART: str`：6 行 ANSI Shadow 风格的块状字「YHY」
- `banner_text(version: str, cwd: Path) -> rich.text.Text`：图案用青色加粗，下方依次是 `mycoder v{version}`（加粗）和 `cwd: {cwd}`（灰色）

### tui/widgets.py
- **AssistantMessage(TurnView)**：
  - `started()`：显示 timer，并启动刷新
  - `text(delta)`：缓冲区追加 delta，`body.update(Text(buffer))`（纯文本，N2）；timer 切换到「已收到正文」状态；通知 App 根据需要滚动到底部
  - `finished(elapsed)`：`body.update(Markdown(buffer))`（F8）；timer 定格为 `(Ns)`
  - `failed(error, elapsed)`：保留已经显示的纯文本，显示红色的 `✗ {title}：{detail}` 和灰色的 hint；timer 定格
- **TurnTimer**：用 `set_interval(0.1)` 刷新；显示内容由「开始时间、是否已收到正文、是否已结束」三个状态决定；秒数为向下取整的整数；动画帧使用 braille spinner。
- **PromptInput(TextArea)**：
  - 拦截 `enter` 键：内容 `strip()` 后不为空时，发送 `PromptInput.Submitted(text)` 消息并清空；为空时什么都不做
  - `alt+enter` 键：插入 `\n`
  - 高度随内容增长（`height: auto; max-height: 10`），带青色圆角边框，`placeholder="Send a message..."`
  - `disabled` 状态不由它管理，忙碌时由 App 拒绝提交
- **StatusBar**：两个 Static，左对齐显示 provider 名称，右对齐显示模型名，青色文字，固定在底部

### tui/select_provider.py
`ProviderSelectScreen(Screen[ProviderConfig])`：标题加上 `OptionList`，每项显示「name  ·  model」。Enter（`OptionList.OptionSelected`）→ `dismiss(cfg)`；Esc 或 Ctrl+C → `app.exit()`。

### tui/app.py
- **compose**：`VerticalScroll#chat`（初始内容为 Banner 和 ReadyLine）→ `PromptInput` → `StatusBar`
- **on_mount**：只有 1 个 provider 时直接调用 `_activate(cfg)`；有多个时 `push_screen(ProviderSelectScreen(...), callback=_activate)`
- **_activate(cfg)**：用 `client_factory()` 创建 client（应用退出时关闭）→ `create_provider` → 创建 `Conversation` → 更新状态栏 → 让输入框获得焦点
- **on_prompt_input_submitted**：如果 busy 就忽略；如果 `text.strip() == "/exit"` 就 `exit()`；否则把 `UserMessage` 和新的 `AssistantMessage` 挂到 chat 下，`busy = True`，然后 `run_worker(self._turn(text, view), exclusive=True)`
- **_turn**：`await conversation.run_turn(text, view)`，`finally: busy = False`
- **BINDINGS**：`("ctrl+c", "quit", priority=True)`，在任何屏幕、任何状态下都退出（F10）
- **自动滚动**：新增内容前，先判断 chat 是否已经在底部（`scroll_y >= max_scroll_y - 1`）；是的话，新增内容后调用 `scroll_end(animate=False)`；用户向上滚动查看时不强制拉回底部（N1 / AC17）
- **on_unmount**：关闭 httpx client

### tui/app.tcss
青色主题：
- `Banner`：`color: cyan`
- `PromptInput`：`border: round cyan`
- `StatusBar`：`dock: bottom`，`height: 1`，青色文字
- `TurnTimer`：青色
- `.error`：`color: red`
- `ReadyLine` 和 hint：灰色（`$text-muted`）

### cli.py
```python
def run(argv: list[str] | None = None) -> int:
    argparse（只提供 --version）
    path = paths.find_config(Path.cwd())
    path 为 None → stderr 输出 missing_config_message，返回 1
    load_config(path, available_protocols())；出现 ConfigError → stderr 输出，返回 1
    setup_logging(logs_dir(), config.secrets())
    MyCoderApp(config).run()
    return 0
def main() -> None: sys.exit(run())
```

## 模块交互

### 启动
```
cli.run
 ├─ find_config(cwd) ──无──→ 打印查找位置 + 示例，exit 1
 ├─ load_config ──ConfigError──→ 打印错误，exit 1
 ├─ setup_logging
 └─ MyCoderApp(config).run()
       └─ on_mount
            ├─ 1 个 provider ──→ _activate(cfg)
            └─ 多个 ──→ ProviderSelectScreen ──Enter──→ _activate(cfg)
                                             └─Esc / Ctrl+C──→ exit
```

### 一轮对话
```
PromptInput[Enter] ──Submitted(text)──→ MyCoderApp
   ├─ busy？忽略
   ├─ "/exit"？exit
   └─ 挂载 UserMessage + AssistantMessage(view)；busy = True
      run_worker(_turn)
         └─ Conversation.run_turn(text, view)
              ├─ view.started()            → TurnTimer：⠋ Imagining… (0s)
              ├─ provider.stream_chat(SYSTEM_PROMPT, history + [user], thinking)
              │    ├─ ThinkingDelta → 丢弃
              │    └─ TextDelta     → view.text() → 纯文本追加，timer 显示 (Ns)
              ├─ 成功：history += [user, assistant]；view.finished(t) → Markdown 渲染 + 定格 (Ns)
              └─ 失败：history 不变；view.failed(err, t) → 红色错误 + 定格 (Ns)
         finally：busy = False
Ctrl+C（任何时候）→ App.exit → worker 被取消 → httpx 流关闭 → 终端恢复
```

### 依赖关系（无环）
```
cli → tui.app → tui.widgets / tui.select_provider / tui.banner
          └→ conversation → providers.base / providers.errors ; prompts
          └→ providers.registry → providers.openai / deepseek → providers.openai_compat → sse, errors
cli / tui → config, paths, logging_setup
```

## 文件组织

```
mycoder/
├── pyproject.toml              — 依赖：httpx、textual、rich、PyYAML（删除 prompt_toolkit）
├── README.md                   — 按新版功能重写
├── config.example.yaml         — 与 EXAMPLE_CONFIG 一致
├── docs/
│   └── ch02/                   — 本章的 spec / plan / task / checklist（后续章节按 ch03、ch04……各自一个目录）
├── src/mycoder/
│   ├── __init__.py             — __version__
│   ├── __main__.py
│   ├── cli.py                  — 改：只负责配置和启动 App
│   ├── paths.py                — 改：find_config、local/user 配置路径；删除 sessions_dir
│   ├── config.py               — 改：新的字段规则；删除 default 和 ${VAR}
│   ├── logging_setup.py        — 不变
│   ├── prompts.py              — 新：SYSTEM_PROMPT
│   ├── conversation.py         — 重写：内存历史 + 新的 TurnView
│   ├── providers/
│   │   ├── __init__.py         — 不变：登记 openai、deepseek
│   │   ├── base.py             — 改：stream_chat 增加 system 参数；DEFAULT_BASE_URL / base_url
│   │   ├── registry.py         — 不变
│   │   ├── errors.py           — 不变
│   │   ├── sse.py              — 不变
│   │   ├── openai_compat.py    — 改：增加 system 参数，使用默认地址
│   │   ├── openai.py           — 改：增加 DEFAULT_BASE_URL
│   │   └── deepseek.py         — 改：增加 DEFAULT_BASE_URL
│   └── tui/
│       ├── __init__.py
│       ├── app.py              — MyCoderApp
│       ├── app.tcss            — 青色主题样式
│       ├── banner.py           — YHY 图案、banner_text
│       ├── widgets.py          — UserMessage、AssistantMessage、TurnTimer、PromptInput、StatusBar、ReadyLine、Banner
│       └── select_provider.py  — ProviderSelectScreen
│   （删除：app.py、commands.py、session.py、ui/）
└── tests/
    ├── conftest.py             — 改：FakeProvider（适配新签名）、FakeView、FakeClock、make_client 等
    ├── fixtures/sse/           — 不变
    ├── test_paths.py           — 改
    ├── test_config.py          — 改
    ├── test_redaction.py       — 不变
    ├── test_errors.py          — 不变
    ├── test_sse.py             — 不变
    ├── test_registry.py        — 不变
    ├── test_openai_compat.py   — 改：适配 system 参数和默认地址
    ├── test_providers.py       — 改：内置协议登记、默认地址、两种思考参数
    ├── test_conversation.py    — 重写
    ├── test_tui.py             — 新：用 Pilot 测试布局、提交、忙碌、退出、选择界面、错误显示
    └── test_cli.py             — 重写
    （删除：test_session、test_commands、test_input、test_picker、test_stream_view、test_transcript、test_app、test_extensibility）
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 全屏 TUI 框架 | **Textual** | 基于现有的 rich；内置可滚动容器、多行输入框（TextArea）、Screen/OptionList、CSS 布局、窗口缩放时自动重排、异步 worker；`run_test()` + Pilot 可以离线测试界面（N8）。用 prompt_toolkit 实现全屏需要自己处理滚动、换行和重排，工作量大且容易出错 |
| 删除 prompt_toolkit | 是 | 输入框和选择界面都改用 Textual 实现，不再需要 |
| 异步模型 | Textual worker（同一个事件循环）+ httpx 异步流 | 网络和渲染互不阻塞（N1）；不需要线程，界面可以直接更新 |
| 流式期间的渲染 | 纯文本 `Text(buffer)`；结束后渲染一次 `rich.markdown.Markdown` | 符合 F8；流式期间不反复解析 Markdown，性能稳定；放在 Static 里，窗口缩放时自动重新排版（N6） |
| Ctrl+C | App 级别的 priority 绑定直接退出 | F10 要求任何状态下都退出；Textual 默认把 Ctrl+C 当作复制/提示，需要显式覆盖 |
| Alt+Enter | 在 PromptInput 中处理 `alt+enter` 键；`tui/keys.py` 给 Textual 的 XTermParser 打一个小补丁，把 ESC+CR / ESC+LF 识别为 `alt+enter` | 用户指定。开发中发现 Textual 8.2.8 只给单字符键名加 `alt+` 前缀，ESC+CR 会被当成普通 `enter`（会误发送），所以需要补丁；其他按键不受影响。Windows Terminal 需要解除 Alt+Enter 的全屏绑定（写进 README）；是否能收到这个按键要在真实终端里手动验收 |
| 自动滚动 | 只有在用户本来就处于底部时才跟随新内容 | 用户向上翻看时不会被强制拉回底部（AC17） |
| 计时刷新频率 | 0.1 秒 | spinner 动画流畅，秒数显示及时；开销可以忽略 |
| 配置查找 | `./mycoder.yaml` 优先，其次 `~/.mycoder/config.yaml` | spec F1；全局安装后在任意目录都能用 |
| api_key 写法 | 只支持明文 | spec 规定不支持环境变量；README 提醒不要提交到 git |
| 协议 | 只保留 deepseek 和 openai，共用 `OpenAICompatProvider` | 用户指定；两家都是 Chat Completions 流格式，只有默认地址和思考参数不同 |
| 思考参数 | deepseek：`thinking: {"type": "enabled"}`；openai：`reasoning_effort: "medium"` | 各自官方接口的开启方式；deepseek 的参数上一版已用真实 key 验证 |
| 默认地址 | deepseek：`https://api.deepseek.com`；openai：`https://api.openai.com/v1` | 官方地址；配置 base_url 时覆盖，用于接入其他 OpenAI 兼容服务 |
| 系统提示词位置 | 作为 messages 的第一条 `system` 消息 | Chat Completions 协议的标准做法，两家都支持 |
| 失败的一轮 | 不写入历史；界面上保留已经显示的部分文本和错误提示 | spec F11 |
| 日志 | 保留文件日志（已脱敏），不输出到终端 | 全屏界面下向终端输出会破坏画面；文件日志方便排查问题；满足 N5 |
| 运行依赖 | httpx、textual、rich、PyYAML | 每个都只承担一项职责；不使用厂商 SDK |
