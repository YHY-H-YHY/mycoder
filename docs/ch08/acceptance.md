# ch08 上下文管理 验收报告

日期：2026-11-23　版本：mycoder 0.8.0　环境：Windows，Python venv，真实供应商为 `~/.mycoder/config.yaml` 中的第一个 deepseek 配置。

## 结论

checklist 共 61 项，全部通过（61/61）。

- 离线测试：719 passed、1 skipped（断网插件拦截外部连接 0 次），`ruff check src tests scripts` 无告警。
- 真机脚本：`scripts/acceptance/ch08/ui_smoke.py` 22/22 PASS。
- 新增测试 92 个，分布在 `test_context_*.py`、`test_loop_context.py`、`test_tui_commands.py`。另修改了 `test_config.py`、`test_errors.py`、`test_openai_compat.py`、`test_tui.py`。

## 验收中发现并修复的问题

真机 E1 / E3 前两轮出现「已压缩，token 从 22074 降至 24309」，即压缩后数字反而更大。离线测试的伪造数据覆盖不到这种情况。定位出三个原因，均已修复并补了测试：

| 问题 | 原因 | 修复 |
|---|---|---|
| 恢复信息重复附文件 | 最近读过的文件本来就原样保留在尾部，恢复信息又附了一遍 | 尾部工具调用里读、写、编辑过的文件不再附加 |
| 「降至 Y」口径不一致 | X 来自服务端锚点；Y 是锚点清除后按 字符 ÷ 3.5 估算的，代码文本实际约 4–5 字符/token，于是 Y 被高估 | Y 按压缩前锚点实测的 token/字符 比例换算 |
| 旧部分过小也压缩 | 尾部至少要 5 条消息，而每次读文件占 2 条；第一次压缩的旧部分只有用户一句话，生成的摘要反而更长 | 旧部分不足 2000 token 时视为无可压缩 |

开发阶段还补了两条规则，用来防止小窗口下反复压缩：

- 旧部分只剩上一次压缩产生的摘要时，不再压缩；
- 恢复文件的总预算不超过阈值的一半。

以上调整都已写回 spec.md（F5-2、F6-1、F10-2）和 plan.md 的技术决策表。

修复后第三轮真机结果：

- E1：`22303 → 20237`、`27099 → 20749`；
- E3：`22437 → 21208`。

## 真机端到端（`ui_smoke.py all`，第三轮）

```
E1 小窗口自动压缩（context_window=40000）
  PASS  E1: 出现「正在压缩上下文...」
  PASS  E1: 出现「已压缩，token 从 X 降至 Y」且 X > Y  — 22303→20237, 27099→20749
  PASS  E1: 压缩后模型继续完成任务（答出 ≥3 个类名）  — found=4
  PASS  E1: 历史以压缩摘要开头
  PASS  E1: 恢复信息含最近文件和工具清单
  PASS  E1: 未发生落盘时没有会话目录
E2 大工具结果落盘
  PASS  E2: tool-results 下出现完整结果文件（>50000 字节）  — files=1
  PASS  E2: 模型收到的是预览 + 保存路径
  PASS  E2: 回合正常结束
E3 /compact 与未知命令
  PASS  E3: 历史太短时 /compact 提示无需压缩
  PASS  E3: /compact 显示开始和前后 token  — 22437→21208
  PASS  E3: /compact 后历史变短  — 12 -> 8
  PASS  E3: 压缩后模型仍记得之前的工作  — m1.py m2.py m3.py
  PASS  E3: /foo 显示未知命令与命令列表
E4 非法 context_window 启动报错
  PASS  E4: 退出码 1，报错指明供应商与 context_window  — rc=1
  PASS  E4: 报错不含 api_key
日志检查（只输出 True/False）
  PASS  日志记录了自动压缩（触发方式与前后 token）
  PASS  日志记录了落盘条数与字节数
  PASS  日志记录了会话 id
  PASS  日志里没有 api_key
  PASS  日志里没有文件内容
  PASS  日志里没有摘要正文
RESULTS: 22/22 PASS
```

E1 里模型读完 4 个约 25 KB 的文件，期间自动压缩 2 次，最后答出全部 4 个类名，说明压缩后能接着完成任务。

## 逐项证据

### 会话与配置
- C1 `test_session_id_format_and_unique`、`test_two_runtimes_differ`
- C2 `test_session_dir_is_not_created`、`test_no_offload_no_session_dir`；真机 E1
- C3 在仓库里建 `.mycoder/sessions/1-test/tool-results/x` 后，`git status` 不显示它
- C4 `test_threshold`（64000 → 31000）、`test_context_window_configured`
- C5 `test_context_window_defaults`
- C6 `test_context_window_invalid`（7 种非法值）；真机 E4（`mycoder.exe` 退出码 1）
- C7 `test_estimate_with_anchor`、`test_estimate_without_anchor`
- C8 `test_manual_compact_reenables_auto`（压缩后无锚点）、`test_auto_compaction_before_request`（下一次 usage 重新锚定）
- C9 `test_request_chars_covers_system_tools_messages`、`test_message_chars_counts_reasoning_and_calls`

