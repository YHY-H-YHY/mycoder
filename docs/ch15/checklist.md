# Agent Team Checklist

> 每一项都通过运行代码或观察行为来验证。

## 实现完整性

- [ ] Team 目录不存在时自动创建；已有 Team 在重启后被还原；损坏的 `config.json` 被跳过并产生警告（验证：单测）
- [ ] `create("refactor auth")` 落盘到 `teams/refactor-auth/config.json`，`backend` 字段等于检测结果；第二次得到 `refactor-auth-2`（验证：单测）
- [ ] `create` 写盘失败时不留半成品目录（验证：单测注入失败）
- [ ] 有活跃成员时非强制删除抛 `TeamHasActiveMembersError`，目录仍在；强制删除后 Worktree、会话目录、Team 目录都消失（验证：单测）
- [ ] 跨进程丢更新被避免：A 内存中没有 alice，磁盘上有 alice，A 调 `set_member_active("alice", False)` 后磁盘记录为 `false`（验证：单测）
- [ ] 后端检测在 `TMUX` / `WT_SESSION + wt` / 只有 tmux 可执行 / 都没有 四种情况下返回正确结果（验证：单测）
- [ ] tmux / WT 的启动、唤醒、终止命令构造正确；命令行含 `--agent-id`，不含初始任务；启动失败抛错（验证：单测）
- [ ] 邮箱写入后能读回，字段一致；10 个并发写入不丢消息；11 秒前的锁能被抢占；一直被占的锁让写入报错，且不丢旧消息（验证：单测）
- [ ] 名称注册表：注册、解析、反查、同名覆盖、注销（验证：单测）
- [ ] 任务 id 形如 `task_xxxxxx`；`add_blocked_by` 双向维护；`is_ready` 正确；未知 id 和自依赖报错（验证：单测）
- [ ] Coordinator 双锁的 4 种组合中只有「都开」生效；白名单含 bash，不含 write_file / edit_file（验证：单测）
- [ ] 沙箱允许系统临时目录，拒绝项目和临时目录之外的路径（验证：单测）

## 集成

- [ ] Agent 工具不带 `team_name` 时行为不变（验证：ch13/ch14 的 Agent 工具测试全过）
- [ ] 带 `team_name` 派生：Worktree 位于 `.mycoder/worktrees/team-<t>+<name>`，分支为 `worktree-team-<t>+<name>`；成员已持久化；初始任务在邮箱里（验证：单测，真实 git）
- [ ] 子 Agent 或队员调用 Team 分支被拒绝（验证：单测）
- [ ] 派生失败时回滚：没有 Worktree、没有成员记录（验证：单测注入后端失败）
- [ ] 普通子 Agent 看不到 Team 工具；队员看得到 TeamTask* 和 SendMessage，看不到 Agent、TeamCreate、TaskList；主 Agent 在建 Team 前后，TeamTask* 的可见性随之变化（验证：单测检查请求里的 tools）
- [ ] 队员一律免询问：角色声明 `permissionMode: default` 的队员调用 bash 不卡住（验证：单测）
- [ ] 队员每段工作的首条用户消息有 `<incoming-messages>`，首段还有 `<team-context>`；消息读后标为已读（验证：单测）
- [ ] 队员自然结束后成员为 `is_active=false`，Lead 邮箱有 `[idle] <name>`；不再产生 `<task-notification>`（验证：单测）
- [ ] 给已停下的同进程队员发消息会续派：任务回到 running，对话包含上一段内容；重启后（新的 TeamManager）也能从会话目录恢复（验证：单测）
- [ ] 队员收工：Lead 发 shutdown_request，队员回 shutdown_response（approve=true）后被移除，Lead 收到通知（验证：单测）
- [ ] 计划审批：要求审批的队员以 plan 模式起步；批准后下一段为 default；驳回后仍为 plan（验证：单测）
- [ ] SendMessage 不带 Team 时仍是 ch13 续派；plan_approval_response 由队员发出被拒；shutdown_response 发给非 Lead 被拒；广播送达除发件人外的每个成员（验证：单测）
- [ ] Lead 收件循环把未读消息变成 `<team-update>` 放进下一次请求的提醒；空闲时自动开一轮，聊天区出现 `[team-update]` 用户消息（验证：TUI 测试）
- [ ] Coordinator 模式：请求里没有 write_file / edit_file，调用得到错误结果；提示词带纪律段；状态栏显示 `[COORDINATOR]`。非 Coordinator 时工具列表不变（验证：TUI 测试）
- [ ] `/team list`、`/team info`、`/team delete --force`、`/team kill` 输出和效果正确；`/help` 中可以看到 15 个内置命令（验证：单测）
- [ ] 窗格队员进程：跑一段工作并打印日志行；结束后标为空闲并通知 Lead；邮箱目录被删除后退出（验证：单测，假 provider）

## 编译与测试

- [ ] `mycoder --version` 输出 `mycoder 0.15.0`
- [ ] `ruff check` 无警告
- [ ] `pytest` 全部通过（断网也通过）

## 端到端（真机 deepseek，`scripts/acceptance/ch15/e2e.py`）

**场景 1：同进程后端**

- [ ] TeamCreate 创建 `demo`，后端为 in-process
- [ ] 派 alice（general-purpose）在 Worktree 里创建 `hello.txt`，内容 `hello`，并 commit
- [ ] alice 变成空闲，Lead 邮箱收到 `[idle] alice`
- [ ] SendMessage 让 alice 追加一行 `world` 并 commit；它在原对话上完成，对话里能看到第一段内容
- [ ] Lead 在项目副本根目录用 bash 执行 `git merge worktree-team-demo+alice --no-ff`，合并成功，`hello.txt` 有两行
- [ ] 共享任务清单：Lead 建两个有依赖的任务；alice 把前一个标为 completed 后，后一个变为 ready

**场景 2：Plan 审批**

- [ ] 派 planner（`plan_mode_required=true`），它以 plan 模式起步并发来 plan_approval_request
- [ ] Lead 回复批准；planner 下一段在 default 模式下执行计划，文件被创建

**场景 3：Windows Terminal 后端**

- [ ] 在 WT 后端派 bob：独立的 `mycoder --team-member` 进程启动，pid 文件存在
- [ ] bob 在 Worktree 里完成文件写入，变成空闲并通知 Lead
- [ ] 再发消息，bob 完成第二件事
- [ ] 强制删除 Team：bob 进程被结束，Worktree 和 Team 目录消失

**场景 4：Coordinator 模式**

- [ ] 两把锁打开后，主 Agent 的工具列表里没有 write_file
- [ ] 让它写文件时，它要么没调用 write_file，要么调用后得到错误结果；目标文件不是由 write_file 写出的
- [ ] bash 执行 `git status` 成功

**收尾**

- [ ] 强制删除所有 Team 后，`~/.mycoder/teams/` 下没有残留，`.mycoder/worktrees/` 下没有 `team-*`
