# ch04 源码讲解：Agent Loop

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`8ce335d` → `96a2e60`。
> **强烈建议先读 ch04 结束时的 `agent/loop.py`**（只有 220 行）：`git show 96a2e60:src/mycoder/agent/loop.py`。最终版 940 行，是 ch04 骨架上叠加了 11 章的功能，骨架本身没变。

---

## 1. 本章做了什么

把 ch03 的「请求 → 执行 → 续答 → 停」改成真正的 **ReAct 循环**：

```
start_turn(text) ──► asyncio.Task(_run) ──► Queue ──► Turn.events() ──► UI
                          │
     for n in 1..50:      │
       IterationStarted(n)
       reply = collect(stream_chat(...))          ← 文本实时 emit(TextChunk)
       UsageReport
       if 没有工具调用: commit(pending + assistant); TurnEnded(COMPLETED); return
       prepared = [prepare(c) for c in calls]     ← Plan Mode 拦截写工具
       execute_batched(prepared)                  ← 保序分批并发
       commit(pending + tool results)
       连续 3 次只请求未知工具 → TurnEnded(UNKNOWN_TOOLS)
     TurnEnded(MAX_ITERATIONS)
```

四个核心设计：

1. **事件流解耦**：Agent 不知道 UI 存在，只往队列里放事件；UI 只消费事件。
2. **双路收集**：文本边收边推给 UI，同时攒成完整 `Reply` 供循环判断。
3. **保序分批并发**：连续只读工具并发，写工具单独串行。
4. **取消时历史仍合法**：每个 tool_call 都必须有对应的 tool 结果。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `agent/events.py` | 所有 Agent 事件（数据类）+ `StopReason` |
| `agent/collector.py` | 双路收集：流 → `TextChunk` 事件 + 完整 `Reply` |
| `agent/executor.py` | 分批规划 `plan_batches()` + 执行 `execute_batched()` |
| `agent/loop.py` | `Turn`（回合句柄）+ `Agent`（ReAct 主循环） |
| `tools/base.py` | 新增 `read_only` 类属性；read/glob/grep 标为只读 |
| `providers/*` | 新增 `UsageEvent`（`stream_options.include_usage`） |
| `tui/app.py` | `_launch` / `_consume`：启动回合、消费事件；Esc/Ctrl+C 取消 |
| `tui/widgets.py` | `AssistantMessage.apply(event)`、`StopNotice`、状态栏用量 |
| `command/builtins.py`（当时在 app.py） | `/plan`、`/do` |

---

## 3. 事件：`agent/events.py`

ch04 时只有这几种（其余是后续章节加的）：

| 事件 | 含义 | UI 动作 |
| --- | --- | --- |
| `IterationStarted(n)` | 第 n 次请求开始 | 计时器显示「第 n 轮」 |
| `TextChunk(text)` | 文本增量 | 追加到当前 `TextSegment` |
| `ToolStarted(call_id, display_name, key_arg)` | 工具即将执行 | 挂一个 `● Read(...)` 行 |
| `ToolFinished(call_id, result)` | 工具完成 | 更新对应行的 `⎿ 摘要` |
| `UsageReport(in, out)` | 一次请求的 token | 状态栏累加 |
| `TurnFailed(error)` | 出错，后面一定跟 TurnEnded(ERROR) | 红色错误块 |
| `TurnEnded(reason, elapsed)` | **永远是最后一个事件** | 停计时器、显示停止原因 |

全部是 `frozen dataclass`。`AgentEvent` 是它们的 Union 类型（`events.py:113`）。

**为什么用事件而不是 ch03 的 `TurnView` 回调？**

- 回调要求 Agent 和 UI 在同一个调用栈里；事件通过队列，Agent 在后台 task 里跑，UI 在自己的 worker 里消费，**彼此不阻塞**。
- 事件是纯数据，测试时直接 `[e async for e in turn.events()]` 拿到列表断言，不需要 mock UI。
- 后来的 SubAgent（ch13）复用同一个 `_run()`，只是把 `emit` 换成转发/过滤函数——回调接口做不到这么自然。

