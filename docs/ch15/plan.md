# Agent Team Plan

## 架构概览

新增顶层包 `mycoder.team`（不依赖 TUI 与 textual），以及若干既有模块的小改动。

| 层次 | 模块 | 职责 |
|---|---|---|
| 数据 | `team/model.py`、`team/store.py` | Team / Member 数据结构，净化、原子写、跨进程「先重读再改」 |
| 协作 | `team/filelock.py`、`team/mailbox.py`、`team/tasks.py`、`task/names.py` | 文件锁、邮箱、共享任务清单、名称注册表 |
| 后端 | `team/backend/` | 检测、tmux / Windows Terminal / 同进程三种实现、队员进程命令行 |
| 运行 | `team/member.py`、`team/runner.py` | 队员每段工作的组装（收件 → 首条用户消息），窗格队员进程主循环 |
| 编排 | `team/manager.py`、`team/prompts.py`、`team/tools.py` | TeamManager（创建 / 删除 / 派生 / 发信 / 空闲 / 续派 / Lead 收件）、提示词、Team 工具 |
| 模式 | `coordinator.py` | 双锁检测、白名单、纪律提示词 |
| 集成 | `agent/loop.py`、`agent/agent_tool.py`、`task/manager.py`、`task/tools.py`、`tools/filter.py`、`permission/`、`config.py`、`cli.py`、`tui/app.py`、`tui/widgets.py`、`command/` | 见下文 |

依赖方向：`tui / cli → agent → team → task / worktree / session / subagent / tools`。`team` 不 import `agent`：只用到 Agent 对象的少数属性，用 `Any` 表示，由 `agent_tool` 和 `app` 把对象传进来。`task` 包不 import `team`；`team` 通过回调接入 `TaskManager`。

### 核心设计：「每段工作」模型

队员不在 Agent 循环中途插入消息，而是按「段」工作：

- 每段开始时由 `member.compose_run` 取走全部未读消息，拼成这一段的首条用户消息：首段带 `<team-context>`，之后是 `<incoming-messages>`。这条消息会写入对话历史，因此续派后队员仍记得。
- 一段结束后，由「完成回调」决定后续：
  - 已同意收工 → 移除；
  - 有未读消息 → 立即开始下一段；
  - 否则 → 标为空闲并通知 Lead。

同进程队员和窗格队员进程共用 `compose_run` 与 `finish` 逻辑。这样 Agent 循环本身无需改动消息机制，计划模式的切换也自然落在段的边界上：一段的模式是它开始时决定的。

## 核心数据结构

### `team.model`

```python
class BackendType(StrEnum):
    TMUX = "tmux"
    WINDOWS_TERMINAL = "windows-terminal"
    IN_PROCESS = "in-process"
    @property
    def is_pane(self) -> bool: ...   # TMUX / WINDOWS_TERMINAL

@dataclass
class Member:
    name: str
    agent_id: str
    agent_type: str = ""          # role name; "" = fork
    model: str = ""               # "" = inherit
    worktree_path: str = ""
    branch: str = ""
    backend_type: BackendType = BackendType.IN_PROCESS
    pane_id: str = ""
    is_active: bool | None = None # None/True active, False idle
    plan_mode_required: bool = False
    session_dir: str = ""
    def to_dict(self) -> dict; @classmethod def from_dict(cls, d) -> Member

@dataclass(eq=False)
class Team:
    name: str; sanitized_name: str; backend: BackendType; dir: Path
    project_root: str = ""; description: str = ""; lead_agent_id: str = "lead"
    created_at: float = 0.0; members: list[Member]
    lock: asyncio.Lock
    config_path / tasks_path / mailbox_dir (properties)
    def member(self, name_or_id) -> Member | None
    async def add_member(self, m) / set_member_active(name, active) / remove_member(name)
    def save_locked(self) ; def reload_members_locked(self)
    def to_dict(self) ; @classmethod def from_dict(cls, d, dir) -> Team
```

