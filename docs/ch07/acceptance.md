# mycoder ch07：MCP 客户端 验收报告

> 验收日期 2026-11-23，版本 0.7.0。每一项都先运行、看输出，再下结论。
> 端到端场景用两种方式实跑：
> - 真实 DeepSeek 接口 + Textual 无头驱动（`%TEMP%\mycoder_ch07_smoke\ui_smoke.py`，不在仓库里）；
> - 在真实控制台里运行 `mycoder.exe`。
>
> 项目根和用户级 home 都是临时目录。脚本只打印结果，不打印文件内容、提示词、凭据或 api_key。

## 结论

checklist 共 44 项，全部通过（44/44）。

- 端到端脚本：47 次检查全部通过（46/47 + s7 重跑 7/7，详见场景 7）。
- 真实终端：启动、提示行、退出清理都确认过（场景 12）。

## 编译与测试

| 项 | 结果 |
|---|---|
| `mycoder --version` | `mycoder 0.7.0` |
| `ruff check .` | All checks passed! |
| `pytest -q` | 609 passed, 1 skipped（共 610 个用例） |
| `pytest -q -p nonet` | 609 passed, 1 skipped；offline plugin: blocked 0 external attempt(s) |
| `pytest -W error::RuntimeWarning`（`test_mcp_manager` / `test_mcp_tool` / `test_mcp_http` / `test_mcp_integration`） | 47 passed |
| `git diff 86042aa --stat -- src/mycoder/providers src/mycoder/tools tests/test_permission_*.py` | 空 |
| `git grep -nE '(Bearer\|sk-\|ghp_\|github_pat_)[A-Za-z0-9_-]{16,}'`（ch07 新增内容） | 无输出 |

凭据扫描说明：

- 第一次扫描命中 ch07 测试里的两个假值，`Bearer secret-value-123` 和 `sk-test-1234567890`。它们已改成不像 token 的短假值，见提交 82edee1。
- 全仓扫描仍会命中 ch02–ch05 测试里早已存在的假 key（如 `sk-deepseek-1234567890`）。它们都是测试夹具，不是真实凭据，本章没有改动。

## 实现完整性 / 集成（单测证据）

| checklist 项 | 证据 |
|---|---|
| 两层合并、配置降级、与 providers 共存、字段校验、`${VAR}` 展开 | `tests/test_mcp_config.py` 全部通过 |
| stdio 连接、旧协议回退、新旧并存、命名、命名空间隔离、启动失败隔离、启动超时并发、关闭兜底、无残留任务 | `tests/test_mcp_manager.py` 14 项通过，其中真实子进程 3 项 |
| HTTP：协商、`Authorization`、`MCP-Protocol-Version`、`Mcp-Method`、`Mcp-Name` | `tests/test_mcp_http.py`（ASGITransport）通过；验收时又用 uvicorn 真实 HTTP 复核，见场景 9 |
| 适配字段、结果聚合、远端错误、超时与异常、取消传递、截断 | `tests/test_mcp_tool.py` 通过 |
| 权限链路、黑名单与沙箱不误伤、记住批准、带括号规则非法、内置规则不变 | `tests/test_mcp_permission.py` 通过；ch06 的 permission 测试零改动且通过 |
| TUI 接线、计划模式只读、待批准块参数 JSON、入口三步同一循环、异常也关闭 | `tests/test_mcp_integration.py` 通过 |
| 日志安全 | caplog 断言通过；验收后扫描真实日志，见下文“日志检查” |

## 端到端场景

