# ch08 上下文管理 Plan

## 架构概览

新增一个与 UI 无关的 `mycoder.context` 包，负责上下文管理的全部纯逻辑；Agent 循环在固定的几个点调用它；TUI 只负责命令分发和把压缩事件渲染成提示。

| 组件 | 职责 |
|------|------|
| `context.limits` | 全部内置常量（阈值、预览大小、重试次数等） |
| `context.tokens` | 字符计数与 `TokenEstimator`（锚点 + 字符 ÷ 3.5） |
| `context.session` | 会话 id、`SessionRuntime`（跨轮状态：估算器、熔断、最近文件、会话目录） |
| `context.offload` | 第一层：大工具结果落盘 + 冻结预览 |
| `context.compact` | 第二层：分组、切分、摘要请求（含 PTL 重试）、解析、组装新历史 |
| `context.recovery` | 压缩后的恢复信息：边界说明、最近文件、工具清单 |
| `providers.errors` | 新增 `ContextTooLongError`，`map_http_error` 识别两协议的超限报文 |
| `config` | `ProviderConfig.context_window` 字段、校验、按协议默认值 |
| `conversation` | 新增 `replace()`，压缩成功时整体替换历史 |
| `agent.loop` | 请求前自动压缩、撞墙兜底、落盘接入、最近文件记录、锚点更新、`start_compact()` |
| `agent.events` | `CompactStarted / CompactFinished / CompactFailed / CompactSkipped` |
| `tui.commands` | 内置命令表 `BUILTIN_COMMANDS`、输入解析、帮助文本 |
| `tui.app` / `tui.widgets` | 命令分发、`/compact` 运行、压缩提示渲染 |

## 核心数据结构

### limits（模块常量）

```python
CHARS_PER_TOKEN = 3.5
TOOL_RESULT_MAX_BYTES = 50_000        # F4-1 单个结果
MESSAGE_RESULTS_MAX_BYTES = 200_000   # F4-2 单条消息合计
PREVIEW_MAX_LINES = 20
PREVIEW_MAX_BYTES = 2048
COMPACT_RESERVE_TOKENS = 33_000       # F5-1 阈值 = window - reserve
MIN_CONTEXT_WINDOW = 40_000           # F2-3
TAIL_MIN_TOKENS = 10_000              # F5-2
TAIL_MIN_MESSAGES = 5
PTL_SINGLE_DROPS = 3                  # F5-5
PTL_DROP_FRACTION = 0.2
MAX_AUTO_FAILURES = 3                 # F5-7
RECENT_FILES_MAX = 5                  # F6-1
RECENT_FILE_MAX_TOKENS = 5000
DEFAULT_CONTEXT_WINDOWS = {"deepseek": 128_000, "openai": 128_000}
FALLBACK_CONTEXT_WINDOW = 128_000     # 其它（测试用 fake）协议
```

### TokenEstimator

```python
class TokenEstimator:
    def anchor(self, input_tokens: int, request_chars: int) -> None
    def reset(self) -> None
    def estimate(self, request_chars: int) -> int
        # 有锚点: anchor_tokens + ceil(max(0, request_chars - anchor_chars) / 3.5)
        # 无锚点: ceil(request_chars / 3.5)
    @property has_anchor: bool

def message_chars(m: ChatMessage) -> int      # content + reasoning + 每个 tool_call 的 name/arguments
def request_chars(system: SystemPrompt, tools: Sequence[ToolSpec],
                  messages: Sequence[ChatMessage]) -> int   # 工具按 JSON 序列化计字符
def tokens_of(text: str) -> int               # ceil(len / 3.5)
```

「锚点之后新增的内容」用整个请求字符数之差表示：锚点记录当时请求的字符数，之后的请求只把多出来的字符换算成 token。

### SessionRuntime

```python
def new_session_id(now: float | None = None) -> str   # f"{int(now)}-{secrets.token_hex(4)}"

@dataclass
class SessionRuntime:
    root: Path
    session_id: str = field(default_factory=new_session_id)
    estimator: TokenEstimator
    auto_failures: int = 0
    auto_disabled: bool = False
    _recent: dict[Path, int]          # path -> 递增序号（越大越新）

    @property session_dir -> root/.mycoder/sessions/<id>      # 只算路径，不创建
    @property tool_results_dir -> session_dir/tool-results
    def touch_file(self, path: Path) -> None
    def recent_files(self, limit=RECENT_FILES_MAX) -> list[Path]   # 最新在前
    def should_auto_compact(self, estimate: int, window: int) -> bool
    def record_auto_failure(self) -> bool       # 返回是否刚刚触发熔断
    def record_success(self, manual: bool) -> None   # 清零；manual 时也解除熔断
```

### 落盘