异常类：`TeamError` 及其子类 `TeamNotFoundError`、`TeamHasActiveMembersError`、`MemberExistsError`、`MemberNotFoundError`、`TeammateSpawnError`，以及从 `filelock` 抛出的 `LockTimeout`。

### `team.mailbox`

```python
class MessageType(StrEnum): TEXT, SHUTDOWN_REQUEST, SHUTDOWN_RESPONSE,
                            PLAN_APPROVAL_REQUEST, PLAN_APPROVAL_RESPONSE
@dataclass
class Message:
    from_: str; text: str; timestamp: str = ""; read: bool = False
    type: MessageType = TEXT; request_id: str = ""; approve: bool | None = None
    summary (property: first line, 80 chars)
    to_dict()  # text: from/text/timestamp/read/summary; structured adds type/requestId/approve
class Mailbox:
    def __init__(self, directory: Path)
    async write(agent_id, msg); async read(agent_id) -> list[Message]
    async read_unread(agent_id) -> tuple[list[int], list[Message]]
    async mark_read(agent_id, indices); async take_unread(agent_id) -> list[Message]
    def has_unread(agent_id) -> bool   # lock-free peek, tolerant of races
    def exists() -> bool
```

### `team.tasks`

```python
class TaskStatus(StrEnum): PENDING, IN_PROGRESS, COMPLETED, BLOCKED
@dataclass
class TeamTask: id, title, description, status, assignee, blocked_by, blocks,
                created_at, updated_at; to_dict(ready: bool | None)
class TaskBoard:
    def __init__(self, path: Path)
    async create(title, description="", assignee="", blocked_by=()) -> TeamTask
    async get(task_id) -> TeamTask
    async list(status: TaskStatus | None = None) -> list[tuple[TeamTask, bool]]  # (task, ready)
    async update(task_id, **patch) -> TeamTask
```

`TaskBoardError(TeamError)` 覆盖未知 id、自依赖、非法状态等情况。

### `task.names.AgentNameRegistry`

接口：`register(name, agent_id)`（同名覆盖，并清理旧的反向映射）、`unregister(name)`、`unregister_id(agent_id)`、`resolve(name_or_id) -> str | None`、`name_of(agent_id)`、`items()`。内部用 `threading.Lock` 保护。`TaskManager` 用它代替 `_by_name`。

### `team.backend`

```python
@dataclass
class SpawnRequest:
    team_name, member_name, agent_id, worktree_path, session_dir, project_root,
    config_path, provider, agent_type, model, plan_mode_required, mailbox_dir
    start: Callable[[], Awaitable[None]] | None = None   # in-process: launches the task

class Backend(Protocol):
    type: BackendType
    async def spawn(self, req) -> str: ...            # pane id ("" in-process)
    async def wake(self, member: Member) -> None: ...
    async def kill(self, member: Member, mailbox_dir: Path) -> None: ...
    async def alive(self, member: Member, mailbox_dir: Path) -> bool: ...

def detect_backend(env=os.environ, which=shutil.which) -> BackendType
def member_command(req, python=sys.executable) -> list[str]
def new_backend(t, *, run=run_command, kill_task=None) -> Backend
```

`run_command(args) -> (code, stdout, stderr)` 是 `asyncio.create_subprocess_exec` 的薄封装，测试时注入假实现。

### `team.member`

```python
@dataclass(eq=False)
class MemberBinding:          # attached to the teammate Agent as agent.team
    team: Team; member_name: str; agent_id: str; mailbox: Mailbox
    mode: Mode                # mode of the next segment (PLAN until approved)
    first: bool = True        # the next segment is the first: add <team-context>
    shutdown: bool = False    # the teammate approved a shutdown_request
    @property is_lead -> False

async def compose_run(binding) -> tuple[str, Mode] | None   # None: no unread mail
def idle_text(name, reply, reason="available") -> str
```

### `team.manager.TeamManager`

