# Agent Team Spec

## 背景

ch13 的 SubAgent 把任务委派给子 Agent，ch14 的 Worktree 让子 Agent 在独立的 git 工作目录里并发修改文件。但拓扑仍是「星型」：子 Agent 之间没有横向通道，所有信息都经主 Agent 中转；子 Agent 跑完一次就结束，不是长期存在的协作者。

本章把 mycoder 升级为「网状」协作：

- 主 Agent 创建 **Team（小组）** 后成为 **Lead**。Team 长期存在，记录名称、负责人、成员花名册和持久化位置。
- 每个 **队员** 是一个独立 Agent，有自己的对话、自己的 Worktree、自己的会话存档。
- 队员之间通过 **共享任务清单** 和 **邮箱** 直接协作，不必经 Lead 中转。
- 队员干完一段活自然停下，标记空闲并通知 Lead；Lead 再发消息，它在原有上下文里继续，不必重新派生。
- Lead 可开启 **Coordinator 模式**：只负责派人、决策和合并，代码修改交给队员。
- 收敛阶段由 Lead 用 bash 跑 `git merge` 合并各队员分支，冲突能解决就解决，解决不了就回滚并上报用户。

本项目的运行环境是 Windows + Windows Terminal，没有 tmux 和 iTerm2。参考规格中的三种成员后端（tmux / iTerm2 / 同进程）按以下方式适配：

- **tmux**：照规格实现，用于 Linux / macOS / WSL。本机无法实跑，只验证命令构造。
- **Windows Terminal**：代替 iTerm2，作为 Windows 上的「独立窗格」后端。它没有 send-keys，唤醒靠队员进程每秒轮询邮箱。
- **同进程（in-process）**：在 Lead 进程内用协程运行队员。

参考规格中的命名冲突也做了适配：ch13 已有后台任务工具 `TaskList` / `TaskGet` / `TaskStop` / `SendMessage`。因此共享任务清单的工具命名为 `TeamTaskCreate` / `TeamTaskGet` / `TeamTaskList` / `TeamTaskUpdate`；`SendMessage` 扩展为一个统一工具，同时承担 ch13 的续派和本章的 Team 消息。

## 目标

- G1：长期存在的 Team 对象及其管理器，持久化在用户目录。
- G2：三种成员后端（tmux / Windows Terminal / 同进程），按环境优先级一次性自动选择，选定后不静默降级。
- G3：协作工具——共享任务的增删查改（带依赖关系）和点对点 / 广播消息。只有 Team 上下文能用：普通子 Agent 永远看不到；主 Agent 在至少带领一个 Team 时才看得到任务清单工具。
- G4：邮箱采用「名称注册表 + 每人一个邮箱文件」两段式，文件锁保证并发安全；窗格后端在送达消息后额外唤醒目标窗格。
- G5：队员空闲通知、Lead 自动接收队员消息，以及从磁盘会话恢复后续派。
- G6：Plan 审批——要求审批的队员先以计划模式起步，把计划发给 Lead，Lead 用结构化回复批准或驳回。
- G7：Coordinator 模式需要两把锁同时打开：配置能力开关 + 环境变量。开启后 Lead 失去写文件工具。
- G8：`/team` 命令（list / info / delete / kill），供用户人工介入。

## 功能需求

### Team 与持久化

- F1：Team 记录原始名、净化名、描述、负责人标识（固定为 `lead`）、创建时间、默认后端、所属项目根目录，以及成员列表。目录为 `~/.mycoder/teams/<净化名>/`，其中有 `config.json`、`tasks.json` 和 `mailbox/` 子目录。
- F2：每个成员记录名称、成员标识（agent_id）、使用的角色名、模型覆盖、Worktree 绝对路径、分支名、后端类型、窗格标识、活跃状态（未知 / 活跃 / 空闲）、是否要求计划审批、会话目录。负责人自己是成员列表的第一项。
- F3：净化规则：只保留字母、数字和 `.` `_` `-`，其他字符替换为 `-`，去掉首尾的 `-`；结果为空则拒绝。同名 Team 已存在时依次追加 `-2`、`-3`……直到唯一。
- F4：所有配置写入都是原子写（先写临时文件再替换）。添加成员、修改活跃状态、移除成员前，先从磁盘重读成员列表再修改，防止 Lead 与窗格队员进程互相覆盖（跨进程丢更新）。
- F5：启动时扫描 `~/.mycoder/teams/`，目录不存在就自动创建。只还原属于当前项目的 Team；`config.json` 损坏的目录跳过并给出警告。还原时，同进程队员一律标为空闲；窗格队员如果窗格或进程已不在，也标为空闲。
- F6：删除 Team 时，若有非空闲成员则拒绝，除非强制。强制删除依次：终止每个队员、删除其 Worktree（丢弃修改）、删除其会话目录、删除 Team 目录，最后从名称注册表移除。单个成员的清理失败只记警告，不中断整体删除。

