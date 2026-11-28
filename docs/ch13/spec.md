# ch13 SubAgent 机制 Spec

## 背景

到 ch12 为止，mycoder 只有一个 Agent，所有任务都在同一段对话里执行。这带来两个问题：

1. **上下文污染**：长任务结束后再做无关的事，前面读过的文件、diff、报错都留在上下文里，变成噪声。token 越用越多，回答质量也会下降。
2. **无法并行**：没有办法把相互独立的子任务分出去同时执行，长任务会一直占住主对话。

已有的基础：

- ch11 的 fork 模式 Skill（`Agent._run_fork`）已经能用受限工具集在独立子对话里跑完一轮；
- ch12 的 `HookState.child()` 已经能让子对话共享 only_once 记录。

还缺的部分：

- 主 Agent 不能主动把任务委派出去，子对话只能由 fork Skill 触发；
- 没有角色定义文件，子对话的身份全写死在代码里；
- 没有后台任务，子对话只能阻塞前台；
- 没有防止子 Agent 无限嵌套的机制；
- Skill fork 有一套自己的子 Agent 构造代码，以后会和 SubAgent 重复。

本章补齐这些能力，把 mycoder 从单 Agent 变成「主 Agent + 子 Agent」的主从结构。

## 与参考 spec 的差异（适配 mycoder）

| 参考 spec | mycoder 本章 | 原因 |
|---|---|---|
| `mewcode`、`.mewcode/agents/` | `mycoder`、`.mycoder/agents/` | 项目名 |
| model 取 `haiku/sonnet/opus/inherit` | 取 `inherit`、一个已配置供应商的 `name`、或当前供应商下的模型名，规则与 ch11 Skill 的 `model` 字段相同 | mycoder 只接 deepseek/openai，不认识 Claude 模型档位 |
| 内置 Explore 用 haiku | 用 `inherit` | 同上 |
| `permissionMode` 缺省为 `default` | 缺省时**继承主会话当前模式**；主会话在 plan 模式时子 Agent 一律 plan | 用户在 bypass 模式下派出的子 Agent 不应每条命令都弹窗；plan 模式下不能借子 Agent 绕开只读 |
| 全局默认 `max_iterations=25` | mycoder 的默认上限是 50（`MAX_ITERATIONS`） | 沿用 ch04 |
| 权限 Outcome 三选一 | 沿用 ch06 的四选一（本次 / 本会话 / 永久 / 拒绝） | 沿用 |
| ESC 手动切后台在参考 tasks 里被推迟 | **本章实现**：前台子 Agent 运行时按 Esc 切到后台，Ctrl+C 仍是取消 | 用户的需求消息明确要求三种进入方式 |
| Fork 子 Agent 的工具「列表」与后台白名单取交集 | Fork 子 Agent **提供给模型的工具列表与父完全一致**（保证缓存命中），白名单在**执行时**拦截 | 参考 spec 的 F24 / F28 / N2 互相矛盾；按「列表稳定、执行受限」统一 |
| `done` 队列 + 消费协程 | TaskManager 完成时直接回调 App | 单事件循环里回调更简单，效果相同 |
| 通知「只对模型可见」 | 对模型以 `<task-notification>` 注入；同时在对话区显示一行提示，让用户知道任务完成了 | 用户需要知道后台任务结束；提示不进历史 |
| `TaskList` 只列非终态任务 | 列出全部任务（含状态） | 跑完的任务仍可被 `TaskGet` / `SendMessage` 使用，列出来才找得到 id |
| Agent 工具 `read_only=False` | Agent 与 4 个任务工具都标为 `read_only`（不需要审批、可并发） | 它们自己不产生副作用，子 Agent 的每次工具调用仍走完整权限检查；标为只读后多个前台子 Agent 可以并行 |

## 目标

