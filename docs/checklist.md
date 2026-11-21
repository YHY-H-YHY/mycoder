# mycoder 阶段一：流式多轮对话 Checklist

> 每一项都通过运行程序或观察行为来验证，只看系统行为，不看代码细节。
> 标记说明：【自动】= 跑测试即可验证；【手动】= 需要真实终端和真实 api_key。
> 括号里的 ACx 指向 spec.md 中的验收标准。

## 准备

- 已安装：`pipx install .`（或 `uv tool install .`）
- `~/.mycoder/config.yaml` 中有两个条目：`deepseek`（protocol deepseek，model deepseek-chat，`api_key: ${DEEPSEEK_API_KEY}`，thinking: true）和 `openai`（protocol openai，推理模型，`api_key: ${OPENAI_API_KEY}`）；`default: deepseek`
- 环境变量 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY` 已设置
- 每项测试开始前，记下 `~/.mycoder/config.yaml` 的修改时间，以便检查配置是否被改动
- Windows Terminal 中已解除 Alt+Enter 的全屏绑定

---

## 编译、测试与依赖

- [ ] 全部自动化测试通过（验证：`pytest -q`，结果为 0 failed）【自动】
- [ ] lint 没有报错（验证：`ruff check src tests`）【自动】
- [ ] 离线环境下测试全部通过（AC29）（验证：断开网络，在 PowerShell 中执行 `Remove-Item Env:DEEPSEEK_API_KEY, Env:OPENAI_API_KEY -ErrorAction SilentlyContinue`，然后 `pytest -q`，结果为 0 failed）【自动】
- [ ] 依赖中没有厂商 SDK 或多后端统一库（AC24）（验证：查看 `pyproject.toml` 的 dependencies，在全新虚拟环境中安装后执行 `pip list`，其中没有 openai、anthropic、litellm、langchain 等包）【自动】
- [ ] 安装后在任意目录都能启动（AC28）（验证：`cd $env:TEMP`，执行 `mycoder --help` 能输出用法；执行 `mycoder` 能进入对话界面）【手动】

## 配置与启动

- [ ] 合法配置能正常启动（AC1）（验证：执行 `mycoder`，欢迎信息中显示 `deepseek`、`deepseek-chat`、thinking 开）【手动】
- [ ] 配置文件不存在时，给出提示和示例配置后退出（AC2）（验证：临时重命名 config.yaml 后执行 `mycoder`，提示中包含文件路径和示例配置；执行 `echo $LASTEXITCODE`，结果不为 0）【手动 + 自动】
- [ ] YAML 语法错误时指明问题（AC2）（验证：在配置中故意少写一个冒号，提示中包含「YAML 格式错误」和行号，退出码不为 0）【手动 + 自动】
- [ ] 缺少 model 时指明是哪个条目（AC2）（验证：删除 openai 条目的 model 字段，提示中包含 `openai` 和 `model`，退出码不为 0）【自动】
- [ ] protocol 非法时列出可选值（AC2）（验证：把 protocol 改成 `foo`，提示中包含 `foo` 和 `deepseek, openai`，退出码不为 0）【自动】
- [ ] name 重复时报错（AC2）（验证：两个条目都叫 deepseek，提示中包含「重复」，退出码不为 0）【自动】
- [ ] default 指向不存在的条目时报错（AC2）（验证：`default: nope`，提示中包含 `nope` 和可用名称，退出码不为 0）【自动】
- [ ] 引用的环境变量未设置时报错（AC2）（验证：执行 `Remove-Item Env:DEEPSEEK_API_KEY` 后启动，提示中包含 `DEEPSEEK_API_KEY`，退出码不为 0）【手动 + 自动】
- [ ] 用环境变量配置的 api_key 能认证成功（AC3）（验证：设置环境变量后启动并发送「你好」，能收到正常回复）【手动】
- [ ] `--provider` 能覆盖 default（AC4）（验证：`mycoder --provider openai` 的欢迎信息中显示 openai）【手动 + 自动】
- [ ] `--provider` 指定的名称不存在时，报错并列出可用名称（AC4）（验证：`mycoder --provider nope`，输出中包含 `deepseek` 和 `openai`，退出码不为 0）【自动】

## 输入与输出

- [ ] Enter 发送，Alt+Enter 换行（AC5）（验证：输入 `第一行`，按 Alt+Enter，输入 `第二行`，按 Alt+Enter，输入 `第三行`，按 Enter → 输入区显示三行；模型回复说明它收到了三行内容）【手动 + 自动】
- [ ] 上方向键能调出上一条输入（AC5）（验证：发送「abc」后，按 ↑，输入行显示「abc」）【手动 + 自动】
- [ ] 空输入不会发出请求（AC5）（验证：直接按 Enter，以及输入几个空格后按 Enter → 没有等待指示，也没有回复）【手动 + 自动】
- [ ] 回复逐步出现（AC6）（验证：问「用 500 字介绍 Python 的历史」，文字在生成过程中陆续出现，不是最后一次性出现）【手动】
- [ ] Markdown 被格式化显示（AC6）（验证：问「写一个 Python 快速排序，并用列表说明步骤」，代码块有高亮或边框，列表有项目符号或编号，看不到原始的 ``` 和 `-` 标记）【手动】
- [ ] 第一段内容到达前有等待指示（AC6）（验证：发送消息后到第一个字出现之前，屏幕上有动态的「等待回复…」或「思考中…」）【手动】
- [ ] 长回复不会刷屏、不会重复（验证：问一个回答超过一屏的问题，滚动终端查看，没有重复的段落，也没有残缺的画面）【手动】
- [ ] 能记住上下文（AC7）（验证：第一轮发送「我叫小明」，第二轮问「我叫什么」，回答中包含「小明」）【手动 + 自动】