### 成员后端

- F7：后端统一提供三个动作：启动队员、唤醒队员、终止队员。
- F8：自动检测顺序（Team 创建时一次决定，写入配置）：
  1. 在 tmux 会话内 → tmux；
  2. 在 Windows Terminal 内且 `wt` 可执行 → Windows Terminal；
  3. 系统有 tmux 可执行 → tmux（新开分离会话）；
  4. 否则 → 同进程。
- F9：tmux 后端：
  - 启动：在会话内横向分屏；在会话外则新建分离会话。窗格标识取 tmux 输出的 pane id。
  - 唤醒：向窗格发送一个回车。
  - 终止：关闭窗格，窗格已不存在时忽略。
- F10：Windows Terminal 后端：
  - 启动：在当前窗口新分一个窗格，运行队员进程。
  - 唤醒：不做额外动作，靠队员每秒轮询。
  - 终止：按队员进程写下的 pid 文件结束该进程，窗格随之关闭。
- F11：窗格后端启动的队员进程以「队员模式」运行 mycoder：不启动 TUI，直接从命令行参数拿到 Team 名、成员名、agent_id、Worktree、会话目录、项目根、配置文件、供应商、角色、模型，以及是否要求计划审批。初始任务不走命令行，而是在启动前预先写入该队员的邮箱。
- F12：队员进程的主循环：
  1. 等待邮箱出现未读消息（每秒轮询，或被唤醒）。
  2. 读取并标记已读，跑一段 Agent 工作，直到它停止调用工具。
  3. 结束后若邮箱又有未读，立即进入下一段；否则把自己标为空闲并给 Lead 发空闲通知。
  4. 发现 Team 目录或邮箱目录被删除时，正常退出。
  5. 输出是只读的纯文本日志流：文字、工具调用行、分隔线。
- F13：同进程队员在 Lead 进程内作为后台任务运行，与主 Agent 共享任务管理器。它有自己的工作目录和沙箱根（自己的 Worktree），不能再派生任何子 Agent 或队员。

### Lead 派生队员

- F14：Agent 工具增加可选参数 `team_name` 和 `plan_mode_required`。带 `team_name` 时走 Team 分支，此时 `name` 必填，作为队员名，须满足 Worktree 名字规则且在 Team 内唯一。
- F15：只有主 Agent 能派生队员。子 Agent 和队员调用 Team 分支时报错。
- F16：Team 分支的派生步骤：
  1. 解析角色：指定了 `subagent_type` 就用该角色；不指定时，若 Fork 队员开关开启则 Fork Lead 的对话，否则用 `general-purpose`。
  2. 创建名为 `team-<净化名>/<队员名>` 的 Worktree，目录为 `.mycoder/worktrees/team-<净化名>+<队员名>`，分支为 `worktree-team-<净化名>+<队员名>`。
  3. 分配新的会话目录，把初始任务写入队员邮箱。
  4. 按后端启动队员，在名称注册表中登记，加入成员列表并持久化。
  5. 返回队员名、agent_id、Worktree、后端和窗格标识。
  - 启动失败时回滚：删除 Worktree 和会话目录，成员列表里不留半成品。
- F17：所有队员一律免询问运行（覆盖角色定义里的权限模式），因为没有人能实时应答它们的审批请求。安全边界由工具集、Worktree 沙箱和计划模式保证。
- F18：队员的系统提示词在角色提示词之后追加一段团队说明：只有通过 SendMessage 发出的内容才对队友可见；用户主要和 Lead 交互；工作通过任务清单和消息协调。
- F19：队员每段工作的首条用户消息开头带 `<team-context>`，列出 Team 名、自己的成员名和 agent_id、Worktree 目录、当前成员（名称与角色）。

### 协作工具

