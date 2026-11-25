# ch09 项目记忆与会话持久化 Tasks

> 包名 `mycoder`（Python 3.10+），源码 `src/mycoder/`，测试 `tests/`。验证命令在 `.venv` 中执行。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `src/mycoder/context/session.py` | 新会话 id、`parse_session_time`、`turns_completed` |
| 修改 | `tests/test_context_session.py` | 新 id 格式测试 |
| 修改 | `src/mycoder/paths.py` | 指令、memory 路径 |
| 新建 | `src/mycoder/instructions.py` | 三层加载、@include |
| 新建 | `tests/test_instructions.py` | 指令加载测试 |
| 修改 | `src/mycoder/conversation.py` | 回调、初始历史、`append_unsaved` |
| 新建 | `tests/test_conversation.py` | 回调测试 |
| 修改 | `src/mycoder/prompt/builder.py` | `instructions` / `memory` 参数 |
| 修改 | `tests/test_prompt_builder.py` | 新参数测试 |
| 新建 | `src/mycoder/session/__init__.py`、`codec.py`、`writer.py`、`loader.py`、`listing.py`、`cleanup.py` | 会话存档 |
| 新建 | `tests/test_session_store.py`、`tests/test_session_listing.py` | 存档测试 |
| 新建 | `src/mycoder/memory/__init__.py`、`types.py`、`store.py`、`prompts.py`、`manager.py` | 自动笔记 |
| 新建 | `tests/test_memory.py` | 笔记测试 |
| 修改 | `src/mycoder/agent/loop.py` | 记忆触发、提示刷新、`needs_compaction`、`start_compact(trigger)` |
| 新建 | `tests/test_loop_memory.py` | Agent 记忆测试 |
| 修改 | `src/mycoder/tui/commands.py`、`widgets.py`、`app.py`、`app.tcss` | /resume、写入器、恢复 |
| 新建 | `src/mycoder/tui/resume.py` | 列表界面、历史重绘 |
| 新建 | `tests/test_tui_resume.py` | TUI 恢复测试 |
| 修改 | `tests/test_tui_commands.py`、`tests/test_mcp_integration.py` | 命令表、FakeApp 参数 |
| 修改 | `src/mycoder/cli.py` | 启动串联 |
| 修改 | `pyproject.toml`、`src/mycoder/__init__.py`、`README.md`、`.gitignore` | 0.9.0、说明 |
| 新建 | `scripts/acceptance/ch09/` | 真机端到端脚本 |

## T1: 会话 id 新格式

**文件：** `src/mycoder/context/session.py`、`tests/test_context_session.py`
**依赖：** 无
**步骤：**
1. `new_session_id(now: datetime | None = None)` 返回 `now.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)`。
2. 新增 `SESSION_ID_RE` 与 `parse_session_time(session_id) -> datetime | None`（不匹配或日期非法返回 None）。
3. `SessionRuntime` 新增 `turns_completed = 0`。
4. 改测试：格式正则、两次不同、`parse_session_time` 正反例（含旧格式 `1717000000-abc12345`）。

**验证：** `pytest tests/test_context_session.py` 通过。

## T2: 路径

**文件：** `src/mycoder/paths.py`
**依赖：** 无
**步骤：** 新增 `INSTRUCTIONS_FILE = "MYCODER.md"`、`project_memory_dir(root)`（`root/.mycoder/memory`）、`user_memory_dir()`（`mycoder_home()/memory`）。

**验证：** `python -c "from mycoder import paths; print(paths.user_memory_dir())"`。

## T3: 指令加载器

