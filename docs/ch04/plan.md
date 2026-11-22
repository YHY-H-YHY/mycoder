# mycoder ch04：Agent Loop Plan

> 基于已批准的 `docs/ch04/spec.md`。Python 3.10+，沿用 ch03 的手写 httpx 流式客户端（不使用官方 SDK）、Textual 全屏界面。

## 架构概览

ch04 不新增顶层依赖，在 ch03 的 `providers / tools / agent / conversation / prompts / tui` 之上扩展；其中 `agent.py` 单文件升级为 `agent/` 包：

- **`mycoder.agent`（重写，升级为包）**：ReAct 循环。拆成四个模块——`events`（对外事件类型与停止原因）、`collector`（流式收集双路）、`executor`（保序分批并发执行）、`loop`（`Agent` 与回合句柄 `Turn`：迭代、停止条件、历史收尾、Plan/Normal 模式）。Agent 在后台任务中运行循环，把事件放进队列；界面通过 `Turn.events()` 异步迭代消费，通过 `Turn.cancel()` 取消。Agent 不引用任何 `tui` 模块。
- **`mycoder.providers`（扩展）**：新增流事件 `UsageEvent`；`openai_compat` 请求体打开 `stream_options.include_usage`，从流末尾的 usage 块提取输入 / 输出 token 并上抛。`Provider.stream_chat` 签名不变（系统提示本来就由调用方传入，Plan Mode 后缀在 Agent 侧拼接）。
- **`mycoder.tools`（扩展）**：`Tool` 增类属性 `read_only`；read_file / glob / grep 为 `True`，write_file / edit_file / bash 为 `False`；`ToolRegistry.specs()` 增只读过滤参数。
- **`mycoder.conversation`**：不变（沿用"只提交完整片段"的约定）。
- **`mycoder.prompts`（扩展）**：去掉"每轮只能执行一次工具调用"的约定，改为多步推进约定；新增 `PLAN_MODE_REMINDER`、`EXECUTE_DIRECTIVE`。
- **`mycoder.tui`（扩展）**：识别 `/plan`、`/do`；持有当前模式与当前 `Turn`；Esc / Ctrl+C 按忙闲分派；`AssistantMessage` 改为消费事件（取代 ch03 的 `TurnView` 回调协议）；计时行显示迭代序号；状态栏显示模式徽标与累计用量；移除单轮上限提示。

依赖方向（无环）：`tools → providers.base`；`conversation → providers.base`；`agent → {providers, tools, conversation, prompts}`；`tui → {agent, tools, providers, prompts, config}`。

## 核心数据结构

### `mycoder.providers.base`（扩展）

```python
@dataclass(frozen=True)
class UsageEvent:
    """Token usage of one request, emitted at most once, just before the stream completes."""
    input_tokens: int
    output_tokens: int

StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent | UsageEvent
```

`stream_chat` 文档补充：若接口返回了用量，在流结束（`[DONE]`）时、`ToolCallsEvent` 之前产出一个 `UsageEvent`；未返回则不产出。

### `mycoder.tools`（扩展）

```python
class Tool(ABC):
    ...
    read_only: ClassVar[bool] = False  # True: no side effects; may run concurrently and in Plan Mode

class ToolRegistry:
    def specs(self, *, read_only: bool = False) -> list[ToolSpec]:
        """All tool specs in registration order; read_only=True keeps only read-only tools."""
```

`PreparedCall` 增一个只读属性：

```python
@property
def concurrent_safe(self) -> bool:
    """Read-only tools, and calls that already failed preparation (they never run)."""
    return self.error is not None or (self.tool is not None and self.tool.read_only)
```

### `mycoder.agent.events`

