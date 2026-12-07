# ch02 理解文档：数据结构与设计

> 依据：`docs/ch02/plan.md`，对照 ch02 结束时的代码（ch03 开始前的那次提交）。
> 本文不逐行讲代码，只讲清楚两件事：**有哪些数据结构、每个为什么长这样**；**这些结构怎么配合，形成一个可测试、可扩展的设计**。

---

## 1. 一句话概括

ch02 做的是一个「多协议 LLM 终端对话客户端」：读配置 → 选供应商 → 在全屏界面里多轮对话，回复流式显示，结束后渲染 Markdown。

整个设计可以压缩成一条数据流：

```
YAML ──load_config──► AppConfig ──选一个──► ProviderConfig ──create_provider──► Provider
                                                                               │
用户输入 ──► Conversation.run_turn ──(system, history+[user])──► Provider.stream_chat
                │                                                     │
                │◄────────── ThinkingDelta / TextDelta（StreamEvent）──┘
                │                     失败：ProviderError
                ▼
          TurnView（界面）：started / text / finished / failed
```

所有数据结构都围绕这条流定义：**配置**决定连谁，**消息**是发出去的东西，**流事件**是收回来的东西，**错误**是失败时收回来的东西，**TurnView** 是对话层通知界面的方式。

---

## 2. 分层与依赖方向

```
入口层   cli.py               找配置、校验、初始化日志、启动 App
界面层   tui/                 Textual 全屏界面（只认 TurnView 和 Provider 接口）
对话层   conversation.py      历史 + 单轮编排（不依赖 Textual）
供应商层 providers/           统一接口 + 两个协议实现 + SSE + 错误分类
基础     config / paths / logging_setup
```

依赖**只向下**，没有环（plan「依赖关系」一节）。最关键的两条边界：

| 边界 | 上层只知道 | 上层不知道 |
| --- | --- | --- |
| 对话层 → 供应商层 | `Provider.stream_chat()`、`StreamEvent`、`ProviderError` | HTTP、SSE、具体是 DeepSeek 还是 OpenAI |
| 对话层 → 界面层 | `TurnView` 协议的四个方法 | Textual、组件、样式 |

这两条边界决定了 ch02 的可测试性：对话层可以用假的 Provider + 假的 View 离线测试（N8），界面层可以用 Textual 的 Pilot 测试，供应商层可以用 httpx 的 MockTransport 测试。

---

## 3. 配置：`ProviderConfig` / `AppConfig`

```python
@dataclass(frozen=True)
class ProviderConfig:
    name: str
    protocol: str            # "deepseek" | "openai"，以登记表为准
    model: str
    api_key: str = field(repr=False)
    base_url: str | None = None   # None = 用协议的默认地址；已去掉末尾 "/"
    thinking: bool = False

    def __repr__(self): ...  # api_key 显示为 sk-****abcd

@dataclass(frozen=True)
class AppConfig:
    providers: list[ProviderConfig]   # 保持文件顺序，至少一项
    def secrets(self) -> list[str]: ...  # 所有 api_key，交给日志脱敏
```

### 设计要点

**1. `frozen=True`：配置一旦加载就不可变。**
配置会被 Provider、Conversation、状态栏、日志同时引用。不可变意味着谁拿到都不用担心被别人改掉，也可以放心当作字典的 key、放进 set。

**2. `name` 和 `protocol` 分开。**
`protocol` 决定「怎么说话」（用哪个实现类），`name` 是用户自己起的名字。这样同一个协议可以配多个条目，例如两个 `openai` 协议的条目，一个连官方、一个通过 `base_url` 连某个兼容服务。`name` 必须唯一，`protocol` 可以重复。

**3. `base_url: str | None`，而不是直接填默认值。**
`None` 表示「我没配，用协议默认的」。默认地址属于**协议**（`DEFAULT_BASE_URL` 是 Provider 子类的类属性），不属于配置。如果在加载配置时就把默认地址填进去，配置层就得知道每个协议的地址，职责就混了。

