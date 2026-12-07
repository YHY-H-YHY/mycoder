# ch09 源码讲解：项目记忆与会话持久化

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交范围：`e9f9351` → `3f124e8`。

---

## 1. 本章做了什么

解决「每次启动都失忆」。三套机制，各管一种记忆：

| 机制 | 谁写 | 存哪 | 何时进入请求 | 生命周期 |
| --- | --- | --- | --- | --- |
| **项目指令** `MYCODER.md` | 人手写 | 项目根 / `.mycoder/` / `~/.mycoder/` | 启动时加载 → stable 槽位 80 | 长期 |
| **会话存档** `conversation.jsonl` | 程序自动追加 | `.mycoder/sessions/<id>/` | `/resume` 时整体载回历史 | 30 天 |
| **自动笔记** `MEMORY.md` + 笔记文件 | 模型在后台整理 | `.mycoder/memory/`、`~/.mycoder/memory/` | 索引 → stable 槽位 100 | 长期 |

```
启动：load_instructions() ──► 系统提示槽位 80
      MemoryManager.render_index() ──► 槽位 100
      SessionWriter(sessions/<id>/conversation.jsonl)
          ▲ Conversation.on_commit / on_replace 回调
每回合结束：Agent._after_turn()
      每 5 轮 或 用户说了「记住」 ──► 后台 task: memory.update(provider, 最近消息)
          ──► 模型输出 JSON 操作 ──► MemoryStore.apply() ──► 索引变了就重建 stable
/resume：list_sessions() ──► ResumeScreen ──► load_session() ──► repair() ──► switch_session()
```

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `instructions.py` | 三层 `MYCODER.md` + `@include` 展开 |
| `memory/types.py` | 笔记类型、级别、文件名规则、`UpdateAction` |
| `memory/prompts.py` | 记忆整理请求的提示词 + 回复 JSON 解析 |
| `memory/store.py` | 一个记忆目录：笔记文件 + `MEMORY.md` 索引，原子写 |
| `memory/manager.py` | 两级 store、索引渲染/截断、后台更新 |
| `session/codec.py` | `ChatMessage` ↔ JSONL 行 |
| `session/writer.py` | 追加写，每段 fsync，崩溃安全 |
| `session/loader.py` | 读回、跳过坏行、修复孤儿工具调用、长时间间隔提醒 |
| `session/listing.py` | 列出可恢复的会话（标题、模型、大小、时间） |
| `session/cleanup.py` | 删除 30 天前的会话 |
| `context/session.py` | 会话 id 改为 `YYYYMMDD-HHMMSS-xxxx` |
| `conversation.py` | `on_commit` / `on_replace` 回调、`append_unsaved` |
| `agent/loop.py` | `_after_turn` / `_remember` 记忆触发 |
| `tui/resume.py` | 会话选择屏 + 历史重绘 |
| `cli.py` | 加载指令和记忆；后台清理过期会话；退出时等记忆写完 |

---

## 3. 项目指令：`instructions.py`

### 3.1 三层来源（`instruction_sources()`，`instructions.py:31`）

优先级从高到低：

1. `<项目>/MYCODER.md`（可提交到 git，团队共享）
2. `<项目>/.mycoder/MYCODER.md`
3. `~/.mycoder/MYCODER.md`（个人全局偏好）

每层有自己的**边界**：项目层 include 不能跑出项目根，用户层不能跑出 `~/.mycoder`。

`load_instructions()` 把存在的层按优先级拼起来，前面加一行 `HEADER`：「排在前面的优先级更高，冲突时以前面的为准」——**优先级是通过提示词告诉模型的**，不是程序合并。

### 3.2 `@include`（`expand_file()`，`instructions.py:79`）

`MYCODER.md` 里写一行 `@include docs/style.md`，就把那个文件内容原地展开。递归展开时四种保护：

| 情况 | 处理 |
| --- | --- |
| 嵌套超过 5 层 | `<!-- @include 超过最大嵌套深度 5，已跳过 -->` |
| 环路（A include B include A） | `<!-- 检测到环路 -->` |
| 越界（`@include ../../etc/passwd`） | `<!-- 路径超出允许范围 -->` |
| 二进制 / 无法读取 | 对应注释 |
| 文件不存在 | 静默跳过 |

两个细节：

- **环路检测用的是 `chain`（当前 include 链），不是「已访问集合」**。docstring：同一个文件从两个分支被 include 会展开两次，只有真正的环才切断。
- 越界判断 `_inside()` 用 `os.path.commonpath` + `realpath`，Windows 不同盘符时 `commonpath` 抛 `ValueError` → 视为越界。和 ch06 沙箱一样「先解析后比较」。

失败用 **HTML 注释**占位：模型能看到「这里本来有个 include 但失败了」，Markdown 渲染时又不显示。

