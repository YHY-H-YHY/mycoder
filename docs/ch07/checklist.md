# mycoder ch07：MCP 客户端 Checklist

> 每一项都通过运行代码或观察行为来验证。函数名和类型名只用来定位，断言本身不依赖命名：实现改名而行为不变时，本清单仍然适用。
> 端到端场景用两种方式实跑：真实接口加 Textual 无头驱动，以及在真实终端里运行 `mycoder`。MCP server 使用 `tests/fixtures` 下的两个测试 server，有 Node 时再加 `npx @modelcontextprotocol/server-everything`。验收时的项目根和用户级 home 都是临时目录，不读写真实的 `~/.mycoder`。

## 实现完整性

- [ ] **两层合并**：两个文件都存在时按 server 名合并，同名 server 的字段全部来自项目级。（验证：单测构造两层文件，断言合并结果和字段来源）（AC1 / F1）
- [ ] **配置降级**：文件缺失视为空。格式非法、顶层不是映射、`mcp_servers` 不是映射时跳过该层并告警，另一层照常加载，加载从不抛异常。（验证：单测分别喂入各种坏文件）（AC1 / N1）
- [ ] **与 providers 共存**：用户级文件同时含 `providers` 和 `mcp_servers` 时，provider 配置照常加载。（验证：单测调用现有配置加载）（AC1）
- [ ] **字段校验**：以下情况均跳过该 server 并给出原因，同文件里其它合法 server 不受影响。（验证：单测逐个构造）（AC2 / F2）
  - stdio 缺 `command`、http 缺 `url`；
  - `type` 缺失或非法；
  - `args` 或 `env` 类型不对；
  - server 名含非法字符。
- [ ] **`${VAR}` 展开**：env / headers 的值被展开；未定义的变量展开为空串，且只告警一次，告警里只有变量名；`command: ${X}` 和 `args` 里的 `${X}` 保留字面量；任何告警和 repr 里都不出现已定义变量的值。（验证：单测）（AC3 / F3 / N6）
- [ ] **stdio 连接**：能拉起测试 server 子进程，新协议 server 协商出 `2026-07-28` 并列出工具；env 注入生效（`env_has` 返回 yes）；子进程 stderr 写进该 server 的日志文件。（验证：真实子进程单测）（AC4 / F4 / F6）
- [ ] **HTTP 连接**：能对 HTTP MCP server 完成协商并列出工具。（验证：单测或验收脚本，记录实际采用的方式）（AC5 / F5 / F6 / N6）
  - 配置的 `Authorization` 头（经 `${VAR}` 展开）出现在每个请求中；
  - POST 请求带 `MCP-Protocol-Version` 和 `Mcp-Method`；
  - `tools/call` 另带 `Mcp-Name`。
- [ ] **旧协议回退**：连接只认 `initialize` 的测试 server 时，`server/discover` 被拒后同一连接完成握手，工具照常列出和调用，协商出的版本是握手期版本。（验证：真实子进程单测）（AC16 / F6）
- [ ] **工具命名**：MCP 工具名形如 `mcp__<server>__<tool>`；拼接后含禁用字符的工具被跳过并告警；跨 server 拼接后重名的只保留一个并告警。（验证：单测）（AC6 / AC7 / F8）
- [ ] **命名空间隔离**：两个 server 的同名工具同时注册，互不覆盖；工具中心里没有重复名字，与 6 个内置工具不冲突。（验证：单测检查注册表名字集合）（AC7）
- [ ] **适配字段**：（验证：单测）（AC6 / F7）
  - 描述为空时用兜底文案；
  - schema 透传，为空时兜底为空对象 schema；
  - 只有 `readOnlyHint` 为真时才算只读，缺失、为假、`annotations` 为空都算非只读。