- **G1** 一个统一的 `Agent` 工具：传 `subagent_type` 走「定义式」，不传走「Fork 式」。主 Agent 看到的工具列表始终稳定，不因角色定义的增减或调用而变化。
- **G2** 子 Agent 的运行时状态独立：消息、权限模式、最近文件记录、token 估算、Skill 激活状态；基础设施共享：供应商客户端、权限引擎（含本会话已批准的规则）、Hook 引擎、工具实现、文件系统。
- **G3** 两种创建方式：
  - 定义式：空白对话 + 角色系统提示；
  - Fork 式：继承父对话历史和父的系统提示、工具列表，让第一次请求命中前缀缓存。
- **G4** 角色用 Markdown + YAML frontmatter 定义，从项目级、用户级、内置三个来源加载（插件级保留占位，恒为空），同名时高优先级覆盖低优先级。
- **G5** 子 Agent 用「跑到底」模式非交互执行：模型不再调用工具即结束，返回最后一条 assistant 文本。
- **G6** 子 Agent 的权限判定按三层：① 本会话已批准的规则（共享引擎）→ ② 角色的 `permissionMode` 兜底（含子 Agent 专属的 `dontAsk`）→ ③ 仍要询问时升级到主界面，审批框标注 `[来自 SubAgent 名字]`。
- **G7** 后台任务：显式 `run_in_background`、前台超过 120 秒自动转后台、Esc 手动转后台三种方式；Fork 一律后台。
- **G8** 后台任务结束后以 `<task-notification>` 注入主对话的下一次请求；主 Agent 可用 `TaskList` / `TaskGet` / `TaskStop` 查询和停止任务，用 `SendMessage` 给跑完的后台 Agent 续派任务。
- **G9** 多层工具过滤阻止无限嵌套：全局禁止表（子 Agent 不能用 `Agent` 和 4 个任务工具）、后台白名单、角色的 `tools` / `disallowedTools`。
- **G10** fork 模式 Skill 改为复用 SubAgent 的子 Agent 构造函数和工具过滤，两条路径走同一段构造代码。
- **G11** 内置 3 个角色：`general-purpose`、`Explore`（只读探索）、`Plan`（只读规划）。

## 功能需求

### 一、Agent 工具

- **F1 参数**（JSON Schema）：

  | 参数 | 类型 | 必填 | 说明 |
  |---|---|---|---|
  | `prompt` | string | 是 | 交给子 Agent 的任务 |
  | `description` | string | 是 | 一句话描述，界面显示为 `Agent(描述)` |
  | `subagent_type` | string | 否 | 角色名（不区分大小写）；不传或为空走 Fork |
  | `model` | string | 否 | 覆盖角色的 model，规则同 F4 |
  | `run_in_background` | boolean | 否 | true 时后台启动；Fork 忽略此参数（一律后台） |
  | `name` | string | 否 | 给本次启动的子 Agent 起名，供 `SendMessage` 使用；同名时后启动的覆盖先启动的 |

- **F2 执行流程**：
  1. 校验 `prompt`、`description` 非空；
  2. 防嵌套（F25）；
  3. `subagent_type` 非空时从目录解析角色，找不到返回错误「未知 subagent_type：X。可用：…」；为空时使用 Fork 基础定义；
  4. 决定前台还是后台（F16）；
  5. 计算工具集（F27）、模式（F11）、供应商（F4）；
  6. 构造子 Agent 和子对话；
  7. 前台：等待结果，返回最后一条 assistant 文本；后台：立即返回 `{"task_id": "...", "status": "async_launched", ...}`。
- **F3 描述稳定**：工具描述在启动时由角色目录生成一次（列出每个角色的名字和说明），会话中不再变化。

### 二、Agent 定义文件

