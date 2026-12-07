# ch15 源码讲解：Agent Team 多 Agent 团队

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交：`9498fe9`（单个提交）。这是最后一章，把 ch13 SubAgent、ch14 Worktree 组合起来。

---

## 1. 本章做了什么

ch13 的子 Agent 是**一次性**的：派出去、拿回报告、结束。本章的**队员**是**长期**的：有名字、有自己的 Worktree、有邮箱，可以一段一段地接活，队员之间也能互相发消息。

```
                         ~/.mycoder/teams/<team>/
                         ├── config.json      成员名册（谁、在哪个 Worktree、是否空闲）
                         ├── tasks.json       共享任务板（带依赖）
                         └── mailbox/
                             ├── lead.json    Lead 的收件箱
                             ├── agent-1a2b3c4d.json
                             └── agent-5e6f7a8b.json

  Lead（主 Agent）                                  队员 alice                 队员 bob
  ──────────────                                   ──────────                 ────────
  TeamCreate("auth")
  TeamTaskCreate ×3
  Agent(team_name="auth", name="alice", prompt) ──► 邮箱 ──► 段 1：读邮件 → 干活 → git commit
  Agent(team_name="auth", name="bob",   prompt) ──► 邮箱 ──────────────────────► 段 1 …
                                                     │  最后一条回复 → [idle] 通知
  ◄── <team-update>（每秒轮询 lead.json）◄───────────┘
  SendMessage("alice", "再补个测试") ─────────────► 邮箱 ──► 段 2（同一对话继续）
  …
  bash: git merge worktree-team-auth+alice --no-ff
```

**所有通信都走磁盘上的 JSON 文件**——因为队员可能在**另一个进程**里（tmux / Windows Terminal 窗格）。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `team/model.py` | `Team`、`Member`、`BackendType`、各种 TeamError |
| `team/store.py` | `sanitize()`、`atomic_write_json()`（写临时文件 + fsync + replace） |
| `team/filelock.py` | 跨进程文件锁（`O_CREAT\|O_EXCL`） |
| `team/mailbox.py` | 每个收件人一个 JSON 数组；5 种消息类型 |
| `team/tasks.py` | 共享任务板，双向依赖 `blocked_by` / `blocks` |
| `team/member.py` | 「段」模型：`compose_run()` 开段、`finish_segment()` 收段 |
| `team/prompts.py` | `TEAM_SUFFIX`、`<team-context>`、`<incoming-messages>`、`<team-update>` |
| `team/manager.py` | `TeamManager`：建/删团队、派生队员、消息路由、段调度、Lead 收信 |
| `team/backend/` | 三种后端：同进程、tmux、Windows Terminal |
| `team/runner.py` | 窗格队员进程：`mycoder --team-member …` 的无界面主循环 |
| `team/tools.py` | TeamCreate / TeamDelete / TeamTaskCreate / Get / List / Update |
| `task/names.py` | name ↔ id 注册表，后台任务和队员共用 |
| `coordinator.py` | Coordinator 模式：工具白名单 + 纪律提示 |
| `command/team.py` | `/team list / info / delete / kill` |
| `permission/sandbox.py` | `temp_roots()`：队员可读写系统临时目录 |

---

## 3. 磁盘上的团队：`model.py`、`store.py`、`filelock.py`

### 3.1 位置与归属

团队放在 `~/.mycoder/teams/<净化后的名字>/`，**不在项目里**：多个窗格进程都要能找到它，而且不该被 git 跟踪。`config.json` 里记了 `project_root`，`TeamManager._load()`（`manager.py:104`）只加载属于当前项目的团队。

`sanitize()` 把名字里除 `[A-Za-z0-9._-]` 之外的字符都换成 `-`；重名自动加 `-2`、`-3`。

创建是**原子的**（`manager.py:196`）：先在 `.auth.tmp-xxxx` 建好 `mailbox/` 和 `config.json`，再 `os.replace` 成正式目录——其他进程永远看不到半成品团队。

