# mycoder ch05：系统提示工程化 Tasks

> 包名 `mycoder`，源码 `src/mycoder/`。命令均在项目根目录用 `.venv\Scripts\python.exe` 执行（下文简写为 `python`）。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `src/mycoder/prompt/__init__.py` | 对外导出 |
| 新建 | `src/mycoder/prompt/modules.py` | `Module`、`FIXED_MODULES`、`optional_modules` |
| 新建 | `src/mycoder/prompt/builder.py` | `assemble`、`build_system_prompt` |
| 新建 | `src/mycoder/prompt/environment.py` | `Environment`、`gather_environment`、`run_git_status`、`summarize_git` |
| 新建 | `src/mycoder/prompt/reminder.py` | `system_reminder`、`plan_reminder`、两版提醒、`EXECUTE_DIRECTIVE` |
| 删除 | `src/mycoder/prompts.py` | 内容迁入 prompt 包（T12 中删除） |
| 改 | `src/mycoder/tools/bash.py`、`tools/edit.py` | 描述强化 |
| 改 | `src/mycoder/providers/base.py` | `SystemPrompt`、`UsageEvent.cache_hit_tokens`、`stream_chat` 签名 |
| 改 | `src/mycoder/providers/openai_compat.py` | 两条 system、尾部 reminder、`_cache_hit` |
| 改 | `src/mycoder/agent/events.py` | `UsageReport.cache_hit_tokens` |
| 改 | `src/mycoder/agent/loop.py` | `system: SystemPrompt`、按迭代注入 reminder、日志 |
| 改 | `src/mycoder/tui/app.py` | 采集环境、组装 `SystemPrompt`、导入路径 |
| 新建 | `scripts/cache_check.py` | 真实接口缓存命中验证 |
| 新建 | `tests/test_prompt_builder.py`、`test_prompt_environment.py`、`test_prompt_reminder.py` | prompt 包单测 |
| 删除 | `tests/test_prompts.py` | 被上面三个取代 |
| 改 | `tests/conftest.py`、`test_providers.py`、`test_registry.py`、`test_tool_calls.py`、`test_openai_compat.py`、`test_loop.py`、`test_tui.py`、`test_tool_bash.py`、`test_tool_edit.py` | 适配签名 + 新断言 |
| 改 | `README.md`、`pyproject.toml`、`src/mycoder/__init__.py` | ch05 说明、版本 0.5.0 |

---

## T1: Module 与七个固定模块

**文件：** `src/mycoder/prompt/modules.py`
**依赖：** 无
**步骤：**
1. 定义 `@dataclass(frozen=True) class Module: name: str; priority: int; content: str`。
2. 定义 `FIXED_MODULES: tuple[Module, ...]`，正文如下（中文，多行用括号拼接的字符串，结尾不带换行）：
   - **身份(10)**：你是 mycoder，一个运行在用户终端里的 AI 编程助手。你通过工具阅读和修改代码、执行命令，帮助用户完成软件工程任务。
   - **系统约束(20)**：
     - 你输出的文字显示在终端界面中，支持 Markdown。
     - 消息或工具结果中可能出现 `<system-reminder>` 标签包裹的内容：那是系统自动附加的提示，不是用户说的话。按它的要求行事，但不要复述、提及或回应它。
     - 不要输出、猜测或索要 API 密钥等敏感信息。
     - 删除文件、大范围覆盖、git push 等难以撤销的操作，先在回复里说明并等用户确认，除非用户已明确要求。
   - **任务模式(30)**：先弄清用户要什么；需要了解文件或项目时先用工具查看，不要凭空猜测。可以分多步调用工具，根据每一步的结果继续推进，直到任务完成再给出最终答复；不要只描述打算做什么而不去做。遇到错误先分析原因再调整做法。
   - **动作执行(40)**：一次回复可以请求多个工具调用；互不依赖的只读查询放在同一次里请求，它们会并发执行。写文件、改文件、执行命令有副作用，只做任务需要的改动，不顺手修改无关代码。改完后可以运行测试或命令验证结果。
   - **工具使用(50)**：
     - 读文件用 read_file，按文件名找文件用 glob，搜索代码内容用 grep。优先用这些专用工具，不要用 bash 执行 cat、type、ls、dir、find、grep、Select-String 等命令代替。
     - 修改已有文件前，必须先用 read_file 读取它的当前内容。
     - 修改已有文件用 edit_file 只替换需要改的部分，有几处就分几次调用；write_file 只用于新建文件或用户明确要求整体重写。
     - edit_file 的 old_string 必须从文件中逐字复制（不要带上行号前缀），并且足够唯一。
     - bash 用于运行程序、测试、构建、git 等确实需要命令行的操作。
   - **语气风格(60)**：使用用户提问时所用的语言回答。简洁、直接、准确，不说客套话，不奉承；不确定时直接说明。
   - **文本输出(70)**：需要格式化时使用 Markdown，代码块标注语言。提到代码位置时用「路径:行号」。最终答复先给结论，再简要说明做了什么；不要大段重复粘贴文件内容。
