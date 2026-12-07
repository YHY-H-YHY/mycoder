# ch03 必须懂的四件工程事

ch03 给 mycoder 装上了**工具**：模型可以读文件、写文件、改文件、执行命令、找文件、搜代码。

一轮对话从 ch02 的「问一次、答一次」，变成了：

```
问 → 模型说「我要调用 read_file」 → mycoder 执行工具 → 把结果交回模型 → 模型再答一次 → 结束
```

（ch03 只做「单轮」：工具最多执行一批，续答里模型再要工具就不执行了，连环调用留到 ch04。）

同样的四件事，在 ch03 里各往前走了一步。讲法还是：**要解决什么问题 → ch03 里怎么做的 → 记住哪一点**。

| | ch02 | ch03 新增 |
| --- | --- | --- |
| ① 异步 | 等网络时界面不卡 | 工具也要异步：子进程、线程、超时、取消时杀进程 |
| ② 流式协议 | 拼文本片段 | 拼**工具调用**片段 |
| ③ 状态 | 成功才提交历史 | 工具有**副作用**，历史规则更细；工具出错变成「结果」 |
| ④ 可测试 | 假网络、假模型 | 假工具、临时目录、监视子进程 |

---

## 一、异步：工具执行也不能卡住界面

### 要解决的问题

ch02 里需要等待的只有网络。ch03 多了两类慢操作：

- **执行命令**：`pytest` 可能跑一分钟，`sleep 999` 甚至永远不结束；
- **读写文件、搜代码**：普通的文件操作是「阻塞」的，在大项目里 grep 一遍可能要几秒。

asyncio 的服务员只有一个人。如果他亲自去做一件阻塞的事，整个餐厅（界面）就停了。

### ch03 的三个手段

**1. 命令用异步子进程**（`tools/bash.py`）

```python
proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", command, ...)
out_b, err_b = await asyncio.wait_for(proc.communicate(), limit)
```

命令在另一个进程里跑，`await proc.communicate()` 只是「等它跑完」，等待期间服务员照样去照看界面。

**2. 文件操作扔进线程**（`tools/read.py`、`grep.py` 等）

```python
return await asyncio.to_thread(self._read, args, ctx)
```

`_read` 是普通的同步函数，会阻塞。`asyncio.to_thread` 把它交给一个后台线程去做，服务员只负责 `await` 结果。

> 一句话区分：**能 `await` 的操作直接 `await`；只能阻塞的操作，用 `to_thread` 包一层再 `await`。**

**3. 超时用 `asyncio.wait_for`**

```python
await asyncio.wait_for(某个协程, 秒数)    # 到时间还没完成 → 取消它，抛出 TimeoutError
```

ch03 里有**两层**超时：

| 层 | 在哪 | 时长 | 作用 |
| --- | --- | --- | --- |
| 工具自己 | `bash.py` | 默认 120 秒，模型可指定，最多 600 秒 | 超时后杀掉命令，返回「命令已超时，已终止」 |
| 注册中心兜底 | `registry.py` 的 `execute` | 工具时限 + 5 秒 | 万一工具自己没管住时间，这里强制收尾 |

```python
# registry.py
try:
    return await asyncio.wait_for(tool.run(args, ctx), limit + TIMEOUT_GRACE)
except asyncio.TimeoutError:
    return ToolResult.error(f"工具 {tool.display_name} 执行超时（{limit:g}s）")
```

### 取消：这次要多管一个「外面的进程」

ch02 里，取消时 `async with` 会自动关闭 HTTP 连接。但子进程是**操作系统里的另一个进程**，Python 的任务被取消了，它可不会自己停。不处理的话，用户退出 mycoder 后，`npm run dev` 还在后台跑着。

所以 `bash.py` 专门处理了取消：

```python
try:
    out_b, err_b = await asyncio.wait_for(proc.communicate(), limit)
except asyncio.TimeoutError:
    _kill_tree(proc)                     # 超时：杀掉，返回错误结果
    ...
    return ToolResult.error(f"命令已超时（{limit:g}s），已终止")
except asyncio.CancelledError:
    _kill_tree(proc)                     # 取消：杀掉，然后继续往上抛
    raise
```

