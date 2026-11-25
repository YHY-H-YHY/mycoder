# ch10 斜杠命令体系 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/command/__init__.py` | 导出 |
| 新建 | `src/mycoder/command/model.py` | Kind、Command、display_width、pad |
| 新建 | `src/mycoder/command/registry.py` | Registry、CommandError |
| 新建 | `src/mycoder/command/parser.py` | parse、ParsedCommand |
| 新建 | `src/mycoder/command/ui.py` | UI 协议 |
| 新建 | `src/mycoder/command/dispatch.py` | dispatch、提示文案 |
| 新建 | `src/mycoder/command/builtins.py` | 12 条命令、register_builtins、build_registry |
| 新建 | `src/mycoder/tui/complete.py` | CompletionMenu |
| 修改 | `src/mycoder/tui/app.py` | UI 实现、dispatch、菜单、new_session |
| 修改 | `src/mycoder/tui/widgets.py` | PromptInput 菜单按键、StatusBar.reset_usage、READY_TEXT |
| 修改 | `src/mycoder/tui/app.tcss` | 菜单样式 |
| 删除 | `src/mycoder/tui/commands.py` | 被 command 包取代 |
| 修改 | `src/mycoder/memory/manager.py` | note_files、entry_count |
| 修改 | `src/mycoder/cli.py` | 启动期注册、冲突退出、透传 commands/instruction_files |
| 新建 | `tests/test_command_registry.py`（含解析测试）、`tests/test_command_builtins.py`、`tests/test_tui_completion.py` | 新测试 |
| 修改 | `tests/test_tui_commands.py`、`tests/test_tui.py`、`tests/test_memory.py`、`tests/test_cli.py`、`tests/test_mcp_integration.py` | 迁移与补充 |
| 新建 | `scripts/acceptance/ch10/e2e.py` | 真机验收 |
| 修改 | `README.md`、`pyproject.toml`、`src/mycoder/__init__.py`、`scripts/acceptance/README.md` | 文档与版本 0.10.0 |

## T1: 命令模型

**文件：** `command/model.py`　**依赖：** 无
1. `Kind(str, Enum)`：LOCAL/UI/PROMPT。
2. `Command` 冻结 dataclass（字段见 plan），属性 `takes_args`、`usage`、`allowed_when_busy`。
3. `display_width(s)`：`unicodedata.east_asian_width` 为 W/F 计 2，其余 1；`pad(s, width)` 右侧补空格到显示宽度。

**验证：** `python -c "from mycoder.command.model import Command, Kind, pad"`；pad("模式", 6) 显示宽度为 6（T4 测试中断言）。

## T2: 注册中心

**文件：** `command/registry.py`　**依赖：** T1
1. `CommandError(Exception)`。
2. `register`：名字与每个别名需匹配 `^[a-z][a-z0-9_-]*$`，否则 `CommandError("命令名不合法：<x>")`；任一已被占用 → `CommandError("命令名冲突：/<x> 已被 /<owner> 使用")`；同一命令的别名与自己的名字重复也算冲突。
3. `lookup`（转小写）、`visible`（非隐藏按名排序）、`complete(prefix)`（小写前缀，只比 name）、`help_text`（用法列按最大显示宽度 + 2 对齐，首行「可用命令：」）、`__len__`。

**验证：** T4 的注册中心测试。

## T3: 解析

**文件：** `command/parser.py`　**依赖：** 无
1. `parse(text)`：`strip().split(maxsplit=1)`；首段 fullmatch `/([A-Za-z][A-Za-z0-9_-]*)` 才是命令；name 小写；args 为剩余部分 strip。

**验证：** T4 的解析测试。

## T4: command 包基础测试

**文件：** `tests/test_command_registry.py`（注册与解析合在一个文件）　**依赖：** T1–T3
1. 注册：名字冲突、别名冲突、别名撞名字、自身别名重复、不合法名字（`Help`、`1x`、`a b`）都抛 `CommandError` 且消息含冲突名。
2. lookup 大小写不敏感、别名命中；隐藏命令可 lookup 但不在 visible/complete/help_text 中。
3. `complete("s")` 只按名前缀；别名 `h` 不出现在 `complete("h")` 之外的匹配里（help 本身按名匹配）；`complete("")` 为全部可见。
4. help_text 按名排序、两列对齐（中文描述也对齐）。
5. 解析：`/Help`→("help","")；`/plan 写个函数`→("plan","写个函数")；`  /do  `→("do","")；`hello`、`/`、`/home/a.py 是什么`、`/1x`、空串 → None。