```python
class StopReason(Enum):
    COMPLETED = "completed"          # 模型回复不含工具调用
    MAX_ITERATIONS = "max_iterations"
    CANCELLED = "cancelled"
    UNKNOWN_TOOLS = "unknown_tools"
    ERROR = "error"

@dataclass(frozen=True)
class IterationStarted:
    n: int                            # 1-based 迭代序号

@dataclass(frozen=True)
class TextChunk:
    text: str                         # 模型正文增量（实时）

@dataclass(frozen=True)
class ToolStarted:
    call_id: str
    display_name: str
    key_arg: str

@dataclass(frozen=True)
class ToolFinished:
    call_id: str
    result: ToolResult                # summary / preview / is_error 供界面使用

@dataclass(frozen=True)
class UsageReport:
    input_tokens: int                 # 本次请求的用量（界面负责累加）
    output_tokens: int

@dataclass(frozen=True)
class TurnFailed:
    error: ProviderError              # 紧接着会有 TurnEnded(ERROR)

@dataclass(frozen=True)
class TurnEnded:
    reason: StopReason
    elapsed: float                    # 回合总耗时（秒）；永远是回合的最后一个事件

AgentEvent = IterationStarted | TextChunk | ToolStarted | ToolFinished | UsageReport | TurnFailed | TurnEnded
```

### `mycoder.agent.collector`

```python
@dataclass
class Reply:
    text: str
    reasoning: str | None
    calls: tuple[ToolCall, ...]
    usage: UsageEvent | None

async def collect(stream: AsyncIterator[StreamEvent],
                  emit: Callable[[AgentEvent], None]) -> Reply:
    """Dual path: forward each TextDelta as TextChunk immediately, and accumulate the full
    reply (text, reasoning, tool calls, usage). ProviderError / CancelledError propagate."""
```

### `mycoder.agent.executor`

```python
def plan_batches(prepared: Sequence[PreparedCall]) -> list[list[int]]:
    """Group call indices in order: runs of concurrent_safe calls form one batch,
    every other call is a batch of its own. E.g. [R, G, W, S, R] -> [[0, 1], [2], [3, 4]]."""

async def execute_batched(prepared: Sequence[PreparedCall], registry: ToolRegistry,
                          ctx: ToolContext, emit: Callable[[AgentEvent], None],
                          results: list[ToolResult | None]) -> None:
    """Run batches one after another; calls inside a batch run concurrently.
    Emits ToolStarted for every call of a batch (in call order) before it starts and
    ToolFinished for each call as soon as it completes. Writes results[k] for call k.
    On cancellation, finished slots keep their result and the rest stay None."""
```

### `mycoder.agent.loop`

```python
MAX_ITERATIONS = 50       # spec F2-2
MAX_UNKNOWN_STREAK = 3    # spec F2-4

class Mode(Enum):
    NORMAL = "normal"
    PLAN = "plan"

class Turn:
    """Handle of one running turn."""
    def events(self) -> AsyncIterator[AgentEvent]:
        """Yield events in order until (and including) TurnEnded. If the consumer stops
        early (e.g. app exit), the background task is cancelled."""
    def cancel(self) -> None:
        """User cancel. Idempotent; a no-op once the turn has ended."""

class Agent:
    def __init__(self, provider: Provider, registry: ToolRegistry, ctx: ToolContext, *,
                 system_prompt: str, conversation: Conversation | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None: ...
    @property
    def history(self) -> list[ChatMessage]: ...
    def start_turn(self, user_text: str, mode: Mode = Mode.NORMAL) -> Turn:
        """Start the loop in a background task and return its handle."""
```

历史收尾文案（只写入历史、给模型下一轮看，界面另有自己的提示）：

```python
HISTORY_NOTES = {
    StopReason.MAX_ITERATIONS: "（已达迭代上限 50 次，自动停止。用户可以让我继续。）",
    StopReason.UNKNOWN_TOOLS: "（连续多次请求了不存在的工具，自动停止。）",
    StopReason.CANCELLED: "（用户已取消本次任务。）",
    StopReason.ERROR: "（请求出错，本次任务已中断。）",
}
PLAN_BLOCKED = "计划模式下不可用：{name} 会产生副作用。请只用只读工具调研并给出计划，用户输入 /do 后再执行。"
CANCELLED_RESULT = "已取消：用户在工具完成前取消了本次任务"
```

