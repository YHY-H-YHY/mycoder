# ch10 斜杠命令体系 验收报告

日期：2026-11-25　版本：0.10.0　环境：Windows，venv，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **883 passed, 1 skipped**（ch09 结束时 827；旧命令表的单元测试已迁移到新包） |
| `pytest -q -p nonet`（断网） | 883 passed，拦截外部访问 0 次 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.10.0` |
| 真机 e2e `scripts/acceptance/ch10/e2e.py` | **23/23 PASS** |
| checklist | C1–C44、E1–E8 全部通过（52/52） |

跳过的 1 个仍是 ch06 的符号链接用例（本机无权创建符号链接）。

## 编译与测试（C1–C5）

- C1 `test_command_registry::test_command_package_has_no_ui_framework`：在全新解释器里只导入 `mycoder.command`，`textual` 不在 `sys.modules`。command 包源码不导入 rich/textual；`rich` 是既有的 `mycoder.prompt`（环境信息）间接带入的。
- C2–C5 见上表。

## 注册中心与解析（C6–C11）

`tests/test_command_registry.py`（注册与解析合在一个文件）：
- 6 种冲突情形：重名、别名撞名字、名字撞别名、别名撞别名、同一命令内别名重复、别名与自身名字重复。每种都抛 `CommandError`，信息形如「命令名冲突：/h 已被 /help 使用」，被拒的命令不会留下任何登记。
- 不合法名字：`Help`、`1x`、`a b`、空串、`-x`、`x/y`。
- 大小写与别名查找；隐藏命令能被查到，但不出现在列表、补全和 /help 中。
- 补全只按名称前缀；`/q` 不会匹配到别名 quit。
- help 两列按显示宽度对齐（`/plan [任务]` 里的中文按两列宽计算）。
- 解析：17 个用例，覆盖 `/Help`、多空格参数、`/home/a.py 是什么`、`/`、`//help` 等。

`test_command_builtins::test_twelve_builtins`：恰好 12 条命令，类型分布、只有 /plan 接受参数、只有 /exit 在忙碌时可用、3 个别名。

## 分发与执行类型（C12–C19）

- **界面用例：**
  - `test_tui_commands`：未知命令、多余参数（5 条命令）、路径作为普通消息。
  - `test_busy_rules`：回复中 `/status` 照常输出；6 条界面/提示词命令提示「请等待当前任务完成」并清空输入框；普通消息仍退回输入框。
  - `test_exit_while_busy`：回复中 `/exit` 先取消回复再退出。
  - `test_tui.py::test_plan_rejected_while_busy`：期望改为新规则（提示并清空），原来是把文本退回输入框。
- **替身接口：** `test_command_builtins` 的 `test_dispatch_messages`、`test_busy_rules`、`test_failing_handler`（handler 抛异常时提示「/boom 执行失败：ValueError」，日志不含异常详情）、`test_log_has_no_arguments`（日志为 `command: /plan (ui)`，不含参数）。
- **纯本地命令不改历史、不调模型：** `test_help_and_aliases`、`test_status_matches_the_app` 在命令前后核对请求数与历史条数；真机 E1 也确认了这一点。

## 12 条命令（C20–C31）

| 条目 | 证据 |
|---|---|
| C20 /help | `test_help`（替身）、`test_help_and_aliases`（界面，`/help`、`/h`、`/HELP` 输出完全相同） |
| C21 /status | `test_status_matches_the_app`：一轮对话后显示「输入 120 · 输出 7」，工具数等于注册表数量，模型为 fake-model，目录为 cwd |
| C22 /memory | `test_memory_without_files`、`test_memory_lists_files`（指令文件路径、用户笔记目录、MEMORY.md 与笔记文件名；不存在的指令文件不列出；/status 显示「1 条」） |
| C23 /permission | `test_permission_follows_mode`（Shift+Tab 前后各执行一次） |
| C24 /session | `test_session_command`（说话前带「（尚未写入）」，说话后不带） |
| C25/C26 /plan、/do | `test_plan_and_do_unchanged`：提示文案与 ch09 相同；`/do` 显示为 `/do`，请求最后一条是执行指令；`/plan 任务` 会发出任务 |
| C27 /compact | ch08 的 4 个用例原样通过 |
| C28 /resume | `test_tui_resume.py` 12 个用例全部通过 |
| C29 /clear、/new | `test_clear_starts_a_new_session`：新会话 id、历史为空、token 归零、对话区只剩横幅和就绪行、旧存档逐字节不变、新会话目录在说话前不会创建；新会话说话后 /resume 列表里只有旧会话；`/new` 再开一个会话 |
| C30 /review | `test_review`：显示 `/review`，请求内容为审查指令，存档首行是这条用户消息。恢复会话重绘历史时，这条消息也显示为 `/review` |
| C31 /exit、/quit | `test_exit_and_quit` |

