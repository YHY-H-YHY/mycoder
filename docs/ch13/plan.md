# ch13 SubAgent 机制 Plan

## 技术栈

沿用现状：Python 3.10+、asyncio、Textual、PyYAML、httpx；供应商只有 deepseek / openai。不新增依赖。

## 架构概览

```
mycoder/subagent/        角色数据层（不依赖 agent / textual）
  definition.py          Source、Definition、FORK_NAME、fork_definition()
  parser.py              parse_definition()：frontmatter → Definition + 警告
  catalog.py             AgentRoots、AgentCatalog（三层加载、覆盖、resolve）
  fork.py                FORK_BOILERPLATE、build_forked_messages、is_fork_context
  builtin/*.md           general-purpose / explore / plan
mycoder/tools/filter.py  三张常量表 + apply_agent_tool_filter
mycoder/agent/
  loop.py                Agent 新参数、run_to_completion、tool_guard、dont_ask、
                         审批标签、工具上下文携带调用方、fork 前缀
  subagent.py            MaxTurnsReached / SubAgentFailed、child_registry、build_child
  agent_tool.py          AgentTool（前台 / 后台 / Fork / 转后台）
mycoder/task/
  manager.py             TaskStatus、BackgroundTask、TaskManager、EventSink
  tools.py               TaskList / TaskGet / TaskStop / SendMessage
  notify.py              build_task_notification
mycoder/tools/base.py    ToolContext 增加 agent / emit 两个可选字段
mycoder/context/session.py  SessionRuntime.notifications（待注入的通知）
mycoder/config.py        AppConfig.subagent_background
mycoder/tui/app.py       创建 TaskManager、注册工具、通知、后台审批、Esc 转后台、退出清理
mycoder/cli.py           加载角色目录，警告打印 / 提示
```

依赖方向：`subagent`（纯数据）← `agent` ← `task`（只依赖 agent 的事件和 Agent 类型）← `tui`。`agent_tool` 依赖 `task.manager` 的 `TaskManager`，`task` 不反向依赖 `agent_tool`。

## 核心数据结构

```python
class Source(IntEnum):        # 数值越大优先级越高
    PLUGIN = 0; BUILTIN = 1; USER = 2; PROJECT = 3

@dataclass(frozen=True)
class Definition:
    name: str
    description: str
    system_prompt: str = ""
    tools: tuple[str, ...] | None = None        # None = 不收窄
    disallowed_tools: tuple[str, ...] = ()
    model: str = "inherit"
    max_turns: int = 0                          # 0 = MAX_ITERATIONS
    permission_mode: Mode | None = None         # None = 继承
    dont_ask: bool = False
    background: bool = False
    path: Path | None = None
    source: Source = Source.BUILTIN
    @property is_fork / is_custom
```

```python
class TaskStatus(Enum): RUNNING / COMPLETED / FAILED / CANCELLED

@dataclass(eq=False)
class BackgroundTask:
    id, name, description, agent, mode, sink,
    status, result, error, start_time, end_time,
    tool_count, last_activity, input_tokens, output_tokens, handle
```

`EventSink`：子 Agent 的 emit 目标。它统计 tool_count / last_activity / 用量，记录未回答的审批；`target` 可切换——前台时把审批转给主 Agent 的 emit，转后台后改为交给 TaskManager 的 `on_approval`。

## 关键流程

### 1. Agent 工具前台（定义式）

```
主 Agent _run → execute_batched(ctx=ToolContext(cwd, agent=self, emit=emit))
  → AgentTool.run(args, ctx)
      parent = ctx.agent；防嵌套
      defi = catalog.resolve(type)
      mode = 子模式(F11)；provider = resolver(model)
      names = apply_agent_tool_filter(parent.registry.names(), ...)
      child = build_child(parent, registry=child_registry(parent.registry, names),
                          system=SystemPrompt(defi.system_prompt + Skill 目录, parent 环境段),
                          history=[], label=defi.name, max_turns, dont_ask)
      sink = EventSink(forward=ctx.emit)
      handle = create_task(child.run_to_completion(prompt, mode, sink))
      等待：handle 完成 / detach 事件（Esc）/ 累计无审批时间 ≥ 阈值
        完成 → ToolResult(最终文本)
        超时或 Esc → manager.adopt(child, handle, sink) → JSON
      主轮被取消 → handle.cancel()
```

