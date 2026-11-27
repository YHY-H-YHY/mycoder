# ch11 Skill 系统 Plan

## 架构概览

| 组件 | 职责 |
|---|---|
| **mycoder.skills**（新包，不依赖 textual） | 数据模型、解析、三级目录扫描与热更新、激活态、渲染（目录段/激活段/占位符）、`load_skill` 工具、fork 初始历史选择。内置样板放在包内 `skills/builtin/` |
| **mycoder.prompt** | 可选槽位 90 由「已激活 Skill」改名为「可用 Skill」（承载目录）；`build_system_prompt` 增加 `skills` 参数 |
| **mycoder.context.session** | `SessionRuntime` 增加 `active_skills: ActiveSkills`；新会话、恢复会话都会新建 runtime，因此自然清空（F10/F21） |
| **mycoder.agent.loop** | Agent 持有 catalog，构造时注册 `load_skill`。每次请求现拼环境段（F9）和工具列表（F15）；`_prepare` 拦截白名单外的调用；新增 `activate_skill`、`set_skill_catalog`、`start_fork`（F12） |
| **mycoder.command** | `Command.skill` 标记；`Registry.unregister`；新模块 `command/skills.py` 的 `sync_skill_commands` 负责注册和重新注册 Skill 命令（F17/F18）。删除内置 `/review`，新增 `/skills`（F19）。UI 协议新增 `run_skill`、`skills`、`active_skills` |
| **mycoder.tui.app** | 持有 catalog；实现新的 UI 方法；inline/fork 分发；热更新检查；fork 选择模型（F13） |
| **mycoder.cli** | 启动时加载 catalog；MCP 连接后做白名单校验（F16），失败退出码 1；注册 Skill 命令；把解析警告作为启动提示传给界面 |

依赖方向：

```
skills ──► tools.base, providers.base, conversation（只用类型）
context ─► skills.active
agent ───► skills
command ─► skills
tui ─────► command, agent, skills
```

`mycoder.skills` 不导入 command 包（`NAME_RE` 在 skills 内另写一份，用测试保证与 command 包一致），因此没有循环。

## 核心数据结构

### skills/model.py

```python
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")       # 与 command.registry.NAME_RE 相同（测试保证）

class ExecMode(str, Enum):  INLINE = "inline"; FORK = "fork"
class ForkContext(str, Enum): NONE = "none"; RECENT = "recent"; FULL = "full"
class Tier(str, Enum):                             # 高优先级在前
    PROJECT = "project"; USER = "user"; BUILTIN = "builtin"
    @property
    def label(self) -> str: ...                    # 项目 / 用户 / 内置

@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str                     # 去掉 frontmatter 的正文（未渲染）
    path: Path                    # 入口文件：x.md 或 x/SKILL.md
    tier: Tier
    tools: tuple[str, ...] | None = None   # None = 不限制
    mode: ExecMode = ExecMode.INLINE
    context: ForkContext = ForkContext.NONE
    model: str | None = None
    is_directory: bool = False

    @property
    def directory(self) -> Path: ...              # path.parent
    def resources(self) -> list[str]: ...         # 目录型：相对 posix 路径，≤50 个、≤3 层，跳过隐藏和 __pycache__；单文件型返回 []
```

### skills/parser.py

```python
MAX_SKILL_BYTES = 256 * 1024
ENTRY_NAME = "SKILL.md"
class SkillParseError(Exception): ...             # 消息给用户看
def split_frontmatter(text: str) -> tuple[dict[str, Any], str]   # 抛 SkillParseError
def parse_skill(path: Path, tier: Tier, *, is_directory: bool) -> Skill
```

校验顺序：大小 → 读取与 UTF-8 → frontmatter → name → description → tools → mode → context → model。

### skills/catalog.py

