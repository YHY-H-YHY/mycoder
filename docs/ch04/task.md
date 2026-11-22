# mycoder ch04：Agent Loop Tasks

> 基于已批准的 `docs/ch04/spec.md` 与 `docs/ch04/plan.md`。
> 命令均在项目根目录 `D:\AI_learning\05_项目\mycoder` 下用项目虚拟环境执行：`.venv\Scripts\python.exe -m pytest …`、`.venv\Scripts\ruff.exe check .`（下文简写为 `pytest`、`ruff check`）。
> 开工前基线：`pytest -q` → 244 passed；`ruff check .` → All checks passed。
> 原则：每个任务结束时全量测试保持绿。旧的 `Agent.run_turn` / `TurnView` 在 T16 界面切换到新接口时才删除。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `src/mycoder/providers/base.py` | `UsageEvent`；`StreamEvent` 联合类型加入它 |
| 修改 | `src/mycoder/providers/errors.py` | `InternalError` |
| 修改 | `src/mycoder/providers/openai_compat.py` | `stream_options.include_usage`；解析 usage，在 `[DONE]` 时产出 |
| 修改 | `src/mycoder/tools/base.py` | `Tool.read_only` |
| 修改 | `src/mycoder/tools/read.py`、`glob.py`、`grep.py` | `read_only = True` |
| 修改 | `src/mycoder/tools/registry.py` | `specs(read_only=)`、`PreparedCall.concurrent_safe` |
| 修改 | `src/mycoder/prompts.py` | 多步约定；`PLAN_MODE_REMINDER`、`EXECUTE_DIRECTIVE` |
| 删除 | `src/mycoder/agent.py` | 迁入 `agent/` 包 |
| 新建 | `src/mycoder/agent/__init__.py` | 对外导出 |
| 新建 | `src/mycoder/agent/events.py` | `StopReason`、7 种事件、`AgentEvent` |
| 新建 | `src/mycoder/agent/collector.py` | `Reply`、`collect` |
| 新建 | `src/mycoder/agent/executor.py` | `plan_batches`、`execute_batched` |
| 新建 | `src/mycoder/agent/loop.py` | 常量、`Mode`、`HISTORY_NOTES`、`Turn`、`Agent` |
| 修改 | `src/mycoder/tui/widgets.py` | 计时轮次、`StopNotice`、`ModeNotice`、`StatusBar` 模式与用量、`AssistantMessage.apply`；删 `SkipNotice` |
| 修改 | `src/mycoder/tui/app.py` | `mode` / `turn`、`/plan` `/do`、Esc / Ctrl+C、事件消费 |
| 修改 | `src/mycoder/tui/app.tcss` | 新组件样式，删 `SkipNotice` 样式 |
| 修改 | `src/mycoder/__init__.py`、`pyproject.toml` | 版本 0.4.0 |
| 修改 | `README.md` | Agent Loop / 取消 / Plan Mode / 用量 |
| 修改 | `tests/conftest.py` | `FakeProvider` 支持按请求序号生成脚本；事件收集助手；删 `FakeView` |
| 新建 | `tests/test_collector.py`、`tests/test_executor.py`、`tests/test_loop.py` | 新模块单测 |
| 修改 | `tests/test_openai_compat.py`、`test_tool_registry.py`、`test_prompts.py`、`test_widgets.py`、`test_tui.py`、`test_e2e_tools.py` | 扩展 / 适配 |
| 删除 | `tests/test_agent.py` | 单轮用例由 `test_loop.py` 取代（T16） |

---

## T1: UsageEvent 与 InternalError

**文件：** `src/mycoder/providers/base.py`、`src/mycoder/providers/errors.py`
**依赖：** 无
**步骤：**
1. `base.py` 新增 `@dataclass(frozen=True) class UsageEvent: input_tokens: int; output_tokens: int`，docstring：一次请求的 token 用量，流结束前至多产出一次。
2. `StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent | UsageEvent`；`Provider.stream_chat` 的 docstring 补一句：接口返回用量时，在流结束时、`ToolCallsEvent` 之前产出一个 `UsageEvent`。
3. `errors.py` 新增 `class InternalError(ProviderError): title = "内部错误"; hint = "这是 mycoder 的缺陷，可以重新发送；详情见日志"`。

**验证：** `python -c "from mycoder.providers.base import UsageEvent; from mycoder.providers.errors import InternalError; print(UsageEvent(1, 2), InternalError('x'))"` 输出 `UsageEvent(input_tokens=1, output_tokens=2) 内部错误：x`；`pytest -q` 244 passed。

