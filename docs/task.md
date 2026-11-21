# mycoder 阶段一：流式多轮对话 Tasks

> 输入：已批准的 spec.md + plan.md。
> 所有命令都在项目根目录 `D:\AI_learning\05_项目\mycoder` 下执行（PowerShell）。
> 约定：每个任务完成后先跑它的「验证」，通过后再提交（`git commit`）。
> 自动化测试一律离线，不需要网络和真实 api_key（N8）。

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 新建 | `pyproject.toml` | 元数据、依赖、`mycoder` 命令入口、pytest/ruff 配置 |
| 新建 | `README.md` | 安装、配置、使用、Windows Terminal 的 Alt+Enter 设置 |
| 新建 | `config.example.yaml` | 示例配置 |
| 新建 | `.gitignore` | 忽略 `.venv/`、`__pycache__/`、`*.egg-info/`、`.pytest_cache/` |
| 新建 | `src/mycoder/__init__.py` | `__version__` |
| 新建 | `src/mycoder/__main__.py` | `python -m mycoder` |
| 新建 | `src/mycoder/paths.py` | `~/.mycoder` 下的各个路径 |
| 新建 | `src/mycoder/config.py` | ProviderConfig、AppConfig、load_config、mask_key、ConfigError、EXAMPLE_CONFIG |
| 新建 | `src/mycoder/logging_setup.py` | setup_logging、RedactingFilter |
| 新建 | `src/mycoder/providers/__init__.py` | 登记内置协议 |
| 新建 | `src/mycoder/providers/base.py` | Provider、ChatMessage、ThinkingDelta、TextDelta、StreamEvent |
| 新建 | `src/mycoder/providers/errors.py` | ProviderError 及子类、redact、map_http_error |
| 新建 | `src/mycoder/providers/sse.py` | SSEEvent、iter_sse |
| 新建 | `src/mycoder/providers/registry.py` | register_protocol、available_protocols、create_provider |
| 新建 | `src/mycoder/providers/openai_compat.py` | OpenAICompatProvider |
| 新建 | `src/mycoder/providers/openai.py` | OpenAIProvider |
| 新建 | `src/mycoder/providers/deepseek.py` | DeepSeekProvider |
| 新建 | `src/mycoder/session.py` | SessionMessage、Session、SessionInfo、SessionStore |
| 新建 | `src/mycoder/conversation.py` | TurnView、Conversation |
| 新建 | `src/mycoder/commands.py` | Outcome、CommandContext、Command、CommandRegistry、build_default_registry |
| 新建 | `src/mycoder/ui/__init__.py` | 空 |
| 新建 | `src/mycoder/ui/stream_view.py` | StreamView |
| 新建 | `src/mycoder/ui/transcript.py` | print_welcome、print_history |
| 新建 | `src/mycoder/ui/input.py` | InputReader、NEWLINE_KEYS |
| 新建 | `src/mycoder/ui/picker.py` | pick_session |
| 新建 | `src/mycoder/app.py` | App |
| 新建 | `src/mycoder/cli.py` | main |
| 新建 | `tests/conftest.py` | 公共夹具：临时 home、MockTransport 辅助函数、FakeView、FakeClock、FakeProvider |
| 新建 | `tests/fixtures/sse/*.txt` | 预先录制的 SSE 响应 |
| 新建 | `tests/test_*.py` | 各模块的单元测试和离线端到端测试 |

---

## T1: 项目骨架与依赖

**文件：** `pyproject.toml`、`.gitignore`、`src/mycoder/__init__.py`、`src/mycoder/__main__.py`、`tests/__init__.py`（空）
**依赖：** 无
**步骤：**
1. 在项目根目录执行 `git init`（如果还没有初始化）
2. 新建 `pyproject.toml`：
   - `[build-system]` 使用 hatchling
   - `[project]`：`name = "mycoder"`，`requires-python = ">=3.10"`，`dependencies = ["httpx>=0.27", "prompt_toolkit>=3.0.43", "rich>=13.7", "PyYAML>=6.0"]`
   - `[project.optional-dependencies] dev = ["pytest>=8", "pytest-asyncio>=0.23", "ruff>=0.5"]`
   - `[project.scripts] mycoder = "mycoder.cli:main"`
   - `[tool.hatch.build.targets.wheel] packages = ["src/mycoder"]`
   - `[tool.pytest.ini_options] asyncio_mode = "auto"`，`testpaths = ["tests"]`
   - `[tool.ruff] line-length = 100`，`target-version = "py310"`
3. 新建 `.gitignore`，内容见文件清单
4. `src/mycoder/__init__.py` 写入 `__version__ = "0.1.0"`
5. `src/mycoder/__main__.py` 写入 `from mycoder.cli import main` 和 `main()`（cli 在 T29 实现，这里先放着）
6. 创建虚拟环境并安装：`python -m venv .venv`，`.\.venv\Scripts\Activate.ps1`，`pip install -e ".[dev]"`

**验证：** `python -c "import mycoder; print(mycoder.__version__)"` 输出 `0.1.0`；`pip list` 中有 httpx、prompt_toolkit、rich、PyYAML，没有 openai、anthropic、litellm 之类的包

## T2: paths 模块与测试夹具

**文件：** `src/mycoder/paths.py`、`tests/conftest.py`、`tests/test_paths.py`
**依赖：** T1
**步骤：**
1. `paths.py` 实现：
   - `mycoder_home() -> Path`：返回 `Path.home() / ".mycoder"`
   - `config_path()`：`mycoder_home() / "config.yaml"`
   - `sessions_dir()`：`mycoder_home() / "sessions"`
   - `logs_dir()`：`mycoder_home() / "logs"`
   - 后三个函数内部都调用 `mycoder_home()`，这样测试时只需替换一个函数
2. `conftest.py` 中加 fixture `home(tmp_path, monkeypatch)`：`monkeypatch.setattr("mycoder.paths.mycoder_home", lambda: tmp_path / ".mycoder")`，返回该路径
3. `test_paths.py`：使用 `home` fixture 时，`config_path()` 等函数都位于 tmp_path 下

