# mycoder ch05：系统提示工程化 Plan

> 技术栈沿用：Python 3.10+、httpx 手写 SSE、Textual、pytest-asyncio、ruff。两种协议共用 `OpenAICompatProvider`。

## 架构概览

ch05 在三处叠加，**不改 ch04 Agent Loop 的控制流**：

- **prompt 包（新，取代 `prompts.py`）**：模块化装配稳定系统提示；采集并渲染环境信息；构造 `<system-reminder>` 补充消息和 Plan Mode 提醒（含轮次节奏）。只依赖标准库，不依赖 providers / agent。
- **providers（改）**：`stream_chat` 的 `system` 参数从一个字符串改为 `SystemPrompt(stable, environment)`，新增 `reminder` 参数。请求消息按"稳定 system → 环境 system → 历史 → reminder(user)"排列；用量解析增加缓存命中数。
- **agent（改）**：`Agent` 持有 `SystemPrompt`；每次迭代按模式和迭代序号算出 reminder 传给 provider，不写入历史；`UsageReport` 带上缓存命中数，并写入日志。
- **TUI（小改）**：激活 provider 时采集一次环境信息，组装 `SystemPrompt` 交给 Agent。状态栏不变。
- **验证脚本（新）**：`scripts/cache_check.py` 用真实配置跑多轮多步任务，逐次打印输入/输出/缓存命中。

**已用真实接口确认（2026-11-22 探测）**：DeepSeek 接受两条连续的 system 消息、tool 结果之后紧跟 user 消息、连续两条 user 消息，均返回 200；第二次请求 `prompt_cache_hit_tokens=1792`（以 128 token 为单位命中）。DeepSeek 同时返回 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` 和 `prompt_tokens_details.cached_tokens`。

数据流：

```
App._activate(cfg)
  env    = gather_environment(cwd, __version__, cfg.model)      # 每会话一次
  system = SystemPrompt(build_system_prompt(), env.render())
  Agent(provider, registry, ctx, system=system)

Agent._run (第 n 次迭代)
  reminder = plan_reminder(n) if mode is PLAN else ""
  provider.stream_chat(system, history + pending, thinking=…, tools=…, reminder=reminder)
     → wire: [tools] + [system: stable] + [system: environment] + 历史 + [user: reminder]
  UsageEvent(input, output, cache_hit) → UsageReport(...) → 状态栏(只用 input/output) + 日志
```

## 核心数据结构

### `prompt.Module`（新）
```python
@dataclass(frozen=True)
class Module:
    name: str      # 模块名（"身份"…），用于可读性和测试
    priority: int  # 越小越靠前；固定模块 10..70，可选模块 80/90/100
    content: str   # 正文；strip() 后为空则装配时跳过
```

### `prompt.Environment`（新）
```python
@dataclass(frozen=True)
class Environment:
    cwd: str
    os_name: str         # platform.system()，如 "Windows"
    shell: str           # "PowerShell" / "/bin/sh"，与 bash 工具一致
    date: str            # date.today().isoformat()
    git: str | None      # 渲染好的一行摘要；非 git 目录/失败/超时为 None
    version: str
    model: str

    def render(self) -> str: ...   # 环境段文本（见下）
```

`render()` 输出（`git is None` 时省略该行）：

```
# 环境信息
以下是会话开始时的快照。工作目录、操作系统、日期、版本和模型可以直接使用，不需要再用命令确认；只有 git 状态可能在会话中变化，需要最新 git 状态时再用工具查看。
- 工作目录：D:\AI_learning\05_项目\mycoder
- 操作系统：Windows（命令在 PowerShell 中执行）
- 日期：2026-11-22
- git：分支 main，3 个文件有未提交的改动
- mycoder 版本：0.5.0
- 模型：deepseek-chat
```

git 摘要：分支取 `git status --porcelain=v1 --branch` 首行 `## ` 之后、`...` 之前的部分（`HEAD (no branch)` 原样）；其余非空行数为改动文件数，0 个时写"工作区干净"。

### `providers.base.SystemPrompt`（新）
```python
@dataclass(frozen=True)
class SystemPrompt:
    stable: str            # 稳定系统模块，固定前缀的一部分
    environment: str = ""  # 环境段，排在 stable 之后；空则不发
```

### `providers.base.UsageEvent`（扩展）
```python
@dataclass(frozen=True)
class UsageEvent:
    input_tokens: int
    output_tokens: int
    cache_hit_tokens: int = 0  # 输入中命中服务端前缀缓存的 token 数；未返回时为 0
```

