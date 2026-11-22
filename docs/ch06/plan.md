# mycoder ch06：权限系统 Plan

> 技术栈沿用：Python 3.10+、Textual、httpx、PyYAML、pytest-asyncio。providers 包与 6 个工具的实现不改（N6/N9）。

## 架构概览

- **permission 包（新增，`src/mycoder/permission/`）**：权限的全部判定逻辑，不依赖 agent / tui。
  - 定义模式、裁决、用户选择等基础类型。
  - 实现前四层判定：黑名单、沙箱、规则、模式兜底。
  - 加载三层配置并合并，持有本会话放行规则，负责把永久规则写入本地级文件。
  - 对外入口是 `PermissionEngine`：`check()` 做判定，`remember()` 记住用户的放行。
- **agent 包（改造）**：
  - `Mode` 迁到 permission 包。agent 继续 re-export，旧的 `Mode.NORMAL` 改名为 `Mode.DEFAULT`。
  - `Agent` 持有 `PermissionEngine`。每次迭代 `_prepare` 之后、`execute_batched` 之前，对每个调用调用 `check()`：
    - 拒绝的调用沿用 ch04 "准备失败"的机制，变成带错误结果的 `PreparedCall`，不会执行，并按顺序回灌。
    - 需确认的调用标记出来，单独成一批串行执行。执行前发出 `ApprovalRequested` 事件，然后 `await` 用户的选择。这就是第五层人在回路。
- **tui（改造）**：
  - App 构造引擎，按引擎给出的启动模式初始化 `mode`。
  - 新增 Shift+Tab 循环切换模式；状态栏左侧常驻显示模式。
  - 新增 `ApprovalPrompt` 待批准块：收到事件时挂到当前回合的消息里，用户选择后回传给 agent。
  - Esc / Ctrl+C 沿用"取消回合"，等待确认时同样有效。
- **paths（小改）**：新增三层配置文件的路径函数。
- **scripts/cache_check.py（小改）**：以 bypassPermissions 运行，非交互、不会卡在确认。

单个工具调用的数据流：

```
Agent._run 一次迭代
  prepared = [_prepare(call, mode)]            # ch04：未知工具 / 参数非法 / 计划模式拦截 → error
  for 每个 error is None 的 prepared[k]:
      verdict = engine.check(tool_name, args, read_only, mode)   # 前四层，短路
        ① 黑名单（bash）     → DENY
        ② 沙箱（文件类）     → DENY
        ③ 规则（合并集合）   → deny→DENY / ask→ASK / allow→ALLOW
        ④ 模式兜底           → ALLOW / ASK
      DENY → prepared[k] = replace(prepared[k], error=ToolResult.error(verdict.reason))
      ASK  → asks[k] = verdict
  execute_batched(prepared, asks, ...)
      ASK 的调用独占一批：emit ToolStarted → emit ApprovalRequested(future)
          → choice = await future          # 第五层
          DENY           → ToolResult.error("用户拒绝了本次调用…")
          ALLOW_SESSION  → engine.remember(..., session)  → 执行
          ALLOW_ALWAYS   → engine.remember(..., always)   → 执行（写文件失败只记日志，按本会话处理）
          ALLOW_ONCE     → 执行
```

## 核心数据结构

### permission.Mode（替代 agent 的 Mode）

```python
class Mode(Enum):
    DEFAULT = "default"
    ACCEPT_EDITS = "acceptEdits"
    PLAN = "plan"
    BYPASS = "bypassPermissions"

    @property
    def label(self) -> str: ...      # 状态栏："DEFAULT" / "ACCEPT EDITS" / "PLAN" / "BYPASS"
    def next(self) -> Mode: ...      # Shift+Tab 循环：DEFAULT→ACCEPT_EDITS→PLAN→BYPASS→DEFAULT

def parse_mode(value: object) -> Mode | None:
    """配置里的 default_mode；大小写不敏感匹配四个值，其他（含非字符串）返回 None。"""
```

