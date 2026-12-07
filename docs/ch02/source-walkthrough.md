# ch02 源码讲解：多协议 LLM 终端对话客户端（全屏 TUI）

> 对照版本：项目最终代码（v0.15.0）。行号均指 `src/mycoder/` 下当前文件。
> 本章原始提交范围：`760954b` → `6fb2e8b`。后续章节在这些文件里加了很多东西，讲解时会标注「（chXX 加的）」，读 ch02 时可以先跳过。

---

## 1. 本章做了什么

ch02 打通了最小闭环：**人 ↔ TUI ↔ Provider ↔ LLM**。

```
mycoder (命令)
  └─ cli.run()                 找配置 → 校验 → 设日志
       └─ MyCoderApp.run_async()   全屏 Textual 应用
            ├─ ProviderSelectScreen  多个 provider 时先选
            ├─ PromptInput           Enter 发送 / Ctrl+J 换行
            ├─ AssistantMessage      流式显示 → 结束后渲染 Markdown
            └─ Provider.stream_chat  httpx 流式 POST，自己解析 SSE
                  └─ Conversation    内存中的多轮历史
```

关键设计点只有四个，后面 13 章都建立在它们之上：

1. **配置是不可变数据**（`frozen dataclass`），启动时一次性校验完，错误给中文提示、不出堆栈。
2. **Provider 是协议无关的抽象**：上层只认 `stream_chat()` 产出的事件流（`TextDelta / ThinkingDelta / ...`）。
3. **SSE 自己解析**，不依赖 openai SDK，所以 DeepSeek 的 `reasoning_content` 等私有字段都能拿到。
4. **失败的轮次不进历史**：只有完整成功的消息才 `commit` 到 `Conversation`。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `cli.py` | 命令行入口 `main()` / `run()`：找配置、校验、初始化日志、启动 App |
| `paths.py` | 所有磁盘路径集中在这里（配置、日志，后续章节的 settings/memory 也在这） |
| `config.py` | YAML 加载与逐项校验，`ProviderConfig` / `AppConfig` |
| `logging_setup.py` | 文件日志 + **密钥脱敏过滤器** |
| `providers/base.py` | 统一接口：`Provider`、`ChatMessage`、流事件类型 |
| `providers/sse.py` | 30 行的 SSE 解析器 |
| `providers/openai_compat.py` | OpenAI Chat Completions 协议的共享实现 |
| `providers/deepseek.py` / `openai.py` | 两个具体协议，只差默认地址和「开启思考」参数 |
| `providers/registry.py` | protocol 名 → 工厂函数 |
| `providers/errors.py` | 错误分类 + HTTP 状态码映射 |
| `conversation.py` | 内存中的对话历史 |
| `tui/app.py` | `MyCoderApp` 主应用 |
| `tui/widgets.py` | 横幅、消息、计时器、输入框、状态栏等组件 |
| `tui/select_provider.py` | provider 选择屏 |
| `tui/banner.py` | YHY 字符画横幅 |
| `tui/app.tcss` | Textual 样式表 |

---

## 3. 启动流程：`cli.py`

入口在 `pyproject.toml`：`mycoder = "mycoder.cli:main"`，`main()` 只做一件事：`sys.exit(run())`（`cli.py:241`）。

`run()` 的 ch02 骨架（去掉后续章节的加载项）：

```python
# cli.py:33 起
args = build_parser().parse_args(argv)          # 只有 --version
import mycoder.providers                         # 副作用：注册 deepseek / openai 两个协议
cwd = Path.cwd()
path = paths.find_config(cwd)                    # ./mycoder.yaml → ~/.mycoder/config.yaml
if path is None:
    print(missing_config_message(cwd), file=sys.stderr); return 1
try:
    config = load_config(path, available_protocols())
except ConfigError as e:
    print(f"配置错误（{path}）：{e}", file=sys.stderr); return 1
setup_logging(paths.logs_dir(), config.secrets())  # 日志里自动打码所有 api_key
return asyncio.run(run_app(config, ...))
```

几个值得注意的写法：

