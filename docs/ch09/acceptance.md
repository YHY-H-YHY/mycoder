# ch09 项目记忆与会话持久化 验收报告

日期：2026-11-25　版本：0.9.0　环境：Windows，Python 3.10 venv，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **827 passed, 1 skipped**（ch08 基线 719 + 新增 108） |
| `pytest -q -p nonet`（断网） | 全部通过 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.9.0` |
| 真机 e2e `scripts/acceptance/ch09/e2e.py` | **26/26 PASS** |
| checklist | C1–C58、E1–E9 全部通过（67/67） |

## 编译与测试（C1–C5）

- C1 `import mycoder, mycoder.session, mycoder.memory, mycoder.instructions` 正常导入，exit 0。
- C2 827 passed, 1 skipped（跳过的是 ch06 的 `test_permission_sandbox.py:87`：本机无权创建符号链接）。
- C3 ruff 无告警。
- C4 `test_concurrent_appends`（8 个线程各追加 50 段，共 800 行，行数完整且全部可解析）、`test_updates_run_one_at_a_time`（两次记忆更新串行执行）。
- C5 `mycoder 0.9.0`。

## 项目指令文件（C6–C15）

`tests/test_instructions.py` 共 15 个用例：三层顺序与优先级说明（C6），只有项目根一处文件（C7），没有任何文件（C8；另有 `test_prompt_builder::test_instructions_and_memory_parameters`，断言空参数时与 ch08 输出逐字节相同），include 路径相对于写 include 的文件（C9），链式与菱形 include（C10），深度上限（C11），环路（C12），项目级和用户级越界（C13），二进制文件与不存在的文件（C14），加载耗时 < 200ms（C15）。真机 E2 观察到项目级指令排在用户级之前。

## 会话存档（C16–C23）

- C16 `test_session_id_format_and_unique`、`test_parse_session_time_rejects`（旧格式 id 返回 None）。
- C17 `test_tui_resume::test_turn_is_archived`：发消息前没有会话目录。
- C18/C19 `test_turn_is_archived`、`test_tool_turn_is_archived_in_order`；真机 E1、E4 也覆盖了这两项。
- C20 `test_compaction_writes_marker`、`test_compact_marker_then_only_new_history_loaded`。
- C21 `test_visible_immediately_without_close`。
- C22 `test_unwritable_directory_is_logged`。
- C23 `test_append_is_fast`（取中位数，< 10ms）。

## 会话恢复（C24–C38）

`tests/test_tui_resume.py` 共 12 个用例：列表、过滤、上下键、Esc（C24–C29），恢复、重绘、追加（C30、C35；被恢复的会话文件行数 +2，原来的新会话文件不变），坏行（C31），孤立工具调用修复与重写文件（C32），7 小时间隔提醒只在内存里、文件中没有（C33），历史过大时恢复后立即压缩（C34），忙碌时提示（C36），没有可恢复会话（C37），恢复失败时保留当前会话。C38 `test_list_fifty_sessions_fast` 测得 < 500ms。

> 说明：Windows 杀毒软件会拖慢新写入文件的第一次打开（50 个文件首次约 2.8s，之后约 0.02s）。为了测的是 mycoder 本身而不是杀毒扫描，该用例先预热一次再计时。

## 会话清理（C39–C42）

`test_clean_expired`、`test_clean_expired_continues_after_failure`、`test_cli::test_startup_loads_instructions_memory_and_cleans`（通过真实的 `cli.run` 启动），以及 `test_run_app_cleans_in_background_and_waits_for_memory`：App 启动时清理仍在进行，`run_app` 返回前会等清理完成。真机 E9 也覆盖了清理。

## 自动笔记（C43–C54）

`tests/test_memory.py` 共 19 个用例，覆盖增、改、删、非法动作、frontmatter、索引截断、不带工具的请求、静默失败、串行执行。`tests/test_loop_memory.py` 共 10 个用例：每第 5 轮触发、关键词立即触发、工具轮只计一次、失败或取消的轮次不计数、更新挂起时下一轮不受阻、索引变化后刷新系统提示、索引不变时系统提示保持不变。

## 集成（C55–C58）

- C55 `test_conversation::test_no_callbacks_unchanged`，ch08 原有用例全部通过。
- C56 `test_startup_loads_instructions_memory_and_cleans`。
- C57 `test_run_app_cleans_in_background_and_waits_for_memory`：退出前打印「正在保存记忆…」，然后调用 `wait_background(15.0)`。
- C58 真机 e2e 跑完后检查新增日志：不含 api_key、对话正文（「电商系统」「FastAPI」）、笔记正文；只含 `session resumed:` 等结构化记录。

## 端到端（真实 deepseek，26/26）

```
E1/E4/E5 冷启动、工具记录、记忆
  PASS  E1: 会话 id 为新格式  — 20261125-145335-714f
  PASS  E1: 收到回复
  PASS  E1: JSONL ≥2 行、均可解析、首行有 model  — lines=2
  PASS  E4: 新增 ≥4 行，含 tool_calls 与 tool_results  — new=4
  PASS  E4: 回复含项目名 shop
  PASS  E5: 生成笔记文件且 MEMORY.md 有对应行  — notes=1
  PASS  E5: 系统提示已带上新索引
  PASS  E1: 退出后会话目录保留
E6 /resume 恢复并继续
  PASS  E6: 列表含上一会话并恢复
  PASS  E6: 显示「已恢复会话」  — 已恢复会话 20261125-145335-714f，共 8 条消息
  PASS  E6: 回答含「电商」
  PASS  E6: 被恢复会话的 JSONL 行数增加
E7 新会话的记忆注入
  PASS  E7: 启动时系统提示带记忆索引
  PASS  E7: 回答含「电商」
E8 坏行与崩溃尾行
  PASS  E8: 含坏行的会话恢复成功
  PASS  E8: 恢复后能继续对话
  PASS  E8: 新消息另起一行（不粘在半行上），只有两行坏行
E2/E3 项目指令与 @include
  PASS  E2: 项目级排在用户级前面
  PASS  E2: 回复以「喵~」开头  — 喵~ 你好！
  PASS  E3: @include 的暗号规则被遵守
E9 过期会话清理（经 cli.run_app 启动路径）
  PASS  E9: 31 天前的目录被删除
  PASS  E9: 1 天前的目录与旧格式目录保留
  PASS  E9: 启动不等待清理（秒级）  — 0.00s
日志检查
  PASS  日志记录了会话恢复 / 日志里没有对话正文 / 日志里没有 api_key
```

用户级目录（`~/.mycoder`）在脚本里换成了隔离的临时目录，不会读写真实的用户指令和笔记。

## 验收中发现并修复的问题

| 问题 | 修复 |
|---|---|
| 进程崩溃后，存档末尾可能留下没有换行的半行；恢复后的第一次追加会接在这半行后面，把新消息也写坏 | `SessionWriter` 打开已有文件时，如果末尾不是换行，先补一个换行。新增用例 `test_writer_after_crash_does_not_glue_onto_half_line`；真机 E8 验证 |
| `pyproject.toml` 版本号改动时被 PowerShell 写入 BOM | 改为无 BOM 写回 |
| 一个计时用例受 Windows 杀毒首次扫描影响 | 先预热再计时（见 C38 说明） |
