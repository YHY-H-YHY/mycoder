# ch09 项目记忆与会话持久化 Plan

## 架构概览

在 ch08 之上新增三个包、改动六处已有模块：

- **`mycoder.instructions`**（新模块）：三层 `MYCODER.md` 加载与 `@include` 展开，产出「自定义指令」槽位的文本。纯函数，无状态。
- **`mycoder.session`**（新包）：会话存档。`codec` 负责消息 ⇄ JSONL 行的转换；`writer` 负责追加写（锁 + fsync）；`loader` 负责读取、坏行跳过、修复孤立调用、时间跨度提醒；`listing` 负责 `/resume` 列表；`cleanup` 负责过期清理。不依赖 TUI 与 Agent。
- **`mycoder.memory`**（新包）：自动笔记。`types` 定义笔记类型与操作；`store` 管一级（项目或用户）memory 目录的文件与索引；`prompts` 是记忆更新的提示词与 JSON 解析；`manager` 编排两级索引的渲染与一次异步更新。
- **`conversation.Conversation`**（改）：构造时可注入 `on_commit` / `on_replace` 回调，存档由此接入；可用初始历史构造（恢复）。
- **`prompt.builder`**（改）：`build_system_prompt` 增加 `instructions` / `memory` 两个关键字参数，填入已有的 80 / 100 槽位。
- **`context.session`**（改）：会话 id 新格式、`parse_session_time`、`SessionRuntime.turns_completed`。
- **`agent.loop.Agent`**（改）：一轮正常结束后计数并按条件在后台发起记忆更新；索引变化时刷新系统提示；`start_compact` 可指定触发方式；提供「现在是否该压缩」的判断供恢复使用。
- **`tui`**（改 + 新）：`/resume` 命令；`resume.ResumeScreen` 列表界面；`resume.render_history` 把历史重绘成对话区组件；`app` 负责存档写入器的生命周期、恢复流程、忙碌时的 `/resume` 提示、退出时等待记忆更新。
- **`cli`**（改）：启动时加载指令、创建记忆管理器、后台清理过期会话，把它们交给 App。

依赖方向（无环）：`instructions`、`session.codec/loader/listing/cleanup` 只依赖 `providers.base` / `context.session`；`memory` 依赖 `providers.base`；`agent` 依赖 `memory`；`tui` 依赖以上全部；`cli` 组装。

## 核心数据结构

### 会话存档行（JSONL）

```jsonc
{"role":"user","content":"你好","ts":1764052800,"model":"deepseek-chat"}   // 第一行带 model
{"role":"assistant","content":"","tool_calls":[{"id":"c1","name":"read_file","arguments":"{\"path\":\"a.py\"}"}],"reasoning":"...","ts":1764052803}
{"role":"tool","tool_results":[{"tool_call_id":"c1","content":"..."}],"ts":1764052803}
{"role":"assistant","content":"读完了","ts":1764052806}
{"type":"compact","ts":1764053000}                                       // 压缩标记，其后是新历史
```

连续的 tool 消息合为一行（`tool_results` 数组）；读取时展开回多条 `ChatMessage("tool", content, tool_call_id=...)`。`content` 为空串时也写出；`tool_calls`/`reasoning`/`tool_results` 为空时不写。

### session.codec

```python
def encode(messages: Sequence[ChatMessage], ts: int) -> list[dict]   # 一段消息 -> 若干行
def decode(entries: Iterable[dict]) -> list[ChatMessage]             # 行 -> 消息；未知/残缺行跳过
COMPACT_TYPE = "compact"
```

### session.writer.SessionWriter

```python
class SessionWriter:
    def __init__(self, path: Path, model: str, clock: Callable[[], float] = time.time) -> None
    path: Path
    def append(self, messages: Sequence[ChatMessage]) -> None      # Conversation.on_commit
    def compacted(self, messages: Sequence[ChatMessage]) -> None   # Conversation.on_replace：标记 + 全部
    def close(self) -> None
    def __enter__/__exit__
```

- 第一次写入时才 `mkdir(parents=True)` 并以二进制追加模式打开；打开时文件为空则下一行带 `model`。
- 一把 `threading.Lock` 包住「序列化好的整段字节 → write → flush → fsync」，一段消息一次写入，行不交错。
- `OSError` 记日志（只记异常类型与行数）后吞掉；`close()` 幂等。