两点要注意：

- **杀的是「进程树」**，不是单个进程。`sh -c "npm run dev"` 会再启动 node，只杀 sh 的话 node 会变成孤儿继续跑。所以 Linux 上用 `start_new_session=True` 让命令自成一组，再用 `os.killpg` 整组杀掉；Windows 上用 `taskkill /T`。
- **杀完一定要 `raise`**。捕获 `CancelledError` 只是为了顺手清理，清理完必须把它继续抛出去，取消才会生效（ch02 讲过：吞掉取消，程序就退不出去）。

线程里的工作没法从外面强行停掉，所以 `glob`、`grep` 用了一个「停止标志」：

```python
stop = threading.Event()
try:
    return await asyncio.to_thread(self._glob, args, ctx, stop)
finally:
    stop.set()        # 超时或取消时，通知线程：别干了

# 线程里每处理一个文件都检查一下
if stop.is_set():
    break
```

### 记住这一点

> **取消时，Python 自己管理的资源（`with` 块）会被自动清理；Python 之外的东西（子进程、线程）要你亲手收拾：子进程杀进程树，线程发停止信号。收拾完记得把 `CancelledError` 继续往上抛。**

### 自检

> **问**：模型执行了 `sleep 30`，用户在第 5 秒按 Ctrl+C 退出，sleep 进程会怎样？
>
> **答**：`CancelledError` 在 `await proc.communicate()` 处抛出，`bash.py` 捕获后调用 `_kill_tree` 杀掉整个进程组，再继续抛出。sleep 进程会被立刻终止（测试 `test_cancel_kills_process` 验证的就是这件事）。

---

## 二、流式协议：工具调用是一块块拼起来的

### 要解决的问题

模型决定调用工具时，不会一次把「调用 read_file，参数 {"path": "README.md"}」整句发过来，而是**拆成很多片**推送。而且一次回复里可以有好几个工具调用，它们的碎片还会**交错到达**。

### 服务端实际发来的东西

这是测试样本 `tests/fixtures/sse/openai_tool_calls.txt` 的内容（只保留了 `delta` 部分）：

```
1  {"content":"我先看看。"}
2  {"tool_calls":[{"index":0,"id":"call_abc","function":{"name":"read_file","arguments":""}}]}
3  {"tool_calls":[{"index":0,"function":{"arguments":"{\"path\":"}}]}
4  {"tool_calls":[{"index":1,"id":"call_def","function":{"name":"grep","arguments":""}}]}
5  {"tool_calls":[{"index":0,"function":{"arguments":" \"README.md\"}"}}]}
6  {"tool_calls":[{"index":1,"function":{"arguments":"{\"pattern\": \"TODO\", "}}]}
7  {"tool_calls":[{"index":1,"function":{"arguments":"\"glob\": \"*.py\"}"}}]}
8  data: [DONE]
```

逐行看：

- 第 1 行：普通正文，跟 ch02 一样。
- 第 2 行：开始第 0 号调用，告诉你 id 和工具名，参数还是空的。
- 第 3 行：第 0 号的参数片段 `{"path":`，**这还不是合法 JSON**。
- 第 4 行：第 1 号调用插进来了。
- 第 5 行：又回到第 0 号，补上 ` "README.md"}`。
- 第 6、7 行：第 1 号的参数分两段到达。

### 怎么拼：按 `index` 分格子，参数往后接

`providers/tool_calls.py` 里的 `ToolCallAccumulator`（累加器）做的事就是：给每个 `index` 开一个格子，碎片来了就放进对应的格子里。

```
格子 0: id=call_abc  name=read_file  arguments = '{"path":' + ' "README.md"}'
格子 1: id=call_def  name=grep       arguments = '{"pattern": "TODO", ' + '"glob": "*.py"}'
```

核心代码：

```python
slot = self._slots.setdefault(index, {"id": "", "name": "", "arguments": ""})
...
slot["arguments"] += arguments          # 参数碎片按到达顺序直接拼接
```

**什么时候算拼完？** 收到 `[DONE]` 的时候。在那之前，参数可能还差半截，不能解析。