```python
@dataclass(frozen=True)
class SkillRoots:
    project: Path; user: Path; builtin: Path
    @classmethod
    def default(cls, cwd: Path) -> SkillRoots: ...  # cwd/.mycoder/skills, ~/.mycoder/skills, 包内 builtin
    def ordered(self) -> list[tuple[Tier, Path]]: ...

@dataclass(frozen=True)
class CatalogDiff:
    added: tuple[str, ...]; removed: tuple[str, ...]; modified: tuple[str, ...]
    def __bool__(self) -> bool: ...
    def describe(self) -> str: ...                  # 「Skill 已更新：新增 a；移除 b；修改 c」

class Catalog:
    def __init__(self, roots: SkillRoots) -> None
    def load(self) -> list[str]                     # 扫描；返回警告（解析失败、同级重名）
    def skills(self) -> list[Skill]                 # 按名字排序
    def get(self, name: str) -> Skill | None        # 内存中的版本
    def names(self) -> list[str]
    def fresh(self, name: str) -> tuple[Skill | None, str | None]
        # 重读入口文件（F20 内容热更新）；失败时返回 (缓存版本, 警告)；不在目录里返回 (None, None)
    def changed(self) -> bool                       # 指纹（候选入口文件的路径、mtime_ns、size）是否变化
    def reload(self) -> tuple[CatalogDiff, list[str]]
    def set_known_tools(self, names: Iterable[str]) -> None
    def tool_errors(self) -> list[str]              # F16：白名单中不存在的工具，每条一行
    def reject_unknown_tools(self) -> list[str]     # 热更新：移除这些 Skill，返回提示
```

扫描规则：

- 按 `PROJECT → USER → BUILTIN` 依次扫描，某个名字第一次出现即占位，低优先级的同名 Skill 被覆盖（只写 info 日志）。
- 每一级目录内，按条目名排序：`*.md` 文件是单文件型；含 `SKILL.md` 的子目录是目录型。
- 同一级里名字重复，保留排序靠前的那个并给出警告。

### skills/active.py

```python
@dataclass(frozen=True)
class ActiveSkill:
    name: str; text: str; tools: tuple[str, ...] | None; directory: Path | None; resources: tuple[str, ...]

class ActiveSkills:
    def activate(self, entry: ActiveSkill) -> None   # 同名时原位替换
    def clear(self) -> None
    def entries(self) -> list[ActiveSkill]
    def names(self) -> list[str]
    def allowed_tools(self) -> frozenset[str] | None # 白名单并集；为空、或任一 Skill 不限制时返回 None
    def __bool__(self) -> bool
```

### skills/render.py

```python
ARGS_PLACEHOLDER = "$ARGUMENTS"; DIR_PLACEHOLDER = "$SKILL_DIR"
USER_INPUT_HEADING = "## 用户输入"
def render_body(skill: Skill, args: str) -> str
def catalog_section(skills: Sequence[Skill]) -> str        # "" when empty
def active_section(entries: Sequence[ActiveSkill]) -> str  # "" when empty
def active_entry(skill: Skill, args: str) -> ActiveSkill
INLINE_TRIGGER = "请按已激活的 Skill「{name}」执行。"
FORK_SUFFIX = "…完成后用简洁摘要作为最后一条回复…"
FORK_REQUEST = "（已在独立对话中执行 Skill「{name}」{args}）"
FORK_FAILED = "（Skill「{name}」未完成：{reason}）"
```

### skills/tool.py

```python
LOAD_SKILL = "load_skill"
SYSTEM_TOOLS = frozenset({LOAD_SKILL})
RESOURCE_MAX_BYTES = 100 * 1024

class LoadSkillTool(Tool):
    name = "load_skill"; display_name = "Skill"; key_param = "name"; read_only = True
    parameters = {name: string (required), file: string}
    def __init__(self, catalog: Catalog, activate: Callable[[Skill], None]) -> None
```

### skills/history.py

```python
RECENT_TURNS = 3
def fork_history(history: Sequence[ChatMessage], context: ForkContext) -> list[ChatMessage]
```

## 模块设计

### Agent（agent/loop.py）