### session.loader

```python
@dataclass
class LoadedSession:
    session_id: str
    messages: list[ChatMessage]   # 修复后的历史
    last_ts: int | None           # 最后一条有效消息行的 ts
    bad_lines: int
    repaired: bool                # 截掉了孤立调用 / 补了说明

def read_entries(path: Path) -> tuple[list[dict], int]     # 最后一个 compact 之后的行、坏行数
def repair(messages: list[ChatMessage]) -> tuple[list[ChatMessage], bool]
def load_session(session_dir: Path) -> LoadedSession
def gap_messages(last_ts: int | None, now: float) -> list[ChatMessage]   # >6h: [user 提醒, assistant 确认]
def format_duration(seconds: float) -> str                 # "2 天 3 小时" / "7 小时 5 分钟"
INTERRUPTED_NOTE = "（上次会话在工具调用完成前中断，未完成的调用已丢弃。）"
GAP_SECONDS = 6 * 3600
```

`repair`：从头扫描，遇到「带 tool_calls 的 assistant 后面没有紧跟覆盖全部调用 id 的 tool 消息」或「前面没有调用的 tool 消息」时，从该处截断到结尾；截断后若以 user 结尾，追加 `assistant(INTERRUPTED_NOTE)`。

### session.listing

```python
@dataclass(frozen=True)
class SessionInfo:
    session_id: str
    directory: Path
    title: str          # 第一条用户消息，一行，≤50 字符（含「…」）
    model: str
    size: int           # conversation.jsonl 字节数
    modified: float     # mtime

def list_sessions(sessions_dir: Path, exclude: str | None = None) -> list[SessionInfo]
def make_title(text: str, limit: int = 50) -> str
def relative_time(seconds: float) -> str   # 刚刚 / N 分钟前 / N 小时前 / N 天前
def format_size(n: int) -> str             # 512 B / 1.3 KB / 2.0 MB
```

### session.cleanup

```python
def clean_expired(sessions_dir: Path, now: datetime | None = None,
                  max_age: timedelta = timedelta(days=30)) -> int   # 删除的目录数
```

### context.session（改）

```python
SESSION_ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{4}$")
def new_session_id(now: datetime | None = None) -> str          # "20261125-143022-a1b2"
def parse_session_time(session_id: str) -> datetime | None      # 旧格式/非法 -> None
class SessionRuntime: ... turns_completed: int = 0               # 新字段
```

### instructions

```python
INSTRUCTIONS_FILE = "MYCODER.md"
MAX_INCLUDE_DEPTH = 5
HEADER = "以下是项目与用户的自定义指令，排在前面的优先级更高，冲突时以前面的为准。"
def instruction_sources(root: Path, home: Path) -> list[tuple[Path, Path]]   # (文件, 根边界) 按优先级
def load_instructions(root: Path, home: Path) -> str     # 全无内容时返回 ""
def expand_file(path: Path, boundary: Path, depth: int = 0,
                chain: frozenset[str] = frozenset()) -> str
```

`home` 是 `~/.mycoder`（`paths.mycoder_home()`），用户级文件的边界就是它。

### memory.types

```python
class NoteType(str, Enum): USER_PREFERENCE, CORRECTION_FEEDBACK, PROJECT_KNOWLEDGE, REFERENCE_MATERIAL
class Level(str, Enum): PROJECT = "project"; USER = "user"

@dataclass(frozen=True)
class UpdateAction:
    action: str            # create / update / delete
    level: Level
    type: NoteType | None = None
    title: str = ""
    slug: str = ""
    description: str = ""
    content: str = ""
    filename: str = ""

FILENAME_RE = re.compile(r"^(user_preference|correction_feedback|project_knowledge|reference_material)_[a-z0-9_]+\.md$")
SLUG_RE = re.compile(r"^[a-z0-9_]+$")
```

### memory.store.MemoryStore

```python
class MemoryStore:
    INDEX = "MEMORY.md"
    def __init__(self, directory: Path) -> None     # threading.Lock
    directory: Path
    def load_index(self) -> str                     # 不存在 -> ""
    def apply(self, actions: Sequence[UpdateAction], now: datetime) -> int   # 实际生效的操作数
    def read_note(self, filename: str) -> tuple[dict, str] | None           # (frontmatter, 正文)
```