---

## 4. 双路收集：`agent/collector.py`

```python
async def collect(stream, emit) -> Reply:
    async for event in stream:
        if TextDelta:      text.append(...); emit(TextChunk(...))   # 路 1：实时推 UI
        elif ThinkingDelta: thinking.append(...)                    # 只存不显示
        elif ToolCallsEvent: calls += event.calls
        elif UsageEvent:   usage = event
    return Reply(text, reasoning, calls, usage)                     # 路 2：完整回复
```

只有 20 行，但它把「provider 的流事件」翻译成了「agent 的事件」，是两层之间的适配器。`ProviderError` 和 `CancelledError` 不在这里处理，直接向上传。

---

## 5. 保序分批并发：`agent/executor.py`

### 5.1 `plan_batches()`（`executor.py:30`）

```
调用序列: [Read, Grep, Write, Bash, Read]
          R      G     W      S     R
分批:     [[0,1], [2], [3], [4]]   ← ch04 版
```

规则：**连续的「并发安全」调用合成一批；其他调用各自一批；批与批严格串行**。

「并发安全」= `PreparedCall.concurrent_safe`（`tools/registry.py:39`）：只读工具，**或者准备阶段就失败了的调用**（反正不会执行，放哪批都行）。

这样保证：一个写操作永远不会越过它前面的读操作（模型说「先读 A 再改 A」，就一定先读后改），同时多个只读调用（比如一次 grep 三个关键词）可以并行省时间。

> docstring 里的例子 `[R, G, W, S, R] -> [[0, 1], [2], [3, 4]]` 里 `S` 是 skipped（准备失败）的意思，它是并发安全的，所以能和后面的 R 合批。

ch06 增加了 `asks` 参数：需要用户批准的调用**即使是只读的也单独成批**，用户决定期间不跑别的。

### 5.2 `execute_batched()`（`executor.py:49`）

```python
for batch in plan_batches(prepared, asks):
    for index in batch:
        emit(ToolStarted(...))           # 一批的所有 ToolStarted 按调用顺序先发
    if len(batch) == 1: await run_one(batch[0])
    else: await asyncio.gather(*(run_one(i) for i in batch))
```

- **结果写到调用方传进来的 `results` 列表**（按下标），而不是返回值。原因：如果中途被取消，`gather` 不会返回任何东西，但已完成的槽位已经写进去了，调用方可以据此补齐（见第 7 节）。
- `ToolStarted` 先按序全发、`ToolFinished` 谁先完成谁先发。UI 的工具行在 `ToolStarted` 时 mount，所以**显示顺序永远是调用顺序**，即使并发完成顺序是乱的（`AssistantMessage` docstring 专门说明了这点）。

---

## 6. 回合句柄：`Turn`（`loop.py:113`）

`Agent.start_turn()` 创建一个后台 task 跑 `_run()`，事件通过 `queue.put_nowait` 发出，返回 `Turn(task, queue)`。

`Turn.events()` 是本章最需要仔细读的异步代码：

```python
while True:
    if self._queue.empty() and self._task.done():
        yield TurnEnded(CANCELLED, 0.0); break        # task 还没开始跑就被取消了
    getter = asyncio.ensure_future(self._queue.get())
    await asyncio.wait({getter, self._task}, return_when=FIRST_COMPLETED)
    if not getter.done():          # task 结束了但队列空：取消 getter，回到循环顶部再检查
        getter.cancel(); continue
    event = getter.result()
    yield event
    if isinstance(event, TurnEnded): break
finally:
    if not self._task.done(): self._task.cancel()     # 消费者提前退出（如 app 关闭）
    with suppress(CancelledError): await self._task
```

为什么不简单地 `while True: yield await queue.get()`？

- 如果 task 在发出 `TurnEnded` 之前就**被取消且从未运行**（create_task 后立刻 cancel），队列永远不会有 `TurnEnded`，消费者会永远卡住。所以要**同时等队列和 task**。
- `finally` 保证：UI 不再消费时（比如退出程序），后台 task 一定被取消并等待结束——没有泄漏的 task。