## T2: openai_compat 提取用量

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/test_openai_compat.py`
**依赖：** T1
**步骤：**
1. `_build_request`：`body["stream_options"] = {"include_usage": True}`。
2. `_iter_events`：循环外 `usage: UsageEvent | None = None`；每个 chunk 解析成 dict 后、判断 `choices` 之前：`u = chunk.get("usage")`，若是 dict 则 `usage = UsageEvent(_int(u.get("prompt_tokens")), _int(u.get("completion_tokens")))`（`_int`：是 int 且不是 bool 则原样，否则 0）。
3. 收到 `[DONE]`：先 `if usage: yield usage`，再按原逻辑产出 `ToolCallsEvent`，然后 return。
4. 测试：
   - 请求体含 `"stream_options": {"include_usage": true}`（deepseek、openai 各一）。
   - SSE 末尾追加一块 `{"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":5}}` → 事件序列以 `UsageEvent(12, 5)` 结尾（有工具调用时顺序为 `UsageEvent` 后跟 `ToolCallsEvent`）。
   - 每块都带 `"usage": null`、最后一块带真实值 → 只产出一个 `UsageEvent`，取最后的值。
   - 无 usage 块 → 不产出 `UsageEvent`，其余事件不变。

**验证：** `pytest tests/test_openai_compat.py -q` 全通过；`pytest -q` 无回归。

## T3: 工具只读分类

**文件：** `src/mycoder/tools/base.py`、`read.py`、`glob.py`、`grep.py`、`registry.py`、`tests/test_tool_registry.py`
**依赖：** 无
**步骤：**
1. `base.py`：`Tool` 增 `read_only: ClassVar[bool] = False`，注释说明含义（无副作用：可并发、计划模式可用）。
2. `ReadFileTool`、`GlobTool`、`GrepTool` 各加 `read_only = True`。
3. `registry.py`：
   - `def specs(self, *, read_only: bool = False) -> list[ToolSpec]`：`read_only=True` 时只返回 `t.read_only` 为真的工具，保持注册顺序。
   - `PreparedCall` 增 `@property concurrent_safe`：`self.error is not None or (self.tool is not None and self.tool.read_only)`。
4. 测试：`default_registry().specs(read_only=True)` 的名称为 `["read_file", "glob", "grep"]`；`specs()` 仍是 6 个；未知工具、参数非法、只读工具的 `prepare` 结果 `concurrent_safe` 为真；合法的 write_file / edit_file / bash 调用为假。

**验证：** `pytest tests/test_tool_registry.py -q` 通过；`pytest -q` 无回归。

## T4: 提示词

**文件：** `src/mycoder/prompts.py`、`tests/test_prompts.py`
**依赖：** 无
**步骤：**
1. `build_system_prompt` 最后一条约定替换为：`"- 可以分多步调用工具（一次可同时请求多个），根据结果继续推进，直到任务完成再给出简洁的最终答复；不要只描述打算做什么而不去做。"`
2. 新增常量 `PLAN_MODE_REMINDER`、`EXECUTE_DIRECTIVE`，文案与 plan.md 一致。
3. 测试：系统提示不再包含"只能执行一次工具调用"，包含"直到任务完成"；`PLAN_MODE_REMINDER` 提到 read_file、glob、grep 与 `/do`；`EXECUTE_DIRECTIVE` 非空。

**验证：** `pytest tests/test_prompts.py -q` 通过；`pytest -q` 无回归（`test_agent.py` 中如有断言旧提示词文案的用例，一并改为新文案）。

## T5: agent 包骨架与事件类型

**文件：** `src/mycoder/agent.py`（删除）、`src/mycoder/agent/__init__.py`、`src/mycoder/agent/events.py`、`src/mycoder/agent/loop.py`
**依赖：** 无
**步骤：**
1. `git mv src/mycoder/agent.py src/mycoder/agent/loop.py`（内容暂不改，保留 ch03 的 `run_turn` / `TurnView` 供界面继续使用）。
2. 新建 `events.py`：`StopReason`（5 个成员）与 `IterationStarted`、`TextChunk`、`ToolStarted`、`ToolFinished`、`UsageReport`、`TurnFailed`、`TurnEnded` 七个 frozen dataclass，字段与 plan.md 一致；`AgentEvent` 联合类型。
3. 新建 `__init__.py`：从 `loop` 导出 `Agent`、`TurnView`、`Reply`；从 `events` 导出全部事件类型、`StopReason`、`AgentEvent`；写 `__all__`。

**验证：** `python -c "from mycoder.agent import Agent, TurnEnded, StopReason; print(StopReason.CANCELLED)"` 正常；`pytest -q` 244 passed（导入路径 `from mycoder.agent import Agent` 不变）。

## T6: 流式收集双路

**文件：** `src/mycoder/agent/collector.py`、`tests/test_collector.py`
**依赖：** T1、T5
**步骤：**
1. `@dataclass class Reply: text: str; reasoning: str | None; calls: tuple[ToolCall, ...]; usage: UsageEvent | None`。
2. `async def collect(stream, emit) -> Reply`：`TextDelta` → 追加文本并立即 `emit(TextChunk(text))`；`ThinkingDelta` → 只追加 reasoning；`ToolCallsEvent` → `calls += event.calls`；`UsageEvent` → 记录。结束返回 `Reply("".join(text), "".join(thinking) or None, calls, usage)`。异常不捕获。
3. 测试（用异步生成器构造流）：
   - 文本、思考、工具调用、用量交错 → `Reply` 各字段正确，思考不出现在 emit 里。
   - 双路实时性：流在两段文本之间 `await` 一个由测试控制的 `asyncio.Event`；在放行前断言第一段 `TextChunk` 已被 emit。
   - 流中途抛 `StreamInterruptedError` → `collect` 原样抛出，已 emit 的文本保留在 emit 记录中。

**验证：** `pytest tests/test_collector.py -q` 通过。

## T7: 分批规划

**文件：** `src/mycoder/agent/executor.py`、`tests/test_executor.py`
**依赖：** T3
**步骤：**
1. `def plan_batches(prepared: Sequence[PreparedCall]) -> list[list[int]]`：顺序扫描，`concurrent_safe` 的下标追加到当前"并发组"；遇到非安全调用，先结束当前组，再把它单独成组。
2. 测试（直接用 `default_registry().prepare(ToolCall(...))` 构造）：
   - `[R, G, W, S, R]` → `[[0, 1], [2], [3, 4]]`
   - `[W, B]` → `[[0], [1]]`；`[R]` → `[[0]]`；`[]` → `[]`
   - 未知工具夹在两个读之间 `[R, ?, R]` → `[[0, 1, 2]]`；`[W, ?, W]` → `[[0], [1], [2]]`

**验证：** `pytest tests/test_executor.py -q` 通过。

## T8: 分批执行

**文件：** `src/mycoder/agent/executor.py`、`tests/test_executor.py`
**依赖：** T5、T7
**步骤：**
1. `async def execute_batched(prepared, registry, ctx, emit, results)`：对 `plan_batches` 的每个批次：
   - 按批内顺序 `emit(ToolStarted(call.id, p.display_name, p.key_arg))`；
   - `await asyncio.gather(*(run_one(k) for k in batch))`；
   - `run_one(k)`：记录开始时间 → `result = await registry.execute(prepared[k], ctx)` → `results[k] = result` → `emit(ToolFinished(call.id, result))` → `log.info("tool %s(%s) %.2fs %s", …)`（只记工具名、关键参数、耗时、成败）。
2. 不捕获 `CancelledError`（交给 loop）。
3. 测试（`FakeTool.make` 造带延迟的只读 / 有副作用工具；给 `FakeTool.make` 增 `read_only` 参数）：
   - 并发：两个只读工具各睡 0.3s → 总耗时 < 0.5s；一个写工具跟两个只读 → 写工具开始时刻晚于两读结束（工具内记录 `time.monotonic()`）。
   - 顺序：`[R(0.3s), R(0.05s)]` → `results` 按调用顺序；ToolStarted 两个都在任何 ToolFinished 之前；第二个工具的 ToolFinished 先于第一个出现。
   - 安全：`[R, R, W, R]` 中每个 `results[k]` 对应自己的调用（内容含工具名），无 `None`。
   - 取消：批内一个 0.05s、一个 5s，0.2s 后取消外层任务 → 抛 `CancelledError`；`results` 中快的有结果、慢的为 `None`；整个过程 < 1s。

**验证：** `pytest tests/test_executor.py -q` 通过，连续跑 3 次结果一致。

## T9: 测试替身升级

**文件：** `tests/conftest.py`
**依赖：** T5
**步骤：**
1. `FakeProvider` 新增可选参数 `script_fn: Callable[[int], list] | None`：设置后第 `i` 次请求播放 `script_fn(i)`（用于"每次都请求工具"之类无限脚本）；保留现有 `script` / `per_request` 行为。
2. `FakeProvider` 额外记录每次请求的 `system` 文本（已在 `requests` 中）与工具名（已有 `tool_names`），确认可供断言。
3. 新增助手 `async def run_events(turn) -> list` ：`return [ev async for ev in turn.events()]`；`def kinds(events)`：返回事件类名列表。
4. `FakeTool.make` 增 `read_only: bool = False` 参数（T8 若已加则跳过）。
5. 新增助手 `def calls_event(*items)`（从 `test_agent.py` 提出到 conftest，构造 `ToolCallsEvent`）。

**验证：** `pytest -q` 无回归。

## T10: 回合句柄与主循环（自然完成 / 多迭代）

**文件：** `src/mycoder/agent/loop.py`、`src/mycoder/agent/__init__.py`、`tests/test_loop.py`
**依赖：** T4、T6、T8、T9
**步骤：**
1. `loop.py` 新增（保留旧 `run_turn` 不动）：`MAX_ITERATIONS = 50`、`MAX_UNKNOWN_STREAK = 3`、`class Mode(Enum)`、`HISTORY_NOTES`、`PLAN_BLOCKED`、`CANCELLED_RESULT`。
2. `class Turn`：`__init__(task, queue)`；`async def events()`：循环 `queue.get()` 并 yield，遇 `TurnEnded` 停；`finally` 中若任务未结束则 `cancel()` 并 `await`（`contextlib.suppress(asyncio.CancelledError)`）。`def cancel()`：任务未结束则 `task.cancel()`。
3. `Agent.start_turn(user_text, mode=Mode.NORMAL) -> Turn`：建 `asyncio.Queue`，`asyncio.create_task(self._run(user_text, mode, queue.put_nowait))`。
4. `Agent._run`：按 plan.md 算法第 1、2 步实现迭代（`IterationStarted` → `collect` → `UsageReport` → 无工具则提交并结束 / 有工具则 `_prepare` → `execute_batched` → 提交 → 下一次迭代），以及第 3 步上限、第 5 步 `_end`。本任务先只处理 `ProviderError` 与兜底 `Exception`（取消在 T12）。工具结果消息：`ChatMessage("tool", r.content, tool_call_id=call.id)`。
5. `_prepare(call, mode)`：先只返回 `registry.prepare(call)`（Plan 拦截在 T13）。
6. `__init__.py` 导出 `Mode`、`Turn`、`MAX_ITERATIONS`、`MAX_UNKNOWN_STREAK`。
7. `tests/test_loop.py`：
   - 自然完成：脚本一次纯文本 → 只发 1 次请求；事件类名为 `IterationStarted, TextChunk…, UsageReport?, TurnEnded`；`TurnEnded.reason is COMPLETED`；历史 `[user, assistant]`。
   - 三次迭代：请求 1 → read_file 调用，请求 2 → glob 调用，请求 3 → 纯文本 → 发出 3 次请求；`IterationStarted.n` 依次 1、2、3；历史为 `user, assistant(calls), tool, assistant(calls), tool, assistant`；第 3 次请求的 messages 含前两次的工具结果。
   - 用量：每次请求脚本带 `UsageEvent(10*i, i)` → 依次产出对应 `UsageReport`。
   - 下一回合：第一回合结束后再 `start_turn` → 请求携带完整上一回合历史。

**验证：** `pytest tests/test_loop.py -q` 通过；`pytest -q` 无回归。

## T11: 停止条件——上限、未知工具、出错

**文件：** `src/mycoder/agent/loop.py`、`tests/test_loop.py`
**依赖：** T10
**步骤：**
1. 在 `_run` 中实现未知工具计数（plan.md 第 2.7 步）与 `_end` 的收尾提示（`committed` 且非 COMPLETED 时追加 `HISTORY_NOTES[reason]`）。
2. 确认 `ProviderError` 分支：`emit(TurnFailed(e))` → `_end(ERROR)`；兜底 `Exception` 分支包装为 `InternalError` 并 `log.exception`。
3. 测试：
   - 上限：`script_fn` 每次都返回一个 read_file 调用 → 恰好 50 次请求；最后一次迭代的工具已执行（历史中第 50 个 tool 消息存在）；`TurnEnded.reason is MAX_ITERATIONS`；历史末尾是 `HISTORY_NOTES[MAX_ITERATIONS]` 的 assistant。
   - 未知工具：连续 3 次 `nope` 调用 → 3 次请求后 `UNKNOWN_TOOLS`；历史含 3 条"未知工具"错误结果；末尾为收尾 assistant。
   - 计数清零：`nope, nope, read_file, nope, nope, 纯文本` → 不触发 UNKNOWN_TOOLS，以 COMPLETED 结束。
   - 第一次请求失败：脚本抛 `ServerError` → 事件含 `TurnFailed` 与 `TurnEnded(ERROR)`；历史为空。
   - 第 2 次迭代中途出错：请求 1 → 工具调用，请求 2 → 一段文本后抛 `StreamInterruptedError` → 历史为 `user, assistant(calls), tool, assistant(HISTORY_NOTES[ERROR])`，不含第 2 次的半截文本。
   - 程序缺陷兜底：让 FakeTool 之外的某处抛 `RuntimeError`（例如 provider 脚本直接抛 `RuntimeError`）→ `TurnFailed.error` 是 `InternalError`，事件流仍以 TurnEnded 结束。

**验证：** `pytest tests/test_loop.py -q` 通过；`pytest -q` 无回归。

## T12: 取消与历史一致

**文件：** `src/mycoder/agent/loop.py`、`tests/test_loop.py`
**依赖：** T11
**步骤：**
1. `_run` 增 `except asyncio.CancelledError` 分支，按 plan.md 第 4 步：工具执行中取消 → 为 `None` 槽位补 `ToolResult.error(CANCELLED_RESULT)` 并 emit 对应 `ToolFinished`，提交 `pending + 工具结果`、`committed = True`；流式中取消 → 丢弃 `pending`。随后 `_end(CANCELLED)`，不再抛出。该分支内不写任何 `await`。
2. 测试：
   - 流式中取消（首次迭代）：脚本 `[TextDelta("半"), HANG]` → 收到 TextChunk 后 `turn.cancel()` → 事件以 `TurnEnded(CANCELLED)` 结束；历史为空。
   - 流式中取消（第 2 次迭代）：请求 1 → 工具调用，请求 2 → HANG → 取消 → 历史 `user, assistant(calls), tool, assistant(HISTORY_NOTES[CANCELLED])`。
   - 工具执行中取消：一次回复请求 `[fast_read(0.01s), slow_read(5s)]` → 在 fast 的 ToolFinished 之后取消 → slow 的 ToolFinished 结果为 `CANCELLED_RESULT` 且 `is_error`；历史中两个工具调用都有配对结果；全程 < 1s。
   - 取消后继续：上一用例之后再 `start_turn("继续")`（脚本纯文本）→ 正常 COMPLETED，第二回合请求的 messages 中每个带 `tool_calls` 的 assistant 后面紧跟数量相等的 tool 消息（写一个 `assert_well_formed(messages)` 助手）。
   - 取消幂等 / 结束后取消：`turn.cancel()` 调两次、回合结束后再调，都不报错。
   - 消费方提前退出：`async for` 读到第一个事件就 break → 后台任务被取消且结束（`turn._task.done()` 为真）。

**验证：** `pytest tests/test_loop.py -q` 通过，连续跑 3 次结果一致；`pytest -q` 无回归。

## T13: Plan Mode（Agent 侧）

**文件：** `src/mycoder/agent/loop.py`、`tests/test_loop.py`
**依赖：** T10、T3、T4
**步骤：**
1. `_run`：`tools = registry.specs(read_only=mode is Mode.PLAN)`；PLAN 时 `system = system_prompt + "\n\n" + PLAN_MODE_REMINDER`。
2. `_prepare`：PLAN 且 `p.error is None` 且 `not p.tool.read_only` → `dataclasses.replace(p, error=ToolResult.error(PLAN_BLOCKED.format(name=call.name)))`。
3. 测试：
   - PLAN 回合：`provider.tool_names[0] == ["read_file", "glob", "grep"]`；`requests[0][0]` 以 `PLAN_MODE_REMINDER` 结尾。
   - PLAN 中模型调 write_file（`tmp_path` 下文件）→ 文件未创建；该调用的 tool 结果含"计划模式下不可用"；不计入未知工具（连续 3 次被拦截的 write 不触发 UNKNOWN_TOOLS，第 4 次纯文本 COMPLETED）。
   - NORMAL 回合：6 个工具名；system 不含 `PLAN_MODE_REMINDER`。

**验证：** `pytest tests/test_loop.py -q` 通过。

## T14: 计时行轮次、StopNotice、ModeNotice

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`、`tests/test_widgets.py`
**依赖：** T5
**步骤：**
1. `format_timer(elapsed, got_text, final, frame, iteration=1)`：进行中且 `iteration >= 2` 时在秒数后追加 ` · 第 {n} 轮`，例如 `⠋ Imagining… (3s · 第 2 轮)`、`⠙ (7s · 第 3 轮)`；`final` 时仍为 `(12s)`。
2. `TurnTimer.set_iteration(n)`：保存并立即重绘。
3. 新增 `StopNotice(Static)`：构造参数 `StopReason`，文案映射 `STOP_TEXT = {MAX_ITERATIONS: "⚠ 已达迭代上限（50 次），自动停止；可发消息让它继续", CANCELLED: "⚠ 已取消", UNKNOWN_TOOLS: "⚠ 模型连续请求不存在的工具，已停止"}`（上限数字取自 `MAX_ITERATIONS`），黄色。
4. 新增 `ModeNotice(Static)`：一行暗色文本。
5. `app.tcss`：`AssistantMessage > StopNotice { height: auto; margin-top: 1; }`、`ModeNotice { color: $text-muted; margin-top: 1; }`。
6. 测试：`format_timer` 新增轮次断言，旧断言（默认 iteration=1）不变；`StopNotice(StopReason.CANCELLED)` 的文本为 `⚠ 已取消`；三种文案各一。

