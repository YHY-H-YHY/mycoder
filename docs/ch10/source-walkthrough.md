# ch10 源码讲解：斜杠命令系统

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交：`a7a9c44`（单个提交）。

---

## 1. 本章做了什么

ch04 起 `/plan`、`/do`、`/exit` 各自硬编码在输入处理里；ch08 加 `/compact` 时做了个简易表（`tui/commands.py`）；ch09 又加了 `/resume`。命令越来越多，需要一个正式的体系：

```
PromptInput ──Submitted(text)──► MyCoderApp.on_prompt_input_submitted
                                    │
                         dispatch(registry, ui=self, text)
                                    │
                    parse(text) ──None──► 普通消息，发给模型
                                    │ ParsedCommand(name, args)
                    registry.lookup(name) ──None──► 「未知命令」
                    参数检查 / 忙碌检查
                    cmd.handler(ui, args)       ← 只通过 UI 协议操作界面
```

三个核心设计：

1. **命令包与 UI 框架无关**：`mycoder/command/` 不 import textual。命令通过 `UI` 协议（`Protocol`）操作界面，App 实现这个协议，测试用一个普通的假对象。
2. **注册时校验冲突**：命令名或别名冲突在**启动时**就报错退出（ch10 F2），而不是运行时随机覆盖。
3. **三类命令**：LOCAL（只打印）、UI（改界面状态）、PROMPT（发消息给模型）——决定了忙碌时能否执行。

还加了输入 `/` 时弹出的**补全菜单**。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `command/model.py` | `Command` 数据类、`Kind`、中文宽度对齐工具 |
| `command/parser.py` | `parse()`：区分命令和以 `/` 开头的路径 |
| `command/registry.py` | `Registry`：注册（校验冲突）、查找、补全、帮助文本 |
| `command/dispatch.py` | `dispatch()`：解析 → 查找 → 检查 → 执行 |
| `command/ui.py` | `UI` 协议：命令能对界面做什么 |
| `command/builtins.py` | 内置命令（ch10 时 12 个，最终 15 个） |
| `tui/complete.py` | `CompletionMenu` 补全菜单 |
| `tui/widgets.py` | `PromptInput._menu_key()`：把方向键等转发给菜单 |
| `tui/app.py` | 实现 `UI` 协议的方法（`notice`、`is_busy`、`send_prompt`…） |
| `cli.py` | 启动时 `build_registry()`，冲突则退出 |

---

## 3. 数据模型：`command/model.py`

```python
class Kind(str, Enum):
    LOCAL  = "local"   # 只打印；不改模式/会话/历史，不调模型
    UI     = "ui"      # 改界面：模式、会话、退出、压缩、恢复
    PROMPT = "prompt"  # 发预设消息并开始回复

@dataclass(frozen=True)
class Command:
    name; description; kind; handler       # handler: (ui, args) -> None
    aliases = ()
    arg_hint = None      # "[任务]"；None 表示不接受参数
    hidden = False       # 能执行，但不出现在 /help 和补全里
    any_time = False     # 忙碌时也允许（/exit）
    skill = False        # ch11：来自 Skill，热更新时会被替换

    @property
    def allowed_when_busy(self): return self.kind is Kind.LOCAL or self.any_time
```

**`Kind` 不只是分类标签，它直接决定了忙碌规则**：回合进行中，LOCAL 命令（`/help`、`/status`）随时可用，因为它们只读；UI 和 PROMPT 命令会和正在运行的回合冲突，必须等。`/exit` 是 UI 类但标了 `any_time`。

`arg_hint is None` 表示不接受参数 → `/compact foo` 会提示「/compact 不接受参数」。用一个字段同时表达「是否接受参数」和「帮助里怎么显示」。

### 中文对齐：`display_width()` / `pad()` / `two_columns()`

```python
sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
```

终端里一个汉字占两列。用 `len()` 对齐的话，中英混排的帮助列表会歪。`/help`、`/status`、`/skills`、`/hooks`、补全菜单都用这套工具。

---

## 4. 解析：`command/parser.py`

```python
_NAME = re.compile(r"/([A-Za-z][A-Za-z0-9_-]*)")
parts = text.strip().split(maxsplit=1)
if not _NAME.fullmatch(parts[0]): return None       # 不是命令 → 普通消息
return ParsedCommand(name.lower(), args)
```