- **`import mycoder.providers` 放在函数里**：这个 import 的目的是触发 `providers/__init__.py` 里的 `register_protocol(...)`。放在函数里而不是文件顶部，是为了 `--version` 这种快速路径不必加载 httpx 等重依赖。
- **可接受的协议列表是传进 `load_config` 的**（`available_protocols()`），而不是 config.py 自己 import providers。这样 config 模块不依赖 provider 模块，依赖方向始终是 `providers → config`。
- **返回码而不是抛异常**：`run()` 返回 int，`main()` 统一 `sys.exit`。测试时直接调 `run([...])` 断言返回值即可。
- `run_app()`（`cli.py:123`）在 ch02 时只是 `await app.run_async()`；ch07 起它变成「在同一个事件循环里先连 MCP、再跑 TUI、最后关连接」，所以要 `asyncio.run(run_app(...))` 而不是直接 `app.run()`。

### `paths.py`

所有路径函数化（`mycoder_home()`、`user_config_path()`、`find_config()`…）。好处：测试里 monkeypatch `Path.home` 就能把整个程序重定向到临时目录。后面每一章新增的磁盘位置（settings、mcp、memory）都加到这个文件里，可以把它当成「mycoder 在磁盘上的全部足迹」的目录。

---

## 4. 配置：`config.py`

### 4.1 数据结构

```python
@dataclass(frozen=True)
class ProviderConfig:            # config.py:44
    name: str
    protocol: str
    model: str
    api_key: str = field(repr=False)   # 不进默认 repr
    base_url: str | None = None
    thinking: bool = False
    context_window: int | None = None  # （ch08 加的）
```

- `frozen=True`：运行期间活动 provider 不可更改（spec F2），用类型系统保证。
- `api_key` 用 `field(repr=False)`，又手写了 `__repr__`（`config.py:64`）把 key 换成 `masked_key()`。**目的：任何地方 `print(cfg)` / 日志 / 异常信息都不会泄露密钥。**
- `mask_key()`（`config.py:38`）：长度 ≥8 显示 `sk-****abcd`，否则全打码。日志过滤器和错误信息都复用它。

### 4.2 `load_config()` 的校验顺序（`config.py:98`）

1. 文件不存在 → `ConfigError`
2. `yaml.safe_load` 失败 → `ConfigError(...) from None`
   `from None` 很关键：它切断异常链，用户只看到一行中文，而不是 YAML 库的堆栈。
3. 顶层不是 dict / `providers` 不是非空列表 → 报错
4. 逐项：必填字段（`REQUIRED_FIELDS`）必须是**非空字符串**；`protocol` 必须在已注册列表中；`base_url` 若给出必须非空；`thinking` 必须是 bool（`None` 视为 `False`，兼容 YAML 里写了 `thinking:` 但没值）；名称不可重复。
5. 错误信息里用 `label` 指明是哪个 provider——有名字用名字，没名字用「第 N 个」。

> 小细节：`isinstance(window, bool)` 的排除（`config.py:140`）。Python 里 `True` 是 `int` 的子类，不排除的话 `context_window: true` 会被当成 1。

---

## 5. Provider 层

### 5.1 统一接口：`providers/base.py`

上层（TUI、后来的 Agent Loop）只依赖这些类型：

```python
ChatMessage(role, content, tool_calls=(), tool_call_id=None, reasoning=None)
StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent | UsageEvent
class Provider(ABC):
    DEFAULT_BASE_URL: ClassVar[str]
    def stream_chat(system, messages, *, thinking, tools=(), reminder="") -> AsyncIterator[StreamEvent]
```

ch02 时只有 `ThinkingDelta` 和 `TextDelta`；`ToolCall/ToolSpec/ToolCallsEvent`（ch03）、`UsageEvent`（ch04）、`SystemPrompt` 和 `reminder`（ch05）是后面加的。**这个文件的演进本身就是整个项目的缩影：接口只增不改。**

`base_url` 属性（`base.py:91`）：配置了 `base_url` 用配置的，否则用子类的 `DEFAULT_BASE_URL`，统一去掉结尾 `/`。

### 5.2 SSE 解析：`providers/sse.py`

LLM 流式响应是 Server-Sent Events 格式：

