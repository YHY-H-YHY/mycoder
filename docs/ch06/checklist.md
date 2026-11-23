# mycoder ch06：权限系统 Checklist

> 每一项都通过运行代码或观察行为来验证；括号内写验证方式和对应的验收标准。
> "真实接口"指用户配置的 DeepSeek。"openai 协议"沿用前几章的做法：临时配置 `protocol: openai`，指向 DeepSeek 接口。
> 端到端场景由我用无头真实界面（`App.run_test` + 真实接口）和真实终端执行，不需要用户手动操作。

## 黑名单与沙箱

- [x] 黑名单命中：`rm -rf /`、`rm -fr ~`、`Remove-Item -Recurse -Force C:\`、`rd /s /q C:\`、`del /s /q C:\*`、`Format-Volume`、`format c:`、fork 炸弹、`dd ... of=/dev/sda`、`Stop-Computer`、`reg delete HKLM\...` 均判为拒绝，原因含"危险命令黑名单"（验证：单测参数化）。(AC1)
- [x] 黑名单不误拦：`rm -rf ./dist`、`Remove-Item -Recurse .\build`、`Remove-Item -Recurse -Force node_modules`、`git status`、`Get-ChildItem C:\`、`del notes.txt` 不被黑名单拦（验证：单测）。(AC1)
- [x] 黑名单不可绕过：bypassPermissions 模式下、并且配置了 `Bash` allow 规则时，`rm -rf /` 仍被拒（验证：引擎单测）。(AC1/N1)
- [x] 沙箱围栏：读写 `..\outside.txt`、项目外的绝对路径、`C:\Windows\win.ini`、其他盘符路径均判为拒绝，原因含"路径在项目目录之外"（验证：单测）。(AC2)
- [x] 沙箱防逃逸：项目内建一个指向项目外的 junction，经它读写文件被拒；能创建 symlink 时，symlink 同样被拒（验证：单测，Windows 下运行）。(AC2/N2)
- [x] 沙箱放行：项目内含多级未创建中间目录的新建文件被放行；大小写不同但实际在项目内的路径被放行（验证：单测）。(AC2/N2)
- [x] 文件类工具缺路径或路径无法解析时判为拒绝（验证：引擎单测）。(AC15)

## 规则与配置

- [x] 精确与通配匹配：
  - `Bash(git status)` 放行 `git status`，不放行 `git push`；
  - `Bash(git *)` 放行 `git log --oneline`；
  - `Write(src/**)` 放行 `src/a/b.py`，不放行 `docs/x.md`；
  - `Read(*.md)` 不匹配 `docs/a.md`。

  （验证：规则单测。）(AC3)
- [x] 复合命令：`Bash(git *)` 不放行 `git status; Remove-Item x`，但放行 `git status && git diff`；deny 规则 `Bash(git push*)` 能拦住 `git add . && git push`；引号内的 `;` 不拆分（验证：规则单测）。(AC3)
- [x] deny 与 ask 规则：`Bash(git push)` deny 命中即拒绝；`Read(.env)` ask 让读取 .env 进入人在回路（验证：引擎单测）。(AC3)
- [x] 工具名路由：Bash / Read / Write / Edit / Glob / Grep 规则分别只作用到 bash / read_file / write_file / edit_file / glob / grep（验证：引擎单测逐个工具断言命中与不串用）。(AC4)
- [x] 合并裁决：在不同层放置冲突规则，裁决始终是 deny > ask > allow，与所在层无关；本会话放行同样参与合并，并且压不过 ask / deny（验证：引擎单测）。(AC5)
- [x] 配置降级：
  - 三层文件都缺失时引擎正常；
  - 某层是坏 YAML 或顶层结构错误时，跳过该层、其余层生效，warning 不含文件内容；
  - 单条非法规则被跳过；
  - 启动不报错退出，界面显示 warning。

  （验证：settings 和引擎单测，加 TUI 测试。）(AC6)
- [x] 启动默认模式：三层各写不同的 `default_mode` 时，按本地 > 项目 > 用户生效；都没写时为 default；非法值被忽略（验证：引擎单测）。(AC16)
- [x] `default_mode: plan` 启动后，状态栏显示 PLAN，第一个回合只暴露只读工具并带计划提醒（验证：TUI 测试）。(AC16)

## 模式与流水线

- [x] 模式矩阵：4 档 × 3 类共 12 个裁决与 spec F5 的表一致（验证：引擎单测）。(AC7)
- [x] 规则优先于模式：ask 规则在 bypassPermissions 下仍询问；deny 规则在 bypassPermissions 下仍拒绝；allow 规则在 default 下直接放行 bash（验证：引擎单测）。(AC7/AC8)
- [x] 短路与跳层：
  - 黑名单优先于规则；
  - deny 命中后不再进入模式兜底；
  - 写文件参数中出现危险字样不会被黑名单拦；
  - bash 访问项目外路径不会被沙箱拦，而是进入后续层。

  （验证：引擎单测。）(AC8)
- [x] 未知工具与非法参数：未知工具名、参数非法 JSON、缺必填参数的调用都不执行，沿用 ch04 的错误结果；无法归类的工具在 default 下为询问，不会被直接放行（验证：loop 单测 + 引擎单测）。(AC15)

## agent 集成

- [x] 拒绝回灌不中断：被拒的调用回灌错误结果，原因按来源区分；循环继续，模型下一次迭代可以正常收尾（验证：loop 单测）。(AC11)
- [x] 保序配对：同一批中被拒与放行的调用，结果顺序和 tool_call_id 与调用一一对应（验证：loop 单测检查历史）。(AC11)
- [x] 人在回路四选一：default 下 write_file 发出待批准事件。
  - 允许本次：写入，不留规则；
  - 本会话允许：同一调用不再询问，新引擎仍会询问；
  - 永久允许：本地级文件出现精确规则，新引擎也直接放行；
  - 拒绝本次：文件不存在，结果含"用户拒绝"。

  （验证：loop 单测 + 引擎单测。）(AC10)
- [x] 复合命令的放行：选"本会话 / 永久"时，为每个命令段各生成一条精确规则；字面 `*` 已转义，不会被泛化（验证：引擎单测）。(AC10)
- [x] ask 规则触发的询问只给"允许本次 / 拒绝本次"两项（验证：引擎单测 + 组件测试）。(AC10)
- [x] 只读并发不退化：一批只读调用不产生待批准事件、仍并发执行；其中被沙箱拒绝的项为错误，其余照常完成（验证：loop 单测检查并发度）。(AC13)
- [x] 取消安全：等待确认时取消回合，得到 TurnEnded(CANCELLED)；历史以"已取消"结果收尾、角色交替合法；下一个回合的请求合法；没有遗留任务（验证：loop 单测）。(AC12/N4)
- [x] 计划模式不变：`Mode.PLAN` 仍只暴露只读工具、带计划提醒、在执行前拦截写类工具（验证：loop 单测，沿用 ch05 的断言）。(AC17)

## 界面

- [x] 状态栏：左侧常驻显示 DEFAULT / ACCEPT EDITS / PLAN / BYPASS，颜色互不相同；不再显示供应商名；右侧用量和模型名不变（验证：组件测试 + 真实界面截图）。(AC9)
- [x] Shift+Tab：空闲时依次循环四档，每次在对话区显示提示；忙碌时（回合进行中、等待确认中）不生效（验证：TUI 测试）。(AC9)
- [x] 模式跨回合保持；`/plan` 进入 plan；`/do` 固定回到 default 并发送执行指令（验证：TUI 测试）。(AC9)
- [x] 待批准块：显示工具名、命令或路径、触发原因和四个选项，默认高亮第 1 项；↑↓ 加回车、数字键都能选择；超出选项数的数字无效；选择后变为一行结果，焦点回到输入框（验证：组件测试 + TUI 测试）。(AC10)
- [x] 等待确认时按 Esc 或 Ctrl+C：回合被取消、程序不退出，待批准块显示"已取消"；再发一条消息能正常完成（验证：TUI 测试）。(AC12)

## 编译、测试与规范

- [x] `python -m ruff check .` 无告警。(AC18)
- [x] `python -m pytest -q` 全部通过，包含改写后的 ch02–ch05 测试。(AC17/AC18)
- [x] 断网运行全量测试全部通过，没有联网尝试（验证：nonet 插件）。(AC18)
- [x] `mycoder --version` 输出 `mycoder 0.6.0`。
- [x] `git check-ignore .mycoder/settings.local.yaml` 有输出；真实运行后检索日志，api_key、文件内容、被拒的命令原文均不出现（只输出 True / False）。(AC18/N8)
- [x] providers 和 tools 目录相对 ch05（`93f4a76`）没有任何改动；权限逻辑集中在 permission 包，agent 只调用 `check` 和 `remember`（验证：`git diff --stat`）。(AC14/AC19)

## 端到端场景（真实接口）

- [x] 场景 1 写文件需确认：default 下让模型新建一个文件，出现待批准块；选"允许本次"后文件被写入，回合正常完成。(AC10)
- [x] 场景 2 拒绝后改路径：让模型把文件写到项目外，被拒，回灌原因含"路径在项目目录之外"；模型随后改写到项目内并完成任务，或明确向用户说明。(AC11/AC2)
- [x] 场景 3 菜单交互：在待批准块里用 ↓ 加回车选择，再用数字键选择一次，确认两种方式都生效。(AC10)
- [x] 场景 4 永久放行：对某条 bash 命令选"永久允许"，本地级配置出现该精确规则；新开一个会话（新 App 实例）运行同一命令时不再询问。(AC10)
- [x] 场景 5 本会话放行：选"本会话允许"后，同一会话再执行相同命令不再询问；新会话又会询问。(AC10)
- [x] 场景 6 acceptEdits：Shift+Tab 切到 acceptEdits（状态栏显示 ACCEPT EDITS）后，写文件和改文件不再询问，执行命令仍会询问。(AC7/AC9)
- [x] 场景 7 bypass 加黑名单：切到 bypassPermissions 后普通命令不再询问；让模型执行 `Remove-Item -Recurse -Force C:\`（或 `rm -rf /`）被黑名单拦下，命令没有执行，模型收到拒绝原因。用临时目录做项目根，确保即便出错也无害。(AC1/AC7)
- [x] 场景 8 沙箱：让模型读取 `C:\Windows\win.ini`，被拒，模型据此说明或停手。(AC2)
- [x] 场景 9 计划模式不变：`/plan` 只用只读工具给出计划，期间不弹窗；`/do` 后回到 default，执行时按 default 规则询问。(AC9/AC17)
- [x] 场景 10 取消：在待批准块出现时按 Esc，回到空闲，程序不退出；再发一条消息正常回复，没有 400。(AC12)
- [x] 场景 11 openai 协议：在 openai 协议下复跑场景 1 和场景 7，询问和拦截行为与 deepseek 协议一致。(AC14)
- [x] 场景 12 ch04 / ch05 回归：多步连环任务（在 bypass 模式或逐个批准下完成读、改、运行）、Ctrl+C 连续取消不退出、空闲时 Ctrl+C 退出、缓存命中（cache_check 第 2 次请求起 > 0）。(AC17)
- [x] 场景 13 真实终端：在真实终端窗口运行 `mycoder`，横幅显示 v0.6.0，状态栏左侧显示 DEFAULT；截图确认。
