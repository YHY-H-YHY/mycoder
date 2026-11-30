# Agent Team Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/team/__init__.py` | 包导出 |
| 新建 | `src/mycoder/team/model.py` | BackendType、Member、Team、异常 |
| 新建 | `src/mycoder/team/store.py` | sanitize、原子写、读 JSON |
| 新建 | `src/mycoder/team/filelock.py` | 文件锁 |
| 新建 | `src/mycoder/team/mailbox.py` | 消息与邮箱 |
| 新建 | `src/mycoder/team/tasks.py` | 共享任务清单 |
| 新建 | `src/mycoder/team/prompts.py` | 团队说明、team-context、incoming-messages、team-update |
| 新建 | `src/mycoder/team/member.py` | MemberBinding、compose_run、idle_text |
| 新建 | `src/mycoder/team/manager.py` | TeamManager |
| 新建 | `src/mycoder/team/tools.py` | TeamCreate / TeamDelete / TeamTask* 工具 |
| 新建 | `src/mycoder/team/runner.py` | 窗格队员进程主循环 |
| 新建 | `src/mycoder/team/backend/{__init__,command,tmux,wt,inprocess}.py` | 后端 |
| 新建 | `src/mycoder/task/names.py` | AgentNameRegistry |
| 新建 | `src/mycoder/coordinator.py` | Coordinator 模式 |
| 新建 | `src/mycoder/command/team.py` | /team |
| 修改 | `src/mycoder/agent/loop.py` | tool_filter、extra_prompt、team、build_child(conversation) |
| 修改 | `src/mycoder/agent/agent_tool.py` | team_name / plan_mode_required 分支 |
| 修改 | `src/mycoder/task/manager.py` | names、task_id、team、resume、add_listener |
| 修改 | `src/mycoder/task/tools.py` | SendMessage 路由 |
| 修改 | `src/mycoder/tools/filter.py` | Team 工具常量与 teammate 过滤 |
| 修改 | `src/mycoder/permission/sandbox.py`、`engine.py` | 临时目录白名单 |
| 修改 | `src/mycoder/config.py` | features |
| 修改 | `src/mycoder/cli.py` | --team-member 分支、coordinator、config_path |
| 修改 | `src/mycoder/tui/app.py`、`tui/widgets.py` | 接线、Lead 收件、徽标 |
| 修改 | `src/mycoder/command/ui.py`、`builtins.py` | UI.teams()、注册 /team |
| 修改 | `pyproject.toml`、`src/mycoder/__init__.py`、`README.md`、`scripts/acceptance/README.md` | 版本 0.15.0、文档 |
| 新建 | `tests/test_team_store.py`、`test_team_mailbox.py`、`test_team_tasks.py`、`test_team_names.py`、`test_team_backend.py`、`test_team_manager.py`、`test_team_spawn.py`、`test_team_messaging.py`、`test_team_tools.py`、`test_team_runner.py`、`test_coordinator.py`、`test_sandbox_temp.py`、`test_command_team.py`、`test_tui_team.py` | 测试 |
| 新建 | `scripts/acceptance/ch15/e2e.py` | 真机验收 |

## T1：store 与 model

**文件：** `team/store.py`、`team/model.py`
**依赖：** 无
**步骤：**
1. `store.py`：
   - `sanitize(name)`：用 `re.sub(r"[^A-Za-z0-9._-]", "-", name).strip("-")`；结果为空时抛 `ValueError`。
   - `atomic_write_json(path, value)`：写入 `<path>.tmp`，`flush` + `fsync` 后 `os.replace`；父目录不存在时创建。
   - `read_json(path)`。
2. `model.py`：
   - `BackendType`（含 `is_pane` 属性）。
   - `Member`：`to_dict` / `from_dict`，未知字段忽略，`backend_type` 非法时回退为 in-process。
   - `Team`：
     - `from_dict(d, dir)` 校验必填字段，失败抛 `ValueError`。
     - 提供 `member`、`save_locked`、`reload_members_locked`（读盘失败时保留内存）。
     - 提供 `async add_member` / `set_member_active` / `remove_member`：先取 `lock`，再 reload，再修改，再 save。
   - 异常类。