**4. 密钥安全是数据结构的一部分（N5）。**
- `field(repr=False)` + 自定义 `__repr__`：任何地方 `print(cfg)`、`log.info("%r", cfg)`、异常堆栈里出现 cfg，看到的都是掩码；
- `AppConfig.secrets()`：把所有 key 收集起来，交给日志的 `RedactingFilter` 和错误的 `redact()`，即使 key 出现在服务端返回的错误文本里，也会被替换掉。

**5. 校验集中在 `load_config`，并且有固定顺序。**
YAML 能解析 → 顶层是映射 → providers 是非空列表 → 每项是映射 → 四个必填字段是非空字符串 → protocol 已登记 → base_url / thinking 类型正确 → name 不重复。
任何一步失败都抛 `ConfigError`，带「第几个供应商、哪个字段、正确写法」，由 `cli.py` 打印后退出——**用户永远看不到 Python 堆栈**（N4）。

注意 `load_config(path, known_protocols)` 把「有哪些协议」作为参数传进来，而不是自己去 import 登记表。这让配置层不依赖供应商层，测试时也可以传任意协议名。

---

## 4. 消息：`ChatMessage`

```python
@dataclass(frozen=True)
class ChatMessage:
    role: Literal["user", "assistant"]
    content: str
```

### 设计要点

**1. 没有 `system` 角色。**
系统提示词不是对话历史的一部分，它是**每次请求的固定前缀**。所以 `stream_chat(system, messages, ...)` 把它作为单独的参数，历史里只存 user / assistant。好处：
- 历史就是纯粹的「你一句我一句」，不用担心 system 被重复存进去；
- 换系统提示词不需要改历史；
- 不同协议放置 system 的方式不同（Chat Completions 放在 messages 第一条，有的协议放在顶层字段），这个差异留给 Provider 处理。在 ch02 的 `OpenAICompatProvider._build_request()` 里，它被拼成 messages 的第一条。

**2. 与线上格式（wire format）解耦。**
`ChatMessage` 是内部结构，发请求时才转换成 `{"role": ..., "content": ...}`。以后加工具调用（ch03/ch04 给它加了 `tool_calls`、`tool_call_id` 和 `tool` 角色）时，内部结构和线上格式可以各自演进。

**3. 不可变。**
历史列表里的每条消息都不会被原地修改；`run_turn` 用 `[*self.history, user]` 构造本次请求的消息，是一个**新列表**，请求失败时原历史完全不受影响。

---

## 5. 流事件：`StreamEvent = ThinkingDelta | TextDelta`

```python
@dataclass(frozen=True)
class ThinkingDelta: text: str     # 推理过程（DeepSeek 的 reasoning_content）
@dataclass(frozen=True)
class TextDelta: text: str         # 正文
StreamEvent = ThinkingDelta | TextDelta
```

### 设计要点

**1. 为什么是「事件」，而不是直接返回字符串？**
流式响应里有两种完全不同的东西：思考过程和正文。如果 `stream_chat` 只吐字符串，就无法区分。用类型区分后，消费方只需 `isinstance` 判断。

**2. 为什么用两个 dataclass 的联合类型，而不是一个带 `kind` 字段的类？**
- 每种事件可以有自己的字段（以后的工具调用事件会带 id、name、参数，和文本完全不同）；
- 类型检查器能检查到是否处理了所有情况；
- 新增事件类型不影响已有类型。
后续章节确实在这里加了工具调用相关的事件、用量事件等，`ThinkingDelta` / `TextDelta` 不需要改。

**3. 思考增量在哪里被丢弃？**
在**对话层**（`Conversation.run_turn`）丢弃，而不是在供应商层。供应商层的职责是「忠实地把协议翻译成事件」，要不要显示思考是产品决策，属于上层。这样以后要显示思考过程时，只改对话层和界面，不碰协议实现。

**4. 为什么是 `AsyncIterator`？**
`stream_chat` 是一个 async generator：`async for event in provider.stream_chat(...)`。
- 调用方按需拉取，不需要回调；
- 取消调用方的任务（用户按 Ctrl+C 退出）会让 generator 停在 `await` 处，`async with client.stream(...)` 自动关闭 HTTP 连接——**取消即清理**，不需要额外代码。

