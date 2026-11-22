# mycoder ch03：工具系统 验收报告

- 日期：2026-11-22
- 版本：0.3.0
- 依据：`docs/ch03/spec.md`（AC1–AC16）、`docs/ch03/checklist.md`
- 结论：**通过（带 3 项暂缓）**。checklist 共 71 项，68 项通过，3 项暂缓（原因见下文）。

## 自动化验证

| 项目 | 结果 |
| --- | --- |
| `python -m pytest -q` | 244 passed（包括 ch02 原有测试） |
| 离线运行（`HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 指向 `127.0.0.1:9`） | 全部通过 |
| `python -m ruff check src tests` | 无告警 |
| 依赖 | 没有新增厂商 SDK；协议仍只有 deepseek、openai |
| 全局命令 | 用 `uv tool install --force .` 重装后，`mycoder --version` 输出 `mycoder 0.3.0` |

## 真实接口冒烟测试（T21，DeepSeek）

- thinking 开、关两种设置下，「读 README.md 并用一句话总结」都完成了工具调用和续答，续答内容体现了文件内容。
- 第二轮追问文件里的细节时，请求带着 `reasoning_content` 和工具历史，没有出现 400。
- 「先找出所有 md 文件再逐个读取」触发了单轮上限，界面提示未执行的工具。

## 手动验收（DeepSeek，测试目录 `D:\tmp\mycoder-tools`）

| 场景 / 检查 | 结果 | 日志证据 |
| --- | --- | --- |
| 场景 1：读 → 改 → 统计行数 | 通过 | `read_file(README.md)`、`edit_file(README.md)` ×2、`bash(Get-Content README.md \| Measure-Object -Line)` |
| 场景 2：找 → 搜 → 写 | 通过 | `glob`、`grep(print)` 结果不含 `.git`；`write_file(docs\summary.md)` 自动创建了 docs 目录 |
| 场景 3：失败与恢复 | 通过 | `read_file(nothing.md) error`；`edit_file(notes.txt) error`（匹配多处，文件没变）；`bash(exit 3) ok`（非红色）；`bash(Start-Sleep 5; echo done)` 执行期间可以滚动 |
| 工作目录 / 系统 | 通过 | 回答与实际一致 |
| 追问不重复读文件（AC8） | 通过 | 只有一次 `read_file(README.md)` |
| 大文件截断（AC14） | 通过 | `read_file(big.txt)` 读了两次，第二次按截断提示分段接着读 |
| 长输出截断 | 通过 | `bash(echo ('a' * 300))` |
| 窄屏、滚动、进行中状态 | 通过 | 用户目测 |
| 执行中按 Ctrl+C | 通过 | 退出后没有残留的 PowerShell 进程 |
| 日志安全（N6） | 通过 | 日志里没有 api_key，没有文件原文；只有工具名、关键参数、耗时和成败 |

## 暂缓项

1. **手动触发续答失败（断网）**：断网时机难以把握，没有手动测。离线测试 `test_follow_up_failure_keeps_tool_results` 和 `test_write_then_follow_up_fails_then_next_turn` 已覆盖：续答失败后，工具调用和结果仍留在历史里，下一轮请求格式合法。
2. **三种配置跨协议一致（AC11）**：按用户决定，这次不测 openai 协议。openai 的请求格式和流式解析已由离线测试覆盖（两种协议用同一组 fixture）。
3. **thinking 开启时的工具流程（AC11 子项）**：T21 冒烟测试已验证 deepseek thinking 开启时没有 400；随上一项一起暂缓手动验证。

## 验收过程中发现并修复的问题

| 问题 | 修复 | 提交 |
| --- | --- | --- |
| 在输入框粘贴多行文字后按 Ctrl+Z，整个程序崩溃（Textual 开启自动换行时撤销的 bug，ch02 就已存在） | `PromptInput` 的 undo / redo 捕获异常后重新计算换行、把光标放到末尾，并加了回归测试 | `e3bfa34` |
| 模型改已有文件时用 `write_file` 把整个文件重写 | 系统提示词明确「改已有文件用 edit_file，write_file 只用于新建或整体重写」；手动复测已改用 Edit | `2ddb140` |

## 与 spec / plan 的偏差

- **思考内容写入历史**：DeepSeek 要求带工具的请求必须回传每条 assistant 消息的 `reasoning_content`，所以历史里会保存思考内容，但界面上从不显示。ch02 端到端测试里对应的断言已同步修改。
- **glob 实现**：从 `Path.glob` 改为 `os.walk` 遍历，并直接跳过 `.git`、`node_modules` 等目录，避免先钻进这些大目录再过滤。plan.md 和 task.md 已加注日期说明。
- **流式工具调用合并规则（T2）**：`name` 改为「拼接，忽略重复的相同片段」，以兼容名称被拆成多段到达的情况。task.md 已加注。

## 观察（不影响验收）

- 单轮上限触发得很频繁：模型倾向于先读再改，经常在续答里请求下一步工具，被单轮规则拦下，需要用户再说一次「改吧」。这符合本章「只做单轮」的设计，下一章加上 Agent Loop 后会自然解决。
- 模型会主动规避错误。比如遇到两处相同的 `TODO: fix`，它会带上下文分两次替换，而不是直接撞上「匹配到多处」的错误。
- 已知遗留（ch02）：`thinking: false` 时不发送任何思考参数，在默认开启思考的新模型上无法真正关闭思考。
