# ch08 源码讲解：上下文管理

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`a3f6ebe` → `b93bbf7`。
> 本章在 `tui/commands.py` 里做了一个简易命令注册表（为了 `/compact`），ch10 被 `command/` 包取代，这里不展开。

---

## 1. 本章做了什么

历史只增不减 → 长任务撑爆上下文窗口 → 服务端 400「上下文过长」→ 会话报废。ch08 用**两层压缩**让会话可以无限进行下去：

```
                       工具执行完、提交历史之前
第 1 层（卸载 offload）  ── 单个结果 >50KB 或一次回复的结果合计 >200KB
                           → 完整内容存到 .mycoder/sessions/<id>/tool-results/<call_id>
                           → 历史里只留「前 20 行预览 + 文件路径」

                       每次请求之前
第 2 层（摘要 compact）  ── 估算 token ≥ 窗口 - 33000
                           → 旧历史交给模型总结成 9 节摘要
                           → 新历史 = [摘要 + 最近文件内容 + 工具列表] + 最近 ≥10k token 的原文尾巴

紧急路径               ── 请求返回「上下文过长」
                           → 立即压缩一次并重试；再失败才报错

手动                   ── /compact
```

辅助设施：会话 id 与会话目录、token 估算器、自动压缩熔断器、最近操作文件跟踪。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `context/limits.py` | 所有阈值常量（只有 `context_window` 可配置） |
| `context/tokens.py` | 字符数统计 + `TokenEstimator`（服务端锚点 + 增量估算） |
| `context/session.py` | `SessionRuntime`：会话 id、估算器、熔断器、最近文件 |
| `context/offload.py` | 第 1 层：大结果卸载到磁盘 |
| `context/compact.py` | 第 2 层：切分、渲染、请求摘要、组装新历史 |
| `context/recovery.py` | 压缩后附加的「最近文件 + 可用工具」 |
| `config.py` | `context_window` 字段（≥ 40000） |
| `providers/errors.py` | `ContextTooLongError` + 识别正则 |
| `conversation.py` | `replace()`：一步替换整个历史 |
| `agent/loop.py` | `_request()` 紧急重试、`_compact()`、自动触发、offload 接入 |
| `agent/events.py` | `CompactStarted/Finished/Failed/Skipped` |
| `tui/widgets.py` | `ContextNotice`：「已压缩，token 从 X 降至 Y」 |

---

## 3. 常量：`context/limits.py`

| 常量 | 值 | 含义 |
| --- | --- | --- |
| `CHARS_PER_TOKEN` | 3.5 | 粗估：3.5 字符 ≈ 1 token |
| `TOOL_RESULT_MAX_BYTES` | 50 000 | 单个工具结果超过就卸载 |
| `MESSAGE_RESULTS_MAX_BYTES` | 200 000 | 一次回复所有结果合计上限 |
| `COMPACT_RESERVE_TOKENS` | 33 000 | 阈值 = 窗口 − 33000（留给输出和下一轮） |
| `MIN_CONTEXT_WINDOW` | 40 000 | 窗口太小装不下预留 |
| `TAIL_MIN_TOKENS` / `TAIL_MIN_MESSAGES` | 10 000 / 5 | 保留原文的尾巴至少多大 |
| `MIN_COMPACT_TOKENS` | 2 000 | 旧部分太小不值得总结 |
| `MAX_AUTO_FAILURES` | 3 | 自动压缩熔断 |
| `RECENT_FILES_MAX` / `RECENT_FILE_MAX_TOKENS` | 5 / 5000 | 压缩后附带的文件 |

---

## 4. Token 估算：`context/tokens.py`

本地没有 tokenizer（DeepSeek 和 OpenAI 的分词器不同，也不想引入依赖），怎么估算下一次请求有多少 token？

```python
class TokenEstimator:
    def anchor(self, input_tokens, request_chars):   # 每次请求后：服务端说了 X token，当时请求 Y 字符
        self._tokens, self._chars = input_tokens, request_chars
    def estimate(self, request_chars):
        if 没有锚点: return ceil(request_chars / 3.5)
        return self._tokens + ceil((request_chars - self._chars) / 3.5)    # 锚点 + 增量
```

**用服务端的精确计数做锚点，只对增量部分粗估**。会话越长，锚点覆盖的比例越大，误差越小。

`request_chars()` 统计系统提示两段 + 工具定义 JSON + 所有消息（含 reasoning 和 tool_calls 参数），和真正发出去的内容一一对应。

锚点在 `Agent._request()` 末尾设置（`agent/loop.py:746`）；压缩后 `reset()`，因为历史整个变了。

`tokens_per_char()`：锚点处服务端实测的 token/字符比。压缩后报告「降至多少 token」时用这个比例换算（`loop.py:788-796`），保证「之前」和「之后」用同一把尺子——提交 `dc7c1c6` 的验收修复（measured-ratio 'after'）。

