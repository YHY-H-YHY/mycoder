# ch08 上下文管理 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `src/mycoder/context/__init__.py` | 包导出 |
| 新建 | `src/mycoder/context/limits.py` | 常量 |
| 新建 | `src/mycoder/context/tokens.py` | 估算 |
| 新建 | `src/mycoder/context/session.py` | 会话 id、SessionRuntime |
| 新建 | `src/mycoder/context/offload.py` | 第一层落盘 |
| 新建 | `src/mycoder/context/compact.py` | 第二层压缩 |
| 新建 | `src/mycoder/context/recovery.py` | 恢复信息 |
| 新建 | `src/mycoder/tui/commands.py` | 命令表 |
| 修改 | `src/mycoder/providers/errors.py` | ContextTooLongError |
| 修改 | `src/mycoder/config.py` | context_window |
| 修改 | `src/mycoder/conversation.py` | replace() |
| 修改 | `src/mycoder/agent/events.py`、`agent/__init__.py` | 压缩事件 |
| 修改 | `src/mycoder/agent/loop.py` | 接入 |
| 修改 | `src/mycoder/tui/app.py`、`tui/widgets.py` | 命令分发、提示 |
| 修改 | `.gitignore`、`README.md`、`pyproject.toml`、`src/mycoder/__init__.py` | 收尾 |
| 新建 | `tests/test_context_*.py`、`tests/test_loop_context.py`、`tests/test_tui_commands.py` | 测试 |
| 修改 | `tests/test_config.py`、`tests/test_errors.py`、`tests/test_openai_compat.py` | 测试 |

通用验证命令（Windows，在项目根执行）：

```
.venv\Scripts\python.exe -m pytest -q <文件>
.venv\Scripts\ruff.exe check src tests
```

## 第一组：基础（错误、配置、常量、估算、会话）

### T1: ContextTooLongError
**文件：** `providers/errors.py`，`tests/test_errors.py`，`tests/test_openai_compat.py`
**依赖：** 无
**步骤：**
1. 新增 `ContextTooLongError(BadRequestError)`：title「上下文过长」，hint「可以输入 /compact 压缩上下文后重试」。
2. 加 `_CONTEXT_PATTERN` 正则；在 `map_http_error` 里，`"model" in message` 判断之前：状态码为 400 或 413 且正则匹配 → 返回 `ContextTooLongError`。
3. `BadRequestError.hint` 里的 `/clear` 改为 `/compact`。
4. 测试：OpenAI 报文（`This model's maximum context length is 128000 tokens…`，code `context_length_exceeded`）、DeepSeek 报文（`…Please reduce the length of the messages or completion.`）、413 都被识别；普通 400 仍是 BadRequestError；含 model 的普通 400 仍是 NotFoundError；api_key 仍被脱敏。`test_openai_compat` 第 259 行那条用例改为期望 ContextTooLongError。

**验证：** `pytest -q tests/test_errors.py tests/test_openai_compat.py` 通过

### T2: limits 与 context_window 配置
**文件：** `context/__init__.py`，`context/limits.py`，`config.py`，`tests/test_config.py`
**依赖：** 无
**步骤：**
1. 按 plan 写 `limits.py`；`context/__init__.py` 先留空，只写文档字符串。
2. `ProviderConfig` 增加 `context_window: int | None = None`、属性 `window`，`__repr__` 带上它。
3. `load_config` 校验 `context_window`：缺省或 null 时为 None；否则必须是 int、不能是 bool、要 ≥ 40000。
4. 测试：64000 有效；缺省时 deepseek/openai 的 window 都是 128000；`0`、`-1`、`39999`、`"abc"`、`true`、`1.5` 都报错，且错误信息含供应商名与 `context_window`。

**验证：** `pytest -q tests/test_config.py` 通过

### T3: tokens
**文件：** `context/tokens.py`，`tests/test_context_tokens.py`
**依赖：** T2
**步骤：**
1. 实现 `tokens_of`、`message_chars`、`request_chars`（工具规格用 `json.dumps(ensure_ascii=False)` 计字符）。
2. 实现 `TokenEstimator`：`anchor`、`reset`、`estimate`、`has_anchor`。
3. 测试：无锚点 = ceil(chars/3.5)；有锚点 = anchor + ceil(增量/3.5)；字符数少于锚点时等于锚点；reset 后回到纯字符；`message_chars` 计入 reasoning 和 tool_calls。