- [ ] **结果聚合**：多个文本块按顺序拼接；非文本块被丢弃，同一工具只告警一次。（验证：单测用 stub 返回混合内容）（AC6 / F7）
- [ ] **远端错误映射**：远端标记错误时，结果为错误，内容是远端文本。（验证：单测和真实子进程的 `fail` 工具）（AC6 / F7）
- [ ] **调用超时与协议错误**：调用阻塞到超时或抛异常时，结果为错误，内容说明原因；之后同一 server 的其它工具仍可调用。（验证：单测，monkeypatch 缩短超时；真实子进程的 `slow` 工具）（AC9 / F7 / F10）
- [ ] **启动失败隔离**：一个连不上的 server 加一个正常 server，正常 server 的工具照常注册，失败原因出现在告警中。（验证：单测）（AC8 / F9 / N1）
- [ ] **启动超时**：连接卡住的 server 在（测试中缩短的）超时窗口结束后被跳过；同时正常 server 照常连上，总耗时约等于一个超时窗口，不是累加。（验证：单测计时）（AC8 / F9）
- [ ] **退出干净**：
  - 关闭后 stdio 子进程不存在（按 `pid` 工具返回的进程号查 `tasklist`）；
  - 某个连接关闭时卡住，关闭也在兜底时间内返回；
  - 不残留 asyncio 任务。
  （验证：单测）（AC10 / F11 / N7）

## 集成

- [ ] **权限链路**：直接对权限引擎断言。（AC11 / F12）
  - 无规则时：只读 MCP 工具 default 下放行；非只读的 default 和 acceptEdits 下询问，bypass 下放行；
  - `mcp__<server>__*` 的 allow 命中时放行，别的 server 不受影响；
  - deny 规则在 bypass 下仍拒绝；
  - ask 规则在 bypass 下仍询问。
- [ ] **黑名单和沙箱不误伤 MCP 工具**：参数里含 `rm -rf /` 或系统路径的 MCP 调用不会被黑名单或沙箱拒绝；内置 bash 和读文件照旧被拦。（验证：引擎单测）（AC11 / F12）
- [ ] **记住批准**：“本会话允许”后同一工具放行，其它 MCP 工具不受影响；“永久允许”后本地级配置出现精确名，新引擎实例中放行；带括号的 MCP 规则被当作非法规则并告警。（验证：引擎单测）（AC11 / F12）
- [ ] **permission 改动最小**：ch06 的 permission 测试文件零改动且全部通过；内置工具生成的“记住批准”规则与改动前一致。（验证：`git diff 86042aa --stat -- tests/test_permission_*.py` 为空，测试通过）（N4 / AC13）
- [ ] **provider 层和内置工具零改动**。（验证：`git diff 86042aa --stat -- src/mycoder/providers src/mycoder/tools` 为空）（AC12 / N3）
- [ ] **TUI 接线**：（验证：TUI 测试）（F7 / F9 / F12）
  - 外部传入的 MCP 工具出现在发给模型的工具列表中；
  - 计划模式下只提供只读的 MCP 工具；
  - 启动提示行显示在对话区；
  - 非只读 MCP 工具弹出待批准块，详情是参数 JSON；
  - 只读 MCP 工具不弹窗。
- [ ] **入口接线**：连接、运行、关闭三步在同一个事件循环里完成；App 正常返回或抛异常时都会关闭连接；没有 MCP 配置时不打印连接提示。（验证：入口单测，用假 App）（F9 / F11）
- [ ] **日志安全**：MCP 调用的日志只有工具名、耗时和成败，没有参数字符串和返回内容；manager 日志里没有 env / headers 的值。（验证：caplog 断言，并扫描验收后的真实日志）（N6 / AC14）
- [ ] **既有能力不退化**：全量测试通过，既有用例只为入口改动做了必要适配。（验证：运行测试套件）（AC13 / N5）

## 编译与测试