```python
# openai_compat.py 的 _iter_events
if sse.data == "[DONE]":
    if tool_calls.has_calls():
        yield ToolCallsEvent(tool_calls.result())    # 一次性交出所有完整的调用
    return
...
tool_calls.feed(delta.get("tool_calls"))             # 每个分片都喂给累加器
```

所以对上层来说，正文是「来一段给一段」（`TextDelta`），工具调用却是「全部拼好才一次性给」（`ToolCallsEvent`）。

### 兼容各家服务的小细节（知道就行）

累加器里还处理了几种「不太规范」的服务端：

- 有的服务在**每个**分片里都重复完整的 id 和工具名 → 片段和已有值相同就不再拼接，避免变成 `read_fileread_file`；
- 有的服务**不带 `index`** → 看到新的 id 就开新格子，否则接到最近的那个格子；
- 参数为空 → 当作 `"{}"`。

### 拼出来的东西，还得「验货」

拼好的参数只是一串文本，**不保证是合法 JSON**，也不保证字段齐全（模型会犯错）。所以执行前，注册中心先 `prepare`（`tools/registry.py`）：

```python
tool = self.get(call.name)                   # 工具存在吗？
args = json.loads(raw)                       # 是合法 JSON 吗？
problem = _validate(args, tool.parameters)   # 必填参数齐吗？类型对吗？
```

任何一步不对，都不会抛异常，而是生成一个**错误结果**（下一节讲为什么）。

### 记住这一点

> **流里的东西分两种：正文可以边收边用；工具调用必须攒齐（等到 `[DONE]`）才能用，用之前还要验货。**

### 自检

> **问**：如果连接在第 5 行之后断开，会发生什么？
>
> **答**：没收到 `[DONE]`，`_iter_events` 循环结束后抛出 `StreamInterruptedError`。半截的工具调用不会被交出去，更不会被执行。这和 ch02「没有 `[DONE]` 就是截断」是同一条规则。

---

## 三、状态：工具一旦执行，就「回不去了」

### 要解决的问题

ch02 的规则很简单：成功才写历史，失败什么都不写。

但 ch03 里有个新情况：**工具会产生副作用**。比如模型调用 `write_file` 改了一个文件，然后第二次请求（续答）失败了。这时如果像 ch02 那样把这一轮全部丢掉，下一轮模型就不知道自己改过文件，可能会再改一次，或者做出错误的判断。

### ch03 的规则：分阶段提交

`agent.py` 的 `run_turn` 把一轮拆成三个阶段，每个阶段结束时决定提交什么：

```python
pending = [ChatMessage("user", user_text)]          # 先攒在 pending 里

# 阶段 1：第一次请求
try:
    reply = await self._request(snapshot + pending, view)
except ProviderError as e:
    view.failed(...); return                        # 失败 → 什么都不提交（同 ch02）

if not reply.calls:
    self.conversation.commit(pending + [_assistant(reply)])   # 没要工具 → 同 ch02，提交一问一答
    return

# 阶段 2：执行工具
pending.append(_assistant(reply))                   # 带工具调用的 assistant 消息
for call in reply.calls:
    result = await self.registry.execute(prepared, self.ctx)
    pending.append(ChatMessage("tool", result.content, tool_call_id=call.id))
self.conversation.commit(pending)                   # ★ 副作用已发生 → 立刻提交

# 阶段 3：续答
try:
    follow = await self._request(self.conversation.snapshot(), view)
except ProviderError as e:
    view.failed(...); return                        # 续答失败 → 工具那部分已经保住了
self.conversation.commit([ChatMessage("assistant", text, ...)])
```

各种结局下，历史里留下什么：

| 结局 | 历史里新增 |
| --- | --- |
| 第一次请求失败 | 无 |
| 没调用工具，成功 | user, assistant |
| 工具执行完，续答失败 | user, assistant(含 tool_calls), tool… |
| 全部成功 | user, assistant(含 tool_calls), tool…, assistant |
| 工具执行中被取消 | 无（★ 那一行还没执行到） |

关键是带 ★ 的那一行：**工具全部执行完，马上提交，然后才发续答请求。**

