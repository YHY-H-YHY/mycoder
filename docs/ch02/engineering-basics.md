# ch02 必须懂的四件工程事

用 ch02 的真实代码，把四件事一件一件讲清楚。每件事都按同一个顺序讲：**它要解决什么问题 → ch02 里怎么做的 → 记住哪一点**。

1. 异步 asyncio：为什么等回复的时候界面不卡
2. 流式协议 SSE：一个回复是怎么一段段变出来的
3. 失败和取消时，状态不能坏
4. 可测试性：不联网怎么测试

---

## 一、异步 asyncio：为什么等回复的时候界面不卡

### 要解决的问题

问模型一个问题，回复要几秒到几十秒才能全部回来。这段时间里程序得同时做好几件事：

- 一边收网络数据
- 一边把收到的字显示出来
- 一边让计时器每 0.1 秒跳一次
- 用户按 Ctrl+C 时要能立刻响应

如果写成普通的「发请求 → 等结果」，等待期间整个程序就卡死了。

### asyncio 的思路：只有一个人，但他不傻等

想象一个服务员（**事件循环**）同时照看好几桌（**任务**）。某一桌要等厨房出菜（**等网络**），他不会站在那儿干等，而是先去照看别的桌，菜好了再回来。

代码里的 `await` 就是「我要等了，你先去忙别的」的信号。

### ch02 里的三处关键代码

**1. 流式回复用 `async for` 一段一段拿**（`conversation.py`）

```python
async for event in self.provider.stream_chat(system, messages, thinking=...):
    if isinstance(event, TextDelta):
        reply.append(event.text)
        view.text(event.text)       # 收到一段就显示一段
```

每次 `async for` 去取下一段时，如果网络数据还没到，就会让出控制权，界面趁这个空隙去刷新计时器、响应按键。数据到了，再回来接着执行。

**2. `stream_chat` 是一个「异步生成器」**（`providers/openai_compat.py`）

```python
async def stream_chat(...):
    async with self._client.stream("POST", url, ...) as resp:
        async for event in self._iter_events(resp, secrets):
            yield event               # 产出一段，交给调用方
```

`yield` 的作用是把这一段交出去、自己暂停在这里，等调用方来要下一段时再继续。所以回复不是等全部收完才返回，而是「来一段给一段」。

**3. 一轮对话放进 worker 里跑**（`tui/app.py`）

```python
self.busy = True
self.run_worker(self._turn(text, view), exclusive=True, group="turn")
```

`run_worker` 的意思是把这轮对话作为一个后台任务交给事件循环，它和界面在同一个循环里轮流执行。这里不用线程，所以界面组件可以直接更新，不需要加锁。

### 取消：Ctrl+C 怎么让一切停下来

这是 asyncio 里最重要、也最容易忽略的一点。

用户按 Ctrl+C 后，App 退出，worker 被**取消**。取消的具体做法是：在这个任务当前停着的那个 `await` 处，抛出一个 `CancelledError` 异常。

这个异常一路向上冒：

```
停在 async for 取下一段数据的地方 ← 在这里抛出 CancelledError
   ↓ 冒出 async with client.stream(...) → with 块退出，HTTP 连接自动关闭
   ↓ 冒出 stream_chat
   ↓ 冒出 run_turn（这里没有捕获它，所以继续往上冒，后面的「写入历史」不会执行）
   ↓ 冒出 _turn，finally 把 busy 复位
```

> **记住：取消在 asyncio 里就是一个异常。只要资源都用 `with` 或 `try/finally` 管理，取消时就会被自动清理。**
> 后面章节里的 Esc 中断、杀掉 bash 进程、停掉子 Agent，用的都是这个机制。

### 自检

> **问**：为什么 `run_turn` 里写的是 `except ProviderError`，而不是 `except Exception`？
>
> **答**：`CancelledError` 不能被吞掉。吞掉的话，取消就失效了，程序会「退不出去」。（在 Python 3.8 及以后，`CancelledError` 继承自 `BaseException`，`except Exception` 本来也抓不到它。项目只捕获 `ProviderError`，意图更明确：只处理请求失败。）