## 模块设计

### `mycoder.agent.loop`（核心）

**职责：** ReAct 循环（F1）、停止条件（F2）、事件产出（F3/F8/F9）、历史一致（F6）、取消（F7）、Plan/Normal 模式（F10）。
**对外接口：** `Agent`、`Agent.start_turn`、`Turn`、`Mode`、`MAX_ITERATIONS`、`MAX_UNKNOWN_STREAK`。
**依赖：** `collector`、`executor`、`events`、`providers.base`、`tools`、`conversation`、`prompts`。

**`start_turn`：** 创建 `asyncio.Queue`，`emit = queue.put_nowait`，`task = asyncio.create_task(self._run(user_text, mode, emit))`，返回 `Turn(task, queue)`。

**`Turn.events()`：** `while True: ev = await queue.get(); yield ev; if isinstance(ev, TurnEnded): break`；`finally`：任务未结束则 `task.cancel()`，并 `await` 它结束（吞掉 CancelledError），保证不残留任务（N5）。
**`Turn.cancel()`：** 任务未结束时 `task.cancel()`。

**`_run(user_text, mode, emit)` 算法：**

1. 准备：`pending = [ChatMessage("user", user_text)]`、`committed = False`（本回合是否已有片段写入历史）、`unknown_streak = 0`、`t0 = clock()`。
   - `tools = registry.specs(read_only=(mode is Mode.PLAN))`
   - `system = system_prompt`，PLAN 模式追加 `"\n\n" + PLAN_MODE_REMINDER`。
2. `for n in range(1, MAX_ITERATIONS + 1):`
   1. `emit(IterationStarted(n))`
   2. `reply = await collect(provider.stream_chat(system, conversation.snapshot() + pending, thinking=..., tools=tools), emit)`
   3. `reply.usage` 非空 → `emit(UsageReport(...))`
   4. 无工具调用 → `conversation.commit(pending + [assistant(reply)])`；`_end(COMPLETED)`；return。
   5. 有工具调用：`prepared = [self._prepare(c, mode) for c in reply.calls]`；`pending.append(assistant(reply))`；`results = [None] * len(prepared)`；`await execute_batched(prepared, registry, ctx, emit, results)`。
   6. `conversation.commit(pending + tool_messages(results))`；`pending = []`；`committed = True`。
   7. `unknown_streak = unknown_streak + 1 if all(p.tool is None for p in prepared) else 0`；达到 `MAX_UNKNOWN_STREAK` → `_end(UNKNOWN_TOOLS)`；return。
3. 循环走完 → `_end(MAX_ITERATIONS)`（最后一次迭代的工具已执行并回灌）。
4. 异常处理（包住第 2 步）：
   - `ProviderError e` → `emit(TurnFailed(e))`；`_end(ERROR)`。`pending` 里未完成的部分丢弃。
   - `CancelledError` → 若 `pending` 末尾是带工具调用的 assistant（取消发生在工具执行中）：`results` 中为 `None` 的槽位补 `ToolResult.error(CANCELLED_RESULT)` 并对其 `emit(ToolFinished)`，然后 `commit(pending + tool_messages(results))`、`committed = True`；否则（取消发生在流式接收中）丢弃 `pending`。最后 `_end(CANCELLED)`，**吞掉** CancelledError 让任务正常结束（取消一定由 `Turn` 发起）。清理过程全部同步、不含 `await`，不会被再次打断。
   - 其他 `Exception`（程序缺陷兜底）→ `log.exception`，包装为 `InternalError(str(e))`（`providers/errors.py` 新增的 `ProviderError` 子类，title「内部错误」）后按 ERROR 处理，会话不崩。
5. **`_end(reason)`**：若 `committed` 且 `reason is not COMPLETED` → `conversation.commit([ChatMessage("assistant", HISTORY_NOTES[reason])])`，让历史以 assistant 收尾、模型下一轮知道上次为何中断；`emit(TurnEnded(reason, clock() - t0))`；写一条日志（迭代次数、停止原因）。
   - 回合第一次迭代就出错或被取消时 `committed` 为假，历史完全不变（spec F6）。