**验证：** `pytest tests/test_team_store.py`：
- `sanitize("foo bar/baz") == "foo-bar-baz"`；
- 原子写后能读回；
- 跨进程时序：A 读盘（无 alice）→ 磁盘被写入带 alice 的配置 → A 调 `set_member_active("alice", False)` 成功并落盘。

## T2：filelock 与 mailbox

**文件：** `team/filelock.py`、`team/mailbox.py`
**依赖：** T1
**步骤：**
1. `file_lock(path, *, retries=10, stale=10.0, backoff=(0.005, 0.1))`，一个异步上下文管理器：
   - 用 `os.open(O_CREAT|O_EXCL|O_WRONLY)` 抢锁，失败时看 mtime，超过 `stale` 秒就 `unlink` 后立即重试；
   - 否则随机睡眠后重试；
   - 用尽次数后抛 `LockTimeout`；
   - 退出时 `unlink`。
2. `Message`、`MessageType`：`to_dict` / `from_dict`（`from` 键与 `requestId` 键）。
3. `Mailbox` 的方法：`write` / `read` / `read_unread` / `mark_read` / `take_unread` / `has_unread` / `exists`。
   - `write` 补全 ISO 时间戳并默认未读。
   - 损坏的邮箱文件按空数组处理，并先备份为 `.bad`。

**验证：** `pytest tests/test_team_mailbox.py`：
- 写入后读回，字段一致；
- 10 个并发写入，读回 10 条；
- 11 秒前的锁能被抢占；
- 一直被占住的新锁 → `LockTimeout`，原消息仍在；
- `mark_read` 和 `take_unread` 正确标记已读。

## T3：共享任务清单

**文件：** `team/tasks.py`
**依赖：** T2
**步骤：**
1. 实现 `TaskStatus`、`TeamTask`、`TaskBoard`，所有读改写都持有 `<path>.lock`。
2. `create` 校验 `blocked_by` 中的 id 都存在，同时回填对方的 `blocks`。
3. `update` 支持 title / description / status / assignee / add_blocks / add_blocked_by / remove_blocks / remove_blocked_by：
   - 双向维护；
   - 自依赖或未知 id 抛 `TaskBoardError`；
   - 非法状态也报错。
4. `list(status)` 返回 `(task, ready)`；`ready` 表示所有 `blocked_by` 都已 completed。

**验证：** `pytest tests/test_team_tasks.py`：
- id 符合 `task_[0-9a-f]{6}`；
- `add_blocked_by` 双向维护；
- `is_ready` 随 blocker 完成而改变；
- 错误路径都报错。

## T4：名称注册表与 TaskManager 改造

**文件：** `task/names.py`、`task/manager.py`
**依赖：** 无
**步骤：**
1. `AgentNameRegistry`。
2. `TaskManager.__init__(..., names=None)`：`find` 改用 `names.resolve`，`_register` 改用 `names.register`。
3. `launch(..., task_id=None, team="")`：`task_id` 已被占用时抛 `TaskError`。`BackgroundTask.team` 字段。
4. `resume(task, message, mode=None)`：重置状态并重新运行；`send_message` 校验后调用它。
5. `add_listener(fn)`：在 `_finish` 中 `on_done` 之后依次调用；协程结果被跟踪，`shutdown` 时等待它们。

**验证：**
- `pytest tests/test_team_names.py tests/test_task_manager.py` 通过（ch13 原有测试全过）；
- 新增用例：用指定 `task_id` 启动，监听器被调用，`resume` 能把失败的任务重新跑起来。

## T5：后端