---

## 5. 会话运行时：`context/session.py`

`SessionRuntime` 是「**跨回合存活、随会话销毁**」的状态容器（切换模式不影响它）：

```python
self.session_id          # ch09 改为 YYYYMMDD-HHMMSS-xxxx（ch08 原版是 Unix 时间戳-随机串）
self.estimator           # TokenEstimator
self.auto_failures / auto_disabled     # 熔断器
self._recent: dict[Path, int]          # 最近操作的文件 → 时钟
```

后续章节不断往里加东西：`turns_completed`（ch09）、`active_skills`（ch11）、`hooks`（ch12）、`notifications`（ch13）。**判断一个状态放 Agent 还是放 SessionRuntime 的标准：`/clear` 或 `/resume` 时要不要清空**——要清空的放 Runtime（因为这两个操作都是换一个新的 Runtime）。

`session_dir` 只是路径，**第一次写入时才创建**（F1-2：从未落盘就不创建目录）。

### 熔断器（`session.py:83-101`）

```python
def should_auto_compact(self, estimate, window):
    return not self.auto_disabled and estimate >= window - 33000
def record_auto_failure(self):     # 连续 3 次自动压缩失败 → 禁用自动压缩
def record_success(self, manual):  # 成功清零；手动 /compact 成功还会重新启用
```

为什么要熔断：如果摘要请求本身一直失败（比如服务端故障），每次请求前都会先尝试压缩 → 每次都失败 → 每次请求都多花一次失败的 API 调用。熔断后用户仍可手动 `/compact`。

### 最近文件（`touch_file` / `recent_files`）

用递增的 `_tick` 记录最后操作时间。`Agent._after_tools()`（`loop.py:827`）在 read/write/edit **成功**后 touch。

---

## 6. 第 1 层：卸载（`context/offload.py`）

### 6.1 选择哪些结果卸载

```python
chosen = {i for i, s in enumerate(sizes) if s > 50_000}            # 单个超限的必卸
total = 卸载后的总大小（被卸载的按 _REPLACEMENT_BUDGET 计）
for i in 按大小降序:                                                 # 合计还超 200KB
    if total <= 200_000: break
    chosen.add(i); total -= sizes[i] - _REPLACEMENT_BUDGET          # 从最大的开始卸
```

贪心：先处理单个超限的，再从大到小卸直到合计达标。

### 6.2 替换内容

```
<前 20 行，最多 2048 字节，不切断 UTF-8 字符>
…
[结果过大（183042 字节），完整内容已保存到 .../tool-results/call_abc，可用 read_file 分段读取]
```

**告诉模型完整内容在哪、怎么读**——信息没有丢，只是移出了上下文。写盘失败则改为「完整结果未能保存，以上仅为截断预览」。

### 6.3 「冻结」预览（模块 docstring）

> The replacement message is created once, before the results enter the history, and is never rewritten, so every later request sends the same bytes.

卸载发生在**提交历史之前**（`loop.py:647`），之后永不修改。如果每次请求时再动态截断，ch05 精心维护的前缀缓存就会失效。

### 6.4 在 Loop 里的位置

```python
outcome = await asyncio.to_thread(offload_results, _tool_messages(...), rt.tool_results_dir)
commit(pending + outcome.messages)
```

取消路径里用的是**同步**调用（`loop.py:670` 注释 `sync: no awaits here`）——ch04 讲过，取消清理块里不能有 await。

---

## 7. 第 2 层：摘要压缩（`context/compact.py`）

### 7.1 合法切分点：`group_messages()`

```
[user] [assistant+tool_calls, tool, tool] [assistant] [user] [assistant+tool_calls, tool] ...
  g0              g1                          g2        g3            g4
```

带 tool_calls 的 assistant 和它后面的 tool 结果是**一组**，组是唯一合法的切点——否则会切出「tool 结果没有对应 assistant」的非法历史。

### 7.2 `split_history()` —— 保留多长的尾巴

从最后一组往前累加，直到尾巴 **≥10000 token 且 ≥5 条消息**。然后三种情况不压缩（返回 `None`）：

1. 全部都在尾巴里（`cut == 0`）；
2. 旧部分**全是上一次压缩留下的摘要**——再总结一次毫无收益，而且窗口很小时会每次请求都重复压缩（提交 `832e4e1`：no re-summarizing a fresh summary）；
3. 旧部分 < 2000 token——摘要不会更小。

### 7.3 `summarize()` —— 请求摘要

- 把旧历史渲染成纯文本 transcript（`[用户]` `[助手]` `[助手调用工具 x] {...}` `[工具结果]`），**不带 reasoning**；
- 系统提示 `SUMMARY_SYSTEM`：你是压缩助手，不要调用工具；
- 用户消息 = transcript + `SUMMARY_INSTRUCTION`：先 `<analysis>` 梳理，再 `<summary>` 输出 9 个小节（用户意图、技术概念、文件与代码、错误与修复、解决过程、用户的全部消息、待办、当前工作、下一步）；
- **不传工具定义**，`thinking=False`。

