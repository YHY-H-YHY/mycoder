# mycoder ch04：Agent Loop 验收报告

> 日期：2026-11-22　版本：0.4.0
> 证据来源：
> - **离线**：`.venv\Scripts\python.exe -m pytest -q` → 313 passed（连续多次结果一致）；`ruff check .` → All checks passed。
> - **真实接口（Agent 层）**：临时冒烟脚本直接驱动 `Agent`，在一次性临时目录中运行（不经过全屏界面），使用 `~/.mycoder/config.yaml` 中的 deepseek 配置，派生出三种协议变体。输出摘录见文末。
> - **界面**：Textual `run_test` 离线界面测试。
> - **真实接口 + 真实界面（无头）**：临时脚本用 Textual pilot 驱动真实 `MyCoderApp`（120×40），连接真实 DeepSeek 接口，模拟按 Enter / Esc / Ctrl+C、输入 `/plan` `/do`，读取控件内容断言，并按 cli 的方式初始化日志。46/46 通过，摘录见文末。
> - **断网**：以 pytest 插件拦截所有非本机 socket 连接与 DNS 查询后跑全量测试：313 passed，拦截到 0 次对外尝试。
> - **真实终端**：在新的 PowerShell 窗口运行 `python -m mycoder` 并截屏：横幅、v0.4.0、就绪提示（含 Esc 取消 / plan / do）正常显示。

## 通过

### 实现完整性
- [x] 多轮自动连环 — 离线 `test_three_iterations`、`test_read_then_write_chain`；真实接口三种协议均为 Read → Write 自动连环，3~4 次迭代后 COMPLETED，summary.txt 已落盘；界面不再有"单轮上限"（`test_edit_ambiguous_then_retry_in_the_same_turn` 断言屏幕无"单轮"）。
- [x] 自然完成 — `test_plain_reply_completes_in_one_request`：1 次请求，事件以 TurnEnded(COMPLETED) 结束，无 StopNotice。
- [x] 迭代上限 — `test_iteration_limit`：恰好 50 次请求，第 50 次的工具结果已回灌，历史以收尾说明结束；界面文案由 `test_stop_notice_texts` 覆盖。
- [x] 连续未知工具 — `test_unknown_tool_streak_stops`（3 次后停）、`test_known_tool_resets_unknown_streak`（夹一次已知工具则不停）。
- [x] 流出错恢复 — 离线 `test_first_request_failure_leaves_history_untouched`、`test_failure_in_second_iteration_keeps_first`、`test_next_turn_after_failure_is_well_formed`；真实接口坏 base_url → `网络不可达`，历史为空，换回正确配置后正常完成。
- [x] 事件流完备 — `test_tool_events_in_order`、`test_usage_reported_per_request` 等断言事件顺序，TurnEnded 恒为最后一个事件；agent 包源码中 `mycoder.tui` 引用数为 0。
- [x] 流式收集双路 — `test_text_is_forwarded_before_the_stream_ends`（放行前已 emit 第一段文本）；两种协议的工具调用分片拼接沿用 ch03 用例；真实接口两种协议的工具参数均被正确使用。
- [x] 保序分批并发 — `test_plan_batches`（RGWSR → [[0,1],[2],[3,4]]）、`test_read_only_calls_run_concurrently`（2×0.3s < 0.5s）、`test_write_waits_for_earlier_reads`、`test_results_and_events_keep_call_order`；连续 3 次运行结果一致。
- [x] 历史一致 — 离线 4 种终止方式均通过 `assert_well_formed`；真实接口取消后继续对话 COMPLETED，无 400，history well-formed=True。
- [x] 取消终止长命令 — 离线界面测试 `test_escape_stops_a_long_command`；真实接口 `Start-Sleep 30` 在取消后 0.34s 回到空闲，工具结果为"已取消"，系统中残留的 `Start-Sleep 30` 进程数为 0。
- [x] Plan Mode — 离线 `test_plan_mode_offers_read_only_tools_and_reminder`、`test_plan_mode_blocks_side_effects`、`test_plan_then_do`、`test_plan_mode_persists_across_turns`；真实接口计划阶段只调用了 Glob / Read / Grep，calc.py 未改动，执行阶段 Edit → Read → Bash 验证，calc.py 新增 subtract。

### 集成
- [x] 跨协议一致（多轮工具调用、回灌、用量） — 真实接口 deepseek(thinking 开)、deepseek(thinking 关)、openai 协议指向 DeepSeek 兼容端点，三者的多步任务与追问均 COMPLETED，用量均非零，thinking 开时多轮工具调用不报错。取消只在 deepseek(thinking 开) 下跑过，见"待确认"。
- [x] 两种协议都开启流式用量并能解析 — `test_request_enables_stream_usage`（deepseek / openai）、`test_usage_event_at_end_of_stream` 等 6 个用例；真实接口三种变体均拿到用量。
- [x] 无残留（离线部分） — `test_consumer_leaving_early_cancels_the_task`、`test_cancel_before_the_task_runs` 断言后台任务已结束。
- [x] 系统提示体现多步约定 — `test_windows_prompt`：不含"只能执行一次工具调用"，含"直到任务完成"。
- [x] 回合进行中拒绝 `/plan` 等输入 — `test_plan_rejected_while_busy`、`test_busy_blocks_submit`。

