# ch13 源码讲解：SubAgent 子 Agent

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交：`aefd3f7`（单个提交）。ch14 在这里加了 Worktree 隔离，ch15 加了 `team_name` 分支，下文会标出。

---

## 1. 本章做了什么

主 Agent 多了一个 **`Agent` 工具**，调用它就启动一个子 Agent，跑完后**只把最终报告**作为工具结果返回：

```
主 Agent ──Agent(subagent_type="Explore", prompt="找出所有调用 X 的地方")──┐
                                                                         ▼
                                     子 Agent：空白对话 + 角色 system prompt + 过滤后的工具
                                     read/grep/glob … 30 轮 …
                                     ◄── 最终回复（一段报告）
主 Agent 的上下文里只多了：一次工具调用 + 一段报告
```

两条路径：

| | 定义好的角色（`subagent_type="Explore"`） | Fork（不传 `subagent_type`） |
| --- | --- | --- |
| 对话 | 空白，只有 prompt | **继承父 Agent 的完整对话** |
| system prompt | 角色自己的 Markdown 正文 | 与父 Agent **完全相同** |
| 工具列表 | 按层过滤 | 与父 Agent **完全相同**（执行时再拦截） |
| 前台/后台 | 默认前台，可后台 | 始终后台 |
| 目的 | 隔离上下文 | 继承背景 + 命中前缀缓存 |

再加上**后台任务**体系：`TaskManager` + `<task-notification>` + `TaskList / TaskGet / TaskStop / SendMessage` 四个工具。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `agent/agent_tool.py` | `AgentTool`：参数解析、选路径、建子 Agent、前台等待 / 转后台 |
| `agent/subagent.py` | `MaxTurnsReached`、`SubAgentFailed`、`child_registry()` |
| `agent/loop.py` | `build_child()`、`run_to_completion()`、`tool_guard`、`dont_ask`、审批前缀 |
| `subagent/definition.py` | `Definition`、`Source` 优先级、`fork_definition()` |
| `subagent/parser.py` | Markdown + YAML frontmatter → `Definition` |
| `subagent/catalog.py` | 内置 / 用户 / 项目三层目录 |
| `subagent/fork.py` | `FORK_BOILERPLATE`、`build_forked_messages()`、嵌套检测 |
| `subagent/builtin/*.md` | 内置角色 general-purpose、Explore、Plan |
| `tools/filter.py` | 分层工具过滤 |
| `task/manager.py` | `EventSink`、`BackgroundTask`、`TaskManager` |
| `task/notify.py` | `<task-notification>` 文本 |
| `task/tools.py` | TaskList / TaskGet / TaskStop / SendMessage |
| `task/names.py` | name ↔ id 注册表（ch15 抽出来与队员共享） |
| `tui/app.py` | 注册工具、任务完成通知、后台审批框、Esc 转后台 |

---

## 3. 角色定义：`subagent/`

### 3.1 文件格式

角色就是一个 Markdown 文件，frontmatter 写配置，正文就是 system prompt。以内置 `Plan` 为例：

```markdown
---
name: Plan
description: 规划 Agent，分析需求、调研代码并给出分步实现计划，但不直接执行
disallowedTools: [write_file, edit_file]
maxTurns: 15
permissionMode: plan
---
你是一个软件架构师和规划专家……
```

`Definition`（`subagent/definition.py:29`）的字段：`tools`（白名单，`None` = 不收窄）、`disallowed_tools`、`model`（`inherit` / 供应商名 / 模型名）、`max_turns`、`permission_mode`、`dont_ask`、`background`、`isolation`（ch14）。

### 3.2 解析的宽严（`parser.py`）

和 ch11 Skill 共用 `split_frontmatter`。策略：

- **致命错误抛 `DefinitionError`、跳过整个文件**：没有 `name`、name 不合法（字母开头，最长 32）、没有 `description`、tools 格式不对、不是 UTF-8、超过 256KB；
- **可选字段写错只警告、回退默认值**：`model`、`maxTurns`、`permissionMode`、`background`、`isolation`。

`permissionMode: dontAsk` 不是真正的权限模式，被单独解析为 `dont_ask=True`（见 §6.3）。

### 3.3 三层目录（`catalog.py`）

```python
def ordered(self):   # 低优先级在前，后面的覆盖前面的
    return [(PLUGIN, None), (BUILTIN, 内置目录), (USER, ~/.mycoder/agents), (PROJECT, .mycoder/agents)]
```