前台运行期间在 `parent.foreground` 集合里登记一个 `Foreground(detach=Event)`；App 的 Esc 先看这个集合。

### 2. 后台

`TaskManager.launch(child, task_text, mode, name, description)`：建 BackgroundTask，`handle = create_task(child.run_to_completion(...))`，再起一个看护任务 `asyncio.wait({handle})` 后按结果写终态并回调 `on_done`。`adopt` 复用同一个看护逻辑。`stop` = `handle.cancel()`。`send_message` 在 completed 状态下重新创建 handle，状态回到 running。

### 3. Fork

```
names  = apply_agent_tool_filter(..., background=True)    # 执行层白名单
child  = build_child(parent, registry=child_registry(parent.registry, 全部名字),
                     system=parent._system(), history=build_forked_messages(parent.fork_prefix()),
                     is_fork=True, tool_guard=frozenset(names), label="fork")
manager.launch(child, FORK_BOILERPLATE + prompt, ...)
```

`parent.fork_prefix()` = 已提交历史 + 本轮在途消息（`_run` 在执行工具前把 pending 记到 `self._inflight`）。工具列表顺序：`child_registry` 复制除 load_skill 外的全部工具，子 Agent 构造时再把自己的 load_skill 追加到末尾；App 保证主注册表里 load_skill 也在最后，所以顺序一致。

### 4. 防嵌套

- 定义式：`Agent` 不在子注册表里；
- Fork：`_prepare` 的 `tool_guard` 检查放过 `Agent`，让 AgentTool 自己拦截：`ctx.agent.is_fork` 或 `is_fork_context(调用方历史+在途)` → Fork 嵌套错误；`ctx.agent.label` 非空 → 子 Agent 嵌套错误；
- 主 Agent 历史里出现 `<fork_boilerplate>`（兜底）同样拦截。

### 5. 权限

- `_gate`：`dont_ask` 且判定为 ASK、来源为 MODE → 放行；
- `_approve`：子 Agent 的审批事件 `display_name` 加 `[来自 SubAgent label] ` 前缀；
- 前台：sink 转发到主 emit，主这一轮的 AssistantMessage 显示审批框；
- 后台：sink → TaskManager.on_approval → App 在对话区挂 `ApprovalPrompt`；无回调时拒绝；
- 转后台时 sink 把未回答的审批重新交给 on_approval。

### 6. 通知

`on_done(task)` → App：`agent.runtime.notifications.append(build_task_notification(task))`，并显示提示。`Agent._reminder` 在 hook prompts 之后拼上通知并清空。

### 7. Skill fork 复用

`_run_fork` 改为：`names = apply_agent_tool_filter(registry.names(), allowed=skill.tools)` → `build_child(...)` → `child._run(...)`（仍需转发 TextChunk 等事件给界面，所以不用 run_to_completion）。

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| run_to_completion 与 _run | 直接调用 `_run`，用 sink 收集 TurnEnded / TurnFailed | 不复制循环；行为与主对话一致 |
| 调用方信息 | `ToolContext` 增加 `agent`、`emit`（不参与比较） | 工具无需全局状态即可拿到父 Agent，天然支持多层 |
| Agent 工具只读 | 是 | 不需审批、可并行；子 Agent 自己的调用照常审批；plan 模式下子 Agent 强制 plan |
| Fork 工具集 | 列表与父一致，执行层白名单 | 同时满足缓存一致与后台白名单 |
| permissionMode 缺省 | 继承主会话模式 | 与用户当前授权一致 |
| 前台超时计时 | 只累计没有待回答审批的时间 | 用户思考时不该把任务踢到后台 |
| 完成通知 | 回调 + runtime.notifications | 复用 ch12 的补充提醒通道 |
| 模型选择 | 与 Skill 相同：供应商名 > 当前供应商下的模型名 | mycoder 只有 deepseek/openai |
| 名字比较 | 不区分大小写 | 内置名 `Explore`，用户常写 `explore` |
| 退出 | `on_unmount` 里 `shutdown()` 取消全部后台任务 | 不跨会话持久化 |
