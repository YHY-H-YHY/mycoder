# ch11 源码讲解：Skill 系统

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交：`265773a`（单个提交）。
> 说明：ch11 的 fork Skill 最初有自己的子对话实现，ch13 把它统一到了 `Agent.build_child()`；本文按最终代码讲。

---

## 1. 本章做了什么

Skill = **写成 Markdown 文件的操作规程（SOP）**。一个 Skill 能以三种方式被使用：

```
            ┌──────────────── 系统提示 stable 槽位 90：只放「名字 + 一句话描述」
            │                     （目录，几十个 Skill 也只占几百 token）
Catalog ────┤
 (三层扫描)  ├── 模型调用 load_skill(name) ──► 激活 ──► 完整规程放进 environment 之后
            │                                         （「已激活的 Skill」一节）
            └── 用户输入 /name [参数] ──┬─ inline：激活 + 发一句「请按 Skill 执行」
                                        └─ fork ：独立子对话执行，结果摘要回到主历史
```

这就是 spec 里说的**两阶段加载**：目录常驻（便宜），全文按需（贵的部分只在需要时付出）。

其他要点：

- **三层来源**：项目 `.mycoder/skills/` > 用户 `~/.mycoder/skills/` > 内置（commit / review / test）；
- **工具白名单**：Skill 可以声明 `tools: [...]`，激活后只能用这些工具；
- **热更新**：改了 Skill 文件不用重启；
- **目录型 Skill**：`<name>/SKILL.md` + 附带文件（清单、模板），用 `load_skill(name, file=...)` 读取。

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `skills/model.py` | `Skill`、`ExecMode`（inline/fork）、`ForkContext`、`Tier` |
| `skills/parser.py` | 解析 YAML frontmatter + Markdown 正文 |
| `skills/catalog.py` | 三层扫描、同名覆盖、热更新（指纹）、白名单校验 |
| `skills/render.py` | 生成目录文本、已激活文本、`$ARGUMENTS` 替换、fork 相关提示 |
| `skills/active.py` | `ActiveSkills`：本会话已激活的 Skill 和白名单并集 |
| `skills/tool.py` | `load_skill` 系统工具 |
| `skills/history.py` | fork 子对话带多少主历史 |
| `skills/builtin/*` | 内置 Skill：commit、review（目录型，含 checklist.md）、test |
| `command/skills.py` | Skill → 斜杠命令同步 |
| `agent/loop.py` | 激活、白名单过滤、`_system()` 拼已激活文本、`start_fork()` |
| `prompt/modules.py` | 槽位 90「可用 Skill」 |
| `tui/app.py` | `run_skill()`、`refresh_skills()` |
| `cli.py` | 加载、白名单与工具名校验（未知工具则拒绝启动） |

---

## 3. Skill 文件格式

```markdown
---
name: review
description: 在独立对话中审查本次对话涉及的代码改动，返回按严重程度排序的问题清单
tools: [read_file, grep, glob, bash]
mode: fork
context: full
model: deepseek-reasoner        # 可选：用别的模型/provider
---
你是代码审查者。只审查，不修改任何文件。
1. 先调用 `load_skill(name="review", file="checklist.md")` 取得审查清单。
...
审查范围（可能为空）：$ARGUMENTS
```

### 3.1 解析（`skills/parser.py`）

`split_frontmatter()`：去 BOM、统一换行、第一行必须是 `---`、找下一个 `---`。YAML 错误时报告**行号**（`mark.line + 2`：+1 转成 1 起始，+1 跳过开头的 `---`）。

`parse_skill()` 校验：

- 文件 ≤ 256KB、UTF-8；
- `name` 必须匹配 `^[a-z][a-z0-9_-]*$`——**和斜杠命令名规则相同**（model.py 注释：a test keeps them equal），因为 Skill 会变成 `/name`；
- `description` 必填（它是模型决定要不要用这个 Skill 的唯一依据）；
- `tools` 可以是列表或逗号分隔字符串；
- `mode` / `context` 用枚举校验，大小写不敏感。

任何错误 → `SkillParseError(中文原因)` → catalog 跳过该文件并警告，不影响其他 Skill。

### 3.2 数据模型（`skills/model.py`）

```python
class ExecMode:   INLINE（共享当前对话） / FORK（独立子对话，结果回流）
class ForkContext: NONE（不带历史） / RECENT（最近 3 轮） / FULL（全部历史）
class Tier:       PROJECT / USER / BUILTIN      # 枚举顺序 = 同名时的优先级
```