### 3.2 并发写名册：先重读再改

```python
async def set_member_active(self, name, active):
    async with self.lock:
        self.reload_members_locked()     # 先从磁盘读最新名册
        m = self.member(name); m.is_active = active
        self.save_locked()               # 原子写回
```

窗格队员是另一个进程，它会自己把 `is_active` 改成 false。Lead 如果拿内存里的旧名册直接写回，就会覆盖掉队员的修改。所以**每次修改前都重读**（`model.py:175`）。

### 3.3 跨进程文件锁（`filelock.py`）

```python
fd = os.open(path, O_CREAT | O_EXCL | O_WRONLY)   # 文件已存在就失败 —— 原子的「抢锁」
```

- 抢不到：随机等 5~100ms 再试（抖动，避免多个进程同步重试），最多 10 次；
- 锁文件超过 10 秒没更新 → 认为持有者崩溃了，删掉重抢；
- Windows 上文件正在被删时会报 `PermissionError`，也当作「没抢到」。

为什么不用 `fcntl` / `msvcrt`？它们跨平台行为不一，而 `O_EXCL` 在 Windows 和 POSIX 上语义一致，足够简单。

---

## 4. 邮箱：`team/mailbox.py`

每个收件人一个文件 `mailbox/<agent_id>.json`，内容是消息数组；每次读写都在 `<agent_id>.lock` 下「读-改-写」。

```python
@dataclass
class Message:
    from_: str; text: str; timestamp: str; read: bool
    type: MessageType          # text / shutdown_request / shutdown_response
                               #      / plan_approval_request / plan_approval_response
    request_id: str            # 结构化请求-应答的配对 id
    approve: bool | None
```

关键操作：

- `write()`：追加，`read=False`；
- `take_unread()`：**一次加锁**里读出所有未读并标记已读——避免「读完还没标记，另一个循环又读了一遍」；
- `has_unread()`：**不加锁**偷看一眼。每秒轮询用，就算正好撞上写入，最坏也只是晚一秒发现；
- 文件损坏 → 改名为 `.bad` 保留现场，当作空邮箱继续。

---

## 5. 共享任务板：`team/tasks.py`

```python
@dataclass
class TeamTask:
    id; title; description; status (pending/in_progress/completed/blocked)
    assignee; blocked_by: list[str]; blocks: list[str]
```

- **双向依赖**：`create(blocked_by=[A])` 同时把新任务加到 A 的 `blocks` 里；`update(add_blocks / add_blocked_by / remove_…)` 两边一起维护；
- 不能依赖自己、不能引用不存在的任务；
- **`is_ready`** 是计算出来的，不存储：所有 `blocked_by` 都已完成才算就绪。List / Get 时返回给模型，它就知道哪些任务可以领了。

任务板工具（`team/tools.py`）都是 `read_only=True`、无需审批（和 ch13 任务工具一样，只动 `~/.mycoder/teams` 下团队自己的文件）。`team_for()` 决定操作哪个团队：队员用自己的团队；Lead 用指定的，或者最近创建的那个。

---

## 6. 派生队员：`TeamManager.spawn_teammate()`（`manager.py:311`）

入口是 ch13 的 Agent 工具带上 `team_name`（`agent_tool.py:175` → `_team()`）。队员不能再派生队员（`TEAMMATE_NO_SPAWN`）。

```python
1. 校验名字（复用 ch14 的 validate_slug，且不能含 / 或叫 lead），不能与现有成员重名
2. 选角色：subagent_type 指定的；否则 general-purpose（features.fork_teammate 时用 Fork）
3. 建 Worktree：team-<团队>/<名字>，manual=True（不会被自动清理，Lead 要合并）
4. 初始任务写进队员邮箱 ← 不放命令行参数里
5. 名册加成员（is_active=True）、注册 name → agent_id
6. 按后端启动：同进程 → 建 Agent 并开第一段；窗格 → 起进程
7. 任何一步失败 → _rollback()：杀掉、删 Worktree、删名册、删邮箱
```

