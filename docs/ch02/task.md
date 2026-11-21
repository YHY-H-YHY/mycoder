# mycoder 阶段一（修订版）：多协议 LLM 终端对话客户端 Tasks

> 输入：已批准的 spec.md + plan.md（修订版）。
> 所有命令都在项目根目录 `D:\AI_learning\05_项目\mycoder` 下执行，Python 使用 `.venv\Scripts\python.exe`（下文简写为 `python`）。
> 约定：每个任务完成后先跑「验证」，通过后再提交。自动化测试一律离线（N8）。
> 任务编号用 R 开头，与上一版的 T 编号区分。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `pyproject.toml` | 依赖改为 httpx、textual、rich、PyYAML；删除 prompt_toolkit |
| 修改 | `README.md` | 按新版功能重写 |
| 修改 | `config.example.yaml` | 新格式示例（与 EXAMPLE_CONFIG 一致） |
| 修改 | `src/mycoder/paths.py` | user_config_path、local_config_path、find_config、logs_dir |
| 修改 | `src/mycoder/config.py` | 新字段规则；missing_config_message；删除 default 和 ${VAR} |
| 新建 | `src/mycoder/prompts.py` | SYSTEM_PROMPT |
| 重写 | `src/mycoder/conversation.py` | 内存历史、TurnView、run_turn |
| 修改 | `src/mycoder/providers/base.py` | DEFAULT_BASE_URL、base_url、stream_chat 增加 system 参数 |
| 修改 | `src/mycoder/providers/openai_compat.py` | system 消息、使用 self.base_url |
| 修改 | `src/mycoder/providers/openai.py` | DEFAULT_BASE_URL |
| 修改 | `src/mycoder/providers/deepseek.py` | DEFAULT_BASE_URL |
| 新建 | `src/mycoder/tui/__init__.py` | 空 |
| 新建 | `src/mycoder/tui/banner.py` | YHY_ART、banner_text |
| 新建 | `src/mycoder/tui/widgets.py` | Banner、ReadyLine、UserMessage、AssistantMessage、TurnTimer、PromptInput、StatusBar |
| 新建 | `src/mycoder/tui/select_provider.py` | ProviderSelectScreen |
| 新建 | `src/mycoder/tui/app.py` | MyCoderApp |
| 新建 | `src/mycoder/tui/app.tcss` | 青色主题样式 |
| 重写 | `src/mycoder/cli.py` | 查找配置 → 加载 → 日志 → 运行 App |
| 删除 | `src/mycoder/app.py`、`commands.py`、`session.py`、`ui/` | 旧界面、命令系统、会话保存 |
| 修改 | `tests/conftest.py` | FakeProvider 适配新签名；FakeView 适配新 TurnView；fake 协议登记 fixture |
| 修改 | `tests/test_paths.py`、`test_config.py`、`test_openai_compat.py`、`test_providers.py`、`test_registry.py` | 适配新接口 |
| 重写 | `tests/test_conversation.py`、`tests/test_cli.py` | |
| 新建 | `tests/test_banner.py`、`tests/test_widgets.py`、`tests/test_tui.py` | 界面测试（Textual run_test + Pilot） |
| 删除 | `tests/test_session.py`、`test_commands.py`、`test_input.py`、`test_picker.py`、`test_stream_view.py`、`test_transcript.py`、`test_app.py`、`test_extensibility.py` | 对应功能已删除 |

---

## R1: 换依赖、删除旧模块

**文件：** `pyproject.toml`；删除 `src/mycoder/app.py`、`commands.py`、`session.py`、`conversation.py`、`cli.py`、`ui/`，以及文件清单中列出的待删除测试，另外删除 `tests/test_conversation.py`、`tests/test_cli.py`（R6、R16 重写）
**依赖：** 无
**步骤：**
1. `pyproject.toml` 的 dependencies 改为 `["httpx>=0.27", "textual>=1.0", "rich>=13.7", "PyYAML>=6.0"]`
2. 用 `git rm` 删除上述文件和目录
3. `src/mycoder/__main__.py` 暂时保持不变（R16 会补上 cli）
4. 重新安装：`uv pip install --python .venv\Scripts\python.exe -e ".[dev]"`，然后 `uv pip uninstall --python .venv\Scripts\python.exe prompt_toolkit`（如果它不是 textual 的依赖）
5. 记录实际安装的 textual 版本，写进本任务的提交说明