笔记文件：`---\n<yaml.safe_dump(type,title,created,updated)>---\n<content>\n`。索引行：`- [<type>] [<title>](<filename>) — <description>`，按 `](<filename>)` 定位行。文件与索引都先写临时文件再 `os.replace`。

### memory.manager.MemoryManager

```python
INDEX_MAX_BYTES = 25 * 1024
INDEX_MAX_LINES = 200
TRUNCATED = "(index truncated)"

class MemoryManager:
    def __init__(self, project_dir: Path, user_dir: Path) -> None   # asyncio.Lock
    stores: dict[Level, MemoryStore]
    def render_index(self) -> str              # 长期记忆槽位文本；两级都空 -> ""
    async def update(self, provider: Provider, messages: Sequence[ChatMessage]) -> bool
        # 串行；请求不带工具、不开思考；返回「索引是否变化」；任何异常记日志后返回 False
```

### memory.prompts

```python
MEMORY_SYSTEM: str                 # 角色与规则（四类、两级、去重、索引上限、只输出 JSON）
def build_request(indexes: dict[Level, str], messages: Sequence[ChatMessage]) -> str
def render_turns(messages: Sequence[ChatMessage], result_limit: int = 500) -> str
def parse_actions(text: str) -> list[UpdateAction]   # 去代码块，取第一个 '[' 到最后一个 ']'；不合法 -> MemoryParseError
MEMORY_KEYWORDS = ("记住", "记忆", "别忘", "remember", "memo")
def has_memory_signal(text: str) -> bool
```

### Conversation（改）

```python
class Conversation:
    def __init__(self, history: Sequence[ChatMessage] = (), *,
                 on_commit: Callable[[list[ChatMessage]], None] | None = None,
                 on_replace: Callable[[list[ChatMessage]], None] | None = None) -> None
    def commit(self, messages) -> None        # extend 后调用 on_commit(list(messages))
    def replace(self, messages) -> None       # 替换后调用 on_replace(list(self.history))
    def append_unsaved(self, messages) -> None  # 只进内存（时间跨度提醒）
```

回调异常被捕获并记日志，不影响历史（N5）。初始 `history` 不触发回调。

### Agent（改）

```python
Agent(..., memory: MemoryManager | None = None, instructions: str = "")
agent.start_compact(mode, trigger=Trigger.MANUAL) -> Turn
agent.needs_compaction(mode) -> bool             # 估算 >= 阈值（恢复时用）
agent.memory_tasks: set[asyncio.Task]            # 进行中的记忆更新
async agent.wait_memory(timeout: float) -> None  # 退出时等待
```

`_run` 中记录本轮提交的全部消息；正常结束（COMPLETED）时 `runtime.turns_completed += 1`，本轮消息进入「待记忆」缓冲（最多保留 5 轮）；若 `turns_completed % 5 == 0` 或本轮用户文本含关键词，则取出缓冲、清空，`asyncio.create_task(self._remember(msgs))`。`_remember` 调 `memory.update`，返回 True 时 `self.system = replace(self.system, stable=build_system_prompt(instructions=..., memory=memory.render_index()))`。

### prompt.builder（改）

```python
def build_system_prompt(extra: Iterable[Module] = (), *, instructions: str = "", memory: str = "") -> str
```

### TUI

```python
# tui/commands.py
Command(..., busy_message: str | None = None)     # 忙碌时也处理：显示该提示
Command("resume", "恢复历史会话：列出之前的会话，选择后接着聊", False, _resume, busy_message="请等待当前任务完成")

# tui/resume.py
class ResumeScreen(Screen[SessionInfo | None])     # 标题 + Input(过滤) + OptionList；Esc -> None
def option_text(info: SessionInfo, now: float) -> str   # "标题 · 3 小时前 · deepseek-chat · 1.3 KB"
def filter_sessions(sessions, query) -> list[SessionInfo]
def render_history(messages, registry, limit=200) -> list[Widget]

# tui/widgets.py
class HistoryAssistant(Vertical)                    # 静态的助手消息：文字段 + 已完成的工具行

# tui/app.py
MyCoderApp(..., instructions: str = "", memory: MemoryManager | None = None, persist_sessions: bool = False)
app.run_resume() / app.resume_session(info) / app.wait_background(timeout)
```