`<analysis>` 是「先想后写」的草稿区，`parse_summary()` 只取 `<summary>` 部分（容忍缺少闭合标签）。

**摘要请求本身也可能太长**（F5-5）：捕获 `ContextTooLongError`，前 3 次每次丢最旧的 1 组，之后每次丢 20%，直到成功或丢光。

注释 `Collected here rather than with agent.collector: mycoder.agent imports this module.`——避免循环导入，自己收集流。

### 7.4 `assemble()` —— 新历史长什么样

```
[user]      （之前的对话已被压缩成以下摘要。请基于摘要继续工作，不要向用户复述摘要。）
            <summary>…9 节…</summary>
            ## 最近操作的文件（当前内容）
            ### src/foo.py
            ```…```
            ## 当前可用工具
            read_file, write_file, …
[assistant] 好的，我已了解之前的进展，会基于摘要继续。      ← 仅当尾巴以 user 开头时插入
[尾巴原文 …]
```

插入 ACK 是为了**不出现连续两条 user 消息**（有些服务端拒绝）。

### 7.5 恢复信息：`context/recovery.py`

摘要会丢失细节，所以附上「最近操作的 5 个文件的**当前**内容」和「可用工具列表」：

- 每个文件最多 ~5000 token，总预算 `files_budget(window) = min(25000, (window-33000)//2)`——**小窗口时恢复内容不能把历史又推回阈值之上**（提交 `832e4e1`）；
- 已经在尾巴原文里出现过的文件不重复附加（`Agent._paths_in(tail)`，提交 `dc7c1c6`：no duplicate recovery files）；
- 读当前磁盘内容而不是历史里的旧版本——文件可能已经被改过。

---

## 8. 接入 Agent Loop

### 8.1 自动压缩（每次迭代开头，`loop.py:597-599`）

```python
tools = self._tools(mode)
if self.runtime.should_auto_compact(self._estimate(tools, pending), self.window):
    await self._compact(Trigger.AUTO, emit, tools, pending)      # 失败就继续发请求
```

估算包含 `pending`——本回合还没提交的消息也要算进去。

### 8.2 紧急压缩（`_request()`，`loop.py:725`）

```python
retried = False
while True:
    try: reply = await collect(stream_chat(...))
    except ContextTooLongError:
        if retried or not await self._compact(Trigger.EMERGENCY, ...): raise
        retried = True; continue
```

**最多重试一次**。估算总有误差，紧急路径是对估算失误的兜底。

`ContextTooLongError` 的识别（`providers/errors.py:64`）：状态码 400/413 且消息匹配 `maximum context length|context_length_exceeded|reduce the length|...`。必须在「400 且含 model → NotFoundError」**之前**判断，因为 OpenAI 的消息是「This **model**'s maximum context length…」。

### 8.3 `_compact()`（`loop.py:751`）——原子替换

```python
split = split_history(history)       # None → Skipped/Failed
summary = await summarize(...)       # 失败 → CompactFailed，熔断计数
recovery = await to_thread(build_recovery, ...)
self.conversation.replace(assemble(summary, recovery, tail))    # ← 唯一修改历史的地方，在最后
rt.estimator.reset(); rt.record_success(...)
emit(CompactFinished(trigger, before, after))
```

docstring：「The history is replaced in one step at the very end, so a failure or a cancel leaves it untouched (N2)」。压缩期间按 Esc、摘要请求失败，历史都完好无损。

### 8.4 `/compact`

`Agent.start_compact()` 返回一个 `Turn`，和普通回合用同一套 UI 渲染（`app.run_compact()` → `_launch(COMPACT_COMMAND, lambda: agent.start_compact(mode))`）。

---

## 9. UI 提示（`tui/widgets.py:283-314`）

| 事件 | 显示 |
| --- | --- |
| `CompactStarted(AUTO/MANUAL)` | 正在压缩上下文... |
| `CompactStarted(EMERGENCY)` | 上下文撞墙，自动压缩中... |
| `CompactFinished` | 已压缩，token 从 98.2k 降至 21.4k |
| `CompactFailed` | 压缩失败：原因（熔断时追加「本会话停用自动压缩，可手动 /compact」） |
| `CompactSkipped` | 上下文较短，无需压缩 |

---

## 10. 思考题

1. 为什么卸载要在提交历史之前做，而不是在发请求时动态截断？
2. `split_history` 为什么必须按「组」切而不是按消息切？
3. 估算器为什么不直接用 `字符数 / 3.5`？锚点的作用是什么？
4. 压缩成功后为什么要 `estimator.reset()`？
5. 一个 50k 窗口的模型，`files_budget` 是多少？为什么要限制？
6. 用户在压缩进行到一半时按 Esc，历史会处于什么状态？
