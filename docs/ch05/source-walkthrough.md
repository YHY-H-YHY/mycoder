# ch05 源码讲解：系统提示工程化

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`1be7abc` → `93f4a76`。

---

## 1. 本章做了什么

ch04 的系统提示是一段揉在一起的字符串，而且 Plan Mode 提醒直接拼到它后面——**普通模式和计划模式下系统提示不同，服务端前缀缓存每次切换都失效**。

ch05 围绕「**前缀缓存**」重新组织了一次请求的结构：

```
请求 messages 的顺序（openai_compat._build_request）：
┌────────────────────────────────────────────┐
│ tools 定义                                  │ ┐
│ system #1: stable（7 个固定模块 + 可选槽位） │ ├ 固定前缀：整个会话逐字节不变 → 缓存命中
├────────────────────────────────────────────┤ ┘
│ system #2: environment（会话开始时的快照）   │   会话内不变 → 后面的历史也能命中
├────────────────────────────────────────────┤
│ 对话历史 user / assistant / tool ...         │   只增不改 → 上一次请求的全部内容都能命中
├────────────────────────────────────────────┤
│ reminder: <system-reminder>…</system-reminder> │ 每次请求动态生成，永远在最后，不入历史
└────────────────────────────────────────────┘
```

DeepSeek 和 OpenAI 的缓存都是**服务端自动的前缀缓存**：本次请求开头与之前请求逐字节相同的部分按缓存计费（便宜很多、也更快）。没有显式的「缓存断点」API，所以唯一的策略就是：**不变的放前面，变的放后面，任何东西都不要在中间插入**。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `prompt/modules.py` | `Module(name, priority, content)` + 7 个固定模块 + 3 个可选槽位 |
| `prompt/builder.py` | `assemble()` 按优先级拼装；`build_system_prompt()` |
| `prompt/environment.py` | 环境快照：目录、OS、shell、日期、git 摘要、版本、模型 |
| `prompt/reminder.py` | `<system-reminder>` 包装 + Plan Mode 提醒节奏 |
| `providers/base.py` | 新增 `SystemPrompt(stable, environment)`；`stream_chat` 新增 `reminder` 参数；`UsageEvent.cache_hit_tokens` |
| `providers/openai_compat.py` | 按上图顺序组装 messages；解析两种协议的缓存命中字段 |
| `agent/loop.py` | 每次请求生成 reminder；记录 cache_hit 日志 |
| `tools/bash.py` / `edit.py` | 描述里强化「用专用工具」「先读后改」 |
| `scripts/cache_check.py` | 真实 API 验证缓存命中的脚本 |

---

## 3. 模块化系统提示

### 3.1 `Module` 与优先级（`prompt/modules.py`）

```python
@dataclass(frozen=True)
class Module:
    name: str        # 可读名，便于测试
    priority: int    # 越小越靠前
    content: str     # 空白则跳过
```

固定模块（`FIXED_MODULES`，`modules.py:66`）：

| 优先级 | 模块 | 讲什么 |
| --- | --- | --- |
| 10 | 身份 | 你是 mycoder，通过工具帮用户做软件工程 |
| 20 | 系统约束 | 输出是终端 Markdown；**`<system-reminder>` 是系统附加的，不要复述或回应**；不碰密钥；危险操作先确认 |
| 30 | 任务模式 | 先查清再动手；可以多步；不要只说不做 |
| 40 | 动作执行 | 并发的只读查询放一次请求里；只做必要改动 |
| 50 | 工具使用 | 专用工具优先；改前必读；edit 优于 write；old_string 逐字复制 |
| 60 | 语气风格 | 跟随用户语言；简洁不奉承 |
| 70 | 文本输出 | Markdown、`路径:行号`、先结论后过程 |

可选槽位（`optional_modules()`，`modules.py:71`）：80 自定义指令（ch09 MYCODER.md）、90 可用 Skill（ch11）、100 长期记忆（ch09）。**在 ch05 就把后续章节的槽位留好了**，内容为空时被 `assemble` 跳过。