## 模块设计

### instructions
**职责：** F1–F8。按 `instruction_sources` 顺序展开每个存在的顶层文件；结果非空的段用空行拼接，前置 `HEADER`。
**展开：** `expand_file` 读字节 → 前 512 字节含 NUL 返回二进制注释 → `utf-8-sig` 解码（失败返回不可读注释）→ 逐行，匹配 `^\s*@include\s+(.+?)\s*$` 的行：目标 = 当前文件目录 / 路径（去掉引号）；依次检查 深度（depth+1 > 5）→ 真实路径 `os.path.realpath` → 链上已有（环路）→ 是否在边界内（`normcase` 后 `commonpath`）→ 不存在则空 → 递归。注释中的路径用 `@include` 里写的原文。
**依赖：** 标准库。

### session
**职责：** F9–F15、F17–F18、F20-1~3、F23–F24。
- `writer` 由 App 创建并作为 Conversation 的回调；`Agent._compact` 走 `Conversation.replace`，压缩标记自然写入（F13）。
- `loader.load_session` = `read_entries` → `decode` → `repair`；`repaired` 为真时由 App 用新写入器 `compacted()` 写回（F20-2）。
- `listing` 每个目录只读到第一条 user 行；`cleanup` 用 `parse_session_time`，非新格式跳过。
**依赖：** `providers.base`（ChatMessage/ToolCall）、`context.session`。

### memory
**职责：** F25–F35。`render_index` 组装：引导语（需要细节用 read_file 读 `<目录>/<文件名>`；记忆可能过时）、`## 项目记忆（<目录>）` + 索引、`## 用户记忆（<目录>）` + 索引；超 200 行或 25KB（UTF-8）时在行边界截断并加 `(index truncated)`。`update`：`async with lock` → 读两级索引 → `provider.stream_chat(SystemPrompt(MEMORY_SYSTEM), [user 请求], thinking=False, tools=())` 收集文字 → `parse_actions` → 按 level 分组 `asyncio.to_thread(store.apply, ...)` → 比较前后索引。
**依赖：** `providers.base`、`providers.errors`、PyYAML。

### agent
**职责：** F30、F31（取消息）、F34、F35、F20-4（`needs_compaction`、`start_compact(trigger)`）。记忆任务的异常在 `_remember` 内全部吞掉记日志；任务集合用 done 回调移除。

### tui
**职责：** F16、F19、F21、F22，以及存档写入器生命周期。
- `_activate`：`persist_sessions` 为真时创建 `SessionWriter(runtime.session_dir / "conversation.jsonl", cfg.model)`，用它构造 `Conversation(on_commit=writer.append, on_replace=writer.compacted)` 交给 Agent；系统提示用 `build_system_prompt(instructions=..., memory=memory.render_index())`。
- 输入处理：忙碌时若是带 `busy_message` 的命令，显示提示（文字不退回）；其它照旧退回。
- `run_resume`：`list_sessions(sessions_root(cwd), exclude=当前 id)`；为空提示「没有可恢复的历史会话」；否则 `push_screen(ResumeScreen(...), callback=self.resume_session)`。
- `resume_session(info)`：`load_session` → 关闭旧写入器 → 新写入器指向被恢复文件（`repaired` 时 `compacted(messages)`）→ 新 `SessionRuntime(cwd, info.session_id)` → `Conversation(messages, 回调)` → `append_unsaved(gap_messages(...))` → 换掉 agent 的 conversation/runtime → 清空对话区（保留 Banner、ReadyLine）并挂载 `render_history` → 提示「已恢复会话 <id>，共 N 条消息」→ `agent.needs_compaction(mode)` 时 `_launch(None, start_compact(mode, Trigger.AUTO))`（不显示用户消息）。任何异常：提示「恢复失败：<原因>」，当前会话保持不变。
- `on_unmount` 关闭写入器；`wait_background(timeout)` 等待记忆任务。
- `ResumeScreen`：Input 获得焦点；`Input.Changed` 重建选项；上下键转给 OptionList；`Input.Submitted` 选中高亮项；`OptionList.OptionSelected` dismiss；Esc dismiss(None)。模态 Screen 期间主界面收不到输入，满足「列表期间不能发起新轮次」。