**验证：** `pytest -q tests/test_context_tokens.py` 通过

### T4: session
**文件：** `context/session.py`，`tests/test_context_session.py`
**依赖：** T3
**步骤：**
1. 实现 `new_session_id`、`SessionRuntime`（字段与方法按 plan）。
2. `should_auto_compact`：未熔断且 `estimate >= window - COMPACT_RESERVE_TOKENS`。
3. `record_auto_failure`：计数 +1；达到 3 且之前未熔断 → 置熔断，返回 True。`record_success(manual)`：计数清零；manual 时解除熔断。
4. `touch_file` / `recent_files`：用递增序号记录先后，重复 touch 移到最新，取最新的若干个。
5. 测试：id 格式 `^\d+-[0-9a-f]{8}$`，两次生成不同；`session_dir` 只算路径、不创建目录；熔断与恢复；最近文件的顺序与去重。

**验证：** `pytest -q tests/test_context_session.py` 通过

**提交：** 第一组完成后提交 `ch08: context limits, token estimate, session runtime, context_window, ContextTooLongError`

## 第二组：第一层落盘

### T5: offload
**文件：** `context/offload.py`，`tests/test_context_offload.py`
**依赖：** T2
**步骤：**
1. `make_preview`：取前 20 行，再按 UTF-8 截到 ≤ 2048 字节（`encode` 后切片，`decode(errors="ignore")`）。
2. `offload_results(messages, results_dir)`：
   - 先对每条超过 50000 字节的 tool 消息落盘；
   - 然后若合计仍超过 200000，按剩余消息大小从大到小继续落盘，直到 ≤ 200000；
   - 写盘时 `mkdir(parents=True, exist_ok=True)`；`OSError` 时退回截断说明；
   - 返回新列表（未改动的消息原样保留）。
3. 文件名做安全化：工具调用 id 里不在 `[A-Za-z0-9_-]` 内的字符替换为 `_`，结果为空时用 `result-<序号>`。
4. 测试：
   - 60000 字节结果落盘，内容完整，预览 ≤ 20 行且预览部分 ≤ 2048 字节，含路径和字节数；
   - 49999 字节不落盘；
   - 5 × 45000 字节（合计 225000）落盘 1 条后合计 ≤ 200000；
   - 多字节中文不被截坏；
   - 目录不可写（用一个普通文件占住目录的位置）时退回截断、不抛异常；
   - 非 tool 消息不受影响；
   - 没有发生落盘时不创建目录。

**验证：** `pytest -q tests/test_context_offload.py` 通过

## 第三组：第二层压缩与恢复

### T6: recovery
**文件：** `context/recovery.py`，`tests/test_context_recovery.py`
**依赖：** T3
**步骤：**
1. `BOUNDARY_NOTICE` 常量。
2. `build_recovery(files, tool_names, root)`：
   - 逐个文件读取（utf-8，读不了或含 NUL 字节的跳过）；
   - 超过 `RECENT_FILE_MAX_TOKENS * CHARS_PER_TOKEN` 字符的截断，并追加 `(content truncated)`；
   - 路径能相对 root 时显示相对路径；
   - 最后加工具清单。
3. 测试：截断标记；不存在的文件被跳过；工具名都出现；没有文件时只有工具清单。

**验证：** `pytest -q tests/test_context_recovery.py` 通过

### T7: compact 纯函数
**文件：** `context/compact.py`，`tests/test_context_compact.py`
**依赖：** T3
**步骤：**
1. `Trigger`、`CompactError`、`SUMMARY_SYSTEM`、`SUMMARY_INSTRUCTION`（要求 `<analysis>` + `<summary>`，列出 9 节标题）、`ACK_TEXT`。
2. `group_messages`、`split_history`（尾部同时满足 ≥ 10000 token 与 ≥ 5 条；old 为空返回 None）。
3. `render_transcript`：`[用户]`、`[助手]`、`[助手调用工具 name] args`、`[工具结果] content`；思考内容不渲染。
4. `parse_summary`：
   - 有 `<summary>` 时取其内容；
   - 否则去掉 `<analysis>…</analysis>` 后取剩余部分；
   - 结果为空 → CompactError。
