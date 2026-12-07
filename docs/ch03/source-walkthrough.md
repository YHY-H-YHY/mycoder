# ch03 源码讲解：工具系统

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`3ff34e6` → `c2bc9da`。本章的 `agent.py`（单轮编排）在 ch04 被 `agent/` 包取代，下面会用 `git show c2bc9da:src/mycoder/agent.py` 的原始版本讲解。

---

## 1. 本章做了什么

让模型从「只能动嘴」变成「能动手」。一次工具调用的完整链路：

```
模型回复（流式）
  delta.tool_calls 分片 ──► ToolCallAccumulator 拼装 ──► ToolCallsEvent(calls)
                                                              │
ToolRegistry.prepare(call)  解析 JSON + 按 Schema 校验 ◄───────┘
  └─ PreparedCall(tool, args, display_name, key_arg, error?)
ToolRegistry.execute(prepared, ctx)  超时兜底 + 异常兜底
  └─ ToolResult(content, is_error, summary, preview)
       ├─ content  ──► ChatMessage("tool", content, tool_call_id) 回灌给模型
       └─ summary/preview ──► UI: ● Read(README.md)
                                   ⎿ 读取 137 行
```

三条贯穿全章的原则：

1. **工具永远不抛异常**，失败统一包成 `ToolResult.error(...)` 回给模型，让模型自己调整重试。
2. **给模型的内容（content）和给人看的内容（summary/preview）分离**。
3. **所有限制（超时、行数、字符数）集中在 `tools/limits.py`**，硬编码不可配置。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `providers/base.py` | 新增 `ToolCall`、`ToolSpec`、`ToolCallsEvent`；`ChatMessage` 增加 `tool_calls`/`tool_call_id` |
| `providers/tool_calls.py` | 流式工具调用分片拼装器 |
| `providers/openai_compat.py` | 请求带 `tools`；历史中的 tool 消息转成协议格式 |
| `tools/base.py` | `Tool` 抽象、`ToolResult`、`ToolContext` |
| `tools/registry.py` | 注册中心：注册 / 查找 / 导出 / 校验 / 执行 |
| `tools/limits.py` | 所有超时和大小上限 |
| `tools/text.py` | 共享小工具：单行化、截断、glob→正则、遍历目录、二进制检测 |
| `tools/read.py` `write.py` `edit.py` `bash.py` `glob.py` `grep.py` | 六个核心工具 |
| `agent.py`（ch03 版） | 单轮编排：请求 → 执行工具 → 续答 → 停 |
| `prompts.py`（ch03 版） | 系统提示词加入工具使用约定 |
| `tui/widgets.py` | `ToolCallLine`：`● Read(path)` + `⎿ 结果摘要` |

---

## 3. 协议层：工具调用的「线上格式」

### 3.1 流式分片拼装：`providers/tool_calls.py`

模型的工具调用在 SSE 里是**碎片化**到达的：

```json
{"delta":{"tool_calls":[{"index":0,"id":"call_ab","function":{"name":"read_file","arguments":""}}]}}
{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\"pa"}}]}}
{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"th\":\"a.py\"}"}}]}}
{"delta":{"tool_calls":[{"index":1,"id":"call_cd", ...}]}}       ← 并行的第二个调用
```

`ToolCallAccumulator`（`tool_calls.py:10`）按 `index` 归槽：

- `arguments` 一律**按到达顺序拼接**；
- `id` 和 `name` 也可能被拆开，所以也拼接——**但是**有些服务器每个 chunk 都重复完整 id/name，于是 `_merge()`（`tool_calls.py:69`）规定「与已收集值完全相同的片段忽略」；
- 有些兼容服务器**不发 `index`**：带新 `id` 的片段开新槽，否则续到最近的槽（`tool_calls.py:35-39`）；
- `result()` 时空 id 补成 `call_{index}`，空 arguments 补成 `"{}"`。

这个类的 docstring 把每条兼容规则都写清楚了，是「**防御性解析第三方数据**」的范例：每一条 if 背后都是一个真实服务器的怪癖。

### 3.2 何时产出 `ToolCallsEvent`

