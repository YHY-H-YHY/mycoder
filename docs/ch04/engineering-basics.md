# ch04 必须懂的工程事

ch04 把 ch03 的「单轮」变成了**循环**（Agent Loop）：

```
用户提问
  → 请求模型 → 模型要工具 → 执行 → 结果回灌 ┐
  → 请求模型 → 模型要工具 → 执行 → 结果回灌 ┤  一次「迭代」
  → ……                                      ┘
  → 请求模型 → 模型不再要工具，给出最终答复 → 本回合结束
```

**回合**：从你按 Enter 发出一条消息，到模型给出最终答复为止，这一整段就是一个回合。一个回合里可以有很多次**迭代**，每次迭代就是请求一次模型。

这一章的代码集中在 `src/mycoder/agent/` 包里，除了 `__init__.py`，只有四个文件：

| 文件 | 职责 |
| --- | --- |
| `loop.py` | 循环本体：`Agent.start_turn`、`_run`、`Turn` |
| `collector.py` | 收一次流式回复：文字实时转发，同时攒出完整回复 |
| `executor.py` | 执行一批工具：只读的并发，有副作用的串行 |
| `events.py` | Agent 发给界面的事件类型 |

三件事在 ch04 里各往前走了一步：

| | ch03 | ch04 新增 |
| --- | --- | --- |
| ① 异步 | 子进程、线程、超时 | **后台任务 + 队列**；第一次真正的**并发**（gather）；Esc 只取消本回合 |
| ② 流式 | 正文实时、工具调用攒齐 | 「双路收集」；Agent 和界面之间也变成一条**事件流** |
| ③ 状态 | 工具执行完整批提交 | **每次迭代都提交**；取消时按「有没有副作用」分别处理 |

---

## 一、异步：后台任务、事件队列、并发

### 1. 为什么要把一回合放进「后台任务」

ch03 里，界面直接 `await agent.run_turn(text, view)`，Agent 一边跑一边直接调用界面方法（`view.text()`、`view.tool_started()`）。

ch04 的一回合可能跑几十次迭代、好几分钟，需求也多了：

- 用户按 **Esc** 要能取消本回合，但程序不退出；
- 界面要显示「第几次迭代」、Token 用量、停止原因……

如果继续让 Agent 直接调用界面方法，Agent 就得了解界面的全部细节。所以 ch04 把两者拆开：**Agent 只管往队列里放事件，界面只管从队列里取事件。**

```python
# loop.py
def start_turn(self, user_text, mode=Mode.NORMAL) -> Turn:
    queue = asyncio.Queue()
    task = asyncio.create_task(self._run(user_text, mode, queue.put_nowait))   # 后台跑循环
    return Turn(task, queue)                                                   # 交回一个「把手」
```

`Turn` 就是这一回合的把手，界面通过它做两件事：

```python
async for event in turn.events():   # 取事件
    view.apply(event)

turn.cancel()                       # 取消（Esc）
```

这是经典的**生产者 / 消费者**模式：

```
  后台任务 _run（生产者）            界面 _consume（消费者）
  emit(TextChunk("我先"))  ──▶  [ 队列 ]  ──▶  view.apply(...)
  emit(ToolStarted(...))                       显示工具行
  emit(TurnEnded(...))                         结束
```

两边跑在同一个事件循环里，谁 `await` 了，就轮到另一边执行。

### 2. 第一次真正的并发：`asyncio.gather`

#### gather 是什么

`asyncio.gather` 的作用是：**把几个异步任务同时启动，等它们全部完成。**

假设要读三个文件，每个耗时 1 秒：

```python
# 串行：一个做完才开始下一个
a = await read("a.py")
b = await read("b.py")
c = await read("c.py")
# 共 3 秒

# gather：一起开始
a, b, c = await asyncio.gather(read("a.py"), read("b.py"), read("c.py"))
# 共约 1 秒
```

```
串行：   [--- a ---][--- b ---][--- c ---]          3 秒
gather： [--- a ---]
         [--- b ---]
         [--- c ---]                                1 秒
```

**只有一个线程，怎么做到「同时」？** 还是那个服务员的比喻：三桌都在等菜（等磁盘、等网络），服务员给 a 桌下完单，不站着等，马上去给 b 桌、c 桌下单，哪桌的菜先好就先去端哪桌。**等待的时间重叠了，所以快。** 如果三件事都是纯计算、没有等待，gather 不会更快。

