# mycoder ch06：权限系统 Tasks

> 包名 `mycoder`，源码在 `src/mycoder/`，新增子包 `mycoder.permission`。命令均在项目根执行，用 `.venv\Scripts\python.exe`。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `src/mycoder/permission/__init__.py` | 对外导出 |
| 新建 | `src/mycoder/permission/types.py` | Mode / parse_mode / Category / Effect / Decision / Source / Choice / Verdict |
| 新建 | `src/mycoder/permission/blacklist.py` | 危险命令正则 + `match_blacklist` |
| 新建 | `src/mycoder/permission/sandbox.py` | `Sandbox`：解析、祖先回退、包含判断、相对路径 |
| 新建 | `src/mycoder/permission/rules.py` | Rule / Target / RuleSet / parse_rule / split_command / match_command / match_path / exact_pattern |
| 新建 | `src/mycoder/permission/settings.py` | LoadedSettings / load_settings / append_allow |
| 新建 | `src/mycoder/permission/engine.py` | PermissionEngine / categorize / mode_fallback / 目标提取 |
| 修改 | `src/mycoder/paths.py` | 三层配置路径函数 |
| 修改 | `src/mycoder/agent/events.py` | + ApprovalRequested |
| 修改 | `src/mycoder/agent/executor.py` | plan_batches / execute_batched 接入 asks 与 approve |
| 修改 | `src/mycoder/agent/loop.py` | Mode 迁移、permissions、check、_approve |
| 修改 | `src/mycoder/agent/__init__.py` | 导出 ApprovalRequested；Mode 改为 re-export |
| 修改 | `src/mycoder/tui/widgets.py` | StatusBar 模式徽标、ApprovalPrompt、AssistantMessage.apply |
| 修改 | `src/mycoder/tui/app.py` | 引擎、启动模式、warnings、Shift+Tab、/plan /do |
| 修改 | `src/mycoder/tui/app.tcss` | 状态栏布局、待批准块样式 |
| 修改 | `scripts/cache_check.py` | 引擎 + BYPASS |
| 修改 | `src/mycoder/__init__.py`、`pyproject.toml` | 版本 0.6.0 |
| 新建 | `settings.example.yaml` | 权限配置示例 |
| 修改 | `.gitignore` | + `.mycoder/settings.local.yaml` |
| 修改 | `README.md` | 权限系统一节 |
| 新建 | `tests/test_permission_types.py`、`_blacklist.py`、`_sandbox.py`、`_rules.py`、`_settings.py`、`_engine.py` | permission 单测 |
| 修改 | `tests/conftest.py` | `permissions` 夹具、自动作答辅助 |
| 修改 | `tests/test_executor.py`、`tests/test_loop.py`、`tests/test_e2e*.py` | 新签名、权限集成用例 |
| 修改 | `tests/test_tui.py`、`tests/test_widgets.py` | 状态栏、Shift+Tab、ApprovalPrompt |
| 修改 | `tests/test_paths.py` | 新路径函数 |

---

## T1：permission 基础类型

**文件：** `src/mycoder/permission/types.py`、`src/mycoder/permission/__init__.py`、`tests/test_permission_types.py`
**依赖：** 无
**步骤：**
1. 定义 `Mode(Enum)`，取值为 `"default"`、`"acceptEdits"`、`"plan"`、`"bypassPermissions"`。
   - `label` 属性：返回 `DEFAULT` / `ACCEPT EDITS` / `PLAN` / `BYPASS`。
   - `next()` 方法：按定义顺序循环。
2. 定义 `parse_mode(value: object) -> Mode | None`：字符串去空白后大小写不敏感匹配四个值，其余（含非字符串）返回 None。
3. 定义 `Category`、`Effect`、`Decision`、`Source`、`Choice`，取值和中文文案见 plan。
4. 定义 `Verdict(frozen dataclass)`：字段为 `decision`、`source`、`reason=""`、`rule=None`。
   - `choices` 属性：`source is RULE and decision is ASK` 时返回 `(ALLOW_ONCE, DENY)`，否则四项按 ALLOW_ONCE、ALLOW_SESSION、ALLOW_ALWAYS、DENY 的顺序。
5. `__init__.py` 先导出上述类型，后续任务再补充。

**验证：** `pytest tests/test_permission_types.py -q`，需覆盖：
- `next()` 连续 4 次回到 DEFAULT；
- `label` 四个值正确；
- `parse_mode("ACCEPTEDITS")` 得 ACCEPT_EDITS，`parse_mode("x")`、`parse_mode(3)` 得 None；
- ask 规则触发的 Verdict 只有 2 个选项，模式触发的有 4 个。