在 `openai_compat._iter_events()` 里，每个 chunk 都 `tool_calls.feed(delta.get("tool_calls"))`，但只在收到 `[DONE]` 时**一次性** `yield ToolCallsEvent(...)`（`openai_compat.py:130-134`）。所以：

- 正文 `TextDelta` 照常实时流出；
- 工具调用只在流**完整结束**后才出现——截断的流会抛 `StreamInterruptedError`，永远不会执行半截参数的工具。

### 3.3 历史回传：`_wire_message()`（`openai_compat.py:166`）

```python
tool      → {"role":"tool", "tool_call_id":..., "content":...}
assistant → {"role":"assistant", "content": text or None,
             "tool_calls":[{"id","type":"function","function":{"name","arguments"}}],
             "reasoning_content": ...}   # 仅 DeepSeek 思考模式需要
```

细节：

- 带 tool_calls 的 assistant 消息 `content` 可以是 `None`；不带时必须是 `""`（某些服务端拒绝 null）。
- `reasoning_content` 回传：DeepSeek 在思考 + 工具场景下**要求**把思考内容原样送回，否则报 400。这就是 `ChatMessage.reasoning` 字段存在的原因——它被保存、被发送，但**从不显示**。

---

## 4. 工具抽象：`tools/base.py`

```python
class Tool(ABC):
    name: ClassVar[str]           # 线上名 "read_file"
    display_name: ClassVar[str]   # UI 名 "Read"
    description: ClassVar[str]    # 给模型看
    parameters: ClassVar[dict]    # JSON Schema
    key_param: ClassVar[str]      # UI 括号里显示哪个参数
    timeout: ClassVar[float] = 30.0
    read_only: ClassVar[bool] = False   # （ch04 加的）
    async def run(self, args, ctx) -> ToolResult: ...
```

用 `ClassVar` 定义元数据：工具是**无状态单例**，所有信息都是类级别常量，`spec()` 直接拼成 `ToolSpec`。

`ToolResult`（`base.py:15`）四个字段：

| 字段 | 给谁 | 例 |
| --- | --- | --- |
| `content` | 模型 | 带行号的完整文件内容 |
| `is_error` | 模型 + UI（红色） | 结构化失败。注意：**非零退出码、无匹配都不算 error** |
| `summary` | UI 一行 | `读取 137 行` |
| `preview` | UI 附加行 | bash 输出前 5 行 |

`ToolContext.resolve()`（`base.py:37`）：相对路径基于 `ctx.cwd`，**永远不用进程当前目录**。这一点在 ch14 Worktree 里至关重要——同一个进程里不同 Agent 有不同的 cwd。

---

## 5. 注册中心：`tools/registry.py`

### 5.1 两阶段：`prepare()` → `execute()`

为什么不直接 `execute(call)`？因为 UI 要在执行**之前**显示 `● Read(a.py)`，ch06 的权限检查也要在执行前拿到解析好的参数。所以拆成：

**`prepare(call)`（`registry.py:67`）——只解析、不执行**：

1. 工具不存在 → error：「未知工具：xx。可用工具：...」（把可用列表告诉模型，便于它纠正）
2. JSON 解析失败 → error，并用 `_guess_key_arg()` 正则从坏 JSON 里**尽量抠出 key_arg** 给 UI 显示
3. 不是对象 → error
4. `_validate()` 按 Schema 检查 required 和基本类型（string/integer/boolean）

返回 `PreparedCall`，失败信息放在 `.error` 字段里，而不是抛出。

**`execute(prepared, ctx)`（`registry.py:93`）——三层兜底**：

```python
if prepared.error: return prepared.error        # 准备阶段就失败了
try:
    return await asyncio.wait_for(tool.run(...), limit + TIMEOUT_GRACE)
except asyncio.TimeoutError:   return ToolResult.error("执行超时")
except asyncio.CancelledError: raise            # 用户取消 / 退出必须向上传
except Exception as e:         return ToolResult.error(f"内部错误：{e}")  # 工具 bug 不崩会话
```

- `TIMEOUT_GRACE = 5`：工具自己有超时（bash 会先杀进程再返回友好信息），注册中心的超时是**最后防线**，多给 5 秒让工具自己处理。
- `CancelledError` 必须单独 `raise`——Python 3.8+ 它不再是 `Exception` 子类，但显式写出来表明意图。

