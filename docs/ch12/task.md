# ch12 Hook 生命周期挂钩系统 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/permission/matcher.py` | 四种匹配器与工厂 |
| 修改 | `src/mycoder/permission/rules.py` | Rule 持有 matcher；判定改用 matcher |
| 修改 | `src/mycoder/permission/settings.py` | 无效规则的警告附原因 |
| 新建 | `src/mycoder/hook/{__init__,model,loader,actions,engine}.py` | Hook 包 |
| 修改 | `src/mycoder/tools/bash.py` | `kill_tree` 改为公开 |
| 修改 | `src/mycoder/context/session.py` | `SessionRuntime.hooks` |
| 修改 | `src/mycoder/agent/{events,executor,loop}.py` | 新事件，`after` 回调，各时刻分派 |
| 修改 | `src/mycoder/command/{builtins,ui}.py` | `/hooks` |
| 修改 | `src/mycoder/tui/{app,widgets}.py` | 会话事件、提交拦截、收尾 |
| 修改 | `src/mycoder/cli.py` | 加载与收尾 |
| 新建 | `tests/test_permission_matcher.py`、`tests/test_hook_*.py`、`tests/test_loop_hooks.py`、`tests/test_tui_hooks.py` | 测试 |
| 新建 | `scripts/acceptance/ch12/e2e.py` | 真机验收 |

## T1 匹配器
**文件：** `permission/matcher.py`　**依赖：** 无
1. 实现四个 frozen dataclass 和 `Matcher` 协议；GlobMatcher 按 kind 调用 `match_command` / `match_path`，`hook` kind 先把 `\` 换成 `/`。
2. 实现 `compile_pattern`：前缀 `=`、`~`、`!`，转义 `\=`、`\~`、`\!`；空串、`!` 后为空、正则错误都抛 `MatcherError`，信息为中文。
3. 实现 `compile_spec`：类型校验，bool/int/float 转文本，`not` 递归处理 `inner`。
4. 实现 `is_whole_safe`。

**验证：** `test_permission_matcher.py`，参数化覆盖四种类型 × 空串、转义、嵌套 not、Windows 路径、正则错误。

## T2 权限规则接入
**文件：** `rules.py`、`settings.py`　**依赖：** T1
1. `Rule.matcher` 设为 `compare=False`；新增 `parse_rule_checked`，`parse_rule` 包装它。
2. `_hits_whole`、`evaluate` 改用 matcher；allow 的整串快速通道只对 `is_whole_safe` 开放。
3. settings 的无效规则警告附上原因。

**验证：** ch06 的权限测试全部通过；新增 `=`、`~`、`!` 的 deny/allow 用例，以及「`!~^rm` 作为 allow 不放行 `ls && rm x`」「`~^git` 作为 allow 不放行 `git s; rm y`」。

## T3 hook.model
**文件：** `hook/model.py`　**依赖：** T1
定义 Event（含 `blocking`）、Combine、Atom、Condition、四种动作、HookRule、HookState、DispatchResult，以及 `field_text`、`evaluate`、`payload_json`。

**验证：** 单元测试覆盖嵌套取值、缺失字段、bool、dict，以及 all_of / any_of。

## T4 hook.loader
**文件：** `hook/loader.py`　**依赖：** T3
1. `hook_paths`、`parse_duration`。
2. `load_hooks`：读文件、YAML、顶层结构 → 逐条 `_parse_rule` → 名字去重（项目级优先）→ 返回 HookEngine 和警告。
3. 校验 F8 列出的每一类错误；body 模板预检。

**验证：** `test_hook_loader.py`：每类错误各一个用例；合法文件得到规则；两个文件合并后顺序正确；只读取实际存在的来源。

## T5 hook.actions
**文件：** `hook/actions.py`、`tools/bash.py`　**依赖：** T3
1. `kill_tree` 改为公开，保留 `_kill_tree` 别名。
2. shell：spawn、stdin 写入 JSON、等待（超时）、处理取消、判定退出码。
3. http：发请求、渲染模板、解析拦截响应。
4. prompt、subagent。
5. `run_action` 统一写日志并兜底异常。

**验证：** `test_hook_actions.py` 用真实子进程（当前平台的 shell）和本地 `http.server` 线程。

## T6 hook.engine
**文件：** `hook/engine.py`、`hook/__init__.py`　**依赖：** T4、T5
实现 dispatch 的顺序、only_once、异步规则、拦截后停止、异常兜底，以及 `background` 串行链、`spawn`、`drain`。

**验证：** `test_hook_engine.py`：用假 runner 记录调用顺序；拦截后不再执行后续规则；非拦截事件中 blocked 结果被忽略；异步规则立即返回；`drain` 超时后取消剩余任务；runner 被取消时异常向外传播。

## T7 Agent 接入
**文件：** `context/session.py`、`agent/events.py`、`agent/executor.py`、`agent/loop.py`　**依赖：** T6
1. `SessionRuntime.hooks`。
2. 新增 `StopReason.BLOCKED`、`PromptChecking`、`PromptBlocked`。
3. `execute_batched(after=)`：用户拒绝和正常执行的路径都要调用。
4. Agent：`hooks` 参数、`_payload`、`_dispatch`、`_hook_gate`，以及 PreUserMessage、补充提醒拼接、Stop、Notification、PreCompact、PostCompact、`session_event`、`end_session`、等待会话事件任务、`check_prompt`、fork 接入。

**验证：** `test_loop_hooks.py` 覆盖各时刻、拦截、注入、only_once、取消、fork；ch04–ch11 的 loop 测试不受影响（没有 hooks 时行为相同）。

## T8 /hooks 命令
**文件：** `command/builtins.py`、`command/ui.py`　**依赖：** T3
注册 LOCAL 命令 `/hooks`，按事件分组输出，没有 Hook 时显示「没有已加载的 Hook」。

**验证：** `test_command_builtins`：内置命令共 13 条，测试 `/hooks` 的输出格式。

## T9 App 与 cli 接入
**文件：** `tui/app.py`、`tui/widgets.py`、`cli.py`　**依赖：** T7、T8
1. App：`hooks` 参数；`_activate`、`new_session`、`resume_session` 中的会话事件；`check_prompt`；`_consume` 的待定状态处理；`finish_hooks`；`hook_rules`、`hook_sources`。
2. widgets：BLOCKED 不显示停止提示，忽略两个新事件。
3. cli：`load_hooks`，警告打印到 stderr 并作为提示，项目级 Hook 的安全提示，`run_app(hooks=)`，退出后调用 `finish_hooks`。

**验证：** `test_tui_hooks.py`、`test_cli` 的新用例。

## T10 收尾与验收
1. 跑 ruff、全量测试、断网测试、`--version`（0.12.0）；README 新增 Hook 一节和权限前缀说明。
2. `scripts/acceptance/ch12/e2e.py`：真实 deepseek 加本地 HTTP 服务。
3. 写 `acceptance.md`，勾选 checklist，在验收 README 里加 ch12 行，提交。

## 执行顺序

```
T1 → T2
T1 → T3 → T4 ─┐
       T3 → T5 ┴→ T6 → T7 → T9 → T10
       T3 → T8 ─────────────↗
```
