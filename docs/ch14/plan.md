# ch14 Worktree 隔离 Plan

## 架构概览

- **`mycoder.worktree`（新包，不依赖 agent / tui / textual）**：名字校验、git 子进程封装与文件系统读取、Worktree 与会话数据结构、会话持久化、创建后初始化、`WorktreeManager`（生命周期、自动清理、过期清理）。
- **`mycoder.permission`**：`PermissionEngine.check / rules_for / remember` 增加 `cwd` 参数（相对路径的基准）；新增 `scoped(root)` 派生沙箱视图。
- **`mycoder.context.workspace`（新模块）**：按目录绝对路径缓存「工作区上下文」——环境信息段、MYCODER.md 指令及其文件列表、笔记管理器。
- **`mycoder.agent`**：
  - `Agent` 增加 `switch_workspace(...)`（主 Agent 进出 Worktree）和 `isolation` 属性（隔离子 Agent 的 Worktree 租约）；`_gate` / `_approve` 把 `ctx.cwd` 传给权限引擎；`build_child` 可以覆盖 cwd 与权限引擎；`run_to_completion` 在租约存在时先确保 Worktree 存在、结束后自动清理并在结果中注明保留情况。
  - 新模块 `agent/worktree_run.py`：`WorktreeLease`、`build_worktree_notice`。
  - `AgentTool` 增加 `worktrees`、`environment_for` 两个可选依赖，`isolation: worktree` 时走隔离分支。
- **`mycoder.subagent`**：`Definition.isolation`；解析器读 `isolation`；`AgentCatalog.describe()` 标注隔离角色。
- **`mycoder.tools`**：glob / grep 的目录遍历跳过 `.mycoder/worktrees`。
- **`mycoder.command`**：`UI` 协议增加 `worktrees()` 与 `run_async()`；新模块 `command/worktree.py` 实现 `/worktree`；`WorktreeControl` 协议与 `WorktreeSummary` 放在 `command/ui.py`。
- **`mycoder.tui`**：新模块 `tui/worktree_control.py`（把管理器适配成 `WorktreeControl`，进出时切换主 Agent 工作区）；`MyCoderApp` 接收 `worktrees`，启动时恢复会话、启动定期清理、把 `environment_for` 与管理器交给 AgentTool。
- **`mycoder.cli`**：构造管理器（失败降级为 None）、收集它的警告与 `.gitignore` 提示、传给 `run_app` / App。

## 核心数据结构

### worktree.model

```python
@dataclass(frozen=True)
class Worktree:
    name: str            # 原始名字（可含 /）
    path: Path           # 绝对路径 .mycoder/worktrees/<flat>
    branch: str          # worktree-<flat>
    based_on: str        # 创建时的基准引用（HEAD / SHA）
    head_commit: str     # 创建时的 commit SHA（变更检测的基准）
    created: datetime
    manual: bool

    def to_meta(self) -> dict: ...          # 写入私有 git 目录的 mycoder-worktree.json
    @classmethod
    def from_meta(cls, data, path) -> Worktree | None: ...

@dataclass(frozen=True)
class WorktreeSession:
    original_cwd: str
    worktree_path: str
    worktree_name: str
    original_branch: str
    original_head_commit: str
    session_id: str
    hook_based: bool = False   # 预留

class ExitAction(str, Enum): KEEP = "keep"; REMOVE = "remove"

@dataclass(frozen=True)
class ExitOptions: discard_changes: bool = False

@dataclass(frozen=True)
class ExitReport: removed: bool; path: Path; branch: str

@dataclass(frozen=True)
class CleanupReport: kept: bool; path: Path | None = None; branch: str = ""

class WorktreeError(Exception): ...                 # 消息直接展示给用户 / 模型
class WorktreeHasChangesError(WorktreeError): ...
```

### worktree.slug

```python
MAX_SLUG = 64
def validate_slug(name: str) -> None      # 不合法抛 SlugError(ValueError)，消息为原因
def flat_slug(name: str) -> str           # "/" -> "+"
```

### worktree.git