## 补全菜单（C32–C40）

`tests/test_tui_completion.py` 共 10 个用例：
- 菜单的位置在输入框之下、状态栏之上（比较两者的 region）。
- 8 行窗口随 ↓ 滚动，到底后停住，↑ 能回到顶部，输入框文本始终不变。
- `/s` 只剩两项；`/q` 显示无匹配。
- ↓ 加 Enter 执行第二项。
- Tab 补成 `/status `（不执行）；`/pl` 加 Tab 后继续输入任务，可以进入计划模式并发出任务。
- Esc 关闭菜单、保留文本，再输入字符时菜单重新出现。
- 回复进行中，菜单打开时按 Esc 只关闭菜单，不取消回复；菜单关闭后 Esc 又能取消回复。
- 删空、输入空格、Ctrl+J 换行时菜单都会关闭。
- 无匹配时 Tab 不做任何事，Enter 得到未知命令提示。
- 菜单关闭时 ↑ 移动光标，Enter 正常发送多行消息。

## 集成（C41–C44）

- C41 `test_ready_text_only_mentions_help`、`test_unknown_command`。
- C42 状态栏相关的既有用例全部通过；/clear 只清空 token 显示，不改动模式徽章。
- C43 `test_cli::test_command_conflict_stops_startup`：返回码 1，stderr 含「命令注册失败」和「/help」，界面没有启动。真机 E8 用真实 cli 子进程复现了同样结果。
- C44 `test_startup_loads_instructions_memory_and_cleans`：App 拿到 12 条命令，`instruction_files` 为项目里的 MYCODER.md。

## 端到端（真实 deepseek，23/23）

```
E1 纯本地命令
  PASS  E1: /help 12 行、字典序
  PASS  E1: /status 6 行、Token 为 0、工具数一致、记忆 1 条  — Token  输入 0 · 输出 0
  PASS  E1: /permission 显示 default
  PASS  E1: /session 尚未写入
  PASS  E1: /memory 列出 MYCODER.md 与笔记
  PASS  E1: 全程无模型请求
E2 补全菜单
  PASS  E2: /s 只剩 session、status
  PASS  E2: ↓ Enter 执行 /status
  PASS  E2: Esc 关闭菜单、保留文本
E3 /plan 与 /do
  PASS  E3: /plan 切到 PLAN
  PASS  E3: /do 切回 DEFAULT 并得到回复
  PASS  E3: 存档有执行指令用户消息
E4 /review
  PASS  E4: 对话区显示 /review、模型有回复
  PASS  E4: 存档新增含「审查」的用户消息
E5 回复中的命令
  PASS  E5: 回复中 /status 输出、/clear 被拒  — busy=True
E6 /clear 后 /resume
  PASS  E6: /clear 新会话、token 归零、对话区清空
  PASS  E6: /resume 列表含旧会话
  PASS  E6: 恢复后能回答旧会话内容
E7 未知命令与多余参数
  PASS  E7: 提示正确且无模型请求
E8 命令名冲突阻止启动（真实 cli 子进程）
  PASS  E8: 退出码 1、报错含冲突名  — rc=1
日志检查
  PASS  日志记录命令名与类型 / 日志里没有命令参数与对话正文 / 日志里没有 api_key
```

## 开发中的调整

| 问题 | 处理 |
|---|---|
| UI 协议方法 `mode()`、`cwd()` 与 App 已有属性重名 | 改名为 `current_mode`、`work_dir`；同时把 `set_mode`、`quit` 改为 `set_permission_mode`、`exit_app`，避免与 Textual 的方法撞名。plan/task 已同步 |
| 补全菜单的 `offset` 字段覆盖了 Textual 部件的 CSS `offset` 属性，导致界面无法构建 | 改名为 `top` |
| 回复中输入界面类命令：ch06 时把文本退回输入框，现在按 F9 提示「请等待当前任务完成」 | 按 spec 更新 `test_plan_rejected_while_busy` 的期望 |
| 恢复会话重绘历史时，/review 的预设文本会整段显示 | 和 /do 一样显示为命令本身（`/review`） |