**验证：** `python -c "import textual; print(textual.__version__)"` 能输出版本号；`python -m pytest -q` 中剩余的测试（config、paths、providers、openai_compat、errors、sse、registry、redaction）全部通过

## R2: 配置文件查找顺序

**文件：** `src/mycoder/paths.py`、`tests/test_paths.py`
**依赖：** R1
**步骤：**
1. 保留 `mycoder_home()`、`logs_dir()`；删除 `config_path()`、`sessions_dir()`
2. 新增 `user_config_path() -> Path`：返回 `mycoder_home() / "config.yaml"`
3. 新增 `local_config_path(cwd: Path) -> Path`：返回 `cwd / "mycoder.yaml"`
4. 新增 `find_config(cwd: Path) -> Path | None`：本地配置存在就返回本地配置；否则用户配置存在就返回用户配置；都不存在返回 None
5. 测试（用 `home` fixture 和 tmp_path 作为 cwd）：两处都有 → 返回本地；只有用户配置 → 返回用户配置；都没有 → None

**验证：** `python -m pytest tests/test_paths.py -q` 全部通过

## R3: 新的配置字段规则

**文件：** `src/mycoder/config.py`、`tests/test_config.py`
**依赖：** R1
**步骤：**
1. `ProviderConfig` 改为 `(name, protocol, model, api_key, base_url: str | None = None, thinking: bool = False)`，保留 `masked_key()` 和带掩码的 `__repr__`
2. `AppConfig` 改为 `(providers: list[ProviderConfig])`，保留 `secrets()`，删除 `default`、`get`、`names`
3. `load_config(path, known_protocols)` 的校验顺序：YAML 能解析 → 顶层是映射 → `providers` 是非空列表 → 每项是映射 → name/protocol/model/api_key 是非空字符串（报错信息格式「供应商 <name 或 第 i 个>：缺少必填字段 api_key」）→ protocol 已登记（列出可选值）→ base_url 不写或为非空字符串（去掉末尾的 `/`）→ thinking 不写或为布尔值 → name 不重复
4. 删除 `default` 校验和 `_resolve_env`；api_key 原样保存（写成 `${X}` 也只当作普通字符串）
5. 重写测试：合法配置（含/不含 base_url）能正确解析，base_url 末尾的 `/` 被去掉，未填 base_url 时为 None；以下情况各写一个用例：YAML 错误、顶层不是映射、providers 缺失、providers 为空列表、缺少 api_key、缺少 model、protocol 非法、base_url 为空字符串、thinking 非法、name 重复

**验证：** `python -m pytest tests/test_config.py -q` 全部通过，校验用例至少 10 个

## R4: 配置缺失提示与示例配置

**文件：** `src/mycoder/config.py`、`config.example.yaml`、`tests/test_config.py`
**依赖：** R2、R3
**步骤：**
1. `EXAMPLE_CONFIG` 改为 plan.md 中的新示例（deepseek 协议一项开启 thinking，openai 协议一项）
2. 新增 `missing_config_message(cwd: Path) -> str`：内容为「未找到配置文件。已查找：\n  <local_config_path(cwd)>\n  <user_config_path()>\n请创建其中一个，示例：\n\n<EXAMPLE_CONFIG>」
3. `load_config` 遇到文件不存在时仍然抛出 ConfigError（防御性检查）
4. `config.example.yaml` 内容与 `EXAMPLE_CONFIG` 完全一致
5. 测试：missing_config_message 中包含两个路径和 `providers:`；示例文件与常量一致；示例配置本身能通过 load_config 校验

**验证：** `python -m pytest tests/test_config.py -q` 全部通过