```python
async def run_git(cwd: Path, *args: str) -> str          # 失败抛 GitError(stderr)
def git_env() -> dict[str, str]                         # GIT_TERMINAL_PROMPT=0, GIT_ASKPASS=""
def private_gitdir(wt: Path) -> Path | None              # 读 .git 文件里的 gitdir:
def read_head_sha(wt: Path) -> str | None               # HEAD -> refs/heads/x 或 packed-refs（纯文件读）
async def has_changes(wt: Path, base: str, ignore: Iterable[str] = ()) -> bool   # F12，出错 True
async def has_unique_commits(wt: Path, branch: str) -> bool    # F32-③，出错 True
```

`run_git` 用 `asyncio.create_subprocess_exec`，`stdin=DEVNULL`，Windows 加 `CREATE_NO_WINDOW`，输出按 UTF-8 解码。

### worktree.session

```python
SESSION_FILE = ".mycoder/worktree_session.json"
def load_session(path: Path) -> WorktreeSession | None   # 损坏抛 ValueError
def save_session(path: Path, session: WorktreeSession | None) -> None   # 原子写，None 写 "null"
```

### worktree.setup

```python
LINK_DIRS = ("node_modules", ".venv", "vendor")
LOCAL_FILES = ("mycoder.yaml", ".mycoder/settings.local.yaml")
INCLUDE_FILE = ".worktreeinclude"
async def post_create(repo: Path, wt: Path, link_dirs=LINK_DIRS) -> list[str]   # 返回警告
def copy_local_files(repo, wt) -> None
async def setup_hooks(repo, wt) -> None
def link_large_dirs(repo, wt, link_dirs) -> None
async def copy_included(repo, wt) -> None
def make_link(target: Path, link: Path) -> None   # symlink，Windows 无权限时 junction
def is_link(path: Path) -> bool                  # symlink 或 junction
def remove_links(wt: Path, link_dirs) -> None    # 只拆链接本身
```

### worktree.manager

```python
EPHEMERAL = re.compile(r"^agent-a[0-9a-f]{7}$")
def random_agent_name() -> str

class WorktreeManager:
    repo_root: Path
    worktree_dir: Path       # <root>/.mycoder/worktrees
    session_file: Path       # <root>/.mycoder/worktree_session.json
    link_dirs: tuple[str, ...]
    warnings: list[str]      # 构造期间的提示（会话被清空 / 损坏）
    current_session: WorktreeSession | None

    def __init__(self, repo_root: Path, *, link_dirs=LINK_DIRS) -> None   # 失败抛 WorktreeError
    def list(self) -> list[Worktree]           # 按名字排序
    def get(self, name: str) -> Worktree | None
    def path_for(self, name: str) -> Path
    async def create(self, name: str, base_ref: str = "HEAD", *, manual: bool) -> Worktree
    async def enter(self, name: str) -> WorktreeSession
    async def exit(self, action: ExitAction, opts: ExitOptions = ExitOptions()) -> ExitReport
    async def remove(self, name: str, opts: ExitOptions = ExitOptions()) -> None
    async def auto_cleanup(self, name: str) -> CleanupReport
    async def sweep_stale(self, cutoff: datetime) -> list[str]
    def is_ignored_by_git(self) -> bool         # F34（同步，启动时调用一次）
```

`exit` 只能退出当前会话，所以不再带名字参数（参考 plan 的 `exit(name, ...)` 在名字不等于当前会话时只会报错）。

### permission

```python
class PermissionEngine:
    def check(self, tool, args, read_only, mode, *, cwd: Path | None = None) -> Verdict
    def rules_for(self, tool, args, *, cwd: Path | None = None) -> list[str]
    def remember(self, tool, args, choice, *, cwd: Path | None = None) -> None
    def scoped(self, root: Path) -> PermissionEngine   # 共享 rules / layers / start_mode / local_path
```

`cwd=None` 时以引擎的根为基准（与 ch13 相同）。

### context.workspace

```python
@dataclass(frozen=True)
class Workspace:
    cwd: Path
    environment: str               # 渲染好的环境信息段
    instructions: str
    instruction_files: tuple[Path, ...]
    memory: MemoryManager | None

class WorkspaceCache:
    def __init__(self, *, version: str, model: Callable[[], str], home: Path,
                 memory: bool = True, gather=gather_environment) -> None
    def put(self, ws: Workspace) -> None          # 主目录的工作区由 App 启动时放入
    def get(self, cwd: Path) -> Workspace         # key = normcase(realpath(cwd))
```