- **F4 格式**：Markdown 文件，以 `---` frontmatter 开头，正文是子 Agent 的系统提示。frontmatter 字段：

  | 字段 | 必填 | 说明 |
  |---|---|---|
  | `name` | 是 | 字母开头，字母、数字、`-`、`_`，1–32 个字符 |
  | `description` | 是 | 一句话说明，出现在 Agent 工具描述里 |
  | `tools` | 否 | 工具白名单（列表或逗号分隔字符串）；不写表示不收窄 |
  | `disallowedTools` | 否 | 工具黑名单 |
  | `model` | 否 | `inherit`（缺省）、已配置供应商的 `name`，或当前供应商下的模型名 |
  | `maxTurns` | 否 | 正整数，最大请求轮数；缺省 50 |
  | `permissionMode` | 否 | `default` / `acceptEdits` / `plan` / `bypassPermissions` / `dontAsk`；缺省继承主会话当前模式 |
  | `background` | 否 | 布尔；true 时总在后台运行 |

  `dontAsk` 是子 Agent 专属模式：判定为「模式兜底需要询问」的调用直接放行；黑名单、沙箱、deny 规则、ask 规则照常生效。

- **F5 加载位置与优先级**：项目级 `<项目根>/.mycoder/agents/*.md` > 用户级 `~/.mycoder/agents/*.md` > 内置 `mycoder/subagent/builtin/*.md` > 插件级（本章恒为空）。同名（不区分大小写）时高优先级覆盖低优先级；同一层内重名保留按文件名排序靠前的那个并给出警告。
- **F6 错误处理**：
  - 致命错误（读不了、不是 UTF-8、frontmatter 缺失或格式错、缺 name / description、name 不合法、tools 类型错）：跳过该文件并给出警告；
  - 非致命错误（model 不是字符串、未知 permissionMode、maxTurns 不是正整数、background 不是布尔）：给出警告，该字段回退为缺省值，角色仍然可用；
  - 警告在全屏界面出现前打印到 stderr，进入界面后再以 ⚠ 提示显示一次；不阻断启动；
  - 内置文件解析失败直接抛异常（属于代码错误）。
- **F7 插件占位**：`Source.PLUGIN` 常量保留，加载顺序里第四层恒为空。

### 三、子 Agent 运行时

- **F8 跑到底**：`Agent.run_to_completion(task, mode, emit=None) -> str`：
  - 把 `task` 作为 user 消息加入子对话，进入与主对话相同的 ReAct 循环（复用 `_run`，不另写一套）；
  - 模型不再调用工具时返回最后一条 assistant 文本；
  - 达到 `max_turns` 时抛 `MaxTurnsReached`（携带最后一段文本）；
  - 请求出错、连续请求未知工具时抛 `SubAgentFailed`；
  - 被取消时抛 `CancelledError`；
  - `emit` 为空时，审批请求一律按拒绝处理（没有界面可问）。
- **F9 构造参数**：`Agent` 新增 `max_turns`、`label`（子 Agent 名，非空即子 Agent）、`is_fork`、`dont_ask`、`tool_guard`（允许执行的工具名集合）。子 Agent 不做自动笔记（memory 为空），不触发 Stop Hook。
- **F10 隔离与共享**：
  - 每个子 Agent 有自己的 `Conversation`、`SessionRuntime`（会话 id 为 `<父会话>/agent-xxxx`，Hook 状态用 `child()`）；
  - 共享供应商（除非 model 覆盖）、工具实现、权限引擎、Hook 引擎、Skill 目录；
  - 子 Agent 激活的 Skill 只影响它自己。
- **F11 模式**：子 Agent 模式 = 角色 `permissionMode`（若写了）否则主会话启动它时的模式；主会话处于 plan 时一律 plan。`dontAsk` 在执行层按 F4 处理，底层模式取继承值。

### 四、权限

- **F12 三层判定**：
  1. 本会话已批准的规则：子 Agent 用同一个权限引擎，「本会话允许」「永久允许」写进的规则对子 Agent 同样生效；
  2. 角色模式兜底：`dontAsk` 放行模式兜底的询问；其它模式按 ch06 的模式兜底；
  3. 仍需询问：升级到主界面。审批框标题为 `[来自 SubAgent 名字] 工具名`，选项与 ch06 相同；用户回答后子 Agent 继续。子 Agent 选「本会话允许 / 永久允许」写进共享引擎，主 Agent 之后也能用。