### 5.2 `_validate()` 为什么手写？

没有引入 `jsonschema` 库：六个工具的参数只用到 `string/integer/boolean` + `required`，20 行足够，而且错误消息可以是中文、可控。注意 `integer` 要排除 `bool`（又是 `True` 是 int 的坑）。

---

## 6. 六个工具逐个看

### 6.1 共同模式

除 bash 外，文件类工具都是：

```python
async def run(self, args, ctx):
    return await asyncio.to_thread(self._read, args, ctx)   # 同步 IO 丢到线程池
```

文件 IO 是阻塞的，直接在事件循环里做会卡住 UI 刷新。`to_thread` 是最简单的解法。

### 6.2 `read_file`（`read.py`）

- 先 `read_bytes()`，用 `looks_binary()`（前 8KB 里有 `\x00`）判断二进制，再 `decode("utf-8-sig")`——`-sig` 自动去掉 Windows 记事本的 BOM。
- 输出格式 `{lineno:>6}\t{line}`，模仿 `cat -n`。**行号让模型能精确引用位置**，但也带来一个坑：模型会把行号前缀复制进 `edit_file` 的 `old_string`，所以 edit 的 description 里专门提醒了。
- 超过 2000 行 / 单行超过 2000 字符就截断，并在末尾告诉模型**怎么继续读**：「可指定 offset=2001 继续读取」。截断说明是写给模型的操作指引，不只是告知。

### 6.3 `edit_file`（`edit.py`）——最精巧的一个

精确唯一匹配替换。错误分支覆盖了 spec 里每种情况（空、相同、不存在、0 次、多次），并且每个错误消息都**告诉模型下一步怎么做**。

两个跨平台细节：

```python
bom = data.startswith(codecs.BOM_UTF8)                # 记住原文件有没有 BOM，写回时保持
...
if count == 0 and "\r\n" in text and "\r\n" not in old and "\n" in old:
    old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")   # CRLF 自动适配
```

模型几乎总是发 `\n`，而 Windows 文件是 `\r\n`。匹配失败时自动换成 CRLF 再试一次——这是验收时在 Windows 上真实踩到的坑。写回用 `write_bytes`，不经过文本模式的换行转换。

### 6.4 `write_file`（`write.py`）

`open(..., newline="")`：**关闭 Python 的换行翻译**，模型写什么就是什么。父目录自动 `mkdir(parents=True)`。

description 里写「只修改文件的一部分时请用 edit_file」——提交 `2ddb140` 专门加强过：模型倾向于整文件重写，既浪费 token 又容易丢内容。

### 6.5 `bash`（`bash.py`）

```python
# Windows
create_subprocess_exec("powershell", "-NoProfile", "-NonInteractive", "-Command", PS_PREFIX + command)
# 其他
create_subprocess_exec("/bin/sh", "-c", command, start_new_session=True)
```

- `PS_PREFIX` 把 PowerShell 输出编码设成 UTF-8，否则中文在管道里变乱码。
- `stdin=DEVNULL`：交互式命令会立刻拿到 EOF 而不是挂住。
- `start_new_session=True`：子进程有自己的进程组，超时时 `os.killpg` 能**杀掉整棵进程树**；Windows 用 `taskkill /F /T`。只杀 shell 会留下孤儿进程（比如 `npm run dev` 起的 node）。
- `CancelledError` 分支也要杀进程树再 `raise`（spec N2：退出时不能留下后台命令）。
- `_format()`：输出超过 30000 字符时，**按 stdout/stderr 各自长度比例分配预算**，避免一方把另一方挤没。
- `kill_tree` 被导出了，ch12 的 Hook 执行 shell 动作时复用它。

### 6.6 `glob` / `grep`