### agent.worktree_run

```python
@dataclass
class WorktreeLease:
    manager: WorktreeManager
    name: str
    parent_cwd: Path
    @property
    def path(self) -> Path
    async def ensure(self) -> None          # 不在列表中则用同一名字重新创建（SendMessage 续派）
    async def release(self) -> str          # auto_cleanup；返回追加到结果的说明（删除时为 ""）

KEPT_NOTE = "\n\n[Worktree 保留在 {path}，分支 {branch}]"
def build_worktree_notice(parent_cwd: Path, wt_path: Path) -> str
```

### command.ui

```python
@dataclass(frozen=True)
class WorktreeSummary: name: str; path: Path; branch: str; current: bool; manual: bool

class WorktreeControl(Protocol):
    async def create(self, name: str) -> tuple[Path, str]
    def list(self) -> list[WorktreeSummary]
    async def enter(self, name: str) -> Path
    async def exit(self, remove: bool, discard: bool) -> tuple[str, bool]   # (名字, 是否删除)
    async def remove(self, name: str, discard: bool) -> None
    def current(self) -> str | None

class UI(Protocol):
    ...
    def worktrees(self) -> WorktreeControl | None
    def run_async(self, coro: Coroutine[Any, Any, None]) -> None
```

## 模块设计

### mycoder.worktree

**职责：** Worktree 的全部文件系统与 git 操作。
**依赖：** 标准库；`mycoder.tools.bash.IS_WINDOWS`（仅常量）。
**要点：**
- `create` 持锁检查名字与目录，然后在锁内执行 git（同一 manager 内创建是串行的，避免两个 `git worktree add` 争用 `.git` 锁文件）。
- 元信息文件 `mycoder-worktree.json` 写在 `private_gitdir(wt)` 下。
- `remove`：持锁取出 Worktree → 变更检测（除非放弃）→ `remove_links` → `git worktree remove --force` → `sleep(0.1)` → `git branch -D`（失败忽略）→ 目录仍在则 `shutil.rmtree` + `git worktree prune` → 从列表移除。
- `sweep_stale` 只对 `EPHEMERAL` 命名的目录逐层过滤，最后调 `remove(name, ExitOptions(True))`；任何异常都跳过该目录。
- 构造时同步运行一次 `git rev-parse --show-toplevel`（2 秒超时）。

### mycoder.permission

**职责：** 新增 cwd 基准与沙箱视图。`_target(tool, args, base)` 中 `self.sandbox.resolve(raw, base)`；`scoped` 用 `copy.copy` 复制引擎，替换 `sandbox`、`root`，并保存原 `local_path`。

### mycoder.context.workspace

**职责：** 路径相关上下文的缓存（F20）。`get` 第一次见到某目录时：`gather_environment(cwd, version, model())` → `render()`；`load_instructions(cwd, home)`；`instruction_sources` 中存在的文件；`MemoryManager(project_memory_dir(cwd), user_memory_dir())`（`memory=False` 时为 None）。

### mycoder.agent

- `Agent.switch_workspace(cwd, permissions, environment, instructions, memory)`：替换 `ctx`（`dataclasses.replace(ctx, cwd=cwd)`）、`permissions`、`instructions`、`memory`、`system.environment`，再 `_rebuild_stable()`。主目录的值来自缓存，所以换回去时系统提示词逐字相同。
- `_gate` / `_approve`：`self.permissions.check(..., cwd=self.ctx.cwd)`、`remember(..., cwd=self.ctx.cwd)`。
- `build_child(..., cwd: Path | None = None, permissions: PermissionEngine | None = None, isolation: WorktreeLease | None = None)`。
- `run_to_completion`：

```python
lease = self.isolation
if lease is not None:
    await lease.ensure()
try:
    text = await self._complete(task, mode, emit)      # 原来的主体
except MaxTurnsReached as e:
    e.text += await _release(lease); raise
except SubAgentFailed as e:
    raise SubAgentFailed(str(e) + await _release(lease)) from None
except BaseException:
    await _release(lease, quiet=True); raise
return text + await _release(lease)
```

- `AgentTool.run`：定义式角色且 `definition.isolation == "worktree"` 时：