gather 的三个特点：

1. **返回值按传入的顺序排**，不是按完成的顺序；
2. **其中一个出错，gather 会把异常抛出来**（默认行为）。所以 mycoder 让工具都不抛异常，`registry.execute` 会把错误转成 `ToolResult`；
3. **gather 被取消时，里面的任务也全部被取消**，不会留下没人管的任务。

#### 在 mycoder 里怎么用

模型一次回复里经常要好几个工具，比如「读 a.py、读 b.py、搜一下 TODO」。ch03 是一个一个执行的；ch04 让**只读工具同时执行**。

但**有副作用的工具不能并发**。比如模型说「先读 config.py，再改 config.py」，如果两件事同时执行，可能读到的是改过之后的内容。所以 ch04 按顺序分批（`plan_batches`）：

```
模型请求：  读A  搜B  写C  执行D  读E
分批结果： [读A, 搜B]  [写C]  [执行D]  [读E]
            并发执行    单独    单独    单独
批与批之间严格按顺序执行
```

规则就一条：**连续的只读调用合成一批并发执行；其他调用各自单独成一批。** 这样写操作永远不会抢到它前面的读操作之前。

（哪些工具是只读的？每个工具类上有一个 `read_only` 标记，`read_file`、`glob`、`grep` 是 True。）

```python
# executor.py
for batch in plan_batches(prepared):                         # 批与批：for 循环，串行
    if len(batch) == 1:
        await run_one(batch[0])
    else:
        await asyncio.gather(*(run_one(i) for i in batch))   # 批内：gather，并发
```

`*( ... )` 只是把一组任务「展开」传给 gather，等价于 `gather(run_one(0), run_one(1), ...)`。

一个容易忽略的细节：`run_one` 没有用 gather 的返回值，而是自己把结果写进 `results[index]`：

```python
async def run_one(index):
    result = await registry.execute(prepared[index], ctx)
    results[index] = result            # 按位置放
    emit(ToolFinished(...))            # 事件则是谁先完成谁先发
```

这样做有两个好处：结果按调用顺序排好；**被取消时，已经完成的那几个结果不会丢**（如果依赖 gather 的返回值，一旦被取消就一个都拿不到）。

### 3. 取消：Esc 只取消本回合

#### 「只取消本回合」是什么意思

假设你说「帮我把项目里的 print 都换成 logging」，模型连续干了好几步：

```
你：帮我把项目里的 print 都换成 logging        ← 回合开始
  ● Grep(print)        ⎿ 12 处命中               第 1 次迭代
  ● Read(src/a.py)     ⎿ 读取 80 行               第 2 次迭代
  ● Edit(src/a.py)     ⎿ 已替换 1 处             第 3 次迭代
  ● Read(src/b.py)     ⎿ 读取 120 行             第 4 次迭代
  ● Edit(src/b.py)     ⎿ 运行中…                  第 5 次迭代  ← 你发现它方向不对
```

**ch02、ch03**：没有「停下当前任务」的功能，只能按 Ctrl+C **退出整个程序**。屏幕上的对话、内存里的历史全没了，得重新启动、从头描述需求。

**ch04**：按 Esc，只停下这件事：

```
  ● Edit(src/b.py)     ⎿ 已取消：用户在工具完成前取消了本次任务
  （已取消）
                                                  ← 回合结束，但程序还在
你：等一下，b.py 里的 print 是故意留着的，跳过它    ← 你可以接着说
助手：好的，我跳过 b.py，继续处理其他文件……
```

- 正在进行的请求或工具被停止；
- **程序不退出**，屏幕上的内容都还在；
- **对话历史保留**，前面几步做过什么，模型都还知道；
- 输入框重新可用，你可以纠正它、让它继续，或者换个话题。

就像叫住一个正在干活的同事说「先停一下」，而不是让他下班回家。

#### Ctrl+C 也变了

```python
def action_cancel_turn(self):      # Esc
    if self.turn is not None:
        self.turn.cancel()

def action_interrupt(self):        # Ctrl+C
    if self.turn is not None:      # 有回合在跑 → 和 Esc 一样，只取消回合
        self.turn.cancel()
    else:                          # 空闲时 → 才退出程序
        self.exit()
```