## R5: Provider 接口调整（system 参数与默认地址）

**文件：** `src/mycoder/providers/base.py`、`openai_compat.py`、`openai.py`、`deepseek.py`、`tests/conftest.py`、`tests/test_openai_compat.py`、`tests/test_providers.py`、`tests/test_registry.py`
**依赖：** R3
**步骤：**
1. `base.py`：`Provider` 增加类属性 `DEFAULT_BASE_URL: ClassVar[str] = ""` 和属性 `base_url`（返回 `(config.base_url or DEFAULT_BASE_URL).rstrip("/")`）；抽象方法改为 `stream_chat(self, system: str, messages, *, thinking: bool)`
2. `openai_compat.py`：`_build_request(system, messages, thinking)` 中，messages 的第一条为 `{"role": "system", "content": system}`（system 为空字符串时不加），URL 使用 `self.base_url`；`stream_chat` 签名同步修改
3. `openai.py`：`DEFAULT_BASE_URL = "https://api.openai.com/v1"`；`deepseek.py`：`DEFAULT_BASE_URL = "https://api.deepseek.com"`
4. `tests/conftest.py`：`provider_cfg()` 辅助函数适配新的 ProviderConfig 字段顺序；FakeProvider 的 `stream_chat` 改为 `(system, messages, *, thinking)`，并把 system 也记录下来
5. 更新测试：
   - test_openai_compat：请求体中第一条消息是 system，内容等于传入值；其余用例改为传入 system
   - test_providers：不填 base_url 时，deepseek 请求发往 `https://api.deepseek.com/chat/completions`，openai 请求发往 `https://api.openai.com/v1/chat/completions`（AC6）；填了 base_url 时用配置的地址；两种协议的思考参数在开启和关闭时是否出现（AC7）
   - test_registry：适配 ProviderConfig 新的字段顺序

**验证：** `python -m pytest tests/test_openai_compat.py tests/test_providers.py tests/test_registry.py -q` 全部通过

## R6: 系统提示词与对话编排

**文件：** `src/mycoder/prompts.py`、`src/mycoder/conversation.py`、`tests/conftest.py`、`tests/test_conversation.py`
**依赖：** R5
**步骤：**
1. `prompts.py`：定义 `SYSTEM_PROMPT`（中文，3–5 句）：你是 mycoder，一个运行在用户终端里的 AI 编程助手；使用用户提问时所用的语言回答；需要格式化时使用 Markdown；回答简洁准确
2. `conversation.py`：
   - `TurnView(Protocol)`：`started()`、`text(delta)`、`finished(elapsed)`、`failed(error, elapsed)`
   - `Conversation(provider, *, system_prompt=SYSTEM_PROMPT, clock=time.monotonic)`，`history: list[ChatMessage] = []`
   - `run_turn` 按 plan.md 的流程实现：ThinkingDelta 丢弃；TextDelta 追加并调用 `view.text`；成功后追加 user 和 assistant 两条消息，调用 `view.finished(elapsed)`；出现 ProviderError 时记日志、调用 `view.failed(e, elapsed)`、不修改历史；不捕获 CancelledError
3. `tests/conftest.py`：FakeView 改为记录 started / text / finished / failed
4. 测试：
   - 一轮成功：history 中有 2 条，FakeProvider 收到的 system 等于 SYSTEM_PROMPT，view 调用顺序为 started → text… → finished
   - 两轮：第二次请求的 messages 包含第一轮的 user 和 assistant（AC9 离线部分）
   - 思考增量被丢弃：脚本为 Thinking×3 + Text×2，view 只收到 2 次 text，history 中的回复不含思考文本（AC8 离线部分）
   - 计时：FakeClock 在事件之间推进 5 秒，`finished` 收到 5.0
   - 失败：脚本为 Text + RateLimitError，view 收到 failed（含 elapsed），history 不变；下一轮请求中不包含失败的一轮（AC14 离线部分）
   - 取消：任务被 cancel 后抛出 CancelledError，history 不变
   - thinking 透传：provider 配置 thinking=True 时，FakeProvider 收到 thinking=True