**`_prepare(call, mode)`：** `p = registry.prepare(call)`；若 `mode is PLAN` 且 `p.error is None` 且 `p.tool` 非只读 → `dataclasses.replace(p, error=ToolResult.error(PLAN_BLOCKED.format(name=call.name)))`。被拦截的调用属于"已知工具"，不计入未知工具计数。

**为什么这样满足 F6：** 一次迭代只有在"回复完整 + 每个工具调用都有结果"时才提交；取消时补齐结果后再提交；收尾 assistant 只在本回合已有提交时追加。所以历史永远是 `user → (assistant[tool_calls] → tool…)* → assistant` 的合法序列，可以原样作为下一次请求发出。

### `mycoder.agent.collector`

**职责：** F4 流式收集双路。
**实现：** `async for ev in stream`：`TextDelta` → 追加并 `emit(TextChunk)`；`ThinkingDelta` → 只追加到 reasoning；`ToolCallsEvent` → 累加 calls；`UsageEvent` → 记录。结束后返回 `Reply`。异常原样上抛，由 `loop` 处理。

### `mycoder.agent.executor`

**职责：** F5 保序分批并发、N6 并发安全。
**实现：**
- `plan_batches`：按序扫描，连续 `concurrent_safe` 的下标合成一组，其余各自成组。纯函数，便于单测。
- `execute_batched`：对每个批次：先按调用顺序 `emit(ToolStarted)`；为批内每个下标 `k` 创建任务 `run_one(k)`，`await asyncio.gather(*tasks)`。`run_one(k)`：`result = await registry.execute(prepared[k], ctx)`（ch03 的超时与异常兜底不变）→ `results[k] = result` → `emit(ToolFinished)` → 写日志（工具名、关键参数、耗时、成败）。
- 被取消时：`gather` 把取消传给批内所有子任务，bash 的子进程由 ch03 已有的 CancelledError 分支杀掉；已完成的槽位保留结果，其余仍是 `None`，交给 `loop` 补"已取消"。
- 并发安全：每个子任务只写自己的 `results[k]`，不碰 `conversation`；`emit` 是 `put_nowait`（同步，asyncio 单线程内不交错）。批次之间严格串行，保证"读 → 写 → 读"的相对顺序。
- 工具行顺序（N3）：`ToolStarted` 按调用顺序发出，界面按此顺序挂载工具行；`ToolFinished` 按完成先后发出，只更新对应 `call_id` 的工具行，不改变行的位置。

### `mycoder.providers.openai_compat`（扩展）

- `_build_request`：`body["stream_options"] = {"include_usage": True}`（OpenAI 与 DeepSeek 都支持）。
- `_iter_events`：在判断 `choices` 之前读取 `chunk.get("usage")`，是 dict 时记录 `prompt_tokens` / `completion_tokens`（缺失或非整数按 0）——保留最后一次出现的值；收到 `[DONE]` 时先产出 `UsageEvent`（如有），再产出 `ToolCallsEvent`（如有）。
- `deepseek.py` / `openai.py` 无需改动。

### `mycoder.tools`（扩展）

- `base.py`：`Tool.read_only: ClassVar[bool] = False`。
- `read.py` / `glob.py` / `grep.py`：`read_only = True`。写、改、执行命令保持默认 `False`（bash 可以执行任意写操作，保守归为有副作用）。
- `registry.py`：`specs(read_only=...)`、`PreparedCall.concurrent_safe`。执行逻辑与超时不变。

### `mycoder.prompts`（扩展）

- `build_system_prompt` 最后一条约定改为：`"- 可以分多步调用工具（一次可同时请求多个），根据结果继续推进，直到任务完成再给出简洁的最终答复；不要只描述打算做什么而不去做。"`
- 新增：

