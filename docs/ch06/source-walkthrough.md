# ch06 源码讲解：权限系统

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`cd35c3f` → `86042aa`。
> 注意：`permission/rules.py` 的匹配部分在 ch12 被拆到 `globbing.py` / `matcher.py`（增加了 `=精确`、`~正则`、`!取反`）。本章只讲 ch06 的 glob 语义，ch12 讲解里再看扩展。

---

## 1. 本章做了什么

工具执行前加一道**五层串联、逐层短路**的闸门：

```
         prepare() 通过的调用（工具存在、参数合法、Plan 未拦）
                         │
  ① 黑名单（仅 bash）    ──命中──► DENY（任何模式、任何配置都解不开）
                         │
  ② 路径沙箱（文件工具） ──出界──► DENY
                         │
  ③ 规则 deny > ask > allow ──► DENY / ASK / ALLOW
                         │ 未命中
  ④ 模式兜底（按工具类别）──────► ALLOW / ASK（永不 DENY）
                         │ ASK
  ⑤ 人在回路（UI 四选一）─────► 允许本次 / 本会话允许 / 永久允许 / 拒绝
```

层 1-4 在 `PermissionEngine.check()`（纯函数式，同步）；层 5 在 `Agent._approve()`（异步，等 UI）。

**任何一层的拒绝都变成工具的错误结果回给模型**，Agent Loop 不中断——模型看到「路径在项目目录之外」会自己换个做法。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `permission/types.py` | `Mode`、`Category`、`Effect`、`Decision`、`Source`、`Choice`、`Verdict` |
| `permission/blacklist.py` | 危险命令正则表 |
| `permission/sandbox.py` | 路径解析（含符号链接）+ 是否在根目录内 |
| `permission/rules.py` | `Rule` / `RuleSet` / `split_command`：规则解析和合并裁决 |
| `permission/settings.py` | 三层 YAML 加载 + 「永久允许」写回 |
| `permission/engine.py` | `PermissionEngine`：串起 1-4 层，记住批准 |
| `agent/loop.py` | `_gate()`（1-4 层）、`_approve()`（第 5 层） |
| `agent/executor.py` | 需要批准的调用单独成批 |
| `agent/events.py` | `ApprovalRequested`（带 `asyncio.Future`） |
| `tui/widgets.py` | `ApprovalPrompt` 四选一组件；状态栏模式徽章 |
| `tui/app.py` | Shift+Tab 切模式 |

---

## 3. 类型：`permission/types.py`

```python
class Mode(Enum):      DEFAULT / ACCEPT_EDITS / PLAN / BYPASS     # .next() 给 Shift+Tab 循环
class Category(Enum):  READ / WRITE / EXEC                         # 工具类别
class Effect(Enum):    ALLOW / ASK / DENY                          # 规则声明的效果
class Decision(Enum):  ALLOW / ASK / DENY                          # 层 1-4 的结论
class Source(Enum):    BLACKLIST / SANDBOX / RULE / MODE           # 结论来自哪层
class Choice(Enum):    ALLOW_ONCE / ALLOW_SESSION / ALLOW_ALWAYS / DENY   # 用户的回答

@dataclass(frozen=True)
class Verdict:
    decision; source; reason; rule
    @property
    def choices(self):     # ask 规则命中时只给「允许本次/拒绝」
```

`Verdict.choices` 的小心思（`types.py:97`）：如果是 **ask 规则**导致的询问，「本会话允许 / 永久允许」毫无意义——会生成一条 allow 规则，但 ask 优先级高于 allow，下次照样问。所以只给两个选项。

`Mode.next()` 用 `list(Mode)` 的定义顺序循环，枚举顺序就是 Shift+Tab 的顺序。

---

## 4. 第 1 层：黑名单（`permission/blacklist.py`）

一组编译好的正则（`_PATTERNS`），`match_blacklist(command)` 返回命中片段或 `None`。

模块 docstring 很重要：

> It has no loading entry point: no setting, rule or mode (bypassPermissions included) can change or disable it.

**「没有加载入口」本身就是安全设计**：没有配置项能读到它，自然也就没法关掉。

正则构造技巧：