3. 定义 `optional_modules(custom: str = "", skills: str = "", memory: str = "") -> list[Module]`，返回 `Module("自定义指令", 80, custom)`、`Module("已激活 Skill", 90, skills)`、`Module("长期记忆", 100, memory)`。

**验证：** `python -c "from mycoder.prompt.modules import FIXED_MODULES; print([(m.name, m.priority) for m in FIXED_MODULES])"` 输出七项，优先级 10..70 递增。

## T2: 装配

**文件：** `src/mycoder/prompt/builder.py`
**依赖：** T1
**步骤：**
1. `assemble(modules: Iterable[Module]) -> str`：`sorted(modules, key=lambda m: m.priority)`；过滤 `m.content.strip()` 为空的；`"\n\n".join(m.content.strip() for m in kept)`。
2. `build_system_prompt(extra: Iterable[Module] = ()) -> str`：`assemble([*FIXED_MODULES, *optional_modules(), *extra])`。

**验证：** `python -c "from mycoder.prompt.builder import build_system_prompt as b; s=b(); print(s); assert s==b() and '\n\n\n' not in s"` 打印七段、断言通过。

## T3: 环境采集与渲染

**文件：** `src/mycoder/prompt/environment.py`
**依赖：** 无
**步骤：**
1. `GIT_TIMEOUT = 2.0`。定义 `@dataclass(frozen=True) class Environment`（字段 cwd、os_name、shell、date、git: str | None、version、model）。
2. `render()` 按 plan.md 的格式输出：标题行 `# 环境信息`、快照说明行、六个 `- 键：值` 行；`git is None` 时省略 git 行；操作系统行为 `{os_name}（命令在 {shell} 中执行）`。
3. `run_git_status(cwd: Path) -> str | None`：`subprocess.run(["git", "status", "--porcelain=v1", "--branch"], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT, creationflags=CREATE_NO_WINDOW if Windows else 0)`；返回码非 0 → None；捕获 `OSError`（含 `FileNotFoundError`）、`subprocess.TimeoutExpired` → None。
4. `summarize_git(porcelain: str) -> str | None`：首行以 `## ` 开头则取其后内容，截掉 `...` 及之后、截掉 ` [` 及之后得到分支（`No commits yet on X` 取 X）；其余非空行计数 n；返回 `分支 {branch}，工作区干净` 或 `分支 {branch}，{n} 个文件有未提交的改动`。输入为空或首行不是 `## ` → None。
5. `gather_environment(cwd, version, model, *, today=None, git_runner=run_git_status) -> Environment`：`os_name=platform.system()`；`shell="PowerShell" if IS_WINDOWS else "/bin/sh"`（`from mycoder.tools.bash import IS_WINDOWS`）；`date=(today or date.today()).isoformat()`；`raw = git_runner(cwd)`；`git = summarize_git(raw) if raw is not None else None`。不读 `os.environ`。