- F20：`TeamCreate(team_name, description?)`：创建 Team 并返回净化名、后端和配置路径。`TeamDelete(team_name, force?)`：删除 Team。这两个工具主 Agent 始终可见。
- F21：任务清单工具 `TeamTaskCreate` / `TeamTaskGet` / `TeamTaskList` / `TeamTaskUpdate`：
  - 任务有 id（`task_` 加 6 位十六进制）、标题、描述、状态、负责人、`blocked_by`、`blocks`、创建时间和更新时间。
  - 状态取值：pending、in_progress、completed、blocked。
  - 增加或移除依赖时，双方的 `blocked_by` / `blocks` 同步维护；引用不存在的任务或自依赖都报错。
  - 列表可按状态过滤，每项附带 `is_ready`：其所有 blocker 都已完成时为真。
  - 读写 `tasks.json` 时持有文件锁。
  - Lead 调用时可用 `team_name` 指定 Team；不指定则用最近创建的 Team。
- F22：可见性：
  - 任务清单工具和 SendMessage 只对队员和「至少带领一个 Team 的主 Agent」可见。
  - 普通子 Agent 永远看不到 Team 工具。
  - 工具被不该用的调用方调用时，工具本身也会报错兜底。

### 消息与邮箱

- F23：SendMessage 统一为一个工具，参数为 `name`（收件人）、`message`、可选的 `type`、`request_id`、`approve`。
  - 调用方是队员，或收件人是 `*`，或收件人能解析为某个 Team 的成员时，走 Team 消息路径；否则保持 ch13 的后台任务续派行为。
  - `type` 取值：text（默认）、shutdown_request、shutdown_response、plan_approval_request、plan_approval_response。
- F24：收件人可写成员名、agent_id、`lead`，或 `*`（广播给 Team 内除发件人外的所有成员）。名称经名称注册表解析为 agent_id；同名后登记的覆盖先登记的。只能在同一 Team 内寻址。
- F25：消息权限：
  - plan_approval_response 只能由 Lead 发出，且必须带 `request_id` 和 `approve`。
  - shutdown_response 只能发给 Lead，且必须带 `approve`。
  - 发 shutdown_request 或 plan_approval_request 时若没有 `request_id`，系统自动生成，并在工具结果里返回。
- F26：邮箱文件为 `mailbox/<agent_id>.json`，内容是消息数组。
  - 每条消息含发件人、正文、ISO 8601 时间戳、是否已读、摘要（正文首行截断）。结构化消息另带类型、`requestId`、`approve`；`approve` 可为空，表示没有表态。
  - 写入时自动补时间戳，默认未读。
- F27：邮箱并发安全：
  - 每个邮箱有一个独占锁文件，抢锁失败随机等待 5–100 ms 后重试，最多 10 次。
  - 锁文件超过 10 秒视为过期，删除后重试。
  - 读、改、写在持锁期间完成，并以原子替换落盘。
  - 最终仍拿不到锁时报错，不丢已有消息。
- F28：发送成功后：
  - 窗格后端的收件人被唤醒。
  - 已停下的同进程收件人立即续派（见 F31）。
  - 工具返回实际送达的 agent_id 列表和时间戳。

### 空闲、续派与 Lead 收件

- F29：队员每段工作开始时读取全部未读消息并标记已读，以 `<incoming-messages>` 块写入这段工作的首条用户消息（因此会保存进历史，续派后仍记得）。
  - 块里列出条数，每条列出序号、发件人、类型、时间和正文。
  - 对结构化消息附上明确的处理指引：收工请求应如何回复，批准或驳回后该怎么做。
- F30：队员一段工作自然结束时：
  - 若已同意收工，就从成员列表移除并通知 Lead；
  - 否则若邮箱有未读，立即开始下一段；
  - 否则标为空闲，并给 Lead 发一条正文以 `[idle] <名字> (reason: available)` 开头的文本消息，后附它最后一次回复（截断）。
  - 工作出错或被取消时同样标为空闲并通知 Lead，正文说明原因。
- F31：同进程队员已停下时收到消息，系统立即标为活跃并续派。
  - 内存中仍有该队员（同一次运行）时，沿用它的对话；
  - 否则（mycoder 重启后）从会话目录恢复对话、重建队员后续派。