```
data: {"choices":[{"delta":{"content":"你"}}]}

data: {"choices":[{"delta":{"content":"好"}}]}

data: [DONE]
```

`iter_sse()`（`sse.py:16`）按 WHATWG 规范实现：

- 空行 = 一个事件结束，把累积的多行 `data` 用 `\n` 拼起来产出；
- `:` 开头是注释（服务端心跳常用），跳过；
- `name: value` 只去掉**一个**前导空格（规范要求）；
- 流结束时若还有残留 data，也产出（容错）。

它是一个 **async generator 套 async generator**：输入是 `resp.aiter_lines()`，输出是 `SSEEvent`。没有缓冲整个响应，所以首字延迟最低。

### 5.3 协议实现：`providers/openai_compat.py`

DeepSeek 和 OpenAI 都是 Chat Completions 协议，所以共享一个基类 `OpenAICompatProvider`，子类只覆盖：

```python
class DeepSeekProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://api.deepseek.com"
    def thinking_params(self): return {"thinking": {"type": "enabled"}}

class OpenAIProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://api.openai.com/v1"
    def thinking_params(self): return {"reasoning_effort": "medium"}
```

这是典型的**模板方法模式**：流程在基类，差异点做成抽象方法。

**`_build_request()`（`openai_compat.py:43`）** 组装 URL、headers、body：

- `Accept: text/event-stream` + `"stream": True`
- `stream_options.include_usage`（ch04 加的）让服务端在最后一个 chunk 带 token 用量
- `if thinking: body.update(self.thinking_params())`

**`stream_chat()`（`openai_compat.py:89`）** 的异常处理是本章最值得细读的一段：

```python
started = False
try:
    async with self._client.stream("POST", url, ...) as resp:
        started = True
        if resp.status_code != 200:
            await resp.aread()                       # 读完错误体再映射
            raise map_http_error(resp.status_code, resp.text, secrets)
        async for event in self._iter_events(resp, secrets):
            yield event
except httpx.ReadTimeout as e:
    if started: raise StreamInterruptedError(...)    # 已经开始收了 → "中途断开"
    raise NetworkError(...)                          # 还没连上 → "网络不可达"
...
```

`started` 标志区分了两种对用户意义完全不同的失败：「根本没连上」（检查网络/base_url）和「回到一半断了」（重发即可）。所有异常都 `from None` 并经过 `redact()` 打码。

**`_iter_events()`（`openai_compat.py:124`）**：

- `data == "[DONE]"` → 正常结束，`return`；
- 非 JSON 的 data → 记日志、跳过（有些代理会插入奇怪内容）；
- chunk 里带 `error` 字段 → 服务端在流中途报错（`tests/fixtures/sse/inline_error.txt` 就是这种情况）；
- `delta.reasoning_content` → `ThinkingDelta`；`delta.content` → `TextDelta`；
- **循环自然结束但没见到 `[DONE]`** → `StreamInterruptedError("连接在回复完成前关闭")`（`openai_compat.py:163`）。这一行保证了「截断的回复」不会被当成成功。

**注意 `stream_chat` 本身是 async generator**：调用方 `async for` 时才真正发请求；调用方所在的 task 被 cancel 时，`async with` 会关闭连接——这就是后面 Esc 取消能立刻断开 HTTP 的原因。

### 5.4 注册表：`providers/registry.py`

一个模块级 dict：`register_protocol(name, factory)` / `create_provider(cfg, client)` / `available_protocols()`。重复注册直接 `ValueError`。新增协议 = 写一个子类 + 在 `providers/__init__.py` 注册一行，不用改任何上层代码。

### 5.5 错误分类：`providers/errors.py`

```
ProviderError(title, hint, detail, status)
 ├─ AuthError            401/403
 ├─ NotFoundError        404，或 400 且消息含 "model"
 ├─ RateLimitError       429
 ├─ ServerError          5xx
 ├─ BadRequestError      其他 4xx
 │   └─ ContextTooLongError   （ch08 加的）
 ├─ NetworkError         连不上
 ├─ StreamInterruptedError    中途断开
 └─ InternalError        mycoder 自己的 bug
```