**为什么初始任务走邮箱而不是命令行？** 任务可能很长、含引号和换行，塞进 tmux / wt 的命令行极易出错；而且这样「第一段」和「后续段」的处理完全统一——都是读邮箱开工。

返回给 Lead 的 JSON 里有 Worktree 路径、分支名，Lead 之后合并时要用。

---

## 7. 「段」模型：`team/member.py`

队员不是一直在跑的循环，而是**收到邮件 → 跑一段 → 空闲**：

```python
async def compose_run(binding):                   # 开段
    messages = await mailbox.take_unread(agent_id)
    if not messages: return None
    if 有 plan_approval_response 且 approve: binding.mode = DEFAULT    # 计划被批准，解除 Plan
    parts = []
    if binding.first: parts.append(<team-context>)  # 第一段：团队名、我是谁、Worktree、名册
    parts.append(<incoming-messages>)               # 所有新邮件，带类型和处理指引
    parts.append("请阅读上面的消息并开始工作。")
    return 拼接文本, binding.mode

async def finish_segment(binding, reply, reason):  # 收段
    if binding.shutdown:  移出名册 + 给 Lead 发「已收工，Worktree 保留在…」 → SHUTDOWN
    if 又有未读邮件:      → CONTINUE（马上开下一段）
    标记空闲 + 给 Lead 发 "[idle] alice (reason: available)\n\n<最后一条回复>" → IDLE
```

设计要点：

- 邮件变成段的**第一条 user 消息、进历史**——队员重启后从会话存档恢复，仍然记得收到过什么；
- **最后一条回复自动成为空闲通知**：`TEAM_SUFFIX` 告诉队员「普通文本别人看不到，要沟通用 SendMessage；但一段结束时最后的回复会转给 Lead，请总结做了什么、改了什么、commit 没有」；
- `has_team_context()`：恢复的历史里已有 `<team-context>` 就不再重复加。

### 7.1 两个结构化协议

**计划审批**（`plan_mode_required=true`）：

```
队员以 Plan 模式开始（只读工具）→ 调研 → SendMessage(lead, type=plan_approval_request, 计划全文) → 结束本段
Lead 收到 <team-update>，里面带了回复格式的提示
Lead SendMessage(alice, type=plan_approval_response, request_id, approve=true)
队员下一段：compose_run 看到批准 → mode 切到 DEFAULT → 开始实施
          驳回 → 仍是 Plan，按修改意见重新提交
```

**收工**：

```
Lead: SendMessage(alice, type=shutdown_request)          → 自动生成 request_id
队员: SendMessage(lead, type=shutdown_response, request_id, approve=true) → binding.shutdown = True
段结束: finish_segment 看到 shutdown → 移出名册，Worktree 保留供合并
```

`send()`（`manager.py:567`）对这些类型做校验：`plan_approval_response` 只能 Lead 发、必须有 request_id 和 approve；`shutdown_response` 只能发给 Lead；两种 response 都不能广播。

---

## 8. 三种后端：`team/backend/`

`detect_backend()` 在**建团队时**检测一次，之后不变（不静默降级）：

```
在 tmux 里（$TMUX）                     → tmux：split-window 分屏
在 Windows Terminal 里且有 wt 命令      → windows-terminal：wt -w 0 split-pane
装了 tmux                               → tmux：后台 session mycoder-<team>
否则                                    → in-process：同进程后台任务
```

| | 同进程 | tmux | Windows Terminal |
| --- | --- | --- | --- |
| spawn | `req.start()` 开第一段 | `split-window -P -F #{pane_id}` 拿到 pane id | `wt split-pane`，pane id 记成 `wt:<agent_id>` |
| wake | 无（直接开段） | `send-keys Enter`（队员 stdin 收到就立即醒） | 无（队员每秒轮询） |
| kill | `TaskManager.stop` | `kill-pane` | 读 pid 文件，`taskkill /T /F` |
| alive | 总是 False（重启后就没了） | `display-message -t pane` | pid 文件 + `tasklist` |