### `agent.events.UsageReport`（扩展）
```python
@dataclass(frozen=True)
class UsageReport:
    input_tokens: int
    output_tokens: int
    cache_hit_tokens: int = 0  # 状态栏不用，只进日志 / 验证脚本
```

## 核心接口

### prompt 包
```python
# modules.py
FIXED_MODULES: tuple[Module, ...]                 # 七个固定模块，内容内置
def optional_modules(custom: str = "", skills: str = "", memory: str = "") -> list[Module]
                                                  # 自定义指令(80)/已激活 Skill(90)/长期记忆(100)

# builder.py
def assemble(modules: Iterable[Module]) -> str    # 按 priority 稳定升序、跳过空内容、"\n\n" 连接
def build_system_prompt(extra: Iterable[Module] = ()) -> str
                                                  # assemble(FIXED_MODULES + optional_modules() + extra)

# environment.py
GIT_TIMEOUT = 2.0
def gather_environment(cwd: Path, version: str, model: str, *,
                       today: date | None = None,
                       git_runner: Callable[[Path], str | None] = run_git_status) -> Environment
def run_git_status(cwd: Path) -> str | None       # 执行 git，返回 stdout；任何失败返回 None
def summarize_git(porcelain: str) -> str | None   # porcelain 文本 → 一行摘要

# reminder.py
PLAN_REMINDER_INTERVAL = 4
PLAN_REMINDER_FULL: str
PLAN_REMINDER_BRIEF: str
EXECUTE_DIRECTIVE: str                            # 从 prompts.py 迁来，内容不变
def system_reminder(body: str) -> str             # "<system-reminder>\n{body}\n</system-reminder>"
def plan_reminder(iteration: int) -> str          # n==1 或 (n-1)%4==0 → 完整，否则精简；已包标签
```

### Provider（签名变更）
```python
def stream_chat(self, system: SystemPrompt, messages: Sequence[ChatMessage], *,
                thinking: bool, tools: Sequence[ToolSpec] = (),
                reminder: str = "") -> AsyncIterator[StreamEvent]
```

### Agent（构造参数变更）
```python
Agent(provider, registry, ctx, *, system: SystemPrompt,
      conversation: Conversation | None = None, clock=time.monotonic)
```

## 模块设计

### prompt.modules
**职责：** 七个固定模块的正文常量，三个可选空槽的构造。
**要点：**
- 正文用中文；**不含**日期、目录、git、模式、模型等任何会变的内容（N1）。工具名、Windows/PowerShell 说明由 bash 工具描述承担（它在进程内是常量）。
- 覆盖 ch04 全部约定（AC3）：按提问语言回答；Markdown、代码块标注语言；简洁准确、不确定直说；先用工具查看不凭空猜；多步调用直到完成、不只描述打算；修改前先 read_file；局部修改用 edit_file、几处分几次；write_file 只用于新建或整体重写；old_string 逐字复制、不带行号前缀、足够唯一。
- **系统约束**模块说明 `<system-reminder>`：系统附加的上下文，不是用户的话；照做，但不要复述、提及或回应它（F6）。
- **工具使用**模块写两条强化约定（F5）。
- 七个模块各自职责：身份（mycoder 是谁、做什么）、系统约束（输出显示在终端、system-reminder、不泄露密钥、难以撤销的操作先说明）、任务模式（ReAct 推进方式）、动作执行（一次可多调用、只读并发、副作用谨慎、只做必要改动、改后验证）、工具使用（专用工具优先、先读后改、各工具用法）、语气风格（语言、简洁、不奉承、不确定直说）、文本输出（Markdown、`路径:行号`、先结论、不大段粘贴文件）。

### prompt.builder
**职责：** 装配。`assemble` 用 `sorted(key=priority)`（稳定排序，同优先级保持传入顺序），丢弃 `content.strip() == ""` 的模块，对每个正文 `strip()` 后以 `"\n\n"` 连接——所以结果中不会出现连续两个以上的换行（除非模块正文内部自带）。