---

## 6. SSE 事件：`SSEEvent`

```python
@dataclass(frozen=True)
class SSEEvent:
    event: str | None
    data: str
```

`iter_sse(lines)` 把文本行流按 SSE 规范组装成事件：空行结束一个事件，`data:` 多行用 `\n` 拼接，`:` 开头是注释，`id` / `retry` 忽略。

这是一个**与 LLM 无关**的通用层：它不知道 JSON、不知道 `[DONE]`。分两层解析：

```
字节流 ──httpx.aiter_lines──► 行 ──iter_sse──► SSEEvent ──_iter_events──► StreamEvent
                              （HTTP）        （SSE 规范）          （Chat Completions 语义）
```

每层只解决一个问题，因此可以单独测试：SSE 解析用固定的 fixture 文件测，协议语义用伪造的 SSE 流测。

---

## 7. 错误：`ProviderError` 体系

```python
class ProviderError(Exception):
    title: ClassVar[str] = "请求失败"     # 给用户看的标题
    hint:  ClassVar[str] = ""            # 给用户的建议
    def __init__(self, detail: str, status: int | None = None): ...
    # detail：具体信息（已脱敏）；status：HTTP 状态码，非 HTTP 错误为 None

AuthError            认证失败          401 / 403
NotFoundError        模型或地址不存在   404，或 400 且信息里提到 model
RateLimitError       请求被限流        429
ServerError          服务端错误        5xx
BadRequestError      请求被拒绝        其他 4xx
NetworkError         网络不可达        连不上、连接超时、还没开始就断了
StreamInterruptedError 回复中途断开    已经收到 200 之后断开、流里出现 error、没收到 [DONE]
```

### 设计要点

**1. `title` / `hint` 是类属性，`detail` / `status` 是实例属性。**
同一类错误的标题和建议永远相同（认证失败就是「请检查 api_key」），所以挂在类上；具体发生了什么（服务端返回的消息）每次不同，挂在实例上。界面只需显示 `✗ {title}：{detail}` + 灰色 `hint`，不用写任何 `if isinstance(...)`。

**2. 「什么时候断的」决定错误类型。**
`openai_compat.py` 用一个 `started` 标志区分：
- 还没拿到响应就失败 → `NetworkError`（用户该检查网络 / 地址）；
- 已经开始收流后失败 → `StreamInterruptedError`（用户重发就行）。
同样是 `ReadTimeout`，含义完全不同，给用户的建议也不同。

**3. 没有收到 `[DONE]` 也算失败。**
连接正常关闭不等于回复完整。如果流结束时没见到 `[DONE]`，抛 `StreamInterruptedError`——否则会把半截回复当成完整回复存进历史。

**4. 所有协议共用一套错误。**
对话层和界面只认 `ProviderError`，不管是哪家的服务。这是 N3（跨协议一致）在错误上的体现。

---

## 8. 供应商：`Provider` → `OpenAICompatProvider` → 具体协议

```python
class Provider(ABC):
    DEFAULT_BASE_URL: ClassVar[str] = ""
    def __init__(self, config: ProviderConfig, client: httpx.AsyncClient): ...
    @property
    def base_url(self) -> str:                 # 配置优先，否则用类上的默认值
        return (self._config.base_url or self.DEFAULT_BASE_URL).rstrip("/")
    @abstractmethod
    def stream_chat(self, system, messages, *, thinking) -> AsyncIterator[StreamEvent]: ...

class OpenAICompatProvider(Provider):          # Chat Completions 流式协议的完整实现
    @abstractmethod
    def thinking_params(self) -> dict: ...     # 唯一的差异点

class OpenAIProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://api.openai.com/v1"
    def thinking_params(self): return {"reasoning_effort": "medium"}

class DeepSeekProvider(OpenAICompatProvider):
    DEFAULT_BASE_URL = "https://api.deepseek.com"
    def thinking_params(self): return {"thinking": {"type": "enabled"}}
```

### 设计要点