**验证：** `pytest tests/test_paths.py -q` 全部通过

## T3: 配置数据结构与密钥掩码

**文件：** `src/mycoder/config.py`、`tests/test_config.py`
**依赖：** T1
**步骤：**
1. 定义 `ConfigError(Exception)`
2. 定义 frozen dataclass `ProviderConfig(name, protocol, model, base_url, api_key, thinking=False)`，加方法 `masked_key()`；重写 `__repr__`，让 api_key 显示为掩码，防止打印对象时泄露密钥
3. 定义 frozen dataclass `AppConfig(default: str, providers: dict[str, ProviderConfig])`，方法：`get(name)`、`names()`（按插入顺序）、`secrets()`（返回所有 api_key）
4. 实现 `mask_key(key)`：`len(key) >= 8` 时返回 `key[:3] + "****" + key[-4:]`，否则返回 `"****"`
5. 测试：`mask_key("sk-1234567890abcd") == "sk-****abcd"`；`mask_key("short") == "****"`；`repr(ProviderConfig(...))` 中不包含 api_key 明文

**验证：** `pytest tests/test_config.py -q` 全部通过

## T4: load_config 解析与校验

**文件：** `src/mycoder/config.py`、`tests/test_config.py`
**依赖：** T3
**步骤：**
1. 实现 `load_config(path: Path, known_protocols: Collection[str]) -> AppConfig`，按以下顺序校验，任何一步失败都抛出 `ConfigError`，message 用中文指明问题：
   1. 文件不存在 → 「配置文件不存在：<path>」（T5 会在这里追加示例配置）
   2. `yaml.safe_load` 抛出 `yaml.YAMLError` → 「配置文件 YAML 格式错误：<原因>」（带行号）
   3. 顶层不是映射，或 `providers` 不是非空列表 → 指明问题
   4. 每个条目（用「第 i 个供应商」或它的 name 指代）：name/protocol/model/base_url/api_key 缺失或不是非空字符串 → 「供应商 <name>：缺少必填字段 model」
   5. protocol 不在 known_protocols 中 → 「供应商 <name>：protocol 'xxx' 不支持，可选值：deepseek, openai」
   6. thinking 存在但不是 bool → 指明问题
   7. name 重复 → 「供应商名称重复：<name>」
   8. `default` 缺失或不在 names 中 → 「default 指向的供应商 'x' 不存在，可用：...」
2. base_url 去掉末尾的 `/`
3. 测试（在 tmp_path 下写 YAML 文件）：合法配置能正常解析；上面 1–8 每种情况各写一个用例，用 `pytest.raises(ConfigError, match=...)` 断言错误信息包含关键字

**验证：** `pytest tests/test_config.py -q` 全部通过，校验用例至少 9 个

## T5: 环境变量展开与示例配置

**文件：** `src/mycoder/config.py`、`config.example.yaml`、`tests/test_config.py`
**依赖：** T4
**步骤：**
1. 在 load_config 最后一步：若 api_key 完全匹配正则 `^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$`，用 `os.environ` 中的值替换；变量未设置或为空 → 「供应商 <name>：api_key 引用的环境变量 DEEPSEEK_API_KEY 未设置」
2. 定义常量 `EXAMPLE_CONFIG`，内容为 plan.md 中的示例配置；在「配置文件不存在」的错误信息末尾追加「请创建该文件，示例：\n<EXAMPLE_CONFIG>」
3. 新建 `config.example.yaml`，内容与 `EXAMPLE_CONFIG` 完全相同
4. 测试：用 `monkeypatch.setenv` 设置变量后能展开；`monkeypatch.delenv` 删除变量后报错，信息包含变量名；配置文件不存在时的错误信息包含 `providers:`；测试中读取 `config.example.yaml`，断言与 `EXAMPLE_CONFIG` 一致

**验证：** `pytest tests/test_config.py -q` 全部通过

## T6: 日志与脱敏

**文件：** `src/mycoder/logging_setup.py`、`tests/test_redaction.py`
**依赖：** T3
**步骤：**
1. 实现 `RedactingFilter(logging.Filter)`：构造参数 `secrets: list[str]`（忽略空字符串）；`filter(record)` 中先 `record.getMessage()`，把每个 secret 替换为 `mask_key(secret)`，结果写回 `record.msg`，并把 `record.args` 置为 `None`，返回 True
2. 实现 `setup_logging(log_dir, secrets)`：创建目录；给 logger `mycoder` 配置一个 `FileHandler(log_dir / "mycoder.log", encoding="utf-8")`，级别 INFO，格式 `%(asctime)s %(levelname)s %(name)s %(message)s`，挂上 RedactingFilter；设置 `propagate = False`，避免输出到终端
3. 测试：setup 后执行 `logging.getLogger("mycoder.x").info("key=%s", "sk-1234567890abcd")`，读取日志文件，包含 `sk-****abcd`，不包含明文

**验证：** `pytest tests/test_redaction.py -q` 全部通过

## T7: Provider 基础类型

**文件：** `src/mycoder/providers/__init__.py`（先留空）、`src/mycoder/providers/base.py`、`tests/test_providers.py`
**依赖：** T3
**步骤：**
1. `base.py` 定义 frozen dataclass `ChatMessage(role, content)`、`ThinkingDelta(text)`、`TextDelta(text)`，以及 `StreamEvent = ThinkingDelta | TextDelta`
2. 定义抽象类 `Provider(ABC)`：`__init__(self, config: ProviderConfig, client: httpx.AsyncClient)` 保存为 `self._config`、`self._client`；`config` 属性；抽象方法 `stream_chat(self, messages, *, thinking) -> AsyncIterator[StreamEvent]`
3. 测试：直接实例化 `Provider` 抛出 `TypeError`；写一个产出两个 TextDelta 的子类，`async for` 能收到这两个事件