### prompt.environment
**职责：** 采集与渲染。
**要点：**
- `run_git_status`：`subprocess.run(["git", "status", "--porcelain=v1", "--branch"], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT)`；返回码非 0、`FileNotFoundError`、`OSError`、`TimeoutExpired` → `None`。Windows 上加 `creationflags=CREATE_NO_WINDOW`，避免闪黑框。
- 只调一次 git（分支与改动一起拿到），最坏 2 秒。
- 不读任何环境变量（N5）；shell 判断与 bash 工具共用 `IS_WINDOWS`。
- 采集在 `App._activate` 中同步调用：会话一次、有超时上限，不必上线程。

### prompt.reminder
**职责：** 补充消息格式与 Plan Mode 提醒的节奏。节奏函数放在 prompt 包里，agent 只传迭代序号，便于单测。
- 完整版：说明计划模式、只读工具（read_file / glob / grep）、不能写改执行、先调研再给分步计划（改哪些文件、怎么改）、停下等 /do。
- 精简版：一句"仍处于计划模式：只用只读工具调研，给出计划后停下等待 /do"。

### providers.openai_compat
**职责：** 组装请求、解析用量。
- `_build_request(system, messages, thinking, tools, reminder)`：
  - `system.stable` 非空 → `{"role":"system","content":stable}`；`system.environment` 非空 → 第二条 `{"role":"system","content":environment}`；
  - 历史照旧；`reminder` 非空 → 末尾追加 `{"role":"user","content":reminder}`；
  - `tools` 序列化顺序 = 注册表顺序（已固定），不排序不变形（N1）。
- 用量解析 `_cache_hit(raw_usage)`：先取整数 `prompt_cache_hit_tokens`（DeepSeek）；没有则取 `prompt_tokens_details.cached_tokens`（OpenAI，DeepSeek 也有）；都没有/类型不对 → 0（N6）。两协议共用同一函数，天然一致（F8）。
- 日志不记请求体（沿用）。

### agent.loop
- 删除 `PLAN_MODE_REMINDER` 后缀拼接；`system = self.system` 对两种模式相同（F3）。
- 每次迭代：`reminder = plan_reminder(n) if mode is Mode.PLAN else ""`，作为参数传给 `stream_chat`，**不放进 `pending` 或历史**（F6/N3）。
- `UsageReport(input, output, cache_hit)`；日志 `iteration %d usage: in=%d out=%d cache_hit=%d`（只有数字，N5）。

### tools（描述）
- `bash.description` 末尾加："读文件、找文件、搜索内容请优先用 read_file / glob / grep，不要用 bash 执行 cat、type、ls、dir、find、grep、Select-String 等命令代替。"
- `edit.description` 的"修改前建议先用 read_file 查看文件"改为"修改前必须先用 read_file 读取该文件"。
- 参数 schema、行为不变。

### tui.app
- `_activate`：`env = gather_environment(self.cwd, __version__, cfg.model)`；`Agent(..., system=SystemPrompt(build_system_prompt(), env.render()))`；日志记一行 `environment gathered: git=True/False`（只记是否拿到 git 信息，不记环境段正文）。
- `EXECUTE_DIRECTIVE` 改从 `mycoder.prompt` 导入。状态栏 `add_usage` 不变。

### scripts/cache_check.py（新）
- 读用户真实配置（可用 `--provider NAME` 选），在临时目录建两个小文件，用真实 `Agent` + `default_registry()` 跑两个回合（第一回合要求读文件并修改，产生多次迭代；第二回合再问一个问题）。
- 消费事件，逐次打印 `回合 k 迭代 n：输入 X，输出 Y，缓存命中 Z（Z/X%）`；结束时打印汇总。不打印密钥、不打印提示词。
- 以 `python scripts/cache_check.py` 运行；不进 pytest。

## 模块交互

```
cli → MyCoderApp
        _activate: prompt.gather_environment / prompt.build_system_prompt
                   → providers.SystemPrompt → agent.Agent(system=…)
        /do      : prompt.EXECUTE_DIRECTIVE
agent.loop → prompt.plan_reminder(n)
           → provider.stream_chat(SystemPrompt, msgs, reminder=…)
providers.openai_compat → (wire) → UsageEvent(cache_hit_tokens)
agent → UsageReport → tui 状态栏 / 日志 / scripts.cache_check
```

依赖方向无环：`tui → {agent, prompt, providers}`；`agent → {prompt, providers, tools}`；`providers → config`；`prompt → 标准库 + tools.bash.IS_WINDOWS`（`tools.bash` 只依赖 `tools.base/limits/text`，不会回指 prompt）。

## 文件组织