- F32：Lead 收件：
  - TUI 每秒轮询每个 Team 的 Lead 邮箱，把未读消息标为已读，并汇成一个 `<team-update>` 块（单条正文最多 8000 字符），放入主 Agent 下一次请求的提醒。
  - 如果此时主 Agent 空闲，自动开启一轮：聊天区显示一条 `[team-update] …` 用户消息，表明这是系统通知触发的。
  - 如果主 Agent 正忙，提醒在当前这轮的下一次请求里送达。
- F33：同进程队员完成时，不再额外产生 ch13 的 `<task-notification>`，避免和空闲通知重复。

### Plan 审批

- F34：`plan_mode_required` 为真的队员以计划模式起步，只能用只读工具和 SendMessage。它把计划用 `plan_approval_request` 发给 Lead。
- F35：Lead 用 `plan_approval_response` 回复：
  - 批准时，队员下一段工作切到 default 模式，并保持该模式；
  - 驳回时，正文即修改意见，队员留在计划模式，按意见修改后重新提交。

### Coordinator 模式

- F36：配置里的 `features.coordinator_mode` 为真，且环境变量 `MYCODER_COORDINATOR_MODE` 取 `1` / `true` / `yes`（不区分大小写）时，才开启 Coordinator 模式；两者缺一不可。
- F37：开启后：
  - 主 Agent 只能使用 Agent、TeamCreate、TeamDelete、四个任务清单工具、SendMessage、TaskList / TaskGet / TaskStop、read_file、glob、grep、bash（以及系统工具 load_skill）。其他工具不出现在请求里；即使被调用，也以错误结果拒绝。
  - 系统提示词末尾追加 Coordinator 纪律：研究、综合、实施、验证四阶段；派完队员就停手等汇报，不要轮询，不要自己去探索代码库。
  - 状态栏显示 `[COORDINATOR]`。
  - 运行期间无法关闭，只能退出重启。
  - 队员不受影响，仍有完整的写文件工具。
- F38：配置的 `features.fork_teammate`（默认关闭）控制「不指定角色时 Fork Lead 对话」的队员派生方式。

### 收敛

- F39：不提供专门的合并工具。团队说明和 Coordinator 提示词会告诉 Lead：
  - 任务都完成后，在项目根目录用 bash 逐个执行 `git merge worktree-team-<Team>+<队员> --no-ff -m "merge: <队员>"`；
  - 冲突能解决就解决（Coordinator 模式下用 bash 写文件），再 `git add` / `git commit`；
  - 解决不了就 `git merge --abort`，保留队员 Worktree，并把冲突文件和 Worktree 路径报告给用户。

### 命令

- F40：`/team list`：每个 Team 一行，显示名称、后端、成员数和活跃数。
- F41：`/team info <名>`：显示配置路径，以及每个成员的名称、agent_id、后端、Worktree、活跃状态和负责的任务数。
- F42：`/team delete <名> [--force]`：删除 Team。
- F43：`/team kill <成员>`：终止该成员，并从其 Team 移除。
- `/team` 是第 15 个内置命令。

### 沙箱

- F44：文件类工具除了项目根（或 Worktree），还可以读写系统临时目录：Windows 上的用户临时目录，POSIX 上的 `/tmp` 和 macOS 的 `/private/tmp`。临时目录之外、项目之外的路径仍然拒绝。

## 非功能需求

- N1：不建 Team 时，主 Agent 看到的工具列表只比 ch14 多 TeamCreate 和 TeamDelete，以及 Agent 工具的两个新可选参数；其余行为不变。
- N2：所有 Team 状态变更都受 Team 自己的锁保护，Team 之间互不影响；启动、终止队员时不持锁。
- N3：邮箱和任务清单的并发安全对所有后端一视同仁，同进程的多个协程也靠同一把文件锁串行。
- N4：已有测试全部通过；ch13 的 SendMessage 续派行为不变。
- N5：中文：错误消息、命令输出、提示词都用中文，代码注释用英文（与本仓库一致）。
- N6：Team 功能出错不能让 TUI 崩溃。后台轮询的异常只记日志。
- N7：日志不记录消息正文和任务内容（只记长度和标识）。

## 不做的事