**文件：** `team/backend/*`
**依赖：** T1
**步骤：**
1. `__init__.py`：`SpawnRequest`、`Backend` Protocol、`run_command`、`detect_backend(env, which)`（顺序见 spec F8），以及 `new_backend(t, run=..., kill_task=...)`。
2. `command.py`：`member_command(req, python)` 生成 `[python, "-m", "mycoder", "--team-member", "--team", T, "--member", M, "--agent-id", ID, "--worktree", W, "--session-dir", S, "--project-root", R, "--config", C, "--provider", P, (--agent-type X), (--model Y), (--plan-mode)]`。
3. `tmux.py`：
   - spawn：在会话内用 `split-window -h -P -F "#{pane_id}" -c W -- cmd`；在会话外用 `new-session -d -P -F "#{pane_id}" -s mycoder-<team> -c W -- cmd`，会话已存在时改用 `split-window -t mycoder-<team>`；返回码非 0 时抛 `TeammateSpawnError`。
   - wake：`send-keys -t pane "" Enter`。
   - kill：`kill-pane -t pane`，忽略错误。
   - alive：`display-message -p -t pane "#{pane_id}"` 返回 0。
4. `wt.py`：
   - spawn：`wt -w 0 split-pane -d W -- cmd`，返回码非 0 时抛错；pane id 为 `wt:<agent_id>`。
   - wake：无动作。
   - kill：读 `<mailbox_dir>/<agent_id>.pid`，Windows 上用 `taskkill /PID pid /T /F`，其他平台 `os.kill`；完成后删除 pid 文件。
   - alive：pid 文件存在且进程存活（Windows 上用 `tasklist /FI "PID eq n"`，其他平台 `os.kill(pid, 0)`）。
5. `inprocess.py`：
   - spawn：`await req.start()`，返回 `""`。
   - wake：无动作。
   - kill：`kill_task(agent_id)`。
   - alive：始终为 False（重启后视为空闲）。

**验证：** `pytest tests/test_team_backend.py`：
- 四种环境的检测结果；
- 用假 `run` 收集的命令行逐项断言，包含 `--agent-id`，不包含初始任务；
- 失败时抛 `TeammateSpawnError`；
- kill 忽略错误。

## T6：prompts 与 member

**文件：** `team/prompts.py`、`team/member.py`
**依赖：** T2
**步骤：**
1. `TEAM_SUFFIX`：英文 IMPORTANT 段落（照参考规格），加中文说明，内容包括：用 TeamTask* 领任务、用 SendMessage 汇报、完成后简要总结、收到 shutdown_request 时如何回复、计划模式时用 plan_approval_request 提交计划。
2. `team_context(team, member_name, agent_id, worktree)`。
3. `incoming_messages(msgs)`：
   - 列出 N 条消息，每条格式为 `[i] 来自 X（type=…，ts=…）：` 加缩进的正文；
   - 结构化消息附加处理指引；
   - plan_approval_response 写明「已批准，权限已切到 default，开始执行」或「已驳回，修改意见：…，请修改后重新提交」。
4. `team_update(items, limit=8000)`。
5. `MemberBinding`；`compose_run(binding)`：
   - 用 `take_unread` 取消息，没有消息返回 None；
   - 遇到批准消息设 `binding.mode = DEFAULT`；
   - 拼接文本（首段带 team-context），把 `first` 置为 False，返回 `(text, binding.mode)`。
6. `idle_text(name, reply, reason)`：回复超过 4000 字符时截断。

**验证：** 在 `pytest tests/test_team_messaging.py` 中：
- `compose_run` 的文本包含 `<incoming-messages>` 和 `<team-context>`（仅首段）；
- 读后消息被标为已读；
- 批准后 mode 变为 DEFAULT，驳回后仍为 PLAN。

## T7：TeamManager（创建 / 删除 / 还原 / 收件）

**文件：** `team/manager.py`
**依赖：** T1–T6
**步骤：**
1. `__init__`：
   - 创建 `<home>/.mycoder/teams/`；
   - 扫描子目录，`config.json` 损坏时加入 warnings 并跳过；
   - `project_root` 不同的 Team 静默跳过。