`Turn.cancel()` 就是 `task.cancel()`，幂等。

---

## 7. 主循环：`Agent._run()`

以 ch04 版本（220 行）为准讲解，最终版对应 `loop.py:560-685`。

### 7.1 三个状态变量

```python
pending: list[ChatMessage] = [ChatMessage("user", user_text)]   # 本回合还没提交的消息
committed = False      # 本回合是否已有消息进入历史
running = None         # 正在执行的 (prepared, results)，取消时用来补齐
```

### 7.2 正常路径

- **无工具调用** → `commit(pending + [assistant])` → `TurnEnded(COMPLETED)`。用户消息和最终回复一起入历史。
- **有工具调用** → `pending.append(assistant)` → 执行 → `commit(pending + tool_messages)` → `pending = []`。
  也就是说，**每次迭代执行完工具后就提交一次**，而不是等整个回合结束。理由同 ch03：工具副作用已经发生了。

### 7.3 停止条件（spec F2）

| 条件 | 代码 | 历史中追加的说明 |
| --- | --- | --- |
| 自然完成 | `if not reply.calls` | 无 |
| 迭代上限 50 | `for` 循环正常结束 | 「已达迭代上限…用户可以让我继续」 |
| 连续 3 次只请求未知工具 | `unknown_streak >= MAX_UNKNOWN_STREAK` | 「连续多次请求了不存在的工具」 |
| 用户取消 | `except CancelledError` | 「用户已取消本次任务」 |
| 流出错 | `except ProviderError` | 「请求出错，本次任务已中断」 |

`end(reason)`（`loop.py:577`）：**只有在本回合已经提交过东西时**才追加 `HISTORY_NOTES[reason]`。为什么？下一回合模型需要知道上一回合是被打断的，否则它会以为自己做完了；但如果本回合什么都没提交（比如第一次请求就失败），历史里就不该出现一条没头没尾的说明。

`unknown_streak` 只在「**本次所有调用都是未知工具**」时 +1，任何一次调用了真实工具就清零——防止模型陷入「幻觉工具名」的死循环。

### 7.4 取消路径（`loop.py:662`）—— 本章最关键的 15 行

```python
except asyncio.CancelledError:
    # Only Turn cancels this task. No awaits below, so cleanup cannot be interrupted.
    if running is not None:
        prepared, results = running
        for p, result in zip(prepared, results):
            if result is None:
                emit(ToolFinished(p.call.id, ToolResult.error(CANCELLED_RESULT)))
        self.conversation.commit(pending + _tool_messages(prepared, results))
        committed = True
    # Otherwise the cancel hit a half-streamed reply: drop it.
    end(StopReason.CANCELLED)
```

分两种情况：

1. **取消发生在工具执行期间**（`running` 非空）：assistant 的 tool_calls 已经发出，有些工具可能已经改了文件。必须：
   - 保留 assistant 消息（副作用已发生）；
   - **为每一个 tool_call 补一个 tool 结果**——已完成的用真实结果，未完成的用「已取消」。
   否则下一次请求时 API 会报错：assistant 的 tool_call 没有对应的 tool 消息。
2. **取消发生在流式接收期间**：回复只收了一半，直接丢弃，历史不变。

注释「**No awaits below**」很重要：`except CancelledError` 块里如果有 `await`，第二次 Esc 可能再次取消它，清理做一半。所以这里全是同步代码（ch08 的 offload 在这里特意用了同步版本，见 `loop.py:670` 的注释 `# sync: no awaits here`）。

### 7.5 兜底

`except Exception`：任何 bug 都转成 `TurnFailed(InternalError(...))` + `TurnEnded(ERROR)`，会话不崩，日志有完整堆栈。

---

## 8. Plan Mode

ch04 版的实现有三处：

