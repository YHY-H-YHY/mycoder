# ch12 Hook 生命周期挂钩系统 Plan

## 架构概览

本章分两层实现：

1. **匹配器（`mycoder.permission.matcher`，新增）**：`Matcher` 协议与 Exact / Glob / Regex / Not 四种实现，加上两个工厂：解析带前缀的规则字符串，以及解析 Hook 的 `{type, value/inner}` 映射。权限规则（`permission.rules`）改为持有编译好的 matcher；判定顺序和「allow 必须覆盖每一段」的约束不变。
2. **Hook 包（`mycoder.hook`，新增）**：
   - `model`：事件枚举、规则和动作的数据结构、payload 取值；
   - `loader`：读两个 YAML 文件、集中校验，返回规则列表和警告；
   - `actions`：shell / prompt / http / subagent 四个执行器；
   - `engine`：`HookEngine`，负责事件分派、只跑一次、后台任务管理。

   包内不依赖 textual。

接入点：

- **Agent（`agent/loop.py`、`agent/executor.py`）**：在轮次、消息、工具、压缩、Notification 各时刻调用 `HookEngine.dispatch`；处理 PreToolUse 拦截；把注入的提示词拼到补充提醒后面。
- **App（`tui/app.py`）**：在会话开始、恢复、结束时调用；处理 UserPromptSubmit 拦截在界面上的表现；退出时让 cli 收尾。
- **命令（`command/builtins.py`）**：新增 `/hooks`。
- **cli（`cli.py`）**：启动时加载 Hook，打印警告，把引擎交给 App；App 退出后触发 SessionEnd，并等待后台 Hook 结束。

## 核心数据结构

### permission.matcher

```python
class Matcher(Protocol):
    def match(self, text: str) -> bool: ...

@dataclass(frozen=True) class ExactMatcher:  value: str            # text == value
@dataclass(frozen=True) class RegexMatcher:  source: str; regex: re.Pattern[str]   # regex.search(text)
@dataclass(frozen=True) class GlobMatcher:   pattern: str; kind: GlobKind
@dataclass(frozen=True) class NotMatcher:    inner: Matcher

GlobKind = Literal["command", "path", "hook"]
# command: match_command（* 匹配任意字符）
# path:    match_path（* 不跨 /，** 跨目录，Windows 上不区分大小写）
# hook:    先把文本中的 \ 换成 /，再按 path 匹配

class MatcherError(ValueError): ...

def compile_pattern(pattern: str, kind: GlobKind) -> Matcher
    # "=x" Exact；"~x" Regex；"!x" Not(compile_pattern(x))；
    # "\=x" / "\~x" / "\!x" 是字面开头的 Glob；其它都是 Glob。
    # 空串、"!" 后为空、正则错误都抛 MatcherError（信息为中文）。

def compile_spec(spec: object, kind: GlobKind = "hook") -> Matcher
    # {type: exact|glob|regex, value: 标量} / {type: not, inner: 映射}
    # 布尔值转为 true/false，数字转为文本；其它形态抛 MatcherError。

def is_whole_safe(m: Matcher) -> bool
    # Exact，或不含通配符的 Glob：作为 allow 规则时可以直接整串覆盖一条命令。
```

### permission.rules（改造）

- `Rule` 新增 `matcher: Matcher | None = field(default=None, compare=False)`。`pattern` 保留原始文本，用于展示和去重。`parse_rule_checked(text, effect, origin) -> tuple[Rule | None, str | None]` 返回规则或失败原因；`parse_rule` 包装它，失败时返回 None。
  - 内置工具的 matcher 用 `compile_pattern(pattern, "command" if tool == "Bash" else "path")`。
  - MCP 规则用 `GlobMatcher(text, "command")`。