**1. 三层继承，每层一个职责。**
- `Provider`：对上的**契约**（所有协议都必须满足）；
- `OpenAICompatProvider`：一种**线上协议**的实现（请求拼装、SSE 解析、异常映射）；
- `OpenAIProvider` / `DeepSeekProvider`：一个**厂商**的差异（默认地址 + 开启思考的参数）。

这是模板方法模式：流程写在父类，子类只填「钩子」`thinking_params()` 和类属性 `DEFAULT_BASE_URL`。两个厂商的子类各只有几行。

**2. `httpx.AsyncClient` 由外部注入，而不是 Provider 自己创建。**
- 测试时注入带 `MockTransport` 的 client，完全不联网（N8）；
- 连接池由 App 统一管理：`_activate` 时创建，`on_unmount` 时关闭；
- Provider 本身没有需要关闭的资源，生命周期很简单。

**3. `thinking` 是 `stream_chat` 的参数，不是 Provider 的状态。**
虽然 ch02 里它总是来自 `provider.config.thinking`，但作为参数意味着「同一个 Provider 的不同请求可以选择开不开思考」，接口不需要为此改动。

---

## 9. 协议登记表：`registry.py`

```python
ProviderFactory = Callable[[ProviderConfig, httpx.AsyncClient], Provider]
_REGISTRY: dict[str, ProviderFactory] = {}

register_protocol(name, factory)    # 重复登记会报错
available_protocols() -> list[str]  # 给 load_config 做校验
create_provider(config, client) -> Provider
```

### 设计要点

**1. 用「名字 → 工厂函数」的表，代替 `if protocol == "openai": ... elif ...`。**
新增协议 = 写一个类 + 登记一行，不改任何已有代码（开闭原则）。`providers/__init__.py` 在导入时登记两个内置协议。

**2. 登记表同时是配置校验的数据源。**
`load_config(path, available_protocols())`：配置里写了不存在的协议，在**启动时**就报错，并列出可选值；不会等到第一次发请求才失败。

**3. 存的是工厂而不是类。**
`Callable[[ProviderConfig, AsyncClient], Provider]` 比「Provider 的子类」更宽松，测试里可以登记一个返回假 Provider 的函数。

---

## 10. 对话层：`TurnView` 与 `Conversation`

### 10.1 TurnView：对话层对界面的全部要求

```python
class TurnView(Protocol):
    def started(self) -> None: ...                                   # 请求已发出
    def text(self, delta: str) -> None: ...                          # 一段正文
    def finished(self, elapsed: float) -> None: ...                  # 成功结束
    def failed(self, error: ProviderError, elapsed: float) -> None: ... # 失败
```

**为什么用 `Protocol` 而不是基类？**
`Protocol` 是结构化类型：任何有这四个方法的对象都算 TurnView，不需要继承。于是：
- `AssistantMessage`（Textual 组件，继承自 `Vertical`）直接实现这四个方法就是 TurnView，不用多重继承；
- 测试里的 `FakeView` 只是一个记录调用的普通类；
- `conversation.py` 完全不 import Textual。

**四个方法的生命周期是一个小状态机：**

```
started ──► text* ──► finished
   │          │
   └──────────┴──────► failed
```

每一轮一定是 `started` 开头，以 `finished` 或 `failed` 之一结尾（被取消时两者都不调用，因为程序在退出）。界面的计时器、Markdown 渲染、错误显示都挂在这几个时刻上。

**思考增量为什么不经过 TurnView？** 因为 F5 规定不显示思考，所以界面根本不需要知道它存在——接口里不出现用不到的东西。

### 10.2 Conversation：历史的唯一所有者

```python
class Conversation:
    provider: Provider
    system_prompt: str
    history: list[ChatMessage]          # 只在内存，退出即丢失
    _clock: Callable[[], float]         # 可注入，测试用假时钟

    async def run_turn(self, user_text: str, view: TurnView) -> None
```

`run_turn` 的流程：

