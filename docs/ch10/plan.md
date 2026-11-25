# ch10 斜杠命令体系 Plan

## 架构概览

```
cli.run ──build_registry()──► Registry（启动期注册 12 条，冲突 → CommandError → 退出码 1）
   │                              │
   └─► MyCoderApp(commands=reg)   │ 只读查询
          │                       ▼
          ├─ on_prompt_input_submitted ─► command.dispatch(reg, ui=app, text)
          │        │ False（不是命令）→ 忙碌退回 / _start_turn
          │        │ True → 已处理（未知/参数/忙碌提示，或执行 handler）
          │        ▼
          │   Command.handler(ui, args) ──► UI 协议方法（app 实现）
          │
          └─ CompletionMenu（tui/complete.py）◄── PromptInput 键盘 + TextArea.Changed
                    └─ reg.complete(prefix)
```

- 新包 `mycoder.command`：命令模型、注册中心、解析、分发、UI 协议、12 条内置命令。只依赖标准库与 `mycoder.permission.Mode`、`mycoder.prompt.EXECUTE_DIRECTIVE`，不依赖 Textual/Rich。
- `mycoder.tui`：`MyCoderApp` 实现 UI 协议并把输入交给 `dispatch`；新增 `CompletionMenu` 部件；删除旧的 `tui/commands.py`。
- `mycoder.cli`：启动早期构建注册中心，冲突时打印信息、返回 1。

## 核心数据结构

### `Kind`（`command/model.py`）

```python
class Kind(str, Enum):
    LOCAL = "local"    # 纯本地：只输出
    UI = "ui"          # 影响界面：模式/会话/退出/压缩/恢复
    PROMPT = "prompt"  # 提示词：注入用户消息并开始回复
```

### `Command`

```python
Handler = Callable[["UI", str], None]          # (ui, args)；同步，耗时动作由 UI 方法自行起任务

@dataclass(frozen=True)
class Command:
    name: str                      # 小写，不带 /
    description: str
    kind: Kind
    handler: Handler
    aliases: tuple[str, ...] = ()
    arg_hint: str | None = None    # 如 "[任务]"；None = 不接受参数
    hidden: bool = False
    any_time: bool = False         # 忙碌时也可执行（/exit）

    takes_args -> bool             # arg_hint is not None
    usage -> str                   # "/plan [任务]" 或 "/help"
    allowed_when_busy -> bool      # kind is LOCAL or any_time
```

### `Registry`（`command/registry.py`）

```python
class CommandError(Exception): ...          # 冲突或名字不合规；消息含冲突名与占用者

class Registry:
    register(cmd) -> None        # 校验名字/别名格式（^[a-z][a-z0-9_-]*$）与冲突
    lookup(name) -> Command|None # 名字或别名，大小写不敏感
    visible() -> list[Command]   # 非隐藏，按 name 排序
    complete(prefix) -> list[Command]   # prefix 不含 /；只按 name 前缀，非隐藏，排序
    help_text() -> str           # /help 输出：两列（用法、描述），按显示宽度对齐
    __len__
```

### `parse`（`command/parser.py`）

```python
@dataclass(frozen=True)
class ParsedCommand:
    name: str   # 已小写
    args: str

def parse(text: str) -> ParsedCommand | None   # 非命令（含 /home/a.py）返回 None
```

### `UI` 协议（`command/ui.py`）