- `RuleSet._hits_whole`、`evaluate` 改为调用 `rule.matcher.match`；allow 的整串快速通道只对 `is_whole_safe` 的 matcher 开放，其它 matcher 必须逐段覆盖。
- `settings.load_settings` 的无效规则警告附上原因：「规则无效，已跳过：Bash(~npm (install)（正则错误：…）」。

### hook.model

```python
class Event(Enum):
    SESSION_START = "SessionStart"; SESSION_RESUME = "SessionResume"; SESSION_END = "SessionEnd"
    USER_PROMPT_SUBMIT = "UserPromptSubmit"; STOP = "Stop"; PRE_USER_MESSAGE = "PreUserMessage"
    PRE_TOOL_USE = "PreToolUse"; POST_TOOL_USE = "PostToolUse"
    PRE_COMPACT = "PreCompact"; POST_COMPACT = "PostCompact"; NOTIFICATION = "Notification"
    @property
    def blocking(self) -> bool  # PRE_TOOL_USE / USER_PROMPT_SUBMIT

class Combine(Enum): ALL_OF = "all_of"; ANY_OF = "any_of"

@dataclass(frozen=True) class Atom:      field: str; matcher: Matcher
@dataclass(frozen=True) class Condition: combine: Combine; atoms: tuple[Atom, ...]

@dataclass(frozen=True) class ShellAction:    command: str;                        type = "shell"
@dataclass(frozen=True) class PromptAction:   text: str;                           type = "prompt"
@dataclass(frozen=True) class HttpAction:     url: str; method: str; headers: tuple[tuple[str, str], ...]; body: str | None; type = "http"
@dataclass(frozen=True) class SubagentAction: agent_name: str; prompt: str;        type = "subagent"
Action = ShellAction | PromptAction | HttpAction | SubagentAction

@dataclass(frozen=True)
class HookRule:
    name: str; event: Event; action: Action; source: Path
    condition: Condition | None = None
    only_once: bool = False; is_async: bool = False; timeout: float = 30.0

@dataclass
class HookState:                 # 每个会话一份，挂在 SessionRuntime.hooks 上
    fired: set[str]              # only_once 已执行过的规则名
    prompts: list[str]           # 待注入的提示词
    ended: bool = False          # SessionEnd 是否已触发
    def take_prompts(self) -> list[str]

@dataclass
class DispatchResult:
    blocked_by: str = ""; reason: str = ""
    @property
    def blocked(self) -> bool

def field_text(payload: Mapping, path: str) -> str   # F14：缺失为 ""，bool 转 true/false，dict/list 转紧凑有序 JSON
def evaluate(cond: Condition | None, payload) -> bool
def payload_json(payload) -> str                     # F11：sort_keys、ensure_ascii=False、单行
```

### hook.loader

```python
HOOKS_FILE = "hooks.yaml"
def hook_paths(root: Path, home: Path) -> list[Path]    # [root/.mycoder/hooks.yaml, home/hooks.yaml]
def load_hooks(root: Path, home: Path) -> tuple[HookEngine, list[str]]
def parse_duration(value: object) -> float              # "500ms" / "30s" / "5m" / 数字；越界或格式错误抛 ValueError
```

- 只有存在且被读到的文件才进入 `sources`。
- 每条规则的错误信息带「文件：Hook 名（或第 N 条）：原因」，便于定位。
- HTTP 的 body 模板在加载时用 `string.Formatter().parse` 预检：字段名里不允许出现 `.`（禁止属性访问），也不允许转换符和嵌套格式。

### hook.actions

```python
@dataclass
class Outcome:
    status: Literal["ok", "blocked", "failed"]; reason: str = ""

async def run_action(rule: HookRule, payload, state: HookState, *, blocking: bool) -> Outcome
async def run_shell(action, payload_bytes, cwd, timeout, blocking) -> Outcome
async def run_http(action, payload, timeout, blocking) -> Outcome
```

- **shell**：Windows 上执行 `powershell -NoProfile -NonInteractive -Command <前缀+命令>`，前缀把输入、输出编码都设为 UTF-8；POSIX 上执行 `/bin/sh -c`，并用 `start_new_session`。
  - stdin 写入 payload JSON，工作目录是项目根。
  - 超时或被取消时，复用 bash 工具的进程树终止函数（重命名为公开的 `kill_tree`）。
- **http**：每次调用新建一个 `httpx.AsyncClient(timeout=…)`，请求结束即关闭。没有 body 时发送 JSON 和对应的 Content-Type，有 body 时渲染模板。拦截判定见 F21。
- **prompt**：把文本追加到 `state.prompts`，返回 ok。
- **subagent**：写一行日志 `[hook subagent] not yet implemented, skipped: <name>`，返回 ok。
- **日志**：`run_action` 统一记录名字、事件、类型、耗时和结果，失败原因最多 200 字符。

### hook.engine

```python
class HookEngine:
    def __init__(self, rules: Sequence[HookRule], sources: Sequence[Path], *, cwd: Path,
                 runner=run_action) -> None
    rules: tuple[HookRule, ...]; sources: tuple[Path, ...]
    def has(self, event: Event) -> bool
    async def dispatch(self, event: Event, payload: dict, state: HookState) -> DispatchResult
    def spawn(self, coro) -> asyncio.Task      # 登记的后台任务：异步规则、后台分派
    def background(self, event, payload, state) -> asyncio.Task   # 串行链：会话事件、Notification
    async def drain(self, timeout: float) -> None   # 退出时等后台任务，超时取消
```

dispatch 流程：

1. 按顺序取出 `event` 相同的规则；
2. 跳过 `state.fired` 里已有的 only_once 规则；
3. 条件不满足的跳过；
4. only_once 规则在执行前就记入 `fired`（执行失败也算执行过，且避免并发重复）；
5. 异步规则：`spawn(runner(…, blocking=False))`，接着处理下一条；
6. 同步规则：`await runner(…, blocking=event.blocking)`。结果为 blocked 且事件可拦截时，返回 `DispatchResult` 并停止处理后续规则。
7. runner 抛出的普通异常记日志后当作失败（N1）；`CancelledError` 照常向外传播（F30）。

## 模块交互

### 启动

```
cli.run
  ├─ load_hooks(cwd, home) → (engine, warnings)
  │    warnings 打印到 stderr；作为 ⚠ 提示；项目级 Hook 存在时另加安全提示（F32）
  └─ run_app(..., hooks=engine)
       └─ MyCoderApp(hooks=engine)
            └─ _activate → Agent(..., hooks=engine)；agent.session_event(SESSION_START)
```

### Agent 内各时刻

```
_run(user_text, mode, check_prompt)
  ├─ await 尚未完成的会话事件任务（SessionStart/Resume 注入的提示词要赶上第一次请求）
  ├─ check_prompt 且有 UserPromptSubmit 规则：
  │    emit PromptChecking → dispatch → 被拦截：emit PromptBlocked，TurnEnded(BLOCKED)，返回
  ├─ 每次迭代：自动压缩检查（_compact 内：PreCompact / PostCompact）
  │    → dispatch PreUserMessage → reminder = 计划提醒 + 取出的 hook 提示词 → 请求
  ├─ 有工具调用：_prepare → _hook_gate（PreToolUse，逐个串行；被拦截的调用把 error
  │    改成 [hook 名] 原因）→ _gate（权限）→ execute_batched(after=PostToolUse)
  ├─ 正常结束：commit → dispatch Stop(iterations) → end(COMPLETED)
  ├─ 请求出错：emit TurnFailed → background(Notification kind=error)
  └─ _approve：background(Notification kind=approval) → emit ApprovalRequested
```

- **fork**：子 Agent 共享同一个引擎；子 `SessionRuntime` 的 `hooks` 与父会话共用 `fired` 集合，但有自己的 `prompts`。子对话以 `fire_stop=False` 运行，`_run_fork` 在整体正常结束、结果写入主历史后触发一次 Stop。
- **payload 通用部分**：`session_id`、`cwd`、`mode` 来自 `self.runtime` 和当前模式。Agent 在 `_run`、`_run_compact`、`_run_fork` 开始时把模式记到 `self._mode`。

### App

- `_activate` 末尾和 `new_session` 新建会话后：`agent.session_event(SESSION_START)`。
- `new_session` 和 `resume_session` 切换会话前：`agent.session_event(SESSION_END)`，payload 用旧会话；切换后，resume 触发 `SESSION_RESUME`。
- `on_prompt_input_submitted` 的普通消息走 `_start_turn(text, text, check_prompt=True)`。`_consume` 收到 `PromptChecking` 后进入「待定」状态；在收到 `IterationStarted` 之前就收到 `TurnEnded` 时（被拦截或按了 Esc），移除这次的用户消息和助手视图，把文本退回输入框；如果是被拦截，再显示 `[hook 名] 原因`。
- `finish_hooks()`：退出后由 cli 调用，依次执行 `agent.end_session()`（同步分派 SessionEnd，跳过已触发过的）和 `engine.drain(5)`。

### 会话事件的分派方式

`session_event` 和 Notification 走 `engine.background`，在后台串行执行：先完成前一个，再开始下一个，保证 End 在 Start 之前；不阻塞界面。`Agent` 把未完成的会话事件任务记下来，下一轮开始时先等它们完成。

## 文件组织

```
src/mycoder/
├── permission/
│   ├── matcher.py      新增：Matcher、四种实现、compile_pattern、compile_spec、is_whole_safe
│   ├── rules.py        改：Rule.matcher、parse_rule_checked、evaluate 使用 matcher
│   └── settings.py     改：无效规则警告带原因
├── hook/
│   ├── __init__.py     导出
│   ├── model.py        Event、Condition、Action、HookRule、HookState、DispatchResult、取值与 JSON
│   ├── loader.py       hook_paths、load_hooks、parse_duration、校验
│   ├── actions.py      run_action、shell、http、prompt、subagent
│   └── engine.py       HookEngine
├── tools/bash.py       改：_kill_tree 改名为 kill_tree（保留旧名作为别名）
├── context/session.py  改：SessionRuntime.hooks = HookState()
├── agent/
│   ├── events.py       改：StopReason.BLOCKED、PromptChecking、PromptBlocked
│   ├── executor.py     改：execute_batched(after=…)
│   └── loop.py         改：hooks 参数、各时刻分派、_hook_gate、session_event、end_session
├── command/
│   ├── builtins.py     改：/hooks（LOCAL）
│   └── ui.py           改：hook_rules()、hook_sources()
├── tui/
│   ├── app.py          改：hooks 参数、会话事件、提交拦截、finish_hooks、/hooks 数据
│   └── widgets.py      改：忽略 PromptChecking / PromptBlocked；BLOCKED 不显示停止提示
└── cli.py              改：加载、警告、安全提示、run_app(hooks=)、finish_hooks
tests/
├── test_permission_matcher.py   新
├── test_hook_loader.py          新
├── test_hook_actions.py         新（真实子进程 + 本地 HTTP 服务）
├── test_hook_engine.py          新
├── test_loop_hooks.py           新
├── test_tui_hooks.py            新
└── 已有测试：permission 规则、内置命令数量、cli 等按需调整
scripts/acceptance/ch12/e2e.py   真实 deepseek
```

## 技术决策

| 决策点 | 选择 | 理由 |
|---|---|---|
| 匹配器放哪 | `permission.matcher`，hook 依赖 permission | 两边共用一套实现（N7），permission 不依赖 hook，没有循环 |
| 正则语义 | `search` | 与目标文档一致；需要整串时写 `^…$` |
| allow 与新类型 | 只有精确和无通配 glob 能整串覆盖，其它必须逐段 | 防止 `~^git` 这样的规则放行 `git x; rm y` |
| 字面前缀 | `\=`、`\~`、`\!` | 旧写法里以这三个字符开头的模式本来就匹配不到相对路径，影响极小；仍提供转义 |
| Hook 条件里的 glob | 路径语义，`\` 换成 `/` | `**/*.py` 能匹配相对路径和 Windows 绝对路径 |
| shell | 与 bash 工具一致：PowerShell / sh | 用户在 bash 工具里怎么写，Hook 里就怎么写；已实测 PowerShell 能读 UTF-8 的 stdin 并返回退出码 2 |
| 失败去向 | 日志文件 | 用户要求「只记日志」；全屏界面下写 stderr 会弄花界面 |
| 加载错误 | stderr 加 ⚠ 提示 | 与 Skill、MCP 的启动警告一致 |
| 只跑一次的状态 | `SessionRuntime.hooks`（HookState） | 换会话就是新的 runtime，自动清空，不用专门的 reset |
| 提示词注入 | `HookState.prompts`，下一次请求时取出，拼在补充提醒（计划提醒之后），外面包一层 `<system-reminder>` | 复用 ch05 的补充提醒通道，不进历史，也不进存档 |
| PreToolUse 位置 | `_prepare` 之后、`_gate` 之前，逐个串行 | 已被计划模式或白名单拒绝的调用不再浪费 Hook；早于权限检查（目标文档要求） |
| PostToolUse 位置 | 在执行器里每个结果产生后立即分派 | 下一个写工具执行前就能完成格式化 |
| 会话事件和 Notification | 后台串行分派 | 不延迟界面和审批提示；会话事件的提示词由下一轮开始时先等待来保证赶上 |
| UserPromptSubmit | 放进 Turn 的后台任务里执行 | 自动获得忙碌状态、计时、Esc 取消；界面靠 PromptChecking / PromptBlocked 处理 |
| 新的 StopReason | `BLOCKED` | 被拦截的提交既不写历史，也不显示「已取消」 |
| HTTP 客户端 | 每次调用新建一个 httpx 客户端 | Hook 调用频率低；不用管理长期连接，退出时没有遗留资源 |
| 模板 | `str.format_map`，加载时禁止属性访问和转换符 | 防止 `{x.__class__…}` 这样的属性遍历 |
| 退出收尾 | cli 在 App 退出后调用 `finish_hooks`：同步执行 SessionEnd，再最多等后台任务 5 秒 | App 已关闭，不会被界面卡住；保证一定会退出 |