`member_command()`（`backend/command.py`）拼出窗格进程的命令行：`python -m mycoder --team-member --team … --member … --agent-id … --worktree …`。

### 8.1 同进程队员（`_build_in_process`，`manager.py:419`）

```python
allowed = apply_agent_tool_filter(names, ..., teammate=True)   # 普通子 Agent 工具 + 任务板 + SendMessage
stable = 角色 prompt + Skill 目录 + TEAM_SUFFIX
child = parent.build_child(..., kind="team", dont_ask=True, cwd=wt,
                           permissions=parent.permissions.scoped(wt),        # ch14：沙箱在 Worktree
                           conversation=Conversation(history, on_commit=writer.append))  # 有会话存档
child.team = MemberBinding(...)
```

每一段通过 ch13 的 `TaskManager.launch / resume` 运行，task_id 就是 agent_id。`TaskManager` 加了 listener 机制，段结束时回调 `on_task_done()`（`manager.py:498`）→ `finish_segment()`。`_on_task_done` 在 App 里对 `task.team` 非空的任务**不发** `<task-notification>`——队员通过邮箱汇报。

段的启动和结束都在每个队员一把的 `_seg_lock` 下：防止「邮件到达触发开段」和「上一段结束发现有新邮件触发开段」同时发生、跑出两段。

### 8.2 窗格队员进程（`team/runner.py`）

`cli.py:36` 看到 `--team-member` 就转到 `main_member()`，不启动 TUI：

```python
build_agent():  读配置、建 provider；工具 = 默认工具 + 任务工具 + 任务板工具，按 teammate 过滤
                权限 = PermissionEngine.load(root).scoped(wt).allow_temp_dirs()
                Agent(..., label=成员名, dont_ask=True)      # 有 label → 是子 Agent → 不能用 Agent 工具
run_member():   写 pid 文件
                while True:
                    团队目录没了 → 退出
                    没有未读 → 等 1 秒或 stdin 收到回车
                    compose_run → run_to_completion → finish_segment
                    SHUTDOWN → 退出
```

窗格里能看到「▶ 新一段工作」「■ 本段结束：…」，用户可以直接观察每个队员在干什么。

**为什么队员要能用系统临时目录？**（`sandbox.temp_roots()`、`allow_temp_dirs()`）队员经常要跑测试、写临时脚本，而沙箱只允许 Worktree，导致大量合理操作被拒。临时目录不在任何项目里，放开它风险很低。

---

## 9. 消息路由：`send()` 与 SendMessage

ch13 的 `SendMessageTool` 加了 `router`（`task/tools.py:118`）：

```python
if router.routes(ctx.agent, to):        # 调用者是队员，或收件人是某个团队的成员 / "*"
    return await router.send(...)       # 走团队邮箱
否则                                    # 走 ch13 的后台任务续跑
```

`send()` 写完邮箱后对每个非 Lead 收件人 `_deliver()`：

- 窗格队员：确认还活着，然后 `wake`；
- 同进程队员：如果这次运行还没有它的 Agent（mycoder 重启过）→ `_restore_in_process()` 从会话存档重建；然后 `_start_segment()`。

唤醒失败不算发送失败——邮件已经写进去了，返回里附带警告。

---

## 10. Lead 这一侧（`tui/app.py`）

### 10.1 收信循环（`_lead_mail_loop`，`tui/app.py:323`）

```python
await teams.refresh_liveness()          # 启动时：窗格/任务已不在的队员标记为空闲
while True:
    await asyncio.sleep(1)
    items = await teams.poll_lead_mail()   # 所有团队的 lead.json 里的未读
    if items: self.deliver_team_mail(items)
```