每个子类用 `ClassVar` 定义 `title` 和 `hint`，UI 只需显示 `✗ {title}：{detail}` + 灰色 `hint`（见 `widgets.py:544 _show_error`）。**错误→提示文案的映射放在异常类里，而不是 UI 里**，UI 完全不用 `isinstance` 判断。

`_extract_message()` 兼容三种常见错误体：`{"error":{"message":..}}`、`{"error":".."}`、`{"message":..}`，都不是就截取原文前 500 字。

---

## 6. 对话历史：`conversation.py`

ch02 版本非常简单：一个 `list[ChatMessage]`。最终版（`conversation.py:15`）的核心约定在 docstring 里：

> Only complete, well-formed segments are committed, so the history can always be sent as-is in the next request.

即 **「历史永远是合法的请求」**。用户消息不是发出去就加，而是这一轮成功结束后，用户消息和助手回复**一起** `commit`。失败/取消的轮次什么都不留，所以下次请求不会出现「只有 user 没有 assistant」这种破损上下文。

`on_commit / on_replace` 回调（ch09 加的）用于把历史同步写盘；`replace()`（ch08）用于压缩后整体替换。

---

## 7. TUI

### 7.1 布局：`MyCoderApp.compose()`（`tui/app.py:158`）

```
┌ VerticalScroll#chat ─────────────────┐
│ Banner（YHY 字符画 + 版本 + cwd）      │
│ ReadyLine（快捷键提示）                │
│ UserMessage / AssistantMessage ...    │  ← 对话时不断 mount
└──────────────────────────────────────┘
 ❯ [PromptInput#prompt              ]     ← Horizontal#prompt-row
 [CompletionMenu]                          （ch10）
 [StatusBar: 模式 | 用量 | 模型]
```

样式在 `app.tcss`，用 Textual CSS 写（圆角边框、颜色、高度）。

### 7.2 选择 provider（`app.py:186 on_mount` / `select_provider.py`）

```python
if len(providers) == 1:
    self._activate(providers[0])
else:
    self.push_screen(ProviderSelectScreen(providers), callback=self._activate)
```

`ProviderSelectScreen` 是 `Screen[ProviderConfig]`——泛型参数就是 `dismiss()` 的返回类型。选中后 `self.dismiss(provider)`，Textual 把它交给 `callback=self._activate`。Esc 绑定 `app.quit` 直接退出。这是 Textual 里「模态选择 → 回调」的标准写法，ch09 的 `/resume` 选择屏也是同一个模式。

`_activate()`（`app.py:202`）在 ch02 时只做：创建 httpx 客户端 → `create_provider` → 设置状态栏模型名 → 聚焦输入框。最终版里它膨胀成了整个系统的「装配车间」（工具注册、权限、Agent、记忆、Skill、Hook、团队……），后面各章会回来看它。

### 7.3 输入框：`PromptInput`（`widgets.py:582`）

继承 `TextArea`，重写 `_on_key`：

- `enter` → 发 `Submitted(text)` 消息并清空；空白内容忽略；
- `ctrl+j` → 插入换行（最初用 Alt+Enter，后来改为 Ctrl+J，因为 Windows 终端对 Alt+Enter 有全屏快捷键冲突，见提交 `504ea12`）；
- 其他键交给父类。

还有一段 Textual bug 的补丁：`undo()/redo()` 捕获 `ValueError` 并重建折行数据（提交 `e3bfa34`，多行粘贴后撤销会让整个 app 崩溃）。**在 UI 框架边缘打补丁时，把原因写在注释里**，这是个好习惯。

### 7.4 一轮对话的渲染：`AssistantMessage` + `TurnTimer` + `TextSegment`

- `TurnTimer`（`widgets.py:149`）：0.1 秒刷一次，显示 `⠋ Imagining… (3s)`；收到第一个字后变成 `⠋ (3s)`；结束固定为 `(12s)`。`clock` 可注入，测试里用假时钟。
- `TextSegment`（`widgets.py:196`）：流式期间 `append()` 只更新纯文本（便宜）；`close()` 时一次性换成 Markdown 渲染。**流式渲染 Markdown 会因为未闭合的代码块等反复跳动，而且每次都重新解析很慢**，所以选择「先纯文本，后 Markdown」。
- `AssistantMessage`（`widgets.py:408`）：容器，`compose()` 先放计时器和错误块，后续内容都 `mount(widget, before=self.timer)`，保证计时器永远在底部。