```python
class TeamManager:
    def __init__(self, home: Path, project_root: Path, *, worktrees=None,
                 tasks: TaskManager | None = None, names: AgentNameRegistry | None = None,
                 backend_factory=new_backend, detect=detect_backend,
                 config_path: Path | None = None, fork_teammate: bool = False)
    warnings: list[str]
    # registry
    def list(self) -> list[Team]; def get(name) -> Team | None; def has_teams() -> bool
    def latest(self) -> Team | None; def team_of(binding_or_none, team_name="") -> Team
    async def create(name, description="") -> Team
    async def delete(name, force=False) -> None
    async def kill_member(member_name) -> Team
    # spawning (called by the Agent tool)
    async def spawn_teammate(parent, args: dict) -> str     # JSON text
    # messaging (called by SendMessage)
    def routes(self, caller, to) -> bool
    async def send(caller, to, text, type, request_id, approve) -> dict
    # lifecycle
    async def on_task_done(task) -> None                     # TaskManager listener
    async def poll_lead_mail(self) -> list[tuple[str, Message]]
    async def refresh_liveness(self) -> None                 # start-up (F5)
    async def shutdown(self) -> None
```

`parent` 是 Lead 的 Agent，用于构造同进程队员（`build_child`、`registry`、`permissions`、`provider`、`skills_text`、`runtime.root`）。`provider_name` 和 `environment_for` 在构造后由 app 注入（`set_context`）。

### `coordinator`

```python
ENV = "MYCODER_COORDINATOR_MODE"
COORDINATOR_ALLOWED_TOOLS: tuple[str, ...]
def env_truthy(v: str | None) -> bool
def is_enabled(config: AppConfig, env=os.environ) -> bool
def allowed(name: str) -> bool           # whitelist + system tools (load_skill)
SYSTEM_PROMPT_SUFFIX: str
```

## 模块设计与改动

### 既有模块改动

- **`agent/loop.py`**：
  - `Agent` 新增 `tool_filter: Callable[[str], bool] | None`，在 `_tools()` 里过滤 specs；`_prepare` 对过滤掉的工具返回错误结果 `TOOL_HIDDEN`。
  - 新增 `extra_prompt: str`，由 `_rebuild_stable` 追加在 stable 末尾（Coordinator 提示词在 Worktree 切换、记忆更新后依然保留）。
  - 新增 `team: Any = None`，即队员的 `MemberBinding`。
  - `build_child` 新增可选参数 `conversation`。
- **`agent/agent_tool.py`**：
  - 参数 schema 增加 `team_name`、`plan_mode_required`。
  - 构造参数增加 `teams`（TeamManager 或 None）。
  - 带 `team_name` 时依次检查：调用方是子 Agent 或队员则报错；`teams is None` 报错；否则 `return ToolResult(await teams.spawn_teammate(parent, args))`，`TeamError` 转为错误结果。
- **`task/manager.py`**：
  - `BackgroundTask.team: str = ""`。
  - `TaskManager(names=...)` 用注册表代替 `_by_name`。
  - `launch(..., task_id=None, team="")`。
  - 新增 `resume(task, message, mode)`：在任意终态上重新运行，`send_message` 复用它。
  - 新增 `add_listener(fn)`：完成后在 `on_done` 之后依次调用，异常只记日志；返回协程的监听器被 `create_task` 并跟踪。
- **`task/tools.py`**：`SendMessageTool` 增加可选参数 `type` / `request_id` / `approve`，并接受 `router`（TeamManager）。`router.routes(caller, name)` 为真时走 `router.send`，否则走 ch13 路径。`read_only` 保持 True，因此计划模式的队员也能发消息。
- **`tools/filter.py`**：
  - 新增 `TEAM_TASK_TOOLS`、`TEAM_ADMIN_TOOLS = ("TeamCreate", "TeamDelete")`、`TEAMMATE_TOOLS = (*TEAM_TASK_TOOLS, "SendMessage")`。
  - `ALL_AGENT_DISALLOWED_TOOLS` 加入它们（普通子 Agent 看不到）。
  - `apply_agent_tool_filter(..., teammate=False)`：teammate 为真时，在全局禁用之后把 `TEAMMATE_TOOLS` 加回，Agent、TaskList 等仍然禁用。