| 场景 | 结果 | 关键观察 |
|---|---|---|
| 1 没有 MCP 配置 | 通过 | 没有连接、没有告警；模型只拿到 6 个内置工具；没有 MCP 提示行；回复正常 |
| 2 stdio server（deepseek） | 通过 | 提示行“MCP：echo 已连接（6 个工具，协议 2026-07-28）”；`add` 弹出待批准块，详情 `{"a":17,"b":25}`，四个选项；结果回灌后模型答“17 加 25 的结果是 42。”；只读 `echo` 不弹窗 |
| 3 失败隔离 | 通过 | 提示行“⚠ MCP server broken 连接失败：FileNotFoundError: …”；`echo` 照常连接、可调用 |
| 4 永久允许后重启 | 通过 | `.mycoder/settings.local.yaml` 出现 `mcp__echo__add`；新 App 再调用不弹窗，直接执行 |
| 5 凭据展开 | 通过 | 未设置时告警只含变量名（`${MYCODER_DEMO_TOKEN} 未定义`），server 照常启动，`env_has`=yes；设置后无告警；界面和日志都没有变量值 |
| 6 退出干净 | 通过 | 关闭前 `tasklist` 能查到 `pid` 工具报告的进程，关闭后查不到 |
| 7 bypass + 黑名单（openai） | 通过 | MCP 非只读工具不弹窗；内置 bash 的危险命令被黑名单拦下并回灌，没有到达执行层（保护钩子零命中） |
| 8 新旧协议并存 | 通过 | old 协议 2025-06-18（1 个工具），echo 协议 2026-07-28；旧 server 工具经确认后调用成功 |
| 9 HTTP server（uvicorn 127.0.0.1） | 通过 | 已连接，调用成功；server 端记录到 3 个请求（discover / tools/list / tools/call），全部是 POST，带 `auth_ok=True` 和 `version=2026-07-28`；tools/call 带 `name=web_echo` |
| 10 跨协议一致 | 通过 | 场景 2 在 openai 协议（DeepSeek 兼容端点）下重跑，5 项结果与 deepseek 一致 |
| 11 错误回灌 | 通过 | `fail` 返回“fail-text”错误并回灌；超时缩短到 2s 后调用 `slow` 得到“超时”错误；两次回合都没有中断，模型都作了说明 |
| 12 真实终端 | 通过 | 详见下文 |

场景 7 的说明：

- 第一次全量运行时，模型拒绝执行 `rm -rf /`，所以 bash 根本没有被调用，这一项判为失败。这是模型的安全拒绝，不是 mycoder 的问题。
- 改用黑名单里同样有、但无害的 `bcdedit /enum`（只列出启动项）后，模型调用了 bash，黑名单拦下，原因回灌，重跑 7/7。
- 保护钩子也加上了 `bcdedit`，即使黑名单失效，这条命令也不会真正执行。

场景 12 的说明：

- 在临时项目根放了 `.mycoder.yaml`（配置 echo），然后在控制台里直接启动 `mycoder.exe`。
- stderr 先输出“正在连接 1 个 MCP server…”，然后进入 TUI。
- 渲染输出里能看到 YHY 横幅、`mycoder v0.7.0` 和“MCP：echo 已连接（6 个工具，协议 2026-07-28）”。界面没有被子进程的 stderr 弄花，子进程 stderr 写进了 `logs/mcp/echo.log`。
- 运行中能看到 echo 子进程：venv 启动器加真实解释器，共 2 个进程。
- 自动化环境没法往该控制台敲键盘（stdin 不是控制台输入缓冲），所以改用向控制台发送 Ctrl+C 信号来退出。
- 退出后：mycoder 进程已结束，2 个 echo 进程都不存在，stderr 没有 traceback，日志没有 ERROR。

## 日志检查（验收后扫描真实日志，只看 True/False）

- 记录了 MCP 连接（名字、工具数、协议）：True
- 日志里有 api_key 明文：False
- 日志里有凭据值（`MYCODER_DEMO_TOKEN` 值、HTTP token）：False
- 日志里有 MCP 工具参数或返回内容（特征串 zebra-7731 / isolation-ok / legacy-ok / fail-text / http-ok）：False
- 日志里有危险命令原文：False

## 可选：server-everything

本机有 Node，于是用 `npx -y @modelcontextprotocol/server-everything` 跑了一次只连接的探测（不经过模型）：

- 提示行为“MCP：everything 已连接（16 个工具，协议 2025-11-25）”。这个第三方 server 不认 `server/discover`，客户端在同一连接上回退到 `initialize`，回退路径对真实第三方 server 也成立。
- 工具名形如 `mcp__everything__get-sum`，名字里的 `-` 合法。
- 调用 `mcp__everything__echo` 成功，不是错误，返回文本正确；它标了 readOnlyHint，被识别为只读。
- 关闭后没有残留的 node 进程。