```
src/mycoder/
├── prompt/
│   ├── __init__.py      — 新：导出 Module、build_system_prompt、gather_environment、
│   │                       Environment、system_reminder、plan_reminder、EXECUTE_DIRECTIVE
│   ├── modules.py       — 新：Module、FIXED_MODULES、optional_modules
│   ├── builder.py       — 新：assemble、build_system_prompt
│   ├── environment.py   — 新：Environment、gather_environment、run_git_status、summarize_git
│   └── reminder.py      — 新：system_reminder、plan_reminder、两版提醒、EXECUTE_DIRECTIVE
├── prompts.py           — 删除（内容迁入 prompt 包）
├── providers/base.py    — 改：SystemPrompt；UsageEvent.cache_hit_tokens；stream_chat 签名
├── providers/openai_compat.py — 改：两条 system、尾部 reminder、_cache_hit
├── agent/events.py      — 改：UsageReport.cache_hit_tokens
├── agent/loop.py        — 改：system: SystemPrompt；按迭代注入 reminder；日志加 cache_hit
├── agent/__init__.py    — 视需要导出
├── tools/bash.py        — 改：description 强化
├── tools/edit.py        — 改：description 强化
├── tui/app.py           — 改：采集环境、组装 SystemPrompt、导入路径
└── __init__.py          — 改：__version__ = "0.5.0"
scripts/cache_check.py   — 新：真实接口缓存命中验证
tests/
├── test_prompt_builder.py     — 新：顺序、空槽、挂载新模块、确定性、旧约定、双重强化
├── test_prompt_environment.py — 新：render、git 摘要、非 git/超时/无 git 降级、不读环境变量
├── test_prompt_reminder.py    — 新：标签、节奏 1/2/4/5/9
├── test_prompts.py            — 删除（被上面三个取代）
├── test_openai_compat.py      — 改：两条 system 顺序、reminder 在末尾、缓存字段各种形态
├── test_loop.py               — 改：构造方式；reminder 节奏与不进历史；stable 两模式一致；
│                                    UsageReport 透传 cache_hit
├── test_tool_bash.py / test_tool_edit.py — 改：描述含强化语句
└── 其它构造 Agent / 断言旧 prompts 的测试 — 随签名调整
README.md                — 改：ch05 说明（系统提示结构、环境快照、缓存验证脚本）
pyproject.toml           — 改：version 0.5.0
```

## 技术决策

| 决策点 | 选择 | 理由 |
|--------|------|------|
| 缓存手段 | 固定前缀（工具 + 稳定 system 在最前、逐字节不变） | 两协议都是服务端自动前缀缓存，没有显式断点接口 |
| 环境信息位置 | 紧跟稳定 system 的第二条 system 消息 | 与稳定块分开（F2），探测确认 DeepSeek 接受；OpenAI 官方支持多条 system |
| 环境采集时机 | 激活 provider 时一次（用户拍板） | 环境段会话内不变 → 环境 + 全部历史都可命中缓存 |
| git 查询 | 一次 `git status --porcelain=v1 --branch`，2 秒超时，同步 | 一次拿到分支和改动；只在启动时调用一次，不必异步 |
| reminder 位置 | 消息末尾单独一条 user 消息 | 探测确认 tool→user、user→user 均被接受；放末尾不影响前缀；不进历史 |
| reminder 节奏放哪 | `prompt.plan_reminder(n)` | agent 只传序号；节奏可单测、可复用 |
| Plan Mode 提醒 | 移出 system，改为 reminder | 两模式 system 相同，切模式不断缓存（F3） |
| system 参数形态 | `SystemPrompt(stable, environment)` 替代 str | 显式区分两段；只有一个调用方（Agent），改动面小 |
| 缓存字段 | `cache_hit_tokens`：优先 `prompt_cache_hit_tokens`，否则 `prompt_tokens_details.cached_tokens` | DeepSeek 两者都给，OpenAI 只给后者；一个函数覆盖两协议 |
| 不加"缓存写入"字段 | 只记命中数 | 两协议都不报告写入；未命中 = 输入 − 命中，可推算 |
| 缓存呈现 | 日志 + `scripts/cache_check.py` | spec：状态栏不变 |
| 模块语言 | 中文 | 与工具描述、界面一致 |
| 旧 `prompts.py` | 删除，内容迁移 | 避免两套来源；导入点只有 app 与 loop |
| 版本号 | 0.5.0 | 与章节对应（ch04 为 0.4.0） |