- **F13 升级路径**：
  - 前台子 Agent：审批事件转发到主 Agent 当前这一轮，显示在这一轮的回复里；
  - 后台子 Agent：TaskManager 把审批事件交给 App，App 在对话区挂一个独立的审批框；
  - 没有界面（测试、无回调）：直接拒绝；
  - 前台子 Agent 在等待审批时转入后台，未回答的审批会重新挂到对话区，两处任答其一即可。

### 五、后台任务

- **F14 TaskManager**：保存本次运行的全部后台任务，提供 `launch`、`adopt`（接管前台转来的子 Agent）、`get`、`list`、`stop`、`send_message`、`shutdown`；完成时调用 `on_done` 回调，后台审批调用 `on_approval` 回调。
- **F15 BackgroundTask 字段**：`id`（`task_` + 8 位十六进制）、`name`、`description`、`agent`、`status`（running / completed / failed / cancelled）、`result`、`error`、`start_time`、`end_time`、`tool_count`、`last_activity`（最近一次工具的显示名）、`usage`（输入 / 输出 token 累计）、`handle`（运行中的 asyncio 任务）。
- **F16 进入后台的方式**：
  1. 显式：`run_in_background: true`，或角色 `background: true` → 立即返回 `async_launched`；
  2. 超时：前台运行累计超过 120 秒（`AUTO_BACKGROUND_SECONDS`；等待用户审批的时间不计入）→ 转后台，返回 `timed_out_to_background`；
  3. 手动：前台子 Agent 运行时用户按 Esc → 转后台，返回 `moved_to_background`。此时 Esc 不取消主对话；没有前台子 Agent 时 Esc 照旧取消。

  转后台不重启子 Agent：同一个运行中的任务被 TaskManager 接管，已累计的工具次数、用量保留。
- **F17 Fork 一律后台**。
- **F18 完成通知**：任务进入终态后，App 把下面这段文字放进主会话的待注入队列，主 Agent 的下一次请求以补充提醒带上（不进历史、不进存档），同时在对话区显示一行提示：
  ```
  <task-notification>
  Task task_ab12cd34 (name="x"): completed
  Result: <最终文本，过长截断>
  </task-notification>
  ```
  失败时 `Result` 换成 `Error: <原因>`。主对话空闲时不会被自动唤醒。
- **F19 退出**：App 退出时取消所有运行中的后台任务（不跨会话持久化）。

### 六、后台任务工具

- **F20** 新增 4 个工具（都不需要审批）：
  - `TaskList`：无参数，返回全部任务的 id、name、description、status、tool_count、last_activity；
  - `TaskGet`：`{task_id}`，返回完整状态（含 result / error / usage / 耗时）；找不到返回错误；
  - `TaskStop`：`{task_id}`，请求取消，返回 `{"status": "cancellation_requested"}`；任务已结束或找不到返回错误；
  - `SendMessage`：`{name, message}`，按名字找到状态为 completed 的后台 Agent，把 message 作为新的 user 消息继续跑一轮（复用同一个任务 id），返回 `{"task_id", "status": "resumed"}`；找不到、仍在运行、已取消、已失败都返回错误。跑完同样发送通知。
- **F21** 不实现 `TaskCreate`；ch12 Hook 的 subagent 动作仍是占位。

### 七、Fork 路径

- **F22 消息构造** `build_forked_messages(parent_msgs)`：
  1. 复制父对话的全部消息（含本轮尚未提交的 user 消息与带工具调用的 assistant 消息）；
  2. 最后一条 assistant 消息里没有结果的工具调用（包括正在执行的这次 Agent 调用），各补一条占位工具结果，使消息序列合法；
  3. 子 Agent 再把「Fork 前缀 + 任务」作为新的 user 消息发出。