---

## 二、流式协议 SSE：一个回复是怎么一段段变出来的

### 要解决的问题

模型服务端不是一次性把回复发过来，而是边生成边推送。我们需要把收到的原始字节，变成程序能用的「文本片段」。

### 服务端实际发来的东西

这是项目测试里的一份真实格式样本（`tests/fixtures/sse/deepseek_thinking.txt`，已简化）：

```
data: {"choices":[{"delta":{"reasoning_content":"用户问"}}]}

data: {"choices":[{"delta":{"reasoning_content":"9.11 和 9.9，"}}]}

: keep-alive

data: {"choices":[{"delta":{"content":"9.9 "}}]}

data: [DONE]
```

这种格式叫 **SSE**（Server-Sent Events），规则很简单：

- `data: ...` 是内容
- 一个**空行**表示一条消息结束
- `:` 开头的是注释（这里的 keep-alive 是服务端为了不让连接断开发的心跳），直接忽略
- 最后一条是 `data: [DONE]`，表示回复完了

### ch02 把它分成三层来处理

```
网络字节
  │  httpx.aiter_lines()               第 1 层：按行切开
  ▼
"data: {...}"  ""  ": keep-alive" ...
  │  iter_sse()       sse.py           第 2 层：按 SSE 规则组装成一条条消息
  ▼
SSEEvent(data='{"choices":...}')
  │  _iter_events()   openai_compat.py 第 3 层：解析 JSON，判断是思考还是正文
  ▼
ThinkingDelta("用户问") / TextDelta("9.9 ")
```

第 3 层的核心逻辑：

```python
async for sse in iter_sse(resp.aiter_lines()):
    if sse.data == "[DONE]":
        return                                   # 正常结束
    chunk = json.loads(sse.data)
    delta = chunk["choices"][0]["delta"]
    if delta.get("reasoning_content"):
        yield ThinkingDelta(...)                 # 思考过程
    if delta.get("content"):
        yield TextDelta(...)                     # 正文
raise StreamInterruptedError("连接在回复完成前关闭")   # 循环走完却没见到 [DONE]
```

### 为什么要分层

每一层只懂一件事：

- `iter_sse` 不知道什么是 JSON，也不知道什么是模型；
- `_iter_events` 不用关心空行和注释怎么处理。

这样每层都能单独测试。出了问题时，也能很快定位是哪一层的错。

### 记住最后那行 `raise`

> **连接正常关闭，不等于回复完整。**
> 如果网络在回复中途断开，`async for` 会像正常读完一样结束循环。唯一能区分的依据就是有没有收到 `[DONE]`。没收到就是被截断了，必须当作错误处理，否则半截回复会被当成完整回复存起来。

### 补充：`started` 标志

`stream_chat` 里还有一个 `started` 标志，在收到响应后置为 True。它用来区分两种网络错误：

| 情况 | `started` | 报什么错 | 含义 |
| --- | --- | --- | --- |
| 连接都没建立起来 | False | `NetworkError` | 网络不通 |
| 回复收到一半断了 | True | `StreamInterruptedError` | 回复被截断 |

### 自检

> **问**：服务端发来 `: keep-alive` 时，界面上会显示什么？
>
> **答**：什么都不显示。它在第 2 层就被当作注释丢掉了。

---

## 三、失败和取消时，状态不能坏

### 要解决的问题

ch02 里最重要的状态是**对话历史** `history`：它决定了下一轮请求时，模型能「记得」哪些内容。

一轮对话有三种结局：

- **成功**：完整收到回复；
- **失败**：网络错误、key 错误、回复中途断开等；
- **取消**：用户退出程序。

无论哪一种，历史都必须保持正确的样子：user、assistant、user、assistant……一问一答，成对出现。

### 错误的写法（项目没有这么做）