5. `assemble(summary, recovery, tail)`。
6. 测试：
   - 分组不拆开工具对；
   - 切分边界永远是组的起点，tail 第一条不是 tool；
   - 历史短时返回 None；
   - parse 的三种情况；
   - assemble 在 tail 以 user 开头时插入确认，以 assistant 开头时不插。

**验证：** `pytest -q tests/test_context_compact.py` 通过

### T8: summarize（含 PTL 重试）
**文件：** `context/compact.py`，`tests/test_context_compact.py`
**依赖：** T1、T7
**步骤：**
1. `async def summarize(provider, old)`：
   - 循环：渲染当前各组 → `collect(provider.stream_chat(SystemPrompt(SUMMARY_SYSTEM), [user], thinking=False, tools=()), 空 emit)`；
   - `ContextTooLongError` 时：前 3 次各丢 1 组，之后每次丢 `ceil(len*0.2)` 组；组丢空 → `CompactError("摘要请求超出上下文，已无可丢弃的历史")`；
   - 其它 `ProviderError` → `CompactError(f"{e.title}：{e.detail}")`。
2. 返回 `(parse_summary(reply.text), reply.usage)`。
3. 测试（用 FakeProvider + `script_fn`）：
   - 正常一次成功，请求不带工具，且 messages 只有一条 user；
   - 连续 PTL 时每次请求的组数依次为 n、n-1、n-2、n-3，之后按 20% 丢；
   - 全部失败 → CompactError；
   - 401 → CompactError 文本含「认证失败」且不含 key。

**验证：** `pytest -q tests/test_context_compact.py` 通过

**提交：** 第二、三组完成后提交 `ch08: tool result offload, summary compaction, recovery`

## 第四组：Agent 接入

### T9: 事件、Conversation.replace
**文件：** `agent/events.py`，`agent/__init__.py`，`conversation.py`
**依赖：** T7
**步骤：**
1. 四个事件（`trigger` 用 `context.compact.Trigger`），加入 `AgentEvent` 联合类型并导出。
2. `Conversation.replace(messages)`：整体替换 `history` 列表。

**验证：** `pytest -q` 全部通过（只新增了定义）

### T10: 落盘与最近文件接入
**文件：** `agent/loop.py`，`tests/test_loop_context.py`
**依赖：** T4、T5、T9
**步骤：**
1. `Agent.__init__` 增加 `runtime: SessionRuntime | None = None`。
2. 工具执行后：`await asyncio.to_thread(offload_results, msgs, runtime.tool_results_dir)`，然后 `running = None`，再 commit；有落盘时打日志（只记条数和字节数）。
3. 取消分支里同步调用 offload。
4. 对执行成功的 read_file / write_file / edit_file 调 `touch_file`。
5. 测试：
   - FakeTool 返回 60000 字节 → 历史里是预览、文件存在，ToolFinished 事件里仍是原始结果；
   - 下一次请求里该消息逐字节等于预览；
   - read_file 成功后 `recent_files` 含该文件。

**验证：** `pytest -q tests/test_loop_context.py tests/test_loop.py` 通过

### T11: 自动压缩、锚点、熔断
**文件：** `agent/loop.py`，`tests/test_loop_context.py`
**依赖：** T6、T8、T10
**步骤：**
1. 实现 `_estimate(tools, pending)` 与 `_compact(trigger, emit, tools, pending)`（按 plan）。
2. 每次请求前做阈值检查；收到 usage 后更新锚点（摘要请求的 usage 只发 UsageReport，不作锚点）。
3. 测试（小窗口 40000 + 足够长的伪历史，或用 UsageEvent 制造高锚点）：
   - 达到阈值 → 先有一次无工具的摘要请求，再发正常请求；新历史首条是摘要；
   - 事件顺序为 CompactStarted → UsageReport → CompactFinished(before > after)；
   - 压缩后估算器无锚点；
   - 摘要请求连续失败 3 轮 → 第 3 次 CompactFailed(disabled=True)，第 4 轮不再尝试；
   - 历史太短时静默跳过，不计失败；
   - 摘要过程中取消 → 历史与之前完全相同，TurnEnded(CANCELLED)。

**验证：** `pytest -q tests/test_loop_context.py` 通过