### 类别、效果、裁决、选择

```python
class Category(Enum):
    READ = "只读"
    WRITE = "文件写"
    EXEC = "命令执行"

class Effect(Enum):          # 规则的结果
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"

class Decision(Enum):        # 前四层的裁决
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"

class Source(Enum):          # 裁决来自哪一层
    BLACKLIST = "黑名单"
    SANDBOX = "沙箱"
    RULE = "规则"
    MODE = "模式"

class Choice(Enum):          # 人在回路的选择
    ALLOW_ONCE = "允许本次"
    ALLOW_SESSION = "本会话允许"
    ALLOW_ALWAYS = "永久允许"
    DENY = "拒绝本次"

@dataclass(frozen=True)
class Verdict:
    decision: Decision
    source: Source
    reason: str = ""                 # 拒绝时回灌给模型、询问时显示给用户；放行时为空
    rule: str | None = None          # 命中的规则原文，如 "Bash(git *)"

    @property
    def choices(self) -> tuple[Choice, ...]:
        """由 ask 规则触发时只有 (ALLOW_ONCE, DENY)，否则四项全给（spec F8）。"""
```

### 规则

```python
@dataclass(frozen=True)
class Rule:
    tool: str                        # Bash / Read / Write / Edit / Glob / Grep
    pattern: str | None              # None = 匹配该工具全部调用
    effect: Effect
    origin: str                      # "user" / "project" / "local" / "session"，只用于日志和提示

    @property
    def text(self) -> str: ...       # "Bash(git *)" 或 "Bash"

class RuleSet:
    def __init__(self, rules: Iterable[Rule]) -> None: ...
    def add(self, rule: Rule) -> None: ...
    def evaluate(self, tool: str, target: Target) -> tuple[Effect, Rule] | None:
        """合并裁决（spec F4）：任一 deny → deny；否则任一 ask → ask；
        否则 allow 成立（Bash 需每个命令段都被某条 allow 命中）→ allow；否则 None。"""
```

`Target` 描述一次调用的匹配对象：

```python
@dataclass(frozen=True)
class Target:
    kind: Literal["command", "path", "none"]
    segments: tuple[str, ...] = ()   # command：拆分后的命令段（含完整命令作首项之外的各段）
    command: str = ""                # command：完整命令（黑名单和 Bash(全文) 精确规则用）
    path: Path | None = None         # path：已解析的真实路径
    rel: str = ""                    # path：项目相对路径，"/" 分隔；项目根为 "."
```

### 配置文件（单个 YAML）

```yaml
default_mode: acceptEdits            # 可选
permissions:
  allow: ["Bash(git *)", "Write(src/**)"]
  ask:   ["Bash(npm publish*)"]
  deny:  ["Bash(git push*)", "Read(.env)"]
```

```python
@dataclass
class LoadedSettings:
    layer: str                       # "user" / "project" / "local"
    path: Path
    default_mode: Mode | None
    rules: list[Rule]
    warnings: list[str]              # 不含文件内容，例如 "项目级权限配置 YAML 格式错误，已忽略"
```

### agent 新事件

```python
@dataclass(frozen=True, eq=False)
class ApprovalRequested:
    call_id: str
    display_name: str                # "Bash" / "Write" …
    detail: str                      # Bash 显示完整命令，文件类显示路径
    reason: str                      # 例如 "default 模式下命令执行需要确认"
    choices: tuple[Choice, ...]
    future: asyncio.Future[Choice]   # UI 调 set_result；回合取消时 future 随之被取消
```

`AgentEvent` 联合类型加入 `ApprovalRequested`。

## 核心接口

### permission 包