### cli
**职责：** F36。`run()`：配置 → `load_instructions(cwd, paths.mycoder_home())` → `MemoryManager(paths.project_memory_dir(cwd), paths.user_memory_dir())` → `run_app(..., root=cwd, instructions=..., memory=...)`。`run_app`：`root` 非空时 `asyncio.create_task(asyncio.to_thread(clean_expired, sessions_root(root)))`；App 结束后若有进行中的记忆更新，stderr 打印「正在保存记忆…」并最多等 15 秒；最后等清理任务结束。

## 模块交互

### 启动

```
cli.run
  ├─ load_config
  ├─ load_instructions(cwd, ~/.mycoder) ─────────────── instructions_text
  ├─ MemoryManager(cwd/.mycoder/memory, ~/.mycoder/memory)
  └─ run_app(config, mcp, root=cwd, instructions, memory)
       ├─ create_task(to_thread(clean_expired, cwd/.mycoder/sessions))   # 不等待
       ├─ McpManager.start
       └─ MyCoderApp(config, ..., instructions, memory, persist_sessions=True).run_async()
            └─ _activate(provider cfg)
                 ├─ SessionRuntime(cwd)                       # 新格式 id
                 ├─ SessionWriter(session_dir/conversation.jsonl, model)   # 懒创建
                 ├─ Conversation(on_commit=writer.append, on_replace=writer.compacted)
                 └─ Agent(provider, ..., system=SystemPrompt(build_system_prompt(
                          instructions=..., memory=memory.render_index()), env),
                          conversation, runtime, memory, instructions)
```

### 一轮对话与写入

```
Agent._run
  ├─ (工具批次) conversation.commit([assistant+calls, tool...]) → writer.append → 2 行
  ├─ (自动压缩) conversation.replace(new) → writer.compacted → compact 行 + N 行
  └─ (结束) conversation.commit([user?, assistant]) → writer.append
       └─ COMPLETED: turns_completed += 1; 缓冲本轮消息
            └─ 第 5k 轮 或 has_memory_signal(user_text):
                 create_task(_remember(缓冲消息))
                    └─ memory.update(provider, msgs) → True → agent.system 换新索引
```

### /resume

```
输入 /resume ── 忙碌? ── 是 → 提示「请等待当前任务完成」
                 └ 否 → list_sessions → 空? 提示 : push ResumeScreen
ResumeScreen: 输入过滤 / ↑↓ / Enter → info ; Esc → None
resume_session(info):
  load_session(dir) → (messages, last_ts, repaired)
  旧 writer.close(); 新 writer(dir/conversation.jsonl); repaired → writer.compacted(messages)
  runtime = SessionRuntime(cwd, info.session_id)
  conv = Conversation(messages, on_commit, on_replace); conv.append_unsaved(gap_messages)
  agent.conversation, agent.runtime = conv, runtime
  清空对话区 → render_history → 「已恢复会话 <id>，共 N 条消息」
  agent.needs_compaction → start_compact(mode, AUTO)  （压缩写入 compact 标记）
```

## 文件组织