**验证：** `python -m pytest tests/test_conversation.py -q` 全部通过

## R7: YHY 横幅

**文件：** `src/mycoder/tui/__init__.py`、`src/mycoder/tui/banner.py`、`tests/test_banner.py`
**依赖：** R1
**步骤：**
1. `YHY_ART`：6 行块状字（与下图完全一致，行尾空格去掉）：
   ```
   ██╗   ██╗██╗  ██╗██╗   ██╗
   ╚██╗ ██╔╝██║  ██║╚██╗ ██╔╝
    ╚████╔╝ ███████║ ╚████╔╝
     ╚██╔╝  ██╔══██║  ╚██╔╝
      ██║   ██║  ██║   ██║
      ╚═╝   ╚═╝  ╚═╝   ╚═╝
   ```
2. `banner_text(version: str, cwd: Path) -> rich.text.Text`：图案为 `bold cyan`；空一行；`mycoder v{version}`（`bold`）；`cwd: {cwd}`（`dim`）
3. 测试：`banner_text("0.2.0", Path("D:/x")).plain` 包含图案的第一行、`mycoder v0.2.0`、`cwd: `；图案部分的 style 包含 `cyan`；图案每行的显示宽度不超过 30 列

**验证：** `python -m pytest tests/test_banner.py -q` 全部通过

## R8: TurnTimer 计时组件

**文件：** `src/mycoder/tui/widgets.py`、`tests/test_widgets.py`
**依赖：** R1
**步骤：**
1. `TurnTimer(Static)`，构造参数 `clock: Callable[[], float] = time.monotonic`；状态：`_start`、`_got_text`、`_final: float | None`
2. 方法：`begin()` 记录开始时间，并 `set_interval(0.1, self._tick)`；`mark_text()` 设置 `_got_text = True`；`stop(elapsed: float)` 设置 `_final`、停止 interval、最后刷新一次
3. 纯函数 `format_timer(elapsed: float, got_text: bool, final: bool, frame: int) -> str`：
   - 已结束 → `(Ns)`
   - 还没收到正文 → `{SPINNER[frame % len]} Imagining… (Ns)`
   - 已收到正文 → `{SPINNER[frame % len]} (Ns)`
   - N 为 `int(elapsed)`；SPINNER 为 braille 字符 `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏`
4. `_tick` 中：`frame += 1`，然后 `self.update(format_timer(clock() - _start, ...))`
5. 测试：`format_timer` 三种状态的输出（例如 `format_timer(5.7, False, False, 0) == "⠋ Imagining… (5s)"`，`format_timer(12.2, True, True, 3) == "(12s)"`）；在一个最小的测试 App 中挂载 TurnTimer，`begin()` 后等待 0.3 秒，渲染出的文本包含 `Imagining…`

**验证：** `python -m pytest tests/test_widgets.py -q` 全部通过

## R9: AssistantMessage 与 UserMessage

**文件：** `src/mycoder/tui/widgets.py`、`tests/test_widgets.py`
**依赖：** R6、R8
**步骤：**
1. `UserMessage(Static)`：显示为 `❯ {text}`，❯ 用青色加粗，正文保持原样（多行原样显示）
2. `AssistantMessage(Vertical)`，实现 TurnView；子组件：`body = Static(id="body")`、`timer = TurnTimer()`、`error = Static(classes="error")`（初始隐藏）；构造参数可选 `on_change: Callable[[], None]`（用于通知 App 滚动）
   - `started()`：`timer.begin()`
   - `text(delta)`：`_buffer += delta`；`body.update(Text(_buffer))`；`timer.mark_text()`；调用 `on_change()`
   - `finished(elapsed)`：`body.update(Markdown(_buffer))`；`timer.stop(elapsed)`；调用 `on_change()`
   - `failed(error, elapsed)`：`timer.stop(elapsed)`；error 显示 `✗ {title}：{detail}` 加换行和 hint（hint 用 dim 样式）；显示 error；调用 `on_change()`
   - 提供只读属性 `buffer` 和 `rendered_markdown: bool`（便于测试）
   - （2026-11-22 修改，修复拖动窗口卡顿）`finished` 改为 `body.update(CachedRender(ChatMarkdown(_buffer)))`：`ChatMarkdown` 的代码块用 `FastCodeBlock`，Pygments 高亮结果按代码内容缓存（lru_cache）；`CachedRender` 按布局宽度缓存渲染好的行（最多 8 个宽度）。渲染效果与 Rich 原版 Markdown 完全一致