- **F23 Fork 前缀**：`<fork_boilerplate>` 包裹的指令：不能再 Fork；不对话、不提问、不请求确认；直接用工具；严格限定在任务范围；最终报告以 `Scope:` 开头、500 字以内。
- **F24 缓存一致**：Fork 子 Agent 使用父 Agent 当时的完整系统提示（含已激活 Skill 段）和相同顺序的工具列表，第一次请求的前缀与父对话一致。
- **F25 嵌套阻断**：
  1. 工具列表层：定义式子 Agent 看不到 `Agent` 工具；Fork 子 Agent 能看到（为了缓存），但不能执行；
  2. 调用方检测：Agent 工具从工具上下文拿到调用它的 Agent，若调用方是 Fork 子 Agent，返回错误「Fork 子 Agent 不能再启动 Agent」；若是其它子 Agent，返回「子 Agent 不能再启动 Agent」；
  3. 标记扫描兜底：调用方的对话历史里含 `<fork_boilerplate>` 时，同样按 Fork 嵌套拦截。
- **F26 执行层白名单**：Fork 子 Agent 的工具调用若不在过滤后的集合里（如 `TaskStop`），在执行前被拦截，结果为「子 Agent 不能使用工具 X」。

### 八、工具过滤

- **F27 顺序**（`apply_agent_tool_filter`）：
  1. 起点 = 主 Agent 注册表里的全部工具（按注册顺序）；
  2. 去掉 `ALL_AGENT_DISALLOWED_TOOLS = ["Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage"]`（任务工具操控的是主 Agent 的后台任务，子 Agent 用不上）；
  3. 自定义角色（项目级、用户级）再去掉 `CUSTOM_AGENT_DISALLOWED_TOOLS`（本章为空）；
  4. 后台运行时与 `ASYNC_AGENT_ALLOWED_TOOLS`（read_file、write_file、edit_file、glob、grep、bash、load_skill）取交集，`mcp__` 开头的工具也保留；
  5. 去掉角色的 `disallowedTools`；
  6. 角色写了 `tools` 时与之取交集。

  `load_skill` 是系统工具，子 Agent 总有自己的一份（与 ch11 一致）。
- **F28** 过滤只发生在构造子 Agent 时，主 Agent 的工具列表不变。
- **F29** 前台子 Agent 超时 / 手动转后台时，工具集维持启动时的计算结果（已经在跑，不中途改变）。

### 九、内置角色与 Skill fork

- **F30 内置角色**：
  - `general-purpose`：不限制工具，maxTurns 30；
  - `Explore`：disallowedTools [write_file, edit_file]，maxTurns 30，系统提示要求只读；
  - `Plan`：disallowedTools [write_file, edit_file]，maxTurns 15，permissionMode plan，回复末尾列出 3–5 个关键文件。
- **F31 Skill fork 复用**：`_run_fork` 改为调用 SubAgent 的 `build_child` 构造子 Agent，并用 `apply_agent_tool_filter` 计算工具集（Skill 的 tools 作为白名单）。行为与 ch11 相同：历史一次性写入、结果文本、取消与出错文案都不变；另外 fork Skill 的子对话也看不到 `Agent` 工具。

### 十、配置

- **F32** 配置文件顶层新增 `enable_subagent_background`（布尔，缺省 true）。为 false 时：`run_in_background` 和角色的 `background` 被忽略、超时与 Esc 不转后台，全部前台同步执行；Fork 返回错误「后台已禁用，无法 Fork」。

## 非功能需求