关键在 `fullmatch` 第一个词：

| 输入 | 结果 |
| --- | --- |
| `/plan 重构登录模块` | 命令 plan，参数「重构登录模块」 |
| `/HELP` | 命令 help（统一小写） |
| `/etc/hosts 是什么` | **普通消息**（第一个词里有第二个 `/`） |
| `/home/a.py` | 普通消息 |
| `/123` | 普通消息（必须字母开头） |

docstring 专门举了 `/home/a.py 是什么` 的例子——Unix 用户经常以路径开头提问，不能被当成未知命令拦下。

---

## 5. 注册表：`command/registry.py`

```python
def register(self, cmd):
    keys = (cmd.name, *cmd.aliases)
    每个 key 必须匹配 ^[a-z][a-z0-9_-]*$     → 否则 CommandError
    每个 key 不能已被占用                    → CommandError("命令名冲突：/x 已被 /y 使用")
    同一命令的 name 和 aliases 之间不能重复
    全部检查通过后才写入                      ← 要么全成功，要么不改变状态
```

**先全部检查再写入**：如果一边检查一边写，第三个别名冲突时前两个已经写进去了，注册表处于半坏状态。

`_by_name` 同时存名字和别名（都指向同一个 `Command`），`_commands` 保存注册顺序。`lookup()` 统一小写。

`complete(prefix)`：只匹配**名字**前缀，不匹配别名和描述——补全菜单里每个命令只出现一次。

`unregister()`（ch11 加的）：Skill 热更新时要删掉旧的 Skill 命令。

---

## 6. 分发：`command/dispatch.py`

```python
def dispatch(registry, ui, text) -> bool:      # False = 不是命令
    parsed = parse(text)
    if parsed is None: return False
    cmd = registry.lookup(parsed.name)
    if cmd is None:           ui.notice("未知命令 /x，输入 /help 查看可用命令"); return True
    if args and not takes_args: ui.notice("/x 不接受参数"); return True
    if ui.is_busy() and not cmd.allowed_when_busy: ui.notice("请等待当前任务完成"); return True
    log.info("command: /%s (%s)", cmd.name, cmd.kind.value)    # 永不记录参数
    try: cmd.handler(ui, parsed.args)
    except Exception as e: ui.notice(f"/{name} 执行失败：{type(e).__name__}")
    return True
```

- 返回 `True` 表示「已处理，不要发给模型」——**未知命令也返回 True**，`/hepl` 这种拼错不会被当成问题发给模型浪费 token。
- 日志不记参数（`/plan` 的参数可能是用户的需求原文）。
- handler 抛异常 → 提示失败，**命令 bug 不崩 app**。

App 侧（`tui/app.py:524`）：

```python
if dispatch(self.commands, self, text): return      # 命令永远不到模型
if self.busy: self._give_back(text); return
self._start_turn(text, text, check_prompt=True)
```

注意顺序：**先 dispatch 再检查忙碌**。这样回合进行中输入 `/help` 能正常显示，输入普通消息才被退回输入框。

---

## 7. UI 协议：`command/ui.py`

```python
class UI(Protocol):
    def notice(self, text): ...
    def is_busy(self) -> bool: ...
    def current_mode(self) -> Mode: ...
    def set_permission_mode(self, mode, notice=None): ...
    def send_prompt(self, shown, text): ...
    def usage(self) -> tuple[int, int]: ...
    def new_session(self) -> str: ...
    ...（后续章节追加 Skill / Hook / Worktree / Team 相关方法）
```

这是**依赖倒置**：命令包定义「我需要界面提供什么」，App 去实现。好处：

- 命令包不依赖 Textual，可以纯 Python 单元测试（`tests/test_command_builtins.py` 用一个记录调用的 FakeUI）；
- 换 UI 框架只需要重新实现这个协议；
- 每个命令能做什么一目了然——它只能调用协议里的方法。

`send_prompt(shown, text)` 两个参数：界面上显示 `shown`，实际发给模型 `text`。`/do` 显示「/do」，发送 `EXECUTE_DIRECTIVE`（「计划已确认，请按上面的计划开始执行。」）。

`run_async(coro)`（ch14）：handler 是同步函数，需要异步操作（git worktree）时交给 App 的 worker 跑。