**验证：** `pytest tests/test_providers.py -q` 全部通过

## T8: 错误分类

**文件：** `src/mycoder/providers/errors.py`、`tests/test_errors.py`
**依赖：** T3
**步骤：**
1. 实现 `redact(text: str, secrets: Iterable[str]) -> str`：把每个非空 secret 替换为 `mask_key(secret)`
2. 定义 `ProviderError(Exception)`：类属性 `title`、`hint`；`__init__(self, detail, status=None)`；`__str__` 返回 `f"{title}：{detail}"`
3. 定义子类及其 title/hint：
   - `AuthError`：认证失败 / 请检查 api_key 是否正确、是否过期
   - `NotFoundError`：模型或地址不存在 / 请检查 model 和 base_url
   - `RateLimitError`：请求被限流 / 稍等片刻后重试
   - `ServerError`：服务端错误 / 服务暂时不可用，稍后重试
   - `BadRequestError`：请求被拒绝 / 查看上面的服务端信息（例如上下文过长时可使用 /clear）
   - `NetworkError`：网络不可达 / 请检查网络连接和 base_url
   - `StreamInterruptedError`：回复中途断开 / 可以重新发送
4. 实现 `map_http_error(status: int, body: str, secrets) -> ProviderError`：
   - 先尝试从 body 中解析 `error.message`；解析不了就取 body 的前 500 个字符；结果经过 `redact`
   - 401/403 → AuthError；404 → NotFoundError；400 且消息中（不区分大小写）包含 `model` → NotFoundError；429 → RateLimitError；≥500 → ServerError；其他 → BadRequestError
5. 测试：每个状态码映射到正确的类；400 + `{"error":{"message":"Model Not Exist"}}` 映射为 NotFoundError；body 中包含 secret 时，detail 中只出现掩码；body 不是 JSON 时也能生成 detail

**验证：** `pytest tests/test_errors.py -q` 全部通过

## T9: SSE 解析器

**文件：** `src/mycoder/providers/sse.py`、`tests/test_sse.py`
**依赖：** T1
**步骤：**
1. 定义 frozen dataclass `SSEEvent(event: str | None, data: str)`
2. 实现 `async def iter_sse(lines: AsyncIterator[str]) -> AsyncIterator[SSEEvent]`：
   - 每行先去掉末尾的 `\r`
   - 空行：如果已累积 data 行，就派发一个事件（各个 data 用 `\n` 连接），然后重置
   - 以 `:` 开头的行：注释，跳过
   - 其他行按第一个 `:` 拆成 field 和 value；value 开头的一个空格去掉；没有 `:` 时整行都是 field，value 为空字符串
   - field 为 `data` 时追加；为 `event` 时记录；`id`、`retry` 和未知字段忽略
   - 输入结束时如果还有未派发的 data，也派发出去
3. 测试中写一个辅助函数 `async_lines(*lines)` 把列表转成异步迭代器，覆盖以下情况：单个事件；连续多个事件；多行 data 拼接；`: keep-alive` 注释被跳过；`\r\n` 行尾；`data:x`（冒号后没有空格）；`event: error` 被正确记录；末尾没有空行时也能派发

**验证：** `pytest tests/test_sse.py -q` 全部通过，至少 8 个用例

## T10: 协议登记表

**文件：** `src/mycoder/providers/registry.py`、`tests/test_registry.py`
**依赖：** T7
**步骤：**
1. 模块级变量 `_REGISTRY: dict[str, ProviderFactory] = {}`
2. `register_protocol(name, factory)`：重复登记同名协议时抛出 `ValueError`
3. `available_protocols()`：返回排序后的名称列表
4. `create_provider(config, client)`：协议未登记时抛出 `KeyError`（正常情况下 config 校验已经拦住了）
5. 测试：登记一个模拟协议 `mock` 后，`available_protocols()` 中包含它，`create_provider` 返回该类的实例；重复登记报错。测试结束后用 fixture 从 `_REGISTRY` 中删除 `mock`，避免影响其他测试

**验证：** `pytest tests/test_registry.py -q` 全部通过

## T11: OpenAI 兼容实现——构造请求

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/conftest.py`、`tests/test_openai_compat.py`
**依赖：** T7、T8、T9
**步骤：**
1. 定义 `OpenAICompatProvider(Provider)`，抽象方法 `thinking_params(self) -> dict[str, Any]`
2. 实现 `_build_request(messages, thinking) -> tuple[str, dict, dict]`，返回 url、headers、json：
   - url：`f"{base_url}/chat/completions"`
   - headers：`Authorization: Bearer <api_key>`、`Content-Type: application/json`、`Accept: text/event-stream`
   - json：`{"model", "messages": [{"role","content"}...], "stream": True}`；thinking 为 True 时 `update(self.thinking_params())`
3. 实现 `stream_chat` 的骨架：`async with self._client.stream("POST", url, headers=..., json=..., timeout=httpx.Timeout(300, connect=10)) as resp:`，接下来的处理由 T12、T13 补全；这里先在状态码为 200 时遍历 `iter_sse(resp.aiter_lines())`，遇到 `[DONE]` 就 return
4. `conftest.py` 中添加辅助函数：
   - `make_client(handler) -> httpx.AsyncClient`：用 `httpx.MockTransport(handler)` 构造
   - `sse_response(text: str, status=200) -> httpx.Response`：content 为 text 编码后的字节，`content-type: text/event-stream`
   - `load_sse(name) -> str`：读取 `tests/fixtures/sse/<name>.txt`
5. 测试（定义一个子类 `_TestProvider`，其 `thinking_params` 返回 `{"x_think": True}`）：handler 捕获请求；thinking=False 时请求体中没有 `x_think`；thinking=True 时有；URL 以 `/chat/completions` 结尾，base_url 不会出现双斜杠；Authorization 头正确；`stream` 为 true

**验证：** `pytest tests/test_openai_compat.py -q` 全部通过

## T12: OpenAI 兼容实现——解析流

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/fixtures/sse/*.txt`、`tests/test_openai_compat.py`
**依赖：** T11
**步骤：**
1. 准备 fixture 文件：
   - `deepseek_thinking.txt`：首个 chunk 只含 role；接着 3 个带 `reasoning_content` 的 chunk；然后 3 个带 `content` 的 chunk；中间夹一行 `: keep-alive`；最后是 `data: [DONE]`
   - `openai_text.txt`：首个 chunk 只含 role，接着 4 个 content chunk，最后一个 chunk 带 `finish_reason: "stop"` 且 delta 为空，然后是 `[DONE]`
   - `truncated.txt`：两个 content chunk，没有 `[DONE]`
   - `inline_error.txt`：一个 content chunk，然后是 `data: {"error":{"message":"overloaded"}}`