- `glob_to_regex()`（`text.py:33`）自己把 glob 翻译成正则：`**/` → `(?:.*/)?`、`*` → `[^/]*`、`[!x]` → `[^x]`；Windows 上忽略大小写。没用 `pathlib.glob`，因为它没法在遍历时剪枝 `node_modules` 这种目录。
- `walk_files()`（`text.py:78`）：`os.walk` + **原地修改 `dirnames[:]`** 来剪枝——这是 `os.walk` 的标准技巧，被剪掉的目录根本不会进入。（ch14 又加了跳过 `.mycoder/worktrees`。）
- **`stop = threading.Event()` 的用法**（`glob.py:35`、`grep.py:56`）：`to_thread` 里的线程没法被 cancel；超时或取消时 `finally: stop.set()`，线程循环里检查 `stop.is_set()` 自行退出。这是「**可取消的线程任务**」的惯用写法。
- grep 跳过 >5MB 的文件和二进制文件，并在结果里列出跳过了哪些大文件——让模型知道「没搜到」不等于「不存在」。
- 「无匹配」是正常结果（`is_error=False`），不是错误。

---

## 7. 单轮编排：ch03 版 `agent.py`

（最终代码里已不存在，用 `git show c2bc9da:src/mycoder/agent.py` 查看）

```python
async def run_turn(self, user_text, view):
    pending = [ChatMessage("user", user_text)]
    reply = await self._request(history + pending, view)        # 请求 1
    if not reply.calls:
        self.conversation.commit(pending + [assistant]); return  # 普通回答
    pending.append(assistant_with_calls)
    for call in reply.calls:                                     # 顺序执行每个工具
        prepared = self.registry.prepare(call)
        view.tool_started(...)
        result = await self.registry.execute(prepared, self.ctx)
        view.tool_finished(...)
        pending.append(ChatMessage("tool", result.content, tool_call_id=call.id))
    self.conversation.commit(pending)        # ← 副作用已经发生：即使续答失败也要保留
    follow = await self._request(history, view)                  # 请求 2：续答
    if follow.calls:                         # 本章不支持连环调用
        追加「单轮工具调用已达上限，以下工具未执行：...」
```

值得注意的两个决定：

1. **工具执行完立刻 commit**（注释：The side effects have happened）。文件已经被改了，如果续答失败就把这段历史丢掉，模型下次就不知道自己改过文件。这修正了 ch02「失败不入历史」的简单规则：**入历史的判据是「是否完整且已产生副作用」**。
2. **续答请求仍然带 tools 定义**（注释：so the wire format stays valid）。历史里已经有 tool 消息了，某些服务端要求此时请求中必须有 tools 字段。

`TurnView` 是一个 `Protocol`（鸭子类型接口），Agent 通过它回调 UI。ch04 把这种「回调」改成了「事件流」，可以对比两种设计。

---

## 8. UI：`ToolCallLine`（`tui/widgets.py:219`）

```
● Read(src/mycoder/cli.py)
  ⎿ 读取 242 行
```

- 运行中显示 `⎿ 运行中…`，`finish(result)` 后替换成 summary，错误为红色。
- `text-wrap: nowrap; text-overflow: ellipsis`：工具行永远单行、超长加省略号（注释说明了 Textual 忽略 Rich 的 `no_wrap`，只能用 CSS）。
- `key_arg` 用 `one_line()` 把换行折叠成空格、截到 60 字符——bash 多行命令也只占一行。

---

## 9. 系统提示词（ch03 版 `prompts.py`）

在 ch02 的人设之上加了：可用工具列表、工作目录、操作系统与 shell、四条使用约定（先读后改、优先 edit、old_string 逐字复制、每轮只调一次工具）。ch05 会把它拆成模块化结构。

工具的 **description 本身也是提示词**：bash 的描述里明确写了「不要用 cat/ls/grep 代替专用工具」（ch05 T7 加强）。提示词分散在两处：全局规则放系统提示，单个工具的用法放 description。

---

## 10. 思考题

1. `prepare()` 和 `execute()` 为什么要拆开？列出至少两个使用 `PreparedCall` 而不执行的场景。（提示：UI 显示、权限检查、Plan Mode 过滤）
2. 为什么 `ToolCallsEvent` 只在 `[DONE]` 后产出，而不是每拼完一个就产出？
3. grep 里的 `stop` Event 去掉会怎样？（提示：超时后线程仍在后台扫盘）
4. 「无匹配」为什么不是 `is_error=True`？
5. 想加一个 `list_dir` 工具，需要改哪些地方？（答：新建工具类 + 在 `default_registry()` 注册，编排代码不动——这正是 spec F1 的要求。）