- **N1** 主 Agent 的工具列表在会话中稳定。
- **N2** Fork 子 Agent 的第一次请求：系统提示、工具列表、消息前缀与父 Agent 一致（测试断言）。
- **N3** 子 Agent 的任何异常都转成任务失败或工具错误，不影响主程序。
- **N4** 用户、项目级角色文件出错只警告；内置文件出错立即失败。
- **N5** ch04–ch12 的测试全部照常通过（工具数量相关的断言按新增工具调整）。
- **N6** 只导入 `mycoder.subagent` 时不加载 textual。
- **N7** 日志记录子 Agent 的启动、结束、转后台、工具次数，不记录 prompt 和结果全文。

## 不做的事

- Worktree 文件隔离；
- 多 Agent 团队编排；
- 后台任务跨会话持久化；
- 真正的插件加载；
- 子 Agent 结构化输出；
- `TaskCreate` 工具、Hook 的 subagent 动作；
- 子 Agent 的 token 汇总到状态栏（只记在 TaskManager 里）；
- `/agents` 等新斜杠命令（内置命令仍为 13 条）。

## 验收标准

- **AC1** 主 Agent 的工具列表包含 `Agent`、`TaskList`、`TaskGet`、`TaskStop`、`SendMessage`；定义式子 Agent 的工具列表没有 `Agent`。
- **AC2** `{prompt, description, subagent_type: "Explore"}` 前台调用，工具结果是子 Agent 的最后一段文本；子 Agent 的系统提示是 Explore 正文，工具里没有 write_file / edit_file。
- **AC3** `subagent_type: "non-existent"` 返回「未知 subagent_type」错误。
- **AC4** 不传 subagent_type：子 Agent 第一次请求的消息前缀与父对话一致，最后一条 user 消息以 `<fork_boilerplate>` 开头；系统提示与工具列表与父一致。
- **AC5** Fork 子 Agent 调用 Agent 工具，结果含「Fork 子 Agent 不能再启动 Agent」；调用白名单外的工具被拦截。
- **AC6** 子 Agent 角色 `permissionMode: dontAsk`：bash 不弹审批直接执行；黑名单命令仍被拒绝。
- **AC7** 不写 dontAsk 时 bash 触发审批，审批框标题带 `[来自 SubAgent X]`；后台子 Agent 的审批挂在对话区。
- **AC8** `run_in_background: true` 立即返回 `async_launched`，主 Agent 不阻塞。
- **AC9** 前台超过阈值自动转后台，工具结果含 `timed_out_to_background`；等待审批的时间不计。
- **AC10** 前台子 Agent 运行中按 Esc：转后台、主对话继续，工具结果含 `moved_to_background`；没有前台子 Agent 时 Esc 仍取消。
- **AC11** 后台任务结束后，主 Agent 下一次请求的补充提醒里有 `<task-notification>`（含 Result），历史里没有；对话区有完成提示。
- **AC12** `TaskList` / `TaskGet` / `TaskStop` 行为符合 F20；停止后状态为 cancelled。
- **AC13** `SendMessage` 让跑完的后台 Agent 接着跑，结果再次以通知注入；运行中的返回错误。
- **AC14** 项目级 `.mycoder/agents/explore.md`（name: explore）覆盖内置 Explore。
- **AC15** fork Skill 走 `build_child` + `apply_agent_tool_filter`，ch11 的 fork 测试全部通过。
- **AC16** `enable_subagent_background: false`：Fork 返回错误，`run_in_background` 被忽略、同步返回结果。
- **AC17** 对话历史含 `<fork_boilerplate>` 时调用 Agent 工具被拦截。
- **AC18** 子 Agent 请求出错：后台任务状态 failed，通知含错误；前台返回工具错误；主程序不崩。
- **AC19** 项目级自定义角色的 disallowedTools、permissionMode、maxTurns、系统提示全部生效。
- **AC20** 角色文件里 model 类型错、未知 permissionMode：警告并回退，角色仍可用。
- **AC21** 端到端（真实 deepseek）：主 Agent 自主调用 Explore 完成只读调查；后台任务完成后通知被主 Agent 使用。