## 扩展思考

- [ ] DeepSeek 能实时显示思考过程，正文开始后收起（AC8）（验证：使用 deepseek 且 thinking 开启，问「9.11 和 9.9 哪个大」，先逐步出现灰色的思考文字；正文开始后，思考部分变成一行「✻ 已思考 N 秒」）【手动】
- [ ] OpenAI 推理模型显示思考计时（AC9）（验证：`/provider openai`，然后 `/thinking on`，问一个需要推理的问题，屏幕上出现「思考中… N 秒」且秒数在增加；正文出现后显示「✻ 已思考 N 秒」）【手动】
- [ ] thinking 关闭时没有任何思考相关的显示（AC10）（验证：`/thinking off` 后提问，没有「思考中」和「已思考」）【手动】
- [ ] thinking 关闭时，请求中不含开启思考的参数（AC10）（验证：离线测试检查两种协议在 thinking 关闭时发出的请求体，里面没有思考相关字段）【自动】
- [ ] 思考内容不会回传给模型（F5）（验证：离线测试检查第二轮的请求体，其中助手消息只有正文，没有思考文本）【自动】

## 斜杠命令

- [ ] `/provider` 列出所有供应商，并标出当前项（AC11）（验证：输出中有 deepseek 和 openai 两行，包含协议和模型，api_key 显示为 `sk-****xxxx` 形式，当前项有标记）【手动 + 自动】
- [ ] `/provider <name>` 切换后保留历史（AC11）（验证：在 deepseek 下说「我叫小明」，`/provider openai`，问「我叫什么」，回答中包含「小明」）【手动 + 自动】
- [ ] `/provider nope` 报错（AC11）（验证：提示不存在并列出可用名称，当前供应商不变）【自动】
- [ ] `/thinking off` 只在本次运行中生效（AC12）（验证：执行 `/thinking off` 后提问，没有思考显示；退出后 config.yaml 的修改时间和内容都没有变化；重新启动后 thinking 恢复为配置中的值）【手动 + 自动】
- [ ] `/thinking` 不带参数时显示当前状态（AC12）（验证：输出「thinking：开」或「thinking：关」）【自动】
- [ ] `/clear` 开始一个新会话（AC13）（验证：说「我叫小明」，`/clear`，问「我叫什么」，答不出「小明」；`~/.mycoder/sessions/` 中旧文件仍在，并且多了一个新文件）【手动 + 自动】
- [ ] `/help` 列出所有命令和快捷键（AC14）（验证：输出中有 /provider、/thinking、/clear、/help、/exit，以及 Alt+Enter 换行）【自动】
- [ ] 输入未知命令时有提示（AC14）（验证：`/foo` 提示命令不存在并建议使用 /help，不会发给模型）【自动】
- [ ] `/exit` 能退出（AC14）（验证：输入 `/exit` 后回到 shell）【手动 + 自动】