- 跨机器的分布式团队；同一项目同时有多个 mycoder 实例操作同一个 Team。
- 成员之间的实时流式通信：消息只走邮箱文件，加轮询和唤醒。
- 复杂的任务依赖约束，例如优先级、截止时间、自动分配。
- 结构化的 Plan 类型：计划就是消息正文。
- 队员的资源限额，例如 token 上限、超时硬限制。
- iTerm2 后端（用 Windows Terminal 代替）。
- Coordinator 模式的运行时解锁。
- 窗格队员再派生子 Agent：队员进程不提供 Agent 工具。
- 跨 Team 寻址。

## 验收标准

- AC1：Team 目录不存在时自动创建；已有 Team 在重启后被还原；损坏的配置被跳过并给出警告。（F1、F5）
- AC2：创建 `refactor auth` 得到 `refactor-auth`，配置落盘且记录了检测到的后端；再创建同名 Team 得到 `refactor-auth-2`。（F1、F3、F20）
- AC3：有活跃成员时，非强制删除被拒绝，目录仍在；强制删除后 Worktree、会话目录和 Team 目录都被删除。（F6）
- AC4：后端检测在四种环境组合下分别返回 tmux、Windows Terminal、tmux、同进程。（F8）
- AC5：tmux 和 Windows Terminal 后端的启动、唤醒、终止命令构造正确，命令行包含 agent_id，且不包含初始任务。（F9–F11）
- AC6：在 Team 分支下派生队员后：Worktree 目录与分支名符合规则，成员出现在配置里，初始任务在邮箱里；启动失败时没有残留。（F14、F16）
- AC7：子 Agent 或队员调用 Team 分支被拒绝。（F15）
- AC8：普通子 Agent 看不到 Team 工具；队员能看到任务清单工具和 SendMessage，看不到 Agent 和 TeamCreate；主 Agent 建 Team 前看不到任务清单工具，建后能看到。（F20、F22）
- AC9：任务的创建、查询、更新都能落盘；`add_blocked_by` 双向维护依赖关系；`is_ready` 正确反映依赖状态；非法依赖报错。（F21）
- AC10：点对点消息追加一条未读消息；广播让除发件人外的每个成员各得一条；违反权限的结构化消息被拒绝。（F23–F26）
- AC11：10 个协程同时写同一邮箱，10 条消息全部落盘；过期的锁会被清除；锁始终拿不到时报错，且原有消息不丢。（F27）
- AC12：队员一段工作的首条用户消息里有 `<incoming-messages>` 块，读取后消息被标为已读。（F29）
- AC13：队员自然结束后被标为空闲，Lead 邮箱收到 `[idle]` 消息；给已停下的同进程队员发消息，会在原对话上续派（任务回到运行中）；重启后也能从会话目录恢复。（F30、F31）
- AC14：Lead 的未读消息变成 `<team-update>` 提醒；主 Agent 空闲时自动开启一轮。（F32）
- AC15：要求审批的队员以计划模式起步；收到批准后下一段工作在 default 模式下运行；被驳回时留在计划模式。（F34、F35）
- AC16：Coordinator 模式只在两把锁都打开时生效。生效时 write_file / edit_file 不在请求里，调用会得到错误结果；bash 可用；提示词带纪律段；状态栏显示 `[COORDINATOR]`。关闭时工具列表不变。（F36、F37）
- AC17：`/team list` / `info` / `delete` / `kill` 输出和效果符合描述。（F40–F43）
- AC18：文件工具可以写系统临时目录，项目和临时目录之外的路径仍被拒绝。（F44）
- AC19：`mycoder --version` 正常；`ruff check` 通过；`pytest` 全部通过。（N4）
- AC20：真机 deepseek 端到端（同进程后端）：
  - 创建 Team，派一个队员在它的 Worktree 里写文件，等它变成空闲，确认 Lead 收到 idle 消息；
  - 给它发消息续派，确认它在原对话上完成第二件事；
  - 用 bash 执行 `git merge` 合并它的分支；
  - 走一遍 Plan 审批；最后强制删除 Team，确认清理干净。
- AC21：真机端到端（Windows Terminal 后端）：
  - 派一个窗格队员，确认独立的 mycoder 队员进程启动，并在 Worktree 里完成任务；
  - 它变成空闲并通知 Lead；
  - 再发消息，它完成第二件事；
  - 强制删除 Team 后进程被结束，目录被清理。
- AC22：真机端到端（Coordinator 模式）：主 Agent 调用 write_file 被拒，bash 的 `git status` 可以执行。
