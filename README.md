<div align="center">

# mycoder

**运行在终端里的 AI 编程 Agent**

![version](https://img.shields.io/badge/version-0.15.0-blue)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![tests](https://img.shields.io/badge/tests-1475%20passed-brightgreen)
![MCP](https://img.shields.io/badge/MCP-supported-8A2BE2)

</div>

> **学习项目**：参照 Claude Code 的架构，以 Spec Coding 方式（spec → plan → task → checklist）与 AI 编程工具协作，分 15 章逐步实现。每章的设计文档和学习笔记都在 [`docs/`](docs/)。

## ✨ 特性

| 模块 | 说明 |
| --- | --- |
| **Agent Loop** | ReAct 多步工具调用、并发执行只读工具、Plan Mode、Esc 随时取消，内置停止条件保证一定会结束 |
| **工具** | 读、写、编辑文件，执行命令，查找文件，搜索代码；带 JSON Schema 参数校验和分级超时 |
| **权限** | 黑名单 → 目录沙箱 → allow / ask / deny 规则 → 四档模式，危险操作执行前确认 |
| **MCP** | 连接 stdio / HTTP 的 MCP server，外部工具和内置工具走同一套权限 |
| **上下文** | token 估算、大结果落盘、自动摘要压缩；模块化系统提示，利用前缀缓存 |
| **多 Agent** | SubAgent、fork 后台任务、Git Worktree 隔离、Agent Team（信箱通信 + 计划审批） |
| **扩展** | 斜杠命令、Skill、Hook、项目记忆（`MYCODER.md`）、会话存档与 `/resume` |
| **模型** | DeepSeek / OpenAI 协议，自行解析 SSE 流式输出 |

## 🚀 快速开始

需要 Python 3.10+ 和 [uv](https://docs.astral.sh/uv/)。

```bash
uv tool install --force .
```

在 `~/.mycoder/config.yaml` 中填入模型配置（参考 [`config.example.yaml`](config.example.yaml)）：

```yaml
providers:
  - name: deepseek
    protocol: deepseek
    api_key: sk-你的密钥
    model: deepseek-chat
```

在项目目录里运行：

```bash
mycoder
```

**Enter** 发送，**Ctrl+J** 换行，**Shift+Tab** 切换权限模式，`/help` 查看全部命令。

## 🧱 架构

```text
Textual TUI ── 输入 / 审批 / 渲染
     │
Agent Loop ── 系统提示 + 上下文管理 ── Provider（DeepSeek / OpenAI，SSE）
     │
权限引擎 ── 黑名单 → 沙箱 → 规则 → 模式
     │
工具注册表 ── 内置工具 │ MCP 工具 │ Agent 工具（SubAgent / Team）
```

## 📦 版本历程

| 版本 | 内容 | 版本 | 内容 |
| --- | --- | --- | --- |
| 0.1 | 基础对话、配置、SSE | 0.9 | 项目记忆与会话恢复 |
| 0.2 | 全屏 TUI | 0.10 | 斜杠命令 |
| 0.3 | 工具系统 | 0.11 | Skill |
| 0.4 | Agent Loop、Plan Mode | 0.12 | Hook |
| 0.5 | 系统提示与前缀缓存 | 0.13 | SubAgent |
| 0.6 | 权限系统 | 0.14 | Worktree 隔离 |
| 0.7 | MCP 客户端 | 0.15 | Agent Team |
| 0.8 | 上下文管理 | | |

## 🧪 测试

```bash
uv pip install -e ".[dev]"
python -m pytest -q        # 1475 passed, 1 skipped
```

`scripts/acceptance/` 是接真实模型的验收脚本，比如 [`mcp_real/`](scripts/acceptance/mcp_real/) 接入了 time、fetch、git、sequential-thinking 4 个真实 MCP server，端到端测试 16/16 通过。

## 📚 文档

- [完整使用手册](docs/USAGE.md)：所有命令、配置项和功能细节
- [`docs/chNN/`](docs/)：每章的 spec、plan、task、checklist 和学习笔记

## 🙏 致谢

架构参考 [Claude Code](https://github.com/anthropics/claude-code)。
