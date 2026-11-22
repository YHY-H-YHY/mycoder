# mycoder ch03：工具系统 Tasks

> 输入：已批准的 spec.md + plan.md。
> 所有命令都在项目根目录 `D:\AI_learning\05_项目\mycoder` 下执行，Python 使用 `.venv\Scripts\python.exe`（下文简写为 `python`）。
> 约定：每个任务完成后先跑「验证」，通过后再提交；每一步都保持 `python -m pytest -q` 全绿。自动化测试一律离线（N7），工具测试只在 `tmp_path` 中读写。
> 任务编号用 T 开头（本章内编号）。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `src/mycoder/tools/__init__.py` | `default_registry`、公开导出 |
| 新建 | `src/mycoder/tools/base.py` | `Tool`、`ToolResult`、`ToolContext` |
| 新建 | `src/mycoder/tools/limits.py` | 超时、上限常量，`SKIP_DIRS` |
| 新建 | `src/mycoder/tools/text.py` | `one_line`、`truncate_chars`、`truncation_note` 辅助函数 |
| 新建 | `src/mycoder/tools/registry.py` | `ToolRegistry`、`PreparedCall`、参数校验 |
| 新建 | `src/mycoder/tools/{read,write,edit,bash,glob,grep}.py` | 六个核心工具 |
| 修改 | `src/mycoder/providers/base.py` | `ToolCall`、`ToolSpec`、`ToolCallsEvent`；`ChatMessage` 扩展；`stream_chat` 加 `tools` |
| 新建 | `src/mycoder/providers/tool_calls.py` | `ToolCallAccumulator` |
| 修改 | `src/mycoder/providers/openai_compat.py` | 工具定义注入、消息线格式、流式工具调用解析 |
| 改写 | `src/mycoder/conversation.py` | 只保留历史容器 `Conversation` |
| 新建 | `src/mycoder/agent.py` | `TurnView`、`Reply`、`Agent`（单轮闭环） |
| 修改 | `src/mycoder/prompts.py` | `build_system_prompt` |
| 修改 | `src/mycoder/tui/widgets.py` | `AssistantMessage` 段落化；`ToolCallLine`、`SkipNotice` |
| 修改 | `src/mycoder/tui/app.tcss` | 工具行、上限提示样式 |
| 修改 | `src/mycoder/tui/app.py` | 构造注册中心与 `Agent` |
| 修改 | `pyproject.toml`、`src/mycoder/__init__.py` | 版本号 0.3.0，description 更新 |
| 修改 | `README.md` | 工具系统说明 |
| 修改 | `tests/conftest.py` | `FakeProvider` 多段脚本 + 记录 tools；`FakeView` 新回调；`FakeTool` |
| 修改 | `tests/test_providers.py`、`tests/test_registry.py`、`tests/test_tui.py` 中自定义的 `stream_chat` | 签名补 `tools=()` |
| 新建 | `tests/fixtures/sse/deepseek_tool_calls.txt`、`openai_tool_calls.txt` | 工具调用碎片流 |
| 新建 | `tests/test_tool_registry.py`、`test_tool_read.py`、`test_tool_write.py`、`test_tool_edit.py`、`test_tool_bash.py`、`test_tool_glob.py`、`test_tool_grep.py`、`test_tool_calls.py`、`test_prompts.py` | 工具与解析单测 |
| 修改 | `tests/test_openai_compat.py` | tools 注入、消息线格式、reasoning 回传 |
| 新建 / 删除 | `tests/test_agent.py` / `tests/test_conversation.py` | ch02 编排用例迁入 test_agent 并扩充 |
| 修改 | `tests/test_widgets.py`、`tests/test_tui.py`、`tests/test_e2e.py` | 工具行、上限提示、离线全流程 |

---

## T1: 协议层数据结构

**文件：** `src/mycoder/providers/base.py`，以及 `tests/conftest.py`、`tests/test_providers.py`、`tests/test_registry.py`、`tests/test_tui.py` 中自定义的 `stream_chat`
**依赖：** 无
**步骤：**
1. 新增 frozen dataclass：`ToolCall(id: str, name: str, arguments: str)`、`ToolSpec(name: str, description: str, parameters: dict[str, Any])`、`ToolCallsEvent(calls: tuple[ToolCall, ...])`。
2. `ChatMessage` 的 `role` 扩展为 `Literal["user", "assistant", "tool"]`，新增带默认值的字段 `tool_calls: tuple[ToolCall, ...] = ()`、`tool_call_id: str | None = None`、`reasoning: str | None = None`（保持位置参数 `ChatMessage("user", "hi")` 可用）。
3. `StreamEvent = ThinkingDelta | TextDelta | ToolCallsEvent`。
4. `Provider.stream_chat` 签名改为 `(self, system, messages, *, thinking: bool, tools: Sequence[ToolSpec] = ())`，docstring 说明：tools 为空表示不带工具；流结束时如有工具调用会产出一个 `ToolCallsEvent`。
5. `openai_compat.stream_chat` 签名同步加 `tools=()`（暂不使用）。
6. 测试中所有自定义的 `stream_chat`（conftest 的 `FakeProvider`、test_providers、test_registry、test_tui 的 `GatedProvider`）签名补上 `tools=()`。