---

## 4. 会话存档

### 4.1 编码：`session/codec.py`

```jsonl
{"role":"user","content":"帮我加个测试","ts":1733011200,"model":"deepseek-chat"}
{"role":"assistant","content":"","tool_calls":[{"id":"c1","name":"read_file","arguments":"{…}"}],"reasoning":"…","ts":…}
{"role":"tool","tool_results":[{"tool_call_id":"c1","content":"…"}],"ts":…}
{"type":"compact","ts":…}
{"role":"user","content":"（之前的对话已被压缩…","ts":…}
```

- 连续的 tool 结果合并成**一行**（`tool_results` 数组）——一批工具的结果是一个原子单元；
- `reasoning` 也存（DeepSeek 恢复后继续工具调用需要它）；
- 文件第一行带 `model`，列表页显示用；
- 压缩时写一个 `{"type":"compact"}` 标记，后面跟完整的新历史。

`decode_line()` 对每个字段做类型检查，任何不对就返回 `None`（当作坏行）。

### 4.2 写入：`session/writer.py`

`SessionWriter` 挂在 `Conversation` 的回调上（`tui/app.py:256`）：

```python
Conversation(history, on_commit=writer.append, on_replace=writer.compacted)
```

所以**写盘的时机就是 commit 的时机**——ch04 精心设计的「只提交完整片段」直接保证了存档里只有完整片段。

可靠性设计（类 docstring）：

- **惰性创建**：第一次写入才建目录和文件；
- **一段一次 write + flush + fsync，加锁**：并发调用者的行不会交错；进程崩溃最多丢最后一段；
- **崩溃留下半行**：重新打开时检查最后一字节不是 `\n` 就先补一个换行（`writer.py:55`，提交 `3f124e8` 的修复 "writer never glues onto a crash-truncated line"），否则新行会粘在半截 JSON 后面，两行一起坏掉；
- **写失败只记日志不抛出**（F15）：存档失败不能影响当前对话。

### 4.3 读回：`session/loader.py`

`read_entries()`：逐行解析，坏行计数跳过；遇到 `compact` 标记就**清空之前的条目**——只要最后一次压缩之后的内容。

`repair()`（`loader.py:56`）——处理崩溃造成的不完整历史：

- assistant 发了 tool_calls，但后面的 tool 结果不全（工具执行到一半崩溃）→ 从这个 assistant 开始截掉；
- 开头就是孤立的 tool 结果 → 截掉；
- 截完以 user 结尾 → 补一条 assistant：「上次会话在工具调用完成前中断，未完成的调用已丢弃。」保持 user/assistant 交替。

修复过的历史在恢复时会通过 `writer.compacted()` 重写一遍（`tui/app.py:726`），让文件和内存重新一致。

`gap_messages()`：距上次活动超过 6 小时，追加一对「本会话已暂停 X 小时，部分上下文可能已过时」/「好的」。用 `append_unsaved()` 加入，**只在内存、不写盘**——下次恢复时会根据新的时间差重新生成。

### 4.4 列表与清理

- `list_sessions()`：只读每个存档的前几行拿标题（第一条 user 消息）和模型，**不维护任何额外的索引文件**（模块 docstring：Nothing is stored besides the archives）。没有 user 消息的空会话不列出。
- `clean_expired()`：根据会话 id 里编码的启动时间删除 30 天前的；**旧格式的 id 一律不碰**（`parse_session_time` 返回 None）。在 `run_app` 里用 `asyncio.to_thread` 后台运行，不拖慢启动。

会话 id 从 ch08 的「Unix 秒-随机」改成 `20261130-153012-a1b2`：人能读、按字符串排序就是按时间排序、同一秒内也不冲突。

### 4.5 `/resume` 流程（`tui/app.py:695-736`）

```python
sessions = list_sessions(sessions_root(cwd), exclude=当前会话)
push_screen(ResumeScreen(sessions), callback=_on_resume_chosen)
  → resume_session(info):
      loaded = load_session(info.directory)            # 失败：提示，当前会话不变
      runtime = SessionRuntime(cwd, info.session_id)   # 沿用原 id → 继续写同一个文件
      conversation = _new_conversation(runtime, model, loaded.messages)
      if loaded.repaired: writer.compacted(loaded.messages)
      conversation.append_unsaved(gap_messages(...))
      agent.switch_session(conversation, runtime)
      _redraw(loaded.messages)                         # 清空聊天区，用 render_history 重画
      if agent.needs_compaction(mode): 立即自动压缩     # 恢复的历史可能已超阈值
```

`ResumeScreen` 支持输入过滤；`render_history()` 把历史画成 `UserMessage` + `HistoryAssistant`（文本段 + 工具行，无计时器）。

---

## 5. 自动笔记

### 5.1 数据模型（`memory/types.py`）