2. 补全 `stream_chat` 中对每个 SSE 事件的处理：`[DONE]` → return；否则 `json.loads`；有 `error` 字段 → 抛出 `StreamInterruptedError(redact(message))`；取 `choices[0].delta`（choices 为空就跳过）；`reasoning_content` 非空 → yield `ThinkingDelta`；`content` 非空 → yield `TextDelta`
3. 循环正常结束但没见过 `[DONE]` → 抛出 `StreamInterruptedError("连接在回复完成前关闭")`
4. 测试：deepseek_thinking 产出的事件序列是 3 个 Thinking + 3 个 Text，文本与 fixture 一致；openai_text 产出 4 个 Text；truncated 先产出 2 个 Text，然后抛出 StreamInterruptedError；inline_error 抛出 StreamInterruptedError

**验证：** `pytest tests/test_openai_compat.py -q` 全部通过

## T13: OpenAI 兼容实现——HTTP 错误与网络异常

**文件：** `src/mycoder/providers/openai_compat.py`、`tests/test_openai_compat.py`
**依赖：** T12
**步骤：**
1. 状态码不是 200 时：`await resp.aread()`，然后 `raise map_http_error(resp.status_code, resp.text, [api_key])`
2. 用变量 `started` 标记是否已收到 200 响应。把整个请求包在 try 中：
   - `httpx.ConnectError`、`httpx.ConnectTimeout`，以及 `started=False` 时的 `httpx.ReadTimeout` → `NetworkError`
   - `started=True` 时的 `httpx.ReadError`、`httpx.RemoteProtocolError`、`httpx.ReadTimeout` → `StreamInterruptedError`
   - 其他 `httpx.TransportError` → `NetworkError`
   - 转换后的异常信息都经过 `redact`
3. 测试：handler 分别返回 401、404、429、500、400（上下文超长的消息），断言抛出对应的类；handler 抛出 `httpx.ConnectError` → NetworkError；用一个读到一半就抛出 `httpx.ReadError` 的异步字节流作为响应体 → 先收到已有事件，再抛出 StreamInterruptedError；401 响应体中带有 api_key 明文时，异常信息中只出现掩码

**验证：** `pytest tests/test_openai_compat.py -q` 全部通过

## T14: openai / deepseek 两个协议并登记

**文件：** `src/mycoder/providers/openai.py`、`src/mycoder/providers/deepseek.py`、`src/mycoder/providers/__init__.py`、`tests/test_providers.py`
**依赖：** T10、T13
**步骤：**
1. `openai.py`：`OpenAIProvider(OpenAICompatProvider)`，`thinking_params` 返回 `{"reasoning_effort": "medium"}`
2. `deepseek.py`：`DeepSeekProvider(OpenAICompatProvider)`，`thinking_params` 返回 `{"thinking": {"type": "enabled"}}`
3. `providers/__init__.py`：导入两个类，执行 `register_protocol("openai", OpenAIProvider)`、`register_protocol("deepseek", DeepSeekProvider)`，并导出 `available_protocols`、`create_provider`、`register_protocol`
4. 测试：`available_protocols()` 中包含 deepseek 和 openai；deepseek 开启 thinking 时请求体里有 `thinking.type == "enabled"`，关闭时请求体里没有 `thinking` 键；openai 开启 thinking 时有 `reasoning_effort`，关闭时没有；deepseek 用 `deepseek_thinking.txt` 能产出思考增量

**验证：** `pytest tests/test_providers.py -q` 全部通过

## T15: 会话数据结构与序列化

**文件：** `src/mycoder/session.py`、`tests/test_session.py`
**依赖：** T7
**步骤：**
1. 定义 dataclass `SessionMessage(role, content, thinking_seconds=None, interrupted=False)` 和 `Session(id, provider, created_at, updated_at, messages)`
2. `Session.to_chat_messages()`：转换为 `list[ChatMessage]`，只取 role 和 content
3. `Session.summary(width=30)`：取第一条用户消息，换行替换为空格；超过 width 就截断并加 `…`；没有用户消息时返回 `(空会话)`
4. 模块内函数 `_to_dict(session)` / `_from_dict(data) -> Session`：格式见 plan.md（`version: 1`，时间用带时区的 ISO 8601 格式）；user 消息只写 role 和 content；`_from_dict` 遇到缺字段或 version 不是 1 时抛出 `ValueError`
5. 测试：序列化后再反序列化，结果与原对象相等；to_chat_messages 中不含思考信息；summary 的截断和换行处理正确；缺字段时抛出 ValueError

**验证：** `pytest tests/test_session.py -q` 全部通过

## T16: SessionStore 新建与原子保存

**文件：** `src/mycoder/session.py`、`tests/test_session.py`
**依赖：** T15
**步骤：**
1. `SessionStore.__init__(directory)`：`directory.mkdir(parents=True, exist_ok=True)`
2. `new_session(provider)`：id = `datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)`，created_at = updated_at = 当前时间（带本地时区），messages 为空；不写文件
3. `save(session)`：tmp = `<dir>/<id>.json.tmp`，以 UTF-8 写入 `json.dumps(..., ensure_ascii=False, indent=2)`，然后 `f.flush()`、`os.fsync(f.fileno())`，最后 `os.replace(tmp, <dir>/<id>.json)`
4. 测试：目录不存在时会被自动创建；new_session 之后目录中没有文件；save 之后有 `<id>.json` 且没有 `.tmp`；再次 save 时覆盖原文件；文件内容中的中文没有被转义

