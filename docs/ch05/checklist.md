# mycoder ch05：系统提示工程化 Checklist

> 每一项通过运行代码或观察行为来验证；括号内为验证方式与对应验收标准。真实接口指用户配置中的 DeepSeek；"openai 协议"沿用 ch04 做法：临时配置 `protocol: openai` 指向 DeepSeek 接口。

## 系统提示结构

- [ ] 系统提示依次由身份、系统约束、任务模式、动作执行、工具使用、语气风格、文本输出七段组成，段间一个空行，无连续空行（验证：打印 `build_system_prompt()` 目测 + 单测断言顺序与分隔）。(AC1)
- [ ] 挂一个新模块（给定优先级 55）即出现在工具使用段与语气风格段之间，装配代码不改（验证：单测）。(AC1)
- [ ] 三个可选模块为空时不出现、不留空行；填入"自定义X"后出现在文本输出段之后（验证：单测）。(AC2)
- [ ] ch04 系统提示的每条约定在新系统提示中都能找到：按提问语言回答、Markdown 与代码块标注语言、简洁准确、不确定直说、先查看不猜测、多步直到完成、先读后改、edit_file 局部修改、write_file 仅新建或整体重写、old_string 逐字复制不带行号且唯一（验证：单测逐条断言 + 人工对照 ch04 文本）。(AC3)

## 环境信息

- [ ] 在项目目录启动，环境段含工作目录、操作系统与 PowerShell、今天日期、`分支 xxx，N 个文件有未提交的改动`（或"工作区干净"）、版本 0.5.0、模型名，并有"会话开始时的快照"说明（验证：打印 `gather_environment(...).render()`；单测用模拟 git 输出断言各项）。(AC4)
- [ ] 环境段作为第二条 system 消息发送，排在稳定系统提示之后（验证：单测检查请求体 messages[0]、messages[1]）。(AC4)
- [ ] 同一会话两个回合收到的系统提示（两段）完全相同（验证：TUI 测试记录两回合的 system 比较相等）。(AC4/AC5)
- [ ] 在非 git 目录（`%TEMP%` 下新建目录）启动 mycoder：环境段没有 git 行，启动和对话正常（验证：真实界面运行一次 + 单测）。(AC14)
- [ ] git 超时或未安装时返回"无 git 信息"而不报错，启动不被卡住超过 2 秒（验证：单测模拟 `TimeoutExpired` / `FileNotFoundError`）。(AC14)
- [ ] 环境段不含环境变量内容（验证：单测设置假密钥环境变量，render 结果中不出现）。(N5)

## 缓存

- [ ] 稳定系统提示两次生成逐字节相同，且不含日期、工作目录、"分支"、"计划模式"字样（验证：单测）。(AC5)
- [ ] 普通模式与计划模式请求的系统提示完全相同（验证：loop 与 TUI 测试比较两模式收到的 `SystemPrompt`）。(AC5)
- [ ] 会话内各次请求的工具定义部分相同（同一模式下）（验证：loop 测试比较多次请求的 tools）。(AC5)
- [ ] 缓存命中数解析：`prompt_cache_hit_tokens` → 命中；只有 `prompt_tokens_details.cached_tokens` → 命中；两者都有取前者；缺失、null、字符串、`prompt_tokens_details: null` → 0 且不报错（验证：单测）。(AC7)
- [ ] `UsageEvent` 的命中数透传到 `UsageReport`（验证：loop 单测）。(AC7)
- [ ] 每次请求的日志行形如 `iteration N usage: in=X out=Y cache_hit=Z`，日志中没有系统提示正文、文件内容和 api_key（验证：真实运行后检索本次日志，只输出 True/False）。(AC7/AC16)
- [ ] `python scripts/cache_check.py`（DeepSeek）：第 2 次及以后的请求缓存命中数 > 0，回合 1 内后续迭代的命中数随历史增长，回合 2 的命中数覆盖回合 1 的历史（验证：运行脚本，记录输出）。(AC6)
- [ ] `python scripts/cache_check.py --provider <openai 协议临时配置>`：脚本跑通并打印命中数（验证：运行脚本，记录输出；命中数 > 0 记为加分，不强制）。(AC6/AC11)
- [ ] 状态栏仍只显示 ↑输入 ↓输出 总数，不显示缓存（验证：TUI 测试 + 真实界面目测）。(spec 不做的事)