- 名字**不区分大小写**（`key = name.lower()`）；
- 同一层重名：保留先读到的（文件名排序），警告；跨层同名：高层覆盖，记日志；
- **内置文件损坏直接抛 RuntimeError**——那是发布包的 bug，不能静默；
- `describe()` 生成「- 名字：描述」列表，拼进 Agent 工具的 description，模型就知道有哪些角色可选。

---

## 4. Agent 工具：`agent/agent_tool.py`

### 4.1 `run()` 主流程（`agent_tool.py:160`）

```python
parent = ctx.agent                                  # ToolContext 新增 agent 字段
# 1. 禁止嵌套
if parent.is_fork or is_fork_context(parent.fork_prefix()): return error(FORK_NESTED)
if parent.is_subagent: return error(SUB_NESTED)
# 2. 选定义
definition = catalog.resolve(kind) if kind else catalog.fork_definition()
# 3. 模式：父在 Plan → 子强制 Plan；否则角色的 permissionMode，再否则继承父
mode = Mode.PLAN if parent_mode is Mode.PLAN else (definition.permission_mode or parent_mode)
# 4. 前台还是后台
background = (definition.is_fork or definition.background or run_in_background) and 后台已启用
# 5. 建子 Agent（两条路径，见下）
# 6. 后台 → manager.launch 立即返回 task_id；前台 → _foreground 等待
```

**嵌套为什么禁止？** 子 Agent 再派子 Agent，上下文和花费会指数膨胀，也很难让用户看清谁在干什么。三道保险：

1. 工具过滤：子 Agent 的工具列表里根本没有 `Agent`（§5）；
2. 这里的 `is_subagent` / `is_fork` 检查；
3. 兜底：检查历史里有没有 `<fork_boilerplate>` 标签（`is_fork_context`）——Fork 子 Agent 的工具列表和父相同、**能看到** Agent 工具，必须靠这里拦。

### 4.2 定义角色的子 Agent

```python
allowed = apply_agent_tool_filter(all_names, background=..., custom=definition.is_custom,
                                  allowed=definition.tools, disallowed=definition.disallowed_tools)
system = SystemPrompt(self._stable(definition, parent), env)   # 角色正文 + Skill 目录；环境段沿用父
child = parent.build_child(registry=child_registry(parent.registry, allowed), system=system, ...)
```

`child_registry()`（`subagent.py:28`）按父的注册顺序挑出允许的工具，但**跳过 `load_skill`**：它绑定着父 Agent 的 runtime，子 Agent 在构造时会注册自己的那份。

### 4.3 Fork 子 Agent

```python
allowed = apply_agent_tool_filter(all_names, background=True)
child = parent.build_child(
    registry=child_registry(parent.registry, all_names),     # 工具列表：和父一模一样
    system=parent._system(),                                 # system prompt：和父一模一样
    history=build_forked_messages(parent.fork_prefix()),     # 对话：父的完整对话
    is_fork=True, tool_guard=frozenset(allowed))             # 真正能用的工具在执行时拦
task_text = FORK_BOILERPLATE + prompt
```

**为什么工具列表要完全相同，再用 `tool_guard` 在执行时拦？** 回忆 ch05：前缀缓存要求 system + tools + 历史消息**逐字节相同**。如果 Fork 子 Agent 去掉了几个工具，tools 变了，整段前缀缓存全部失效——父对话可能已经有几万 token。所以「给模型看的」和「允许执行的」分开：看到的和父一样，执行时 `tool_guard` 把不允许的调用变成错误结果（`loop.py:851`）。

**`fork_prefix()` 和 `_inflight`**（`loop.py:221`、`loop.py:638`）：Fork 是在父 Agent **执行工具的过程中**发起的，此时本轮的 assistant 消息（含这次 Agent 调用）还没提交到历史。`_inflight` 保存了这些未提交消息，`fork_prefix()` = 历史 + 未提交消息。

**`build_forked_messages()`**（`subagent/fork.py`）：最后一条 assistant 消息里的工具调用（包括这次 Agent 调用本身、以及同批并行的其他调用）还没有结果——直接发会违反协议（每个 tool_call 必须有对应的 tool 消息）。所以给每个未回答的调用补一个占位结果「Fork 子 Agent 启动时此调用尚未完成，结果不可见」。

**`FORK_BOILERPLATE`**：放在任务前，告诉子 Agent「你是 Fork 出来的工作进程，不能再 Fork、不要提问、只干分配的活、报告以 Scope: 开头、500 字以内」。标签 `<fork_boilerplate>` 同时是嵌套检测的依据。