```python
PLAN_MODE_REMINDER = (
    "当前处于计划模式（Plan Mode）：只能使用只读工具（read_file、glob、grep）调研代码，"
    "不能写文件、改文件或执行命令。请先调研，然后给出清晰的分步计划，"
    "说明要改哪些文件、怎么改，最后停下来等待用户输入 /do 确认后再执行。"
)
EXECUTE_DIRECTIVE = "计划已确认，请按上面的计划开始执行。"
```

### `mycoder.tui.app`（扩展）

**新增状态：** `mode: Mode = Mode.NORMAL`、`turn: Turn | None = None`（代替原 `busy` 判断；保留 `busy` 属性为 `turn is not None` 的派生值）、累计用量由 `StatusBar` 保存。

**按键（App 级 `BINDINGS`，`priority=True`，优先于输入框）：**
- `ctrl+c` → `action_interrupt`：`turn` 存在 → `turn.cancel()`；否则 `self.exit()`。
- `escape` → `action_cancel_turn`：`turn` 存在 → `turn.cancel()`；否则什么都不做。

**提交处理（`on_prompt_input_submitted`）：**
1. 忙 / 未就绪：沿用 ch03（把文字还给输入框）。
2. `/exit` → 退出。
3. `/plan` 或 `/plan <文字>` → `mode = PLAN`；状态栏显示计划模式；对话区挂一行 `ModeNotice("已进入计划模式：只开放只读工具，输入 /do 开始执行")`；有文字则以该文字开始回合。
4. `/do` → `mode = NORMAL`；状态栏恢复；挂一行 `ModeNotice("已切回执行模式")`；对话区显示用户消息 `/do`，以 `EXECUTE_DIRECTIVE` 开始回合（历史中是这条内置提示）。
5. 其他文本 → 以该文本开始回合。

**开始回合：** 挂载 `UserMessage` 与 `AssistantMessage` → `view.started()` → `turn = agent.start_turn(text, mode)` → worker：`async for ev in turn.events(): view.apply(ev); if isinstance(ev, UsageReport): status.add_usage(...)`；`finally`：`self.turn = None`。

### `mycoder.tui.widgets`（扩展）

- `AssistantMessage`：移除 `TurnView` 实现与 `tools_skipped`；新增 `apply(event)` 按事件类型分派：
  - `IterationStarted(n)` → `timer.set_iteration(n)`
  - `TextChunk` → 原 `text()` 逻辑
  - `ToolStarted` / `ToolFinished` → 原 `tool_started()` / `tool_finished()` 逻辑
  - `TurnFailed` → 原 `failed()` 的错误块
  - `TurnEnded(reason)` → 停止计时、关闭文本段；`MAX_ITERATIONS` / `CANCELLED` / `UNKNOWN_TOOLS` 时在计时行之前挂一行黄色 `StopNotice`（文案见下）；`COMPLETED` 无提示；`ERROR` 只显示错误块。
  - `UsageReport` → 忽略（由 app 交给状态栏）。
- `StopNotice` 取代 `SkipNotice`，文案：`⚠ 已达迭代上限（50 次），自动停止；可发消息让它继续`、`⚠ 已取消`、`⚠ 模型连续请求不存在的工具，已停止`。
- `ModeNotice`：一行暗色系统提示（不属于任何回合）。
- `TurnTimer`：新增 `set_iteration(n)`；`format_timer` 增 `iteration` 参数，`iteration >= 2` 时进行中显示 `⠋ Imagining… (3s · 第 2 轮)` / `⠋ (3s · 第 2 轮)`；结束后仍显示 `(12s)`。
- `StatusBar`：左侧 provider 名后在计划模式下附黄色 `PLAN` 徽标（`set_mode(mode)`）；右侧 model 名前显示累计用量 `↑1.2k ↓350`（`add_usage(inp, out)`，数值格式化函数 `format_tokens`：<1000 原样，≥1000 保留一位小数加 k，≥1,000,000 加 M）；首次有用量前不显示。

## 模块交互