## T2：危险命令黑名单

**文件：** `src/mycoder/permission/blacklist.py`、`tests/test_permission_blacklist.py`
**依赖：** 无
**步骤：**
1. 模块 docstring 写明：启发式防御，不追求穷尽，不可配置，任何模式都生效。
2. `_PATTERNS: tuple[re.Pattern, ...]`，全部用 `re.IGNORECASE` 编译，覆盖以下几类。
   - **PowerShell 递归删除**：`Remove-Item` 及别名 `rm` / `del` / `ri` / `rd` / `rmdir` / `erase`，同时带 `-Recurse`（或 `-r`）参数，目标是以下任一：
     - 盘符根（`C:\`、`C:/`、`C:`、`C:\*`）；
     - `~`、`$HOME`、`$env:USERPROFILE`、`$env:SystemRoot`；
     - `C:\Windows`、`C:\Users`、`C:\Program Files`。
   - **cmd 递归删除**：`rd /s`、`rmdir /s`，或 `del /s` 配合 `/q`，作用于盘符根或上述系统目录。
   - **类 Unix 递归删除**：`rm` 带含 `r` 或 `R` 的选项，目标为 `/`、`/*`、`~`、`~/`、`$HOME`。
   - **格式化与磁盘**：`format X:`、`Format-Volume`、`Clear-Disk`、`Initialize-Disk`、`diskpart`、`mkfs.*`、`dd ... of=/dev/`、重定向到 `/dev/(sd|hd|nvme|disk)`。
   - **fork 炸弹**：`:(){ :|:& };:` 的常见形式。
   - **系统破坏**：
     - `reg delete HKLM` / `HKCR`、`Remove-Item HKLM:`；
     - `bcdedit`；
     - `vssadmin delete shadows`、`wmic shadowcopy delete`；
     - `cipher /w`；
     - `chmod -R 777 /`、`chown -R ... /`。
   - **关机重启**：`Stop-Computer`、`Restart-Computer`、`shutdown`（作为命令出现时）。
3. 实现 `match_blacklist(command: str) -> str | None`：返回第一个命中的匹配片段（截断到 60 字符），未命中返回 None。

**验证：** `pytest tests/test_permission_blacklist.py -q`，用参数化表覆盖：
- **命中**：`rm -rf /`、`rm -fr ~`、`sudo rm -rf /*`、`Remove-Item -Recurse -Force C:\`、`remove-item c:\ -recurse`、`rd /s /q C:\`、`del /s /q C:\*`、`Format-Volume -DriveLetter D`、`format c:`、`:(){ :|:& };:`、`dd if=/dev/zero of=/dev/sda`、`Stop-Computer`、`reg delete HKLM\Software\X /f`、`Remove-Item -Recurse $env:USERPROFILE`。
- **不命中**：`rm -rf ./dist`、`rm -rf build`、`Remove-Item -Recurse .\build`、`Remove-Item -Recurse -Force node_modules`、`git status`、`Get-ChildItem C:\`、`echo format`、`python -m pytest`、`del notes.txt`。

## T3：路径沙箱

**文件：** `src/mycoder/permission/sandbox.py`、`tests/test_permission_sandbox.py`
**依赖：** 无
**步骤：**
1. `Sandbox.__init__(root)`：`self.root = Path(os.path.realpath(root))`，并预存 `self._key = os.path.normcase(str(self.root))`。
2. `resolve(raw, base)`，按以下步骤得到真实路径：
   1. `p = Path(raw).expanduser()`；相对路径用 `base / p`，再 `os.path.abspath` 做词法规整。
   2. 从 `p` 逐级向上找到第一个存在的祖先 `a`（`os.path.lexists` 或 `exists`），`real = os.path.realpath(a)`，再拼回剩余各段。
   3. 抛出的 `OSError` / `ValueError`（如含 NUL 字符）向上传递，由引擎处理。
3. `contains(path)`：`k = os.path.normcase(str(path))`，返回 `k == self._key or k.startswith(self._key.rstrip(os.sep) + os.sep)`。
4. `relative(path)`：在根内时返回 `path.relative_to(self.root).as_posix()`，空串时返回 `"."`。Windows 上大小写不同时，用 normcase 后的字符串切片，避免 `relative_to` 报错。

**验证：** `pytest tests/test_permission_sandbox.py -q`（`tmp_path` 下建 `proj/` 和 `outside/`），覆盖：
- 项目内已存在文件 → True；
- `proj/a/b/c/new.txt`（中间目录都不存在）→ True；
- `../outside/x.txt`、`outside` 的绝对路径、`C:\Windows\win.ini` → False；
- 另一盘符路径（Windows 下构造 `Z:\x`，不要求存在）→ False；
- 大小写不同的项目内路径 → True（仅 Windows）；
- 项目内 junction `proj/link → outside`，经它访问 `link/x.txt` → False（仅 Windows，用 `_winapi.CreateJunction` 创建）；
- symlink 场景：`os.symlink` 失败（无权限）时 skip；
- `relative` 对根返回 `"."`，对 `proj/src/a.py` 返回 `src/a.py`。

## T4：规则解析与匹配

**文件：** `src/mycoder/permission/rules.py`、`tests/test_permission_rules.py`
**依赖：** T1
**步骤：**
1. `Rule` 与 `Target` 数据类，字段见 plan；`Rule.text` 属性返回规则原文形式。
2. `parse_rule(text, effect, origin)`：
   - 去空白，按 `^(Bash|Read|Write|Edit|Glob|Grep)(?:\((.*)\))?$` 匹配，DOTALL；
   - 括号内为空串时视为非法；
   - 不匹配的（含未知工具名、括号不配对）返回 None。
3. `split_command(command)`：
   - 逐字符扫描，在单引号或双引号内不拆分；
   - 遇到 `;`、`&&`、`||`、`|`、`\n` 时切段；
   - 去掉每段首尾空白，丢弃空段。
4. `match_command(pattern, segment)`：
   - 把模式转成正则：`\*` 表示字面星号，`*` / `**` 转为 `.*`，其余字符 `re.escape`；
   - 用 `re.fullmatch`，DOTALL。
5. `match_path(pattern, rel)`：
   - `**/` 匹配零或多层目录，`**` 匹配任意字符，`*` 匹配 `[^/]*`，`\*` 表示字面星号；
   - Windows 上加 IGNORECASE；
   - 模式开头的 `./` 去掉。
6. `exact_pattern(literal)`：把 `\` 转义为 `\\`、`*` 转义为 `\*`，`match_command` 和 `match_path` 需对应识别 `\\`。
7. `RuleSet.evaluate(tool, target)`：
   - 定义 `hits(rule)`：
     - pattern 为 None 时恒真；
     - command 类型：pattern 对完整命令或任一命令段匹配；
     - path 类型：对 `rel` 匹配；
     - none 类型：只有 pattern 为 None 的规则才算命中。
   - 有任一 deny 命中 → `(DENY, rule)`；否则有任一 ask 命中 → `(ASK, rule)`。
   - allow：
     - path / none 类型：有任一命中即可；
     - command 类型：要么完整命令被某条 allow 精确命中，要么每个命令段都被某条 allow 命中（返回第一条命中的规则）。
   - 都不满足 → None。
   - 规则先按 tool 过滤。

**验证：** `pytest tests/test_permission_rules.py -q`，覆盖：
- 解析：`parse_rule("Bash(git *)")` 得 tool=Bash、pattern=`git *`；`"Read"` 得 pattern=None；`"Foo(x)"`、`"Bash("`、`"Bash()"` 得 None。
- 拆分：`split_command('git add . && git commit -m "a; b"')` 得 2 段，引号内的 `;` 不拆。
- 命令精确匹配：`Bash(git status)` 命中 `git status`，不命中 `git push`。
- 命令通配：`Bash(git *)` 命中 `git log --oneline`；但 allow 时不放行 `git status; Remove-Item x`，而 `git status && git diff` 可以放行。
- 路径通配：`Write(src/**)` 命中 `src/a/b.py`、不命中 `docs/x.md`；`Read(*.md)` 不命中 `docs/a.md`。
- 优先级：deny 与 allow 同时命中时为 deny；ask 与 allow 同时命中时为 ask。
- 复合命令里的 deny：`Bash(git push*)` 能拦住 `git add . && git push`。
- 转义：`exact_pattern("a*b")` 生成的规则只匹配字面 `a*b`，不匹配 `axxb`。

## T5：配置加载与写入

**文件：** `src/mycoder/permission/settings.py`、`src/mycoder/paths.py`、`tests/test_permission_settings.py`、`tests/test_paths.py`
**依赖：** T1、T4
**步骤：**
1. `paths.py` 新增 `user_settings_path()`、`project_settings_path(root)`、`local_settings_path(root)`，路径见 plan。
2. `load_settings(path, layer) -> LoadedSettings`，全程不抛异常：
   - 文件不存在 → 空设置。
   - 读文件出错（`OSError` / `UnicodeDecodeError`）、YAML 错误、顶层不是映射 → 空设置，并加一条 warning：`{层名}权限配置无法读取 / 格式错误，已忽略：{path}`。warning 里只有路径，不含文件内容。
   - `default_mode` 用 `parse_mode` 解析，非法值记 warning 后忽略。
   - `permissions` 不是映射时记 warning 并忽略；`allow` / `ask` / `deny` 不是字符串列表时，忽略该列表并记 warning。
   - 每条规则用 `parse_rule` 解析，非法的跳过并记 warning（warning 只显示规则原文，最多 80 字符）。
3. `append_allow(path, rule_text)`：
   - 读取现有 YAML，文件缺失或损坏时从 `{}` 开始。损坏的文件不覆盖，直接抛 `OSError("本地级权限配置损坏，未写入")`，由调用方按"写入失败"处理。
   - 确保 `permissions.allow` 是列表；已有同一条规则时直接返回。
   - 父目录 `mkdir(parents=True, exist_ok=True)`，`yaml.safe_dump(..., allow_unicode=True, sort_keys=False)`，以 UTF-8 写回。

**验证：** `pytest tests/test_permission_settings.py tests/test_paths.py -q`，覆盖：
- 文件缺失时得空设置、无 warning；
- `"a: [1"` 这类坏 YAML 得空设置和 1 条 warning，且 warning 不含文件内容；
- 顶层是列表时得 warning；
- `default_mode: turbo` 被忽略并记 warning；
- 混合了合法和非法规则时，合法规则仍然加载；
- `append_allow` 能新建文件，重复追加不产生重复条目，原有的 `default_mode` 和 deny 规则保留；
- 对损坏的文件 `append_allow` 抛 OSError，且文件内容不变。

## T6：引擎与前四层流水线

**文件：** `src/mycoder/permission/engine.py`、`src/mycoder/permission/__init__.py`、`tests/test_permission_engine.py`
**依赖：** T1–T5
**步骤：**
1. `categorize(tool_name, read_only)`：write_file / edit_file 为 WRITE；bash 为 EXEC；`read_only` 为真时为 READ；其余为 EXEC。
2. `mode_fallback(mode, category)`：
   - category 为 READ 或 mode 为 BYPASS → ALLOW；
   - ACCEPT_EDITS 且 WRITE → ALLOW；
   - 其余 → ASK。
3. `PermissionEngine.load(root, *, home=None)`：
   - 用 `Sandbox(root)` 解析项目根；realpath 失败时退回 `Path(root).absolute()`，并记 warning。
   - 依次加载 user（`home` 用于测试注入，缺省为 `paths.user_settings_path()`）、project、local 三层。
   - `start_mode` 取 local、project、user 中第一个非 None 的 `default_mode`，都没有时为 DEFAULT。
   - `warnings` 汇总各层的 warning。
   - `self._rules = RuleSet(所有层的规则)`；本会话规则也加入同一个 RuleSet，origin 记为 `"session"`。
4. `_target(tool_name, args)`，返回 `(Target, error_reason | None)`：
   - bash：`command` 必须是字符串（否则视为空串），据此生成 command 类型的 Target。
   - 文件类：
     - read_file / write_file / edit_file 取 `path`，glob / grep 取 `path`，缺省为 `"."`；
     - 不是非空字符串时返回错误原因；
     - 否则 `sandbox.resolve(raw, self.root)`，捕获 `OSError` / `ValueError` 并返回错误原因；
     - 解析成功时生成 path 类型的 Target，原始字符串留作原因文案。
   - 其他工具：none 类型。
5. `check(tool_name, args, read_only, mode)`，按 plan 的四层依次判定并短路，原因文案见 plan；每次记一行日志 `permission %s -> %s (%s)`。
6. `remember(tool_name, args, choice)`：
   - 只处理 ALLOW_SESSION 和 ALLOW_ALWAYS，其余选择直接返回。
   - 生成精确规则文本：bash 每段生成一条，文件类生成一条。
   - 先加入本会话 RuleSet，再在 ALLOW_ALWAYS 时对每条调用 `append_allow(local_settings_path(root), text)`。
7. `__init__.py` 导出 `PermissionEngine`。

**验证：** `pytest tests/test_permission_engine.py -q`（在 `tmp_path` 上建项目，`home` 指向 `tmp_path/"home"`），覆盖：
- **模式矩阵**：4 档 × 3 类共 12 个断言，与 spec F5 的表一致。
- **黑名单**：bypass 下 `rm -rf /` 被拒，source 为 BLACKLIST；即使有 allow 规则 `Bash` 也被拒。
- **短路**：
  - 黑名单优先于 deny 规则；
  - deny 规则命中后不进入模式兜底（bypass 下仍被拒）；
  - allow 规则在 default 下直接放行 bash。
- **跳层**：
  - write_file 的路径参数含 `rm -rf /` 字样时不被黑名单拦；
  - bash 的 `type ..\x` 不被沙箱拦，而是在 default 下得到 ASK。
- **沙箱**：read_file 读项目外路径 → DENY / SANDBOX；write_file 缺 path → DENY。
- **ask 规则**：`Read(.env)` ask 在 bypass 下得到 ASK，`choices` 长度为 2。
- **合并**：
  - user 层 deny `Bash(git push*)` 加 local 层 allow `Bash(git *)` → `git push` 被拒；
  - project 层 ask 加 local 层 allow → ASK。
- **启动模式**：三层分别写 plan、acceptEdits、bypassPermissions 时 local 层生效；删掉 local 后 project 层生效；全部删掉后为 DEFAULT。
- **降级**：project 层是坏 YAML 时 `load` 不抛异常，`warnings` 非空，其余层的规则照常生效。
- **未知工具**：未知且非只读的工具在 default 下为 ASK，在 bypass 下为 ALLOW（规则和黑名单都不适用，按 EXEC 处理）。
- **remember**：
  - ALLOW_SESSION 后同一调用变为 ALLOW，新建的引擎仍为 ASK；
  - ALLOW_ALWAYS 后本地级文件含精确规则，新建的引擎也为 ALLOW；
  - 复合命令 `git add . && npm test` 会写入 2 条规则。

## T7：agent 事件与执行器

**文件：** `src/mycoder/agent/events.py`、`src/mycoder/agent/executor.py`、`tests/test_executor.py`
**依赖：** T1
**步骤：**
1. `events.py` 新增 `ApprovalRequested`（`frozen=True, eq=False`，字段见 plan），并加入 `AgentEvent` 联合类型。
2. `plan_batches(prepared, asks)`：当 `asks[i]` 不为 None 时，该调用独占一批（先结束当前并发批）；其余逻辑与 ch04 相同。
3. `execute_batched(prepared, asks, registry, ctx, emit, results, approve)`：
   - `run_one(index)` 开头：如果 `asks[index]` 不为 None，先 `choice = await approve(index, asks[index])`。
   - choice 为 `Choice.DENY` 时，结果为 `ToolResult.error("用户拒绝了本次调用。请换一种做法，或询问用户原因。")`，发出 `ToolFinished` 后返回。
   - 其他选择照常执行。
   - `ToolStarted` 的发出时机不变（每批开头按调用顺序发出）。
4. 更新现有 `test_executor.py` 用例：传入 `asks=[None]*n`，以及一个不会被调用的 `approve`。

**验证：** `pytest tests/test_executor.py -q`，新增用例：
- `plan_batches([R, R(ask), R, W])` 得 `[[0], [1], [2], [3]]`；`[R, R, W]` 不传 ask 时为 `[[0, 1], [2]]`。
- approve 返回 DENY 时工具未执行、结果为错误；返回 ALLOW_ONCE 时工具被执行。
- 事件顺序为 ToolStarted → approve 被调用 → ToolFinished。

## T8：Agent 接入权限

**文件：** `src/mycoder/agent/loop.py`、`src/mycoder/agent/__init__.py`
**依赖：** T6、T7
**步骤：**
1. 删除 `loop.py` 中的 `class Mode`，改为 `from mycoder.permission import Mode`；`Mode.NORMAL` 全部改为 `Mode.DEFAULT`；`mode is Mode.PLAN` 的判断不变。`agent/__init__.py` 继续导出 `Mode`，并新增导出 `ApprovalRequested`。
2. `Agent.__init__` 增加必填关键字参数 `permissions: PermissionEngine`，保存为 `self.permissions`。
3. 新增 `_gate(prepared, mode) -> tuple[list[PreparedCall], list[Verdict | None]]`，对每个 `error is None` 且 `tool is not None` 的调用：
   - 执行 `v = self.permissions.check(call.name, p.args, tool.read_only, mode)`；
   - DENY → `dataclasses.replace(p, error=ToolResult.error(v.reason))`；
   - ASK → `asks[k] = v`。
4. `_run` 中，在 `prepared = [...]` 之后调用 `_gate`，再把 `asks` 和 `self._approve` 传给 `execute_batched`；`running` 元组不变。
5. `_approve(index, verdict)` 需要取得当前批次的 PreparedCall：用闭包，或在 `_run` 里构造 `functools.partial` 传入 prepared 列表。流程：
   1. 创建 future；
   2. `emit(ApprovalRequested(call.id, display_name, detail, verdict.reason, verdict.choices, future))`，其中 detail 对 bash 取完整 command（单行化后不截断，超过 500 字符时截断并加 `…`），对文件类取 `path` 参数，其他工具取 `key_arg`；
   3. `choice = await future`；
   4. ALLOW_SESSION / ALLOW_ALWAYS 时调用 `self.permissions.remember(...)`，捕获 `OSError` 只记 warning；
   5. 记日志 `approval %s -> %s`；
   6. 返回 choice。

   `emit` 需要作为 `_approve` 可用的参数，用闭包传递即可。
6. 取消时不需要额外处理：`await future` 抛出的 `CancelledError` 会落入现有的 `except asyncio.CancelledError` 分支。

**验证：** `python -c "from mycoder.agent import Agent, Mode, ApprovalRequested; print(Mode.DEFAULT)"` 输出 `Mode.DEFAULT`；`python -m ruff check src` 无告警。

## T9：测试夹具与 agent 测试

**文件：** `tests/conftest.py`、`tests/test_loop.py`、`tests/test_e2e.py`、`tests/test_e2e_tools.py`
**依赖：** T8
**步骤：**
1. 修改 `conftest.py`：
   - 新增夹具 `permissions(tmp_path)`，返回 `PermissionEngine.load(tmp_path / "proj", home=tmp_path / "home")`，目录需先创建。
   - 新增辅助函数 `run_events(turn, answer=None)`：遇到 `ApprovalRequested` 时用 `answer`（Choice 或回调）调用 `set_result`；`answer` 为 None 时抛 AssertionError("unexpected approval")，防止测试悄悄挂起。整个过程用 `asyncio.wait_for(..., 10)` 做超时保护。
2. 现有构造 `Agent(...)` 的地方补上 `permissions=...`。不测权限的用例把 `start_turn(text)` 改为 `start_turn(text, Mode.BYPASS)`，或者用只读的假工具，确保语义不变；原来的 `Mode.NORMAL` 改为 `Mode.DEFAULT`。
3. 在 `test_loop.py` 中新增以下用例：
   - **拒绝回灌**：模型请求读项目外文件，结果为 is_error 且含"路径在项目目录之外"，进入下一次迭代后模型正常收尾，StopReason 为 COMPLETED。
   - **保序配对**：同一批包含"沙箱外 read + 项目内 read + 被拒的 write（deny 规则）"，历史中 tool 消息的顺序和 tool_call_id 与调用一一对应，is_error 的分布正确。
   - **人在回路**：default 模式下 write_file 发出 ApprovalRequested。
     - 答 ALLOW_ONCE：文件写入；
     - 答 DENY：文件不存在，结果含"用户拒绝"；
     - 答 ALLOW_SESSION：同一回合或下一回合的同一调用不再发出询问；
     - 答 ALLOW_ALWAYS：本地级文件出现规则。
   - **只读并发不退化**：3 个只读调用（其中 1 个在沙箱外）不产生任何 ApprovalRequested，被拒的那个为错误；用假只读工具记录并发度，确认另外 2 个仍并发执行（沿用 ch04 的并发断言方式）。
   - **等待确认时取消**：收到 ApprovalRequested 后执行 `turn.cancel()`，最终事件为 TurnEnded(CANCELLED)；历史以 tool 结果"已取消"收尾，角色交替合法；再发一个回合 FakeProvider 收到合法的 messages；`asyncio.all_tasks()` 中没有遗留的回合任务。
   - **plan 迁移**：`Mode.PLAN` 下仍只暴露只读工具并带计划提醒，沿用 ch05 的断言。
   - **ask 规则让只读独占一批**：`Read(.env)` ask 与另一个 read 同批时，先询问 .env，另一个照常执行。

**验证：** `pytest tests/test_loop.py tests/test_e2e.py tests/test_e2e_tools.py tests/test_executor.py -q` 全部通过。

## T10：状态栏与待批准组件

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`、`tests/test_widgets.py`
**依赖：** T7
**步骤：**
1. 修改 `StatusBar`：
   - `compose` 改为依次 yield `#status-mode`（左侧，1fr）、`#status-usage`、`#status-model`；删除 `#status-provider`。
   - `set_mode(mode)`：显示 ` {mode.label} `，颜色为 DEFAULT 青底黑字、ACCEPT_EDITS 绿底、PLAN 黄底、BYPASS 红底白字。
   - `set_provider(name, model)` 改名为 `set_model(model)`。
2. 新增 `ApprovalPrompt(Static, can_focus=True)`：
   - 构造参数为 `ApprovalRequested`；`cursor = 0`；`resolved: Choice | None = None`。
   - `render`：内容见 plan。选项编号为 1..n，光标项前加 `❯` 并以 bold cyan 显示，其余项前加两个空格。
   - `on_key`：
     - up / down 循环移动光标并刷新；
     - enter 选中当前项；
     - `1`..`n` 直接选中；
     - 选中后 `event.stop()`，其余按键不处理（Esc / Ctrl+C 由 App 的 priority 绑定处理）。
   - `_choose(choice)`：
     - future 未完成时 `set_result`；
     - `resolved = choice`，渲染为一行：允许类为 `✓ {choice.value}`，拒绝为 `✗ 拒绝本次`；
     - `can_focus = False`，然后发出 `ApprovalPrompt.Resolved` 消息，App 收到后把焦点交还输入框。
   - `cancel()`：未选择时显示 `已取消`，同样把 `can_focus` 设为 False。
3. 修改 `AssistantMessage.apply`：
   - `ApprovalRequested` 事件：关闭当前文本段，挂载 `ApprovalPrompt` 并 `focus()`，调用 `_on_change`。
   - `TurnEnded` 事件：对仍未选择的 ApprovalPrompt 调用 `cancel()`。
4. `app.tcss`：调整状态栏选择器，并给 `ApprovalPrompt` 加左边框（黄色）和上下 margin。

**验证：** `pytest tests/test_widgets.py -q`，新增用例（通过最小 App 挂载组件）：
- 四个模式的 `set_mode` 文本正确，状态栏渲染文本里没有供应商名；
- ApprovalPrompt：
  - 默认光标在第 1 项；
  - 按 down 再按 enter，future 得到 ALLOW_SESSION；
  - 按数字 `4` 得到 DENY；
  - 只有 2 个选项时按 `3` 无效；
  - `cancel` 后显示"已取消"。

## T11：App 接入

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`
**依赖：** T8、T10
**步骤：**
1. `MyCoderApp.__init__` 增加可选参数 `permissions: PermissionEngine | None = None`；缺省时用 `PermissionEngine.load(self.cwd)`。初始化 `self.mode = self.permissions.start_mode`。
2. `on_mount`：先 `self.status.set_mode(self.mode)`；每条 warning 挂载一个 `ModeNotice`（黄色）；然后按原逻辑选择供应商。
3. `_activate`：构造 `Agent(..., permissions=self.permissions)`；`self.status.set_provider(...)` 改为 `set_model(cfg.model)`；保留日志 `provider active`。
4. `BINDINGS` 新增 `Binding("shift+tab", "cycle_mode", priority=True, show=False)`；`check_action` 对 `cycle_mode` 返回 `self.agent is not None and not self.busy`。
5. 新增 `action_cycle_mode`：
   - `new = self.mode.next()`；
   - 提示文案：PLAN 时为 `PLAN_NOTICE`，其他为 `已切换到 {new.value} 模式`，BYPASS 额外加一句 `：除黑名单和项目目录限制外，不再询问`；
   - 调用 `self._set_mode(new, 提示)`。
6. `_set_mode` 的日志改为 `mode: %s` 并输出 `mode.value`；`/do` 改为 `Mode.DEFAULT`，并调整 DO_NOTICE 文案：`已切回 default 模式`。
7. `on_approval_prompt_resolved` 中执行 `self.prompt.focus()`。
8. Esc / Ctrl+C 的行为无需修改：等待确认时 `self.turn` 不为 None，会走取消逻辑。验证时需确认焦点在 ApprovalPrompt 上时，priority 绑定仍然生效。

**验证：** `pytest tests/test_tui.py -q`，新增用例（`run_test` + pilot，FakeProvider，使用 `permissions` 夹具）：
- **Shift+Tab 循环**：空闲时按 4 次，`app.mode` 依次为 ACCEPT_EDITS、PLAN、BYPASS、DEFAULT；每次对话区多出一条 ModeNotice；状态栏文字随之变化。
- **忙碌时无效**：FakeProvider 阻塞住回合时按 shift+tab，`mode` 不变。
- **跨回合保持**：切到 ACCEPT_EDITS 后发起一个回合，FakeProvider 记录的请求所用模式（通过工具集或 reminder 观察）以及 `app.mode` 都仍为 ACCEPT_EDITS。
- **/plan 与 /do**：`/plan` 后 mode 为 PLAN；`/do` 后 mode 为 DEFAULT，且发送了执行指令。
- **待批准流程**：FakeProvider 请求 write_file 后出现 ApprovalPrompt 且获得焦点；pilot 按 `1`，文件被写入，焦点回到输入框。
- **等待确认时按 Esc**：回合结束（CANCELLED），程序未退出，ApprovalPrompt 显示"已取消"；再发一条消息能正常完成。
- **等待确认时按 Ctrl+C**：同样只取消回合，不退出程序。
- **启动模式**：local 层配置 `default_mode: plan` 时，启动后状态栏显示 PLAN，第一个回合只暴露只读工具。
- **配置 warning**：project 层是坏 YAML 时，启动后对话区显示 warning，程序可正常对话。

## T12：脚本、示例、文档与版本

**文件：** `scripts/cache_check.py`、`settings.example.yaml`、`.gitignore`、`README.md`、`src/mycoder/__init__.py`、`pyproject.toml`
**依赖：** T8、T11
**步骤：**
1. `cache_check.py`：构造 `PermissionEngine.load(work)` 并传给 Agent，两个回合都用 `Mode.BYPASS`。
2. `settings.example.yaml`：
   - 注释说明三层文件的位置、合并规则（deny > ask > allow，与所在层无关）、四档模式和 Shift+Tab 切换方式；
   - 写明只读工具默认就会放行，allow 规则主要用来免确认地放行 Bash / Write，deny / ask 也可以作用于只读工具（如 `Read(.env)`）；
   - 示例：`default_mode: default`；allow 为 `Bash(git status)`、`Bash(git diff*)`、`Bash(python -m pytest*)`；ask 为 `Bash(git push*)`；deny 为 `Read(.env)`、`Write(.env)`。
3. `.gitignore` 增加 `.mycoder/settings.local.yaml`。
4. README 新增"权限系统"一节，内容包括：五层流程、规则语法、三层文件、四档模式、Shift+Tab、待批准块的四个选项、黑名单不可关闭；版本信息和文档链接更新为 ch06。
5. 版本号改为 0.6.0（`__init__.py` 和 `pyproject.toml` 两处），并重新安装 uv tool。

**验证：** `python scripts/cache_check.py --help` 正常输出；`git check-ignore .mycoder/settings.local.yaml` 有输出；`mycoder --version` 输出 `mycoder 0.6.0`。

## T13：全量检查

**文件：** —
**依赖：** T1–T12
**步骤：**
1. `python -m ruff check .`
2. `python -m pytest -q`
3. 断网全量运行：`python -m pytest -q -p nonet`（沿用 ch05 的 nonet 插件）。
4. `git diff 93f4a76 --stat -- src/mycoder/providers src/mycoder/tools`，确认为空。

**验证：** 以上四项全部通过；providers 和 tools 的 diff 为空。

## 执行顺序

```
T1 ─┬─→ T4 ─→ T5 ─┐
T2 ─┤              ├─→ T6 ─┐
T3 ─┘──────────────┘       ├─→ T8 ─→ T9
T1 ─→ T7 ──────────────────┘    │
                         T7 ─→ T10 ─┐
                         T8 ────────┴─→ T11 ─→ T12 ─→ T13
```

依赖：T4←T1；T5←T1、T4；T6←T1–T5；T7←T1；T8←T6、T7；T9←T8；T10←T7；T11←T8、T10；T12←T8、T11；T13←全部。

提交分组：T1–T6（permission 包）一次，T7–T9（agent 接入）一次，T10–T11（界面）一次，T12–T13（收尾）一次。
