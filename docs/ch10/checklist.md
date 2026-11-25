# ch10 斜杠命令体系 Checklist

> 每一项通过运行代码或观察行为来验证，聚焦系统行为。

## 编译与测试

- [x] C1 `python -c "import mycoder.command, mycoder.tui.app"` exit 0，且 command 包不依赖界面框架（验证：全新解释器里只 import mycoder.command，断言 `textual` 不在 sys.modules；command 包源码不 import rich/textual——rich 是既有的 mycoder.prompt 间接带入的）
- [x] C2 `pytest -q` 全部通过（含 ch09 的 827 个）
- [x] C3 `ruff check src tests scripts` 无告警
- [x] C4 断网跑 `pytest -q -p nonet` 全部通过
- [x] C5 `mycoder --version` 输出 0.10.0

## 注册中心与解析

- [x] C6 内置注册中心恰好 12 条命令：clear compact do exit help memory permission plan resume review session status（测试）
- [x] C7 重名、别名撞名字、别名撞别名、同一命令内重复 → 注册报错，信息含冲突名与占用者（测试）
- [x] C8 不合法名字（大写、数字开头、含空格）注册报错（测试）
- [x] C9 `/Help`、`/HELP`、`/h` 与 `/help` 命中同一命令（测试 + 界面）
- [x] C10 解析：`/plan 写个函数` 得到参数「写个函数」；`/home/a.py 是什么`、`hello`、`/`、空白 → 不是命令（测试）
- [x] C11 隐藏命令能被分发命中，但不出现在 /help 与补全中（测试）

## 分发与执行类型

- [x] C12 `/foobar` 显示「未知命令 /foobar，输入 /help 查看可用命令」，没有模型请求（界面测试）
- [x] C13 `/status 多余` 显示「/status 不接受参数」，没有模型请求（界面测试）
- [x] C14 `/home/a.py 是什么` 作为普通消息发给模型（界面测试）
- [x] C15 纯本地命令（help/status/memory/permission/session）执行后历史不变、没有模型请求、会话存档不变（测试）
- [x] C16 忙碌时 `/status` 照常输出；`/clear`、`/review`、`/resume`、`/compact`、`/plan`、`/do` 显示「请等待当前任务完成」且不执行；普通消息仍退回输入框（界面测试）
- [x] C17 忙碌时 `/exit`（及 `/quit`）取消回复并退出（界面测试）
- [x] C18 handler 抛异常 → 显示「/<名字> 执行失败：<异常类型>」，界面不崩（测试）
- [x] C19 日志记录 `command: /<名字> (<类型>)`，不含参数文本（测试 caplog + 真机日志检查）

## 12 条命令

- [x] C20 /help：「可用命令：」后 12 行按名称字典序，用法列对齐（含 `/plan [任务]`），不显示别名（测试）
- [x] C21 /status：6 行依次为 模式、Token、工具、记忆、模型、目录；值与状态栏模式、累计 token、工具注册数、笔记条数、模型、cwd 一致（界面测试）
- [x] C22 /memory：有 MYCODER.md 和笔记时分组列出指令文件路径与笔记文件名（含 MEMORY.md）；都没有时显示「没有已加载的记忆文件」（测试）
- [x] C23 /permission：显示当前模式值；Shift+Tab 切到 acceptEdits 后显示 acceptEdits（界面测试）
- [x] C24 /session：显示会话 id 与存档路径；未说话时带「（尚未写入）」，说话后不带（界面测试）
- [x] C25 /plan：切到计划模式并显示原计划模式提示；`/plan 任务` 接着发出任务（界面测试，行为同 ch09）
- [x] C26 /do：切回 default，对话区显示 `/do`，请求最后一条用户消息为执行指令（界面测试，同 ch09）
- [x] C27 /compact：压缩、历史太短提示、Esc 取消（ch08 用例全部通过）
- [x] C28 /resume：ch09 的 12 个恢复用例全部通过
- [x] C29 /clear 与 `/new`：对话区只剩横幅与就绪行、状态栏 token 清空、会话 id 变化、历史为空、显示「已开始新会话 <id>」；旧存档内容不变；新会话说话后 `/resume` 列表含旧会话（界面测试）
- [x] C30 /review：对话区显示 `/review`，请求最后一条用户消息含「审查」，存档新增该用户消息（界面测试）
- [x] C31 /exit 与 `/quit`：空闲时退出（界面测试）

## 补全菜单

- [x] C32 输入 `/`：菜单出现在输入框与状态栏之间，显示 8 行（字典序前 8 条），第一项高亮（界面测试）
- [x] C33 连按 ↓ 越过第 8 项后列表滚动，高亮项始终可见；↑ 回到顶部（界面测试）
- [x] C34 输入 `/s`：只剩 /session、/status；不按别名匹配（`/q` 无匹配而非 exit）（界面测试）
- [x] C35 ↓ 后 Enter：执行第二项（/status 输出出现），输入框清空，菜单关闭（界面测试）
- [x] C36 `/sta` + Tab：输入框变为 `/status `，菜单关闭，未执行（界面测试）；`/pl` + Tab 后继续输入任务再 Enter → 计划模式并发出任务
- [x] C37 Esc：菜单关闭、输入框仍为原文本、回复中按 Esc 关菜单时不取消回复；再输入字符菜单重新出现（界面测试）
- [x] C38 删空输入、输入空白、Ctrl+J 变多行 → 菜单关闭（界面测试）
- [x] C39 `/zz`：显示「无匹配命令」；Enter 得到未知命令提示；Tab 不改变输入（界面测试）
- [x] C40 菜单关闭时 ↑↓、Enter、Esc 行为与之前相同（ch02–ch09 界面用例全部通过）

## 集成

- [x] C41 就绪行只含 /help 一个命令名；未知命令提示只含 /help（测试）
- [x] C42 状态栏模式徽章与布局不变（ch06 状态栏用例全部通过）
- [x] C43 cli：重复注册时 `mycoder` 退出码 1，stderr 含「命令注册失败」与冲突名，不进入界面（测试 + 真机子进程）
- [x] C44 cli：正常启动时 App 拿到 12 条命令与存在的指令文件列表（测试）

## 端到端场景（真实 deepseek，`scripts/acceptance/ch10/e2e.py`）

- [x] E1 /help → 12 行；/status → 6 行且 Token 为 0、工具数等于注册数；/permission → default；/session → 尚未写入；/memory → 列出预置的 MYCODER.md 与笔记；全程无模型请求（usage 不变）
- [x] E2 补全：按 `/`、`s` 得到两项；↓ Enter 执行 /status；Esc 保留文本
- [x] E3 /plan → 状态栏 PLAN；/do → 状态栏 DEFAULT 并得到模型回复；存档出现执行指令用户消息
- [x] E4 /review → 模型回复，存档新增含「审查」的用户消息
- [x] E5 回复进行中 /status 输出、/clear 被拒（请等待当前任务完成）
- [x] E6 /clear → 新会话 id、token 归零、对话区清空；说一句后 /resume 列表含旧会话，恢复后能回答旧会话内容
- [x] E7 `/foobar` 与 `/status x` 给出提示且无模型请求
- [x] E8 重复注册的子进程启动 → 退出码 1、报错含冲突名；日志不含 api_key 与命令参数