```
src/mycoder/
├── instructions.py          — 三层 MYCODER.md、@include 展开
├── session/
│   ├── __init__.py          — 导出
│   ├── codec.py             — ChatMessage ⇄ JSONL 行
│   ├── writer.py            — SessionWriter
│   ├── loader.py            — read_entries / repair / load_session / gap_messages
│   ├── listing.py           — SessionInfo / list_sessions / 格式化
│   └── cleanup.py           — clean_expired
├── memory/
│   ├── __init__.py
│   ├── types.py             — NoteType / Level / UpdateAction / 文件名校验
│   ├── store.py             — MemoryStore
│   ├── prompts.py           — 提示词、请求组装、JSON 解析、关键词
│   └── manager.py           — MemoryManager
├── context/session.py       — 新 id 格式、parse_session_time、turns_completed
├── conversation.py          — 回调、初始历史、append_unsaved
├── prompt/builder.py        — build_system_prompt(instructions=, memory=)
├── agent/loop.py            — 记忆触发、系统提示刷新、needs_compaction、start_compact(trigger)
├── paths.py                 — instruction / memory 路径
├── tui/commands.py          — /resume、busy_message
├── tui/resume.py            — ResumeScreen、render_history、过滤与显示文本
├── tui/widgets.py           — HistoryAssistant、READY_TEXT 加 /resume
├── tui/app.py / app.tcss    — 写入器、恢复流程、忙碌提示、等待记忆
└── cli.py                   — 启动串联、后台清理、退出等待

tests/
├── test_instructions.py
├── test_session_store.py    — codec / writer / loader / repair / gap
├── test_session_listing.py  — listing / cleanup / 格式化
├── test_memory.py           — store / prompts / manager
├── test_loop_memory.py      — Agent 记忆触发、系统提示刷新、needs_compaction
├── test_tui_resume.py       — /resume 列表、过滤、Esc、忙碌提示、恢复重绘、追加写
├── test_conversation.py     — 回调
└── （修改）test_context_session.py、test_prompt_builder.py、test_mcp_integration.py、test_tui_commands.py
scripts/acceptance/ch09/     — 真机端到端脚本
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 写入粒度 | 按 Conversation 提交的「段」写，一段一次 write+fsync | mycoder 只提交完整配对片段；按段写天然不会出现半个工具批次，崩溃只丢未完成的轮次或最后半行 |
| tool 消息格式 | 同一批结果合为一行 `tool_results` | 与目标格式一致；内存模型仍是一条结果一条消息，codec 负责展开 |
| 文件创建 | 第一次写入才建目录与文件 | 延续 ch08「按需创建」；测试里用不存在的 cwd 也不会落盘 |
| 存档开关 | App 的 `persist_sessions`（cli 传 True，测试默认 False） | 既有 700+ 测试不写磁盘；需要时显式开启 |
| 修复后的存档 | 有修复才以「compact 标记 + 新历史」写回 | 保持「文件最后一个标记之后 = 内存历史」，以后再恢复不会遇到中间的孤立调用 |
| 时间跨度提醒 | user 提醒 + assistant 确认，只进内存 | 保持 user/assistant 交替；提醒是一次性的，写入文件会在以后恢复时变成过时信息 |
| 恢复时压缩 | 复用 `start_compact`，触发方式 AUTO，作为无用户消息的轮次显示 | 与 ch08 的提示、取消、熔断行为一致，不另写一套 |
| 恢复 UI | 模态 Screen（Input + OptionList） | 与供应商选择界面同一模式；模态天然阻止新轮次 |
| 恢复显示 | 清空并重绘最近 200 条 | 用户选择；上限避免超长会话挂载过多组件 |
| 会话 id 时间 | 本地时间 | 目标要求；清理按本地时间比较，夏令时最多偏差 1 小时，对 30 天无影响 |
| 记忆更新输入 | 自上次更新以来最多 5 轮 | 「每 5 轮」触发时只看最后一轮会漏掉前 4 轮；缓冲 5 轮覆盖整个周期 |
| 记忆注入刷新 | 索引变化才重建系统提示 | 目标要求更新后注入；只在变化时换，平时前缀缓存不受影响 |
| 记忆索引行 | `- [type] [title](filename) — desc` | 带文件名，模型能直接 read_file；程序按文件名定位行做 update/delete |
| 文件名安全 | 正则校验 `<type>_<slug>.md` | 模型输出不可信，杜绝 `../` 等写出 memory 目录 |
| frontmatter | 写用 `yaml.safe_dump`，读用 `yaml.safe_load` | 已有 PyYAML 依赖，不新增库 |
| 并发模型 | 存档 `threading.Lock`；记忆 `asyncio.Lock` 串行 + 文件写入 `to_thread` | 写入发生在事件循环内且很小；记忆文件写入放线程避免阻塞 UI |
| 退出时 | 最多等 15 秒让进行中的记忆更新完成 | 「记住…」后立刻 /exit 也不丢笔记 |
| 指令加载位置 | `cli` 启动时一次，传入 App | 目标要求进程生命周期内不变；App 测试可直接传字符串 |