四种类型 × 两个级别：

| 类型 | 通常级别 | 内容 |
| --- | --- | --- |
| `user_preference` | user | 语言、风格、习惯 |
| `correction_feedback` | user | 用户纠正过的、要求坚持/避免的 |
| `project_knowledge` | project | 技术栈、架构、约定 |
| `reference_material` | project | 文档链接、工单、接口地址 |

文件名 `<type>_<slug>.md`，`slug` 只能 `[a-z0-9_]{1,60}`。**文件名来自模型输出**，所以严格正则校验（`FILENAME_RE`）——这是防止模型（或提示注入）写出 `../../.bashrc` 的唯一防线。

### 5.2 存储（`memory/store.py`）

每个笔记文件：

```markdown
---
type: project_knowledge
title: 测试命令
created: 2026-11-28T10:00:00+08:00
updated: 2026-11-30T15:00:00+08:00
---
用 `uv run pytest -q` 运行测试……
```

`MEMORY.md` 索引每行一条：`- [project_knowledge] [测试命令](project_knowledge_test_cmd.md) — 用 uv run pytest 运行`。

`apply(actions)`：在锁内逐条执行 create/update/delete，校验失败的跳过（只记录动作类型，不记录内容）；索引有变化才写。

`_write_atomic()`：写到同目录的临时文件 → `os.replace`。**原子替换**，崩溃不会留下写了一半的笔记或索引。

update 保留原来的 `created` 时间；如果用户手工编辑把时间写成了不带引号的 YAML 时间戳，`yaml.safe_load` 会解析成 `datetime` 对象，代码专门处理了这种情况（`store.py:156`）。

### 5.3 触发（`agent/loop.py:689 _after_turn`）

```python
self.runtime.turns_completed += 1
self._memory_buffer.append(turn_msgs); 只保留最近 5 轮
if turns_completed % 5 != 0 and not has_memory_signal(user_text): return
task = asyncio.create_task(self._remember(messages))
self.memory_tasks.add(task); task.add_done_callback(self.memory_tasks.discard)
```

- 每 5 个**正常完成**的回合触发一次；
- 或者用户消息里含「记住 / 记忆 / 别忘 / remember / memo」立即触发；
- **后台 task**，不阻塞下一回合；
- `memory_tasks` 集合 + `add_done_callback(discard)`：持有 task 的强引用（否则可能被 GC），完成后自动移除。

### 5.4 更新（`memory/manager.py:update` + `memory/prompts.py`）

请求 = 现有两级索引 + 最近对话（工具结果截到 500 字符）+ 「只输出 JSON 数组」。`MEMORY_SYSTEM` 的规则值得读：只记**以后有用且无法从代码/git 得到**的信息；相似的用 update 合并；过时的 delete；不记密钥；没有就输出 `[]`。

`parse_actions()` 容忍 ```json 代码块包裹；逐项校验，不合法的丢弃；整体不是数组才抛 `MemoryParseError`。

`asyncio.Lock`：两次更新不会并发（避免两个后台任务同时改索引）。任何失败只记日志（类型，不含内容），返回 False——**记忆功能永远不能干扰主会话**（F34）。

索引变了 → `Agent._rebuild_stable()` 重建系统提示。**没变就不动 stable**（注释：Unchanged indexes leave the system prompt (and so the cached prefix) alone）——ch05 缓存意识的延续。

### 5.5 注入（`MemoryManager.render_index()`）

```
# 长期记忆
以下是你在之前的会话中自动记下的笔记索引……需要细节时用 read_file 读取对应目录下的笔记文件。
用户偏好与纠正反馈要遵守；记忆可能已过时，与当前代码或用户最新的说法冲突时以后者为准。
## 项目记忆（D:\…\.mycoder\memory）
- [project_knowledge] [测试命令](…) — …
## 用户记忆（C:\Users\…\.mycoder\memory）
…
```

只注入**索引**，不注入笔记全文——模型需要时自己 `read_file`。索引最多 25KB / 200 行，按行截断。

### 5.6 退出时

`cli.run_app()`：TUI 关闭后如果还有记忆任务在跑，打印「正在保存记忆…」并最多等 15 秒（`MEMORY_EXIT_WAIT`）。

---

## 6. 思考题

1. 为什么会话存档挂在 `Conversation.on_commit` 上，而不是在 Agent Loop 里显式调用写盘？
2. `repair()` 为什么要截掉不完整的工具调用，而不是给缺失的调用补「已取消」结果？
3. 时间间隔提醒为什么用 `append_unsaved` 不写盘？
4. 记忆文件名为什么要用正则严格校验？去掉会有什么风险？
5. 为什么只把记忆**索引**放进系统提示，而不是全部笔记内容？
6. `@include` 环路检测为什么用「当前链」而不是「全局已访问」？
