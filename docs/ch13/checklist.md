# ch13 SubAgent 机制 Checklist

> 每一项都通过运行测试、脚本或观察行为来验证；括号里写验证方式。

## 编译与测试

- [x] C1 `ruff check src tests scripts` 无错误（运行命令）
- [x] C2 `pytest -q` 全部通过（运行命令）
- [x] C3 断网运行 `pytest -q -p nonet` 全部通过（运行命令）
- [x] C4 `mycoder --version` 输出 `mycoder 0.13.0`（运行命令）
- [x] C5 只导入 `mycoder.subagent` 时 textual 不在 `sys.modules` 里（子进程测试）

## 角色定义与目录（F4–F7）

- [x] C6 完整 frontmatter 解析出全部字段；tools 支持列表和逗号串；正文成为系统提示（单元测试）
- [x] C7 致命错误（无 frontmatter、YAML 错、缺 name、缺 description、name 不合法、tools 类型错、非 UTF-8）跳过该文件并给出带路径的警告（单元测试）
- [x] C8 model 非字符串、未知 permissionMode、maxTurns 非正整数、background 非布尔：警告并回退，角色仍可解析（单元测试）
- [x] C9 `permissionMode: dontAsk` → `dont_ask=True`、模式继承（单元测试）
- [x] C10 内置 3 个角色加载成功；项目 > 用户 > 内置覆盖，名字不区分大小写；同层重名警告；插件层为空（单元测试）
- [x] C11 内置文件损坏时 `load()` 抛异常（单元测试）

## 工具过滤（F25–F29）

- [x] C12 过滤顺序与结果：默认去 Agent；后台与白名单交集并保留 `mcp__`；黑名单；白名单；组合；保持注册顺序（单元测试）
- [x] C13 定义式子 Agent 的工具列表没有 Agent；Explore 没有 write_file / edit_file（Agent 工具测试）
- [x] C14 Fork 子 Agent 的工具列表与父相同（含 Agent），调用白名单外工具被拦截（Agent 工具测试）

## 子 Agent 运行时（F8–F11）

- [x] C15 run_to_completion：纯文本返回；有工具调用时执行后返回；max_turns 抛 MaxTurnsReached；出错抛 SubAgentFailed；取消抛 CancelledError（loop 测试）
- [x] C16 子 Agent 历史、会话 id、Skill 激活与主 Agent 隔离；主 Agent 历史只多一条工具结果（Agent 工具测试）
- [x] C17 模式：缺省继承主会话模式；主会话 plan 时子 Agent 为 plan；角色显式模式生效（Agent 工具测试）
- [x] C18 `model` 参数 / 角色 model 选中对应供应商（Agent 工具测试）

## 权限（F12–F13）

- [x] C19 dontAsk：bash 不询问直接执行；黑名单命令仍拒绝（loop 测试 + Agent 工具测试）
- [x] C20 前台子 Agent 的审批通过主 emit 到达，标题带 `[来自 SubAgent X]`；子 Agent 选「本会话允许」后主 Agent 同类调用不再询问（Agent 工具测试）
- [x] C21 后台子 Agent 的审批交给 on_approval；没有回调时被拒绝（TaskManager 测试）

## 后台任务（F14–F21）

- [x] C22 `run_in_background: true` 立即返回 `async_launched`；完成后状态 completed、result 正确（Agent 工具测试）
- [x] C23 前台超过阈值转后台返回 `timed_out_to_background`，同一个运行中的任务继续并完成；等待审批的时间不计入（Agent 工具测试）
- [x] C24 detach（Esc）转后台返回 `moved_to_background`；未回答的审批重新交给 on_approval（Agent 工具测试 + TaskManager 测试）
- [x] C25 主轮取消时前台子 Agent 一并取消（Agent 工具测试）
- [x] C26 失败 → failed + error；取消 → cancelled；异常不外泄（TaskManager 测试）
- [x] C27 TaskList / TaskGet / TaskStop / SendMessage 符合 F20，含各类错误（任务工具测试）
- [x] C28 SendMessage 复用同一 id，跑完再次回调 on_done；同名后启动覆盖（TaskManager 测试）
- [x] C29 通知：完成后进入 runtime.notifications，下一次请求的补充提醒带上一次，历史和存档里没有（loop 测试 + 界面测试）
- [x] C30 `enable_subagent_background: false`：Fork 报错；run_in_background 被忽略同步返回；不会超时转后台（Agent 工具测试 + 配置测试）

## Fork（F22–F26）

- [x] C31 build_forked_messages：复制、补占位、保持顺序（单元测试）
- [x] C32 Fork 第一次请求：系统提示、工具列表与父相同，消息前缀等于父历史 + 在途消息，最后一条 user 以 `<fork_boilerplate>` 开头（Agent 工具测试）
- [x] C33 Fork 子 Agent 调 Agent → 「Fork 子 Agent 不能再启动 Agent」；定义式子 Agent 若拿到 Agent（直接调用工具）→「子 Agent 不能再启动 Agent」；历史含标记 → 拦截（Agent 工具测试）

## Skill fork 与集成

- [x] C34 ch11 的 fork Skill 测试全部通过，fork Skill 子对话看不到 Agent 工具（loop 测试）
- [x] C35 App：5 个新工具已注册且 load_skill 在最后；Esc 在有前台子 Agent 时转后台、否则取消；后台审批框可回答；完成提示出现；退出时后台任务被取消（界面测试）
- [x] C36 cli：角色文件警告打印到 stderr 并作为 ⚠ 提示；坏文件不影响启动（cli 测试）
- [x] C37 日志里有子 Agent 启动 / 结束 / 转后台记录，没有 prompt 全文和 api_key（单元测试 + 真机日志检查）

## 端到端（真实 deepseek，`scripts/acceptance/ch13/e2e.py`）

- [x] E1 主 Agent 用 Explore 子 Agent 调查项目文件，主 Agent 拿到子结果后作答；子 Agent 请求里没有 write_file / edit_file / Agent
- [x] E2 `run_in_background` 后台任务完成，下一次请求带 `<task-notification>`，主 Agent 引用了结果
- [x] E3 Fork：子 Agent 第一次请求的前缀与父一致；DeepSeek 返回的缓存命中 token > 0
- [x] E4 dontAsk 自定义角色（项目级 `.mycoder/agents/`）跑 bash 不弹审批；默认角色跑 bash 时审批标题带 `[来自 SubAgent …]`
- [x] E5 TaskList / TaskGet / SendMessage 由真实模型调用成功
- [x] E6 日志检查通过