**验证：** `pytest tests/test_widgets.py -q` 通过。

## T15: 状态栏模式徽标与累计用量

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`、`tests/test_widgets.py`
**依赖：** T13（`Mode`）
**步骤：**
1. `def format_tokens(n: int) -> str`：`< 1000` → 原样；`< 1_000_000` → 一位小数 + `k`（去掉 `.0`，如 `1k`、`1.2k`）；否则一位小数 + `M`。
2. `StatusBar.compose`：在 provider 与 model 之间加 `#status-mode`（默认隐藏）和 `#status-usage`（默认空）。
3. `set_mode(mode)`：PLAN 时 `#status-mode` 显示黄色 ` PLAN `，NORMAL 时清空。
4. `add_usage(inp, out)`：累加到 `self.input_tokens` / `self.output_tokens`，`#status-usage` 显示 `↑{format_tokens(in)} ↓{format_tokens(out)}  `。
5. `app.tcss`：`#status-mode`、`#status-usage` 宽度 auto；徽标黄色加粗。
6. 测试：`format_tokens(999) == "999"`、`(1000) == "1k"`、`(1234) == "1.2k"`、`(2_500_000) == "2.5M"`；`add_usage(10, 2)` 两次后显示 `↑20 ↓4`；`set_mode(PLAN)` 后文本含 `PLAN`，切回后不含。