**文件：** `src/mycoder/instructions.py`、`tests/test_instructions.py`
**依赖：** T2
**步骤：**
1. `instruction_sources(root, home)` → `[(root/MYCODER.md, root), (root/.mycoder/MYCODER.md, root), (home/MYCODER.md, home)]`。
2. `expand_file(path, boundary, depth, chain)`：读字节（OSError → 不可读注释）；前 512 字节含 NUL → 二进制注释；`utf-8-sig` 解码失败 → 不可读注释；逐行匹配 `@include`，按顺序检查深度 → 环路 → 边界 → 存在性，递归展开；chain 加入当前文件真实路径（`normcase(realpath)`）。
3. `load_instructions(root, home)`：顶层文件不存在跳过；顶层二进制/不可读记日志并跳过；非空段 `"\n\n"` 拼接，前置 `HEADER`；全空返回 `""`。
4. 测试：三层顺序与 HEADER、只有项目根、全无返回空、include 替换、A→B→C、菱形引用、6 层深度注释、A↔B 环路注释、`../../outside.md` 越界、用户级越界、NUL 文件注释、缺失 include 为空、include 路径相对引用文件目录、加载耗时 < 200ms。

**验证：** `pytest tests/test_instructions.py` 通过。

## T4: Conversation 回调

**文件：** `src/mycoder/conversation.py`、`tests/test_conversation.py`
**依赖：** 无
**步骤：**
1. `__init__(history=(), *, on_commit=None, on_replace=None)`；`commit` extend 后调用 `on_commit(list(messages))`；`replace` 后调用 `on_replace(list(self.history))`；回调异常 `log.exception` 后吞掉。
2. `append_unsaved(messages)` 只 extend。
3. 测试：回调次数与参数、无回调行为不变、初始历史不触发、回调抛异常历史仍正确、`append_unsaved` 不触发。

**验证：** `pytest tests/test_conversation.py` 通过。

## T5: build_system_prompt 参数

**文件：** `src/mycoder/prompt/builder.py`、`tests/test_prompt_builder.py`
**依赖：** 无
**步骤：**
1. 签名改为 `build_system_prompt(extra=(), *, instructions="", memory="")`，传给 `optional_modules(custom=instructions, memory=memory)`。
2. 测试：两个都非空时 instructions 在 OUTPUT 之后、memory 在 instructions 之后；空串时与 `build_system_prompt()` 逐字节相同。

**验证：** `pytest tests/test_prompt_builder.py` 通过。

## T6: 存档编解码

**文件：** `src/mycoder/session/__init__.py`、`src/mycoder/session/codec.py`
**依赖：** 无
**步骤：**
1. `encode(messages, ts)`：user/assistant 一条一行（assistant 有 tool_calls 时写 `[{id,name,arguments}]`，有 reasoning 时写）；连续 tool 消息合成一行 `{"role":"tool","tool_results":[{tool_call_id,content}],"ts"}`。
2. `decode(entries)`：跳过 `type` 字段存在的行与字段残缺的行；tool 行展开为多条。
3. `__init__.py` 导出公开名。

**验证：** `python -c "from mycoder.session.codec import encode, decode"`；往返测试在 T9。

## T7: 存档写入器

**文件：** `src/mycoder/session/writer.py`
**依赖：** T6
**步骤：**
1. `SessionWriter(path, model, clock=time.time)`：懒打开（`mkdir(parents)` + `open("ab")`），打开时 `tell()==0` 则下一行带 model。
2. `append(messages)`：空则返回；`encode` → 首行补 model → 每行 `json.dumps(ensure_ascii=False, separators=(",",":"))+"\n"` 合并为一段字节 → 锁内 write/flush/fsync。
3. `compacted(messages)`：同一锁内写 compact 标记行 + 全部消息。
4. `OSError` 记日志（类型、行数）后吞掉；`close()` 幂等；上下文管理协议。

**验证：** `python -c "from mycoder.session.writer import SessionWriter"`；行为测试在 T9。

## T8: 读取与修复

**文件：** `src/mycoder/session/loader.py`
**依赖：** T6
**步骤：**
1. `read_entries(path)`：逐行 `json.loads`，失败或非 dict 计坏行；遇到 `type == "compact"` 清空已收集的行。
2. `repair(messages)`：按 plan 规则截断孤立调用/游离 tool 消息，必要时补 `INTERRUPTED_NOTE`。
3. `load_session(session_dir)`：读 → decode → repair；`last_ts` 取最后一条消息行的 ts。
4. `format_duration`、`gap_messages(last_ts, now)`（> 6 小时返回 [提醒 user, 确认 assistant]）。