2. 实现 `list` / `get`（按净化名，也接受原始名）/ `latest` / `has_teams`。
3. `create(name, description)`：
   - 净化后加数字后缀去重；
   - 先在临时目录 `<dir>.tmp-<hex>` 里写好 `config.json` 并建好 `mailbox/`，再整体 rename 到正式目录；失败时删除临时目录，避免留下半成品；
   - Lead 作为第一个成员。
4. `delete(name, force)`：
   - 没有 force 时，有成员 `is_active is not False` 就拒绝；
   - 对每个队员：`backend.kill`、注销名称、删除 Worktree（丢弃修改）、删除会话目录（`shutil.rmtree(ignore_errors)`）；
   - 最后删除 Team 目录，并从内存移除。
5. `kill_member(name)`：kill，移除成员，注销名称。保留 Worktree，供 Lead 合并。
6. `poll_lead_mail()` 和 `refresh_liveness()`（F5）。

**验证：** `pytest tests/test_team_manager.py`（AC1–AC3）。

## T8：派生队员

**文件：** `team/manager.py`、`agent/loop.py`、`agent/agent_tool.py`、`tools/filter.py`
**依赖：** T7、T4
**步骤：**
1. `filter.py`：
   - 新增常量；
   - `ALL_AGENT_DISALLOWED_TOOLS` 加入 Team 工具；
   - `apply_agent_tool_filter(teammate=...)`。
2. `loop.py`：
   - `tool_filter` / `extra_prompt` / `team` / `build_child(conversation=...)`；
   - `_tools` 过滤，`_prepare` 拦截（返回 `TOOL_HIDDEN` 错误）；
   - `_rebuild_stable` 追加 `extra_prompt`。
3. `agent_tool.py`：新增 schema 字段、`teams` 参数，以及 Team 分支（F14–F15）。
4. `TeamManager.spawn_teammate(parent, args)`：
   - 校验 Team 存在；`name` 必填且通过 `validate_slug`，且在 Team 内唯一；
   - 解析角色；
   - 需要 `worktrees`，否则报错；
   - 生成 agent_id，创建 Worktree，确定会话目录；
   - 写邮箱初始任务；
   - 按后端启动：同进程调用 `_build_in_process` 再 `_start_segment`；窗格调用 `backend.spawn`；
   - 注册名称，`add_member`；
   - 出错时回滚：kill、删除 Worktree、删除会话目录、注销名称、删除邮箱文件；
   - 返回 JSON。
5. `_build_in_process(parent, team, member, definition, history)` 与 `_start_segment(member)`（`compose_run` + `tasks.launch` / `resume`）。
6. `on_task_done(task)`（F30）与 `_resume_in_process(member)`（F31；内存中没有任务时从会话目录用 `load_session` 重建）。重建需要 parent，因此由 app 在构造后通过 `set_lead(agent)` 注入。

**验证：** `pytest tests/test_team_spawn.py`，使用假 provider 与真实 git 仓库：
- AC6、AC7、AC8；
- AC13：idle、续派、重启恢复；
- AC15：计划模式起步，批准后的模式。

## T9：消息路由与 Team 工具

**文件：** `team/manager.py`、`team/tools.py`、`task/tools.py`
**依赖：** T8
**步骤：**
1. `routes` / `send`（F23–F28）。
2. `SendMessageTool`：
   - 增加 schema 字段与 `router`；
   - `approve` 只接受布尔值；
   - 结果为 JSON。
3. `team/tools.py`：
   - `TeamCreateTool` / `TeamDeleteTool`（主 Agent 之外调用时报错）。
   - `TeamTaskCreate` / `Get` / `List` / `Update`：
     - 调用方是队员时取 `binding.team`，否则按 `team_name` 或最近创建的 Team；
     - 没有 Team 时报错；
     - 数组参数自行校验为字符串列表。
   - `team_tools(manager)`。

**验证：** `pytest tests/test_team_tools.py tests/test_team_messaging.py`（AC9、AC10、AC12）。

## T10：Coordinator、config、沙箱