**验证：** `pytest tests/test_widgets.py -q` 通过。

## T16: AssistantMessage 消费事件、界面切换到新接口

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.py`、`src/mycoder/agent/loop.py`、`src/mycoder/agent/__init__.py`、`tests/conftest.py`、`tests/test_agent.py`（删除）、`tests/test_widgets.py`、`tests/test_tui.py`、`tests/test_e2e_tools.py`
**依赖：** T12、T14、T15
**步骤：**
1. `AssistantMessage`：
   - 新增 `apply(event)`，分派：`IterationStarted` → `timer.set_iteration(n)`；`TextChunk` → `text()`；`ToolStarted` → `tool_started()`；`ToolFinished` → `tool_finished()`；`TurnFailed` → 显示错误块（原 `failed()` 的渲染逻辑，拆成 `_show_error(error)`）；`TurnEnded` → `ended(reason, elapsed)`；`UsageReport` → 忽略。
   - `ended(reason, elapsed)`：关闭文本段、`_markdown = True`、`timer.stop(elapsed)`；reason 为 MAX_ITERATIONS / CANCELLED / UNKNOWN_TOOLS 时 `_add(StopNotice(reason))`。
   - 删除 `tools_skipped`、`finished`、`failed`、`SkipNotice`、`SKIP_PREFIX` 及 docstring 中的 TurnView 字样。
2. `app.py`：
   - 新增 `self.turn: Turn | None = None`；`busy` 改为只读属性 `return self.turn is not None`（同时删掉对 `self.busy` 的赋值）。为避免"已提交、回合还没开始"的竞态，提交时同步设置 `self.turn`（见下）。
   - `on_prompt_input_submitted` 中普通文本路径：挂载 `UserMessage`、`AssistantMessage`，`view.started()` 放到 worker 里 `await mounting` 之后；`self.turn = self.agent.start_turn(text, self.mode)` 在提交处同步调用；`run_worker(self._turn(view, mounting), exclusive=True, group="turn")`。
   - `_turn`：`await mounting` → `view.started()` → `async for ev in self.turn.events(): view.apply(ev); if isinstance(ev, UsageReport): self.query_one(StatusBar).add_usage(...)`；`finally: self.turn = None`。
3. `loop.py` / `__init__.py`：删除 `run_turn`、`_request`、`TurnView`、`LIMIT_NOTICE`、旧 `Reply`（collector 已有新的），导出列表同步。
4. 测试迁移：
   - 删除 `tests/test_agent.py`（其行为已由 `test_loop.py` 覆盖；删除前对照一遍，单轮用例中仍有价值的断言——如多轮上下文、thinking 透传 `reasoning`——确保在 `test_loop.py` 中有等价用例，没有则补）。
   - `conftest.py` 删除 `FakeView`。
   - `test_widgets.py`：原来调用 `msg.finished(...)` / `msg.failed(...)` / `tools_skipped` 的用例改为 `msg.apply(TurnEnded(...))` / `msg.apply(TurnFailed(...))`；删除 SkipNotice 用例，改为"TurnEnded(CANCELLED) 后出现 StopNotice、COMPLETED 后没有"。
   - `test_e2e_tools.py`：单轮上限场景改为两步连环场景（请求 1 读文件、请求 2 写文件、请求 3 纯文本）→ 磁盘出现新文件，对话区按序出现两条工具行和最终正文，无 StopNotice。
   - `test_tui.py`：`busy` 相关断言保持语义（回合中为真、结束后为假）。

**验证：** `pytest -q` 全通过；`ruff check .` 无告警；`python -c "import mycoder.agent as a; assert not hasattr(a, 'TurnView')"` 通过；`Select-String -Path src\mycoder\agent\*.py -Pattern "mycoder.tui"` 无输出（Agent 不依赖界面）。

## T17: Esc / Ctrl+C 分派

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`
**依赖：** T16
**步骤：**
1. `BINDINGS`：`Binding("ctrl+c", "interrupt", "取消/退出", priority=True, show=False)`、`Binding("escape", "cancel_turn", "取消", priority=True, show=False)`（替换原 ctrl+c → quit）。
2. `action_interrupt`：`self.turn` 存在 → `self.turn.cancel()`；否则 `self.exit()`。`action_cancel_turn`：`self.turn` 存在 → `self.turn.cancel()`。
3. `READY_TEXT` 改为 `就绪 · Enter 发送，Ctrl+J 换行，Esc 取消，/plan 计划 /do 执行，/exit 或 Ctrl+C 退出`（`test_widgets.py` 中断言旧文案的用例同步更新）。
4. 测试（Textual `run_test` pilot，FakeProvider 脚本 `[TextDelta("x"), HANG]`）：
   - 回合中 `pilot.press("escape")` → 1 秒内 `app.busy` 为假，`AssistantMessage` 中出现 StopNotice"已取消"，app 仍在运行。
   - 回合中 `pilot.press("ctrl+c")` → 同上，不退出。
   - 空闲 `pilot.press("escape")` → 无变化；空闲 `pilot.press("ctrl+c")` → app 退出。
   - 取消后发送下一条（脚本改为纯文本）→ 正常完成。
   - 工具执行中取消：脚本让模型调 bash 执行一个长命令（Windows：`Start-Sleep 30`；其他：`sleep 30`）→ 出现工具行后按 Esc → 1 秒内空闲，工具行显示"已取消"红色结果。