构造参数新增 `catalog: Catalog | None = None` 和 `skills_text: str = ""`。传入 catalog 时，构造函数在 registry 里注册 `LoadSkillTool(catalog, self.activate_skill)`，这一步是幂等的：如果已经注册过就跳过。

- `activate_skill(skill, args="")`：调用 `self.runtime.active_skills.activate(active_entry(skill, args))`，并写日志（只记名字）。
- `set_skill_catalog(text)`：更新 `skills_text`，然后调用 `_rebuild_stable()`。`_rebuild_stable()` 用 instructions、记忆索引和 Skill 目录重建 `system.stable`，记忆更新后的重建也统一走这里。
- `_system()`：返回 `self.system`，并把 `active_section(...)` 追加到 `environment` 之后。所有请求和估算都改用它。
- `_tools(mode)`：返回 `registry.specs(read_only=..., allowed=active.allowed_tools(), always=SYSTEM_TOOLS)`。`_run` 改为每次迭代重新计算工具列表，这样本轮中途 `load_skill` 激活的 Skill 从下一次请求起生效。`_run_compact` 和 `needs_compaction` 也改用 `_tools`。
- `_prepare`：在计划模式拦截之后，再检查白名单：调用的工具不在允许集合内、也不是系统工具时，返回错误 `SKILL_BLOCKED`，工具不执行。
- `start_fork(skill, args, mode, provider=None) -> Turn`，后台任务 `_run_fork` 的流程：
  1. **建子 registry**：只放白名单里的工具，`tools is None` 时放全部，但都不含 `load_skill`。
  2. **建子 Agent**：
     - 使用 `provider or self.provider`、同一个 `ctx`、同一个 permissions 和同一个 `system`；
     - conversation 用 `Conversation(fork_history(self.history, skill.context))`；
     - runtime 用 `SessionRuntime(cwd, f"{sid}/fork-{hex4}")`，offload 文件落在父会话目录下；
     - `memory=None`、`catalog=self.catalog`，子 Agent 因此有自己的 `load_skill`。
  3. **跑子对话**：`await child._run(render_body(skill, args) + FORK_SUFFIX, mode, forward)`。`forward` 把子对话的事件转发给界面，但截留 `TurnEnded` 以取得结束原因。
  4. **取结果**：结果是子历史里最后一条没有工具调用、内容非空的助手消息。只有结束原因是 COMPLETED 且有结果才算成功；否则结果改为 `FORK_FAILED`，原因包括已取消、出错、迭代上限、没有输出。
  5. **写回主历史**：`self.conversation.commit([user FORK_REQUEST, assistant 结果])`，然后发出 `TurnEnded`。用户取消时，取消信号会先进入子对话的 `_run`，由它收尾，`_run_fork` 再写这两条消息。

### ToolRegistry（tools/registry.py）

```python
def specs(self, *, read_only=False, allowed: Collection[str] | None = None,
          always: Collection[str] = ()) -> list[ToolSpec]
```

`allowed` 为 None 时不按名字过滤；`always` 里的工具不受 `allowed` 限制，但仍受 `read_only` 过滤，而 `load_skill` 本身是只读工具，所以计划模式下也在。

### prompt

- `optional_modules(custom, skills, memory)`：槽位 90 改名为「可用 Skill」。
- `build_system_prompt(extra=(), *, instructions="", memory="", skills="")`。

### command

- `model.Command` 新增 `skill: bool = False`。
- `Registry.unregister(name)`：移除这个命令和它的别名，不存在时什么也不做。
- `command/skills.py`：

  ```python
  SKILL_TAG = " [skill]"
  SKILL_ARG_HINT = "[参数]"
  def sync_skill_commands(registry: Registry, skills: Sequence[Skill]) -> list[str]
  ```

  先移除所有 `skill=True` 的命令，再逐个注册；与内置命令同名的跳过，返回提示。handler 是 `lambda ui, args: ui.run_skill(name, args)`，类型为 `Kind.PROMPT`。