| 按键 | 模型正在干活时 | 空闲时 |
| --- | --- | --- |
| Esc | 取消本回合 | 不起作用 |
| Ctrl+C | 取消本回合 | 退出程序 |

习惯性按了 Ctrl+C 也不会把对话弄丢，要退出就再按一次。

#### 代码里发生了什么

```
按 Esc
 → turn.cancel()，也就是 task.cancel()
 → 只取消这一个后台任务（不碰界面、不碰程序）
 → 后台任务在 _run 里收尾：处理历史、发出 TurnEnded(CANCELLED)
 → 界面收到 TurnEnded → 显示「已取消」，self.turn = None，输入框恢复可用
```

**正因为回合是一个独立的后台任务，才能单独取消它，而不影响程序的其他部分。** 这就是第 1 小节要把回合放进后台任务的原因。

取消在后台任务里会停在哪里？

| 停在哪里 | 怎么处理 |
| --- | --- |
| 收流式回复 | 和 ch02 一样，HTTP 连接随 `async with` 自动关闭 |
| `gather` 等一批工具 | gather 把还没完成的子任务全部取消 |
| 单个工具（如 bash） | 和 ch03 一样，杀掉进程树 |

至于历史怎么处理，见第三节。

### 4. 这里「吞掉」了 CancelledError，为什么可以？

ch02 一再强调：`CancelledError` 不能吞掉。但 ch04 的 `_run` 恰恰捕获了它，而且没有再抛出：

```python
async def _run(...):
    try:
        for n in range(1, MAX_ITERATIONS + 1):
            ...
    except asyncio.CancelledError:
        ...收拾残局...
        end(StopReason.CANCELLED)       # 发出「回合结束：已取消」，然后正常返回
```

可以这样做的原因是：**这个任务是 `start_turn` 自己创建的，取消它的也只有 `Turn.cancel()`。** 也就是说，取消的意思就是「结束本回合」，而 `_run` 正是这个回合的最外层。它处理完、发出结束事件以后，就没有更外层需要知道这件事了。

> 规则更新：**`CancelledError` 只能由「发起取消的那一方」所拥有的最外层来终结。** 中间层（collector、executor、工具）一律放行。

反方向的情况：如果**界面先走了**（比如程序退出，`turn.events()` 没人消费了），`events()` 的 `finally` 负责把后台任务取消掉，不让它在没人看的情况下继续调用模型：

```python
finally:
    if not self._task.done():
        self._task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await self._task
```

### 记住这一点

> **长时间运行的工作放进后台任务，通过队列和界面通信；只读操作可以用 gather 并发，有副作用的必须按顺序执行；取消由谁发起，就由谁的最外层负责收尾。**

### 自检

> **问**：模型请求 `[read A, write A]`，为什么不能把两个都放进 `gather` 一起执行？
>
> **答**：两者并发时，读可能发生在写之后，模型拿到的就是改过的内容，与它预期的顺序不符。`write` 不是只读的，所以单独成一批，等前一批的 `read` 完成后才开始。

---

## 二、流式：双路收集 + 事件流

### 1. 双路收集（`collector.py`）

每次请求的流式回复要同时满足两个需求：

- **界面**：文字要实时显示；
- **循环**：要拿到**完整**的回复（全文、思考内容、工具调用、Token 用量），才能决定下一步。

所以 `collect` 一边转发，一边累积：

```python
async def collect(stream, emit) -> Reply:
    text, thinking, calls, usage = [], [], (), None
    async for event in stream:
        if isinstance(event, TextDelta):
            text.append(event.text)            # 路 2：攒起来
            emit(TextChunk(event.text))        # 路 1：立刻发给界面
        elif isinstance(event, ThinkingDelta):
            thinking.append(event.text)        # 只攒，不显示
        elif isinstance(event, ToolCallsEvent):
            calls += event.calls               # 只攒（本来就是攒齐后才到达的）
        elif isinstance(event, UsageEvent):
            usage = event                      # 只攒
    return Reply("".join(text), "".join(thinking) or None, calls, usage)
```

这就是 ch03 讲过的「正文来一段给一段，工具调用一次性」，在 ch04 被单独整理成了一个函数。

ch04 新增了 `UsageEvent`：服务端在流的末尾报告这次请求消耗了多少输入 / 输出 Token。界面把每次迭代的用量累加起来，显示在状态栏上。