### 为什么「工具执行完续答失败」的历史仍然合法？

模型服务对消息格式有要求：一条带 `tool_calls` 的 assistant 消息后面，**每个调用都必须跟着对应 id 的 tool 结果**，否则下一次请求会被拒绝。

ch03 是**整批**提交的：assistant 和它所有的 tool 结果一起写进去，不会出现「有调用、没结果」的半截状态。下一轮用户再发消息时，历史是 `user, assistant, tool, user`，这个格式是合法的（测试 `test_follow_up_failure_keeps_tool_results` 验证的就是这一点）。

### 另一个新规则：工具出错不是「异常」，而是「结果」

ch02 里出错就结束这一轮。但工具出错是**常态**：文件不存在、edit 的原文没找到、命令退出码非 0……这些都应该**告诉模型**，让它自己调整，而不是让这一轮崩掉。

所以工具在任何失败下都返回 `ToolResult`，不抛异常：

```python
@dataclass(frozen=True)
class ToolResult:
    content: str              # 给模型看的完整内容
    is_error: bool = False    # 是不是失败
    summary: str = ""         # 界面上那一行摘要，如「读取 137 行」
    preview: tuple = ()       # 界面上额外显示的几行（命令输出）
```

注册中心的 `execute` 是最后一道保险：

```python
except asyncio.TimeoutError:
    return ToolResult.error("...执行超时")       # 超时 → 错误结果
except asyncio.CancelledError:
    raise                                       # 取消 → 必须往上抛（唯一的例外）
except Exception as e:
    return ToolResult.error(f"...内部错误：{e}") # 工具自己有 bug → 也变成错误结果
```

> 注意这里写的是 `except Exception`，ch02 却特意不这么写。区别在于：这里就是要兜住**所有**普通异常，而 `CancelledError` 前面已经单独放行了。

还有一个细节：**命令退出码非 0 不算错误**（`is_error=False`）。`pytest` 失败返回 1 是很正常的结果，模型要看的就是这个输出。

### 记住这一点

> **有副作用的操作一完成，就把它记下来；记录要成组提交，保证随时都是合法格式。**
> **给模型用的工具，失败要变成「结果」告诉模型，只有取消才作为异常往上抛。**

### 自检

> **问**：模型请求了两个工具：第一个的工具名写错了，第二个正常。会怎样？
>
> **答**：两个都会「执行」。第一个在 `prepare` 时就生成了「未知工具：xxx，可用工具：……」的错误结果，第二个正常执行。两条 tool 结果都回灌给模型，这一轮照常继续（测试 `test_multiple_calls_run_in_order_with_errors_as_results`）。

---

## 四、可测试性：工具怎么测

### 要解决的问题

工具会碰真实的文件系统和进程。测试时既不能改坏你的项目文件，也要能验证「超时会杀进程」这种很难手动构造的情况。

### 手段 1：工作目录从外面传入（`ToolContext`）

```python
@dataclass(frozen=True)
class ToolContext:
    cwd: Path     # 相对路径的基准；工具从不使用进程当前目录

    def resolve(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else self.cwd / path
```

工具里所有相对路径都通过 `ctx.resolve()` 解析，不依赖 `os.getcwd()`。测试时把 pytest 给的临时目录传进去：

```python
@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)    # 每个测试一个全新的空目录，测完自动删除
```

这和 ch02 传入 `client`、`clock` 是同一个思路：**外部环境从外面传入。**

### 手段 2：假工具（`FakeTool`）

测 `Agent` 的编排逻辑时，不需要真的读文件。`conftest.py` 里的 `FakeTool.make` 可以造出任意行为的工具：

- 返回一个指定的 `ToolResult`
- 抛出一个异常（测「工具崩溃不影响会话」）
- 睡几秒再返回（测「执行中取消」）

再配合 ch02 就有的 `FakeProvider`，现在它的剧本可以**按请求分段**（`per_request=True`）：第一次请求返回什么，第二次（续答）返回什么。