- `builtins.py`：删除 `review` 和 `REVIEW_DIRECTIVE`，新增 `skills`（LOCAL，`_skills` 输出列表）。内置命令仍是 12 条。
- `ui.py`：UI 协议新增 `run_skill(name, args)`、`skills() -> list[Skill]`、`active_skills() -> list[str]`。

### TUI（tui/app.py）

新参数 `skills: Catalog | None = None`。

- **`_activate`**：创建 Agent 时传入 `catalog=self.skills` 和 `skills_text=catalog_section(...)`，然后调用 `self.skills.set_known_tools(agent.registry.names())`。
- **`run_skill(name, args)`**：先 `fresh(name)`，有警告就显示提示。
  - **inline**：`agent.activate_skill(skill, args)`，再 `_start_turn(INLINE_TRIGGER, shown)`。
  - **fork**：`_launch(shown, lambda: agent.start_fork(skill, args, self.mode, self._provider_for(skill)))`。

  显示的文字是 `f"/{name} {args}".strip()`。
- **`_provider_for(skill)`**：`model` 为空时返回 None。等于某个供应商名时，用该供应商的配置；否则用 `dataclasses.replace(当前配置, model=...)`。最后用 `create_provider(cfg, self._client)` 创建。
- **`refresh_skills()`**：只在 `changed()` 时执行。依次调用 `reload`、`reject_unknown_tools`、`sync_skill_commands`、`agent.set_skill_catalog`，然后提示变化和警告。调用时机：
  - `on_prompt_input_submitted` 开头；
  - `on_text_area_changed` 中输入框内容恰为 `/` 时，也就是菜单刚打开。
- **`skills()` / `active_skills()`**：供 `/skills` 使用。

### CLI（cli.py）

- `run`：在 `build_registry()` 之后，用 `Catalog(SkillRoots.default(cwd))` 创建 catalog 并执行 `load()`，得到 `skill_warnings`。
- `run_app` 新增参数 `skills`、`skill_warnings`。在 MCP 启动之后：
  1. **白名单校验**：`known = default_registry().names() + [t.name for t in startup.tools] + [LOAD_SKILL]`，然后 `skills.set_known_tools(known)`。如果 `tool_errors()` 非空，向 stderr 打印「Skill 校验失败：…」并返回 1。
  2. **注册命令**：`notices += sync_skill_commands(commands, skills.skills())`。
  3. **传给界面**：提示列表依次为 `startup.notices()`、带 ⚠ 前缀的 `skill_warnings`、命令冲突提示；`skills` 一并交给 App。

## 模块交互

### 启动

```
cli.run ─► build_registry() ─► Catalog.load() (警告)
        └► run_app ─► McpManager.start ─► set_known_tools ─► tool_errors? ─► 退出码 1
                   └► sync_skill_commands ─► App(skills=catalog, notices=…)
App._activate ─► Agent(catalog, skills_text) ─► 注册 load_skill
```

### 显式运行 inline Skill

```
/commit 文档 ─► dispatch ─► ui.run_skill ─► catalog.fresh ─► agent.activate_skill
             └► _start_turn(INLINE_TRIGGER, "/commit 文档")
                 每次请求：system.environment + active_section；tools = 白名单 ∪ load_skill
```

### 显式运行 fork Skill

```
/review ─► run_skill ─► agent.start_fork ─► 子 Agent._run（事件转发到对话区）
       └► 结束：主 conversation.commit([FORK_REQUEST, 结果]) ─► 存档只多两条
```

### 模型主动加载

```
模型调用 load_skill{name} ─► catalog.fresh ─► agent.activate_skill ─► 返回简短确认
下一次迭代：重新计算工具和环境段，完整指令出现在请求里
```

### 热更新与清理

```
提交输入 / 输入框内容为「/」 ─► catalog.changed() ─► reload + 校验 + 重新注册命令 + set_skill_catalog + 提示
/clear、/resume ─► 新 SessionRuntime ─► active_skills 为空
```