### 2. 事件流：Agent → 界面的「内部协议」

ch02 学的 SSE 是服务端 → mycoder 的协议。ch04 在 mycoder 内部又定义了一套：Agent → 界面的事件（`events.py`）：

| 事件 | 含义 |
| --- | --- |
| `IterationStarted(n)` | 开始第 n 次迭代 |
| `TextChunk(text)` | 一段正文 |
| `ToolStarted(id, 名称, 关键参数)` | 某个工具开始执行 |
| `ToolFinished(id, result)` | 某个工具执行完毕 |
| `UsageReport(in, out)` | 一次请求的 Token 用量 |
| `TurnFailed(error)` | 出错（后面一定跟着 `TurnEnded`） |
| `TurnEnded(reason, elapsed)` | 回合结束，**永远是最后一个事件** |

和 SSE 一样，这套协议最重要的也是**结束信号**。SSE 靠 `[DONE]`，事件流靠 `TurnEnded`。`_run` 的每一条出口（完成、上限、取消、出错、未知工具）都会调用 `end()`，而 `end()` 一定会发出 `TurnEnded`。界面看到它，才会停计时器、解除忙碌状态。

`Turn.events()` 甚至还处理了一个极端情况：任务**还没开始运行就被取消了**，一个事件都没发。这时 `events()` 会自己补一个 `TurnEnded(CANCELLED)`，保证消费者一定能收到结束信号。

### 3. 事件流的五个例子

下面按发出的先后顺序列出事件，右边是屏幕上对应的显示。

#### 例 1：最简单的提问，不用工具

> 你：Python 里怎么反转列表？

```
IterationStarted(1)                         第 1 次迭代开始
TextChunk("可以用")                          屏幕：可以用
TextChunk(" `lst[::-1]`")                    屏幕：可以用 `lst[::-1]`
TextChunk("，或者 `lst.reverse()`。")       屏幕：……或者 `lst.reverse()`。
UsageReport(in=520, out=18)                 状态栏 Token 计数 +520 / +18
TurnEnded(COMPLETED, elapsed=1.8)           计时器停在 1.8s，输入框恢复可用
```

只有 1 次迭代，因为模型直接回答了，没有调用工具。

#### 例 2：调用一个工具

> 你：README 里写的项目名是什么？

```
IterationStarted(1)
TextChunk("我先看一下 README。")
UsageReport(in=1200, out=35)
ToolStarted("c1", "Read", "README.md")      屏幕：● Read(README.md)  ⎿ 运行中…
ToolFinished("c1", 结果: 读取 40 行)          屏幕：● Read(README.md)  ⎿ 读取 40 行
IterationStarted(2)                         第 2 次迭代：把文件内容交给模型
TextChunk("项目名是 mycoder。")
UsageReport(in=1850, out=12)
TurnEnded(COMPLETED, elapsed=4.2)
```

调用工具会让回合多出一次迭代。两次 `UsageReport` 是分开报告的，状态栏会把它们累加；第 2 次的 `in` 更大，因为文件内容也一起发给了模型。

#### 例 3：一次调用多个只读工具（并发）

> 你：看看 a.py 和 b.py 有什么区别

假设 b.py 很小，先读完：

```
IterationStarted(1)
TextChunk("我把两个文件都读一下。")
UsageReport(in=1200, out=40)
ToolStarted("c1", "Read", "a.py")           ┐ 同一批的工具，按调用顺序
ToolStarted("c2", "Read", "b.py")           ┘ 先全部发出「开始」
ToolFinished("c2", 读取 15 行)               ← b.py 先读完，先发
ToolFinished("c1", 读取 300 行)              ← a.py 后读完
IterationStarted(2)
TextChunk("主要区别有三点：……")
UsageReport(in=6400, out=210)
TurnEnded(COMPLETED, elapsed=9.5)
```

**开始事件按调用顺序发，结束事件按完成顺序发。** 界面靠 id（c1、c2）找到对应的那一行更新，顺序乱了也不会对错行。

#### 例 4：执行工具时按了 Esc

> 你：跑一下全部测试，然后修复失败的用例

