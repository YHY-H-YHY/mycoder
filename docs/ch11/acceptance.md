# ch11 Skill 系统 验收报告

日期：2026-11-27　版本：0.11.0　环境：Windows，venv，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **965 passed, 1 skipped**（ch10 结束时 883；ch10 中 `/review` 的用例已迁移） |
| `pytest -q -p nonet`（断网） | 965 passed，拦截外部访问 0 次 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.11.0` |
| 真机 e2e `scripts/acceptance/ch11/e2e.py` | **17/17 PASS** |
| checklist | C1–C41、E1–E8 全部通过（49/49） |

跳过的 1 个仍是 ch06 的符号链接用例（本机无权创建符号链接）。

## 编译与测试（C1–C5）

- C1–C4：结果见上表。
- C5 `test_skills_parser::test_skills_package_does_not_import_textual`：在子进程里只导入 `mycoder.skills`，`textual` 不在 `sys.modules` 里。

## 定义与解析（C6–C11）

`tests/test_skills_parser.py`：
- 字段完整解析；`tools` 写成列表和写成逗号字符串，结果相同。
- 12 类坏文件逐一给出中文原因。
- BOM/CRLF 文件、多行 description 都能解析。
- 附带文件枚举：上限 50 个、最深 3 层；跳过隐藏文件、`__pycache__` 和 `SKILL.md`。

`test_skills_render`：
- `$ARGUMENTS` / `$SKILL_DIR` 被替换。
- 正文没有 `$ARGUMENTS` 时，追加「## 用户输入」一节。

C11：
- `test_skills_catalog`：一个坏文件和两个好文件放在一起，坏文件跳过，好的照常加载。
- `test_cli::test_skill_warnings_become_notices`：启动提示为 ⚠ 开头，并含坏文件路径。
- `test_tui_skills::test_startup_notices`：界面上同样显示这条提示。

## 三级目录（C12–C14）

`test_skills_catalog`：
- 三级覆盖：项目级先于用户级，用户级先于内置；逐级删除后回退到下一级。
- 同一级重名时保留排序靠前的一个，并给出提示。
- `test_builtin_samples`：commit、review、test 加载时没有警告，模式、context、白名单都与 spec F6 一致；review 带附带文件 `checklist.md`，正文引用了它。

## 两阶段加载（C15–C21）

`tests/test_loop_skills.py`：
- `test_catalog_only_names`：系统提示词只含名字和说明；没有 Skill 时，与 ch10 逐字节相同。
- `test_load_skill_pins_and_narrows`：工具结果不含正文；下一次请求的环境段有完整正文；后续轮次依然有，因为它不在历史里。
- 未知名字的错误覆盖在 `test_skills_tool::test_unknown_name`。
- C17 `test_skills_tool`：附带文件读取成功；越界、绝对路径、不存在、超过 100 KB、二进制、单文件型这几种情况都被拒绝。
- C18 `test_plan_mode_keeps_load_skill`：计划模式和收窄白名单时，请求里都有 `load_skill`；它是只读工具，不弹确认。
- C19 `test_order_replace_and_unrestricted`：多个 Skill 按激活顺序出现，再次激活同名 Skill 时原位替换。
- C20 `test_compaction_keeps_active_skills`：手动压缩后，下一次请求仍带正文。
- C21：
  - `test_new_session_clears`：换会话后（`/clear`、`/resume` 都会换会话），环境段没有已激活的 Skill，工具不再收窄。
  - 界面侧见 `test_tui_skills::test_inline_skill`。

## 执行模式（C22–C28）

- C22 `test_tui_skills::test_inline_skill`：对话区显示 `/note 只看文档`；最后一条用户消息是执行要求；环境段有带参数的正文；回复留在主历史。
- C23 `test_fork_none`、`test_fork_context[recent|full]`：初始历史分别是 0 条、12 条（3 轮，以用户消息开头）、20 条。
- C24：
  - 子请求的工具是白名单加 `load_skill`。
  - `test_fork_review_skill`：子对话的工具行显示在对话区。
- C25：
  - `test_fork_with_tools_keeps_main_history_clean`：主历史只多两条，且没有 tool_calls。
  - 界面用例：`conversation.jsonl` 存档也只有这两条。
- C26 `test_fork_error` / `test_fork_cancel` / `test_fork_empty_reply`：助手消息是「（Skill「x」未完成：请求出错 / 用户已取消 / 子对话没有输出）」。
- C27 `test_tui_skills::test_fork_model_selection`：`model` 写供应商名时，用该供应商；写模型名时，用当前供应商并替换模型名；inline 模式忽略 `model`。
- C28 `test_load_skill_fork_skill_only_pins`：只有两次请求，没有开子对话，正文被钉住。

## 工具白名单（C29–C32）

- C29：白名单加 `load_skill`，按注册顺序排列；再激活一个不限工具的 Skill 后，恢复为全部 7 个工具。
- C30 `test_blocked_tool_is_not_run`：探针工具没有被调用，结果是「未开放工具 probe」。
- C31：
  - `test_cli::test_unknown_whitelist_tool_stops_startup`：退出码 1；stderr 有 Skill 名、路径、错误的工具名和正确的工具名；界面没有创建。
  - `test_mcp_tools_count_as_known`：MCP 工具算作已知；MCP 没连上时，同一个 Skill 校验失败。
  - 真机见 E8。
- C32 `test_hot_update_clash_and_unknown_tool`：运行中出现带未知工具的 Skill 时，只停用它，界面有提示，其它 Skill 不受影响。

## 命令集成与热更新（C33–C39）

- C33 `test_builtin_skill_commands_in_help_and_menu`：`/help` 中三条命令都形如 `/x [参数] … [skill]`，共 15 行；`/r` 的补全菜单是 resume、review；`/review` 运行 review Skill（见 `test_fork_review_skill`）。
- C34 `test_skill_command_while_busy`：回复进行中运行 Skill 命令，提示「请等待当前任务完成」。
- C35：`test_command_builtins::test_skill_commands`、`test_cli::test_skill_warnings_become_notices`、`test_hot_update_clash_and_unknown_tool`。
- C36：`test_command_builtins::test_skills_command`，以及界面上的 `/skills`（`* note inline 项目 …`）和空列表提示。
- C37–C38 `test_hot_update`：
  - 修改正文后，下一次运行用的是新正文。
  - 文件改坏后，沿用旧版本并提示「重新读取失败」。
  - 新增、删除都会更新 `/help`、命令表和系统提示词。
  - `test_menu_opening_refreshes`：输入 `/` 打开菜单时会刷新。
- C39 `test_command_builtins::test_twelve_builtins`：内置命令仍是 12 条，`/skills` 替换了 `/review`；`test_cli`：启动后共 15 条命令，其中 Skill 命令为 commit、review、test。

## 日志与隔离（C40–C41）

- C40 `test_skills_tool::test_activates_without_returning_body`：日志里没有正文；真机日志检查同样通过（见下文）。
- C41 `test_fork_with_tools_keeps_main_history_clean`：子对话第二次请求时，主历史长度仍为 4。

## 端到端（真实 deepseek）

```
E1 系统提示词含目录且只含名字说明 / /skills 列出三个内置 Skill      PASS ×2
E2 模型调用 load_skill 且规程被钉住 / 回复遵循规程（含暗号）         PASS ×2
E3 /commit 产生新提交（1->2）/ 工具都在白名单内（bash）/ 白名单生效  PASS ×3
E4 /review 子对话工具行 7 条 / 主历史只多两条、最后一条非空          PASS ×2
E5 /test 汇报了失败的 test_add                                     PASS
E6 修改正文后用新内容 / 新增出现在 /help、删除后消失                 PASS ×2
E7 /clear 后激活清空、工具恢复为全部                                PASS
E8 真实 cli 子进程退出码 1，stderr 含 read_flie                     PASS
日志：记录 Skill 名与模式 / 没有正文、参数（暗号、ARGSECRET）/ 没有 api_key   PASS ×3
RESULTS: 17/17 PASS
```

## 与 mewcode 目标文档的差异

- 存放位置分三级，项目 > 用户 > 内置，按用户要求执行。
- 不做市场分发、远程安装和版本管理。
- 白名单里有未知工具时，启动报错退出；运行中热更新遇到未知工具，只停用该 Skill。
- 原先的内置命令 `/review` 改由内置 review Skill 提供；新增 `/skills`，内置命令仍是 12 条。
- `load_skill` 带 `file` 参数可读取附带文件，因为沙箱不允许 `read_file` 读项目外的内置或用户 Skill 目录。