模块文件顶部的 docstring 是一条硬规则：

> The fixed modules are constants: they must never contain anything that changes between requests (date, directory, git state, mode, model), or the cached prefix breaks.

### 3.2 拼装（`prompt/builder.py`）

```python
def assemble(modules):
    ordered = sorted(modules, key=lambda m: m.priority)     # sorted 是稳定排序：同优先级保持原顺序
    return "\n\n".join(m.content.strip() for m in ordered if m.content.strip())
```

`build_system_prompt(instructions=, memory=, skills=)` = 固定模块 + 三个槽位。docstring 承诺：「三个槽位都为空时，结果与 ch08 的提示**逐字节相同**」——测试里有对应断言，保证新章节不会意外破坏旧缓存。

新增一类指令 = 新增一个 `Module`，不改拼装逻辑（spec 目标 1）。

### 3.3 双重强化

「专用工具优先」「改前必读」同时出现在：

- 系统提示 `TOOL_USE` 模块（全局规则）；
- 工具自己的 description（`tools/bash.py:35` 里「不要用 bash 执行 cat、ls、grep…」，`tools/edit.py` 里「修改前必须先用 read_file 读取」）。

模型在决定调用哪个工具时，工具描述离它的「注意力」更近，所以关键约定在两处都写。

---

## 4. 环境快照：`prompt/environment.py`

```python
@dataclass(frozen=True)
class Environment:
    cwd, os_name, shell, date, git, version, model
    def render(self) -> str: ...   # "# 环境信息\n- 工作目录：...\n- 日期：..."
```

**每个会话只采集一次**（`tui/app.py:210`，在 `_activate` 里）。注释解释了为什么：

> Gathered once per session: the environment section never changes afterwards, so it and the whole history after it keep hitting the prompt cache.

如果每次请求都重新采集，日期跨天、git 状态变化都会让第二段 system 改变，**它后面的全部历史都失去缓存**。代价是 git 状态可能过时——所以 `render()` 里直接告诉模型：「只有 git 状态可能在会话中变化，需要最新 git 状态时再用工具查看。」**用提示词弥补设计取舍带来的信息滞后**。

细节：

- `run_git_status()`：2 秒超时；`CREATE_NO_WINDOW` 防止 Windows 弹出黑框；失败返回 `None`，环境里就不出现 git 行。
- `summarize_git()` 把 porcelain 输出压缩成一句话：「分支 main，3 个文件有未提交的改动」。不把文件列表塞进去——长且易变。
- `gather_environment(today=..., git_runner=...)`：可注入日期和 git 执行器，测试不依赖真实 git 和系统时间。
- docstring：「Reads no environment variables (N5)」——环境变量可能含密钥，一律不读。

---

## 5. 补充消息：`prompt/reminder.py`

```python
def system_reminder(body): return f"<system-reminder>\n{body}\n</system-reminder>"
```

补充消息的三个特性（spec 目标 4）：

1. **每次请求动态构造**：`Agent._reminder(mode, n)`（`agent/loop.py:374`）；
2. **不进历史**：作为 `stream_chat(..., reminder=...)` 参数传入，provider 在 messages 最后追加一条 `role: user`（`openai_compat.py:66`），`Conversation` 里根本没有它；
3. **不被当作用户提问回复**：靠标签 + 系统约束模块里的那条规则。

因为它总在最后，**不影响前面任何内容的缓存**。这是整个项目「运行时注入指令」的统一通道：后来 ch12 的 Hook 提示、ch13 的后台任务完成通知、ch15 的团队消息都走 `_reminder()`。

### Plan Mode 提醒节奏

```python
PLAN_REMINDER_INTERVAL = 4
def plan_reminder(iteration):
    full = (iteration - 1) % 4 == 0          # 第 1、5、9… 次迭代
    return system_reminder(FULL if full else BRIEF)
```