```
IterationStarted(1)
TextChunk("先跑测试。")
UsageReport(in=1300, out=30)
ToolStarted("c1", "Bash", "pytest")         屏幕：● Bash(pytest)  ⎿ 运行中…
                                            ……20 秒后，你按下了 Esc……
ToolFinished("c1", 错误: 已取消：用户在工具完成前取消了本次任务)
TurnEnded(CANCELLED, elapsed=21.3)          屏幕：（已取消）  输入框恢复可用
```

pytest 进程已被杀掉。这个「已取消」的 `ToolFinished` 不是工具自己产生的，而是 `_run` 收尾时补的，保证界面上不会留下一行永远「运行中…」的工具。

#### 例 5：第 2 次迭代时网络断了

> 你：config.py 里的超时时间是多少？

```
IterationStarted(1)
TextChunk("我看一下配置文件。")
UsageReport(in=1200, out=30)
ToolStarted("c1", "Read", "config.py")
ToolFinished("c1", 读取 60 行)
IterationStarted(2)
TextChunk("超时时间设置为")
                                            ……连接断了……
TurnFailed(StreamInterruptedError("连接在回复完成前关闭"))
                                            屏幕：红色错误块
TurnEnded(ERROR, elapsed=6.1)
```

`TurnFailed` 告诉界面**出了什么错**，`TurnEnded` 告诉界面**结束了**。第 2 次迭代没有 `UsageReport`，因为用量在流的末尾才报告，流中途断了就收不到。

#### 几条规律

1. **`IterationStarted` 的个数 = 这一回合请求了模型几次**，也就是调用了几次 API；
2. **每个 `ToolStarted` 都一定有一个同 id 的 `ToolFinished`**，哪怕是取消，也会补一个；
3. **`TurnEnded` 永远是最后一个，而且只有一个**；
4. **出错时是 `TurnFailed` 加 `TurnEnded` 两个事件**。

界面的工作其实就是：收到什么事件，就更新屏幕的哪一部分（`view.apply(event)`），不需要知道循环内部怎么运转。

### 记住这一点

> **流的消费者往往不止一个需求：一路实时转发，一路攒成完整结果。**
> **自己设计事件流时，要保证「结束」事件在任何情况下都一定会发出，而且只发一次。**

### 自检

> **问**：如果某种出错路径忘了调用 `end()`，界面上会是什么样子？
>
> **答**：界面永远收不到 `TurnEnded`，计时器一直转，输入框一直处于「忙」状态，用户只能退出程序。所以 `_run` 连「意外的 bug」也兜住了（`except Exception` → `TurnFailed` + `end(ERROR)`）。

---

## 三、状态：每次迭代都提交，取消时看有没有副作用

### 1. 提交时机：从「一回合一次」变成「每次迭代一次」

```python
pending = [ChatMessage("user", user_text)]
for n in range(1, MAX_ITERATIONS + 1):
    reply = await collector.collect(...)                         # 收一次回复
    assistant = ChatMessage("assistant", reply.text, tool_calls=reply.calls, ...)
    if not reply.calls:
        self.conversation.commit(pending + [assistant])          # 最后一次迭代：提交并结束
        end(StopReason.COMPLETED); return

    pending.append(assistant)
    running = (prepared, results)                                # 标记「工具正在执行」
    await execute_batched(prepared, ..., results)
    running = None                                               # 清除标记
    self.conversation.commit(pending + _tool_messages(prepared, results))   # ★ 每次迭代提交
    pending = []
    committed = True
```

为什么每次迭代都要提交？道理和 ch03 一样：**工具执行过，副作用就已经发生了。** 第 5 次迭代出错时，前 4 次迭代改过的文件不会自己恢复，模型下一回合必须知道这些事。

`pending` 只存放**还没提交的部分**：第一次迭代时是 user 消息，之后每次提交后都清空。

### 2. 取消时：收回复时按 Esc vs 工具执行时按 Esc

核心区别只有一个：**有没有已经发生的副作用。**

- 收流式回复时：模型只是在「说话」，世界上什么都还没改变 → 半截回复**直接扔掉**；
- 工具执行时：文件可能已经改了，命令可能跑了一半，这些**收不回来** → 必须**记录下来**，让模型知道。

代码用上面那个 `running` 变量来判断：

