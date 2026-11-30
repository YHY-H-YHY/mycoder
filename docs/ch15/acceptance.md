# Agent Team 验收报告（ch15，v0.15.0）

## 总览

| 项目 | 结果 |
|------|------|
| `mycoder --version` | `mycoder 0.15.0` |
| `ruff check`（整个仓库） | All checks passed |
| `pytest -q` | **1474 passed, 1 skipped**（ch14 结束时 1369） |
| `pytest -q -p nonet`（断网） | 1474 passed, 1 skipped，blocked 0 external attempt(s) |
| 真机 e2e `scripts/acceptance/ch15/e2e.py`（deepseek） | **35/35 PASS**（约 2 分钟） |

新增测试文件：`test_team_store` / `test_team_mailbox` / `test_team_tasks` / `test_team_names` /
`test_team_backend` / `test_team_manager` / `test_team_spawn` / `test_team_messaging` /
`test_team_runner` / `test_coordinator` / `test_sandbox_temp` / `test_tui_team`（辅助：`team_support.py`）。
另外按 `/team` 和新工具更新了内置命令数（14→15）、子 Agent 禁用工具表、TUI 工具顺序等既有断言。

## 与粘贴文档的适配

- **后端**：iTerm2 换成 Windows Terminal（`wt -w 0 split-pane`）。tmux 按文档实现但本机没有 tmux，
  只做命令构造单测。检测顺序：`$TMUX` → `WT_SESSION` 且有 `wt` → 有 tmux 可执行 → 同进程。
  WT 没有 send-keys / close-pane：窗格队员每秒查一次邮箱，结束时用它写下的 pid 文件 `taskkill /T /F`。
- **命名**：ch13 已有 TaskList / TaskGet / TaskStop，团队任务工具叫 `TeamTask*`；SendMessage 只有一个，
  按调用者和收件人自动走团队邮箱或 ch13 续派。
- **消息投递**：消息在「段」开始时整批取出，拼成该段的首条用户消息（首段再加 `<team-context>`），
  并写进会话存档，重启后恢复的队员仍然记得。
- **权限**：团队工具和 ch13 任务工具一样不需要审批（只改 `~/.mycoder/teams` 下的团队文件）。
  队员一律 dontAsk；沙箱收窄到 Worktree，并允许系统临时目录（只在正式 App 和队员进程里开启）。
- **TeamDelete**：除了当前成员，已经收工或被 kill 的成员留下的 `team-<团队>+*` Worktree 也一并删除。
  这一条是真机 e2e 第一次跑出来的问题（34/35），修复后补了单测。

## 实现完整性

- [x] Team 目录自动创建；重启后还原；坏的 `config.json` 跳过并警告：`test_load_filters_and_skips`
- [x] `create(" Alpha team ")` → `Alpha-team`，backend 为检测结果；重名得到 `-2`、`-3`：`test_create_layout`、`test_name_conflicts_get_suffix`
- [x] 写盘失败时不留半成品目录：`test_create_failure_leaves_nothing`
- [x] 有活跃成员时非强制删除被拒、目录仍在；强制删除后 Worktree、会话、Team 目录都消失：`test_delete`、`test_kill_and_force_delete`
- [x] 跨进程不丢更新（先从磁盘重读再改）：`test_member_ops_reload_from_disk`
- [x] 后端检测 8 种环境组合：`test_detect`
- [x] tmux / WT 的启动、唤醒、终止、存活命令；命令行有 `--agent-id`，没有初始任务；启动失败报错：`test_tmux_*`、`test_windows_terminal*`、`test_member_command*`
- [x] 邮箱读写字段一致；30 个协程并发写不丢；两个进程各写 15 条共 30 条；过期锁被抢占；锁一直被占时写入报错且旧消息还在：`test_team_mailbox.py`
- [x] 名称注册表：注册、解析、反查、同名覆盖、注销：`test_registry`
- [x] 任务 id `task_xxxxxx`；依赖双向维护；`is_ready`；未知 id 和自依赖报错：`test_team_tasks.py`
- [x] Coordinator 双锁只有「都开」生效；白名单含 bash，不含 write_file / edit_file：`test_two_locks`、`test_whitelist`
- [x] 沙箱可选地允许系统临时目录：`test_sandbox_temp.py`

## 集成