`Skill.resources()`：目录型 Skill 列出附带文件（最多 3 层、50 个，跳过隐藏文件和入口 SKILL.md）。

---

## 4. 目录：`skills/catalog.py`

### 4.1 三层扫描（`load()`）

```python
for tier, root in [(PROJECT, …), (USER, …), (BUILTIN, …)]:
    for path, is_dir in _candidates(root):     # *.md 或 <dir>/SKILL.md
        skill = parse_skill(...)               # 失败 → 警告，跳过
        同一层内重名 → 警告，保留先扫到的
        已被更高层占用 → 静默跳过（这是正常覆盖，只记 info 日志）
```

**同层重名是错误（警告），跨层重名是特性（覆盖）**。项目里放一个 `commit.md` 就能替换内置的 commit Skill。

### 4.2 热更新（F20）

```python
def _fingerprint_now(self):   # 所有候选文件的 (层, 路径, mtime_ns, size)
def changed(self): return self._fingerprint_now() != self._fingerprint
def reload(self): 重新 load，返回 CatalogDiff(added, removed, modified) 和警告
```

**用 stat 指纹判断变化，不读文件内容**——每次用户提交消息时都检查一次（`app.on_prompt_input_submitted` → `refresh_skills()`），必须便宜。输入 `/` 准备打开补全菜单时也检查一次。

变化后 App 做三件事（`tui/app.py:673`）：重新同步斜杠命令、`agent.set_skill_catalog()` 重建 stable 提示、显示「Skill 已更新：新增 x；修改 y」。

`fresh(name)`：执行某个 Skill 前**重新读这一个文件**，保证用的是最新版。读失败（用户改坏了）→ **沿用上一个好的版本** + 警告，而不是让命令失败。

### 4.3 工具白名单校验（F16）

Skill 的 `tools` 里写了不存在的工具名怎么办？

- **启动时**（`cli._check_skills`）：已知工具 = 6 个内置 + 已连接的 MCP 工具 + `load_skill` + 子 Agent 工具。有未知工具 → 打印错误、**拒绝启动**。
- **热更新时**（`reject_unknown_tools`）：不能退出程序了，改为**停用这个 Skill** 并提示。

为什么这么严格？白名单的语义是「只允许这些工具」，拼错一个工具名意味着这个 Skill 少了一个它需要的能力，运行时才发现会很困惑。

---

## 5. 系统提示中的两处位置

### 5.1 目录：stable 槽位 90（`render.catalog_section`）

```
# 可用 Skill
Skill 是预先写好的操作规程（SOP）。下面只列出名字和用途。当用户的请求与某个 Skill 匹配时，
先调用 load_skill 工具加载它……用户也可以输入 /名字 直接运行。

- commit：查看当前改动，按约定式提交规范写提交信息并提交
- review：在独立对话中审查……
- test：……
```

只有名字和描述，进入**可缓存的 stable 部分**。热更新时才变。

### 5.2 已激活：environment 之后（`Agent._system()`，`agent/loop.py:438`）

```python
block = active_section(self.runtime.active_skills.entries())
env = f"{self.system.environment}\n\n{block}"
```

```
# 已激活的 Skill
以下规程已激活，按它们完成相关任务；与一般约定冲突时以规程为准。
## Skill：review
（目录：…\skills\builtin\review；附带文件：checklist.md，用 load_skill(name="review", file="…") 读取）
你是代码审查者……
```

为什么放在 environment 后面而不是 stable 里？激活是会话中途发生的，放进 stable 会让整个缓存前缀失效。放在第二段 system 末尾，只影响它之后的部分。**每次请求都重新生成**（`_system()` 在 `_request()` 里调用），所以回合中途激活的 Skill 下一次迭代就生效。

为什么不作为工具结果返回全文？工具结果在历史里，压缩时可能被总结掉；放在 system 里**始终在场**，且同名 Skill 再次激活会原地替换（`ActiveSkills.activate`），不会在历史里堆积多个版本。

`ActiveSkills` 属于 `SessionRuntime`——`/clear` 和 `/resume` 后自动清空。

---

## 6. 三种使用方式

### 6.1 模型自主：`load_skill` 工具（`skills/tool.py`）

```python
load_skill(name="review")                       # 激活
load_skill(name="review", file="checklist.md")  # 读附带文件，不激活
```

- `read_only = True`：所有模式下放行，可以与其他只读工具并发；
- 是 **系统工具**（`SYSTEM_TOOLS`）：永远不受白名单限制——否则激活一个白名单 Skill 后就再也加载不了别的 Skill 了；
- 读附带文件时做路径检查：`resolve()` 后必须在 Skill 目录内（`root not in target.parents` → 拒绝），≤100KB，UTF-8；
- 在 `Agent.__init__` 里注册（`loop.py:189`），回调 `self.activate_skill`。