**验证：** `pytest -q tests/test_command_registry.py` 全绿。

## T5: UI 协议与分发

**文件：** `command/ui.py`、`command/dispatch.py`　**依赖：** T2、T3
1. `UI(Protocol)` 方法见 plan。
2. 常量：`UNKNOWN_COMMAND = "未知命令 /{name}，输入 /help 查看可用命令"`、`NO_ARGS = "/{name} 不接受参数"`、`WAIT_FOR_TURN = "请等待当前任务完成"`、`COMMAND_FAILED = "/{name} 执行失败：{error}"`。
3. `dispatch` 按 plan 流程实现；日志 `command: /%s (%s)` 只记名字与类型；handler 异常 `log.warning("command /%s failed: %s", name, type(e).__name__)`。

**验证：** T7 的分发测试。

## T6: 12 条内置命令

**文件：** `command/builtins.py`、`command/__init__.py`　**依赖：** T5
1. 常量 `PLAN_NOTICE`（从 app 移来，原文不变）、`DO_NOTICE`、`REVIEW_DIRECTIVE`（含「审查」）、`NO_MEMORY = "没有已加载的记忆文件"`、`NEW_SESSION = "已开始新会话 {id}"`、`NOT_WRITTEN = "（尚未写入）"`。
2. 按 plan 表格实现 handler；/status 键为「模式、Token、工具、记忆、模型、目录」，Token 值 `输入 N · 输出 M`，记忆值 `N 条`；/session 两行键「会话、存档」。
3. `register_builtins(reg)` 注册 12 条；`build_registry()` 新建并注册后返回。
4. `__init__` 导出 Kind、Command、Registry、CommandError、parse、ParsedCommand、UI、dispatch、build_registry、register_builtins 与文案常量。

**验证：** T7。

## T7: 内置命令测试

**文件：** `tests/test_command_builtins.py`　**依赖：** T6
1. `FakeUI`：记录 notices、调用（set_permission_mode、send_prompt、exit_app、compact、open_resume、new_session），查询方法返回可配置值，`busy` 可设。
2. 测：build_registry 恰好 12 条、名字集合；每条命令的 kind；/help 输出 12 行且与 `/h`、`/HELP` 相同；/status 6 行顺序与值；/memory 分组与空提示；/permission；/session 两种状态；/plan 有无参数；/do 先 set_permission_mode(DEFAULT, DO_NOTICE) 再 send_prompt("/do", EXECUTE_DIRECTIVE)；/review 注入含「审查」；/clear 调 new_session 并提示新 id；/exit 调 exit_app；/compact、/resume。
3. dispatch：非命令返回 False 且无调用；未知命令提示文案；`/status x` → NO_ARGS；忙碌时 LOCAL 执行、UI/PROMPT 提示 WAIT_FOR_TURN、/exit 执行；handler 抛异常 → COMMAND_FAILED 提示；日志不含参数（caplog）。
4. 冲突：在 build_registry() 结果上再注册同名命令抛错。

**验证：** `pytest -q tests/test_command_builtins.py` 全绿。

## T8: MemoryManager 列文件与计数

**文件：** `memory/manager.py`、`tests/test_memory.py`　**依赖：** 无
1. `note_files() -> dict[Level, list[str]]`：各级目录下 `*.md` 文件名排序；目录不存在为空列表。
2. `entry_count()`：两级 `load_index()` 中以 `- [` 开头的行数之和。
3. 测试两者（含空目录）。

**验证：** `pytest -q tests/test_memory.py` 全绿。

## T9: 部件改动

**文件：** `tui/widgets.py`、`tui/complete.py`、`tui/app.tcss`　**依赖：** T2
1. `READY_TEXT = "就绪 · Enter 发送，Ctrl+J 换行，Esc 取消，Shift+Tab 切换模式，输入 /help 查看命令，Ctrl+C 退出"`。
2. `StatusBar.reset_usage()`：计数归零并清空显示。
3. `CompletionMenu(Static)`：按 plan 实现 sync/move/selected/dismiss/render_rows；`active` 时加 CSS 类 `active`。
4. `PromptInput.completion = None`；`_on_key` 开头：菜单激活时处理 up/down/enter/tab/escape（plan 交互图），处理过的键 `stop()+prevent_default()`。
5. tcss：`CompletionMenu { display: none; height: auto; border: round cyan; padding: 0 1; }`、`CompletionMenu.active { display: block; }`。

**验证：** T11 菜单测试。

## T10: App 接入