### 第一层落盘
- C10、C11 `test_single_large_result_is_saved`；真机 E2
- C12 `test_aggregate_limit_offloads_largest_first`、`test_aggregate_needs_several`（预览本身也计入合计）
- C13 `test_large_tool_result_offloaded`：后续请求与下一轮请求逐字节相同
- C14 `test_unwritable_dir_falls_back`
- C15 `test_large_tool_result_offloaded`：ToolFinished 里仍是完整结果
- C16 `test_multibyte_preview_not_broken`

### 第二层压缩
- C17 `test_auto_compaction_before_request`：第 0 次请求是摘要请求，不带工具
- C18 同上：历史首条以边界说明开头，含摘要，不含 `<analysis>` 的内容
- C19 `test_split_tail_rules`、`test_tail_kept_verbatim`、`check_pairs`
- C20 `test_instruction_lists_nine_sections`
- C21 `test_short_history_is_skipped_silently`、`test_split_none_when_old_part_is_tiny`
- C22 `test_summarize_ptl_drops`（每次请求的组数依次为 20、19、18、17、13、10、8）、`test_summarize_ptl_exhausted`
- C23 `test_circuit_breaker`（摘要请求 3 次，disabled 依次为 False、False、True，第 4 轮不再尝试）
- C24 `test_manual_compact_reenables_auto`
- C25 `test_recovery_has_recent_files_and_tools`、`test_long_file_truncated`、`test_recovery_skips_files_already_in_tail`、`test_small_window_recovery_stays_under_budget`
- C26 `test_plan_mode_recovery_lists_read_only_tools`（结果为 `read_file, glob, grep`）
- C27 `test_assemble_never_two_users_in_a_row`、`test_auto_compaction_before_request`

### 撞墙兜底
- C28 `test_context_overflow_detected`（OpenAI、DeepSeek 真实报文）、`test_413_overflow_detected`、`test_400_model_not_exist_is_not_found`
- C29 `test_emergency_compaction_then_retry`
- C30 `test_emergency_retry_overflows_again`（hint 含 `/compact`）
- C31 `test_400_other_is_bad_request`

### 命令与 UI
- I1 `test_tui.py` 中原有的 `/exit`、`/plan`、`/plan <任务>`、`/do` 用例全部通过。`/help` 原先作为普通消息发送，现按 F8-3 显示未知命令，该用例已同步更新
- I2 `test_compact_command`；真机 E3
- I3 `test_compact_short_history`；真机 E3
- I4 `test_unknown_command_shows_help`；真机 E3
- I5 `test_no_args_command_with_args`、`test_path_is_a_normal_message`
- I6 `test_busy_rejects_commands`
- I7 真机 E1（自动压缩提示）、`test_failure_and_breaker_notices`（撞墙、失败、停用提示）
- I8 `test_compact_cancel_with_esc`、`test_cancel_during_summary_keeps_history`
- I9 `test_compact_command`（状态栏 ↑700 ↓60）、`test_usage_of_summary_reported`
- I10 `test_ready_text_mentions_compact`
- I11 `test_runtime_survives_turns_and_modes`、`test_circuit_breaker`（熔断计数跨轮累计）
- I12 真机日志中有 `session: <id>`

### 安全与日志
- B1 日志里压缩相关的行只有 `compact <trigger> ok: X -> Y tokens, A -> B messages, Ns`、`compact ... failed after ...` 和 `offloaded N tool result(s), M bytes`
- B2、B3 真机日志扫描，只输出 True/False
- B4 `test_circuit_breaker`（失败原因里不含 key）、`test_summarize_other_error_redacted`

### 编译与测试
- B5 `pytest -q -p nonet`：719 passed、1 skipped，外部连接 0 次
- B6 `ruff check src tests scripts`：All checks passed
- B7 `mycoder --version` 输出 `mycoder 0.8.0`
- B8 `git diff 8ca259d HEAD -- pyproject.toml` 只有版本号变化

### 端到端
- E1–E4 见上面的真机输出

## 说明

- 撞墙兜底（F7）没有用真实 API 触发：真把 128K 窗口撑爆既费钱又慢。识别规则用 DeepSeek 和 OpenAI 的真实超限报文做了测试，兜底流程用伪造供应商做了完整测试。
- 真机脚本驱动的是无头的 `MyCoderApp`（Textual `run_test`）加真实 API，与 ch07 的做法相同。