1. **只提供只读工具**：`self.registry.specs(read_only=mode is Mode.PLAN)`。
2. **拦截写工具**（`_prepare`，最终版 `loop.py:846`）：模型可能记得之前见过 `write_file` 并照样调用，所以执行前再检查一次，变成 `PLAN_BLOCKED` 错误结果。**两层防御：不给看 + 给了也不让用**。
3. **提示词**：ch04 时把 `PLAN_MODE_REMINDER` 拼在 system prompt 后面；ch05 改成了每次请求末尾的 `<system-reminder>`（`prompt/reminder.py`），第 1、5、9… 次迭代发完整版，其余发简短版——这样系统提示保持不变，前缀缓存不失效。

`/plan` 和 `/do`（最终在 `command/builtins.py:70`）：`/plan` 切到 PLAN 模式；`/do` 切回并发送一条**会入历史的**用户消息 `EXECUTE_DIRECTIVE = "计划已确认，请按上面的计划开始执行。"`。

> ch06 之后 Mode 变成权限系统的四档模式之一（default / acceptEdits / plan / bypassPermissions），定义移到了 `permission/types.py`。

---

## 9. UI 侧：消费事件

### 9.1 `_launch()`（`tui/app.py:770`）

```python
view = AssistantMessage(on_change=self._maybe_scroll)
chat.mount(user); mounting = chat.mount(view)
self.turn = start()                       # 同步赋值，防止双击 Enter
self.run_worker(self._consume(self.turn, view, mounting, user), exclusive=True, group="turn")
```

`start` 是一个返回 `Turn` 的 lambda，这样同一个渲染流程可以复用于普通回合、`/compact`、fork Skill。

### 9.2 `_consume()`（`tui/app.py:798`）

```python
await mounting                    # view 必须已挂载，才能往里 mount 工具行
view.started()
async for event in turn.events():
    view.apply(event)
    if isinstance(event, UsageReport): self.status.add_usage(...)
finally:
    if self.turn is turn: self.turn = None
```

`AssistantMessage.apply()`（`widgets.py:466`）是一个 isinstance 分发器，把事件翻译成组件操作。注意 `TextChunk` 在工具行之后到达时会开一个**新的** `TextSegment`（`_close_text()` 关闭旧段并渲染成 Markdown），所以一个回合里「文字 → 工具 → 文字 → 工具 → 文字」会交错显示。

### 9.3 取消按键

- `Esc` → `action_cancel_turn`；`check_action` 里只在忙时启用（`app.py:494`），空闲时 Esc 落到下层（比如 provider 选择屏）。
- `Ctrl+C` → 忙时取消，空闲时退出。

### 9.4 `StopNotice` 与用量

`STOP_TEXT`（`widgets.py:261`）：MAX_ITERATIONS / CANCELLED / UNKNOWN_TOOLS 显示黄色提示；COMPLETED / ERROR 不显示（ERROR 有红色错误块）。
状态栏 `↑12.3k ↓1.5k`：`format_tokens()` 把数字格式化成 k/M。

---

## 10. 测试要点

`tests/test_loop.py` 用一个**脚本化的假 Provider**：预先给定每次请求返回什么（文本 / 工具调用 / 抛错），然后断言事件序列和最终历史。值得看的用例：

- 取消发生在第二个工具执行中 → 历史里有两个 tool 结果，第二个是「已取消」；
- 连续三次未知工具 → UNKNOWN_TOOLS；
- 50 次上限 → 第 50 次的工具照常执行并回灌，然后停。

`tests/test_executor.py` 用带 `asyncio.Event` 的假工具验证「只读并发、写串行、ToolStarted 保序」。

---

## 11. 思考题

1. `Turn.events()` 里如果只 `await queue.get()`，什么情况下会永远挂住？
2. 为什么 `execute_batched` 把结果写进传入的列表而不是 return？
3. 取消清理块里为什么不能有 `await`？
4. 模型一次请求 `[write a.py, read a.py]`，会按什么顺序执行？如果是 `[read a.py, read b.py, write c.py]` 呢？
5. Plan Mode 下为什么既要过滤工具列表又要在 `_prepare` 拦截？只做一个会怎样？