```python
except asyncio.CancelledError:
    if running is not None:
        # 工具执行时被取消：保留这次回复，给每个调用都配上结果
        prepared, results = running
        for p, result in zip(prepared, results):
            if result is None:                      # 没跑完的
                emit(ToolFinished(p.call.id, ToolResult.error(CANCELLED_RESULT)))
        self.conversation.commit(pending + _tool_messages(prepared, results))
        committed = True
    # 否则：收回复时被取消 → 半截回复直接丢掉
    end(StopReason.CANCELLED)
```

#### 情况 A1：第 1 次迭代收回复时按 Esc（一个工具都还没执行）

```
你：帮我重构 utils.py
助手：好的，我先分析一下这个文件的结构，它主要包含      ← 按了 Esc
（已取消）
```

- 屏幕：你的问题和半截回复**都还在**；
- 历史：**什么都没写入，连你的问题都没有**；
- 外部资源：HTTP 连接自动关闭。

所以下一句你得重新描述需求：**屏幕上看得到，模型却不记得。**（测试 `test_cancel_while_streaming_first_iteration`：取消后 `history == []`。）

#### 情况 A2：第 2 次及之后的迭代收回复时按 Esc

```
你：README 里写的项目名是什么？
  ● Read(README.md)  ⎿ 读取 40 行                    ← 第 1 次迭代，已提交
助手：项目名是                                         ← 第 2 次迭代，按了 Esc
（已取消）
```

历史：

```
user       README 里写的项目名是什么？
assistant  （tool_calls: Read README.md）
tool       README 的内容……
assistant  （用户已取消本次任务。）               ← 自动加上的说明
```

第 1 次迭代早已提交，保留；第 2 次的半截回复「项目名是」被扔掉；末尾加一句说明。（测试 `test_cancel_while_streaming_later_iteration`。）

#### 情况 B：工具执行时按 Esc

模型一次请求了两个工具：`fast_read` 很快，`slow_read` 要 5 秒。第 1 秒按了 Esc：

```
你：看看这两个文件
  ● FastRead()  ⎿ 读取完成
  ● SlowRead()  ⎿ 已取消：用户在工具完成前取消了本次任务（红色）
（已取消）
```

历史：

```
user       看看这两个文件
assistant  （tool_calls: fast_read, slow_read）    ← 模型的这次回复保留
tool       fast_read 的真实结果                    ← 已完成的保留
tool       已取消：用户在工具完成前取消了本次任务  ← 没完成的补占位结果
assistant  （用户已取消本次任务。）
```

外部资源：gather 取消未完成的工具；bash 杀进程树；在线程里执行的读写**停不下来**，会在后台继续做完。（测试 `test_cancel_while_tools_run`。）

**为什么没跑完的也必须填一个结果？** ch03 讲过：带 `tool_calls` 的 assistant 消息后面，每个调用都必须跟着对应 id 的 tool 消息，否则下一次请求会被服务端拒绝。占位结果就是为了保住这个格式。情况 A 根本没有提交 tool_calls，所以不需要补。

#### 对比

| | 收流式回复时 | 工具执行时 |
| --- | --- | --- |
| 发生了什么 | 模型在说话 | 正在改变外部世界 |
| 有副作用吗 | 没有 | **可能有** |
| 正在进行的这次回复 | **丢弃** | **保留**（含 tool_calls） |
| 已完成的工具结果 | 无 | 保留 |
| 未完成的工具 | 无 | 补「已取消」占位结果 |
| 需要清理的外部资源 | HTTP 连接（自动关闭） | 子进程（杀掉）、线程（停不下来） |
| 界面需要补事件吗 | 不用 | 给未完成的工具补 `ToolFinished` |

> ⚠️ `CANCELLED_RESULT` 写的是「已取消」，但 `write_file` 等工具在线程里执行，线程停不下来，文件可能其实已经写完了。所以更准确的说法是「**结果未知**」。

### 3. 收尾代码里不能有 `await`

`loop.py` 里有一行注释：

```python
# Only Turn cancels this task. No awaits below, so cleanup cannot be interrupted.
```

收拾残局的代码里**一个 `await` 都没有**。如果收尾时又 `await`，就又给了别人一次打断的机会（比如用户连按两次 Esc），收尾就可能只做了一半。全部是同步代码，就能保证收尾一口气完成。

### 4. 提前停止时，给模型留一句话

```python
def end(reason):
    if committed and reason is not StopReason.COMPLETED:
        self.conversation.commit([ChatMessage("assistant", HISTORY_NOTES[reason])])
    emit(TurnEnded(reason, ...))
```