3. 测试（在最小测试 App 中挂载）：text×3 之后 body 的内容为 Text（纯文本），内容等于三段拼接；finished 之后 body 的内容为 CachedRender，包着一个 Markdown，`rendered_markdown` 为 True；ChatMarkdown 与 Rich 原版 Markdown 在不同宽度、有无颜色时输出完全相同（样例含 tab、超长行、无语言和未知语言代码块）；CachedRender 输出与直接渲染相同，并且同一宽度只渲染一次；failed 之后 error 可见，渲染文本包含 title 和 hint；UserMessage 的渲染文本以 `❯ ` 开头

**验证：** `python -m pytest tests/test_widgets.py -q` 全部通过

## R10: PromptInput 输入框

**文件：** `src/mycoder/tui/widgets.py`、`tests/test_widgets.py`
**依赖：** R1
**步骤：**
1. `PromptInput(TextArea)`：构造时设置 `placeholder="Send a message..."`、`show_line_numbers=False`、`soft_wrap=True`；内部消息类 `Submitted(Message)`，带属性 `text`
2. 重写 `async _on_key(event)`：
   - `event.key == "enter"`：`event.prevent_default(); event.stop()`；内容 `strip()` 后非空时 `post_message(Submitted(self.text))` 并 `self.clear()`
   - `event.key == "ctrl+j"`：`prevent_default`、`stop`，`self.insert("\n")`
   - 其他按键交给父类处理
3. 如果当前 textual 版本的 TextArea 不支持 `placeholder` 参数：改为在 PromptInput 外层放一个 Label，内容为空时显示、不为空时隐藏，并在提交说明中记录这一点（实际：8.2.8 支持，未用备用方案）
4. （2026-11-22 修改）换行键由 Alt+Enter 改为 Ctrl+J；原先为 Alt+Enter 添加的 `tui/keys.py` 补丁已删除。测试：解析 `\r` 得到 `enter`，`\n` 得到 `ctrl+j`
5. 测试（最小测试 App，用 Pilot）：输入 `hi` 后按 enter，App 收到一次 Submitted("hi")，输入框已清空；输入 `a`、ctrl+j、`b`、ctrl+j、`c` 后按 enter，收到 `"a\nb\nc"`；只输入空格就按 enter，不发送 Submitted；空输入框时 placeholder 文本存在

**验证：** `python -m pytest tests/test_widgets.py -q` 全部通过

## R11: 横幅、就绪行、状态栏与样式

**文件：** `src/mycoder/tui/widgets.py`、`src/mycoder/tui/app.tcss`、`tests/test_widgets.py`
**依赖：** R7
**步骤：**
1. `Banner(Static)`：构造参数 `version`、`cwd`，内容为 `banner_text(...)`
2. `ReadyLine(Static)`：内容固定为「就绪 · Enter 发送，Ctrl+J 换行，/exit 或 Ctrl+C 退出」，dim 样式
3. `StatusBar(Horizontal)`：两个子组件 `Static(id="status-provider")` 和 `Static(id="status-model")`；方法 `set_provider(name: str, model: str)`；初始显示 `选择供应商…` 和空字符串
4. `app.tcss`：
   ```
   Screen { layout: vertical; }
   #chat { height: 1fr; padding: 0 1; }
   Banner { color: cyan; margin-bottom: 1; }
   ReadyLine { color: $text-muted; margin-bottom: 1; }
   UserMessage { margin-top: 1; }
   AssistantMessage { height: auto; margin-bottom: 1; }
   TurnTimer { color: cyan; }
   .error { color: red; display: none; }
   .error.visible { display: block; }
   PromptInput { height: auto; max-height: 10; border: round cyan; margin: 0 1; }
   StatusBar { dock: bottom; height: 1; padding: 0 1; color: cyan; }
   #status-provider { width: 1fr; }
   #status-model { width: auto; }
   ```
   （AssistantMessage.failed 中显示 error 改为 `error.add_class("visible")`）