```python
@dataclass(frozen=True)
class OffloadOutcome:
    messages: list[ChatMessage]
    offloaded: int                # 落盘（或退回截断）的条数，用于日志
    bytes: int

def offload_results(messages: list[ChatMessage], results_dir: Path) -> OffloadOutcome
def make_preview(content: str) -> str          # 前 20 行，再按 UTF-8 截到 2048 字节（不切坏字符）
```

只处理 `role == "tool"` 的消息；替换后的消息是新的 `ChatMessage`，写入历史后不再改动 → 预览天然冻结（F4-3）。文件名 = 工具调用 id 经过安全化（只保留 `[A-Za-z0-9_-]`，空则用序号），写入 UTF-8。

预览文本：

```
<预览>
…
[结果过大（N 字节），完整内容已保存到 <绝对路径>，可用 read_file 分段读取]
```

失败时最后一行为 `[结果过大（N 字节），完整结果未能保存，以上仅为截断预览]`。

### 压缩

```python
class Trigger(Enum): AUTO="auto"; MANUAL="manual"; EMERGENCY="emergency"

class CompactError(Exception)             # 消息即展示给用户的原因

def group_messages(history) -> list[list[ChatMessage]]
    # 带 tool_calls 的 assistant 与紧随其后的 tool 结果为一组；其余每条一组
def split_history(history) -> tuple[list, list] | None
    # 从尾部按组累加，直到 tokens >= TAIL_MIN_TOKENS 且 条数 >= TAIL_MIN_MESSAGES；
    # 剩下的（old）为空则返回 None（无可压缩）
def render_transcript(messages) -> str     # 旧历史转成纯文本记录
async def summarize(provider, old) -> tuple[str, UsageEvent | None]
    # 不带工具；单条 user 消息 = 记录 + 9 节指令；ContextTooLongError 时
    # 前 3 次各丢最旧 1 组，之后每次丢 ceil(20%) 组；丢空仍失败 → CompactError
    # 其它 ProviderError → CompactError("<title>：<detail>")
def parse_summary(text) -> str             # 取 <summary> 内容，去掉 <analysis>；为空 → CompactError
def assemble(summary, recovery, tail) -> list[ChatMessage]
    # [user(边界说明 + 摘要 + 恢复信息)] + ([assistant(确认)] 若 tail[0] 是 user) + tail
```

摘要请求把旧历史渲染成一段文本放进一条 user 消息，而不是原样回放消息。理由：不带工具定义时回放 `tool_calls` 有协议风险；DeepSeek 思考模式对 `reasoning_content` 回传有要求；纯文本两协议都稳定。

紧跟摘要消息插入一条简短的 assistant 确认，避免出现两条连续 user 消息。

### 恢复信息

```python
def build_recovery(files: list[Path], tool_names: list[str], root: Path) -> str
    # "## 最近操作的文件" + 每个文件 "### <相对路径>\n```\n内容\n```"
    #    （超过 5000 token ≈ 17500 字符则截断并加 "(content truncated)"；
    #     不存在 / 二进制 / 读不了的跳过）
    # "## 当前可用工具\n" + 逗号分隔的名称
BOUNDARY_NOTICE = "（之前的对话已被压缩成以下摘要。请基于摘要继续工作，不要向用户复述摘要。）"
```

### 错误

```python
class ContextTooLongError(BadRequestError):
    title = "上下文过长"
    hint = "可以输入 /compact 压缩上下文后重试"
```

识别：状态码 400 或 413，且消息匹配 `maximum context length|context_length_exceeded|context length|reduce the length|too many tokens|prompt is too long`（不区分大小写）。这一判断放在 `"model" in message` 之前，因为超限报文里含 "model" 一词。

`BadRequestError.hint` 改为「查看上面的服务端信息（例如上下文过长时可使用 /compact）」。

### 事件

```python
@dataclass(frozen=True) class CompactStarted:  trigger: Trigger
@dataclass(frozen=True) class CompactFinished: trigger: Trigger; before: int; after: int
@dataclass(frozen=True) class CompactFailed:   trigger: Trigger; reason: str; disabled: bool = False
@dataclass(frozen=True) class CompactSkipped:  reason: str      # /compact 时历史太短
```

### 命令

```python
@dataclass(frozen=True)
class Command:
    name: str               # "compact"（不带斜杠）
    description: str
    takes_args: bool
    run: Callable[[MyCoderApp, str], None]

BUILTIN_COMMANDS: tuple[Command, ...]   # compact, do, exit, plan

@dataclass(frozen=True)
class ParsedCommand:
    name: str; args: str; command: Command | None

def parse_command(text: str) -> ParsedCommand | None
    # 第一个词匹配 ^/[A-Za-z][A-Za-z0-9_-]*$ 才算命令，否则 None（普通消息）
def help_text() -> str
```