- 用变量拼片段：`_WIN_ROOT`（`C:` `C:\` `C:\*`）、`_WIN_SYSTEM`（Windows、Users、Program Files…）、`_WIN_HOME`（`~` `$HOME` `$env:USERPROFILE` `%USERPROFILE%`）。
- `_START = r"(?:^|[;&|(\s])"`：要求 `rm`、`del` 等词前面是行首、分隔符或空白，避免匹配 `farm` 这种词中间的 `rm`。因为空白也算，`echo rm -rf /` 同样会被拦——宁可误杀，这正是「启发式」的含义。
- PowerShell 的 `Remove-Item` 参数顺序随意，所以 `-Recurse` 在目标前、目标后各写一条。
- `shutdown` 只在**作为命令本身**时匹配（`(?:^|[;&|(])\s*shutdown`），避免误伤 `git log --grep shutdown`。

spec 明确说「黑名单是启发式防御，不追求穷尽」——它是最后一道保险，不是主要防线。主要防线是第 4 层：default 模式下所有命令都要确认。

---

## 5. 第 2 层：路径沙箱（`permission/sandbox.py`）

### 5.1 `resolve()`（`sandbox.py:45`）——先解析，后比较

```python
path = Path(raw).expanduser()
if not path.is_absolute(): path = base / path
path = Path(os.path.abspath(path))                 # 词法折叠 ..（Windows 自己就是这么处理的）
# 目标可能还不存在（新建文件、多级新目录）：找到最近的已存在祖先
missing = []
while not os.path.lexists(current):
    missing.append(current.name); current = current.parent
real = Path(os.path.realpath(current))             # 解析符号链接 / junction
for name in reversed(missing): real = real / name  # 拼回不存在的部分
```

为什么必须 `realpath`：项目里放一个指向 `C:\Windows` 的符号链接 `link`，`write_file("link/evil.dll")` 字面上在项目内，实际在外面。**先解析真实路径再比较**是防逃逸的唯一正确顺序。

为什么要「最近的已存在祖先」：`realpath` 对不存在的路径行为不可靠；但如果直接拒绝不存在的路径，就没法新建文件了。

`"\0" in raw` → 直接 `ValueError`：NUL 字节在 C 层会截断路径，是经典绕过手法。

### 5.2 `contains()`（`sandbox.py:71`）

```python
def _key(path): return os.path.normcase(str(path)).rstrip("\\/")
key == self._key or key.startswith(self._key + os.sep)
```

- `normcase`：Windows 上转小写、`/` 转 `\`，所以比较不区分大小写；
- `+ os.sep`：避免 `C:\proj` 误包含 `C:\project2`；
- 不同盘符、UNC 路径自然不满足 startswith，视为项目外。

`relative()` 给规则匹配用：项目相对路径、统一 `/`、根本身为 `.`。

> ch14 加了 `scoped()`（Worktree 用不同的沙箱根）；ch15 加了 `extra`（系统临时目录也允许）。

---

## 6. 第 3 层：规则（`permission/rules.py`）

### 6.1 规则语法

`Bash(git status)`、`Write(src/**)`、`Read(.env)`、`Bash`（无括号 = 该工具全部调用）。

`_RULE_RE = ^(Bash|Read|Write|Edit|Glob|Grep)(?:\((.*)\))?$`。工具名用 **UI 显示名**而不是线上名（`Bash` 而不是 `bash`）——用户在界面上看到什么就写什么。映射表在 `engine.py:33 RULE_NAMES`。

ch06 的匹配语义（现在在 `globbing.py`）：

- 路径：`*` 不跨 `/`，`**` 跨目录；Windows 不区分大小写；
- 命令：`*` 匹配任意字符（包括空格），`**` 等同 `*`；
- `\*` 表示字面星号；没有通配符即精确匹配。

### 6.2 复合命令拆分：`split_command()`（`rules.py:100`）

按 `;` `&&` `||` `|` 换行拆分，**引号内不拆**，单个 `&` 不拆（后台运行 / PowerShell 调用运算符）。

### 6.3 合并裁决：`RuleSet.evaluate()`（`rules.py:155`）

```
1. 任一 deny 规则命中（整条命令或任一段） → DENY
2. 任一 ask  规则命中（整条命令或任一段） → ASK
3. allow：
   - 非命令：任一命中 → ALLOW
   - 命令：无模式的 Bash 或「整条安全」的规则命中整条 → ALLOW
           否则必须「每一段」都被某条 allow 命中 → ALLOW
4. 都没有 → None（交给第 4 层）
```

**deny/ask 是「任一段命中即生效」，allow 是「每一段都要覆盖」**。这是本章最重要的安全不对称：

```
规则: allow Bash(git *)
命令: git status; Remove-Item -Recurse src
拆分: ["git status", "Remove-Item -Recurse src"]
第二段没有 allow 覆盖 → 不放行 → 交给模式兜底 → default 模式下询问用户
```

如果 allow 也是「任一段命中」，`Bash(git *)` 就成了万能钥匙。

ch06 原版只有 glob，所以「整条命中」只对无通配符的精确规则安全；ch12 引入 `is_whole_safe()` 统一判断哪些 matcher 可以吞整条命令。

### 6.4 层级只决定写到哪，不参与裁决

三层文件的规则**合并成一个集合**（`engine.py:86`），所以：项目级 deny 了 `Read(.env)`，本地级再 allow 也没用。这与很多工具「本地覆盖项目」的直觉不同，但更安全：团队在项目级定的禁令，个人无法悄悄解除。

---

## 7. 第 4 层：模式兜底（`engine.py:59-74`）

```python
def categorize(tool_name, read_only):
    write_file/edit_file → WRITE;  bash → EXEC;  read_only → READ
    其他 → EXEC        # 未知副作用按最危险处理（N7）——MCP 工具会走到这里

def mode_fallback(mode, category):
    READ 或 BYPASS → ALLOW
    ACCEPT_EDITS 且 WRITE → ALLOW
    其他 → ASK         # 兜底永远不会 DENY
```

| 模式 | 只读 | 文件写 | 命令 |
| --- | --- | --- | --- |
| default | 放行 | 确认 | 确认 |
| acceptEdits | 放行 | 放行 | 确认 |
| plan | 放行 | 确认 | 确认 |
| bypassPermissions | 放行 | 放行 | 放行 |

注意顺序：模式只在**规则未命中**时生效。`bypassPermissions` 下 ask 规则仍然会问、deny 规则仍然拒绝，黑名单和沙箱更不用说。

---

## 8. 引擎：`PermissionEngine`（`permission/engine.py`）

### 8.1 加载（`load()`，`engine.py:94`）

三层：`~/.mycoder/settings.yaml`（user）、`<root>/.mycoder/settings.yaml`（project）、`<root>/.mycoder/settings.local.yaml`（local）。启动模式按 local > project > user 取第一个合法 `default_mode`。

`settings.py` 的容错原则（模块 docstring）：

> A broken file or rule is skipped with a warning; loading never raises and never widens permissions. Warnings name the file but never quote its contents.

- 坏文件 → 跳过整个文件；坏规则 → 跳过这一条；都给警告（显示在对话区顶部）。
- **绝不放宽**：解析失败的 deny 规则被跳过确实会少一条限制，但不会因此「默认放行」——兜底仍是模式。
- 警告不引用文件内容：配置里可能有敏感信息。

### 8.2 `_target()`（`engine.py:133`）——把参数变成可匹配的目标

| 工具 | Target |
| --- | --- |
| bash | `kind="command"`，整条命令 + 拆分段 |
| read/write/edit | `kind="path"`，沙箱解析后的真实路径 + 项目相对路径 |
| glob/grep | 同上，`path` 缺省为 `.` |
| mcp__*（ch07） | `kind="name"` |

路径参数缺失 / 无法解析 → `BAD_PATH`，**安全拒绝**（fail closed）。

### 8.3 `_check()`（`engine.py:165`）

按 1→2→3→4 顺序写成直线代码，每层 `return` 即短路。代码结构和 spec 的流水线图一一对应，读起来像伪代码。

### 8.4 记住批准：`rules_for()` / `remember()`（`engine.py:212-242`）

用户选「本会话允许」→ 生成**精确**规则加入内存 `RuleSet`；选「永久允许」→ 同时 `append_allow()` 写进 `settings.local.yaml`。

- 生成的是**精确规则**（`exact_pattern()` 会把 `*` 转义成 `\*`），不是通配符——用户批准了 `npm test`，不能顺便批准 `npm test && rm -rf src`。
- 复合命令每一段各生成一条。
- `append_allow()` 写之前先完整读取、验证结构，**文件已损坏就拒绝写入而不是覆盖**（否则会抹掉用户的其他配置）。

---

## 9. 接入 Agent Loop

### 9.1 `_gate()`（`agent/loop.py:868`）

```python
for p in prepared:
    if p.error is None and p.tool is not None:          # 准备失败的不检查
        checked = self.permissions.check(...)
        if DENY: p = replace(p, error=ToolResult.error(checked.reason))   # 变成「准备失败」
        elif ASK: verdict = checked
    gated.append(p); asks.append(verdict)
```

**被拒绝的调用伪装成「准备失败」**：它们和未知工具、坏 JSON 走完全相同的路径——UI 显示红色、历史里有对应的 tool 结果、不执行。没有为「拒绝」新增任何特殊分支。

### 9.2 `_approve()`（`agent/loop.py:893`）

```python
future = loop.create_future()
emit(ApprovalRequested(call_id, display_name, detail, reason, choices, future))
choice = await future                         # 等 UI 设置结果
if choice in (ALLOW_SESSION, ALLOW_ALWAYS): self.permissions.remember(...)
return choice
```

**用 `asyncio.Future` 在 Agent 和 UI 之间传递一次性回答**：Agent 不知道 UI 怎么问，UI 只需要 `future.set_result(choice)`。用户按 Esc 取消回合 → task 被 cancel → `await future` 抛 `CancelledError` → 走 ch04 的取消清理。

`_detail()`（`loop.py:918`）：bash 显示完整命令（最多 500 字符），文件工具显示路径。**用户必须看到要批准的到底是什么**。

### 9.3 执行器：需要批准的调用单独成批

`plan_batches(prepared, asks)`：`asks[i]` 非空的调用即使是只读的，也独占一批。否则会出现「弹窗在等用户，旁边的并发调用已经在跑」的混乱。

DENY 的回答 → `ToolResult.error(USER_DENIED)`：「用户拒绝了本次调用。请换一种做法，或询问用户原因。」——又一次「错误信息里告诉模型下一步」。

---

## 10. UI

### 10.1 `ApprovalPrompt`（`tui/widgets.py:316`）

```
⚠ 需要确认：Bash
npm install lodash
default 模式下命令执行需要确认
❯ 1. 允许本次
  2. 本会话允许
  3. 永久允许
  4. 拒绝本次
↑↓ 选择 · Enter 确认 · 数字键直选 · Esc 取消本次任务
```

- `can_focus=True`，出现时抢焦点；`tab`/`shift+tab` 被吞掉，**用户回答之前焦点不能离开**。
- `choose()` 设置 future 结果，变成一行 `✓ 允许本次：Bash`，然后 post `Resolved` 消息，App 把焦点还给输入框。
- 回合结束时 `AssistantMessage.ended()` 把所有未回答的弹窗 `cancel()`（灰色「已取消」）。

### 10.2 模式切换

- `Shift+Tab` → `action_cycle_mode`（`tui/app.py:503`），忙时无效。
- `check_action` 里忙时**仍然消费** Shift+Tab（返回 True 但不做事），注释解释：否则按键会落到 Textual 的焦点切换，把焦点从待回答的弹窗上拉走。
- 状态栏 `MODE_STYLES`：DEFAULT 青、ACCEPT EDITS 绿、PLAN 黄、BYPASS 红；切到 BYPASS 时提示里额外加警告。

---

## 11. 思考题

1. 为什么 allow 规则要求「每一段都覆盖」，而 deny 只要「任一段命中」？写一个反例说明如果对称会出什么问题。
2. 沙箱为什么要先 `realpath` 再比较？如果先比较字面路径再解析，攻击者能怎么做？
3. 项目级 `deny: Read(.env)`，本地级 `allow: Read(.env)`，结果是什么？为什么这样设计？
4. 「永久允许」`npm test` 之后，模型执行 `npm test -- --watch` 会被放行吗？
5. MCP 工具没有 `read_only` 信息时，为什么归为 EXEC 而不是 READ？
6. 为什么拒绝的调用要「伪装」成准备失败，而不是新增一个 `denied` 状态？
