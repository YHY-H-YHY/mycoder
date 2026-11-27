# ch12 Hook 生命周期挂钩系统 验收报告

日期：2026-11-27　版本：0.12.0　环境：Windows（Hook shell 为 PowerShell），venv，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **1139 passed, 1 skipped**（ch11 结束时 965） |
| `pytest -q -p nonet`（断网） | 1139 passed, 1 skipped，拦截外部访问 0 次 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.12.0` |
| 真机 e2e `scripts/acceptance/ch12/e2e.py` | **25/25 PASS** |
| checklist | C1–C33、E1–E8 全部通过（41/41） |

跳过的 1 个仍是 ch06 的符号链接用例（本机无权创建符号链接）。

新增测试文件：

| 文件 | 用例函数 | 内容 |
|---|---|---|
| `test_permission_matcher.py` | 14 | `=` `~` `!` 前缀、转义、hook glob、`match` 规格、权限规则接入 |
| `test_hook_loader.py` | 13 | YAML 加载、合并、各类错误、时长、条件求值、不导入 textual |
| `test_hook_actions.py` | 17 | 真实 PowerShell 子进程与本地 HTTP 服务 |
| `test_hook_engine.py` | 13 | 顺序、拦截、only_once、async、drain、取消、后台串行 |
| `test_loop_hooks.py` | 22 | 每个事件在 Agent 中的触发时刻与字段、注入、fork |
| `test_tui_hooks.py` | 8 | 会话事件、拦截后退回原文、Esc、`/resume`、`/hooks` |

另外 `test_cli.py` 加 3 个、`test_command_builtins.py` 加 1 个；内置命令数相关的旧用例改为 13 条。

## 编译与测试（C1–C5）

- C1–C4：结果见上表。
- C5 `test_hook_loader::test_hook_package_does_not_import_textual`：在子进程里只导入 `mycoder.hook`，`textual` 不在 `sys.modules` 里。

## 匹配语法（C6–C12）

- C6–C9 `test_permission_matcher::test_compile_pattern_command / test_path_and_hook_globs`：
  - `=git status` 不命中 `git status -s`；
  - `~^npm (install|test)$` 不命中 `npm run dev`；
  - `!~^rm`、`!=foo`、`!git *` 嵌套正确；
  - `\=x` `\~x` `\!x` 是按字面开头的 glob。
- C10 `test_compile_errors` + `test_invalid_rule_warning_has_reason`：坏模式被跳过，警告里有规则文本和原因，同文件其它规则照常生效。
- C11 `test_allow_must_cover_every_segment`：
  - `Bash(!~^rm)` 不放行 `ls && rm x`；
  - `Bash(~^git )` 不放行 `git status; rm y`；
  - 只有精确匹配和不含通配符的 glob 能整体覆盖一条命令。
- C12：ch06 起的权限测试一条没改，全部通过；`test_exact_pattern_escapes_prefix_chars` 确认自动生成的永久规则遇到 `=`/`~`/`!` 开头的命令时会转义。

## 加载与校验（C13–C16）

`test_hook_loader`：
- C13 `test_merge_order_and_duplicates`：项目级在前；同名（跨文件和同文件内）保留先加载的一条，并给出警告。
- C14 `test_entry_errors`（参数化 29 例）+ `test_file_errors`：每类错误都有带文件和 Hook 名的警告，只跳过出错的那一条。
- C15 `test_missing_and_empty_files`：文件不存在时没有警告，来源里不出现。
- C16 `test_conditions` + `test_field_text`：嵌套字段、缺字段按空串、bool 转 `true`/`false`、Windows 路径匹配 `**/*.py`、all_of / any_of。

## 动作（C17–C20）

`test_hook_actions`（真实子进程和本地服务）：
- C17：
  - stdin 是排好序的单行 JSON，中文原样保留；
  - 退出码 0 为 ok；
  - 拦截事件中退出码 2 为 blocked，原因取自 stderr；非拦截事件中为 failed；
  - 退出码 1 为 failed；
  - 超时和取消都会终止进程树。
- C18：
  - 没有 body 时发 POST，内容为 JSON；
  - 模板能渲染 `{event}` 和 `{tool_input[path]}`；
  - `decision: block` 为拦截；
  - 500、连接被拒、超时都是 failed；
  - 回环地址不走系统代理。之前本机代理对 localhost 返回 502，所以这样处理。
- C19 `test_prompt_queues`、`test_subagent_placeholder`。
- C20 `test_crashing_action_is_a_failure`、`test_hook_engine::test_crashing_runner_is_skipped`。

## 执行控制（C21–C24）

`test_hook_engine`：
- `test_order_and_event_filter`、`test_first_block_wins`；
- `test_only_once_per_state`：失败也算执行过一次；
- `test_async_rule_does_not_wait_or_block`、`test_drain_cancels_leftovers`、`test_cancel_propagates`。

`test_loop_hooks::test_cancel_during_prompt_check` 和 `test_hook_actions::test_shell_cancel_kills` 补充覆盖 C24。

## 生命周期与集成（C25–C33）

- C25 每个事件：
  - 会话事件：`test_tui_hooks::test_session_events_on_start_and_clear` 覆盖启动和 `/clear`；`test_resume_fires_end_then_resume` 覆盖 End→Resume，退出时 End 只发一次；
  - UserPromptSubmit：`test_prompt_allowed_and_unchecked`；`test_tui_hooks::test_commands_are_not_checked` 确认 `/do` 不触发；
  - Stop：`test_pre_user_message_each_request_and_stop_once`；`test_stop_not_on_error_or_cancel`；`test_fork_fires_stop_once_and_shares_only_once`；
  - PostToolUse：`test_post_tool_use_payload`；`test_post_tool_use_after_denied_and_long_result` 覆盖用户拒绝时 `is_error` 为 true，以及结果截到 2000 字；
  - 压缩事件：`test_compact_events`（manual）、`test_auto_compact_events`（auto）、`test_compact_nothing_to_do_fires_nothing`、`test_compact_failure_skips_post`；
  - Notification：`test_notification_on_approval`；error 由 `test_stop_not_on_error_or_cancel` 覆盖，detail ≤ 200 字。
- C26 `test_pre_tool_use_block_becomes_tool_result`：
  - write_file 被拦，没有弹出确认；
  - 结果是 `[hook guard] 禁止写文件`；
  - 第二次请求里能看到这条结果。

  `test_pre_tool_use_before_permission` 确认 Hook 在用户确认之前执行。
- C27：
  - `test_pre_tool_use_condition_and_invalid_calls`：参数无效的调用不触发；
  - `test_pre_tool_use_skips_plan_mode_rejections`：计划模式拦下的调用不触发；
  - `test_pre_tool_use_skips_skill_whitelist_rejections`：白名单拦下的调用不触发。
- C28：
  - `test_session_start_prompt_reaches_first_request_once`：只在第一次请求出现，不进历史；
  - `test_plan_reminder_then_hook_prompts`：排在计划提醒之后，两条 prompt 按顺序。
- C29：
  - `test_tui_hooks::test_blocked_message_goes_back_to_input`：拦截后的处理；
  - `test_escape_during_check_gives_text_back`：等待期间按 Esc，原文退回，没有「已取消」，也没有请求。
- C30 `test_no_hooks_changes_nothing`：引擎为空时 Agent 视为没有 Hook，补充提醒为空，也不发出 PromptChecking。
- C31：
  - `test_command_builtins::test_hooks_command`：分组按生命周期顺序，有 `[once]` / `[async]` 标记和来源，回复进行中可用；
  - `test_tui_hooks::test_hooks_command / test_no_hooks_command`；
  - `test_builtins` 确认共 13 条。
- C32 `test_cli::test_hooks_loaded_with_warnings_and_notice / test_user_hooks_only_no_project_notice / test_no_hooks_files`：
  - 警告打印到 stderr，同时作为 ⚠ 提示；
  - 只有项目级 Hook 才显示安全提示；
  - 退出时调用 `finish_hooks`，执行 SessionEnd，再最多等 5 秒。
- C33：`test_hook_actions::test_shell_other_exit_fails` 确认日志里没有 payload；真机日志检查见下文。

## 端到端（真实 deepseek）

```
加载无警告 / 启动提示「已启用 7 条项目级 Hook」                          PASS ×2
E1 结果为 [hook block-write] … / 文件未创建 / 模型继续回应               PASS ×3
E1 同一 Hook 换成退出码 0 后文件被创建                                    PASS
E2 只有第一次请求带注入文本（2 次请求）/ 回复里出现暗号                   PASS ×2
E3 hello.py 写入 / 对话 2.7s 结束时后台命令未完成 / 随后产生标记文件       PASS ×3
E4 拦截提示 / 原文退回输入框 / 历史和请求数不变                           PASS ×3
E5 本地服务收到 1 次 Stop POST，session_id 正确                           PASS
E6 bash 被 http 拦截 / read_file 正常 / 服务收到两种 payload               PASS ×3
E7 stderr 有三条警告 / 启动未中止，只有 fine 生效                          PASS ×2
E8 /hooks 列出 8 条和两个来源 / only_once 1 -> 2（/clear 后再次执行）       PASS ×2
日志：有 Hook 名与结果 / 没有 payload 内容（暗号、QUINCE、NOTE-OK）/ 没有 api_key   PASS ×3
RESULTS: 25/25 PASS
```

调试中修过两处脚本问题，都不是功能缺陷：
- E2 的「回复遵循注入」原先只看最后一条回复。按设计，注入只出现在下一次请求里，模型先调用工具时，暗号会出现在第一段回复中。改为检查本轮所有助手消息。
- E7 在已有事件循环中直接调用 `cli.run`（它内部用 `asyncio.run`），改为在线程中调用。

## 与 mewcode 目标文档的差异

- 配置文件是 `.mycoder/hooks.yaml`（项目级）和 `~/.mycoder/hooks.yaml`（用户级），项目级先执行。
- Hook 运行时的失败只写日志，不打断，也不弹提示（按用户「只记日志」的要求）；加载错误在启动时打到 stderr，同时显示为 ⚠ 提示。
- shell 动作与 bash 工具共用同一个 shell，Windows 上是 PowerShell。
- 条件复用权限规则的匹配器：权限规则同时获得 `=`、`~`、`!` 前缀和 `\` 转义。
- 新增 `/hooks`，内置命令变为 13 条。
- 新增项目级 Hook 的安全提示（F32）。
- E7 在进程内调用真实的 `cli.run`，只把 TUI 的运行替换掉，因为真实子进程会被全屏界面卡住。
- 子 Agent 动作只是占位；只跑一次不跨进程持久化；没有显式优先级（均按需求不做）。