- **`permission/sandbox.py`、`permission/engine.py`**：
  - `Sandbox(root, extra=())`，新增 `allows(path)` = 在 root 内或在任一 extra 内。
  - 新增 `temp_roots()`：`tempfile.gettempdir()`，POSIX 上再加 `/tmp` 和 `/private/tmp`，取存在者的 realpath。
  - `PermissionEngine.allow_temp_dirs()` 打开临时目录白名单；`scoped()` 保留该设置。
  - app、队员进程在生产路径调用它；测试默认不开，已有沙箱测试不受影响。
- **`config.py`**：`AppConfig.coordinator_mode`、`fork_teammate`，从 YAML 的 `features:` 映射读取；非布尔值报 ConfigError。
- **`cli.py`**：
  - 新增 `--team-member` 及其参数（help 隐藏）。出现时走 `team.runner.run_member`，不启动 TUI。
  - 正常路径把 `coordinator.is_enabled(config)` 和 `config_path` 传给 app。
- **`tui/app.py`**：
  - `_register_subagent_tools` 中构造 `AgentNameRegistry`、`TaskManager(names=...)`、`TeamManager`，注册 TeamCreate / TeamDelete / 四个任务清单工具。AgentTool 带上 `teams`，SendMessage 带上 `router`。
  - 给主 Agent 设置 `tool_filter`：任务清单工具仅在 `team_mgr.has_teams()` 时可见；Coordinator 模式下再叠加白名单。
  - `_on_task_done` 跳过 `task.team` 非空的任务。
  - 新增 `_lead_mail_loop`（每秒 `poll_lead_mail`）：结果放入 `agent.runtime.notifications`；空闲时 `_start_turn(TEAM_UPDATE_PROMPT, shown)`。
  - `teams()` 返回 TeamManager，供 `/team` 使用。
  - 状态栏 `set_badge("[COORDINATOR]")`。
- **`tui/widgets.py`**：`StatusBar` 增加徽标位。
- **`command/team.py`、`command/ui.py`、`command/builtins.py`**：新增 `/team`（第 15 个内置命令），`UI.teams()`。

### 队员的构造

**同进程**（`TeamManager._start_in_process`）：

1. `allowed = apply_agent_tool_filter(parent.registry.names(), teammate=True, custom=..., allowed=def.tools, disallowed=def.disallowed_tools)`。
2. `system = SystemPrompt(stable(def) + TEAM_SUFFIX, environment_for(wt))`。
3. `conversation = Conversation(history, on_commit=writer.append, on_replace=writer.compacted)`，其中 writer 写 `<session_dir>/conversation.jsonl`。
4. `child = parent.build_child(registry=child_registry(parent.registry, allowed), system=..., provider=..., label=name, kind="team", max_turns=..., dont_ask=True, cwd=wt, permissions=parent.permissions.scoped(wt), conversation=...)`，然后设置 `child.team = binding`。
5. 每段工作：`text, mode = compose_run(binding)`，再调用 `tasks.launch(child, text, mode=mode, name=name, task_id=agent_id, team=sanitized)`；续派时用 `tasks.resume`。

**窗格**：

1. 预写初始任务到邮箱。
2. `backend.spawn(req)`。
3. 队员进程 `runner.run_member` 自己完成上面的构造：provider 取自 config 加 `--provider`，registry 为 `default_registry()` 加 Team 工具；权限为 `PermissionEngine.load(project_root).scoped(wt)` 并开启临时目录；对话从 `session_dir` 已有存档恢复（若有）。

### 完成回调（同进程）

`TaskManager.add_listener(team_mgr.on_task_done)`：

1. 找到 `task.team` 对应的 Team 与成员，取 `binding = task.agent.team`。
2. 若 `binding.shutdown` 为真：`remove_member`、注销名称，并通知 Lead `[shutdown] name`。
3. 否则若 `mailbox.has_unread(agent_id)`：`compose_run` 后 `tasks.resume`。
4. 否则：`set_member_active(False)`，并给 Lead 写一条 `idle_text(name, task.result or error)`。

### 消息路由 `send`