## 会话保存与恢复

- [ ] `--continue` 能恢复上一次会话（AC15）（验证：聊两轮，其中一轮是「我叫小明」，然后 `/exit`；执行 `mycoder --continue`，屏幕上重新显示之前的两轮对话，思考部分只显示「已思考 N 秒」；接着问「我叫什么」，回答中包含「小明」）【手动 + 自动】
- [ ] `--resume` 能列出并选择会话（AC16）（验证：准备 3 个会话，执行 `mycoder --resume`，列出 3 行，每行包含时间、供应商和第一条消息的摘要；按 ↓ 再按 Enter，恢复的是第 2 条）【手动 + 自动】
- [ ] 在 `--resume` 中按 Esc 会开始新会话（AC16）（验证：Esc 之后进入空白的新会话）【手动 + 自动】
- [ ] 没有可恢复的会话时会提示（AC17）（验证：清空 sessions 目录后执行 `mycoder --continue`，提示「没有可恢复的会话」，然后进入新会话）【自动】
- [ ] `--continue` 和 `--resume` 不能同时使用（AC17）（验证：`mycoder --continue --resume` 报错，退出码不为 0）【自动】
- [ ] 恢复的会话所用的供应商已被删除时，改用 default（AC18）（验证：在一个使用 openai 的会话结束后，从配置中删除 openai 条目，执行 `--continue`，提示供应商已不在配置中，欢迎信息中显示 deepseek）【自动】
- [ ] `--continue --provider` 以参数为准（AC18）（验证：恢复一个 deepseek 会话时加上 `--provider openai`，欢迎信息中显示 openai）【自动】
- [ ] 会话文件损坏时程序不崩溃（AC27）（验证：用记事本把最新的会话文件改成 `{broken`；`mycoder --resume` 的列表中没有它，并提示跳过了该文件；`mycoder --continue` 恢复的是第二新的会话）【手动 + 自动】
- [ ] 保存会话时被强制终止也不会损坏已有文件（N6）（验证：离线测试检查保存过程只会产生临时文件，最终通过原子替换写入；手动检查：回复结束瞬间在任务管理器中结束进程，之后 `--continue` 仍能正常恢复）【自动 + 手动】

## 中断与错误

- [ ] 正文输出过程中按 Ctrl+C 会立即停止（AC19）（验证：问一个长问题，在输出过程中按 Ctrl+C，输出立即停止并显示「（已中断）」，程序没有退出；打开最新的会话文件，最后一条助手消息是已经输出的那部分内容，并带有中断标记）【手动 + 自动】
- [ ] 思考阶段按 Ctrl+C 时，这一轮不写入历史（AC19）（验证：使用 deepseek 并开启 thinking，在思考文字出现、正文出现之前按 Ctrl+C，会话文件中没有这一轮的用户消息）【手动 + 自动】
- [ ] 空闲时按 Ctrl+C 只清空输入行（AC20）（验证：输入「abc」后按 Ctrl+C，输入行被清空，程序没有退出）【手动 + 自动】
- [ ] Ctrl+D 能退出（AC20）（验证：在空输入行按 Ctrl+D，回到 shell）【手动 + 自动】
- [ ] 错误的 api_key 显示认证失败（AC21）（验证：把环境变量改成 `sk-wrong` 后启动并发送消息，提示「认证失败」和检查 api_key 的建议；把环境变量改回正确的值后重启，再发送消息能正常回复）【手动 + 自动】
- [ ] 不存在的模型显示模型或地址不存在（AC21）（验证：把 model 改成 `no-such-model`，发送消息，提示「模型或地址不存在」）【手动 + 自动】
- [ ] 不可达的地址显示网络不可达（AC21）（验证：把 base_url 改成 `http://127.0.0.1:9`，发送消息，提示「网络不可达」）【手动 + 自动】
- [ ] 出错后会话仍然可用，失败的那一轮不写入历史（AC21）（验证：在上面任一错误出现后，用 `/provider` 切换到正常的供应商，再发送消息能正常回复；会话文件中没有失败的那一轮）【手动 + 自动】
- [ ] 限流、服务端错误、回复中途断开分别有对应的提示（AC22）（验证：用离线模拟响应依次返回 429、500，以及一个没有结束标记的流，界面上分别显示「请求被限流」「服务端错误」「回复中途断开」，历史中都没有失败的那一轮）【自动】

