# mycoder

运行在终端里的全屏 AI 编程助手（ch03 版本）。

- 基于 [Textual](https://textual.textualize.io/) 的全屏界面：YHY 青色横幅、可滚动对话区、圆角输入框、状态栏
- 支持 **deepseek** 和 **openai** 两种协议，流式输出（自己解析 SSE）
- 内置系统提示词；支持扩展思考（思考内容不显示）
- 多轮对话，历史只保存在内存中，退出即清空
- 回复流式期间显示纯文本，结束后渲染为 Markdown；计时显示 `Imagining… (Ns)`
- 6 个内置工具：模型可以读写、修改文件，执行命令，查找文件和搜索代码（单轮调用）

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
- 输入 `/exit` 或在任何时候按 **Ctrl+C** 退出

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

- **单轮规则**：每次提问，模型最多执行一次工具调用（可以一次请求多个工具），拿到结果后续答一次就结束。续答中如果又请求工具，不会执行，界面显示 `⚠ 单轮工具调用已达上限…`。自动多轮循环会在下一章加入。
- 找文件、搜代码会自动跳过 `.git`、`.venv`、`node_modules`、`__pycache__` 等目录。
- 除 Bash 外，每个工具默认 30 秒超时。超时、参数错误、文件不存在等都作为错误结果返回给模型，不会中断对话。
- Windows 上命令在 **PowerShell** 中执行；其他系统使用 `/bin/sh`。超时或按 Ctrl+C 退出时，会终止整个进程树。

> ⚠️ **当前版本没有权限确认，也不限制路径**：模型可以读写任意路径的文件、执行任意命令，并且不会先征求你的同意。请在项目目录中使用，最好在有 git 管理的目录里，留意模型要执行的命令。

> 为什么不用 Shift+Enter：大多数终端发送 Shift+Enter 时和普通 Enter 完全一样，程序无法区分；Ctrl+J 在几乎所有终端里都能可靠识别，不需要额外设置。

## 开发

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
```

文档按章节放在 `docs/chNN/`（spec / plan / task / checklist），当前为 `docs/ch03/`。