1. 确定调用方 Team：
   - 队员取 `binding.team`；
   - Lead 在 `to == "*"` 时用最近创建的 Team，否则用包含 `to` 的 Team（先按 Team 内名称、agent_id 查，再查名称注册表）。
2. 检查权限。
3. 写入邮箱。
4. 窗格成员：`backend.wake`。
5. 同进程成员：若其任务不在运行，立即 `_resume_in_process(member)`。内存中没有该任务时，从会话目录重建队员后再续派。
6. 返回 `{"delivered_to": [...], "timestamp": ..., "request_id"?: ...}`。

`routes(caller, to)`：调用方是队员，或 `to == "*"`，或 `to` 能在任一 Team 内解析到成员（含 `lead`），即返回真。

### Lead 收件

`poll_lead_mail()` 对每个 Team 执行 `take_unread("lead")`，返回 `(team, msg)` 列表。`prompts.team_update(items)` 生成 `<team-update>` 块，单条正文最多 8000 字符。

## 文件组织

```
src/mycoder/team/
├── __init__.py          — exports
├── model.py             — BackendType, Member, Team, errors
├── store.py             — sanitize, atomic_write_json, read_json
├── filelock.py          — file_lock (O_CREAT|O_EXCL, jitter, stale)
├── mailbox.py           — MessageType, Message, Mailbox
├── tasks.py             — TaskStatus, TeamTask, TaskBoard
├── prompts.py           — TEAM_SUFFIX, team_context, incoming_messages, team_update
├── member.py            — MemberBinding, compose_run, idle_text
├── manager.py           — TeamManager
├── tools.py             — TeamCreate/TeamDelete/TeamTask* tools, team_tools()
├── runner.py            — the --team-member process main loop
└── backend/
    ├── __init__.py      — Backend, SpawnRequest, detect_backend, new_backend, run_command
    ├── command.py       — member_command
    ├── tmux.py          — TmuxBackend
    ├── wt.py            — WindowsTerminalBackend
    └── inprocess.py     — InProcessBackend
src/mycoder/task/names.py      — AgentNameRegistry
src/mycoder/coordinator.py     — Coordinator mode
src/mycoder/command/team.py    — /team
tests/test_team_*.py, tests/test_coordinator.py, tests/test_sandbox_temp.py
scripts/acceptance/ch15/e2e.py
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| iTerm2 后端 | 用 Windows Terminal 代替 | 用户在 Windows 上；`wt split-pane` 等价于分屏；用户已确认 |
| WT 唤醒 / 终止 | 轮询（1 s）/ pid 文件 + taskkill | `wt` 没有 send-keys / close-pane |
| 任务清单工具名 | `TeamTask*` | ch13 已占用 TaskList / TaskGet |
| SendMessage | 一个工具两条路径，`name` 为收件人 | 不破坏 ch13 的 schema 与测试 |
| 消息投递时机 | 段开始时写入首条用户消息（持久化） | 提醒（reminder）不入历史，续派后会丢；也无需改 Agent 循环 |
| Lead 可见性 | 任务清单工具在有 Team 后才出现 | 满足「主入口看不到」，又能让 Lead 拆任务；只会有一次缓存失效 |
| Coordinator 实现 | `tool_filter` 加错误兜底，不改 registry | 子 Agent / 队员沿用父 registry，必须保留写文件工具 |
| agent_id | 预先生成 `agent-<8 hex>`，同进程也用作 task id | 窗格与同进程统一；子进程不必回读配置 |
| Team 归属 | 配置记录 project_root，只还原当前项目的 Team | Worktree 属于具体仓库 |
| 窗格队员的 Agent 工具 | 不提供 | 避免嵌套和跨进程审批；简化 |
| 临时目录白名单 | 引擎开关，在生产路径打开 | 已有沙箱测试使用临时目录做「项目外」路径 |
| 计划审批的模式 | 批准后 binding.mode = DEFAULT 持久生效 | Lead 的模式本期固定为 default |
| 文件锁 | `os.open(O_CREAT|O_EXCL)` + mtime 过期 | 跨平台、跨进程，无第三方依赖 |