## 模块设计

### config
**职责：** `ProviderConfig` 增加 `context_window: int | None = None` 与属性 `window`（未配置时取 `DEFAULT_CONTEXT_WINDOWS.get(protocol, FALLBACK)`），`__repr__` 带上它。`load_config` 校验：必须是 int、不能是 bool、要 ≥ 40000，否则报 `供应商 X：context_window 必须是不小于 40000 的整数`。
**依赖：** `context.limits`（只有常量，不形成循环）。

### Agent（loop.py）
**新增构造参数：** `runtime: SessionRuntime | None`，默认 `SessionRuntime(ctx.cwd)`。
**每次请求前（`_run` 的循环体内）：**
1. `msgs = snapshot + pending`；`est = estimator.estimate(request_chars(system, tools, msgs))`
2. 若 `runtime.should_auto_compact(est, window)` → `await self._compact(AUTO, ...)`，结果不影响继续执行
3. 用最新的 snapshot 发请求；捕获 `ContextTooLongError`：本次请求还没重试过 → `_compact(EMERGENCY)`，成功则重试，失败则把原错误抛出；第二次超限直接抛出（走现有的 `TurnFailed`）
4. 收到 usage → `estimator.anchor(u.input_tokens, 本次请求字符数)`

**工具执行后：**
- `tool_msgs = await asyncio.to_thread(offload_results, ...)`，之后才 `running = None`，再提交历史；
- 取消分支同步调用 `offload_results`（取消分支内不允许 await）；
- 对执行成功的 `read_file` / `write_file` / `edit_file` 调用 `runtime.touch_file(ctx.resolve(path))`。

**`_compact(trigger, emit, tools, pending) -> bool`：**
- `split_history` 为 None：MANUAL 发 `CompactSkipped`，EMERGENCY 发 Started + Failed，AUTO 静默返回 False；
- 发 `CompactStarted`；`summarize`（其 usage 以 `UsageReport` 发出，但不作锚点）；
- `build_recovery` 放进线程执行；`assemble`；`conversation.replace`；`estimator.reset()`；`runtime.record_success(manual)`；
- 发 `CompactFinished(before, after)`，after 为新请求的纯字符估算；
- `CompactError`：AUTO 时 `record_auto_failure()`，发 `CompactFailed(disabled=刚熔断)`，返回 False；
- 取消在 `replace` 之前传播，历史不变（N2）。

**`start_compact(mode) -> Turn`：** 后台任务跑 `_compact(MANUAL)`，结束时发 `TurnEnded`（COMPLETED / CANCELLED / ERROR），与普通轮次共用 `Turn`，因此 Esc / Ctrl+C 取消自动可用。

### TUI
- `app.on_prompt_input_submitted`：忙碌检查不变 → `parse_command`：
  - None → 普通消息；
  - 未知 → `ModeNotice(未知命令 + help_text())`；
  - 带参数但不接受 → 提示不接受参数；
  - 否则 `cmd.run(app, args)`。
- `/compact` → `_start_compact()`：挂 `UserMessage("/compact")` + `AssistantMessage`，`self.turn = agent.start_compact(mode)`，复用 `_consume`。
- `AssistantMessage.apply` 处理四个压缩事件，在计时行之前挂 `ContextNotice`：
  - 开始：dim；
  - 完成：绿色「已压缩，token 从 X 降至 Y」；
  - 失败：黄色「压缩失败：原因」，`disabled` 时再加一行停用提示；
  - 跳过：dim「上下文较短，无需压缩」。
- `READY_TEXT` 加上「/compact 压缩」。

## 模块交互

```
TUI 输入 ──parse_command──► 普通消息 → Agent.start_turn ─┐
                └─/compact──► Agent.start_compact ──────┤
                                                        ▼
Agent._run 每次请求前: tokens.request_chars → runtime.estimator.estimate
        → runtime.should_auto_compact? → _compact(AUTO)
        → provider.stream_chat ──ContextTooLongError──► _compact(EMERGENCY) → 重试一次
        → usage → estimator.anchor
    工具执行后: offload.offload_results(runtime.tool_results_dir) → conversation.commit
                runtime.touch_file
_compact: compact.split_history → compact.summarize(provider) → recovery.build_recovery
          → compact.assemble → conversation.replace → estimator.reset → 事件
事件 → AssistantMessage.apply → ContextNotice
```

依赖方向：

```
context.limits ← config
context.* ← providers.base / providers.errors / agent.collector
agent ← context
tui ← agent
```

无环（`context.compact` 用 `agent.collector.collect`，`collector` 不依赖 `context`）。

## 文件组织

