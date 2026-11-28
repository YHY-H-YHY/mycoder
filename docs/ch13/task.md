# ch13 SubAgent 机制 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/subagent/{__init__,definition,parser,catalog,fork}.py` | 角色数据层 |
| 新建 | `src/mycoder/subagent/builtin/{general-purpose,explore,plan}.md` | 内置角色 |
| 新建 | `src/mycoder/tools/filter.py` | 工具过滤常量与函数 |
| 修改 | `src/mycoder/tools/base.py` | ToolContext.agent / emit |
| 修改 | `src/mycoder/context/session.py` | notifications |
| 修改 | `src/mycoder/agent/loop.py` | 新参数、run_to_completion、guard、dont_ask、标签、在途消息、通知注入、_run_fork 复用 |
| 新建 | `src/mycoder/agent/subagent.py` | 异常、child_registry、build_child |
| 新建 | `src/mycoder/agent/agent_tool.py` | AgentTool |
| 新建 | `src/mycoder/task/{__init__,manager,tools,notify}.py` | 后台任务 |
| 修改 | `src/mycoder/config.py` | enable_subagent_background |
| 修改 | `src/mycoder/tui/app.py` | 接线、通知、后台审批、Esc、退出 |
| 修改 | `src/mycoder/cli.py` | 加载角色目录 |
| 新建 | `tests/test_subagent_*.py`、`tests/test_tool_filter.py`、`tests/test_agent_tool.py`、`tests/test_task_*.py`、`tests/test_loop_subagent.py`、`tests/test_tui_subagent.py` | 测试 |
| 新建 | `scripts/acceptance/ch13/e2e.py` | 真机验收 |

## T1 角色数据与解析
**文件：** `subagent/definition.py`、`subagent/parser.py`　**依赖：** 无
1. Source、Definition、`fork_definition()`、`FORK_NAME = "__fork__"`。
2. `parse_definition(text, path, source) -> (Definition, warnings)`：复用 `skills.parser.split_frontmatter`（错误转为 `DefinitionError`）；name 正则 `^[A-Za-z][A-Za-z0-9_-]{0,31}$`；tools / disallowedTools 接受列表或逗号串；model / permissionMode / maxTurns / background 非法时警告回退。
3. `parse_file(path, source)`：大小上限、UTF-8。

**验证：** `test_subagent_parser.py` 参数化覆盖完整字段、仅必填、dontAsk、各类致命错误、各类回退警告、BOM 与 CRLF。

## T2 内置角色与目录
**文件：** `subagent/builtin/*.md`、`subagent/catalog.py`　**依赖：** T1
1. 三个内置文件（见 spec F30）。
2. `AgentRoots.default(cwd)`；`AgentCatalog.load()` 按 builtin → user → project 加载，高优先级覆盖（名字小写比较），同层重名警告；内置出错抛异常。
3. `resolve`、`list`（按名字排序）、`list_by_source`、`fork_definition`、`describe()`（Agent 工具描述用的角色列表）。

**验证：** `test_subagent_catalog.py`：内置 3 个；三层覆盖的三种情形；坏文件跳过且其它照常；内置坏文件抛异常；插件层为空。

## T3 Fork 消息
**文件：** `subagent/fork.py`　**依赖：** 无
`FORK_BOILERPLATE`、`build_forked_messages`、`is_fork_context`。

**验证：** `test_subagent_fork.py`：空父对话；末尾完整配对；末尾 2 个未配对调用补 2 条占位；部分已回答只补缺的；标记扫描。

## T4 工具过滤
**文件：** `tools/filter.py`　**依赖：** 无
三个常量；`apply_agent_tool_filter(all_names, *, background, custom, allowed, disallowed)`；`is_async_allowed(name)`。

**验证：** `test_tool_filter.py` 参数化：默认去 Agent；后台交集保留 mcp__；黑名单；白名单；黑白组合；保持原顺序。

## T5 Agent 扩展
**文件：** `tools/base.py`、`context/session.py`、`agent/loop.py`、`agent/subagent.py`　**依赖：** T3、T4
1. ToolContext 增加 `agent`、`emit`（`field(default=None, compare=False)`）。
2. SessionRuntime.notifications；`_reminder` 注入。
3. Agent 参数 `max_turns`、`label`、`is_fork`、`dont_ask`、`tool_guard`；`foreground` 集合；`_inflight` 与 `fork_prefix()`。
4. `_run`：轮数上限、工具上下文、在途消息。
5. `_prepare`：tool_guard；`_gate`：dont_ask；`_approve`：标签。
6. `run_to_completion`。
7. `subagent.py`：`MaxTurnsReached`、`SubAgentFailed`、`child_registry`、`build_child`；`_run_fork` 改用它们。

**验证：** `test_loop_subagent.py`：纯文本返回；工具后返回；max_turns 抛异常；出错抛 SubAgentFailed；取消抛 CancelledError；dont_ask 放行 / 黑名单仍拒；无 emit 时审批被拒；审批标签；guard 拦截；通知注入一次且不进历史；ch11 fork 测试全部通过。

## T6 TaskManager
**文件：** `task/manager.py`、`task/notify.py`　**依赖：** T5
EventSink、BackgroundTask、TaskManager（launch / adopt / get / list / stop / send_message / shutdown / by_name）、`build_task_notification`。

**验证：** `test_task_manager.py`：完成、失败、取消、send_message 同 id、运行中 send_message 报错、同名覆盖、用量与工具计数、后台审批回调 / 无回调拒绝、adopt 时重交未回答审批、shutdown。

## T7 任务工具
**文件：** `task/tools.py`　**依赖：** T6
四个工具，均 read_only。

**验证：** `test_task_tools.py`：列表、详情、未知 id、停止、停止已结束、SendMessage 成功与各类错误。

## T8 Agent 工具
**文件：** `agent/agent_tool.py`　**依赖：** T2、T5、T6
参数 schema、描述、校验、防嵌套、角色解析、模式、供应商、前台等待（超时 / detach / 取消）、后台、Fork、后台禁用。

**验证：** `test_agent_tool.py`：AC2–AC10、AC16–AC19 的单元级用例（假供应商）。

## T9 配置、App、cli
**文件：** `config.py`、`tui/app.py`、`cli.py`　**依赖：** T7、T8
1. `enable_subagent_background` 解析与校验。
2. App：参数 `agents`；`_activate` 里创建 TaskManager、注册 5 个工具（在 Agent 构造前）；`on_done` → 通知 + 提示；`on_approval` → 挂审批框；Esc 优先转后台；`on_unmount` → shutdown。
3. cli：`AgentCatalog.load()`，警告打印到 stderr 并作为提示，传给 App。

**验证：** `test_tui_subagent.py`（Textual pilot）：前台审批带标签、后台审批框、Esc 转后台、通知提示与注入；`test_config.py`、`test_cli.py` 新用例。

## T10 收尾与验收
1. ruff、全量测试、断网测试、`--version` 0.13.0；README 新增「SubAgent」一节。
2. `scripts/acceptance/ch13/e2e.py`：真实 deepseek。
3. 写 `acceptance.md`，勾选 checklist，验收 README 加 ch13 行，提交。

## 执行顺序

```
T1 → T2 ─────────────┐
T3 ─┐                │
T4 ─┴→ T5 → T6 → T7 ─┴→ T8 → T9 → T10
```