### T12: 撞墙兜底与 start_compact
**文件：** `agent/loop.py`，`tests/test_loop_context.py`
**依赖：** T11
**步骤：**
1. 请求时捕获 ContextTooLongError：未重试过 → `_compact(EMERGENCY)`，成功则重试，否则抛出原错误。
2. `start_compact(mode)`：后台任务跑 `_compact(MANUAL)`，然后 `TurnEnded`；手动成功解除熔断。
3. 测试：
   - 第一次请求 PTL、摘要成功、重试成功 → COMPLETED，且出现 CompactStarted(EMERGENCY)；
   - 重试仍 PTL → TurnFailed(ContextTooLongError) + ERROR；
   - 历史太短时撞墙 → CompactFailed + TurnFailed；
   - `start_compact` 成功会解除熔断；
   - 历史太短时 `start_compact` → CompactSkipped；
   - 计划模式下恢复信息里只有只读工具。

**验证：** `pytest -q tests/test_loop_context.py tests/test_loop.py tests/test_loop_permission.py` 通过

**提交：** 第四组完成后提交 `ch08: agent loop auto/emergency compaction, offload, start_compact`

## 第五组：TUI

### T13: 命令表
**文件：** `tui/commands.py`，`tui/app.py`，`tests/test_tui_commands.py`
**依赖：** T12
**步骤：**
1. `Command`、`ParsedCommand`、`parse_command`、`help_text`、`BUILTIN_COMMANDS`（compact、do、exit、plan，按名称排序）。
2. app 里把 `/exit`、`/plan`、`/do` 的分支改成命令表的 `run` 回调（行为不变）；处理未知命令和「不接受参数」；忙碌检查放在最前面。
3. `_start_compact()`：挂 `UserMessage("/compact")` 和 AssistantMessage，`self.turn = agent.start_compact(mode)`，复用 `_consume`。
4. 测试：
   - `parse_command` 的各种输入（`/plan x`、`/home/a.py 是什么` → None、`/Foo`、`/` → None）；
   - `/foo` 显示未知命令和全部命令且不发请求；
   - `/do x` 提示不接受参数；
   - 原有的 `/exit`、`/plan`、`/do` 测试通过。

**验证：** `pytest -q tests/test_tui_commands.py tests/test_tui.py` 通过

### T14: 压缩提示渲染
**文件：** `tui/widgets.py`，`tests/test_tui_commands.py`
**依赖：** T13
**步骤：**
1. `ContextNotice(Static)`，四种文本常量：`COMPACTING`、`COMPACTING_EMERGENCY`、`COMPACTED`、`COMPACT_FAILED`、`AUTO_DISABLED`、`NOTHING_TO_COMPACT`。
2. `AssistantMessage.apply` 增加压缩事件分支，挂在计时行之前。
3. `READY_TEXT` 加上「/compact 压缩」。
4. 测试（Pilot + FakeProvider）：
   - `/compact` → 出现「正在压缩上下文...」与「已压缩，token 从 X 降至 Y」，状态栏 token 累加；
   - 历史短时显示「上下文较短，无需压缩」；
   - 摘要请求 HANG 时按 Esc → 显示已取消，历史不变，之后能继续对话。

**验证：** `pytest -q tests/test_tui_commands.py tests/test_widgets.py` 通过

**提交：** 第五组完成后提交 `ch08: /compact, command registry, compaction notices`

## 第六组：收尾

### T15: 接线、gitignore、文档、版本
**文件：** `tui/app.py`，`.gitignore`，`README.md`，`pyproject.toml`，`src/mycoder/__init__.py`
**依赖：** T14
**步骤：**
1. `_activate` 创建 `SessionRuntime(self.cwd)` 并传给 Agent，日志记录会话 id。
2. `.gitignore` 加 `.mycoder/sessions/`。
3. README 加「上下文管理」一节：两层压缩、`/compact`、`context_window`、会话目录。
4. 版本号改为 0.8.0；若有测试断言版本号，一并更新。
5. 重新安装：`uv pip install --python .venv\Scripts\python.exe -e ".[dev]"`。

**验证：** `pytest -q -p nonet` 全部通过；`ruff check src tests scripts` 无告警；`mycoder --version` 输出 0.8.0

**提交：** `ch08: wire session runtime, docs, 0.8.0`

## 执行顺序

```
T1 ─┐
T2 ─┼─► T3 ─► T4 ───────────────┐
    └─► T5 ─────────────────────┤
        T3 ─► T6 ───────────────┤
        T3 ─► T7 ─► T8(需T1) ─► T9 ─► T10 ─► T11 ─► T12 ─► T13 ─► T14 ─► T15
```