```python
class UI(Protocol):
    def notice(self, text: str) -> None: ...
    def is_busy(self) -> bool: ...
    def current_mode(self) -> Mode: ...
    def set_permission_mode(self, mode: Mode, notice: str | None = None) -> None: ...   # None → 默认模式提示
    def send_prompt(self, shown: str, text: str) -> None: ...  # 对话区显示 shown，历史写入 text，开始回复
    def usage(self) -> tuple[int, int]: ...       # 本会话累计 (输入, 输出) token
    def model_name(self) -> str: ...
    def work_dir(self) -> Path: ...
    def tool_count(self) -> int: ...
    def memory_files(self) -> list[tuple[str, list[str]]]: ...  # [(分组标题, 条目)]，空分组省略
    def memory_count(self) -> int: ...            # 两级索引中的笔记条数
    def session_id(self) -> str: ...
    def session_path(self) -> Path: ...           # conversation.jsonl
    def exit_app(self) -> None: ...               # 取消进行中的回复后退出
    def compact(self) -> None: ...
    def open_resume(self) -> None: ...
    def new_session(self) -> str: ...             # 返回新会话 id
```

### `dispatch`（`command/dispatch.py`）

```python
def dispatch(registry: Registry, ui: UI, text: str) -> bool:
    parsed = parse(text);  None → return False
    cmd = registry.lookup(parsed.name)
    未命中     → ui.notice(UNKNOWN_COMMAND)                         ; return True
    多余参数   → ui.notice(NO_ARGS)                                 ; return True
    忙碌且不允许 → ui.notice(WAIT_FOR_TURN)                         ; return True
    log.info("command: /%s (%s)", cmd.name, cmd.kind.value)        # 不记参数
    try: cmd.handler(ui, parsed.args)
    except Exception as e: log 异常类型；ui.notice(f"/{name} 执行失败：{type(e).__name__}")
    return True
```

### `CompletionMenu`（`tui/complete.py`）

```python
MAX_ROWS = 8
NO_MATCH = "无匹配命令"

class CompletionMenu(Static):         # 位于 #prompt-row 与 StatusBar 之间；不可聚焦
    registry: Registry
    items: list[Command]; cursor: int; top: int; active: bool   # top: 第一条可见候选（不能叫 offset，会覆盖 Textual 部件属性）
    _dismissed: str | None            # Esc 时的输入文本；文本变了才重新判断

    sync(text) -> None       # 按 F22/F25 决定 active 与 items，重置 cursor/top，刷新显示
    move(delta) -> None      # 夹在 [0, len-1]，维护 top 使高亮可见
    selected -> Command|None
    dismiss(text) -> None    # Esc
    render_rows() -> Text    # 两列；高亮行反色；无匹配时一行提示
```

`PromptInput` 新增可选属性 `completion: CompletionMenu | None`，在 `_on_key` 最前处理菜单激活时的 ↑↓/Enter/Tab/Esc（F24、F26），其余按键照旧。

## 模块设计

### command 包
- `model.py`：Kind、Command、Handler、`display_width`/`pad`（按东亚宽度对齐，供 help/status 用）。
- `registry.py`：Registry、CommandError。
- `parser.py`：parse、ParsedCommand。
- `ui.py`：UI 协议。
- `dispatch.py`：dispatch 与三条提示文案常量 `UNKNOWN_COMMAND`、`NO_ARGS`、`WAIT_FOR_TURN`。
- `builtins.py`：12 个 handler、`REVIEW_DIRECTIVE`、`PLAN_NOTICE`/`DO_NOTICE`（从 app 移来）、`register_builtins(reg)`、`build_registry()`。
- `__init__.py`：导出以上。

内置命令一览（名称 / 别名 / 类型 / handler 行为）：

| 名称 | 别名 | 类型 | handler |
|---|---|---|---|
| clear | new | UI | `id = ui.new_session()`；`ui.notice(f"已开始新会话 {id}")` |
| compact | | UI | `ui.compact()` |
| do | | PROMPT | `ui.set_permission_mode(DEFAULT, DO_NOTICE)`；`ui.send_prompt("/do", EXECUTE_DIRECTIVE)` |
| exit | quit | UI, any_time | `ui.exit_app()` |
| help | h | LOCAL | `ui.notice(registry.help_text())`（工厂闭包捕获 registry） |
| memory | | LOCAL | 分组列出 `ui.memory_files()`；空 → 「没有已加载的记忆文件」 |
| permission | | LOCAL | `ui.notice(f"当前权限模式：{ui.current_mode().value}")` |
| plan | | UI, arg_hint="[任务]" | `ui.set_permission_mode(PLAN)`；有参数 → `ui.send_prompt(args, args)` |
| resume | | UI | `ui.open_resume()` |
| review | | PROMPT | `ui.send_prompt("/review", REVIEW_DIRECTIVE)` |
| session | | LOCAL | 两行：会话 id；存档路径（不存在时追加「（尚未写入）」） |
| status | | LOCAL | 6 行：模式、Token、工具、记忆、模型、目录，键按显示宽度对齐 |