```python
if self.worktrees is None: return error(NO_WORKTREE)
name = random_agent_name()
try: wt = await self.worktrees.create(name, "HEAD", manual=False)
except WorktreeError as e: return error(...)
lease = WorktreeLease(self.worktrees, name, parent.ctx.cwd)
env = self.environment_for(wt.path) if self.environment_for else parent.system.environment
child = parent.build_child(..., system=SystemPrompt(stable, env), cwd=wt.path,
                           permissions=parent.permissions.scoped(wt.path), isolation=lease)
task_text = build_worktree_notice(parent.ctx.cwd, wt.path) + "\n\n" + prompt
```

  前台/后台/转后台流程不变（清理在 `run_to_completion` 内完成）。

### mycoder.command.worktree

**职责：** `/worktree` 的解析与输出。`_worktree(ui, args)` 同步解析参数（错误立即提示用法），然后 `ui.run_async(coro)`；协程里调用 `WorktreeControl`，`WorktreeError` / `ValueError` 转成提示行。

### mycoder.tui.worktree_control

**职责：** `AppWorktreeControl(manager, app)`：`create/list/remove/current` 转发给管理器；`enter` → `manager.enter` → `app.use_workspace(path)`；`exit` → `manager.exit` → `app.use_workspace(app.cwd)`。

### MyCoderApp

- 新参数 `worktrees: WorktreeManager | None`；属性 `workspaces: WorkspaceCache`。
- `_activate`：主目录 `Workspace`（启动时的 env、instructions、instruction_files、memory）放入缓存；AgentTool 拿到 `worktrees` 与 `environment_for=lambda p: self.workspaces.get(p).environment`；会话有效时 `use_workspace(session.worktree_path)` 并提示；启动过期清理循环。
- `use_workspace(path)`：从缓存取 `Workspace`，主目录用 `self.permissions`，其它目录用 `self.permissions.scoped(path)`，调 `agent.switch_workspace(...)`；`self.memory`、`instruction_files` 跟着换（`/memory`、`/status` 显示当前工作区）。
- `work_dir()` 返回当前工作区目录；`worktrees()` 返回适配器或 None；`run_async(coro)` → `run_worker(coro, group="worktree")`。
- `on_unmount` 取消清理循环。

## 模块交互

隔离子 Agent：

```
主 Agent 调 Agent(subagent_type=隔离角色)
  → AgentTool.run
      → WorktreeManager.create("agent-aXXXXXXX", "HEAD", manual=False)
          → git worktree add -B … → post_create(A/B/C/D) → 写元信息
      → parent.build_child(cwd=wt, permissions=engine.scoped(wt), isolation=lease,
                           system=角色提示 + wt 的环境信息)
      → 前台 _foreground / 后台 TaskManager.launch（不变）
          → child.run_to_completion(notice + prompt)
              → lease.ensure()
              → _run(...)：每个工具 ToolContext(cwd=wt)；权限 check(cwd=wt) 在 wt 沙箱内
              → lease.release() → manager.auto_cleanup(name)
                    无变更：remove（拆链接 → git worktree remove → git branch -D）
                    有变更：保留，结果末尾追加 [Worktree 保留在 …，分支 …]
```

主 Agent 进入 Worktree：

```
/worktree enter x → command.worktree → ui.run_async
  → AppWorktreeControl.enter → manager.enter（写会话文件）
  → app.use_workspace(wt) → WorkspaceCache.get(wt)（第一次：采集环境、读 MYCODER.md、笔记）
  → agent.switch_workspace(wt, engine.scoped(wt), env, instructions, memory)
下一轮：ToolContext(cwd=wt)，系统提示的工作目录是 wt
/worktree exit → manager.exit → app.use_workspace(app.cwd) → 缓存里主目录的工作区（逐字相同）
```

启动：

```
cli: WorktreeManager(cwd)（失败 → None，记日志）→ warnings + gitignore 提示 → run_app(worktrees=…)
App._activate: 缓存主工作区 → AgentTool(worktrees, environment_for) → 恢复会话 → sweep 循环
```

## 文件组织