## 双重强化

- [ ] 系统提示含"优先用这些专用工具"和"必须先用 read_file"（验证：单测）。(AC8)
- [ ] bash 工具描述含优先用 read_file / glob / grep 的语句；edit_file 描述含"必须先用 read_file 读取"（验证：单测）。(AC8)
- [ ] 六个工具的参数 schema 与 ch04 相同（验证：单测断言 required 字段；`git diff` 只改了 description）。(AC8)

## 补充消息与 Plan Mode

- [ ] `system_reminder` 输出以 `<system-reminder>` 开头、`</system-reminder>` 结尾（验证：单测）。(AC9)
- [ ] reminder 是请求 messages 的最后一条 user 消息，位于工具结果之后；为空时不追加（验证：单测检查请求体）。(AC9)
- [ ] 计划模式第 1–6 次迭代的 reminder 依次为 完整、精简、精简、精简、完整、精简；普通模式始终为空（验证：loop 单测）。(AC10)
- [ ] reminder 不进对话历史：回合结束后历史中没有 `<system-reminder>`，后续请求的历史部分也没有（验证：loop 单测）。(AC9/N3)
- [ ] 计划模式只提供只读工具，误调写类工具被拦截（ch04 行为）（验证：loop / TUI 既有测试通过）。(AC10/AC12)
- [ ] DeepSeek 与 OpenAI 两个 provider 对同一输入生成的 messages 完全相同（验证：单测）。(AC11)

## 编译与测试

- [ ] `python -m ruff check .` 无告警。(AC16)
- [ ] `python -m pytest -q` 全部通过（含改写后的 ch04 测试）。(AC12/AC16)
- [ ] `mycoder --version` 输出 `mycoder 0.5.0`。
- [ ] 断网（测试进程无法连外网）运行全量测试仍全部通过、无联网尝试（验证：沿用 ch04 的 nonet 插件）。(AC12)

## 端到端场景（真实接口，无头真实界面 + 真实终端）

- [ ] 场景 1 缓存命中：同一会话发一个需要多步的任务，再发一条追问 → 日志里第 2 次起 `cache_hit > 0` 且逐次增长。(AC6)
- [ ] 场景 2 环境感知：问"我现在在哪个目录、什么系统、今天几号、当前 git 分支是什么" → 回答与环境段一致，且不调用工具即可回答目录/日期。(AC4)
- [ ] 场景 3 Plan Mode 节奏：`/plan` 发一个需要多次只读调研的任务 → 只用 Read/Glob/Grep，给出计划后停下，文件未改；`/do` 后用写/执行类工具按计划完成（AC10）。
- [ ] 场景 4 reminder 不被当作用户输入：场景 3 的回复中不出现 "system-reminder"、不复述提醒原文、不对提醒作答（验证：检查界面文字）。(AC9)
- [ ] 场景 5 取消后继续：计划模式多步中途按 Esc → 回到空闲；再发一条消息正常回复、无 400；openai 协议同样验证一次。(AC13)
- [ ] 场景 6 非 git 目录：在临时非 git 目录启动并对话一轮 → 正常，环境段无 git 行（验证：日志 `environment gathered: git=False`）。(AC14)
- [ ] 场景 7 ch04 回归：多步连环（读 → 改 → 运行）、Ctrl+C 连续取消不退出、空闲 Ctrl+C 退出（验证：沿用 ch04 无头脚本）。(AC12)
- [ ] 场景 8 真实终端启动：在真实 PowerShell 窗口运行 `mycoder`，横幅显示 v0.5.0、就绪提示正常（验证：截图）。

## 定性评估（AC15）

- [ ] 准备 4 个场景：①读代码回答问题 ②改一处代码 ③在项目里查找某内容 ④问当前环境。每个场景分别用 ch04 系统提示与新系统提示在真实 DeepSeek 上各跑一次（同一份临时项目副本），记录：用了哪些工具（是否用 bash 代替 read/glob/grep）、改之前是否先读、回答是否简洁、环境问题是否答对、输入 token 与缓存命中。对比表与结论写入 `docs/ch05/acceptance.md`。(AC15)
