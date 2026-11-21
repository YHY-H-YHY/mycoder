# mycoder

命令行 AI 编程助手。当前为阶段一：在终端里与大模型进行流式多轮对话，支持 DeepSeek 和 OpenAI（及 OpenAI 兼容服务），支持扩展思考，会话自动保存。

需要 Python 3.10 及以上。

## 安装

```powershell
# 作为全局命令安装（任选其一）
pipx install .
uv tool install .

# 开发模式
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

安装后在任意目录输入 `mycoder` 即可启动。

## 配置

把项目里的 `config.example.yaml` 复制到 `~/.mycoder/config.yaml`（Windows 上是 `C:\Users\<你>\.mycoder\config.yaml`），按需修改：

```yaml
default: deepseek
providers:
  - name: deepseek
    protocol: deepseek
    model: deepseek-chat
    base_url: https://api.deepseek.com
    api_key: ${DEEPSEEK_API_KEY}
    thinking: true
  - name: openai
    protocol: openai
    model: gpt-5-mini
    base_url: https://api.openai.com/v1
    api_key: ${OPENAI_API_KEY}
```

| 字段 | 说明 |
|------|------|
| `name` | 供应商标识，唯一 |
| `protocol` | `deepseek` 或 `openai`，决定请求格式 |
| `model` | 模型名 |
| `base_url` | 请求地址，可指向任意 OpenAI 兼容服务 |
| `api_key` | 明文，或写成 `${环境变量名}` 从环境变量读取（推荐） |
| `thinking` | 是否开启扩展思考，可选，默认 `false` |

`default` 指定启动时使用的供应商。

注意：
- DeepSeek 请使用 `deepseek-chat`，由 `thinking` 字段控制是否思考；`deepseek-reasoner` 无论开关如何都会思考。
- OpenAI 开启 thinking 时发送 `reasoning_effort: medium`，需使用推理模型；OpenAI 不返回思考内容，界面只显示「思考中…」计时。

## 使用

```
mycoder                     # 新会话，使用 default 供应商
mycoder --provider openai   # 临时指定供应商
mycoder --continue          # 恢复最近一次会话
mycoder --resume            # 从最近 20 个会话中选择一个恢复
```

### 斜杠命令

| 命令 | 说明 |
|------|------|
| `/provider` | 列出所有供应商（api_key 显示为掩码），标出当前项 |
| `/provider <name>` | 切换供应商，保留对话历史；thinking 恢复为该供应商的配置值 |
| `/thinking [on\|off]` | 查看或开关扩展思考，仅本次运行有效，不修改配置文件 |
| `/clear` | 清空对话，开始新会话（旧会话文件保留） |
| `/help` | 显示命令和快捷键 |
| `/exit` | 退出 |

### 快捷键

| 按键 | 作用 |
|------|------|
| Enter | 发送 |
| Alt+Enter | 换行（多行输入） |
| ↑ / ↓ | 浏览本次运行的输入历史 |
| Ctrl+C | 生成中：立即中断；空闲：清空输入行 |
| Ctrl+D | 退出 |

### Windows Terminal：解除 Alt+Enter 的全屏绑定

Windows Terminal 默认把 Alt+Enter 绑定为「切换全屏」，按键不会传到 mycoder。解除方法（任选其一）：

1. 打开 设置 → 操作，找到「切换全屏」，删除其中的 `Alt+Enter` 快捷键并保存；或
2. 打开 settings.json，在 `actions`（旧版为 `keybindings`）数组中加入：
   ```json
   { "command": "unbound", "keys": "alt+enter" }
   ```

## 数据位置

| 路径 | 内容 |
|------|------|
| `~/.mycoder/config.yaml` | 配置 |
| `~/.mycoder/sessions/` | 会话文件（每个会话一个 JSON，不含 api_key） |
| `~/.mycoder/logs/mycoder.log` | 日志（api_key 已脱敏） |

## 开发

```powershell
pytest -q                 # 全部测试，离线运行，不需要 api_key
ruff check src tests
```

新增一种后端协议：在 `src/mycoder/providers/` 下实现 `Provider` 子类，并在 `providers/__init__.py` 中 `register_protocol("<名称>", <类>)`，界面、会话和命令部分无需改动。

设计文档见 `docs/`（spec → plan → task → checklist）。