### 6.2 用户 `/name`，inline 模式（`tui/app.py:625 run_skill`）

```python
skill, warning = catalog.fresh(name)
agent.activate_skill(skill, args)                         # $ARGUMENTS 替换后放进 ActiveSkills
self._start_turn(INLINE_TRIGGER.format(name=name), shown=f"/{name} {args}")
#                「请按已激活的 Skill「commit」执行。」     界面上显示用户输入的命令
```

`render_body()`：`$ARGUMENTS` 替换为参数、`$SKILL_DIR` 替换为目录；正文没有 `$ARGUMENTS` 但用户给了参数 → 追加「## 用户输入」小节。

### 6.3 用户 `/name`，fork 模式（`Agent.start_fork` / `_run_fork`，`agent/loop.py:454`）

```python
names = apply_agent_tool_filter(registry.names(), allowed=skill.tools)   # ch13 统一的工具过滤
child = self.build_child(registry=child_registry(...), system=self.system,
                         history=fork_history(self.history, skill.context),   # none/recent/full
                         provider=provider, label=f"skill:{name}", kind="fork")
await child._run(render_body(skill, args) + FORK_SUFFIX, mode, forward, fire_stop=False)
final = 子对话最后一条 assistant 回复（成功时）或 FORK_FAILED
self.conversation.commit([
    ChatMessage("user", "（已在独立对话中执行 Skill「review」：参数）"),
    ChatMessage("assistant", final)])                                     # 主历史只增加两条
```

- 子对话的事件 `forward` 到同一个 UI（用户能看到工具行），但**子对话的历史不进入主历史**；
- `FORK_SUFFIX` 要求子对话最后写「简洁的结果摘要」，「它会被原样带回主对话。不要向用户提问」；
- 主历史**只在最后改变一次**（注释 N3）：取消或失败时主历史不留半截内容；
- `model` 字段：`_provider_for_model()`（`app.py:649`）——先按 provider 名查，找不到就当作当前 provider 的另一个模型名。

review 用 fork + `context: full` 的理由：审查需要看到完整对话里改了什么，但审查过程（大量 read_file、grep）不应该污染主对话的上下文。

---

## 7. 工具白名单（F15）

```python
# ActiveSkills.allowed_tools()
if 没有激活 或 任一激活的 Skill 没有声明 tools: return None      # 不限制
return 所有激活 Skill 的 tools 的并集
```

在两处生效（和 Plan Mode 的「两层防御」一样）：

1. `Agent._tools()`：只向模型提供白名单内的工具 + `SYSTEM_TOOLS`；
2. `Agent._prepare()`（`loop.py:859`）：白名单外的调用变成 `SKILL_BLOCKED` 错误，并告诉模型可用的工具列表。

**并集**而不是交集：激活 commit（bash, read…）后又激活 review，两者需要的工具都应该可用。任一 Skill 不限制 → 整体不限制。

---

## 8. Skill 作为斜杠命令（`command/skills.py`）

```python
def sync_skill_commands(registry, skills):
    删除所有 skill=True 的旧命令
    for skill in skills:
        if 与内置命令同名: 警告「未注册斜杠命令（模型仍可通过 load_skill 加载）」; continue
        registry.register(Command(skill.name, description + " [skill]", Kind.PROMPT,
                                  _runner(skill.name), arg_hint="[参数]", skill=True))
```

- **全删再全加**：热更新时最简单正确的做法；
- 与内置命令冲突**不退出**（对比 ch10：内置命令之间冲突会退出），因为这是用户内容，降级为只能由模型加载；
- `Kind.PROMPT`：忙碌时不能执行；
- 补全菜单里显示 `[skill]` 标签。

ch10 的 `/review` 内置命令在本章被删除，变成了内置 Skill——**用户可以用同名项目 Skill 覆盖它**。

---

## 9. 思考题

1. 为什么系统提示里只放 Skill 的名字和描述，而不放全文？
2. 已激活 Skill 的全文为什么放在 environment 之后，而不是 stable 里，也不是作为工具结果？
3. 两个激活的 Skill 一个有白名单、一个没有，最终可用工具是什么？为什么这样设计？
4. `load_skill` 为什么必须是只读的、且不受白名单约束？
5. fork 模式下子对话失败，主历史里会留下什么？
6. 热更新为什么用文件 mtime + size 指纹而不是内容哈希？