### tui 包
- `app.py`：
  - `__init__` 新参数 `commands: Registry | None = None`（None → `build_registry()`）、`instruction_files: Sequence[Path] = ()`。
  - `compose` 在 prompt-row 与 StatusBar 之间加 `CompletionMenu`；`on_mount` 把它挂到 `prompt.completion`。
  - `on_prompt_input_submitted`：agent 未就绪 → 退回文本；`dispatch(...)` 为 True → 结束；忙碌 → 退回文本；否则 `_start_turn`。
  - `on_text_area_changed` → `menu.sync(prompt.text)`。
  - `check_action("cancel_turn")` 在菜单激活时返回 False（Esc 留给菜单）。
  - UI 协议实现：`notice=_notice`、`is_busy`、`current_mode`、`set_permission_mode`（→`_set_mode`，notice 缺省用 `mode_notice`）、`send_prompt=_start_turn(text, shown)`、`usage`（StatusBar 累计）、`model_name`、`work_dir`、`tool_count`、`memory_files`/`memory_count`、`session_id`/`session_path`、`exit_app`（取消 turn 后 `exit()`）、`compact=run_compact`、`open_resume=run_resume`、`new_session`。协议方法不叫 `mode`/`cwd`/`quit`/`set_mode`：前两个与 App 已有属性重名，后两个避免与 Textual 的 App 方法撞名。
  - `new_session()`：新 `SessionRuntime` → `_new_conversation`（关闭旧写入器）→ `agent.switch_session` → 清空对话区（保留 Banner/ReadyLine）→ `status.reset_usage()` → 返回新 id。
  - 删除 `run_plan`/`run_do` 与 `DO_COMMAND`/`PLAN_NOTICE`/`DO_NOTICE`（`mode_notice` 改为引用 command 包的 PLAN_NOTICE）。
- `complete.py`：CompletionMenu。
- `widgets.py`：`PromptInput.completion` 与按键处理；`StatusBar.reset_usage()`；`READY_TEXT` 只提 /help。
- `app.tcss`：`CompletionMenu` 样式（`display: none`，激活时 `.active { display: block; }`，round cyan 边框，`height: auto`）。
- 删除 `tui/commands.py`。

### memory 包
- `MemoryManager.note_files() -> dict[Level, list[str]]`（含 MEMORY.md，按文件名排序；目录不存在为空）与 `entry_count() -> int`（两级索引中以 `- [` 开头的行数）。

### cli
- `run`：加载配置后、连接 MCP 前调用 `build_registry()`；`CommandError` → stderr「命令注册失败：<信息>」，返回 1。
- `run_app(..., commands=None)` 透传给 `app_factory`；同时传 `instruction_files`（`instruction_sources` 中存在的文件）。

## 模块交互

### 回车
```
PromptInput Enter（菜单关闭） ─► Submitted(text) ─► app.on_prompt_input_submitted
  agent None → 退回
  dispatch(reg, app, text)
    parse None ───────────────► False ─► 忙碌? 退回 : _start_turn(text, text)
    未知 / 多余参数 / 忙碌不允许 ─► notice ─► True
    handler(app, args) ─► app.notice / set_permission_mode / send_prompt / new_session ... ─► True
```