### 7.5 性能优化：`CachedRender` 与 `FastCodeBlock`（`widgets.py:78-127`）

提交 `4d2b8fe` 加的。问题：Textual 每次布局（滚动、改窗口大小、鼠标悬停）都会重新 render 所有可见组件，而 Rich 的 Markdown 每次都重新解析、重新用 Pygments 高亮代码，历史一长就卡。

两层缓存：

1. `_highlight()` 用 `lru_cache` 缓存 **(代码, 语言, 主题) → 高亮结果**。高亮与宽度无关，所以可以全局缓存。
2. `CachedRender` 包住整个 Markdown，按 **(宽度, 对齐, 溢出, 不换行)** 缓存渲染好的行（Segment 列表），最多 8 种宽度。

这是「**把与宽度无关的计算和与宽度相关的计算分开缓存**」的好例子。

### 7.6 跟随滚动

`_at_bottom()`（`app.py:826`）：如果用户本来就在底部，新内容到来后 `scroll_end`；如果用户往上翻了，就不打扰。注意 `_maybe_scroll` 是在新内容布局**之前**调用的，所以判断的是「用户原来在哪」。

### 7.7 忙碌保护与 Ctrl+C

- `busy` 属性 = `self.turn is not None`。回复进行中 Enter 提交的文本会被 `_give_back()` 放回输入框（`app.py:538`），不会丢。
- `self.turn` 在 `_launch()` 中**同步**赋值（`app.py:781` 注释：同一 tick 里的第二次 Enter 也会被拒）。
- `action_interrupt`（`app.py:485`）：忙时取消本轮，空闲时退出。`Binding(..., priority=True)` 保证即使焦点在输入框里，Ctrl+C 也先到 App。

---

## 8. 日志脱敏：`logging_setup.py`

```python
class RedactingFilter(logging.Filter):
    def filter(self, record):
        message = record.getMessage()           # 先把 % 参数格式化进去
        for secret in self._secrets:
            message = message.replace(secret, mask_key(secret))
        record.msg = message; record.args = None   # 防止 handler 再格式化一次
        return True
```

要点：必须先 `getMessage()` 再替换，否则密钥藏在 `args` 里会漏网；替换后把 `args` 置空。再加上 `ProviderConfig.__repr__` 打码、`errors.redact()` 打码，形成三道防线——这正是 spec 里「密钥不会出现在界面、日志或错误信息中」的实现方式。

`logger.propagate = False`：TUI 占用终端，日志绝不能输出到 stderr，否则会把全屏界面搞乱。

---

## 9. 测试是怎么做的

- `tests/fixtures/sse/*.txt`：录制好的 SSE 响应样本（正常文本、DeepSeek 思考、工具调用、中途报错、截断），`test_sse.py` / `test_providers.py` 用 `httpx.MockTransport` 回放。
- `test_tui.py`：Textual 的 `app.run_test()` + `pilot.press(...)` 做无头 UI 测试，`client_factory` 参数就是为了注入假的 httpx 客户端。
- `test_e2e.py`：离线端到端（假服务器），对应 checklist 场景 4。

**可注入的依赖**（`client_factory`、`clock`）是这个项目能离线测试 UI 的关键，后面每章都沿用。

---

## 10. 读完本章你应该能回答

1. 为什么 `load_config` 的错误都要 `from None`？
2. `stream_chat` 里的 `started` 标志解决了什么问题？
3. 为什么失败的轮次不写入 `Conversation`？如果写入会怎样？
4. 为什么流式时显示纯文本、结束才渲染 Markdown？
5. 新增一个「Moonshot（OpenAI 兼容）」协议需要改哪几个文件？
   （答：新建 `providers/moonshot.py` 继承 `OpenAICompatProvider`，在 `providers/__init__.py` 注册；其他都不用动。）