```python
async def test_tool_round_trip():
    read = FakeTool.make("read_file", display="Read",
                         result=ToolResult("项目代号是青鸟", summary="读取 1 行"))
    script = [
        [TextDelta("我先看看。"), calls(("c1", "read_file", '{"path": "README.md"}'))],  # 第 1 次请求
        [TextDelta("代号是青鸟。")],                                                      # 第 2 次请求
    ]
    agent, provider = make(script, tools=[read], per_request=True)
    await agent.run_turn("代号是什么", FakeView())

    assert read.calls == [{"path": "README.md"}]          # 工具确实收到了正确参数
    assert [m.role for m in agent.history] == ["user", "assistant", "tool", "assistant"]
```

### 手段 3：监视子进程（`monkeypatch`）

要验证「取消后进程真的被杀了」，测试得先拿到进程号。`test_tool_bash.py` 用 `monkeypatch` 把 `_spawn` 临时换成一个「间谍」：照常启动进程，顺便把进程记下来。

```python
@pytest.fixture
def spawned(monkeypatch):
    procs = []
    original = bash_mod._spawn
    async def spy(command, ctx):
        proc = await original(command, ctx)
        procs.append(proc)                  # 记下来
        return proc
    monkeypatch.setattr(bash_mod, "_spawn", spy)
    return procs

async def test_cancel_kills_process(ctx, spawned):
    task = asyncio.ensure_future(run(ctx, "sleep 30"))
    ...等进程启动
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not alive(spawned[0].pid)        # 进程确实没了
```

这也是为什么启动进程要单独写成 `_spawn` 函数：**把「和外部打交道」的那一小步单独拎出来，测试就能替换或监视它。**

### 手段 4：SSE 样本文件

工具调用的分片格式很复杂，测试直接用真实格式的样本文件（`openai_tool_calls.txt`、`deepseek_tool_calls.txt`），通过 ch02 的 `MockTransport` 回放，验证累加器能拼出正确的调用。

### 记住这一点

> **想测什么，就把它依赖的外部东西变成参数，或者单独拎成一个可替换的小函数。** ch03 新增的是：工作目录（`ToolContext`）、工具（`FakeTool`）、启动进程（`_spawn`）。

### 自检

> **问**：为什么工具里不直接用 `open("README.md")`，而要写 `open(ctx.resolve("README.md"))`？
>
> **答**：一是测试时能指向临时目录；二是不依赖进程当前目录，后面子 Agent 在别的目录工作时也不会出错。

---

## ch03 小结：一轮对话里四件事在哪

```
用户按 Enter
  → 第 1 次请求，async for 收流                         ← ① 异步
     → 正文边收边显示；工具调用碎片喂给累加器           ← ② 流式：按 index 拼
     → [DONE] → 一次性交出 ToolCallsEvent                ← ② 流式：攒齐才用
     → 失败：什么都不提交                               ← ③ 状态
  → 逐个工具：prepare 验货 → execute                    ← ② 验货 / ③ 错误即结果
       → bash 用子进程，文件操作用 to_thread            ← ① 异步
       → wait_for 两层超时；取消时杀进程树、线程发停止  ← ① 异步 / 取消
  → ★ 全部工具执行完，整批提交                          ← ③ 状态：副作用要记住
  → 第 2 次请求（续答），失败也不影响已提交的部分       ← ③ 状态
测试：tmp_path、FakeTool、按请求分段的剧本、监视 _spawn ← ④ 可测试
```

## 四个自检问题汇总

1. 模型执行的命令卡住了，有哪两层机制保证它最终会停下来？用户直接退出呢？
2. 为什么工具调用不能像正文那样「来一段用一段」？
3. 工具改了文件、续答却失败了，历史里有什么？为什么要这样？
4. 为什么 `registry.execute` 可以写 `except Exception`，ch02 的 `run_turn` 却不行？

## 下一章预告

ch04 把「单轮」变成**循环**：模型可以连续调用工具，直到它自己说「做完了」。四件事会继续往前走：

- **异步 / 取消**：多了 Esc 中断当前这一轮（不退出程序），取消后状态要「补齐」。
- **状态**：循环里每一步都要提交，被中断时没有结果的工具调用要补上占位结果，否则历史格式就不合法了。
- **并发**：只读工具可以**同时**执行，这是第一次真正的并发。