```python
class PermissionEngine:
    @classmethod
    def load(cls, root: Path, *, home: Path | None = None) -> PermissionEngine:
        """解析项目根、加载三层配置。永不抛异常：坏文件跳过并记入 warnings（spec F4/N5）。"""

    root: Path                       # 已解析的真实项目根
    start_mode: Mode                 # local > project > user 的第一个合法 default_mode，否则 DEFAULT
    warnings: list[str]

    def check(self, tool_name: str, args: Mapping[str, Any], read_only: bool,
              mode: Mode) -> Verdict:
        """前四层判定，短路返回。只读调用的结果只会是 ALLOW / DENY，除非命中 ask 规则。"""

    def remember(self, tool_name: str, args: Mapping[str, Any], choice: Choice) -> None:
        """ALLOW_SESSION：生成精确规则加入本会话集合。
        ALLOW_ALWAYS：同时写入本地级文件；写文件失败抛 OSError，规则仍已加入本会话集合。
        其他选择：无操作。"""
```

内部函数（按文件）：

```python
# blacklist.py
def match_blacklist(command: str) -> str | None:
    """返回命中的片段（用于原因文案），未命中返回 None。"""

# sandbox.py
class Sandbox:
    def __init__(self, root: Path) -> None: ...          # root 先 realpath
    def resolve(self, raw: str, base: Path) -> Path:
        """相对 base（工作目录 = 项目根）解析；不存在的目标回退到最近的已存在祖先再拼回。"""
    def contains(self, path: Path) -> bool:
        """normcase 后比较：等于根或以 根 + os.sep 开头；不同盘符 / UNC 为 False。"""
    def relative(self, path: Path) -> str: ...           # "/" 分隔的项目相对路径，根为 "."

# rules.py
def parse_rule(text: str, effect: Effect, origin: str) -> Rule | None: ...
def split_command(command: str) -> list[str]:
    """按 ; && || | 换行 拆分，引号（' "）内不拆；去掉首尾空白与空段。"""
def match_command(pattern: str, segment: str) -> bool: ...   # * 任意字符；\* 字面星号
def match_path(pattern: str, rel: str) -> bool: ...          # * 段内、** 跨段；Windows 不区分大小写
def exact_pattern(literal: str) -> str: ...                  # 转义 * 和 \，生成精确规则用

# settings.py
def load_settings(path: Path, layer: str) -> LoadedSettings: ...   # 永不抛
def append_allow(path: Path, rule_text: str) -> None:
    """读出现有内容（缺失则空）→ 去重追加到 permissions.allow → safe_dump 写回；
    其他键原样保留（注释会丢失，本地级文件本就由程序维护）。"""

# engine.py
def categorize(tool_name: str, read_only: bool) -> Category: ...
def mode_fallback(mode: Mode, category: Category) -> Decision: ...
```

### 判定细节

- **类别**：
  - write_file / edit_file → WRITE。
  - bash → EXEC。
  - 其余 `read_only=True` 的工具 → READ。
  - 其他一律 EXEC（N7）。
- **目标提取**：
  - bash 取 `command`；read_file / write_file / edit_file 取 `path`；glob / grep 取 `path`，缺省为 `"."`。
  - 文件类工具的路径缺失、不是非空字符串，或解析时抛 OSError / ValueError → 沙箱层直接拒绝，原因为"无法解析文件路径参数，已安全拒绝"。
  - 其他工具没有可匹配的目标（`kind="none"`）：只能被不带模式段的规则（如 `Foo`）命中。
- **前四层顺序**：
  1. bash 命令命中黑名单 → `DENY / BLACKLIST`，原因 `命中危险命令黑名单（{片段}），已拒绝执行。这条限制不能通过配置或模式解除。`
  2. 文件类不在沙箱内 → `DENY / SANDBOX`，原因 `路径在项目目录之外：{原始路径}。只能访问 {root} 内的文件。`
  3. `RuleSet.evaluate`（三层 + 本会话）：
     - deny → `DENY / RULE`，原因 `命中 deny 规则 {rule}，已拒绝。`
     - ask → `ASK / RULE`，原因 `命中 ask 规则 {rule}`。
     - allow → `ALLOW / RULE`。
  4. `mode_fallback`：ALLOW，或 `ASK / MODE`，原因 `{mode.value} 模式下{category.value}需要确认`。