```python
self.history.append(ChatMessage("user", text))       # 先把问题记进去
async for event in provider.stream_chat(...):        # 中途失败了怎么办？
    ...
self.history.append(ChatMessage("assistant", reply))
```

如果中间失败了，历史里就多出一条孤零零的 user 消息。用户重新发送后，历史变成「user、user、assistant」，有的模型服务会直接拒绝这样的请求。

### ch02 的写法：先在旁边攒着，成功了再一次性提交

```python
messages = [*self.history, ChatMessage("user", user_text)]   # ① 复制出一个新列表，不碰 history
reply = []                                                    # ② 回复先攒在临时变量里
try:
    async for event in self.provider.stream_chat(system, messages, ...):
        ...reply.append(...)
except ProviderError as e:
    view.failed(e, elapsed)
    return                                                    # ③ 失败：直接返回，history 原封不动
self.history.append(ChatMessage("user", user_text))           # ④ 走到这里一定是成功了
self.history.append(ChatMessage("assistant", "".join(reply))) #    两条一起提交
```

三种结局分别发生什么：

| 结局 | 发生什么 | history |
| --- | --- | --- |
| 成功 | 走到 ④，两条一起追加 | 多了完整的一问一答 |
| 失败 | 在 ③ 直接 return | 完全没变 |
| 取消 | 抛出 `CancelledError`，没人捕获，函数直接中断，④ 根本执行不到 | 完全没变 |

### 另一个配套的例子：`busy` 一定会复位

```python
async def _turn(self, text, view):
    try:
        await self.conversation.run_turn(text, view)
    finally:
        self.busy = False     # 成功、失败、异常、取消，都会执行到这里
```

`busy` 为 True 时，按 Enter 不会提交新消息。如果某次异常导致它没有复位，界面就永远「忙」下去，再也发不了消息。`finally` 保证了这种情况不会发生。

### 记住这个套路

> **改重要的状态时，先在临时变量里把结果准备好，确认成功后再一次性写进去；凡是「之后必须恢复」的标志，都放在 `finally` 里恢复。**

后面的章节会大量复用这个套路：ch04 的 `conversation.commit()` 在一轮结束时一次性提交整批消息；ch09 起，mycoder 保存**自己的**记忆、团队状态等文件时，先写临时文件，再改名替换。（注意：给模型用的 `write_file` / `edit_file` 工具并没有这样做，它们是直接覆盖写入的。）

### 自检

> **问**：回复收到一半时网络断了，界面上和历史里分别是什么样？
>
> **答**：界面上保留已经显示的半截文字，下面加一行红色错误；历史里什么都没加。用户直接重发就行。

---

## 四、可测试性：不联网怎么测试

### 要解决的问题

这个程序依赖真实的模型服务。如果测试也要联网，就会很慢、要花钱、需要 key，结果还不稳定（模型每次回答都不一样）。网络断开、限流、回复中途断开这些异常情况，更是没法按需制造出来。

### 解决办法：依赖注入

核心思路很简单：**一个对象需要用到的外部东西，不在内部自己创建，而是从外面传进来。** 正式运行时传真的，测试时传假的。

ch02 里有四处这样的设计：

**1. HTTP 客户端从外面传入**

```python
class Provider:
    def __init__(self, config, client: httpx.AsyncClient): ...   # client 是传进来的
```

测试时传入一个「假网络」，让它直接返回事先准备好的内容（`tests/conftest.py`）：

```python
def make_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))
```

`MockTransport` 会拦截所有请求，交给 `handler` 处理。测试想模拟 401、500、回复中途截断，都只是改一下 `handler` 返回的内容。

App 那一层也一样：`MyCoderApp` 接收一个 `client_factory`，正式运行时创建真客户端，测试时可以换掉。

**2. Provider 本身可以换成假的**

```python
class FakeProvider(Provider):
    async def stream_chat(self, system, messages, *, thinking):
        self.requests.append((system, list(messages), thinking))   # 记下收到的请求
        for item in self.script:                                    # 按剧本回放
            ...yield item
```