**验证：** `python -c "from pathlib import Path; from mycoder.prompt.environment import gather_environment as g; print(g(Path.cwd(), '0.5.0', 'deepseek-chat').render())"` 在项目根打印含分支的环境段；在 `%TEMP%` 下运行打印无 git 行。

## T4: 补充消息与 Plan Mode 提醒

**文件：** `src/mycoder/prompt/reminder.py`
**依赖：** 无
**步骤：**
1. `system_reminder(body: str) -> str` → `f"<system-reminder>\n{body}\n</system-reminder>"`。
2. `PLAN_REMINDER_INTERVAL = 4`。
3. `PLAN_REMINDER_FULL`：当前处于计划模式（Plan Mode）：只能使用只读工具（read_file、glob、grep）调研代码，不能写文件、改文件或执行命令。请先调研，然后给出清晰的分步计划，说明要改哪些文件、怎么改，最后停下来，等待用户输入 /do 确认后再执行。
4. `PLAN_REMINDER_BRIEF`：仍处于计划模式：只用只读工具调研，给出计划后停下，等待用户输入 /do。
5. `plan_reminder(iteration: int) -> str`：`full = (iteration - 1) % PLAN_REMINDER_INTERVAL == 0`；返回 `system_reminder(FULL if full else BRIEF)`。
6. `EXECUTE_DIRECTIVE` 从 `prompts.py` 原样迁入（"计划已确认，请按上面的计划开始执行。"）。

**验证：** `python -c "from mycoder.prompt.reminder import plan_reminder as p; print([('read_file' in p(n)) for n in (1,2,4,5,9)])"` 输出 `[True, False, False, True, True]`。

## T5: prompt 包导出

**文件：** `src/mycoder/prompt/__init__.py`
**依赖：** T1–T4
**步骤：**
1. `__init__.py` 导出 `Module, FIXED_MODULES, optional_modules, assemble, build_system_prompt, Environment, gather_environment, system_reminder, plan_reminder, EXECUTE_DIRECTIVE`，写 `__all__`。
2. 旧 `prompts.py` 暂时保留（app.py / loop.py 仍在用），在 T12 两处都切换后删除，保证每次提交全量测试可通过。

**验证：** `python -c "import mycoder.prompt as p; print(sorted(p.__all__))"` 正常输出。

## T6: prompt 包单测

**文件：** `tests/test_prompt_builder.py`、`tests/test_prompt_environment.py`、`tests/test_prompt_reminder.py`
**依赖：** T5
**步骤：**
1. builder：
   - 七个模块正文按身份 → 文本输出的顺序出现（比较各自首句在结果中的下标）；相邻模块以 `"\n\n"` 分隔；结果不含 `"\n\n\n"`。
   - `assemble` 传入乱序模块得到按优先级排序的结果；同优先级保持传入顺序。
   - 空槽：`build_system_prompt()` 不含"自定义指令"等可选模块内容；`assemble([*FIXED_MODULES, *optional_modules(custom="自定义X")])` 中"自定义X"在文本输出模块之后。
   - 挂载新模块：`build_system_prompt([Module("测试", 55, "插入的模块")])` 中该段位于工具使用段之后、语气风格段之前。
   - 确定性：两次 `build_system_prompt()` 相等；结果不含今天日期、`Path.cwd()`、"分支"字样、"计划模式"。
   - 旧约定（AC3）：含"用户提问时所用的语言""Markdown""代码块标注语言""不确定时直接说明""不要凭空猜测""直到任务完成""read_file""edit_file""write_file 只用于新建文件""逐字复制""行号前缀"。
   - 双重强化（AC8）：含"优先用这些专用工具""必须先用 read_file"；含 `<system-reminder>` 说明。