- **Bash 的 allow 判定**：
  - 规则可以按完整命令精确命中，例如精确规则 `Bash(git add . && git commit)`。
  - 或者每个命令段各自被某条 allow 命中。
  - deny / ask 对完整命令和每个命令段都检查，任一命中即生效。
- **永久 / 本会话规则生成**：
  - bash：每个命令段生成一条 `Bash(<exact_pattern(段)>)`。
  - 文件类：生成 `<Tool>(<exact_pattern(rel)>)`。
  - 同一条已存在时不重复添加。
- **日志**：每次裁决记一行 `permission {tool} -> {decision} ({source})`，不记录命令和路径（N8）。

### agent 包

```python
class Agent:
    def __init__(self, provider, registry, ctx, *, system, permissions: PermissionEngine,
                 conversation=None, clock=time.monotonic) -> None: ...
    def start_turn(self, user_text: str, mode: Mode = Mode.DEFAULT) -> Turn: ...

# executor.py
def plan_batches(prepared, asks: Sequence[Verdict | None]) -> list[list[int]]:
    """在 ch04 规则基础上：需确认的调用总是独占一批（即使是只读工具）。"""

async def execute_batched(prepared, asks, registry, ctx, emit, results,
                          approve: Callable[[int, Verdict], Awaitable[Choice]]) -> None: ...
```

`Agent._approve(index, verdict)`：

1. 创建 `loop.create_future()`。
2. `emit(ApprovalRequested(...))`。
3. `choice = await future`，再按选择调用 `permissions.remember`；`OSError` 只记 warning。
4. 返回 `choice`。

回合被取消时，正在 `await` 的 future 会随任务一起被取消，`CancelledError` 进入 ch04 现有的取消收尾路径：已执行的结果保留，未执行的写入"已取消"，历史保持合法。

## 模块设计

### permission 包

- **职责**：前四层判定、配置加载 / 合并 / 写入、本会话规则。
- **对外接口**：`Mode`、`parse_mode`、`Choice`、`Decision`、`Source`、`Verdict`、`PermissionEngine`。
- **依赖**：标准库、PyYAML、`mycoder.paths`。不依赖 agent / tools / tui / providers。

### agent 包

- **职责**：在执行链上接入判定，承载人在回路，迁移 Mode。
- **改动点**：
  - loop.py：`Mode` 改为从 permission 导入，`Agent` 新增 `permissions`，迭代中调用 `check`，新增 `_approve`。
  - executor.py：批次规划与执行接入 `asks` / `approve`。
  - events.py：新增 `ApprovalRequested`。
- **依赖**：新增对 permission 的依赖，其余不变。

### tui

- **app.py**：
  - `MyCoderApp.__init__` 新增可选参数 `permissions`，测试注入用；缺省为 `PermissionEngine.load(self.cwd)`。
  - `self.mode = permissions.start_mode`。挂载时 `warnings` 逐条显示为 `ModeNotice`，状态栏显示初始模式。
  - `BINDINGS` 新增 `Binding("shift+tab", "cycle_mode", priority=True, show=False)`。`check_action` 让 `cycle_mode` 只在空闲且 agent 已激活时可用，忙碌时不消费按键。
  - `action_cycle_mode`：调用 `self._set_mode(self.mode.next(), 提示)`，提示文案按目标模式区分，例如切到 plan 时复用 `PLAN_NOTICE`。
  - `/plan` → `Mode.PLAN`；`/do` → `Mode.DEFAULT`，并发送 `EXECUTE_DIRECTIVE`。