```
src/mycoder/worktree/
├── __init__.py      — 公开导出
├── slug.py          — validate_slug、flat_slug、SlugError
├── git.py           — run_git、GitError、private_gitdir、read_head_sha、has_changes、has_unique_commits
├── model.py         — Worktree、WorktreeSession、ExitAction、ExitOptions、ExitReport、CleanupReport、错误类型
├── session.py       — load_session、save_session
├── setup.py         — post_create 与 A/B/C/D、make_link、is_link、remove_links
└── manager.py       — WorktreeManager、random_agent_name、EPHEMERAL
src/mycoder/context/workspace.py      — Workspace、WorkspaceCache
src/mycoder/agent/worktree_run.py     — WorktreeLease、build_worktree_notice
src/mycoder/agent/loop.py             — switch_workspace、isolation、cwd 传给权限、build_child 覆盖
src/mycoder/agent/agent_tool.py       — 隔离分支
src/mycoder/permission/engine.py      — cwd 参数、scoped
src/mycoder/subagent/{definition,parser,catalog}.py — isolation
src/mycoder/tools/text.py, glob.py, grep.py — 跳过 .mycoder/worktrees
src/mycoder/command/ui.py             — WorktreeSummary、WorktreeControl、UI 新方法
src/mycoder/command/worktree.py       — /worktree
src/mycoder/command/builtins.py       — 注册第 14 个内置命令
src/mycoder/tui/worktree_control.py   — AppWorktreeControl
src/mycoder/tui/app.py                — worktrees、WorkspaceCache、use_workspace、清理循环
src/mycoder/cli.py                    — 构造管理器、提示、传参
.gitignore                            — 两项
tests/worktree_support.py             — 临时 git 仓库 fixture
tests/test_worktree_slug.py, test_worktree_git.py, test_worktree_manager.py,
tests/test_worktree_setup.py, test_worktree_sweep.py, test_permission_scoped.py,
tests/test_workspace.py, test_agent_worktree.py, test_command_worktree.py,
tests/test_tui_worktree.py
scripts/acceptance/ch14/e2e.py
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| cwd 传递 | 沿用 `ToolContext.cwd` | 已是显式参数；不需要 ContextVar |
| 权限基准 | `check(..., cwd=)` 由 Agent 传入 | 检查与执行按同一目录解析，杜绝不一致 |
| 隔离沙箱 | `scoped(root)` 视图，共享规则集 | 用户选择收窄；本会话批准的规则继续共享，「永久允许」写回主项目 |
| 后台隔离 | 支持；清理放进 `run_to_completion` | TaskManager、前台、转后台、SendMessage 都走同一入口，不用改 ch13 的调度 |
| Worktree 创建时机 | Agent 工具调用时（启动子 Agent 之前） | 失败能作为工具错误返回；后台任务拿到的 Worktree 已就绪 |
| 元信息位置 | Worktree 私有 git 目录 | 不出现在工作目录、随 Worktree 删除；快速恢复可还原名字和基准 |
| hooks 配置 | `extensions.worktreeConfig` + `config --worktree` | 不改主仓库的 `core.hooksPath` |
| 大目录链接 | symlink → Windows 失败时 junction；删除前拆链接 | 无管理员权限也能用；防止删除跟随链接 |
| 变更检测忽略链接 | 过滤 `git status` 中正是这些链接的条目 | `node_modules/` 这类规则只匹配目录，链接会显示为未跟踪 |
| 独有 commit | `rev-list HEAD --not --exclude=refs/heads/<自己> --branches --remotes` | 无远端仓库也能正确判断 |
| `exit` 签名 | 不带名字 | 只能退出当前会话 |
| 主 Agent 进入后的上下文 | `WorkspaceCache` 按 realpath 缓存 | 切换不清缓存；回主目录逐字相同，前缀缓存不抖动 |
| 笔记 | 按工作区目录取（`<目录>/.mycoder/memory`） | 用户要求按绝对路径隔离；Worktree 中的笔记随分支走 |
| 非 git 目录 | 静默降级 | 不打扰普通用户 |
| 定期清理 | App 内的 asyncio 循环（启动时 + 每小时） | 不阻塞；退出时取消 |
| 命令异步 | `UI.run_async` 交给 App 的 worker | 命令处理器保持同步签名，git 操作不阻塞界面 |
| 版本 | 0.14.0 | 新章节 |