5. 测试：StatusBar 调用 `set_provider("deepseek", "deepseek-chat")` 后，两个子组件的文本分别为这两个值

**验证：** `python -m pytest tests/test_widgets.py -q` 全部通过

## R12: provider 选择界面

**文件：** `src/mycoder/tui/select_provider.py`、`tests/test_tui.py`
**依赖：** R3
**步骤：**
1. `ProviderSelectScreen(Screen[ProviderConfig])`，构造参数 `providers: list[ProviderConfig]`
2. compose：一个标题 Static「选择供应商（↑↓ 选择，Enter 确认，Esc 退出）」，加一个 `OptionList`，每项的文本为 `f"{p.name}  ·  {p.model}"`，option id 为 `str(index)`
3. `on_option_list_option_selected` → `self.dismiss(providers[int(option_id)])`
4. BINDINGS：`("escape", "app.quit")`
5. 测试（用一个只会 push 这个 Screen 的测试 App，callback 记录结果）：按 down、enter，返回第 2 个配置；按 escape，App 退出、没有返回结果；列表中有 2 个选项，文本包含名称和模型

**验证：** `python -m pytest tests/test_tui.py -q` 全部通过

## R13: MyCoderApp 布局与 provider 激活

**文件：** `src/mycoder/tui/app.py`、`tests/conftest.py`、`tests/test_tui.py`
**依赖：** R6、R9、R10、R11、R12
**步骤：**
1. `MyCoderApp(App[None])`：`CSS_PATH = "app.tcss"`；`BINDINGS = [Binding("ctrl+c", "quit", "退出", priority=True)]`；构造参数 `config: AppConfig`、`client_factory=httpx.AsyncClient`、`cwd: Path | None = None`（默认 `Path.cwd()`）
2. compose：`VerticalScroll(Banner(__version__, cwd), ReadyLine(), id="chat")`、`PromptInput(id="prompt")`、`StatusBar()`
3. `on_mount`：只有 1 个 provider → `self._activate(cfg)`；有多个 → `self.push_screen(ProviderSelectScreen(providers), callback=self._activate)`
4. `_activate(cfg)`：`self._client = client_factory()`；`provider = create_provider(cfg, self._client)`；`self.conversation = Conversation(provider)`；`status_bar.set_provider(cfg.name, cfg.model)`；让 prompt 获得焦点
5. `async on_unmount`：如果有 client 就 `await client.aclose()`
6. `tests/conftest.py`：新增 fixture `fake_protocol`，把 `"fake"` 协议登记为一个可以在测试中替换脚本的 FakeProvider 工厂，测试结束后注销
7. 测试（`app.run_test(size=(100, 40))`）：
   - 单个 provider：启动后没有 ProviderSelectScreen，状态栏显示 provider 名和模型，`app.conversation` 不为 None（AC1）
   - 多个 provider：启动后当前 screen 是 ProviderSelectScreen；按 down、enter 后回到主界面，状态栏显示第 2 个（AC4）
   - 布局：能查询到 Banner（文本包含 YHY 图案第一行、`mycoder v`、cwd）、ReadyLine、PromptInput（带 placeholder）、StatusBar（AC10 离线部分）

**验证：** `python -m pytest tests/test_tui.py -q` 全部通过

## R14: 提交、忙碌状态、退出与自动滚动