- **widgets.py**：
  - `StatusBar`：`#status-provider` 换成 `#status-mode`，放在左侧占 `1fr`，按模式着色：DEFAULT 青、ACCEPT EDITS 绿、PLAN 黄、BYPASS 红。`set_provider` 改为 `set_model(model)`，供应商名不再显示。
  - `ApprovalPrompt(Widget, can_focus=True)`：
    - 渲染 `⚠ 需要确认：{display_name}`、缩进的 `detail`、灰色的 `reason`，以及选项列表（光标项用 `❯` 加高亮），底部提示 `↑↓ 选择 · Enter 确认 · 数字键直选 · Esc 取消本次任务`。
    - 按键：up / down 循环移动，enter 确认，数字键直选（超出选项数忽略）。
    - 确认后若 `future` 未完成则 `set_result(choice)`，自身改为一行结果 `✓ 允许本次` / `✗ 拒绝本次`，并把焦点交还输入框。
  - `AssistantMessage.apply`：收到 `ApprovalRequested` 时挂载 `ApprovalPrompt` 并聚焦；收到 `TurnEnded` 时，仍在等待的待批准块改为 `已取消`。
- **ToolCallLine**：不改。被拒绝的调用的结果是错误，会显示为红色 ✗ 加原因摘要。

### paths

新增：
- `user_settings_path()` → `~/.mycoder/settings.yaml`
- `project_settings_path(root)` → `<root>/.mycoder/settings.yaml`
- `local_settings_path(root)` → `<root>/.mycoder/settings.local.yaml`

### scripts/cache_check.py

构造 `PermissionEngine.load(work)`，回合用 `Mode.BYPASS` 运行。脚本的临时目录里没有配置文件，黑名单和沙箱依然生效，不影响原有测量。

## 模块交互

```
cli → MyCoderApp(config)
        └→ PermissionEngine.load(cwd) → mode = start_mode；warnings → ModeNotice
Shift+Tab（空闲）→ mode = mode.next() → StatusBar.set_mode / ModeNotice
Enter → Agent.start_turn(text, mode)
          └ 每次迭代：_prepare → engine.check → (DENY→error / ASK→asks[k])
             → execute_batched(...)
                  └ ASK：ToolStarted → ApprovalRequested ──→ AssistantMessage 挂 ApprovalPrompt
                                         ←── future.set_result(choice) ──┘
                         → engine.remember(...) → registry.execute / 拒绝结果
Esc / Ctrl+C（忙碌，含等待确认）→ Turn.cancel() → future 随任务取消 → 取消收尾
```

依赖方向无环：`tui → agent → permission`，`tui → permission`，`agent → tools / providers / prompt`，`permission → paths`。

## 文件组织