两个作用：

- **模型下一回合知道发生了什么**，否则它看到的是「工具结果……然后用户突然说了别的」，会感到困惑；
- **历史格式更规整**：tool 结果后面跟一条 assistant 消息，下一条 user 消息不会紧跟在 tool 后面。

注意条件 `committed`：情况 A1 里什么都没提交，就不加这句话，历史保持完全不变。

### 5. 五种停止条件，每一种都要干净收尾

| 停止原因 | 触发条件 | 历史末尾 |
| --- | --- | --- |
| `COMPLETED` | 模型回复里不含工具调用 | 模型的最终答复 |
| `MAX_ITERATIONS` | 一回合请求满 50 次 | 「已达迭代上限……用户可以让我继续」 |
| `UNKNOWN_TOOLS` | 连续 3 次迭代请求的**全是**不存在的工具 | 「连续多次请求了不存在的工具」 |
| `CANCELLED` | 用户按 Esc / Ctrl+C | 「用户已取消本次任务」 |
| `ERROR` | 请求失败、流中断，或代码 bug | 「请求出错，本次任务已中断」 |

上限和未知工具这两条，是防止模型「失控空转」的安全网。

### 记住这一点

> **没有副作用的，丢掉；有副作用的，记下来，并补成合法的形状再提交；收尾代码不要 `await`。**
> **历史在任何时刻都必须能原样发给模型。** 这是整个项目最核心的不变量。

### 自检

> **问**：模型请求了 `[读 A(0.05 秒), 读 B(5 秒)]`，用户在第 1 秒按了 Esc，历史里是什么？
>
> **答**：user、assistant(含两个 tool_calls)、tool(A 的内容)、tool(「已取消……」)、assistant(「用户已取消本次任务」)。

---

## 附：计划模式（Plan Mode）的「双保险」

ch04 还加了 `/plan` 和 `/do` 命令：`/plan` 让模型只调研、出计划，不能改任何东西；`/do` 切回正常模式，按计划执行。

实现上用了两道防线：

1. **不给看**：计划模式下，只把只读工具的定义发给模型（`registry.specs(read_only=True)`），并在系统提示里加一段提醒；
2. **给看也不执行**：模型可能还记得之前对话里见过的 `write_file`，照样去调用。所以 `_prepare` 里再检查一次，遇到非只读工具就直接返回错误结果「计划模式下不可用」，根本不执行。

> **重要的限制不能只靠「告诉模型别这么做」，执行层必须再拦一道。** 这个思路在后面的权限系统（ch06）会大量使用。

---

## ch04 小结：一回合里三件事在哪

```
用户按 Enter
  → start_turn：创建后台任务 + 队列，返回 Turn            ← ① 后台任务
  → 界面 async for turn.events() 消费事件                 ← ② 事件流
  循环每次迭代：
     → collect：文字实时转发、完整回复攒起来              ← ② 双路收集
     → 没有工具调用 → 提交 → TurnEnded(COMPLETED)
     → 有工具调用 → 分批：只读并发 gather，其余串行      ← ① 并发
     → ★ 本次迭代提交                                     ← ③ 每步提交
  停止条件：上限 / 未知工具 / 出错 / 取消                 ← ③ 每种都干净收尾
  Esc → task.cancel() → _run 捕获                         ← ① 只取消本回合
      → 收回复时：丢掉半截；工具执行时：补齐结果再提交     ← ③ 看有没有副作用
```

## 自检问题汇总

1. 为什么 ch04 的 `_run` 可以吞掉 `CancelledError`，而 ch02 的 `run_turn` 不可以？
2. 模型请求 `[读A, 读B, 写C, 读D]`，会分成几批？哪些是并发执行的？
3. 第 1 次迭代收回复时按 Esc，和工具执行时按 Esc，历史分别会怎样？为什么不一样？
4. 为什么每个 `ToolStarted` 都必须有一个对应的 `ToolFinished`？

## 下一章预告

ch05 到 ch09 开始让 mycoder 变得「好用」：ch05 系统提示工程化、ch06 权限系统、ch07 MCP 客户端、ch08 上下文管理、ch09 记忆与会话持久化。其中 ch06 在异步上有一个新挑战：**循环跑到一半，要停下来等用户点「允许」或「拒绝」**，而且等待期间还要能取消。