2. environment：
   - `gather_environment(tmp, "0.5.0", "m", today=date(2026,1,2), git_runner=lambda p: "## main...origin/main\n M a.py\n?? b.py\n")` → render 含 tmp 路径、"2026-01-02"、"分支 main，2 个文件有未提交的改动"、"0.5.0"、"m"、"快照"。
   - `summarize_git("## main\n")` → "分支 main，工作区干净"；`"## No commits yet on dev\n"` → 分支 dev；`""` → None。
   - `git_runner=lambda p: None` → render 不含"git："行，其余行在。
   - 真实 `run_git_status(tmp_path)`（非 git 目录）→ None，不抛异常。
   - monkeypatch `subprocess.run` 抛 `TimeoutExpired` / `FileNotFoundError` → `run_git_status` 返回 None。
   - monkeypatch `os.environ` 加入 `MYCODER_SECRET=sk-zzz`，render 结果不含 `sk-zzz`。
3. reminder：`system_reminder("x") == "<system-reminder>\nx\n</system-reminder>"`；`plan_reminder(n)` 对 1、5、9 等于完整版，对 2、3、4、6 等于精简版；完整版含 read_file、glob、grep、/do；`EXECUTE_DIRECTIVE` 非空。

**验证：** `python -m pytest tests/test_prompt_builder.py tests/test_prompt_environment.py tests/test_prompt_reminder.py -q` 全部通过。

## T7: 工具描述双重强化

**文件：** `src/mycoder/tools/bash.py`、`src/mycoder/tools/edit.py`、`tests/test_tool_bash.py`、`tests/test_tool_edit.py`
**依赖：** 无
**步骤：**
1. bash `description` 末尾追加："读文件、找文件、搜索内容请优先用 read_file / glob / grep，不要用 bash 执行 cat、type、ls、dir、find、grep、Select-String 等命令代替。"
2. edit `description` 中"修改前建议先用 read_file 查看文件"改为"修改前必须先用 read_file 读取该文件"（括号里的行号前缀提示保留）。
3. 两个测试文件各加一条：描述包含上述强化语句；`parameters` 与改前相同（断言 required 字段不变）。

**验证：** `python -m pytest tests/test_tool_bash.py tests/test_tool_edit.py -q` 通过。

## T8: provider 接口与请求组装、缓存解析

**文件：** `src/mycoder/providers/base.py`、`src/mycoder/providers/openai_compat.py`
**依赖：** 无
**步骤：**
1. base.py：新增 `@dataclass(frozen=True) class SystemPrompt: stable: str; environment: str = ""`；`UsageEvent` 加 `cache_hit_tokens: int = 0`；`stream_chat(self, system: SystemPrompt, messages, *, thinking, tools=(), reminder: str = "")`，docstring 补充 system 两段与 reminder 的位置说明。
2. openai_compat.py `_build_request(system, messages, thinking, tools=(), reminder="")`：
   - `if system.stable:` 追加 system 消息；`if system.environment:` 再追加一条 system 消息；
   - 历史照旧；`if reminder:` 末尾追加 `{"role": "user", "content": reminder}`。
3. `stream_chat` 签名同步，透传 `reminder`。
4. 新增 `_cache_hit(raw_usage: dict) -> int`：`hit = raw_usage.get("prompt_cache_hit_tokens")`，是 int（非 bool）则返回；否则 `details = raw_usage.get("prompt_tokens_details")`，是 dict 则返回 `_int(details.get("cached_tokens"))`；否则 0。`UsageEvent(_int(prompt), _int(completion), _cache_hit(raw_usage))`。

**验证：** `python -c "from mycoder.providers.base import SystemPrompt, UsageEvent; print(UsageEvent(1,2))"` 输出含 `cache_hit_tokens=0`。

## T9: provider 相关测试适配与新增