## 文件组织

```
src/mycoder/skills/
├── __init__.py        导出
├── model.py           Skill / ExecMode / ForkContext / Tier / NAME_RE
├── parser.py          split_frontmatter / parse_skill / SkillParseError
├── catalog.py         SkillRoots / Catalog / CatalogDiff
├── active.py          ActiveSkill / ActiveSkills
├── render.py          render_body / catalog_section / active_section / 文案
├── tool.py            LoadSkillTool / LOAD_SKILL / SYSTEM_TOOLS
├── history.py         fork_history
└── builtin/
    ├── commit/SKILL.md
    ├── review/SKILL.md, review/checklist.md
    └── test/SKILL.md
src/mycoder/command/skills.py   sync_skill_commands
src/mycoder/command/{model,registry,builtins,ui,__init__}.py   改
src/mycoder/prompt/{modules,builder}.py                        改
src/mycoder/context/session.py                                 改：active_skills
src/mycoder/tools/registry.py                                  改：specs 过滤
src/mycoder/agent/loop.py                                      改
src/mycoder/tui/{app,resume}.py                                改
src/mycoder/cli.py                                             改
tests/
├── test_skills_parser.py    解析、布局、附带文件
├── test_skills_catalog.py   三级覆盖、重名、fresh、热更新、校验、内置样板
├── test_skills_render.py    占位符、目录段、激活段、ActiveSkills、fork_history
├── test_skills_tool.py      load_skill
├── test_loop_skills.py      钉住、收窄、拦截、压缩后仍在、fork（三种 context、取消、模型）
├── test_tui_skills.py       命令注册、inline/fork 界面、/skills、/clear、热更新、冲突
└── 调整：test_command_builtins / test_command_registry / test_tui_commands / test_tui / test_cli / test_prompt_builder
scripts/acceptance/ch11/e2e.py   真实模型端到端
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| 目录放在哪 | 稳定系统提示词的槽位 90 | 只在 Skill 集合变化时改变，可以命中缓存；没有 Skill 时与 ch10 逐字节相同 |
| 激活指令放在哪 | 环境段之后，每次请求现拼 | 满足「钉在环境上下文」「每轮都在」；不进历史，所以压缩后不丢；只影响它之后的缓存 |
| 激活态放在哪 | `SessionRuntime` | `/clear`、`/resume` 本来就新建 runtime，清空不需要额外代码 |
| 附带文件怎么读 | `load_skill(file=…)` | 用户级和内置文件在项目外，不放宽沙箱也能读，路径限定在 Skill 目录内 |
| 白名单怎么合并 | 已激活 Skill 的并集；只要有一个不限制就整体不收窄 | 每个已激活的 Skill 都要能用到它需要的工具 |
| 白名单错误 | 启动时退出码 1，运行中只拒绝该 Skill | 按字面「立刻报错」；运行中不能让程序退出 |
| fork 的 full | 完整复制历史，不另做摘要 | 不多花一次模型调用；子对话有自己的 runtime，超过阈值会自动压缩 |
| fork 的结果 | 子对话最后一条回复，前面加一条说明用户消息 | 主历史保持用户、助手交替；FORK_SUFFIX 要求最后一条回复是摘要 |
| fork 是否存档 | 只存主历史新增的两条 | 符合「主对话只留摘要」，存档也不会膨胀 |
| 与内置命令同名 | 不注册命令，给提示 | 用户文件不能劫持 `/help`、`/exit`；`/review` 让给内置 Skill，所以删除旧的内置命令 |
| 热更新时机 | 提交输入前、菜单刚打开时比较指纹 | 不需要后台线程或文件监听；比较指纹只是几次 stat |
| 内置样板位置 | 包内 `skills/builtin/`（hatch 打包时包含非 py 文件） | 随版本发布；用户可以在项目或用户目录用同名 Skill 覆盖 |