**验证：** `pytest tests/test_session.py -q` 全部通过

## T17: SessionStore 列出与容错

**文件：** `src/mycoder/session.py`、`tests/test_session.py`
**依赖：** T16
**步骤：**
1. `_load_all() -> tuple[list[SessionInfo], list[str]]`：遍历 `*.json`（不包括 `.tmp`），逐个用 `_from_dict(json.loads(...))` 读取；任何异常都把文件名加入失败列表；结果按 updated_at 倒序排列
2. `list_recent(limit=20)`：返回前 limit 个会话，以及失败列表
3. `latest()`：返回第一个可用会话（没有就返回 None），以及失败列表
4. 测试：保存 3 个会话（手动设置不同的 updated_at），list_recent 的顺序正确；limit 生效；向一个文件写入 `{broken` 后，list_recent 跳过它并在失败列表中给出文件名；把最新的那个会话破坏后，latest 返回第二新的会话；目录中有残留的 `.tmp` 文件时被忽略；目录为空时 latest 返回 None

**验证：** `pytest tests/test_session.py -q` 全部通过

## T18: Conversation——正常的一轮对话

**文件：** `src/mycoder/conversation.py`、`tests/conftest.py`、`tests/test_conversation.py`
**依赖：** T7、T8、T17
**步骤：**
1. 定义 `TurnView(Protocol)`，包含 start / thinking / thinking_done / text / finish / fail 六个方法（签名见 plan.md）
2. 定义 `Conversation.__init__(session, provider, store, clock=time.monotonic)`，`self.thinking = provider.config.thinking`
3. 实现 `run_turn` 的正常路径：拼接 messages → `view.start(thinking=self.thinking)` → 遍历事件并转发给 view → 结束后把 user 和 assistant 消息追加到 session，更新 updated_at 和 provider → `store.save` → `view.finish(interrupted=False)`
4. `conftest.py` 中添加：
   - `FakeView`：把每次调用按顺序记录成元组，如 `("text", "你好")`
   - `FakeProvider(Provider)`：构造时传入预设的事件列表（或在某个位置抛出的异常），并把每次收到的 messages 和 thinking 记录下来
   - `FakeClock`：可以手动推进的时钟
5. 测试：一轮对话之后 session 中有 2 条消息，会话文件已写入；第二轮时 FakeProvider 收到的 messages 包含第一轮的 user 和 assistant（共 3 条）；view 收到的调用顺序为 start → text… → finish

**验证：** `pytest tests/test_conversation.py -q` 全部通过

## T19: Conversation——思考计时

**文件：** `src/mycoder/conversation.py`、`tests/test_conversation.py`
**依赖：** T18
**步骤：**
1. 在 run_turn 中：thinking 开启时记录 `t0 = clock()`；收到第一个 TextDelta 时计算 `thinking_seconds = clock() - t0`，调用 `view.thinking_done(thinking_seconds)`；如果流结束时还没有正文，就在结束时计算（这种情况不调用 thinking_done）
2. thinking 关闭时：不调用 thinking_done，`thinking_seconds` 为 None
3. 测试（FakeProvider 在产出事件之间推进 FakeClock）：thinking 开启时，Thinking×2 后推进 3 秒再产出 Text，结果为 `thinking_done(3.0)`，保存的 assistant 消息中 `thinking_seconds == 3.0`；没有思考增量（模拟 OpenAI）时也能正确计时；thinking 关闭时 view 中没有 thinking_done 调用，消息中为 None；保存的会话中不包含思考的文本内容

**验证：** `pytest tests/test_conversation.py -q` 全部通过

## T20: Conversation——中断与错误

**文件：** `src/mycoder/conversation.py`、`tests/test_conversation.py`
**依赖：** T19
**步骤：**
1. 捕获 `asyncio.CancelledError`：已有正文时追加 user 和 assistant（`interrupted=True`）并保存；没有正文时不写入；调用 `view.finish(interrupted=True)`，然后重新 raise
2. 捕获 `ProviderError`：不写入；`logging.getLogger("mycoder.conversation").warning(...)`；调用 `view.fail(e)`；不往外抛
3. `store.save` 抛出 `OSError` 时：记录日志，并通过 view 提示一次（可以用 `view.fail` 以外的方式，例如在 Conversation 中保存一个 `last_save_error` 供 App 输出）；对话照常进行
4. 测试：
   - FakeProvider 产出 2 个 Text 后在 `asyncio.sleep` 上挂起；测试中在第 2 个 text 之后 `task.cancel()` → task 抛出 CancelledError；session 最后一条消息的 interrupted 为 True，内容是已输出的两段；会话文件中也是如此
   - 只产出 Thinking 之后被取消 → session 中没有新消息，会话文件不存在或没有变化
   - FakeProvider 抛出 RateLimitError → view 收到 fail；session 中没有新消息；之后再调用 run_turn 能正常完成，且 messages 中不包含失败的那一轮

**验证：** `pytest tests/test_conversation.py -q` 全部通过

## T21: Conversation——切换供应商、思考开关、清空

**文件：** `src/mycoder/conversation.py`、`tests/test_conversation.py`
**依赖：** T18
**步骤：**
1. `switch_provider(provider)`：替换 `self.provider`；`self.thinking = provider.config.thinking`；保留 session
2. `set_thinking(on)`：设置 `self.thinking`
3. `reset()`：`self.session = store.new_session(self.provider.config.name)`
4. 测试：切换后下一轮发给新的 FakeProvider，并且带有之前的历史；切换后 thinking 变为新供应商的配置值；set_thinking(False) 之后，provider 收到的 thinking 为 False；reset 之后 session id 改变，messages 为空，旧的会话文件仍然存在；reset 后完成一轮对话，目录中多出一个新文件