**文件：** `tests/conftest.py`、`tests/test_providers.py`、`tests/test_registry.py`、`tests/test_tool_calls.py`、`tests/test_openai_compat.py`、`tests/test_tui.py`（只改 fake provider 签名）
**依赖：** T8
**步骤：**
1. 所有 fake provider 的 `stream_chat` 签名加 `reminder=""`，并把收到的 `reminder` 一起记录（conftest 的 fake 记录为 `(system, messages, tools, reminder)` 或在现有记录结构上追加字段，保持既有断言可读）。
2. 所有直接调用 `stream_chat(...)` / `_build_request(...)` 传字符串 system 的地方改为 `SystemPrompt("…")`。
3. `test_providers.py::test_system_prompt_first` 改为断言：wire messages 前两条分别是 stable 与 environment 的 system 消息；environment 为空时只有一条。
4. test_openai_compat.py 新增：
   - reminder 非空时为最后一条 `{"role":"user"}`，且位于 tool 消息之后；reminder 为空时不追加。
   - 缓存字段：`{"prompt_tokens":10,"completion_tokens":2,"prompt_cache_hit_tokens":8}` → 8；只有 `prompt_tokens_details.cached_tokens=6` → 6；两者都有时取 `prompt_cache_hit_tokens`；字段缺失 / `null` / 字符串 / `prompt_tokens_details: null` → 0 且不抛异常。
   - 两个 provider 子类（DeepSeek、OpenAI）对同一输入生成的 messages 部分完全相同（AC11）。

**验证：** `python -m pytest tests/test_providers.py tests/test_registry.py tests/test_tool_calls.py tests/test_openai_compat.py -q` 通过。

## T10: agent 改造

**文件：** `src/mycoder/agent/events.py`、`src/mycoder/agent/loop.py`
**依赖：** T5、T8
**步骤：**
1. events.py：`UsageReport` 加 `cache_hit_tokens: int = 0`。
2. loop.py：
   - 导入改为 `from mycoder.prompt import plan_reminder`、`from mycoder.providers.base import SystemPrompt`；删除 `PLAN_MODE_REMINDER` 导入与后缀拼接。
   - `Agent.__init__(..., *, system: SystemPrompt, ...)`，保存为 `self.system`。
   - 迭代内：`reminder = plan_reminder(n) if mode is Mode.PLAN else ""`；`stream_chat(self.system, self.conversation.snapshot() + pending, thinking=…, tools=tools, reminder=reminder)`。`pending` 与历史中不出现 reminder。
   - `UsageReport(u.input_tokens, u.output_tokens, u.cache_hit_tokens)`；日志 `"iteration %d usage: in=%d out=%d cache_hit=%d"`。

**验证：** `python -c "from mycoder.agent import Agent"` 不报错。

## T11: agent 测试适配与新增

**文件：** `tests/test_loop.py`
**依赖：** T9、T10
**步骤：**
1. `make_agent` 改为 `system=SystemPrompt(SYSTEM, "ENV")`；删除对 `mycoder.prompts` 的导入。
2. 改写 `test_plan_mode_offers_read_only_tools_and_reminder`：计划模式请求的 system 与普通模式相同（都是同一个 `SystemPrompt`），只读工具集不变，第 1 次请求的 reminder 等于 `plan_reminder(1)`。
3. 改写原"普通模式无提醒"断言：普通模式每次请求 reminder 为 `""`。
4. 新增节奏测试：计划模式脚本连续 6 次迭代（前 5 次各请求一个只读工具，第 6 次纯文本），断言各次 reminder 依次为 完整、精简、精简、精简、完整、精简。
5. 新增"不进历史"：回合结束后 `agent.history` 中任何消息的 content 都不含 `<system-reminder>`；第 2 次请求的 messages 也不含它。
6. `UsageEvent(10, 1, 7)` → 收到 `UsageReport(10, 1, 7)`；原有 `UsageReport(10, 1)` 断言仍成立（默认 0）。
7. 取消后再发一条：计划模式中途取消后，下一回合第 1 次请求的 messages 末尾为新的 user 消息、reminder 为 `plan_reminder(1)`。

**验证：** `python -m pytest tests/test_loop.py -q` 通过。