**验证：** `python -c "from mycoder.session.loader import load_session"`；行为测试在 T9。

## T9: 存档测试

**文件：** `tests/test_session_store.py`
**依赖：** T6, T7, T8
**步骤：** 测试编解码往返（含 tool_calls、reasoning、多条 tool 结果合并）、首行 model 且只有首行、懒创建、追加后外部立即可读、compact 后只加载新历史、坏行跳过、末尾半行跳过、孤立调用截断 + 补说明、游离 tool 截断、8 线程并发各写 50 段行数正确且全可解析、目录不可写不抛异常且记日志、`gap_messages` 6 小时边界与「暂停」文字、单次追加耗时。

**验证：** `pytest tests/test_session_store.py` 通过。

## T10: 会话列表与清理

**文件：** `src/mycoder/session/listing.py`、`src/mycoder/session/cleanup.py`、`tests/test_session_listing.py`
**依赖：** T1, T6
**步骤：**
1. `list_sessions(dir, exclude)`：遍历子目录，`parse_session_time` 为 None 跳过、无 jsonl 跳过、排除 `exclude`；读到第一条 user 行取标题，首个有效行取 model；没有 user 行跳过；按 mtime 倒序。
2. `make_title`（空白压成一个空格，>50 截为 49 字符 + 「…」）、`relative_time`、`format_size`。
3. `clean_expired(dir, now, max_age)`：新格式且 `now - t > max_age` 的 `shutil.rmtree`；失败记日志继续；目录不存在返回 0。
4. 测试：3 有效 + 旧格式 + 当前会话 → 3 项且倒序；无 user 行跳过；标题截断；格式化函数；31 天删、1 天留、旧格式留、单个失败不影响其它；50 个会话扫描 < 500ms。

**验证：** `pytest tests/test_session_listing.py` 通过。

## T11: 笔记类型与存储

**文件：** `src/mycoder/memory/__init__.py`、`types.py`、`store.py`
**依赖：** 无
**步骤：**
1. `types.py`：`NoteType`、`Level`、`UpdateAction`、`FILENAME_RE`、`SLUG_RE`、`note_filename(type, slug)`。
2. `store.py`：`MemoryStore.load_index`、`read_note`、`apply(actions, now)`：create（校验 type/slug → 文件存在则转 update）、update（校验文件名且存在 → 保留 created）、delete（校验且存在）；文件与索引原子写；返回生效数；锁保护。

**验证：** `python -c "from mycoder.memory.store import MemoryStore"`；行为测试在 T14。

## T12: 记忆提示词与解析