完整版讲清规则（只读、出计划、等 /do），简短版只提醒「仍在计划模式」。长回合中模型容易「忘掉」早期指令，周期性重申完整版；但每次都发完整版浪费 token。

对比 ch04：Plan 提醒拼在 system 末尾 → 进出计划模式会让整个前缀缓存失效。现在 system 在所有模式下都一样（`loop.py:178` 注释 `the same in every mode and request`）。

---

## 6. Provider 侧改动

### 6.1 `SystemPrompt` 两段（`providers/base.py:33`）

```python
@dataclass(frozen=True)
class SystemPrompt:
    stable: str
    environment: str = ""
```

`_build_request()`（`openai_compat.py:58-66`）：stable 作为第一条 system，environment 作为第二条 system，然后历史，最后 reminder。注释 `Stable section first so the prefix is byte-identical across requests (N1)`。

> 为什么环境信息不直接拼到 stable 里？因为 stable 还会被 ch09 的记忆更新、ch11 的 Skill 热更新改变——那是「偶尔变」；环境是「会话内不变、跨会话变」。分成两段，各自的变化不会互相拖累。

### 6.2 缓存命中解析（`openai_compat.py:193 _cache_hit`）

两家字段不同：

- DeepSeek：`usage.prompt_cache_hit_tokens`
- OpenAI：`usage.prompt_tokens_details.cached_tokens`

先查 DeepSeek 字段，再查 OpenAI 字段，都没有就是 0。`UsageEvent.cache_hit_tokens` → `UsageReport.cache_hit_tokens` → 日志 `iteration 2 usage: in=8123 out=210 cache_hit=7936`（`loop.py:607`）。UI 不显示，只用于验证。

---

## 7. 验证：`scripts/cache_check.py`

在临时目录里放 `calc.py` 和 `notes.txt`，用**真实的 Agent 和真实 provider** 跑两轮任务（读文件 → 加函数 → 运行检查；再问一个问题），打印每次请求的 input / output / cache_hit。不打印密钥、提示词或文件内容。

预期：第一次请求 cache_hit 接近 0；之后每次请求的 cache_hit 接近上一次请求的 input。如果某次突然掉到很低，说明有东西破坏了前缀——这就是排查缓存问题的工具。

> `docs/ch05/acceptance.md` 里记录了真实运行结果。

---

## 8. 这一章对后续的影响

几乎所有后续功能都要回答「这个东西放请求的哪里？」：

| 内容 | 放在 | 理由 |
| --- | --- | --- |
| MYCODER.md 项目指令（ch09） | stable 槽位 80 | 会话内不变 |
| 记忆索引（ch09） | stable 槽位 100 | 偶尔更新，更新时重建 stable |
| Skill 目录（ch11） | stable 槽位 90 | 偶尔热更新 |
| 已激活 Skill 的 SOP（ch11） | environment 之后（`Agent._system()`） | 激活后会话内持续生效 |
| Hook 注入的提示（ch12） | reminder | 一次性 |
| 后台任务完成通知（ch13） | reminder | 一次性 |
| 团队消息（ch15） | reminder | 一次性 |
| Coordinator 规则（ch15） | stable 末尾 `extra_prompt` | 整个运行不变 |

---

## 9. 思考题

1. 如果把当前日期放进 `IDENTITY` 模块，会发生什么？
2. reminder 为什么用 `role: user` 而不是 `role: system`？（提示：很多模型/服务只认开头的 system，中途的 system 会被忽略或报错）
3. 为什么环境信息只采集一次？用户在会话中 `git commit` 之后模型怎么知道？
4. `assemble` 用 `sorted` 而不是手动排序，同优先级的模块顺序由什么决定？
5. 跑 `cache_check.py` 时第三次请求的 cache_hit 比第二次的 input 小很多，可能是什么原因？