## T12: TUI 接线

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`、删除 `src/mycoder/prompts.py`、删除 `tests/test_prompts.py`
**依赖：** T5、T10
**步骤：**
0. 确认 `src/` 与 `tests/` 中已无 `mycoder.prompts` 引用后（本任务第 1、3 步完成后），删除 `src/mycoder/prompts.py` 与 `tests/test_prompts.py`。
1. app.py：删除 `import platform` 与 `mycoder.prompts` 导入；`from mycoder.prompt import EXECUTE_DIRECTIVE, build_system_prompt, gather_environment`；`from mycoder.providers.base import SystemPrompt`。
2. `_activate`：`env = gather_environment(self.cwd, __version__, cfg.model)`；`Agent(..., system=SystemPrompt(build_system_prompt(), env.render()))`；`log.info("environment gathered: git=%s", env.git is not None)`。
3. test_tui.py：
   - 原 `system.endswith(PLAN_MODE_REMINDER)` / `not in system` 两处改为：计划与普通模式收到的 system 相同；计划模式第 1 次请求 reminder 含 `<system-reminder>`，普通模式 reminder 为空。
   - 新增：收到的 `system.environment` 含 app 的 cwd 与配置的 model 名；同一会话两个回合收到的 `system` 完全相等。

**验证：** `python -m pytest tests/test_tui.py -q` 通过。

## T13: 缓存验证脚本

**文件：** `scripts/cache_check.py`
**依赖：** T12
**步骤：**
1. argparse：`--provider NAME`（默认配置中第一个）、`--config PATH`（默认 `find_config(Path.cwd())`）。
2. 在 `tempfile.TemporaryDirectory()` 中写 `calc.py`（含 `add` 函数）和 `notes.txt`。
3. 组装与 App 相同的 `SystemPrompt(build_system_prompt(), gather_environment(tmp, __version__, cfg.model).render())`，用 `httpx.AsyncClient` + `create_provider` + `default_registry()` 创建 `Agent`。
4. 回合 1："读 calc.py 和 notes.txt，在 calc.py 里加一个 subtract 函数，然后用 python 运行一个简单的检查。"；回合 2："calc.py 现在有哪些函数？一句话回答。"
5. 对每个 `UsageReport` 打印 `回合 k 迭代 n：输入 X，输出 Y，缓存命中 Z（P%）`；`TurnFailed` 打印错误信息（错误信息已脱敏）；结束打印"第 2 次及以后的请求命中 > 0：是/否"。
6. 不打印密钥、提示词、文件内容。

**验证：** `python scripts/cache_check.py` 跑通，第 2 次起命中数 > 0；`ruff check scripts` 无告警。

## T14: 文档、版本与全量检查

**文件：** `README.md`、`pyproject.toml`、`src/mycoder/__init__.py`
**依赖：** T1–T13
**步骤：**
1. 版本改为 0.5.0（pyproject `version`、`__version__`）。
2. README：新增"系统提示"一节（七个模块 + 三个空槽的顺序、环境信息为会话开始时快照、Plan Mode 提醒按轮次以 `<system-reminder>` 注入）、"缓存"一节（固定前缀原理、日志里的 `cache_hit`、`python scripts/cache_check.py` 用法）；文档指针改为 `docs/ch05/`。
3. 全量：`python -m ruff check .`、`python -m pytest -q`。
4. `mycoder --version` 输出 `mycoder 0.5.0`。
5. 检索日志文件：本次运行写入的日志行中不含 api_key（只输出 True/False）、不含系统提示正文与文件内容。

**验证：** ruff 无告警；pytest 全部通过；版本输出正确；日志检查为 False（未出现密钥）。

## 执行顺序

```
T1 → T2 ─┐
T3 ──────┼→ T5 → T6
T4 ──────┘     │
T7（独立）     │
T8 → T9        │
T5 + T8 → T10 → T11
T10 → T12 → T13 → T14
```

提交分组：T1–T6（prompt 包）、T7（工具描述）、T8–T12（provider + agent + TUI：`stream_chat` 签名一变三处必须同时改，合成一次提交才能保证提交时全量测试通过）、T13–T14（脚本、文档、版本）。
