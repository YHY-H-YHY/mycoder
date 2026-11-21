# mycoder

运行在终端里的全屏 AI 编程助手（ch02 版本）。

- 基于 [Textual](https://textual.textualize.io/) 的全屏界面：YHY 青色横幅、可滚动对话区、圆角输入框、状态栏
- 支持 **deepseek** 和 **openai** 两种协议，流式输出（自己解析 SSE）
- 内置系统提示词；支持扩展思考（思考内容不显示）
- 多轮对话，历史只保存在内存中，退出即清空
- 回复流式期间显示纯文本，结束后渲染为 Markdown；计时显示 `Imagining… (Ns)`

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
- **Enter** 发送，**Alt+Enter** 换行
- 回复进行中不能发送新消息
- 输入 `/exit` 或在任何时候按 **Ctrl+C** 退出

### Windows Terminal：解除 Alt+Enter 全屏绑定

Windows Terminal 默认把 Alt+Enter 绑定为「切换全屏」，会导致 mycoder 收不到这个按键。解除方法：

1. 打开 Windows Terminal 设置（`Ctrl+,`）→ 左下角「打开 JSON 文件」
2. 在 `actions`（旧版本叫 `keybindings`）数组中加入：

   ```json
   { "command": "unbound", "keys": "alt+enter" }
   ```

3. 保存后即可在 mycoder 中用 Alt+Enter 换行

## 开发

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
```

文档按章节放在 `docs/chNN/`（spec / plan / task / checklist），当前为 `docs/ch02/`。