```python
messages = [*history, ChatMessage("user", text)]   # 新列表，不动 history
view.started(); t0 = clock()
try:
    async for ev in provider.stream_chat(system_prompt, messages, thinking=cfg.thinking):
        TextDelta     → reply.append(ev.text); view.text(ev.text)
        ThinkingDelta → 丢弃
except ProviderError as e:
    view.failed(e, clock() - t0); return            # history 不变
# CancelledError 不捕获，直接向外传
history += [user, assistant("".join(reply))]        # 只有成功才写入
view.finished(clock() - t0)
```

### 设计要点：历史的不变量

**不变量：`history` 永远是完整的「user, assistant」对。**
- 成功：一次性追加两条；
- 失败：一条都不加（F11）。如果把用户消息先加进去、失败了再删，中间状态可能被别的代码看到，也容易漏删；
- 取消：也不加。`CancelledError` 不在 `except` 里，直接打断函数，追加历史的那一行根本不会执行。

这个不变量的意义：下一轮请求永远是合法的对话序列；失败的那一轮可以直接重发，不会出现两条连续的 user 消息。

**时钟可注入。** `clock=time.monotonic` 作为参数，测试传入假时钟就能断言耗时，不需要真的 sleep。用 `monotonic` 而不是 `time.time()`：系统时间被调整时耗时也不会变成负数。

---

## 11. 界面层的状态

### 11.1 `MyCoderApp`

```python
provider_config: ProviderConfig | None   # 选定之前为 None
conversation: Conversation | None        # 选定之后才创建
busy: bool                               # 一轮进行中 = True
```

- **`None` 表示「还没选」**：有多个 provider 时先进选择界面，`_activate(cfg)` 之后这两个字段才有值；
- **`busy` 是并发控制**：一轮进行中再按 Enter 直接忽略（F9）。它在提交时置 True，在 `_turn` 的 `finally` 里置 False——无论成功、失败、异常都会复位；
- **一轮对话在 worker 里跑**：`run_worker(self._turn(...), exclusive=True)`。worker 和界面在同一个事件循环里，网络等待时界面照样响应按键、滚动、刷新计时器（N1），而且不需要线程和锁。

### 11.2 `AssistantMessage`（实现 TurnView 的组件）

```python
_buffer: str          # 到目前为止收到的全部正文
_markdown: bool       # 是否已经渲染成 Markdown
body / timer / error  # 三个子组件
```

| 时刻 | body 显示 | 原因 |
| --- | --- | --- |
| 流式期间 `text()` | `Text(buffer)` 纯文本 | 每个增量都要立即显示（N2）；半截 Markdown 反复解析既慢又会闪烁（代码块没闭合时整段格式乱跳） |
| `finished()` | `Markdown(buffer)` | 内容完整了，渲染一次（F8） |
| `failed()` | 保留已有纯文本 + 红色错误 | 已经收到的内容对用户有参考价值，不清空 |

后来为了窗口缩放时不卡，加了 `CachedRender`（按宽度缓存渲染结果）和 `FastCodeBlock`（代码高亮结果缓存）——它们是性能优化，不改变上面的状态设计。

### 11.3 `TurnTimer`：用三个字段描述显示状态

```python
_start: float | None     # 开始时间；None = 还没开始
_got_text: bool          # 是否已收到第一段正文
_final: float | None     # 定格的总耗时；None = 还在跑
```

显示内容是这三个字段的**纯函数** `format_timer(elapsed, got_text, final, frame)`：

```
未收到正文：⠋ Imagining… (3s)
已收到正文：⠙ (5s)
已结束：     (7s)
```

把「显示什么」写成纯函数，测试时不需要启动界面，直接给参数断言字符串。定时器每 0.1 秒只做一件事：`frame += 1` 然后重新计算。

### 11.4 `PromptInput` 与自动滚动

- Enter 发送、Ctrl+J 换行：终端把 Enter 发成 CR、Ctrl+J 发成 LF，Textual 能原生区分（plan 的技术决策表里记录了放弃 Alt+Enter 和 Shift+Enter 的原因）；
- 输入框只负责发出 `Submitted(text)` **消息**，忙碌判断在 App。组件不知道全局状态，职责单一；
- 自动滚动：新增内容**前**先判断是否已在底部（`scroll_y >= max_scroll_y - 1`），只有本来在底部才跟随。用户往上翻看历史时不会被拉回去（AC17）。