**验证：** `python -m pytest -q` 全部通过（行为不变）；`python -c "from mycoder.providers.base import ChatMessage; print(ChatMessage('user','hi'))"` 输出中 `tool_calls=()`、`reasoning=None`。

## T2: 工具调用累加器

**文件：** `src/mycoder/providers/tool_calls.py`、`tests/test_tool_calls.py`
**依赖：** T1
**步骤：**
1. 实现 `ToolCallAccumulator`：内部 `_slots: dict[int, dict[str, str]]`、`_last: int | None`。
2. `feed(fragments)`：遍历每个碎片 `frag`（dict）。槽位确定：有 `index` 就用它；没有 `index` 时，`id` 非空且没见过 → 新槽（`max+1`），否则并入 `_last`。`function.arguments` 追加拼接；`id`、`function.name` 也追加拼接（spec AC7 允许它们被拆开），但片段与已收集的值完全相同时忽略（有些服务端每个 chunk 都重复完整的 id / name）。非 dict 的碎片忽略。（2026-11-22 修改：原为「只取首个非空值」，与 AC7「名称被拆成多段」冲突）
3. `has_calls()`：有槽位即为 True。
4. `result()`：按槽位编号排序，返回 `ToolCall(id or f"call_{idx}", name, arguments or "{}")` 元组。
5. 测试：
   - 单个调用，参数 JSON 被切成 5 段（切在键名中间、引号中间、转义字符前后），拼出的 arguments 能 `json.loads` 且值正确；
   - 两个调用碎片交错到达（index 0、1、0、1），结果按 index 排序，各自参数正确；
   - 名称、id 分两段到达时拼接完整；重复的完整名称、id 不会被拼两遍；
   - 空参数 → `"{}"`；
   - 缺少 index、靠 id 区分的两个调用；
   - 缺少 id → `call_0`；
   - 没有任何碎片 → `has_calls()` 为 False，`result()` 为空。

**验证：** `python -m pytest tests/test_tool_calls.py -q` 全部通过。