---

## 8. 内置命令：`command/builtins.py`

| 命令 | 类型 | 做什么 |
| --- | --- | --- |
| `/help` `/h` | LOCAL | `registry.help_text()` |
| `/status` | LOCAL | 模式、token、工具数、记忆条数、模型、目录 |
| `/memory` | LOCAL | 已加载的 MYCODER.md 和笔记文件 |
| `/permission` | LOCAL | 当前权限模式 |
| `/session` | LOCAL | 会话 id 和存档路径（未写入时标注） |
| `/plan [任务]` | UI | 切到 PLAN；带参数就直接发出 |
| `/do` | PROMPT | 切回 DEFAULT 并发送执行指令 |
| `/compact` | UI | 手动压缩 |
| `/resume` | UI | 打开会话选择屏 |
| `/clear` `/new` | UI | 新会话（旧的可 /resume 找回） |
| `/skills` | LOCAL | ch11 |
| `/hooks` | LOCAL | ch12 |
| `/worktree …` | UI | ch14 |
| `/team …` | UI | ch15 |
| `/exit` `/quit` | UI + any_time | 退出 |

每个 handler 都是 `(ui, args) -> None` 的小函数，几行代码。`_help` 是工厂函数，闭包捕获 registry。

### `/clear` 的实现（`tui/app.py:610 new_session`）

```python
agent.session_event(SESSION_END)                  # ch12 hook
runtime = SessionRuntime(self.cwd)                # 新 id
agent.switch_session(self._new_conversation(runtime, model), runtime)
agent.session_event(SESSION_START)
self._redraw([]); self.status.reset_usage()
```

换一个新的 `SessionRuntime` + 新的 `Conversation`（新的存档文件），Agent 对象本身复用。ch08 讲过：「`/clear` 时要清空的状态都放在 Runtime 里」——这里就是兑现。

---

## 9. 补全菜单：`tui/complete.py`

### 9.1 何时显示（`command_prefix()`）

以 `/` 开头、单行、还没输入空格 → 显示；否则隐藏。输入 `/pl` 显示 `/plan`；输入 `/plan ` 加了空格就消失（已经在输参数了）。

### 9.2 不抢焦点

docstring：「Never focused: the input box forwards ↑↓ / Enter / Tab / Esc to it while it is active.」

焦点始终在输入框。`PromptInput._menu_key()`（`widgets.py:622`）在菜单激活时拦截：

| 键 | 动作 |
| --- | --- |
| ↑ ↓ | `menu.move(±1)`，带滚动窗口（最多 8 行） |
| Tab | 把选中项补全到输入框：`/plan ` |
| Enter | 直接执行选中的命令 |
| Esc | 关闭菜单，并记住当前文本（`_dismissed`）——不改输入就不再弹出 |

Esc 与「取消回合」的冲突：`app.check_action("cancel_turn")` 里 `not self.completion.active`——菜单开着时 Esc 先给菜单（`app.py:496`，F24）。

### 9.3 同步

`app.on_text_area_changed` → `completion.sync(prompt.text)`：每次输入变化都重新计算候选。候选列表变了才重置光标，否则保持位置。

---

## 10. 启动时校验（`cli.py:66`）

```python
try:
    commands = build_registry()
except CommandError as e:
    print(f"命令注册失败：{e}", file=sys.stderr); return 1
```

在进入 TUI **之前**构建注册表。ch11 起 Skill 也会注册成命令，用户写了个叫 `help` 的 Skill 就会冲突——但 Skill 冲突是警告而不是退出（见 ch11 `sync_skill_commands`），只有内置命令之间冲突（开发者的 bug）才退出。

---

## 11. 思考题

1. 为什么 `dispatch` 要在检查 `busy` 之前调用？
2. `/etc/hosts 是什么` 为什么不会被当作命令？如果用 `text.startswith("/")` 判断会怎样？
3. `UI` 用 `Protocol` 而不是抽象基类（ABC），有什么区别？App 需要显式继承它吗？
4. 未知命令为什么返回 `True` 而不是 `False`？
5. 新增一个 `/cost` 命令显示本会话花费，需要改哪些地方？（提示：handler + `register_builtins`；如果需要新数据，`UI` 协议加方法、App 实现）
6. 为什么补全菜单不获取焦点？