**文件：** `tui/app.py`、删除 `tui/commands.py`　**依赖：** T6、T8、T9
1. 新参数 `commands`、`instruction_files`；`self.commands = commands or build_registry()`。
2. compose 加 `CompletionMenu(self.commands, id="completion")`；on_mount 设置 `prompt.completion`。
3. `on_prompt_input_submitted` 改为 plan 中的流程；`on_text_area_changed` 调 `sync`；`check_action` 中菜单激活时 `cancel_turn` 返回 False。
4. 实现 UI 协议全部方法；`new_session` 按 plan；`exit_app` 先取消 turn 再 `exit()`。
5. 删除 `run_plan`、`run_do`、旧常量与对 `tui.commands` 的导入；`mode_notice` 使用 command 包的 `PLAN_NOTICE`。
6. 删除 `src/mycoder/tui/commands.py`。

**验证：** `python -c "import mycoder.tui.app"`；T11 全绿。

## T11: TUI 测试

**文件：** `tests/test_tui_commands.py`、`tests/test_tui.py`、`tests/test_tui_completion.py`　**依赖：** T10
1. 迁移 test_tui_commands：删除对旧表的单元测试（已由 T4/T7 覆盖），保留 compact/未知命令/参数/路径/忙碌用例并改为新文案；新增：/help 输出、/status 与状态栏一致、/permission 随 Shift+Tab 变化、/session 尚未写入→写入后、/clear（对话区清空、token 0、id 变化、历史空、旧存档不变、再说话后 /resume 列表含旧会话）、/review（显示 `/review`、请求最后一条含「审查」）、忙碌时 /status 输出而 /clear /review /resume 提示、忙碌时 /exit 退出、`/quit`、`/new`、就绪行只含 /help。
2. test_tui.py 中「未知命令 /help」用例改为其他未知名。
3. test_tui_completion：输入 `/` 显示 8 行且含 12 条中前 8 条、↓×8 后滚动；`/s` 两项；↓+Enter 执行 /status；`/sta`+Tab → 输入 `/status `、菜单关闭；Esc 关闭且文本保留、且不取消任务；删空关闭；Ctrl+J 多行不显示；`/zz` 显示无匹配、Enter 得到未知命令提示、Tab 无效果；菜单关闭时 ↑↓ 不受影响（Enter 正常提交）。

**验证：** `pytest -q tests/test_tui*.py` 全绿。

## T12: cli 接入

**文件：** `cli.py`、`tests/test_cli.py`、`tests/test_mcp_integration.py`　**依赖：** T6、T10
1. `run`：在配置加载与日志初始化之后 `commands = build_registry()`，捕获 `CommandError` → `print(f"命令注册失败：{e}", file=sys.stderr)`，返回 1；计算 `instruction_files = [p for p, _ in instruction_sources(cwd, home) if p.is_file()]`。
2. `run_app(..., commands=None, instruction_files=())` 透传给 app_factory。
3. 测试：monkeypatch `register_builtins` 让它重复注册 → `cli.run([]) == 1` 且 stderr 含冲突名；正常启动时 app 拿到 12 条命令与指令文件列表。FakeApp 已接受 `**kwargs`。

**验证：** `pytest -q tests/test_cli.py tests/test_mcp_integration.py` 全绿。

## T13: 文档、版本、全量检查

**依赖：** T11、T12
1. README 新增「斜杠命令」一节（命令表、别名、补全键位、忙碌规则），删去旧的零散说明中重复的命令列表。
2. 版本 0.10.0（pyproject 无 BOM 写回、`__init__.py`）。
3. `pytest -q`、`ruff check src tests scripts`、断网 pytest。

**验证：** 全绿；`mycoder --version` 输出 0.10.0。

## T14: 真机验收

**文件：** `scripts/acceptance/ch10/e2e.py`、`docs/ch10/acceptance.md`　**依赖：** T13
1. 场景脚本（真实 deepseek、无头 App、隔离 home）覆盖 checklist E1–E8。
2. 冲突场景：子进程以 `python -c` 运行，在 `register_builtins` 被重复注册的条件下调用 `cli.run`，检查退出码 1 与报错（不改源码）。
3. 写验收报告，勾选 checklist，更新 `scripts/acceptance/README.md`，提交。

**验证：** 脚本全部 PASS；报告完成。

## 执行顺序

```
T1 → T2 ─┬→ T4
T3 ──────┘
T2,T3 → T5 → T6 → T7
T8（并行）
T2 → T9
T6,T8,T9 → T10 → T11
T6,T10 → T12 → T13 → T14
```