**文件：** `src/mycoder/tui/app.py`、`tests/test_tui.py`
**依赖：** R13
**步骤：**
1. `busy: bool = False`
2. `on_prompt_input_submitted(msg)`：
   - `busy` 或 `conversation is None` → 忽略（这时输入框已经被 PromptInput 清空，所以在忽略前把文本放回去：`prompt.text = msg.text`）
   - `msg.text.strip() == "/exit"` → `self.exit()`
   - 否则：判断 chat 是否在底部，记为 `follow`；挂载 `UserMessage(msg.text)` 和 `view = AssistantMessage(on_change=self._maybe_scroll)`；`busy = True`；`self.run_worker(self._turn(msg.text, view), exclusive=True, group="turn")`；`follow` 为真时 `chat.scroll_end(animate=False)`
3. `async _turn(text, view)`：`try: await self.conversation.run_turn(text, view) finally: self.busy = False`
4. `_maybe_scroll()`：用 `self._following` 记录状态：chat 的 `scroll_y >= max_scroll_y - 1` 时跟随；跟随时调用 `chat.scroll_end(animate=False)`（用 `call_after_refresh` 保证在布局更新之后执行）
5. 测试（FakeProvider 脚本由测试控制）：
   - 输入「你好」+ enter：出现 UserMessage 和 AssistantMessage；等待完成后，AssistantMessage 的 buffer 等于脚本正文，并且已经渲染成 Markdown；busy 为 False
   - 忙碌时不能提交：脚本中加入 HANG；提交第一条后 busy 为 True；再输入「第二条」+ enter，仍然只有 1 个 UserMessage，输入框里还是「第二条」（AC12）
   - `/exit` + enter → App 退出（AC13）
   - 空闲时按 ctrl+c → 退出；脚本为 HANG（等待中）时按 ctrl+c → 退出；脚本为 Text 后接 HANG（流式中）时按 ctrl+c → 退出（AC13 离线部分）
   - 以 `/` 开头的其他输入（如 `/help`）作为普通消息发给 provider
   - 计时：等待期间 TurnTimer 的文本包含 `Imagining…`（AC16 离线部分）

**验证：** `python -m pytest tests/test_tui.py -q` 全部通过

## R15: 界面中的错误显示与多轮上下文

**文件：** `tests/test_tui.py`（如有需要，同时修正 `src/mycoder/tui/*`）
**依赖：** R14
**步骤：**
1. 测试：脚本为 Text("半截") + AuthError → AssistantMessage 的 error 可见，包含「认证失败」；busy 为 False；修改脚本后再提交一条，成功；FakeProvider 第二次收到的 messages 中不包含失败的那一轮（AC14）
2. 测试：RateLimitError、ServerError、StreamInterruptedError 分别显示「请求被限流」「服务端错误」「回复中途断开」（AC15）
3. 测试：两轮成功的对话，第二轮请求包含第一轮的 user 和 assistant（AC9 离线部分）
4. 测试：脚本包含 ThinkingDelta("秘密思考") + Text，渲染结果中找不到「秘密思考」（AC8）
5. 测试：用 FakeProvider 产出 60 段 Text（每段带换行），流式过程中先调用 `chat.scroll_home()`，再继续产出——结束后 `chat.scroll_y` 仍然为 0（用户向上翻看时不被拉回底部，AC17 离线部分）
6. 修正测试中发现的问题

**验证：** `python -m pytest tests/test_tui.py -q` 全部通过

## R16: cli 入口

**文件：** `src/mycoder/cli.py`、`tests/test_cli.py`
**依赖：** R4、R13
**步骤：**
1. `build_parser()`：只有 `--version`
2. `run(argv=None) -> int`：
   - 解析参数
   - `import mycoder.providers`（登记内置协议）
   - `path = paths.find_config(Path.cwd())`；为 None 时向 stderr 输出 `missing_config_message(Path.cwd())`，返回 1
   - `load_config(path, available_protocols())`；出现 ConfigError 时向 stderr 输出 `配置错误（{path}）：{msg}`，返回 1
   - `setup_logging(paths.logs_dir(), config.secrets())`；记录启动日志（配置路径、provider 数量）
   - `MyCoderApp(config).run()`；返回 0