`Conversation` 只认 `Provider` 这个接口，所以根本分不出真假。测试可以按剧本让它：

- 「回复两段文字」（剧本里写事件）
- 「中途抛出限流错误」（剧本里写异常）
- 「卡住不动」（剧本里写 `HANG`，用来测试取消）

**3. 时钟从外面传入**

```python
class Conversation:
    def __init__(self, provider, *, clock=time.monotonic): ...
```

测试时传一个 `FakeClock`，想让时间过去多少就拨多少，不用真的等待：

```python
clock.advance(2.0)   # 「过了 2 秒」，实际上瞬间完成
```

**4. 界面换成假的 TurnView**

`FakeView` 只是把每次调用记在一个列表里，测试最后检查调用顺序对不对。

### 看一个完整的测试，就全明白了

这是项目里真实的测试（`tests/test_conversation.py`）：

```python
async def test_single_turn():
    conv, provider = make([TextDelta("你"), TextDelta("好")])   # 剧本：回复「你」「好」两段
    view = FakeView()
    await conv.run_turn("hi", view)
    assert conv.history == [ChatMessage("user", "hi"), ChatMessage("assistant", "你好")]
    assert view.kinds() == ["started", "text", "text", "finished"]
```

不联网、不花钱、零点几毫秒跑完，结果每次都一样。

再看测试「取消时历史不变」的那个测试：

```python
async def test_cancel_propagates_and_keeps_history():
    conv, _ = make([TextDelta("part"), HANG])          # 剧本：发一段后卡住
    task = asyncio.ensure_future(conv.run_turn("q", FakeView()))
    ...等到收到第一段
    task.cancel()                                      # 模拟用户退出
    with pytest.raises(asyncio.CancelledError):
        await task                                     # 取消异常确实传出来了
    assert conv.history == []                          # 历史没被污染
```

你看，第一节（取消）和第三节（状态不能坏）讲的东西，在这里就是靠第四节的手段验证的。**四件事其实是连在一起的。**

### 记住这一点

> **看到构造函数里有 `client=`、`clock=`、`client_factory=` 这类参数，就知道这是为了测试留的接口。**
> 读测试时，先看 `conftest.py` 里有哪些假对象，后面的测试就都看得懂了。

### 自检

> **问**：想测试「服务端返回 429 时，界面上显示『请求被限流』」，需要真的去触发限流吗？
>
> **答**：不需要。让 `MockTransport` 的 handler 返回 `httpx.Response(429, ...)` 就行。

---

## ch02 小结：四件事一张图

```
用户按 Enter
  → run_worker 开一个后台任务                         ← ① 异步：界面不卡
     → run_turn 复制历史、攒回复                      ← ③ 状态：先攒着
        → async for stream_chat                       ← ① 异步：一段一段拿
           → 字节 → 行 → SSE → TextDelta              ← ② 流式协议
        → 成功：一次性写入历史 / 失败、取消：历史不变 ← ③ 状态：成功才提交
     → finally: busy = False                          ← ③ 状态：标志一定复位
测试时：client、Provider、clock、view 全换成假的      ← ④ 可测试性
```

## 四个自检问题汇总

能用自己的话回答这四个问题，ch02 的工程部分就算懂了：

1. 用户按 Ctrl+C 时，正在进行的网络请求是怎么停下来的？连接谁来关？
2. 回复收到一半网络断了，界面和历史分别会怎样？
3. 测试里是怎么「假装」有一个模型在回复的？
4. 为什么 `busy = False` 要写在 `finally` 里？

## 下一章预告

ch03 加入了工具，这四件事都会往前走一步：

- **流式协议**：要从碎片里拼出工具调用。模型说「调用 read_file，参数是 {"path": ...}」时，参数是拆成好几段推过来的。
- **状态**：一轮里多了工具调用和工具结果，「一次性提交」要处理更多条消息。