- [ ] `mycoder --version` 输出 `mycoder 0.7.0`；有 MCP 配置和没有 MCP 配置两种情况下都能进入 TUI。
- [ ] `ruff check .` 无告警。
- [ ] `pytest` 全部通过（含 `tests/test_mcp_*.py` 和既有全部测试）。
- [ ] `pytest -W error::RuntimeWarning tests/test_mcp_manager.py tests/test_mcp_tool.py` 通过：没有悬挂任务，没有“协程未被 await”。（N7 / N8）
- [ ] 断网（`-p nonet`）全量测试通过，零联网尝试。（AC15）
- [ ] **凭据不落盘**：示例、文档和测试都用 `${VAR}`；`git grep -E '(Bearer|sk-|ghp_|github_pat_)[A-Za-z0-9_-]{16,}'` 无输出。（AC14）

## 端到端场景（真实接口）

- [ ] **场景 1：没有 MCP 配置**。两个配置文件都没有 `mcp_servers`：mycoder 正常进入 TUI，模型只拿到 6 个内置工具，没有 MCP 提示行和告警，终端里也没有“正在连接”。（AC1）
- [ ] **场景 2：接入 stdio server**。项目级 `.mycoder.yaml` 配置测试 server `echo`：
  - 启动时终端出现“正在连接 1 个 MCP server…”，TUI 中有“MCP：echo 已连接（N 个工具，协议 2026-07-28）”；
  - 让模型调用 `add` 时，default 模式下弹出待批准块，显示参数 JSON；选“允许本次”后结果回灌，模型续答出正确的和；
  - 让模型调用只读的 `echo` 时不弹窗。（AC4 / AC6 / AC11）
- [ ] **场景 3：失败隔离**。配置一个不存在命令的 server 加 `echo`：启动告警说明第一个 server 连接失败，并显示在 TUI 中；`echo` 的工具照常可用、可调用。（AC8）
- [ ] **场景 4：永久允许后重启**。在场景 2 中选“永久允许”：`.mycoder/settings.local.yaml` 出现 `mcp__echo__add`；新开一个 App 再调用时不弹窗，直接执行。（AC11）
- [ ] **场景 5：凭据展开**。配置 `env: { MYCODER_DEMO_TOKEN: "${MYCODER_DEMO_TOKEN}" }`：
  - 不设该变量时，告警提示变量未定义，server 照常启动，`env_has` 报告变量存在（值为空串）；
  - 设置变量后无告警；
  - 日志和界面中都不出现变量值。（AC3 / AC14）
- [ ] **场景 6：退出干净**。退出 mycoder 后，用 `tasklist` 按 `pid` 工具报告的进程号查找，测试 server 子进程不存在。（AC10）
- [ ] **场景 7：bypass 加黑名单**。切到 bypassPermissions：MCP 非只读工具调用不弹窗；内置 bash 的危险命令仍被黑名单拦下，原因回灌给模型。（AC11 / N4）
- [ ] **场景 8：旧协议 server**。同时配置新旧两个测试 server：两者的工具都注册且能调用；提示行中旧 server 的协议版本为 `2025-06-18`，新 server 为 `2026-07-28`。（AC16）
- [ ] **场景 9：HTTP server**。本地起一个 HTTP MCP server（SDK 加 uvicorn，监听 127.0.0.1），配置 `headers: { Authorization: "Bearer ${MYCODER_HTTP_TOKEN}" }`：启动后工具被注册，调用成功，server 端记录到的请求带 `Authorization` 头。（AC5）
- [ ] **场景 10：跨协议一致**。场景 2 的调用在 deepseek 和 openai 两种协议下行为一致。（AC12）
- [ ] **场景 11：错误回灌**。让模型调用 `fail`，或在调用超时被缩短时调用 `slow`：结果以错误回灌，回合不中断，模型据此给出说明。（AC9）
- [ ] **场景 12：真实终端**。在真实终端窗口运行 `mycoder`（项目根有 `.mycoder.yaml`）：
  - 进入 TUI 前能看到“正在连接…”；
  - TUI 里有 MCP 提示行；
  - 界面没有被子进程的 stderr 弄花；
  - 退出后没有残留子进程。（F4 / F9）