### 菜单
```
TextArea.Changed ─► app.on_text_area_changed ─► menu.sync(text)
PromptInput._on_key（menu.active）:
  up/down → menu.move(±1)
  enter   → selected? 清空输入并 post Submitted("/name") : 走普通 Enter
  tab     → selected? 输入设为 "/name "、光标到末尾（Changed → 菜单因空白关闭）
  escape  → menu.dismiss(text)（App 的 Esc 绑定此时不生效）
```

## 文件组织

```
src/mycoder/command/
├── __init__.py   导出
├── model.py      Kind、Command、display_width/pad
├── registry.py   Registry、CommandError
├── parser.py     parse、ParsedCommand
├── ui.py         UI 协议
├── dispatch.py   dispatch + 提示文案
└── builtins.py   12 条命令、register_builtins、build_registry
src/mycoder/tui/
├── app.py        实现 UI、接入 dispatch 与菜单、new_session
├── complete.py   CompletionMenu（新）
├── widgets.py    PromptInput 菜单按键、StatusBar.reset_usage、READY_TEXT
├── app.tcss      菜单样式
└── commands.py   删除
src/mycoder/memory/manager.py   note_files / entry_count
src/mycoder/cli.py              启动期构建注册中心
tests/
├── test_command_registry.py    注册、冲突、补全、help、解析（新）
├── test_command_builtins.py    FakeUI 上的 12 条命令与 dispatch（新）
├── test_tui_completion.py      菜单按键与显示（新）
├── test_tui_commands.py        改：迁到新注册中心，新增 /status /clear /review 等界面用例
├── test_tui.py                 改：/help 不再是未知命令
├── test_memory.py              加 note_files / entry_count
└── test_cli.py                 加冲突退出用例
scripts/acceptance/ch10/e2e.py  真机场景
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| handler 同步还是异步 | 同步 `(ui, args) -> None` | mycoder 现有命令全是同步触发，耗时动作（回复、压缩）由 app 自己起 worker；同步更好测 |
| 参数 | 解析出 args，靠 `arg_hint` 声明是否接受 | 用户想法要求「空格后是参数」；保留 `/plan [任务]`，其他命令收到参数给出提示 |
| 冲突检测时机 | cli 启动早期 `build_registry()`，报错退出码 1 | 「启动就检测」；Python 不 panic，以清晰报错 + 非零退出等价 |
| 名字格式 | `^[a-z][a-z0-9_-]*$`，查找时把输入转小写 | 与解析规则一致；保证 `/home/a.py` 不被当成命令 |
| 忙碌策略 | Kind 决定：LOCAL 随时；UI/PROMPT 拒绝；`any_time` 例外（/exit） | 统一 ch09 /resume 的特例；/exit 应始终可用 |
| 菜单实现 | 自绘 `Static`，不用 OptionList | OptionList 会抢焦点；菜单只是输入框的附属提示 |
| 菜单按键 | 在 `PromptInput._on_key` 里优先处理，Esc 通过 `check_action` 让出 | 不改 App 其余绑定；关闭时行为与现在完全相同 |
| Tab 行为 | 补全为 `/name `，不执行 | 用户选定；/plan 补全后能继续输入任务 |
| /clear 的新会话 | 复用 `_new_conversation` + `switch_session`，存档懒创建 | 与 /resume 同一套机制；没说话不会留下空目录，旧会话自然出现在 /resume |
| /memory 数据 | 指令文件路径由 cli 传入；笔记文件由 MemoryManager 列出 | 不重新解析 @include，也不读内容 |
| 文本对齐 | 自写 `display_width`（东亚宽字符算 2） | 命令包不依赖 Rich；中文描述/键名能对齐 |
| 别名 | `/h`→help、`/new`→clear、`/quit`→exit | 让别名机制有真实用途；/help 与菜单不显示别名 |
| 旧 `tui/commands.py` | 删除，测试迁移 | 避免双轨 |
