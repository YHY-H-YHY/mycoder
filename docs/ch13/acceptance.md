# ch13 SubAgent 机制 验收报告

日期：2026-11-28　版本：0.13.0　环境：Windows，venv，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **1262 passed, 1 skipped**（ch12 结束时 1139） |
| `pytest -q -p nonet`（断网） | 1262 passed, 1 skipped，拦截外部访问 0 次 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.13.0` |
| 真机 e2e `scripts/acceptance/ch13/e2e.py` | **26/26 PASS**（约 25 秒） |
| checklist | C1–C37、E1–E6 全部通过（43/43） |

跳过的 1 个仍是 ch06 的符号链接用例（本机无权创建符号链接）。ch12 的 1139 个旧用例没有改动，全部照常通过。

新增测试文件：

| 文件 | 用例函数 | 内容 |
|---|---|---|
| `test_subagent_parser.py` | 7 | frontmatter 全字段、默认值、dontAsk、BOM/CRLF、10 种致命错误、5 种警告回退、读文件 |
| `test_subagent_catalog.py` | 7 | 内置 3 角色、三层覆盖（不区分大小写）、坏文件/同层重名、内置损坏抛异常、fork 定义、不导入 textual |
| `test_subagent_fork.py` | 5 | 占位工具结果、复制不改原列表、boilerplate 检测 |
| `test_tool_filter.py` | 3 | 过滤顺序（全局禁止 → 后台白名单 → 黑名单 → 白名单）、`mcp__` 保留 |
| `test_agent_tool.py` | 29 | 定义式 / Fork、模式、权限、三种转后台、取消、错误、模型选择、嵌套拦截、并行 |
| `test_loop_subagent.py` | 15 | run_to_completion 各结局、审批标签、dontAsk、tool_guard、通知注入一次、fork Skill 工具 |
| `test_task_manager.py` | 11 | 启动/完成/失败/停止、SendMessage 续派、审批路由、接管前台、退出取消、结果截断 |
| `test_task_tools.py` | 4 | TaskList / TaskGet / TaskStop / SendMessage 及错误 |
| `test_subagent_wiring.py` | 4 | `enable_subagent_background` 配置、cli 加载角色与警告、Skill 白名单可写子 Agent 工具 |
| `test_tui_subagent.py` | 8 | 工具注册顺序、前台审批、Esc 转后台/取消、后台审批框、完成提示与通知、退出取消 |

`tests/subagent_support.py` 是共用的测试辅助：按请求内容路由脚本的 `RouteProvider`，以及装好 Agent 工具和任务工具的主 Agent。

## 实现过程中调整的规格

- **全局禁止表加入 4 个任务工具**（F27 / G9）：`TaskList`、`TaskGet`、`TaskStop`、`SendMessage` 操控的是主 Agent 的后台任务，子 Agent 拿到它们没有意义（还能停掉兄弟任务）。测试 `test_custom_role` 发现它们漏进了定义式子 Agent 的工具列表，于是把它们与 `Agent` 一起放进 `ALL_AGENT_DISALLOWED_TOOLS`，spec 同步更新。Fork 子 Agent 的工具列表仍与父相同（缓存要求），这些工具在执行时被 tool_guard 拦下。

## 编译与测试（C1–C5）

- C1–C4：结果见上表。
- C5 `test_subagent_catalog::test_no_textual`：子进程里只导入 `mycoder.subagent`，`textual` 不在 `sys.modules`。

## 角色定义与目录（C6–C11）

- C6 `test_subagent_parser::test_full`：tools 用列表、disallowedTools 用逗号串，全部字段解析正确，正文成为系统提示。
- C7 `test_fatal`（10 个参数）+ `test_parse_file`：无 frontmatter、无结束标记、YAML 错误、缺 name、name 不合法（数字开头/空格/超长）、缺 description、tools / disallowedTools 类型错、非 UTF-8、文件不存在。目录加载时这些文件被跳过，警告带文件路径（`test_subagent_catalog::test_custom_and_bad_files`）。
- C8 `test_fallback_with_warning`：model 非字符串 → inherit；未知 permissionMode → 继承；maxTurns 为 0 或非数字 → 默认；background 非布尔 → false。每种只一条带路径的警告。
- C9 `test_dont_ask`：`dont_ask=True`，`permission_mode=None`（模式继承）。
- C10 `test_builtin`、`test_override`（3 组）、`test_custom_and_bad_files`：内置 Explore / general-purpose / Plan；项目 `explore` 覆盖内置 `Explore`；同层 `mine` / `MINE` 报「同一层重复」并保留第一个；插件层为空。
- C11 `test_broken_builtin_raises`。

## 工具过滤（C12–C14）

- C12 `test_tool_filter::test_filter`（8 组）：各层结果与注册顺序。
- C13 `test_agent_tool::test_explore_foreground`：Explore 请求里有 read_file，没有 write_file / edit_file / Agent。
- C14 `test_fork_prefix_and_cache_identity`：Fork 工具列表 == 父工具列表（含 Agent）；`test_fork_nesting_and_guard`：Fork 调 TaskList 得到「子 Agent 不能使用工具 TaskList」，read_file 照常执行。

## 子 Agent 运行时（C15–C18）

- C15 `test_loop_subagent`：`test_run_to_completion_text / _tools / test_max_turns / test_error_raises / test_cancel_raises`。
- C16 `test_build_child_isolation`：会话 id `{父}/agent-xxxx`，对话独立、memory 为空，provider / 权限引擎 / Hook 去重集合共享；`test_explore_foreground`：主历史只多 assistant + 工具结果 + 最终回复。
- C17 `test_plan_main_forces_plan_child`、`test_mode_inherited`（bypass 继承，无审批）、`test_custom_role`（角色 plan：工具只剩 read_file / glob / grep，maxTurns 2 生效）。
- C18 `test_model_selects_provider`（`model` 参数）、`test_role_model_selects_provider`（角色 model）。

## 权限（C19–C21）

- C19 `test_agent_tool::test_dont_ask`：`echo dont-ask-ok` 无审批执行，`rm -rf /` 仍被黑名单拒绝；`test_loop_subagent::test_label_and_dont_ask`。
- C20 `test_foreground_approval_label_and_shared_rules`：审批标题 `[来自 SubAgent general-purpose] Bash`；选「本会话允许」后主 Agent 的同一条 bash 不再询问。
- C21 `test_task_manager::test_background_approvals`：有回调时交给 on_approval，没有时 DENY。

## 后台任务（C22–C30）

- C22 `test_explicit_background`：立即返回 `async_launched`，本轮不等待；放开闸门后 completed，后台子 Agent 没有 Agent / TaskList。
- C23 `test_timeout_moves_to_background`（阈值 0.3 秒 → `timed_out_to_background`，计数器延续，同一任务完成）；`test_approval_time_not_counted`（审批拖 0.8 秒，仍在前台完成）。
- C24 `test_detach_moves_to_background`、`test_detach_reroutes_pending_approval`、`test_sink_reroutes_pending_on_background`。
- C25 `test_main_cancel_cancels_foreground_child`。
- C26 `test_failures`（3 组）、`test_stop`、`test_child_error_foreground_and_background`。
- C27 `test_task_tools` 4 个用例。
- C28 `test_send_message_reuses_id`、`test_name_taken_by_later_launch`。
- C29 `test_notifications_injected_once`（只进下一次请求的补充提醒，不进历史）、`test_tui_subagent::test_background_approval_and_notification`。
- C30 `test_background_disabled`（Fork 报「后台已禁用」，run_in_background 被忽略、阈值 0 也不转后台）、`test_subagent_wiring::test_config_flag*`、`test_tui_subagent::test_background_disabled_esc_cancels`。

## Fork（C31–C33）

- C31 `test_subagent_fork`。
- C32 `test_fork_prefix_and_cache_identity`：系统提示、工具列表与父首个请求相同；消息 = 父历史 + 在途 assistant（两个调用）+ 两条占位结果 + `FORK_BOILERPLATE + 任务`。
- C33 `test_fork_nesting_and_guard`（FORK_NESTED）、`test_nested_definition_child_refused`（SUB_NESTED）、`test_boilerplate_in_history_refused`。

## Skill fork 与集成（C34–C37）

- C34 ch11 的 `test_loop_skills` / `test_tui_skills` 全部通过；`test_loop_subagent::test_fork_skill_hides_subagent_tools`：没有白名单的 fork Skill 看不到 Agent 和任务工具，load_skill 仍在最后。
- C35 `test_tui_subagent` 8 个用例。
- C36 `test_subagent_wiring::test_cli_loads_agents_and_warns`：坏文件的警告进 stderr 和 ⚠ 提示，启动照常，自定义角色和内置角色都可用。
- C37 日志只记 label、模式、工具数、模型、任务 id 和状态；真机 E6 检查任务内容和 api_key 不在日志里。

## 端到端（E1–E6，真实 deepseek）

`scripts/acceptance/ch13/e2e.py`，无头 MyCoderApp + 临时项目与用户目录，26/26 PASS：

| 场景 | 结果 |
|---|---|
| E1 Explore | 主 Agent 调 Agent(Explore)，子 Agent 3 个请求都没有 write_file / edit_file / Agent，首条消息只有任务；子结果和最终回复都含文件里的暗号 |
| E2 后台 + 通知 | `run_in_background` + name=scout 立即返回；任务完成、对话区出现 ⚑ 提示；下一次请求的补充提醒带 `<task-notification>`（只这一次），主 Agent 回答引用了结果 |
| E5 任务工具 | 模型依次调用 TaskList、TaskGet、SendMessage（`resumed`），同一任务再次完成且回答正确，任务数仍为 1 |
| E3 Fork | fork 首个请求的系统提示、工具列表与父相同，消息以父请求为前缀；DeepSeek 报告缓存命中 **4096 / 4415** token |
| E4 权限 | 项目级 `runner`（dontAsk）跑 bash 无审批；general-purpose 跑 bash 弹出 `[来自 SubAgent general-purpose]` 审批，批准后执行 |
| E6 日志 | 有 `subagent Explore start`、`launched`、`resumed by SendMessage`；没有暗号、任务答案和 api_key |