**文件：** `src/mycoder/memory/prompts.py`
**依赖：** T11
**步骤：** `MEMORY_SYSTEM`、`render_turns`（工具结果截 500 字符）、`build_request(indexes, messages)`、`parse_actions`（去 ``` 代码块、截取 `[...]`、逐项校验，非法项丢弃，整体非数组抛 `MemoryParseError`）、`MEMORY_KEYWORDS`、`has_memory_signal`。

**验证：** `python -c "from mycoder.memory.prompts import parse_actions"`；行为测试在 T14。

## T13: 记忆管理器

**文件：** `src/mycoder/memory/manager.py`
**依赖：** T11, T12
**步骤：** `render_index`（引导语 + 两级标题与目录 + 截断）；`update(provider, messages)`（asyncio.Lock、无工具无思考请求、解析、按 level 分发 `to_thread(apply)`、比较前后索引、异常全部记日志返回 False；日志只记操作数与耗时）。

**验证：** `python -c "from mycoder.memory.manager import MemoryManager"`；行为测试在 T14。

## T14: 记忆测试

**文件：** `tests/test_memory.py`
**依赖：** T11, T12, T13
**步骤：** create（文件名、frontmatter 四字段、索引行）、同名 create 转 update、update（正文/updated 变、created 不变、索引行替换）、delete、非法文件名 `../x.md` 与未知 type/level 跳过、`parse_actions` 代码块/前后杂文/非 JSON、`render_index` 顺序与空、25KB 与 200 行截断、`update` 用 FakeProvider：请求无工具、含索引与对话、创建文件返回 True；返回 `[]` 返回 False；provider 抛错与非 JSON 返回 False 且日志有记录、不含正文。

**验证：** `pytest tests/test_memory.py` 通过。

## T15: Agent 记忆触发与恢复支持

**文件：** `src/mycoder/agent/loop.py`、`tests/test_loop_memory.py`
**依赖：** T1, T5, T13
**步骤：**
1. `Agent.__init__` 加 `memory=None, instructions=""`；`memory_tasks: set`；`_memory_buffer: list[list[ChatMessage]]`。
2. `_run` 维护 `turn_msgs`（每次 commit 的消息都追加）；COMPLETED 时调用 `_after_turn(user_text, turn_msgs)`：计数、缓冲（保留 5 轮）、条件满足则 `create_task(self._remember(msgs))`。
3. `_remember`：`await memory.update(provider, msgs)`，True 时重建 `self.system.stable`；异常记日志。
4. `wait_memory(timeout)`；`start_compact(mode, trigger=Trigger.MANUAL)` 透传到 `_run_compact`；`needs_compaction(mode)`。
5. 测试：第 1–4 轮不触发、第 5 轮触发且请求含前 5 轮内容、「记住」立即触发、失败/取消/工具轮未结束不计数、记忆请求挂起时下一轮照常完成、更新后下次请求系统提示含新索引、索引不变系统提示不变、memory=None 时行为与 ch08 一致、`needs_compaction` 阈值、`start_compact(AUTO)` 发出 AUTO 事件。

**验证：** `pytest tests/test_loop_memory.py tests/test_loop.py tests/test_loop_context.py` 通过。

## T16: /resume 命令与忙碌提示

**文件：** `src/mycoder/tui/commands.py`、`src/mycoder/tui/widgets.py`、`tests/test_tui_commands.py`
**依赖：** 无
**步骤：**
1. `Command` 增加 `busy_message: str | None = None`；注册 `resume`（不接受参数，busy_message「请等待当前任务完成」），处理函数调用 `app.run_resume()`。
2. `READY_TEXT` 加 `/resume 恢复`。
3. 更新命令表相关测试（帮助文本含 /resume、`/resume x` 不接受参数）。

**验证：** `pytest tests/test_tui_commands.py` 通过。

## T17: 恢复界面与历史重绘

**文件：** `src/mycoder/tui/resume.py`、`src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`
**依赖：** T10
**步骤：**
1. `widgets.HistoryAssistant(Vertical)`：构造时接收 `[("text", str) | ("tool", label, ToolResult)]`，compose 出闭合的 TextSegment（Markdown）与已完成的 ToolCallLine。
2. `resume.option_text`、`filter_sessions`、`ResumeScreen`（标题「恢复会话（输入过滤 · ↑↓ 选择 · Enter 恢复 · Esc 取消）」、Input、OptionList，行为见 plan）。
3. `render_history(messages, registry, limit=200)`：压缩摘要 user → ModeNotice「较早的对话已压缩为摘要」，压缩确认 assistant 跳过；其它 user → UserMessage；assistant（连同其后的 tool 结果）→ HistoryAssistant，工具标签用 `registry.prepare(call).label`，结果用 `ToolResult(content)`；超过 limit 时前置「（更早的 N 条消息未显示）」。
4. `app.tcss` 增加 ResumeScreen 与 HistoryAssistant 样式。

**验证：** `python -c "from mycoder.tui.resume import ResumeScreen, render_history"`；行为测试在 T19。

## T18: App 集成

**文件：** `src/mycoder/tui/app.py`
**依赖：** T4, T5, T7, T8, T10, T15, T16, T17
**步骤：**
1. 构造参数 `instructions=""`、`memory=None`、`persist_sessions=False`；保存 `self.writer`。
2. `_activate`：创建写入器与带回调的 Conversation（仅 persist_sessions）；系统提示带指令与记忆索引；Agent 传 memory、instructions。
3. 输入处理：忙碌且命令有 `busy_message` → `_notice`，否则照旧退回文字。
4. `run_resume`、`resume_session(info)`（plan 所列步骤；异常提示「恢复失败：…」并保持原会话）、`_launch` 允许 `shown_text=None`。
5. `on_unmount` 关闭写入器；`wait_background(timeout)`。

**验证：** `pytest tests/test_tui.py tests/test_tui_permission.py` 继续通过。

## T19: TUI 恢复测试

**文件：** `tests/test_tui_resume.py`
**依赖：** T18
**步骤：** 用 tmp 项目目录、`persist_sessions=True`：一轮后 jsonl 两行且首行有 model；带工具轮次 4 行顺序正确；`/resume` 打开 ResumeScreen 且不发请求；列表项数与文本四要素；输入过滤；Esc 回空闲会话 id 不变；忙碌时 `/resume` 提示且无 Screen；无历史时提示；Enter 恢复：对话区有历史 UserMessage/HistoryAssistant 与「已恢复会话」，agent 历史等于文件内容；之后再发一条 → 追加到被恢复文件、旧会话文件不变；孤立调用会话恢复后文件末尾为 compact + 修复历史；7 小时前会话末尾有「暂停」提醒且文件中没有；超阈值会话恢复时自动压缩（FakeProvider 返回摘要）且文件出现 compact 行；坏行会话消息数正确；恢复失败（文件被删）提示且会话不变。

**验证：** `pytest tests/test_tui_resume.py` 通过。

## T20: cli 串联

**文件：** `src/mycoder/cli.py`、`tests/test_cli.py`、`tests/test_mcp_integration.py`
**依赖：** T3, T10, T13, T18
**步骤：**
1. `run()`：加载指令、创建 MemoryManager、调用 `run_app(..., root=cwd, instructions=..., memory=...)`。
2. `run_app`：`root` 非空时后台清理任务；`app_factory(..., instructions=, memory=, persist_sessions=root is not None)`；结束后若 `app.agent` 有记忆任务，stderr 提示并 `wait_background(15)`；等待清理任务。
3. 测试：启动时项目 MYCODER.md 进入 App 的 instructions；31 天前目录被清理、旧格式保留；FakeApp 接受新关键字参数。

**验证：** `pytest tests/test_cli.py tests/test_mcp_integration.py` 通过。

## T21: 版本与文档

**文件：** `pyproject.toml`、`src/mycoder/__init__.py`、`README.md`、`.gitignore`
**依赖：** 无
**步骤：** 版本 0.9.0；README 增加 MYCODER.md / @include、会话存档与 /resume、自动笔记的用法说明；`.gitignore` 说明 `.mycoder/sessions/` 已忽略（memory 目录不忽略，可随项目提交）。

**验证：** `mycoder --version` 输出 0.9.0。

## T22: 全量回归与真机脚本

**文件：** `scripts/acceptance/ch09/e2e.py`（及 README）
**依赖：** T1–T21
**步骤：**
1. `pytest -q`、`ruff check src tests scripts`。
2. 编写真机脚本：在临时项目目录、真实 deepseek 配置下驱动 App（Textual pilot），覆盖指令生效、JSONL、工具记录、记忆创建与注入、退出后 /resume 恢复与追加、过期清理、日志安全检查，逐项输出 PASS/FAIL。

**验证：** 全部测试通过、ruff 无告警、真机脚本全部 PASS。

## 执行顺序

```
T1 ─┬─ T10 ───────────────┐
T2 ─┴─ T3                  │
T4 ────────────────────────┤
T5 ────────┐               │
T6 ─┬─ T7 ─┤               │
    └─ T8 ─┴─ T9           │
T11 ─ T12 ─ T13 ─ T14      │
T5,T13 ─ T15               │
T16 ─ T17(T10) ────────────┤
T4,T5,T7,T8,T10,T15,T16,T17 ─ T18 ─ T19
T3,T10,T13,T18 ─ T20 ─ T21 ─ T22
```