```
src/mycoder/
├── permission/
│   ├── __init__.py      — 对外导出
│   ├── types.py         — Mode / parse_mode / Category / Effect / Decision / Source / Choice / Verdict
│   ├── blacklist.py     — 内置危险命令正则 + match_blacklist（不可配置）
│   ├── sandbox.py       — Sandbox：realpath、祖先回退、包含判断、相对路径
│   ├── rules.py         — Rule / Target / RuleSet / parse_rule / split_command / 匹配 / exact_pattern
│   ├── settings.py      — LoadedSettings / load_settings / append_allow
│   └── engine.py        — PermissionEngine / categorize / mode_fallback / 目标提取
├── agent/
│   ├── events.py        — 改：+ ApprovalRequested
│   ├── executor.py      — 改：plan_batches(+asks)、execute_batched(+asks, approve)
│   ├── loop.py          — 改：Mode 迁移、permissions、check、_approve
│   └── __init__.py      — 改：导出 ApprovalRequested；Mode 改为 re-export
├── tui/
│   ├── app.py           — 改：引擎、启动模式、Shift+Tab、/plan /do 用新 Mode
│   ├── widgets.py       — 改：StatusBar 模式徽标、ApprovalPrompt、AssistantMessage.apply
│   └── app.tcss         — 改：状态栏布局、待批准块样式
├── paths.py             — 改：三层配置路径
└── __init__.py          — 改：版本 0.6.0
scripts/cache_check.py   — 改：引擎 + BYPASS
settings.example.yaml    — 新：权限配置示例
.gitignore               — 改：+ .mycoder/settings.local.yaml
README.md                — 改：权限系统一节
tests/
├── test_permission_blacklist.py / _sandbox.py / _rules.py / _settings.py / _engine.py — 新
├── conftest.py          — 改：permissions 夹具（tmp 根上的引擎）、回答待批准的辅助函数
├── test_executor.py / test_loop.py — 改：新签名；权限集成用例
└── test_tui.py / test_widgets.py   — 改：状态栏、Shift+Tab、ApprovalPrompt
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| 判定落点 | permission 包做前四层，agent 承载人在回路 | 与协议无关（N6）；判定可纯单测；providers 和工具不动 |
| 拒绝的实现 | 复用 ch04 "准备失败"：改成带 `error` 的 PreparedCall | ToolStarted / ToolFinished、保序、历史配对、计入并发批，这些现有逻辑一行不改就成立（F9/N3） |
| 需确认调用的批次 | 独占一批串行 | 弹窗期间不会有其他调用并发跑；只读调用通常不需确认，并发不退化（N3） |
| 人在回路通道 | 事件携带 `asyncio.Future`，agent 在后台任务里 `await` | ch04 的回合本就在后台任务里跑，Turn.cancel 取消任务时 future 一并取消，复用现有取消收尾（N4） |
| 规则合并 | 一个集合，deny > ask > allow | spec F4，按用户意图；层级只决定写入位置 |
| ask 规则 vs 模式 | ask / deny 规则在 bypass 下仍生效 | 显式规则优先于整体模式；spec F5 |
| Bash 复合命令 | 引号感知拆分；allow 需每段命中，deny / ask 任一段命中 | 防止 `Bash(git *)` 被 `;` 串接绕过 |
| 黑名单写法 | 编译好的正则常量，忽略大小写 | PowerShell / cmd 不区分大小写；无加载入口 = 不可配置（N1） |
| 沙箱解析 | `os.path.realpath` 解析已存在的最长前缀，再拼回不存在部分；`normcase` 后前缀比较 | realpath 在 Windows 上同时解析符号链接和 junction；normcase 处理大小写；比较不同盘符时前缀判断自然为假 |
| `..` 的处理 | 先 `os.path.abspath`（词法折叠）再 realpath | 与 Windows 自身的路径语义一致（Windows 按词法处理 `..`） |
| 路径规则大小写 | Windows 上不区分大小写，其他平台区分 | 与文件系统语义一致 |
| 命令规则大小写 | 区分大小写 | 精确规则就是字面量；用户需要时可写多条 |
| 配置位置 | `.mycoder/settings*.yaml`，与含 api_key 的 `mycoder.yaml` 分开 | 项目级可提交，本地级 gitignore；凭据与权限职责分离 |
| 永久规则写入 | safe_dump 整体重写本地级文件 | 本地级由程序维护；保留其他键，注释丢失可接受 |
| 永久写入失败 | 记 warning，规则仍进本会话集合，照常执行 | 不因磁盘问题阻断用户已批准的操作 |
| Agent 的 permissions 参数 | 必填关键字参数 | 构造 Agent 时必须明确权限，不能悄悄放行；测试用夹具提供 |
| 现有测试 | 不测权限的 loop / e2e 用例改用 `Mode.BYPASS`，或用夹具自动作答 | 否则 default 模式下的假写工具会停在确认上 |
| 状态栏 | 左侧模式徽标，右侧用量 + 模型 | spec F7；供应商名在启动选择时已经可见 |
| ruff format / mypy | 不引入 | 项目只用 `ruff check`，与前几章一致 |