### 编译与测试
- [x] `ruff check .` 无告警。
- [x] `pytest -q` 313 passed。
- [x] 版本号 0.4.0 — `python -m mycoder --version` 输出 `mycoder 0.4.0`。

### 端到端（离线确定性验证）
- [x] 场景 6 迭代上限、场景 7 连续未知工具 — 见上，离线测试确定性验证。

## 真实界面验收（原"待手动确认"，已由无头真实界面脚本完成）

- [x] 用户取消 — Esc 取消长命令：0.38s 回到空闲，Bash 行红色"已取消"，出现 `⚠ 已取消`，程序仍在运行；Ctrl+C 连续取消 5 次都不退出（5/5）；空闲 Esc 控件树无变化；空闲 Ctrl+C 退出程序。
- [x] 用量展示 — 状态栏 `↑1.5k ↓39 → ↑7.1k ↓274 → ↑13k ↓458`，逐轮增长；启动时为空。
- [x] 进度展示 — 计时行依次出现"第 2 轮""第 3 轮"；结束后只显示 `(4s)`。
- [x] 界面不阻塞 — 回合进行中计时文本出现 22 种不同取值；进行中可滚动到顶部。
- [x] 对话区顺序 — 子控件顺序 `ToolCallLine ToolCallLine TextSegment TurnTimer Static`（Read → Write → 总结 → 计时 → 错误块）。
- [x] 结果体量受控 — 读 5000 行的 big.txt：`Read(big.txt) ⎿ 读取 2000 行（已截断）`，模型随后分段读取尾部 11 行并答出 5000；对话区高度 54 行，未刷屏。
- [x] 跨协议的取消 — openai 协议（DeepSeek 兼容端点）下 Esc 取消 0.38s 回到空闲，结果一致，取消后对话正常。
- [x] 无残留 — 两种协议下取消后 0.5s 检查，系统中无 `Start-Sleep 30` 进程；连续取消 5 次后"你好"正常回复。
- [x] 启动 — 真实 PowerShell 窗口截屏确认横幅、v0.4.0、就绪提示。
- [x] 断网测试 — 拦截对外连接后 313 passed，0 次对外尝试。
- [x] 端到端场景 1–5 — 场景 1（Read → Write、第 2 轮、用量增长、追问不再读文件）、场景 2（Esc / Ctrl+C 取消后继续）、场景 3（坏 base_url，见 Agent 层冒烟）、场景 4（/plan 只用 Read，calc.py 未改；/do 后 Edit + Bash 验证，新增 subtract）、场景 5（两种协议）均通过。
- [x] 密钥安全 — 脚本按 cli 方式初始化日志，本次运行新增 3863 字符日志：无 api_key 明文、无文件内容。

### 说明

- 场景 3 的错误块显示由离线界面测试覆盖；真实接口下的坏 base_url 在 Agent 层验证（`网络不可达`，历史不变）。
- 真实终端里"退出后终端恢复正常"只做了启动截屏，退出由无头测试验证（Textual 负责还原终端）。
- 首轮无头脚本有 3 项误报（查进程时把查询自身算入；模型直接用 offset 读尾部未触发截断），修正脚本后重跑 46/46。

## 真实接口冒烟输出摘录

```
[deepseek+thinking chain] reason=completed iterations=3 usage=↑13021 ↓470   Read(spec.md) → Write(summary.txt)
[deepseek-nothinking chain] reason=completed iterations=3 usage=↑12921 ↓494 Read(spec.md) → Write(summary.txt)
[openai->deepseek chain] reason=completed iterations=4 usage=↑18939 ↓493    Read → Write → Read(summary.txt)
  三者的追问均 completed，history well-formed=True
[cancel] reason=cancelled  Bash(Start-Sleep 30; …) → 已取消；cancel -> idle: 0.34s
[after cancel] reason=completed  history well-formed=True
[plan] reason=completed  Glob / Read / Glob / Grep / Read；calc.py unchanged=True write-like calls=[]
[do] reason=completed    Edit(calc.py) → Read(calc.py) → Bash(python -c …)；calc.py has subtract=True
[bad base_url] reason=error 网络不可达: ConnectError；history untouched=True
[recovered] reason=completed
RESULTS: 6/6 PASS
```

## 真实界面冒烟输出摘录

```
测试 2  先 Read 再 Write — ['Read(spec.md)', 'Write(summary.txt)']；seen=[2, 3]；↑1.5k ↓39 → ↑7.1k ↓274 → ↑13k ↓458
测试 4  Read(big.txt) ⎿ 读取 2000 行（已截断） | Read(big.txt) ⎿ 读取 11 行
测试 5  deepseek: Esc 后 0.38s 空闲；残留 sleep 进程 []；取消后继续对话正常
测试 6  Ctrl+C 连续取消 5/5；之后正常对话；空闲 Esc 无变化
测试 7  /plan → ['Read(calc.py)']，calc.py 未改；/do → ['Edit(calc.py)', 'Bash(python -c …)']，新增 subtract；空闲 Ctrl+C 退出
测试 8  openai: Read 后回答；用量 ↑3k ↓84；Esc 0.38s；残留 []
测试 10 日志 3863 字符：无 api_key、无文件内容
RESULTS: 46/46 PASS
```