## 集成

- [ ] 新增一个协议不需要改动上层代码（AC23）（验证：离线测试中登记一个自定义格式的模拟协议，配置中使用它，通过完整的启动流程完成一轮流式对话；`git status` 显示 `src/` 下没有改动）【自动】
- [ ] 每个内置协议都能被配置选用（验证：配置中 protocol 为 deepseek 和 openai 时都能启动，并能各完成一轮对话）【手动】
- [ ] 切换供应商时，界面、会话和命令都不需要知道具体是哪个后端（验证：在同一次运行中交替使用 deepseek 和 openai 各聊一轮，流式显示、保存、中断的行为都一样）【手动】

## 密钥安全

- [ ] 日志和会话文件中没有 api_key 明文（AC25）（验证：跑完本清单所有场景后，在 PowerShell 中执行 `Select-String -Path "$HOME\.mycoder\logs\*","$HOME\.mycoder\sessions\*" -Pattern $env:DEEPSEEK_API_KEY,$env:OPENAI_API_KEY -SimpleMatch`，没有匹配）【手动 + 自动】
- [ ] 屏幕上不出现 api_key 明文（N4）（验证：执行 `/provider`、制造认证失败、执行 `/help`，屏幕上只出现掩码）【手动】

## 平台兼容

- [ ] Windows Terminal + PowerShell 中流式输出、多轮对话和中断都正常（AC26）（验证：在 Windows Terminal 中完整跑一遍 AC6、AC7、AC19 对应的条目）【手动】
- [ ] 中文能正常输入和显示（AC26）（验证：用中文输入法输入「你好，世界」，光标位置正确，回退键能一次删除一个汉字；回复中的中文不乱码，表格和代码块的对齐不错位）【手动】
- [ ] Python 3.10 下能运行（N5）（验证：用 Python 3.10 新建虚拟环境，`pip install -e ".[dev]"` 后执行 `pytest -q`，全部通过）【自动】

---

## 端到端场景

- [ ] **场景 1：第一次使用到恢复会话**（验证：
  1. 没有配置文件时执行 `mycoder` → 看到示例配置，退出
  2. 按示例写好配置，执行 `mycoder` → 欢迎信息中显示 deepseek
  3. 发送「我叫小明，帮我写一个 Python 的 hello world」→ 先看到思考过程，然后收起；代码块被格式化显示
  4. 问「我叫什么」→ 回答中包含「小明」
  5. 按 Ctrl+D 退出 → 执行 `mycoder --continue`，之前的对话被完整回放
  6. 问「刚才那段代码改成打印我的名字」→ 回答中的代码包含「小明」）【手动】

- [ ] **场景 2：会话中切换后端和思考模式**（验证：
  1. 在 deepseek 下聊一轮
  2. 执行 `/provider` → 看到列表和掩码
  3. 执行 `/provider openai` → 提示已切换，并显示 thinking 状态
  4. 提问 → 回答能基于之前的上下文
  5. 执行 `/thinking off` 后提问 → 没有思考显示
  6. 执行 `/provider deepseek` → thinking 恢复为 deepseek 配置中的值（开）
  7. 退出后执行 `mycoder --continue` → 使用的是 deepseek）【手动】

- [ ] **场景 3：异常路径**（验证：
  1. 提一个长问题，输出到一半按 Ctrl+C → 显示「（已中断）」，程序仍可用
  2. 执行 `/provider` 切换到一个 api_key 错误的条目并发送消息 → 提示认证失败
  3. 切回正常的供应商，问「你刚才回答到哪了」→ 模型能看到被中断的那部分回复，看不到失败的那一轮
  4. 把最新的会话文件改坏，执行 `mycoder --resume` → 列表中跳过该文件并给出提示，选择其他会话能正常恢复）【手动】

- [ ] **场景 4：离线全流程**（验证：离线测试通过完整的启动入口，用模拟后端完成「启动 → 发送消息 → 收到流式回复 → 保存 → `--continue` 恢复 → 再发送一轮」，最终会话文件中有两轮完整对话）【自动】