### 4.4 前台等待与自动转后台（`_foreground`，`agent_tool.py:260`）

```python
handle = asyncio.create_task(child.run_to_completion(task_text, mode, sink))
fg = Foreground(child.label); parent.foreground.add(fg)       # 让 App 能找到它
while not handle.done():
    await asyncio.wait({handle, detached}, timeout=TICK)       # 每 0.25 秒醒一次
    if sink.pending_approvals == 0: active += now - last       # 等用户审批的时间不计
    if fg.detach.is_set(): status = "moved_to_background"; break     # 用户按了 Esc
    if active >= 120: status = "timed_out_to_background"; break      # 超时
if status:
    task = self.manager.adopt(child, handle, sink, ...)        # 同一个 asyncio.Task 交给后台
    return ToolResult(json{"task_id", "status", "message"})
return self._result(child, handle, sink)
```

要点：

- **转后台不是重启**：`adopt()` 接管正在运行的同一个 `handle`，工具计数、对话进度全部保留；
- **审批时间不计时**：子 Agent 在等用户点「允许」时计时暂停，不然用户慢一点就被「超时」转后台了；
- **主回合被取消** → 子 Agent 也取消（`except CancelledError: handle.cancel()`）；
- `_result()` 把各种结束方式翻译成工具结果：达到最大轮次 → 返回已有内容 + 「结果可能不完整」；`SubAgentFailed` → 错误；其他异常 → 「内部错误」，**子 Agent 的 bug 不会冲垮主循环**。

### 4.5 Esc 的新含义（`tui/app.py:514`）

```python
def action_cancel_turn(self):
    if self.move_foreground_to_background(): return     # 有前台子 Agent：转后台
    if self.turn is not None: self.turn.cancel()        # 否则才是取消回合
```

子 Agent 跑得久，用户想继续和主 Agent 说话——按 Esc 把它们放到后台，而不是杀掉。

---

## 5. 分层工具过滤：`tools/filter.py`

```python
def apply_agent_tool_filter(all_names, *, background, custom, allowed, disallowed, teammate):
    out = all - ALL_AGENT_DISALLOWED_TOOLS        # Agent、Task*、SendMessage、Team*：任何子 Agent 都没有
    if custom:     out -= CUSTOM_AGENT_DISALLOWED_TOOLS   # 用户/项目角色额外禁用（目前为空，扩展点）
    if background: out = [n for n in out if 基础工具 or mcp__*]   # 后台只给基础工具
    out -= disallowed                              # 角色黑名单
    if allowed is not None: out &= allowed         # 角色白名单
    if teammate:   out |= TEAMMATE_TOOLS           # ch15：队员总能用任务板和 SendMessage
    return out（保持注册顺序）
```

**为什么后台子 Agent 只给基础工具？** 后台运行时用户的注意力不在它身上，工具越少越可控。`ASYNC_AGENT_ALLOWED_TOOLS` 是 read/write/edit/glob/grep/bash/load_skill，再加全部 MCP 工具。

**为什么任务工具对子 Agent 全禁？** `TaskStop`、`SendMessage` 操控的是**主 Agent 的**后台任务表，子 Agent 不该能停掉兄弟任务。

---

## 6. 循环侧的改动：`agent/loop.py`

### 6.1 `build_child()`（`loop.py:225`）

```python
runtime = SessionRuntime(root, f"{session_id}/{kind}-{random}")   # 自己的 runtime
runtime.hooks = self.runtime.hooks.child()                         # 共享 only_once 记录
return Agent(provider or self.provider, registry, ctx, system=system,
             permissions=permissions or self.permissions,          # 共享权限引擎
             conversation=Conversation(history), runtime=runtime,
             memory=None,                                          # 子 Agent 不写记忆
             catalog=..., hooks=self.hooks, label=label, ...)
```

**共享**：供应商（HTTP 连接池）、权限引擎（子 Agent 里点「本会话允许」对父也生效）、Hook 引擎、Skill 目录。
**独立**：对话、runtime（压缩状态、Hook prompt 队列、通知队列）、记忆（关掉）。

`label` 非空就是子 Agent（`is_subagent`）。ch11 的 fork Skill（`_run_fork`）也改用 `build_child`——同一套子 Agent 基础设施。

### 6.2 `run_to_completion()`（`loop.py:263`）

把 ch04 那个「事件流」式的 `_run` 包成「给任务、要结果」的函数：