## T3: 请求体：工具定义与消息线格式

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/test_openai_compat.py`
**依赖：** T1
**步骤：**
1. `_build_request(system, messages, thinking, tools)`：`tools` 非空时请求体加 `"tools": [{"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}} for t in tools]`；为空时不出现 `tools` 键。
2. 新增 `_wire_message(m: ChatMessage) -> dict`：
   - user → `{"role": "user", "content": m.content}`
   - assistant → `{"role": "assistant", "content": m.content or None}`；`m.tool_calls` 非空时加 `"tool_calls": [{"id", "type": "function", "function": {"name", "arguments": c.arguments or "{}"}}]`；`m.reasoning` 非空时加 `"reasoning_content": m.reasoning`
   - tool → `{"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}`
3. `stream_chat` 把 `tools` 传给 `_build_request`。
4. 测试：
   - 带 2 个 ToolSpec 时请求体 `tools` 结构正确、顺序一致；不带时没有 `tools` 键；
   - 历史 `[user, assistant(带 2 个 tool_calls、reasoning="想"), tool, tool, user]` 转换后：assistant 含 `tool_calls` 和 `reasoning_content`，两条 tool 消息的 `tool_call_id` 一一对应；
   - assistant 正文为空且有 tool_calls 时 `content` 为 `None`；
   - 没有 reasoning 的 assistant 不带 `reasoning_content` 键；
   - 两种协议（DeepSeek、OpenAI 子类）的请求体工具部分相同（AC1）。

**验证：** `python -m pytest tests/test_openai_compat.py tests/test_providers.py -q` 全部通过。

## T4: 流式工具调用解析

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/fixtures/sse/deepseek_tool_calls.txt`、`tests/fixtures/sse/openai_tool_calls.txt`、`tests/test_tool_calls.py`
**依赖：** T2、T3
**步骤：**
1. `_iter_events` 中为每次请求创建一个 `ToolCallAccumulator`；对每个 chunk，`delta.get("tool_calls")` 是列表时交给 `acc.feed`；原有的思考、正文处理不变。
2. 收到 `[DONE]` 时：`acc.has_calls()` 为真就先 `yield ToolCallsEvent(acc.result())`，再 `return`。没有 `[DONE]` 就断开时仍抛 `StreamInterruptedError`（不产出不完整的工具调用）。
3. fixture `deepseek_tool_calls.txt`：reasoning_content 2 段 → content「我先看看。」→ 两个工具调用（`read_file` `{"path": "README.md"}`、`grep` `{"pattern": "TODO", "glob": "*.py"}`），id、name、arguments 分别拆成多段，两个调用的碎片交错 → `finish_reason: "tool_calls"` → `[DONE]`。fixture `openai_tool_calls.txt`：结构相同，没有 reasoning_content，第一个碎片带 `"content": null`。
4. 测试（AC7）：两份 fixture 分别经 DeepSeek / OpenAI provider 解析后，事件序列中正文拼接为「我先看看。」；最后一个事件是 `ToolCallsEvent`，内含 2 个调用，名称和 `json.loads(arguments)` 正确；DeepSeek 的思考事件是 `ThinkingDelta`（由上层丢弃）；工具调用出现后流被截断（没有 `[DONE]`）时抛 `StreamInterruptedError`。

**验证：** `python -m pytest tests/test_tool_calls.py tests/test_openai_compat.py -q` 全部通过。

## T5: 工具包骨架：基础类型、常量与文本辅助函数

**文件：** `src/mycoder/tools/__init__.py`、`src/mycoder/tools/base.py`、`src/mycoder/tools/limits.py`、`src/mycoder/tools/text.py`
**依赖：** T1
**步骤：**
1. `limits.py`：按 plan「tools/limits.py」一节的表格定义全部常量；`SKIP_DIRS` 为 frozenset。
2. `text.py`：
   - `one_line(s, max_len)`：把换行、制表符替换为空格、合并连续空白，超出 `max_len` 时截断并加 `…`
   - `truncate_chars(s, max_chars) -> tuple[str, bool]`
   - `truncation_note(detail: str) -> str`：返回 `"\n[已截断：{detail}]"`
3. `base.py`：
   - `ToolResult`（frozen；`content`、`is_error=False`、`summary=""`、`preview=()`；类方法 `error(message)`）
   - `ToolContext(cwd: Path)`，带 `resolve(raw)`：用 `Path(raw).expanduser()`，绝对路径原样返回，否则返回 `cwd / raw`
   - 抽象类 `Tool`：类属性 `name`、`display_name`、`description`、`parameters`、`key_param`、`timeout = DEFAULT_TOOL_TIMEOUT`；方法 `spec() -> ToolSpec`、`key_arg(args)`（取 `args.get(key_param, "")` 转成字符串后经 `one_line(…, KEY_ARG_MAX)`）、`effective_timeout(args)`（返回 `timeout`）、抽象方法 `async run(args, ctx)`
4. `__init__.py` 暂时只导出 `Tool`、`ToolResult`、`ToolContext`。

**验证：** `python -c "from mycoder.tools import Tool, ToolResult, ToolContext; print(ToolResult.error('x'))"` 输出中 `is_error=True`、`summary='x'`；`python -m ruff check src/mycoder/tools` 无告警。

## T6: 注册中心与参数校验

**文件：** `src/mycoder/tools/registry.py`、`tests/conftest.py`、`tests/test_tool_registry.py`
**依赖：** T5
**步骤：**
1. `PreparedCall`（frozen）：`call: ToolCall`、`tool: Tool | None`、`args: dict`、`display_name: str`、`key_arg: str`、`error: ToolResult | None`。
2. `ToolRegistry`：`register`（重名抛 `ValueError`）、`get`、`names`（按注册顺序）、`specs`（按注册顺序）。
3. `prepare(call)`，依次检查：
   - 工具不存在 → error「未知工具：{name}。可用工具：read_file, …」，display_name 用原名
   - 去掉首尾空白后为空 → 当作 `{}`
   - `json.loads` 失败 → error「参数不是合法 JSON：{e}」
   - 结果不是 dict → error「参数必须是 JSON 对象」
   - 缺少 `required` 字段 → error「缺少必填参数：{name}」
   - 类型不符（`string` / `integer` / `boolean`，`bool` 不算 integer）→ error「参数 {name} 应为 {type}」
   - 全部通过时 `key_arg = tool.key_arg(args)`；参数非法但工具存在时，key_arg 尽量从原始 JSON 中提取，提取不到为空字符串
4. `async execute(prepared, ctx)`：
   - 有 `error` → 直接返回
   - 否则 `await asyncio.wait_for(tool.run(args, ctx), tool.effective_timeout(args) + 5)`
   - `TimeoutError` → error「工具 {display} 执行超时（{n}s）」
   - 其他 `Exception` → error「工具 {display} 内部错误：{e}」并 `log.exception`
   - 不捕获 `CancelledError`
5. `conftest.py` 新增 `FakeTool(Tool)`：可配置 name、行为（返回固定结果 / sleep 指定秒数 / 抛异常），记录收到的 args。
6. 测试：
   - `specs()` 顺序与注册顺序一致，重名注册抛错
   - 未知工具、非法 JSON、非对象、缺必填、类型错误五种错误，文案互不相同
   - 空字符串参数可以通过（工具无必填参数时）
   - 超时：FakeTool sleep 10s、timeout 0.1s，结果为超时错误，且耗时 < 2s
   - 工具抛异常 → 内部错误结果
   - 任务被 cancel 时 `CancelledError` 向外传播

**验证：** `python -m pytest tests/test_tool_registry.py -q` 全部通过。

## T7: read_file

**文件：** `src/mycoder/tools/read.py`、`tests/test_tool_read.py`
**依赖：** T5
**步骤：**
1. `ReadFileTool`：`name="read_file"`、`display_name="Read"`、`key_param="path"`；Schema：`path`(string，必填)、`offset`(integer，起始行，从 1 开始)、`limit`(integer，行数，默认 2000)；description 说明返回带行号的内容、可分段读取。
2. `run` 中把阻塞部分放进 `asyncio.to_thread`：
   - 先检查：不存在 →「文件不存在：{path}」；是目录 →「{path} 是目录，不是文件」
   - 读字节：前 8 KB 含 `\x00` 或 `utf-8-sig` 解码失败 →「{path} 不是 UTF-8 文本文件」
   - `PermissionError` →「没有权限读取 {path}」
3. 按 `splitlines()` 分行；`offset` 默认 1，`limit` 默认且最多 `READ_MAX_LINES`；`offset` 超出总行数时报错「offset {n} 超出文件行数 {total}」；空文件返回「（空文件）」。
4. 每行格式 `f"{lineno:>6}\t{line}"`；单行超过 `READ_MAX_LINE_CHARS` 时截断并在行尾加 `…[本行已截断]`。没有读到文件末尾时追加 `truncation_note(f"文件共 {total} 行，本次显示第 {a}–{b} 行，可指定 offset={b+1} 继续读取")`。
5. `summary`：「读取 {n} 行」，被截断时加「（已截断）」。
6. 测试（AC2、AC14）：带行号输出；offset=10、limit=5 只返回第 10–14 行且行号正确；不存在、目录、二进制、offset 超界四种错误；5000 行文件只返回 2000 行并带续读提示；单行 1 万字符被截断；中文与 BOM 文件读取正常；相对路径按 ctx.cwd 解析。

**验证：** `python -m pytest tests/test_tool_read.py -q` 全部通过。

## T8: write_file

**文件：** `src/mycoder/tools/write.py`、`tests/test_tool_write.py`
**依赖：** T5
**步骤：**
1. `WriteFileTool`：`name="write_file"`、`display_name="Write"`、`key_param="path"`；Schema：`path`、`content` 都必填；description 说明会覆盖已有文件、自动创建父目录。
2. `run`（放在 to_thread 中）：路径是目录 → error；`parent.mkdir(parents=True, exist_ok=True)`；`open(path, "w", encoding="utf-8", newline="")` 写入；`OSError` → error「写入失败：{e}」。
3. 结果 content：「已写入 {path}（{lines} 行，{bytes} 字节）」；summary：「已写入 {lines} 行（{bytes} 字节）」。
4. 测试（AC3）：新建文件后逐字节比较（含中文、多行、`\r\n` 原样保留）；覆盖已有文件；写 `a/b/c/x.txt` 自动建目录；路径是目录时报错。

**验证：** `python -m pytest tests/test_tool_write.py -q` 全部通过。

## T9: edit_file

**文件：** `src/mycoder/tools/edit.py`、`tests/test_tool_edit.py`
**依赖：** T5
**步骤：**
1. `EditFileTool`：`name="edit_file"`、`display_name="Edit"`、`key_param="path"`；Schema：`path`、`old_string`、`new_string` 都必填；description 强调 old_string 必须逐字复制、在文件中唯一，并建议先 read_file。
2. `run`（放在 to_thread 中），按顺序检查：
   1. `old_string == ""` →「old_string 不能为空」
   2. `old_string == new_string` →「old_string 与 new_string 相同，无需修改」
   3. 文件不存在 →「文件不存在：{path}」
   4. 以 `newline=""`、`utf-8-sig` 读取，非文本时报错
3. 匹配：`n = text.count(old)`；`n == 0`，并且文本含 `\r\n`、`old` 不含 `\r\n` 时，把 old、new 中的 `\n` 换成 `\r\n` 后重新计数。
   - `n == 0` →「未找到 old_string，请先用 read_file 查看文件当前内容」
   - `n > 1` →「old_string 匹配到 {n} 处，不唯一；请在 old_string 中加入更多上下文使其只匹配一处」
4. `n == 1`：`replace(old, new, 1)`，以 `newline=""`、utf-8 写回（文件原本带 BOM 时保留 BOM）。summary：「已替换 1 处」。
5. 测试（AC4）：唯一匹配替换后其余字节不变；0 处、2 处（错误含「2」）、空原文、原文等于新文四种错误互不相同，且这四种情况下文件字节都没变；CRLF 文件用 `\n` 原文能替换成功，并且仍保持 CRLF；文件不存在报错。

**验证：** `python -m pytest tests/test_tool_edit.py -q` 全部通过。

## T10: bash

**文件：** `src/mycoder/tools/bash.py`、`tests/test_tool_bash.py`
**依赖：** T5
**步骤：**
1. `BashTool`：`name="bash"`、`display_name="Bash"`、`key_param="command"`；Schema：`command`(必填)、`timeout`(integer，秒，默认 120，上限 600)；description 说明 Windows 上在 PowerShell 中执行、工作目录、不支持交互输入。`effective_timeout(args)` = `min(max(args.get("timeout") or 120, 1), 600)`。
2. 启动命令：
   - `sys.platform == "win32"`：`create_subprocess_exec("powershell", "-NoProfile", "-NonInteractive", "-Command", PS_PREFIX + command)`，其中 `PS_PREFIX = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);$OutputEncoding=[Console]::OutputEncoding;"`
   - 其他系统：`create_subprocess_exec("/bin/sh", "-c", command, start_new_session=True)`
   - 都设 `stdin=DEVNULL`、`stdout=PIPE`、`stderr=PIPE`、`cwd=ctx.cwd`
   - 启动失败（`OSError`）→ error「无法启动 shell：{e}」
3. `try: out, err = await asyncio.wait_for(proc.communicate(), t)`：
   - `TimeoutError` → `_kill_tree(proc)`，返回 error「命令已超时（{t}s），已终止」
   - `CancelledError` → `_kill_tree(proc)` 后 `raise`
4. `_kill_tree`：Windows 用 `subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)`；POSIX 用 `os.killpg(os.getpgid(pid), SIGKILL)`。进程已退出时忽略错误。
5. 结果：用 `utf-8`、`errors="replace"` 解码；content 为 `f"exit_code: {code}\nstdout:\n{out}\nstderr:\n{err}"`，总长超过 `BASH_MAX_OUTPUT_CHARS` 时，按比例截断 stdout 和 stderr，并注明原长度。`is_error=False`（非零退出也一样）。summary：「退出码 {code}」；preview：stdout（为空时用 stderr）去掉空行后的前 `PREVIEW_LINES` 行，每行经 `one_line(…, 200)`。
6. 测试（AC5、AC14，按平台选择命令）：
   - echo 输出出现在 stdout、退出码 0
   - 写 stderr 的命令内容出现在 stderr
   - 退出码 3 如实返回且不是错误
   - `timeout=1` 运行 sleep 30：耗时 < 5s、结果为超时错误、进程已不存在（按 pid 检查）
   - 取消正在运行的 sleep 任务：抛 `CancelledError`，进程已不存在
   - 输出 10 万字符被截断并注明
   - 工作目录是 ctx.cwd
   - 中文输出不乱码

**验证：** `python -m pytest tests/test_tool_bash.py -q` 全部通过（在 Windows 上运行）。

## T11: glob

**文件：** `src/mycoder/tools/glob.py`、`tests/test_tool_glob.py`
**依赖：** T5
**步骤：**
1. `GlobTool`：`name="glob"`、`display_name="Glob"`、`key_param="pattern"`；Schema：`pattern`(必填，例如 `**/*.py`)、`path`(起始目录，默认工作目录)。
2. `run`（放在 to_thread 中，带取消标志）：
   - 起始目录不存在或不是目录 → error
   - （2026-11-22 修改）用 `text.walk_files`（`os.walk` + 原地剪掉 `SKIP_DIRS`）遍历，相对 root 的 `/` 分隔路径与 `text.glob_to_regex(pattern)` 匹配；每处理一项检查取消标志；结果路径相对于工作目录
   - 模式非法（`ValueError` / `NotImplementedError`）→ error「非法的 glob 模式：{e}」
3. 结果按路径排序；超过 `GLOB_MAX_RESULTS` 时只保留前 100 条，注明「共 {n} 个，只显示前 100 个，可缩小 pattern 或指定 path」。没有结果时 content 和 summary 都是「无匹配」（不是错误）。summary：「找到 {n} 个文件」。
4. 测试（AC6、AC14）：`**/*.py` 找到嵌套的全部 .py 文件；`.git`、`.venv`、`node_modules` 下的文件不出现；无匹配返回「无匹配」且不是错误；起始目录不存在报错；150 个文件时截断并注明；path 参数生效。

**验证：** `python -m pytest tests/test_tool_glob.py -q` 全部通过。

## T12: grep

**文件：** `src/mycoder/tools/grep.py`、`tests/test_tool_grep.py`
**依赖：** T5
**步骤：**
1. `GrepTool`：`name="grep"`、`display_name="Grep"`、`key_param="pattern"`；Schema：`pattern`(必填，Python 正则)、`path`(文件或目录，默认工作目录)、`glob`(文件名过滤，如 `*.py`)。
2. `run`：`re.compile` 失败 → error「正则表达式非法：{e}」；路径不存在 → error。在 to_thread 中执行（带取消标志）：
   - `path` 是文件时只搜它；是目录时用 `os.walk`，原地删除 `SKIP_DIRS` 中的目录，文件名按 `fnmatch(name, glob)` 过滤
   - 跳过二进制文件（前 8 KB 含 NUL）；超过 `GREP_MAX_FILE_BYTES` 的文件跳过并计数
   - 以 utf-8、`errors="replace"` 逐行读取，`rx.search(line)` 命中时记录 `f"{相对路径}:{行号}:{one_line(line, GREP_MAX_LINE_CHARS)}"`
   - 达到 `GREP_MAX_MATCHES` 时停止，注明「命中已达上限 100 条，可缩小 pattern、path 或 glob」
3. 没有命中时 content 和 summary 都是「无匹配」（不是错误）；有跳过的大文件时追加说明。summary：「{n} 处命中」（被截断时加「（已截断）」）。
4. 测试（AC6、AC14）：返回「文件:行号:内容」；`glob="*.py"` 只搜 py 文件；无匹配不是错误；`(` 返回正则错误；`.git` 下的命中不出现；二进制文件被跳过；超过 100 条命中时截断并注明；path 指向单个文件时只搜该文件。

**验证：** `python -m pytest tests/test_tool_grep.py -q` 全部通过。

## T13: 默认注册中心

**文件：** `src/mycoder/tools/__init__.py`、`tests/test_tool_registry.py`
**依赖：** T6–T12
**步骤：**
1. `default_registry()`：按 `ReadFileTool, WriteFileTool, EditFileTool, BashTool, GlobTool, GrepTool` 的顺序登记，返回 `ToolRegistry`。
2. `__init__.py` 导出 `default_registry`、`ToolRegistry`、`PreparedCall`、`Tool`、`ToolResult`、`ToolContext`。
3. 测试（AC1）：
   - `names()` 恰好是 6 个线上名，顺序固定
   - 每个 spec 的 `parameters` 都是 `type: object`，并且有 `properties`、`required`
   - 每个工具的 `display_name` 依次是 Read / Write / Edit / Bash / Glob / Grep
   - `get("nope")` 返回 None
   - 每个线上名都符合 `^[a-zA-Z0-9_-]{1,64}$`

**验证：** `python -m pytest tests/test_tool_registry.py -q` 全部通过；`python -m ruff check src/mycoder/tools` 无告警。

## T14: 系统提示词

**文件：** `src/mycoder/prompts.py`、`tests/test_prompts.py`
**依赖：** 无
**步骤：**
1. `SYSTEM_PROMPT` 保持不变。
2. 新增 `build_system_prompt(cwd: Path, os_name: str) -> str`：`SYSTEM_PROMPT` 后追加一段中文说明，包含以下内容：
   - 你可以使用工具：读文件、写文件、修改文件、执行命令、按模式查找文件、搜索代码内容
   - 当前工作目录：{cwd}；操作系统：{os_name}（`os_name == "Windows"` 时追加「命令在 PowerShell 中执行」）
   - 修改文件前先用 read_file 查看内容；edit_file 的 old_string 必须从文件中逐字复制，并且足够唯一
   - 每轮只能执行一次工具调用，拿到结果后直接给出答复
3. 测试：结果包含 SYSTEM_PROMPT、cwd 字符串、「PowerShell」（Windows 时）；os_name 为 Linux 时不含「PowerShell」。

**验证：** `python -m pytest tests/test_prompts.py tests/test_conversation.py -q` 全部通过。

## T15: Conversation 缩减与 Agent 骨架（无工具路径）

**文件：** `src/mycoder/conversation.py`、`src/mycoder/agent.py`、`tests/conftest.py`、`tests/test_agent.py`、删除 `tests/test_conversation.py`
**依赖：** T1、T13、T14
**步骤：**
1. `conversation.py` 改写为：`Conversation`，包含 `history: list[ChatMessage]`、`snapshot()`（返回副本）、`commit(messages)`（追加）。
2. `agent.py`：
   - 定义 plan 中的 `TurnView` Protocol（7 个方法）和 `Reply` dataclass
   - `Agent.__init__(provider, registry, ctx, *, system_prompt, conversation=None, clock=time.monotonic)`
   - `_request(messages, view)`：调用 `provider.stream_chat(system_prompt, messages, thinking=cfg.thinking, tools=registry.specs())`；TextDelta 累积正文并调用 `view.text`；ThinkingDelta 累积到 reasoning（不调用 view）；ToolCallsEvent 记录 calls；返回 `Reply`（reasoning 为空字符串时存 None）
   - `run_turn` 先只实现「无工具」路径：plan 算法第 1–3 步，加上请求 #1 失败的处理（`view.failed`、历史不变、记日志）
3. `conftest.py`：
   - `FakeView` 增加 `tool_started`、`tool_finished`、`tools_skipped` 的记录
   - `FakeProvider` 增加 `scripts: list[list]`：非空时每次请求弹出下一段脚本，否则使用 `script`；`requests` 记录 `(system, messages, thinking, tools)`
   - `FakeBackend` 同步支持 `scripts`
4. 把 `tests/test_conversation.py` 的 7 个用例改写为针对 `Agent` 的用例，放进 `tests/test_agent.py`：一轮成功、两轮携带上下文、思考被丢弃、计时、失败不写历史、取消、thinking 透传。另外新增两条：assistant 消息的 `reasoning` 保存了思考原文，下一次请求中能看到它；请求带有 6 个工具定义。然后删除 `tests/test_conversation.py`。
5. 此时 `MyCoderApp` 仍在用旧接口，T19 才改。为保持全绿，`app.py` 的 `_activate` 临时改为构造 `Agent`（registry 用 `default_registry()`，system_prompt 用 `SYSTEM_PROMPT`），`self.conversation` 改名为 `self.agent`；同步修改 test_tui 中 `app.conversation` 的引用。

**验证：** `python -m pytest -q` 全部通过。

## T16: Agent 工具路径：执行、回灌与续答

**文件：** `src/mycoder/agent.py`、`tests/test_agent.py`
**依赖：** T15
**步骤：**
1. 实现 plan 中 `run_turn` 算法的第 4–6、8 步：
   - 执行每个工具前调用 `registry.prepare`，然后依次调用 `view.tool_started(call.id, prepared.display_name, prepared.key_arg)`、`registry.execute`、`view.tool_finished(call.id, result)`
   - tool 消息的 content 为 `result.content`
   - 工具全部执行完后立即 `conversation.commit(pending)`
   - 发起续答请求
   - 每个工具执行后 `log.info("tool %s key=%s %.2fs %s", name, key_arg, elapsed, "error" if is_error else "ok")`，不记录参数全文和结果内容
2. 测试（使用 FakeTool 注册中心 + FakeProvider 的 scripts）：
   - 请求 #1 产出正文「我看看」+ 2 个工具调用，请求 #2 产出「总结」：两个工具按顺序执行；view 的调用顺序为 started → text → tool_started/finished ×2 → text → finished；history 依次是 user、assistant(带 2 个 calls)、tool、tool、assistant
   - 第二次请求的 messages 末尾是两条 tool 消息，tool_call_id 与调用的 id 对应（AC8 离线部分）
   - 未知工具名、非法 JSON：结果作为错误回灌，续答照常进行（AC13）
   - 第一次回复只有工具调用、没有正文：assistant 消息 content 为空字符串
   - 下一轮用户消息的请求中包含完整的工具交互历史

**验证：** `python -m pytest tests/test_agent.py -q` 全部通过。

## T17: Agent 单轮上限与失败路径

**文件：** `src/mycoder/agent.py`、`tests/test_agent.py`
**依赖：** T16
**步骤：**
1. 实现 plan 算法第 7 步：续答的 `Reply.calls` 非空时，不执行任何工具；labels 为 `f"{display}({key_arg})"`（用 `registry.prepare` 取得显示名和关键参数）；调用 `view.tools_skipped(labels)`；写入历史的 assistant 消息不带 tool_calls，content 为正文加上「（单轮工具调用已达上限，以下工具未执行：…）」（正文为空时只有说明）。
2. 续答请求失败：`view.failed`，第 5 步已提交的历史保留。
3. 测试：
   - （AC9）续答脚本请求 `write_file`：FakeTool / 真实 write 都没有被执行（磁盘上没有该文件）；view 收到 tools_skipped，labels 正确；history 的最后一条 assistant 没有 tool_calls，并且包含上限说明；下一轮请求的消息中没有未配对的 tool_calls
   - （AC10）第一次请求抛 AuthError → history 为空；工具执行后续答抛 ServerError → view.failed，history 为 user、assistant+calls、tool，下一轮请求可以正常发出，消息序列合法（每个 tool_call_id 都有对应的 tool 消息）
   - 取消发生在工具执行期间：抛 CancelledError

**验证：** `python -m pytest tests/test_agent.py -q` 全部通过。

## T18: 界面组件：ToolCallLine、SkipNotice、段落化的 AssistantMessage

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`、`tests/test_widgets.py`
**依赖：** T5
**步骤：**
1. `ToolCallLine(Static)`：
   - 构造参数 `call_id`、`display_name`、`key_arg`
   - `render_text(result: ToolResult | None) -> Text`：
     - 第一行为青色加粗的 `● `，加上加粗的 `{display}({key_arg})`
     - 运行中时第二行为暗色的 `  ⎿ 运行中…`
     - 完成后第二行为 `  ⎿ {summary}`（错误时红色，否则暗色）；接着输出 preview 各行，前面加 4 个空格，暗色
   - `Text` 设置 `no_wrap=True`、`overflow="ellipsis"`
   - 方法 `finish(result)`；属性 `result`、`is_running`
2. `SkipNotice(Static)`：暗色的 `⚠ 单轮工具调用已达上限，以下工具未执行：` + labels 用 `, ` 连接。
3. `AssistantMessage` 改为段落容器：
   - 实现 plan 中 `TurnView` 的 7 个方法
   - 内部维护 `_open_segment: Static | None`、`_segments_text: list[str]`、`_tool_lines: dict[str, ToolCallLine]`
   - 新组件用 `mount(widget, before=self.timer)` 挂载，计时器和错误块始终在最下方
   - 文本段关闭时，内容非空就用 `CachedRender(ChatMarkdown(...))` 渲染
   - `tool_started` 和 `text` 都会让计时器 `mark_text()`，不再显示 Imagining
   - `buffer` 为所有文本段的拼接
   - `rendered_markdown` 为 True 的条件：本轮已结束，且所有文本段都已渲染
   - 新增属性 `tool_lines -> list[ToolCallLine]`
4. `app.tcss` 增加 `ToolCallLine { height: auto; margin: 0 0 0 0; }`、`SkipNotice { height: auto; color: $text-muted; }`；AssistantMessage 中文本段沿用 `.body` 类。
5. 测试（AC12、AC13）：
   - 纯文本流程沿用 ch02 断言（buffer、rendered_markdown、计时）
   - text →（tool_started → tool_finished）×2 → text → finished 时，子组件依次为文本段、工具行、工具行、文本段、计时器；两个文本段都已渲染为 Markdown
   - 运行中的工具行包含「运行中…」，完成后包含 summary
   - 错误结果的 ⎿ 行为红色，非错误不是红色（检查 Text 的 spans 样式）
   - preview 行最多 5 行
   - key_arg 超长时第一行不换行（Text.no_wrap）
   - tools_skipped 后出现 SkipNotice，文本包含 labels

**验证：** `python -m pytest tests/test_widgets.py -q` 全部通过。

## T19: App 接线

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`
**依赖：** T17、T18
**步骤：**
1. `_activate`：`registry = default_registry()`；`ctx = ToolContext(self.cwd)`；`self.agent = Agent(provider, registry, ctx, system_prompt=build_system_prompt(self.cwd, platform.system()))`。
2. `_turn` 调用 `self.agent.run_turn(text, view)`；忙碌判断、`/exit`、跟随滚动不变；`AssistantMessage` 的 `on_change` 在新挂载工具行、SkipNotice 时也要调用（保持自动滚动）。
3. 测试（`app.run_test(size=(100, 40))`，fake 协议 + `MyCoderApp(cwd=tmp_path)`）：
   - 请求 #1 产出 `read_file` 调用（读 tmp_path 中的文件），请求 #2 产出总结：界面依次出现 UserMessage、工具行 `● Read(…)`、摘要「读取 N 行」、总结正文；busy 恢复为 False
   - 读不存在的文件 → 工具行的 ⎿ 为红色，会话可继续
   - 续答再请求工具 → 出现 SkipNotice
   - 工具执行期间（FakeTool sleep）TurnTimer 持续刷新、按 ctrl+c 能退出（AC15 离线部分）
   - 请求的 system 中包含 tmp_path
   - ch02 原有的 TUI 用例全部通过

**验证：** `python -m pytest tests/test_tui.py -q` 全部通过。

## T20: 离线全流程（checklist 场景 4）

**文件：** `tests/test_e2e.py`
**依赖：** T19
**步骤：**
1. 新增测试：用 fake 协议 + 真实 `default_registry()` + `tmp_path` 工作目录，依次走以下流程：
   1. 启动后发送一条消息，请求 #1 产出 2 个工具调用（`write_file` 写 `a/x.txt`、`read_file` 读它；参数用 T4 风格的碎片在 FakeProvider 脚本里以完整 `ToolCallsEvent` 给出）
   2. 磁盘上出现文件，两条工具行显示摘要；续答流式结束后渲染为 Markdown
   3. 发送第二条消息：请求中包含上一轮的工具调用和结果
   4. 续答请求 `bash`：被拦下，出现 SkipNotice，命令未执行
   5. 第三条消息的续答抛 ServerError，显示错误；第四条消息正常完成，请求消息序列合法
   6. 按 ctrl+c 退出
2. 保留 ch02 原有的 e2e 用例。

**验证：** `python -m pytest tests/test_e2e.py -q` 全部通过。

## T21: 真实接口冒烟测试

**文件：** 不修改项目文件
**依赖：** T19
**步骤：**
1. 在 `.venv` 目录下写一个临时脚本（用完删除）：加载 `~/.mycoder/config.yaml` 中的 deepseek provider，创建 `Agent`（工作目录为一个临时目录，里面放 README.md），用一个记录事件的 view 跑「读 README.md 并用一句话总结」，打印：工具调用、工具摘要、续答正文、两次请求的耗时；thinking 开、关各跑一次。
2. 再跑一次「先找出所有 md 文件再逐个读取」，观察是否触发单轮上限（模型不一定触发，触发了就打印 skipped labels）。
3. 第二轮追问 README 中的细节，确认带 reasoning_content 和工具历史的请求不报 400。

**验证：** 两种 thinking 设置下都完成工具调用和续答，没有 400；续答内容体现了文件内容；追问能答出细节；临时脚本已删除，`git status` 中没有多余文件。

## T22: README、版本号、lint、全量测试与重新安装

**文件：** `README.md`、`pyproject.toml`、`src/mycoder/__init__.py`
**依赖：** T20、T21
**步骤：**
1. README 新增「工具」一节：
   - 6 个工具及其界面名
   - 单轮规则：执行一次工具后续答一次
   - 没有权限确认、不限制路径的风险提示（建议在项目目录中使用，留意模型要执行的命令）
   - 超时与上限
   - Windows 上使用 PowerShell
2. 版本号改为 `0.3.0`（`__version__` 和 pyproject），pyproject 的 description 更新为「streaming chat with tools」。
3. `python -m ruff check src tests`，修复所有问题。
4. `python -m pytest -q`。
5. 模拟离线：把 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 都指向 `http://127.0.0.1:9`，再跑一次 `python -m pytest -q`。
6. 在 cmd 中运行 `uv tool install --force .`，然后在任意目录执行 `mycoder --version`。

**验证：** ruff 没有报错；两次 pytest 全部通过；`mycoder --version` 输出 `mycoder 0.3.0`。

---

## 执行顺序

```
T1 ─┬─ T2 ─┐
    ├─ T3 ─┴─ T4
    └─ T5 ─┬─ T6 ─────────────┐
           ├─ T7 ─┐           │
           ├─ T8  │           │
           ├─ T9  ├─ T13 ─────┤
           ├─ T10 │           │
           ├─ T11 │           │
           ├─ T12 ┘           │
           └─ T18 ──────────┐ │
T14 ────────────────────────┼─┴─ T15 ─ T16 ─ T17 ─┐
                            └─────────────────────┴─ T19 ─┬─ T20 ─┐
                                                          └─ T21 ─┴─ T22
```

推荐的串行顺序：T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8 → T9 → T10 → T11 → T12 → T13 → T14 → T15 → T16 → T17 → T18 → T19 → T20 → T21 → T22

提交建议：T1–T4（协议层）、T5–T13（工具包）、T14–T17（编排）、T18–T19（界面）、T20、T21–T22，每组一次提交。