```
用户提交
  └─ MyCoderApp.on_prompt_input_submitted
       ├─ /plan [文字] → mode=PLAN；ModeNotice；有文字才继续 ↓
       ├─ /do          → mode=NORMAL；ModeNotice；text=EXECUTE_DIRECTIVE ↓
       └─ 普通文本 ↓
     挂载 UserMessage + AssistantMessage；turn = agent.start_turn(text, mode)
     worker: async for ev in turn.events() → view.apply(ev) / status.add_usage
       │
       └─ Agent._run（后台任务，事件经 Queue 送出）
            for n in 1..50:
              emit IterationStarted(n)
              collect(provider.stream_chat(system[+PLAN后缀], 历史+pending, tools[只读或全部]))
                 ├─ TextDelta → emit TextChunk（实时，路 1）
                 └─ 累积 text / reasoning / calls / usage（路 2）→ Reply
              emit UsageReport
              无 calls → commit；emit TurnEnded(COMPLETED)；结束
              有 calls → prepare（PLAN 拦截写类）→ execute_batched
                   [只读批: gather 并发] → [写: 单个] → [只读批] …
                   emit ToolStarted（按序）/ ToolFinished（按完成）
                 → commit(assistant + tool 结果)；未知工具计数
            触顶 → 收尾 assistant 提示 → emit TurnEnded(MAX_ITERATIONS)

Esc / Ctrl+C（回合中）→ turn.cancel() → 后台任务在当前 await 处收到 CancelledError
   → 补齐“已取消”结果 / 丢弃半截回复 → 收尾 → emit TurnEnded(CANCELLED) → worker 结束 → 空闲
Ctrl+C（空闲）→ App.exit()；worker 被取消 → Turn.events() 的 finally 取消后台任务
```

## 文件组织