```
src/mycoder/
├── context/
│   ├── __init__.py   — 导出
│   ├── limits.py     — 常量
│   ├── tokens.py     — TokenEstimator、request_chars、tokens_of
│   ├── session.py    — new_session_id、SessionRuntime
│   ├── offload.py    — offload_results、make_preview
│   ├── compact.py    — Trigger、CompactError、group/split/render/summarize/parse/assemble、提示词
│   └── recovery.py   — BOUNDARY_NOTICE、build_recovery
├── providers/errors.py   — ContextTooLongError、识别
├── config.py             — context_window
├── conversation.py       — replace()
├── agent/events.py       — 压缩事件
├── agent/loop.py         — 接入
├── agent/__init__.py     — 导出新事件
├── tui/commands.py       — 新建：Command、BUILTIN_COMMANDS、parse_command、help_text
├── tui/app.py            — 命令分发、_start_compact
└── tui/widgets.py        — ContextNotice、apply 分支、READY_TEXT
tests/
├── test_context_tokens.py / test_context_session.py / test_context_offload.py
├── test_context_compact.py / test_context_recovery.py
├── test_loop_context.py      — Agent 集成（自动 / 兜底 / 熔断 / 落盘 / 取消）
├── test_tui_commands.py      — 命令表与 /compact UI
└── 修改 test_config.py、test_errors.py
.gitignore                    — .mycoder/sessions/
README.md、pyproject.toml（0.8.0）、src/mycoder/__init__.py
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 新增内容的计量 | 请求总字符数与锚点时字符数之差 | 不必追踪「哪些消息在锚点之后」，压缩、落盘后依然正确（压缩后直接清锚点） |
| 摘要请求的形式 | 旧历史渲染成纯文本，放进单条 user 消息，不带工具 | 避免无工具定义时回放 tool_calls、DeepSeek reasoning 回传等协议坑 |
| 连续 user 消息 | 摘要后视需要插入 assistant 确认 | DeepSeek 部分模型拒绝连续同角色消息 |
| PTL 错误类型 | `ContextTooLongError` 继承 `BadRequestError` | 独立类别、独立提示，同时不破坏已有按「请求被拒绝」处理的代码和测试 |
| 冻结预览 | 落盘时生成新消息写入历史，此后不再改动 | 最简单的冻结方式，前缀逐字节稳定 |
| 落盘时机 | 工具执行完、提交历史前，放进线程执行 | 满足 F4-5 与 N4；UI 已经拿到原始结果 |
| 自动压缩时历史太短 | 静默跳过，不计失败 | 小窗口时阈值可能低于尾部下限，属于正常情况，不应触发熔断 |
| 紧急压缩与熔断 | 紧急压缩不受熔断限制，也不计入熔断 | 撞墙时不压缩必然失败；熔断只管主动的自动压缩 |
| 熔断恢复 | 手动 `/compact` 成功后清零并解除 | spec F5-7 |
| `/compact` 的运行方式 | 复用 `Turn`（后台任务 + 事件流） | 取消、忙碌判定、计时、错误显示全部复用 |
| 命令识别 | 第一个词匹配 `/[A-Za-z][\w-]*` | 不误伤以 `/` 开头的路径 |
| 不接受参数的命令带参数 | 提示，不发给模型 | 原先 `/do x` 会作为普通文本发给模型，在命令表下语义模糊，提示更清晰 |
| 会话目录位置 | 工作目录（项目根）`.mycoder/sessions/` | 落盘文件在项目目录沙箱内，模型可用 read_file 读取，无需额外授权 |
| 不重复压缩刚生成的摘要（开发中补充） | 切分后旧部分只剩上次的摘要和确认消息时，视为无可压缩 | 小窗口下压缩后可能仍高于阈值；没有这条规则时每次请求都会对摘要再做摘要，白白多花一次请求 |
| 恢复信息不重复附尾部里的文件（验收中补充） | 尾部工具调用里读/写/编辑过的路径不再附加 | 真机 E1 发现压缩后 token 反而变多：尾部已原样含有最近读过的文件，恢复信息又附一遍 |
| 「降至 Y」的口径（验收中补充） | 用压缩前锚点的 token/字符 比例换算 Y | X 来自服务端锚点、Y 若按 字符÷3.5 估算两者口径不同；代码文本实际约 4–5 字符/token，Y 会被高估 |
| 旧部分过小不压缩（验收中补充） | 旧部分 < 2000 token 视为无可压缩（`MIN_COMPACT_TOKENS`） | 真机 E1：尾部要求 5 条消息、每次读文件占 2 条，第一次压缩的旧部分只有用户一句话，摘要反而更长 |
| 恢复文件总预算（开发中补充） | `min(5×5000, (窗口−33000)/2)` token；单文件仍 ≤ 5000 | 128000 窗口不受影响（25000）；小窗口时恢复内容不会立刻把上下文推回阈值以上 |