**验证：** `pytest tests/test_tui.py -q` 通过；`pytest -q` 无回归。

## T18: /plan 与 /do

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`
**依赖：** T13、T15、T16
**步骤：**
1. 新增 `self.mode = Mode.NORMAL`。
2. 提交处理，在 `/exit` 判断之后：
   - `text.strip() == "/plan"` 或以 `"/plan "` 开头：`self.mode = Mode.PLAN`；`StatusBar.set_mode(PLAN)`；`chat.mount(ModeNotice("已进入计划模式：只开放只读工具，输入 /do 开始执行"))`；取 `/plan` 之后的文字 `rest = text.strip()[5:].strip()`，为空则结束，否则以 `rest` 开始回合（对话区显示 `rest`）。
   - `text.strip() == "/do"`：`self.mode = Mode.NORMAL`；`set_mode(NORMAL)`；`mount(ModeNotice("已切回执行模式"))`；以 `EXECUTE_DIRECTIVE` 开始回合，对话区 `UserMessage` 显示 `/do`。
3. 把"开始回合"抽成 `_start_turn(agent_text: str, shown_text: str)`，普通文本、`/plan 文字`、`/do` 共用。
4. 测试：
   - `/plan` → 不发请求；状态栏含 `PLAN`；出现 ModeNotice。
   - `/plan 给项目加日志` → 发出 1 次请求，工具名为 3 个只读工具，system 含计划提示，历史中 user 消息为"给项目加日志"。
   - 接着 `/do` → 状态栏不含 `PLAN`；请求携带 6 个工具；历史中新 user 消息为 `EXECUTE_DIRECTIVE`；对话区最后一条 UserMessage 显示 `/do`。
   - 模式跨回合保持：`/plan` 后连发两条普通消息，两次请求都只带 3 个只读工具。
   - 回合进行中提交 `/plan` → 文字回填输入框，模式不变。

**验证：** `pytest tests/test_tui.py -q` 通过；`pytest -q` 无回归。

## T19: 用量与进度接入界面测试

**文件：** `tests/test_tui.py`
**依赖：** T16、T15
**步骤：**
1. FakeProvider 脚本：请求 1 → `[read_file 调用, UsageEvent(100, 10)]`，请求 2 → `[TextDelta("完成"), UsageEvent(150, 20)]`（per_request）。
2. 断言：回合结束后状态栏显示 `↑250 ↓30`；第二回合再加用量后继续累加。
3. 进度：请求 2 脚本中插入 HANG 前的检查点（或用 `asyncio.Event` 放行）→ 回合进行到第 2 次迭代时计时行文本含 `第 2 轮`；结束后计时行为 `(Ns)`。
4. 顺序（N3）：一次回复两个只读调用（第一个慢、第二个快）→ 对话区工具行顺序与调用顺序一致。

**验证：** `pytest tests/test_tui.py -q` 通过。

## T20: 版本与 README

**文件：** `src/mycoder/__init__.py`、`pyproject.toml`、`README.md`
**依赖：** T18
**步骤：**
1. 版本号改为 `0.4.0`（两处）；`pyproject.toml` 的 description 改为 `A command-line AI coding agent (agent loop with tools)`。
2. README：工具一节后新增「Agent Loop」一节——自动多步执行、50 次迭代上限、连续未知工具停止；「快捷键与命令」——Esc / Ctrl+C 取消回合、空闲 Ctrl+C 退出、`/plan [任务]`、`/do`；「状态栏」——PLAN 徽标与 `↑输入 ↓输出` 累计 token。删除"每轮只执行一次工具调用"之类的旧描述。
3. 检查 `test_banner.py` / `test_cli.py` 中是否有断言版本号的用例，有则同步。

**验证：** `pytest -q` 全通过；`python -m mycoder --version`（如 cli 支持）或 `python -c "import mycoder; print(mycoder.__version__)"` 输出 `0.4.0`。

## T21: 全量验证与手动冒烟

**文件：** 无（验证；结果记入 `docs/ch04/acceptance.md`，由阶段六生成）
**依赖：** T1–T20
**步骤：**
1. `ruff check .`；`pytest -q`；断网后再跑一次 `pytest -q`。
2. 手动（真实接口，`mycoder.yaml`）：
   - 多步：`读 docs/ch03/spec.md，再据其内容新建 docs/ch04/summary.txt 写三句话摘要` → 观察 read_file → write_file 自动连环、计时行出现"第 2 轮"、状态栏用量增长、最终答复。
   - 取消：发一个会跑多步的任务（或让它执行 `Start-Sleep 30`），中途 Esc → 回空闲不退出 → 再发一条正常对话（无 400）；同样用 Ctrl+C 再试一次；空闲 Ctrl+C 退出。
   - 出错：配置中临时改坏 base_url 发一条 → 错误提示、程序不退出。
   - Plan Mode：`/plan 给 tools/glob.py 加一个单测方案` → 只出现 Read / Glob / Grep 工具行与计划文本 → `/do` → 出现 Write / Edit / Bash 工具行并执行。
   - 跨协议：deepseek（thinking 开、关）与 openai 协议（指向 DeepSeek 兼容端点）各跑一次多步任务。
3. 在 `~/.mycoder` 日志中搜索 api_key 明文与文件内容片段，应无结果。
4. 删除冒烟产生的临时文件（如 `docs/ch04/summary.txt`）。

**验证：** 全部命令通过、各场景符合预期，记录证据。

## 执行顺序

```
T1 ─ T2
T3 ─ T7 ─ T8 ─┐
T4 ───────────┤
T5 ─ T6 ──────┼─ T9 ─ T10 ─ T11 ─ T12 ─┐
              │          └─ T13 ───────┤
T5 ─ T14 ─────┤                        │
     T13 ─ T15┴────────────────────────┴─ T16 ─ T17 ─ T18 ─ T19 ─ T20 ─ T21
```

建议线性顺序：T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8 → T9 → T10 → T11 → T12 → T13 → T14 → T15 → T16 → T17 → T18 → T19 → T20 → T21。
提交粒度：T1–T4（providers / tools / prompts）、T5–T9（agent 构件）、T10–T13（循环）、T14–T16（界面切换）、T17–T19（交互）、T20、文档各一次。