```
mycoder/
├── src/mycoder/
│   ├── agent/                      — 新建包（取代 agent.py）
│   │   ├── __init__.py             — 导出 Agent、Turn、Mode、事件类型、StopReason、常量
│   │   ├── events.py               — StopReason 与 7 种事件 dataclass、AgentEvent
│   │   ├── collector.py            — Reply、collect（双路收集）
│   │   ├── executor.py             — plan_batches、execute_batched
│   │   └── loop.py                 — MAX_*、Mode、HISTORY_NOTES、Turn、Agent（_run/_prepare/_end）
│   ├── agent.py                    — 删除
│   ├── providers/
│   │   ├── base.py                 — 修改：UsageEvent，StreamEvent 联合类型
│   │   ├── errors.py               — 修改：新增 InternalError（程序缺陷兜底）
│   │   └── openai_compat.py        — 修改：stream_options.include_usage；解析 usage 并上抛
│   ├── tools/
│   │   ├── base.py                 — 修改：read_only 类属性
│   │   ├── read.py / glob.py / grep.py — 修改：read_only = True
│   │   └── registry.py             — 修改：specs(read_only=)、PreparedCall.concurrent_safe
│   ├── prompts.py                  — 修改：多步约定；PLAN_MODE_REMINDER、EXECUTE_DIRECTIVE
│   ├── tui/
│   │   ├── app.py                  — 修改：mode/turn、/plan /do、Esc/Ctrl+C 绑定、事件消费 worker
│   │   ├── widgets.py              — 修改：AssistantMessage.apply、StopNotice、ModeNotice、计时轮次、状态栏模式与用量
│   │   └── app.tcss                — 修改：StopNotice / ModeNotice / PLAN 徽标样式，删 SkipNotice
│   └── __init__.py                 — 修改：版本 0.4.0
├── tests/
│   ├── conftest.py                 — 修改：FakeView 改为事件收集；FakeProvider 支持 UsageEvent 与按请求脚本
│   ├── test_agent.py               — 重写：多迭代、5 种停止、历史一致、取消、Plan 模式
│   ├── test_collector.py           — 新建：双路收集
│   ├── test_executor.py            — 新建：plan_batches、并发耗时、顺序、取消
│   ├── test_openai_compat.py       — 扩展：include_usage、usage 解析
│   ├── test_tool_registry.py       — 扩展：read_only 分类、specs(read_only=True)
│   ├── test_prompts.py             — 扩展：多步约定、无"只能一次"
│   ├── test_widgets.py / test_tui.py — 扩展：apply 分派、StopNotice、轮次、用量、/plan /do、Esc/Ctrl+C
│   └── test_e2e_tools.py           — 修改：去掉单轮上限场景，改为多迭代场景
├── docs/ch04/                      — 本章四份文档
└── README.md                       — 修改：Agent Loop、取消、Plan Mode、用量说明
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 迭代上限 | `MAX_ITERATIONS = 50`，内置常量 | 按已批准的 spec F2；作为兜底安全网，正常多步编码任务（读多个文件 + 改多处 + 跑测试）不易触顶。 |
| 取消机制 | 后台任务 + `Turn.cancel()` 走 asyncio 原生任务取消（`CancelledError`），不轮询 `asyncio.Event` | 轮询标志打断不了正阻塞在网络读或 `sleep 60` 上的 `await`，达不到 spec N5 的"1 秒内回到空闲"；任务取消能立刻落到当前 `await` 点，httpx 连接随之关闭，bash 子进程由 ch03 已有的 CancelledError 分支杀掉。 |
| 事件流形态 | 后台任务 → `asyncio.Queue` → `Turn.events()` 异步迭代器 | 取消时后台任务还能做收尾并发出最后的 `TurnEnded(CANCELLED)`，事件流始终以 TurnEnded 结束（AC6）；直接用 async generator 的话，取消时无法再 yield。界面只消费事件，测试可直接收集事件断言。 |
| 事件类型 | 一组 frozen dataclass 的联合类型 | 与 ch02/ch03 的 `TextDelta` / `ToolCallsEvent` 风格一致，`isinstance` 分派清晰，比"一个大 dataclass 靠非默认字段判断"更不易误用。 |
| 系统提示后缀 | Agent 侧拼接，`Provider.stream_chat` 签名不变 | ch03 的 `stream_chat` 已接收 `system` 参数，无需改 provider 接口与 fake。 |
| 用量提取 | 请求体加 `stream_options.include_usage`；解析末尾 usage 块，在 `[DONE]` 时产出一次 | OpenAI 不开此选项就不返回流式用量；DeepSeek 兼容同一字段。只保留最后一次的值，兼容每块都带 `usage: null` 的服务端。 |
| 累计口径 | 界面累加每次请求的 input / output | 每次迭代都会重发完整历史，按次累加正是实际计费消耗。 |
| 分批粒度 | 连续 `concurrent_safe` 合批并发，其余单个串行，不重排 | 满足 F5 保序；bash 保守归为有副作用；准备失败的调用不会执行，归入可并发组不影响安全。 |
| ToolFinished 时机 | 每个工具一完成就发（不等批内全部完成） | 工具行在 ToolStarted 时已按调用顺序挂载，ToolFinished 只原地更新对应行，顺序不受影响（N3），用户还能更早看到先完成的结果。 |
| 历史收尾 | 本回合已有片段提交、且非自然完成时，追加一条 assistant 说明 | OpenAI 协议允许 tool 之后接 user，追加主要是让模型下一轮知道上次被取消 / 触顶 / 出错，避免它误以为任务已完成；第一次迭代就失败时不写任何东西，与 spec F6 一致。 |
| Plan Mode 防线 | 只发只读工具定义 + 计划模式提示 + 执行前拦截写类调用 | 模型即使从历史中"记得"写工具名并硬调，也会在执行前被拦截并返回结构化错误（spec F10）。 |
| 模式状态存放 | 存在 `MyCoderApp.mode`，每回合作为 `start_turn` 参数传入 | 模式是会话级界面状态；Agent 保持无模式状态，便于测试。 |
| `/do` 的历史 | 历史里写 `EXECUTE_DIRECTIVE`，对话区显示 `/do` | 模型需要一条明确的执行指令；用户看到的是自己输入的命令。 |
| agent 拆包 | `agent.py` → `agent/` 包四个模块 | 循环、收集、分批执行各自可单测；`from mycoder.agent import Agent` 的导入路径不变。 |
