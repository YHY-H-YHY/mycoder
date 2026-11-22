# mycoder

运行在终端里的全屏 AI 编程助手（ch05 版本）。

- 基于 [Textual](https://textual.textualize.io/) 的全屏界面：YHY 青色横幅、可滚动对话区、圆角输入框、状态栏
- 支持 **deepseek** 和 **openai** 两种协议，流式输出（自己解析 SSE）
- 模块化系统提示词 + 会话环境信息，稳定部分利用服务端前缀缓存；支持扩展思考（思考内容不显示）
- 多轮对话，历史只保存在内存中，退出即清空
- 回复流式期间显示纯文本，结束后渲染为 Markdown；计时显示 `Imagining… (Ns)`
- 6 个内置工具：模型可以读写、修改文件，执行命令，查找文件和搜索代码
- Agent Loop：模型自动多步调用工具直到任务完成；随时按 Esc 取消；`/plan` 先出计划、`/do` 再执行
- 状态栏显示会话累计 token 用量

## 安装

需要 Python 3.10+ 和 [uv](https://docs.astral.sh/uv/)。

```powershell
uv tool install --force .
mycoder --version
```

如果提示找不到 `mycoder`，执行一次 `uv tool update-shell`，然后**完全关闭并重新打开**终端。

## 配置

mycoder 按以下顺序查找配置文件，使用找到的第一个：

1. 当前目录下的 `mycoder.yaml`
2. `~/.mycoder/config.yaml`（Windows 上是 `C:\Users\<用户名>\.mycoder\config.yaml`）

示例（同 `config.example.yaml`）：

```yaml
providers:
  - name: deepseek
    protocol: deepseek
    api_key: sk-你的密钥
    model: deepseek-chat
    thinking: true
  - name: openai
    protocol: openai
    api_key: sk-你的密钥
    model: gpt-5-mini
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `name` | 是 | 显示名称，不能重复 |
| `protocol` | 是 | `deepseek` 或 `openai` |
| `api_key` | 是 | 明文密钥 |
| `model` | 是 | 模型名 |
| `base_url` | 否 | 不填时使用默认地址：deepseek 为 `https://api.deepseek.com`，openai 为 `https://api.openai.com/v1` |
| `thinking` | 否 | 是否开启扩展思考，默认 `false` |

> ⚠️ `api_key` 是明文保存的。不要把配置文件提交到 git；如果放在项目目录（`mycoder.yaml`），请把它加进 `.gitignore`。
> 密钥不会出现在界面、日志（`~/.mycoder/logs/mycoder.log`）或错误信息中。

## 使用

```powershell
mycoder
```

- 只配置了一个供应商时直接进入对话；配置了多个时先用 ↑↓ 选择、Enter 确认（Esc 退出）
- **Enter** 发送，**Ctrl+J** 换行
- 回复进行中不能发送新消息
- 回复进行中按 **Esc** 或 **Ctrl+C** 取消本次任务（不退出程序）
- 空闲时输入 `/exit` 或按 **Ctrl+C** 退出
- `/plan [任务]` 进入计划模式，`/do` 切回执行模式并按计划开始执行（见下文）

## 工具

模型可以调用以下工具，界面上每次调用显示为一行调用加一行结果，例如：

```
● Read(README.md)
  ⎿ 读取 12 行
```

| 界面名 | 接口名 | 作用 | 上限 |
| --- | --- | --- | --- |
| Read | `read_file` | 读取 UTF-8 文本文件，带行号；支持 offset / limit 分段 | 每次 2000 行，每行 2000 字符 |
| Write | `write_file` | 创建或整个覆盖文件，自动创建父目录 | — |
| Edit | `edit_file` | 把 `old_string` 精确替换为 `new_string`，必须唯一匹配；0 处或多处时报错且不改文件 | — |
| Bash | `bash` | 在工作目录执行命令，返回退出码、stdout、stderr | 默认超时 120 秒，最多 600 秒；输出 30000 字符 |
| Glob | `glob` | 按模式找文件，如 `**/*.py` | 100 个结果 |
| Grep | `grep` | 用正则逐行搜索文件内容，可按 glob 过滤文件名 | 100 条命中，跳过二进制和大于 5 MB 的文件 |

- 一次回复中的多个工具调用：连续的只读调用（Read / Glob / Grep）并发执行，Write / Edit / Bash 按顺序逐个执行，整体保持模型给出的顺序。
- 找文件、搜代码会自动跳过 `.git`、`.venv`、`node_modules`、`__pycache__` 等目录。
- 除 Bash 外，每个工具默认 30 秒超时。超时、参数错误、文件不存在等都作为错误结果返回给模型，不会中断对话。
- Windows 上命令在 **PowerShell** 中执行；其他系统使用 `/bin/sh`。超时、取消或退出时，会终止整个进程树。

## Agent Loop

每次提问后，mycoder 会自动循环：请求模型 → 执行它要的工具 → 把结果交回给模型 → 再请求，直到模型不再要工具、给出最终答复。计时行会显示当前是第几轮，例如 `⠋ (12s · 第 3 轮)`。

循环在以下情况停止：

| 情况 | 界面提示 |
| --- | --- |
| 模型给出不带工具调用的答复 | 无（正常结束） |
| 一次提问内已请求 50 次 | `⚠ 已达迭代上限（50 次）…`，可以发消息让它继续 |
| 你按了 Esc / Ctrl+C | `⚠ 已取消`，正在执行的命令会被终止 |
| 模型连续 3 次只请求不存在的工具 | `⚠ 模型连续请求不存在的工具，已停止` |
| 请求出错（网络、认证、服务端等） | 红色错误信息 |

停止后可以直接继续对话：已经执行过的工具及结果会保留在上下文里，被取消的工具记为“已取消”。

## Plan Mode

- `/plan` 进入计划模式，状态栏显示黄色 `PLAN`。这时模型只能用 Read / Glob / Grep 调研代码并给出分步计划，不能写文件、改文件或执行命令。
- `/plan 给项目加日志` 会切换模式并立刻把后面的文字作为问题发出。
- 看过计划后输入 `/do`，切回执行模式，mycoder 会自动发出“按计划执行”的指令，模型开始动手。
- 模式会一直保持到下一次切换。

## 系统提示与缓存

每次请求按以下顺序发送，前面越稳定越好：

1. **工具定义 + 稳定系统提示**：七个固定模块依次为 身份 → 系统约束 → 任务模式 → 动作执行 → 工具使用 → 语气风格 → 文本输出，之后预留 自定义指令 / 已激活 Skill / 长期记忆 三个位置（本版本为空，不发送）。这部分在任何会话、任何模式下都逐字节相同。
2. **环境信息**（第二条 system 消息）：工作目录、操作系统与 shell、日期、git 分支与未提交改动数、mycoder 版本、模型。**启动时采集一次**，之后整个会话不变；需要最新 git 状态时模型会自己执行命令查看。不是 git 目录时省略 git 一项。
3. **对话历史**。
4. **补充消息**（仅计划模式）：以 `<system-reminder>` 标签包裹的提醒，每次请求临时附在最后，不写进历史。计划模式下第 1、5、9… 次请求附完整提醒，其余附一句精简提醒。

DeepSeek 和 OpenAI 的缓存都是服务端自动的：请求开头与之前请求相同的部分按“缓存命中”计费（更便宜、首字更快）。因为 1–3 在会话内不变，第二次请求起通常有约 90% 的输入命中缓存。

每次请求的命中数写在日志里（`~/.mycoder/logs/mycoder.log`），形如：

```
iteration 2 usage: in=2020 out=166 cache_hit=1792
```

也可以运行验证脚本，用你的配置跑两个回合并逐次打印命中情况（在临时目录中进行，不会改动当前项目）：

```powershell
.venv\Scripts\python.exe scripts\cache_check.py                # 配置里的第一个供应商
.venv\Scripts\python.exe scripts\cache_check.py --provider openai
```

## 状态栏

左侧是供应商名和模式徽标，右侧是 `↑输入 ↓输出` 累计 token（每次请求都会重发完整历史，所以输入数会随轮次快速增长）和模型名。

> ⚠️ **当前版本没有权限确认，也不限制路径**：模型可以读写任意路径的文件、执行任意命令，并且不会先征求你的同意。请在项目目录中使用，最好在有 git 管理的目录里，留意模型要执行的命令。

> 为什么不用 Shift+Enter：大多数终端发送 Shift+Enter 时和普通 Enter 完全一样，程序无法区分；Ctrl+J 在几乎所有终端里都能可靠识别，不需要额外设置。

## 开发

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
```

文档按章节放在 `docs/chNN/`（spec / plan / task / checklist），当前为 `docs/ch05/`。