**验证：** `pytest tests/test_conversation.py -q` 全部通过

## T22: StreamView 流式渲染

**文件：** `src/mycoder/ui/__init__.py`、`src/mycoder/ui/stream_view.py`、`tests/test_stream_view.py`
**依赖：** T8、T18
**步骤：**
1. `StreamView(console: Console)` 实现 TurnView：
   - `start`：创建 `Live(console=console, refresh_per_second=10, transient=False)` 并启动；渲染内容由一个函数生成：spinner + 「等待回复…」，thinking 开启时是「思考中… {elapsed:.0f} 秒」；还没有正文时，`[dim]` 显示思考缓冲区的最后 `max(3, console.height - 4)` 行
   - `thinking(text)`：追加到缓冲区，`live.refresh()`
   - `thinking_done(seconds)`：清空思考缓冲区；`console.print(f"[dim]✻ 已思考 {max(1, round(seconds))} 秒[/dim]")`
   - `text(t)`：追加到正文缓冲区；调用 `_split_stable(buf) -> (stable, tail)`，找最后一个「不在 ``` 代码块内」的 `\n\n`；stable 非空时 `console.print(Markdown(stable))` 并从缓冲区中移除；`live.update(Markdown(tail), refresh=True)`
   - `finish(interrupted)`：tail 非空就打印出来；`live.stop()`；如果 interrupted，打印 `[yellow]（已中断）[/yellow]`
   - `fail(err)`：`live.stop()`；打印 `[red]✗ {err.title}：{err.detail}[/red]` 和 `[dim]{err.hint}[/dim]`
2. `_split_stable` 写成模块级纯函数，便于测试
3. 测试：`_split_stable` 处理普通段落、代码块中的空行（不应切分）、没有空行的情况；用 `Console(file=io.StringIO(), force_terminal=False, width=80)` 模拟一次 start → thinking → thinking_done(2.4) → text×3 → finish(True)，输出中包含「已思考 2 秒」「（已中断）」和正文；fail 的输出中包含 title 和 hint

**验证：** `pytest tests/test_stream_view.py -q` 全部通过

## T23: 欢迎信息与历史回放

**文件：** `src/mycoder/ui/transcript.py`、`tests/test_transcript.py`
**依赖：** T3、T15
**步骤：**
1. `print_welcome(console, cfg, thinking)`：输出 `mycoder {__version__}`、`供应商 {cfg.name} · 模型 {cfg.model} · thinking {开/关}`，以及 `输入 /help 查看命令和快捷键`
2. `print_history(console, messages)`：用户消息输出为 `[bold cyan]>[/] {content}`；助手消息先输出（有 thinking_seconds 时）`[dim]✻ 已思考 N 秒[/dim]`，再输出 `Markdown(content)`，interrupted 时追加 `[yellow]（已中断）[/yellow]`；每轮之间空一行
3. 测试：用 StringIO Console 捕获输出，欢迎信息中包含供应商名、模型和 thinking 状态，不包含 api_key；历史回放包含用户消息、「已思考」「（已中断）」，不包含任何思考文本

**验证：** `pytest tests/test_transcript.py -q` 全部通过

## T24: 输入行

**文件：** `src/mycoder/ui/input.py`、`tests/test_input.py`
**依赖：** T1
**步骤：**
1. 定义 `NEWLINE_KEYS = [("Enter", "发送"), ("Alt+Enter", "换行"), ("↑ / ↓", "浏览本次输入历史"), ("Ctrl+C", "生成中：中断；空闲：清空输入行"), ("Ctrl+D", "退出")]`
2. `InputReader.__init__(self, input=None, output=None)`（这两个参数只用于测试注入）：创建 `KeyBindings`，绑定 `("escape", "enter")` 为 `event.current_buffer.insert_text("\n")`；创建 `PromptSession(history=InMemoryHistory(), key_bindings=kb, multiline=False, prompt_continuation="  ", input=input, output=output)`
3. `async read()`：循环执行 `await session.prompt_async("> ")`；捕获 `KeyboardInterrupt` 后 continue（输入行已被清空）；捕获 `EOFError` 返回 None；结果 `strip()` 后为空就 continue，否则返回原文（保留内部换行）
4. 测试：用 `prompt_toolkit.input.create_pipe_input()` 和 `DummyOutput`：
   - 发送 `"hello\r"` → 返回 `"hello"`
   - 发送 `"a\x1b\rb\x1b\rc\r"`（Alt+Enter = ESC + CR）→ 返回 `"a\nb\nc"`
   - 发送 `"\r   \rx\r"` → 返回 `"x"`（空输入被跳过）
   - 先发送 `"one\r"` 再读一次，之后发送 `"\x1b[A\r"`（上方向键）→ 返回 `"one"`
   - 发送 `"\x04"`（Ctrl+D）→ 返回 None
   - 发送 `"abc\x03xyz\r"`（Ctrl+C）→ 返回 `"xyz"`

**验证：** `pytest tests/test_input.py -q` 全部通过

## T25: 会话选择器

**文件：** `src/mycoder/ui/picker.py`、`tests/test_picker.py`
**依赖：** T17
**步骤：**
1. 实现 `format_item(info: SessionInfo) -> str`：`f"{updated_at:%Y-%m-%d %H:%M}  {provider}  {summary}"`
2. 实现 `pick_session(items, input=None, output=None) -> Session | None`：用 `FormattedTextControl` 列出各项，当前项高亮并加 `❯` 前缀；按键：↑/↓ 移动，Enter 以选中的 Session 退出，Esc 和 Ctrl+C 以 None 退出；`Application(full_screen=False, ...)`，用 `app.run()` 同步运行（在 asyncio.run 之前调用）；顶部显示标题「选择要恢复的会话（Esc 取消）」
3. 测试：用 pipe input 构造 3 个 SessionInfo：发送 `"\x1b[B\r"`（下方向键 + 回车）→ 返回第 2 个；发送 Esc → 返回 None；`format_item` 的格式正确

**验证：** `pytest tests/test_picker.py -q` 全部通过

## T26: 命令框架与 /help、/exit

**文件：** `src/mycoder/commands.py`、`tests/test_commands.py`
**依赖：** T21、T24
**步骤：**
1. 定义 `Outcome`、`CommandContext`、`Command`、`CommandRegistry`（见 plan.md）
2. `is_command(text)`：`text.strip().startswith("/")`
3. `dispatch(ctx, text)`：按第一个空白拆分出命令名和参数；找不到命令时输出 `[red]未知命令 /foo[/red]，输入 /help 查看可用命令`，返回 CONTINUE
4. `/help`：用 rich Table 列出每个命令的 usage 和 help；再输出一张表列出 `NEWLINE_KEYS`
5. `/exit`：返回 EXIT
6. `build_default_registry()`：先登记 help 和 exit（T27 再补其他命令）
7. 测试：用 StringIO Console 构造 ctx（conversation 使用 FakeProvider）；`/help` 的输出中包含 `/help`、`/exit`、`Alt+Enter`；`/exit` 返回 EXIT；`/foo` 的输出中包含「未知命令」和「/help」，返回 CONTINUE；`is_command("  /x")` 为 True，`is_command("x/")` 为 False

**验证：** `pytest tests/test_commands.py -q` 全部通过

## T27: /provider、/thinking、/clear

**文件：** `src/mycoder/commands.py`、`tests/test_commands.py`
**依赖：** T26、T14
**步骤：**
1. `/provider`（无参数）：Table 的列为 当前 / 名称 / 协议 / 模型 / api_key；当前项标 `●`；api_key 列使用 `cfg.masked_key()`
2. `/provider <name>`：不存在时输出错误并列出可用名称；存在时执行 `conversation.switch_provider(create_provider(cfg, ctx.client))`，输出「已切换到 {name}（{model}），thinking {开/关}」
3. `/thinking`：无参数时显示当前状态；`on` / `off` 时调用 `set_thinking` 并输出新状态（「仅本次运行有效」）；其他参数提示用法 `/thinking on|off`
4. `/clear`：`conversation.reset()`，输出「已开始新会话」
5. 在 `build_default_registry` 中登记以上命令；/help 的列表随之自动更新
6. 测试：配置两个供应商（其中一个的协议为测试中登记的 mock）；`/provider` 的输出中包含两个名称和掩码，不包含 api_key 明文；`/provider b` 之后 `conversation.provider.config.name == "b"`；`/provider nope` 的输出中包含可用名称；`/thinking off` 之后 `conversation.thinking is False`，并且配置文件内容（读取前后对比）没有变化；`/thinking` 显示当前状态；`/clear` 之后 session id 改变

**验证：** `pytest tests/test_commands.py -q` 全部通过

## T28: App 主循环与 Ctrl+C 中断

**文件：** `src/mycoder/app.py`、`tests/test_app.py`
**依赖：** T20、T22、T23、T24、T27
**步骤：**
1. `App.__init__(config, session, provider_name, store, console, notices, *, input_reader=None)`：`input_reader` 是只用于测试注入的可选参数，默认创建 `InputReader()`
2. `async run() -> int`：
   - `async with httpx.AsyncClient() as client:` 中创建 provider 和 Conversation；输出 notices（黄色）；调用 print_welcome；session 有消息时调用 print_history
   - 循环读取输入：None → break；是命令 → dispatch，EXIT 时 break；否则调用 `_run_turn(text)`
   - 每轮结束后，如果 `conversation.last_save_error` 不为空，就提示一次并清空
   - 返回 0
3. `_run_turn(text)`：`task = asyncio.ensure_future(conversation.run_turn(text, StreamView(console)))`；保存 `old = signal.getsignal(SIGINT)`；`signal.signal(SIGINT, lambda *_: loop.call_soon_threadsafe(task.cancel))`；`try: await task except CancelledError: pass finally: signal.signal(SIGINT, old)`
4. 测试（使用 FakeProvider，并在测试中临时登记 mock 协议，使 create_provider 返回 FakeProvider；input_reader 替换为按顺序返回预设字符串的桩对象）：
   - 输入 `["你好", "/exit"]` → 返回 0，store 中有一个包含 2 条消息的会话
   - 输入 `[None]` → 正常退出
   - 中断测试：FakeProvider 产出一个 Text 后调用 `signal.raise_signal(signal.SIGINT)`，然后挂起 → run_turn 被取消，会话中的回复带有 interrupted；之后读取下一条输入 `/exit` 能正常退出；运行结束后 SIGINT 的处理函数恢复为原来的

**验证：** `pytest tests/test_app.py -q` 全部通过

## T29: cli——参数、配置错误、供应商选择

**文件：** `src/mycoder/cli.py`、`tests/test_cli.py`
**依赖：** T5、T6、T28
**步骤：**
1. `build_parser()`：`--provider NAME`；互斥组 `--continue`（dest=`cont`）和 `--resume`；`prog="mycoder"`
2. `run(argv: list[str] | None = None) -> int`，内部依次执行：
   1. 解析参数（argparse 遇到错误时会 `SystemExit(2)`）
   2. `import mycoder.providers` 以确保内置协议已登记；执行 `load_config(config_path(), available_protocols())`；遇到 ConfigError 时向 stderr 输出 `[red]配置错误：[/red]{msg}`，返回 1
   3. `setup_logging(logs_dir(), config.secrets())`，记录启动日志
   4. `--provider` 不存在时输出「供应商 'x' 不存在，可用：a, b」，返回 1
   5. 会话选择（T30 补全；这里先固定新建会话）
   6. `provider_name = args.provider or config.default`
   7. `return asyncio.run(App(...).run())`
3. `main()`：`sys.exit(run())`
4. 测试（使用 `home` fixture，monkeypatch 替换 `App.run`，让它记录收到的参数并返回 0）：配置文件不存在 → 返回 1，stderr 中包含「示例」；YAML 格式错误 → 返回 1；`--provider nope` → 返回 1，并列出可用名称；`--provider openai` → App 收到的 provider_name 为 openai；`--continue --resume` → 抛出 `SystemExit`，code 为 2

**验证：** `pytest tests/test_cli.py -q` 全部通过

## T30: cli——会话恢复

**文件：** `src/mycoder/cli.py`、`tests/test_cli.py`
**依赖：** T29、T25
**步骤：**
1. 补全会话选择：
   - `--continue`：`session, bad = store.latest()`；session 为 None → notices 中加入「没有可恢复的会话，已开始新会话」，并新建会话
   - `--resume`：`items, bad = store.list_recent(20)`；为空 → 与上一条相同的提示；否则调用 `pick_session(items)`，返回 None 时新建会话
   - bad 非空 → notices 中加入「已跳过无法读取的会话文件：a.json, b.json」
2. 补全供应商选择：`args.provider` > 恢复的 `session.provider`（不在配置中时，notices 中加入「会话原来使用的供应商 'x' 已不在配置中，改用 default」并使用 default）> `config.default`
3. 测试：
   - 预先保存一个会话后 `--continue` → App 收到该会话
   - 目录为空时 `--continue` → 新会话，notices 中包含「没有可恢复的会话」
   - 会话的 provider 为 `gone` → 使用 default，notices 中有相应提示
   - `--continue --provider openai` → 使用 openai
   - 最新的会话文件损坏时 `--continue` → 使用第二新的会话，notices 中列出了损坏的文件名
   - `--resume` 时 monkeypatch 替换 `pick_session`，让它返回第 2 项 → App 收到该会话；返回 None → 新会话

**验证：** `pytest tests/test_cli.py -q` 全部通过

## T31: 离线端到端——新增协议无需改动上层

**文件：** `tests/test_extensibility.py`
**依赖：** T30
**步骤：**
1. 在测试文件中定义 `EchoProvider(Provider)`：通过 `httpx.MockTransport` 返回一段手写的、自定义格式的流（例如每行一个 JSON），自己解析后产出 ThinkingDelta 和 TextDelta，以证明「新协议 = 新实现 + 登记」
2. `register_protocol("echo", EchoProvider)`；在 home 中写入一份包含 echo 供应商的配置；monkeypatch 替换 `InputReader.read`，按顺序返回 `["你好", "/exit"]`
3. 调用 `cli.run([])`，断言返回 0，会话文件中有 echo 产出的完整回复
4. 断言测试没有修改任何 `src/mycoder/` 下的文件（只在测试中登记协议，不改动源码）
5. 全流程用例：接着把输入换成 `["第二轮", "/exit"]`，调用 `cli.run(["--continue"])`，断言返回 0；会话文件仍是同一个，其中有两轮完整对话；EchoProvider 第二次收到的 messages 包含第一轮的内容

**验证：** `pytest tests/test_extensibility.py -q` 通过（2 个用例）

## T32: README、lint 与全量测试

**文件：** `README.md`、全部源码
**依赖：** T31
**步骤：**
1. 编写 README：
   - 安装：`pipx install .` 或 `uv tool install .`（开发时用 `pip install -e ".[dev]"`）
   - 配置：把 `config.example.yaml` 复制到 `~/.mycoder/config.yaml`，说明六个字段和 `${VAR}` 写法；提醒 DeepSeek 的 model 用 `deepseek-chat` 才能通过 thinking 开关控制思考
   - 使用：启动参数（`--provider`、`--continue`、`--resume`）、斜杠命令、快捷键
   - **Windows Terminal**：设置 → 操作 → 找到「切换全屏」→ 删除 Alt+Enter 绑定（或在 settings.json 的 `actions` 中加入 `{ "command": "unbound", "keys": "alt+enter" }`），否则 Alt+Enter 无法换行
2. `ruff check src tests`，修复所有问题
3. `pytest -q` 全量运行
4. 断开网络（或在 PowerShell 中执行 `Remove-Item Env:DEEPSEEK_API_KEY, Env:OPENAI_API_KEY -ErrorAction SilentlyContinue` 并关闭网络）后再跑一次 `pytest -q`

**验证：** `ruff check src tests` 没有报错；`pytest -q` 全部通过，离线时也全部通过；`pipx install .` 之后在任意目录执行 `mycoder --help` 能输出帮助

---

## 执行顺序

```
T1 ─┬─ T2
    ├─ T3 ─┬─ T4 ─ T5 ─────────────────────────────┐
    │      ├─ T6 ──────────────────────────────────┤
    │      ├─ T7 ─┬─ T10 ─────────┐                 │
    │      │      └─ T15 ─ T16 ─ T17 ─┬─ T25         │
    │      └─ T8 ───────────┐   │     │              │
    └─ T9 ──────────────────┴─ T11 ─ T12 ─ T13 ─ T14 │
                                                │    │
             T17 + T8 ─ T18 ─┬─ T19 ─ T20        │    │
                             └─ T21             │    │
             T18 ─ T22    T15 ─ T23    T1 ─ T24  │    │
             T21 + T24 ─ T26 ─ T27 (需 T14) ─────┘    │
             T20 + T22 + T23 + T24 + T27 ─ T28        │
             T5 + T6 + T28 ─ T29 ─ T30 (需 T25) ─ T31 ─ T32
```

推荐的串行顺序：T1 → T2 → T3 → T4 → T5 → T6 → T7 → T8 → T9 → T10 → T11 → T12 → T13 → T14 → T15 → T16 → T17 → T18 → T19 → T20 → T21 → T22 → T23 → T24 → T25 → T26 → T27 → T28 → T29 → T30 → T31 → T32

可并行的分组：{T4–T6}、{T7–T9}、{T22、T23、T24、T25} 组内的任务互不依赖。