```python
await self._run(task, mode, sink, fire_stop=False)   # 子 Agent 不触发 Stop hook
reason = ended[-1].reason
COMPLETED      → return 最后一条 assistant 回复
CANCELLED      → raise CancelledError
MAX_ITERATIONS → raise MaxTurnsReached(turns, 已有文本)
UNKNOWN_TOOLS  → raise SubAgentFailed
其他           → raise SubAgentFailed(最后的错误)
```

**没有 `emit` 时所有审批自动拒绝**——没人能回答，不能让子 Agent 永远挂在那里。

ch14 在外面包了一层 Worktree 租约：先 `lease.ensure()`，无论怎么结束都 `lease.release()`，保留下来的 Worktree 在结果末尾注明。

### 6.3 权限的三处调整

- **审批框加前缀**（`_approve`，`loop.py:893`）：`[来自 SubAgent Explore] bash`，用户知道是谁在要权限；
- **`dontAsk`**（`_gate`，`loop.py:884`）：只有当「询问」来自**模式默认**（`Source.MODE`）时才自动允许；用户规则里明确写了 `ask` 的仍然要问，黑名单 / deny 照样拒绝。它是「别为琐事打扰我」，不是 bypass；
- **Plan 传染**：父在 Plan 模式，子一定是 Plan（`agent_tool.py:190`），不能借子 Agent 绕过只读。

---

## 7. 后台任务：`task/`

### 7.1 `EventSink`（`manager.py:41`）——事件去哪儿

子 Agent 的事件都流进一个 sink，它：

- 统计工具次数、最近活动、token 用量（供 TaskList / TaskGet 展示）；
- **路由审批**：前台时 `forward` 给父回合的 emit（审批框出现在主回合里）；转后台后交给 `on_approval`（App 在聊天区单独挂一个审批框）；两者都没有 → 拒绝；
- `to_background()`：切换路由时，**还没回答的审批也转交一份**——同一个 future 两个框，谁先点算谁。

### 7.2 `TaskManager`

```python
launch(agent, text)  → 新建 asyncio.Task + 注册（直接后台）
adopt(agent, handle) → 接管前台已在跑的 Task
_finish(task)        → 等结束 → 设置状态 → on_done 回调 → listeners（ch15）
stop(id)             → handle.cancel()
send_message(name)   → 只允许对「已完成」的任务：resume 在原对话里继续跑
shutdown()           → 退出时取消全部（后台任务不持久化）
```

任务 id 是 `task_` + 8 位十六进制。`name` 是可选的人类可读名字，供 `SendMessage` 寻址；同名后注册的覆盖先前的（`names.py`）。

### 7.3 结果怎么回到主 Agent：`<task-notification>`

```python
def _on_task_done(self, task):                       # tui/app.py:355
    self.agent.runtime.notifications.append(build_task_notification(task))
    self._notice(done_notice(task))                  # 聊天区一行「⚑ 后台任务 … 已完成」
```

通知**不直接塞进历史**，而是排进 `runtime.notifications`，下一次请求时由 `_reminder()`（`loop.py:374`）作为补充消息带上——和 ch05 的 Plan 提醒、ch12 的 hook prompt 走同一个通道，不破坏缓存。

```
<task-notification>
Task task_ab12cd34 (name="scanner"): completed
Description: 扫描 TODO
Result: ……（最多 4000 字，超出提示用 TaskGet）
</task-notification>
```

### 7.4 四个任务工具（`task/tools.py`）

全部 `read_only = True`、不需要审批：它们只是查看或驾驭子 Agent，子 Agent 自己的每次工具调用照样过权限检查。

`SendMessage` 在 ch15 扩展：如果收件人是 Team 成员，路由给 TeamManager 写邮箱；否则走本章的 `send_message` 续跑。

---

## 8. 配置开关

`config.yaml` 里 `enable_subagent_background: false`：所有子 Agent 都前台运行、Fork 被拒绝、Esc 不再转后台。给不想要后台复杂性的用户一个退路。

---

## 9. 思考题

1. Fork 子 Agent 为什么要「看到」全部工具，却在执行时拦截？如果直接给它过滤后的工具列表，代价是什么？
2. `build_forked_messages()` 为什么要给未完成的调用补占位结果？
3. 前台转后台时为什么用 `adopt()` 接管而不是重新 `launch()`？
4. 后台子 Agent 的审批为什么不直接拒绝，而是在聊天区单独弹框？
5. `dontAsk` 为什么只对 `Source.MODE` 的询问生效？
6. `<task-notification>` 为什么放在补充消息里，而不是作为一条 user 消息提交进历史？