3. `main()`：`sys.exit(run())`
4. 测试（`home` fixture；`monkeypatch.chdir(tmp_path)`；monkeypatch `MyCoderApp.run`，让它记录 config 并直接返回）：没有配置 → 返回 1，stderr 中包含两个路径和示例（AC2）；YAML 错误 → 返回 1，stderr 中包含 `YAML`；缺少 api_key → 返回 1，包含 `api_key`；protocol 非法 → 返回 1；name 重复 → 返回 1；以上用例的 stderr 中都没有 `Traceback`；cwd 下有 `mycoder.yaml` 时优先使用它，否则使用 `~/.mycoder/config.yaml`（AC3）；正常配置 → 返回 0，App 收到的 config 中 providers 数量正确

**验证：** `python -m pytest tests/test_cli.py -q` 全部通过

## R17: 真实接口冒烟测试与配置迁移

**文件：** 不修改项目文件；用户配置 `C:\Users\32265\.mycoder\config.yaml`
**依赖：** R16
**步骤：**
1. 把用户配置改为新格式：deepseek 协议一项，`api_key` 改为明文（取自用户环境变量 `DEEPSEEK_API_KEY`，读取后直接写入，不在终端回显），`thinking: true`；openai 一项先不写（用户没有 OpenAI key）
2. 写一个临时脚本（放在 `.venv` 目录下，用完删除）：加载配置，创建 provider，用 `SYSTEM_PROMPT` 分别以 thinking 开启和关闭各发一次「你是谁？一句话回答」，打印首个事件耗时、思考段数、正文段数、回复内容
3. 再用 `MyCoderApp.run_test()` 加真实 provider 跑一轮，确认界面流程能用真实流走通（检查 AssistantMessage 最终渲染成 Markdown，并且没有 error）

**验证：** 开启 thinking 时思考段数 > 0、正文非空；关闭时思考段数为 0、正文非空；回复内容提到 mycoder（说明系统提示词生效）；run_test 那一轮正常完成；临时脚本已删除，`git status` 干净

## R18: README、lint、全量测试与重新安装

**文件：** `README.md`、全部源码
**依赖：** R17
**步骤：**
1. 重写 README：功能简介；安装（`uv tool install --force .`）；配置（两个查找位置、6 个字段、默认地址、示例；提醒 api_key 是明文，配置文件不要提交到 git，放在项目目录时要加进 `.gitignore`）；使用（启动、选择 provider、Enter / Ctrl+J / `/exit` / Ctrl+C）；为什么不用 Shift+Enter；开发（pytest、ruff）
2. `python -m ruff check src tests`，修复所有问题
3. `python -m pytest -q`
4. 模拟离线：把 `HTTP_PROXY`、`HTTPS_PROXY`、`ALL_PROXY` 都指向 `http://127.0.0.1:9`（不存在的端口），再跑一次 `python -m pytest -q`
5. 重新安装全局命令：`uv tool install --force .`；在任意目录执行 `mycoder --version`

**验证：** ruff 没有报错；两次 pytest 全部通过；`mycoder --version` 输出新版本号

---

## 执行顺序

```
R1 ─┬─ R2 ─────────────┐
    ├─ R3 ─┬─ R4 ←(R2)─┼──────────────────────────────┐
    │      ├─ R5 ─ R6 ─┼─ R9 ←(R8) ─┐                  │
    │      └─ R12 ─────┼────────────┤                  │
    ├─ R7 ─ R11 ───────┼────────────┤                  │
    ├─ R8 ─────────────┘            │                  │
    └─ R10 ─────────────────────────┴─ R13 ─ R14 ─ R15  │
                                         └──────────── R16 ←(R4) ─ R17 ─ R18
```

推荐的串行顺序：R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8 → R9 → R10 → R11 → R12 → R13 → R14 → R15 → R16 → R17 → R18

版本号：R18 中把 `__version__` 和 pyproject 的 version 改为 `0.2.0`。