---

## 12. 把数据结构串起来：一轮对话

```
PromptInput  Enter
   │ Submitted("帮我解释一下 asyncio")
   ▼
MyCoderApp   busy? → 否；"/exit"? → 否
   │ 挂 UserMessage + AssistantMessage(view)；busy = True
   │ run_worker(_turn)
   ▼
Conversation.run_turn
   │ messages = [*history, ChatMessage("user", ...)]          ← ChatMessage
   │ view.started()                                            ← TurnView
   ▼
OpenAICompatProvider.stream_chat(SYSTEM_PROMPT, messages, thinking)
   │ POST {base_url}/chat/completions                          ← ProviderConfig / DEFAULT_BASE_URL
   │ 行 → SSEEvent → JSON → ThinkingDelta / TextDelta          ← SSEEvent / StreamEvent
   ▼
Conversation  TextDelta → view.text()      ThinkingDelta → 丢弃
   │
   ├─ 成功：history += [user, assistant]；view.finished(t)
   └─ 失败：ProviderError → view.failed(err, t)；history 不变   ← ProviderError
   ▼
_turn finally: busy = False
```

---

## 13. 设计原则小结

| 原则 | 在 ch02 里的体现 |
| --- | --- |
| 不可变数据 | `ProviderConfig`、`AppConfig`、`ChatMessage`、`StreamEvent`、`SSEEvent` 全是 `frozen=True` |
| 依赖注入 | `httpx.AsyncClient`、`clock`、`client_factory`、`known_protocols` 都由外部传入 |
| 面向接口 | 界面只认 `Provider` 和 `TurnView`；对话层只认 `Provider`、`StreamEvent`、`ProviderError` |
| 开闭原则 | 新协议 = 新子类 + 登记一行；新事件类型 = 新 dataclass |
| 分层解析 | 字节 → 行 → SSE 事件 → 协议事件，每层可单独测试 |
| 失败不污染状态 | 历史只在成功时一次性追加；失败和取消都不改动 |
| 安全内建 | 密钥掩码写在 `__repr__` 里，脱敏写在日志 Filter 和错误构造里，不依赖调用方记得 |

---

## 14. 这些结构在后续章节怎么演进

理解 ch02 的设计，有助于看懂后面的改动为什么「改得动」：

- **ch03/ch04**：`ChatMessage` 增加 `tool` 角色、`tool_calls` / `tool_call_id` 字段，以及 `reasoning` 字段（思考文本需要回传给模型，但仍然不显示）；`StreamEvent` 增加 `ToolCallsEvent`、`UsageEvent`。「一轮编排」从 `Conversation` 移到 `agent/loop.py` 的 `Agent`，`Conversation` 退回成只管历史的类（`commit` / `replace` / `snapshot`），但「成功才一次性提交」的不变量保留了下来。`Provider` 接口和错误体系基本不变；
- **ch05**：`system: str` 变成 `SystemPrompt`（稳定部分 + 环境部分），为了命中前缀缓存。因为 system 一开始就是独立参数，这个改动不影响历史；
- **TurnView 的思想**延续为后来的事件流：对话层只发事件，界面消费事件，两边仍然互不依赖。

---

## 15. 自测问题

1. `ChatMessage` 为什么没有 `system` 角色？如果有，`run_turn` 要怎么改？
2. 思考增量为什么在对话层丢弃，而不是在 `OpenAICompatProvider` 里直接不产出？
3. 同样是 `httpx.ReadTimeout`，什么时候是 `NetworkError`，什么时候是 `StreamInterruptedError`？
4. 如果 `run_turn` 先 `history.append(user)` 再发请求，失败时会出现什么问题？
5. `TurnView` 换成抽象基类会带来什么麻烦？
6. 想加一个新的 OpenAI 兼容厂商（只是默认地址不同），需要改哪几个文件？
7. 为什么流式期间显示纯文本，而不是每收到一段就渲染一次 Markdown？