**文件：** `coordinator.py`、`config.py`、`permission/sandbox.py`、`permission/engine.py`
**依赖：** 无
**步骤：**
1. `coordinator.py`（见 plan）。
2. `config.py`：读取 `features`。
3. 沙箱的 `extra` 列表、`temp_roots()`，以及引擎的 `allow_temp_dirs()`。

**验证：** `pytest tests/test_coordinator.py tests/test_sandbox_temp.py tests/test_config.py`：
- 双锁的 4 种组合；
- 白名单内容；
- 临时目录允许，`C:\Windows\x` 或 `/etc/passwd` 拒绝。

## T11：TUI、/team、cli

**文件：** `tui/app.py`、`tui/widgets.py`、`command/team.py`、`command/ui.py`、`command/builtins.py`、`cli.py`
**依赖：** T8–T10
**步骤：**
1. app：
   - 构造参数增加 `coordinator`、`config_path`、`team_home`（测试用）；
   - 在 `_register_subagent_tools` 接线；
   - `_lead_tool_filter`；
   - 设置 `extra_prompt`；
   - `_lead_mail_loop`（在 `_activate` 里启动，`on_unmount` 时取消）；
   - `_on_task_done` 跳过 Team 任务；
   - `teams()`；
   - 退出时 `team_mgr.shutdown()`（不杀窗格队员，只取消同进程任务）。
2. StatusBar：`set_badge(text)`。
3. `/team`：
   - list / info / delete [--force] / kill；
   - 参数不对时显示用法；
   - 没有 Team 功能时提示不可用。
4. cli：
   - `--team-member` 等参数；
   - `run()` 中的 member 分支调用 `asyncio.run(run_member(ns, config, config_path))`；
   - 把 `coordinator` 和 `config_path` 传给 app。
5. 更新内置命令计数测试（14→15，17→18）。

**验证：** `pytest tests/test_command_team.py tests/test_tui_team.py`，以及计数相关的旧测试。

## T12：窗格队员进程

**文件：** `team/runner.py`
**依赖：** T9、T11
**步骤：**
1. 组件：
   - `build_member_agent(...)`：provider、registry（`default_registry` 按 teammate 规则过滤，再加 SendMessage 和四个任务清单工具）、权限、对话（从会话存档恢复）、`binding`；
   - `print_event`：打印纯文本日志。
2. `run_member(ns, config, config_path, *, client_factory, poll=1.0)`：
   - 写 pid 文件；
   - 起一个 stdin 读线程：任意输入都会触发唤醒事件；
   - 循环：邮箱目录不存在就退出；没有未读消息就等待唤醒或超时；否则 `set_member_active(True)` → `compose_run` → `run_to_completion` → 收尾（与 `on_task_done` 共用 `TeamManager.finish_segment`）；
   - 退出时删除 pid 文件。

**验证：** `pytest tests/test_team_runner.py`：
- 用假 provider 跑一段：输出含工具行；
- 结束后成员被标为空闲，Lead 收到 idle 消息；
- 删除邮箱目录后进程退出。

## T13：收尾

**依赖：** T1–T12
**步骤：**
1. `ruff check`、完整 `pytest`、断网测试。
2. 版本号改为 0.15.0；更新 README 的 Team 章节、`.gitignore`（如需要）、`scripts/acceptance/README.md`。
3. 编写 `scripts/acceptance/ch15/e2e.py`，覆盖 AC20–AC22：
   - 用真实 deepseek、真实 git 仓库副本、临时 HOME；
   - 同进程场景驱动 TeamManager 与工具；
   - WT 场景用真实的 `wt split-pane`；
   - Coordinator 场景通过 app 工具过滤。
4. 编写 `docs/ch15/acceptance.md`，提交。

**验证：** e2e 全部 PASS；提交成功。

## 执行顺序

```
T1 → T2 → T3
T4 ─┐
T5 ─┼→ T6 → T7 → T8 → T9 → T11 → T12 → T13
T10 ┘
```