- [x] 不带 `team_name` 的 Agent 工具行为不变：ch13 / ch14 的 Agent 工具测试全部通过
- [x] Team 派生：Worktree `.mycoder/worktrees/team-t+alice`、分支 `worktree-team-t+alice`、成员落盘、初始任务进邮箱：`test_spawn_run_idle`
- [x] 子 Agent / 队员调用 Team 分支被拒；重名、未知 Team、缺 name 报错：`test_rejections`
- [x] 后端启动失败回滚：没有 Worktree、分支、成员和邮箱：`test_spawn_failure_rolls_back`
- [x] 工具可见性：队员有 SendMessage / TeamTask* / write_file，没有 Agent / TeamCreate / TaskList；Lead 建团前看不到 TeamTask*，建团后能看到：`test_spawn_run_idle`、`test_team_task_tools_appear_after_create`
- [x] 队员免询问，bash 不卡：`test_teammate_bash_does_not_ask`
- [x] 首段带 `<team-context>` + `<incoming-messages>`，之后只带消息；读后标为已读：`test_spawn_run_idle`、`test_continue_with_send_message`、`test_write_read_take`
- [x] 自然结束后变为空闲，Lead 收到 `[idle] alice (reason: available)`；队员任务不产生 `<task-notification>`：`test_spawn_run_idle`、`test_team_task_done_is_not_a_task_notification`
- [x] 续派在原对话上进行；段内到达的邮件立即开下一段；重启后从会话存档恢复：`test_continue_with_send_message`、`test_mail_during_segment_continues`、`test_restore_after_restart`
- [x] 收工协议：`test_shutdown`（同意后离队，Worktree 保留，名称注销）
- [x] 计划审批：plan 起步、驳回仍为 plan、批准后为 default 并能写文件：`test_plan_approval`
- [x] SendMessage：无团队时走 ch13；队员发 plan_approval_response 被拒；shutdown_response 只能发给 Lead；广播送达除发件人外的每个成员；窗格不在时消息留在邮箱并告警：`test_team_messaging.py`、`test_routes_and_send_from_lead`
- [x] Lead 收件：未读消息变成 `<team-update>`，空闲时自动开一轮 `[team-update]`，并出现 `⚑ 收到 N 条队员消息`：`test_lead_mail_starts_a_turn`
- [x] Coordinator：请求里没有写工具，硬调 write_file 得到「当前不可用」；提示词带纪律段；状态栏 `[COORDINATOR]`；关闭时工具不变：`test_coordinator_mode`、`test_coordinator_refuses_a_named_write_tool`、`test_no_coordinator_keeps_write_tools`
- [x] `/team list / info / delete / kill` 和用法提示；`/help` 列出 15 个内置命令：`test_team_command`、`test_builtins`、`test_help`
- [x] 窗格队员进程：跑一段，打印并通知 Lead；第二条消息在同一对话里继续；邮箱目录被删后退出；同意收工后退出并删除 pid 文件：`test_team_runner.py`

## 端到端（真机 deepseek，35/35）

```
初始：TeamCreate 可见、TeamTask* 隐藏
E1  TeamCreate + 同进程队员 alice：Worktree 里写 hello.txt 并提交；Lead 自动收到 idle；config 记录 in-process / 空闲；TeamTask* 出现
E1b SendMessage 续派：alice 在原对话里追加 world 并提交（第二段没有 <team-context>，能看到第一段）
E2  Lead 用 bash git merge，主线 hello.txt 两行
E2b 共享任务：A、B（B 依赖 A），alice 把 A 标为 completed 后 B 变为 ready
E3  Plan 审批：bob 以 plan 模式起步，发来 plan_approval_request，Lead 批准后 bob 在 default 模式下写出 plan.txt
E4  shutdown：alice 回 shutdown_response(approve=true) 后离队，Lead 收到 [shutdown]，Worktree 保留
E7a /team kill bob：移除成员，Worktree 保留
E5  WT 后端（wt split-pane 用同一条命令行直接启动）：独立 mycoder --team-member 进程写入并提交 carol.txt，
    pid 文件在，进程等待下一条消息；第二条消息在同一进程里完成；强制删除 Team 后进程退出
E7  /team list / info（窗格 wt:agent-…）；delete --force 后 teams 目录和 team-* Worktree 都没有残留
E6  Coordinator：双锁、[COORDINATOR]、没有写工具、写文件请求没有调用写工具、bash git status 成功
E8  日志：有 team created / spawned / segment started，没有文件内容探针，没有 api_key
```

说明：脚本里 Lead 运行在 bypassPermissions（相当于用户批准了所有操作），因为无头测试没有人应答审批框；
队员本来就是 dontAsk。WT 后端没有真正打开终端窗格（CMCP 环境里没有 WT 窗口），但队员进程、pid 文件、
taskkill、邮箱轮询都是真实的。

## 未覆盖 / 已知限制

- tmux 后端只做了命令构造单测，本机没有 tmux。
- 真正的 `wt split-pane` 窗口没有在自动化里打开过；需要在 Windows Terminal 里手动启动 mycoder 才会走这条路。