`deliver_team_mail()`（`tui/app.py:338`）：

1. `<team-update>` 排进 `runtime.notifications`——和 ch13 的 `<task-notification>` 同一个补充消息通道；
2. 聊天区提示「⚑ 收到 N 条队员消息（alice、bob）」；
3. **Lead 空闲时自动开一轮**（`_start_turn(TEAM_UPDATE_PROMPT)`）——用户不用盯着，队员汇报来了 Lead 就会自己处理（派下一个任务、审批计划、开始合并）。

### 10.2 工具可见性（`_lead_tool_filter`，`tui/app.py:315`）

ch15 给 Agent 加了 `tool_filter`：`_tools()`（`loop.py:447`）每次请求时过滤给模型看的工具，`_prepare()`（`loop.py:842`）执行前再查一次（模型可能调用之前见过的工具）。

- 还没有任何团队时，隐藏 TeamTask* 工具——减少无关工具对模型的干扰；
- Coordinator 模式下只允许白名单。

---

## 11. Coordinator 模式：`coordinator.py`

让 Lead **只协调、不动手**：

- **双重开关**：配置 `features.coordinator_mode: true` **且**环境变量 `MYCODER_COORDINATOR_MODE=1`。启动时确定，运行中无法关闭；
- **工具白名单**：Agent、Team*、Task*、SendMessage、read_file / glob / grep / bash——**没有 write_file / edit_file**；
- **纪律提示**（追加到 stable prompt，`agent.extra_prompt`）：Research → Synthesis → Implementation → Verification 四阶段；派出队员后**立刻停手**，不要自己探索、不要用 sleep 或 TaskList 轮询，等 `<team-update>`；最后用 `git merge worktree-team-<团队>+<队员> --no-ff` 逐个合并，冲突解决不了就 abort 并报告；
- 状态栏显示 `[COORDINATOR]` 徽章。

为什么要把「立刻停手」写进提示？模型派完队员后很容易接着自己去读代码、甚至用 `sleep` 轮询，既浪费 token 又和队员抢活。有了自动开轮（§10.1），「等待」就不需要模型主动去做。

bash 仍然保留，因为合并必须用它。这意味着 Coordinator 理论上可以用 bash 写文件——它是一种**行为约束**而不是安全边界，安全仍靠 ch06 的权限系统。

---

## 12. 删除与清理

- `/team delete <名> [--force]` / TeamDelete：有活跃成员时拒绝，除非 force；逐个 `_cleanup_member`（杀进程、等任务结束、关存档、删 Worktree、删会话目录），再删已离队成员留下的 `team-<团队>/*` Worktree，最后删团队目录；
- `/team kill <成员>`：杀掉并移出名册，**保留 Worktree**（可能还要合并）；
- 窗格队员看到团队目录没了会自己退出；
- mycoder 退出时（`TeamManager.shutdown`）：同进程队员随进程结束（任务被 TaskManager 取消），窗格队员**继续运行**——下次启动 `refresh_liveness()` 会重新识别它们。

---

## 13. 思考题

1. 团队为什么放在 `~/.mycoder/teams` 而不是项目的 `.mycoder/` 下？
2. 修改名册前为什么必须 `reload_members_locked()`？举一个不重读就会出错的时序。
3. `has_unread()` 不加锁，为什么是可以接受的？
4. 初始任务为什么写进邮箱而不是放在窗格进程的命令行参数里？
5. 「最后一条回复自动成为 idle 通知」相比「要求队员显式发消息给 Lead」，有什么好处和风险？
6. 每个队员一把 `_seg_lock` 防止的是什么竞态？
7. Coordinator 模式保留了 bash，它还算「不能写文件」吗？这个模式真正的目的是什么？
8. 把 ch13 子 Agent、ch14 Worktree、ch15 Team 放在一起看：哪些基础设施被复用了？如果再加一个「远程机器上的队员」后端，需要改哪些地方？
