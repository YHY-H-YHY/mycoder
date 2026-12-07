# mycoder

运行在终端里的全屏 AI 编程助手（ch15 版本，0.15.0）。

- 基于 [Textual](https://textual.textualize.io/) 的全屏界面：YHY 青色横幅、可滚动对话区、圆角输入框、状态栏
- 支持 **deepseek** 和 **openai** 两种协议，流式输出（自己解析 SSE）
- 模块化系统提示词 + 会话环境信息，稳定部分利用服务端前缀缓存；支持扩展思考（思考内容不显示）
- 多轮对话，历史只保存在内存中，退出即清空；上下文接近上限时自动压缩，长任务不会因上下文撑满而中断
- 回复流式期间显示纯文本，结束后渲染为 Markdown；计时显示 `Imagining… (Ns)`
- 6 个内置工具：模型可以读写、修改文件，执行命令，查找文件和搜索代码
- Agent Loop：模型自动多步调用工具直到任务完成；随时按 Esc 取消；`/plan` 先出计划、`/do` 再执行
- 状态栏显示会话累计 token 用量
- 权限系统：危险命令黑名单、项目目录沙箱、allow / ask / deny 规则、四档模式（Shift+Tab 切换）、执行前确认
- MCP 客户端：按配置连接外部 MCP server（stdio / HTTP），它们的工具和内置工具一样使用，并走同一套权限
- Skill：把常用的一套提示词写成 Markdown 文件，`/名字` 一键运行，或由模型按需加载；内置 commit、review、test
- Hook：在会话、轮次、工具调用等固定时刻自动执行 shell / prompt / http 动作
- SubAgent：模型用 `Agent` 工具把子任务交给独立的子 Agent（内置 general-purpose、Explore、Plan，也可自定义角色），或 fork 出继承上下文的后台分身；后台任务完成后自动通知
- Worktree 隔离：子 Agent 或你自己在独立的 git Worktree 里工作，互不干扰
- Agent Team：主 Agent 作为 Lead 组建长期团队，队员各占一个 Worktree，通过邮箱和共享任务清单协作；支持计划审批、收工协议和只派人不动手的 Coordinator 模式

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
| `context_window` | 否 | 模型上下文窗口（token），默认 128000；不能小于 40000。见「上下文管理」 |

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
- 输入 `/exit` 或空闲时按 **Ctrl+C** 退出
- 以 `/` 开头的命令在本地执行、不发给模型，输入 `/help` 查看全部（见「斜杠命令」）；以 `/` 开头的路径（如 `/etc/hosts 是什么`）照常发给模型
- **Shift+Tab** 在 default → acceptEdits → plan → bypassPermissions 之间切换模式（空闲时）

## 斜杠命令

输入框里以 `/命令名` 开头的内容由 mycoder 在本地处理，不经过模型（`/do` 和 Skill 命令除外，它们会替你发出一段预设的提示词）。命令名不区分大小写；第一个空格后的内容是参数，内置命令中只有 `/plan` 接受参数，Skill 命令都接受参数。

| 命令 | 别名 | 作用 | 回复进行中 |
| --- | --- | --- | --- |
| `/help` | `/h` | 列出所有命令 | 可用 |
| `/status` | | 模式、本会话 token 用量、工具数、记忆条数、模型、工作目录 | 可用 |
| `/memory` | | 已加载的 MYCODER.md 路径与两级笔记文件名（不展开内容） | 可用 |
| `/permission` | | 当前权限模式 | 可用 |
| `/session` | | 会话 id 与存档路径 | 可用 |
| `/plan [任务]` | | 进入计划模式；带任务时直接发出 | 不可用 |
| `/do` | | 切回 default 并按计划开始执行 | 不可用 |
| `/compact` | | 立即压缩上下文 | 不可用 |
| `/resume` | | 恢复历史会话 | 不可用 |
| `/clear` | `/new` | 结束当前会话、开新会话（对话区与 token 清零，旧会话可用 `/resume` 找回） | 不可用 |
| `/skills` | | 列出可用的 Skill（名字、模式、来源、说明，`*` 表示已激活） | 可用 |
| `/hooks` | | 按事件分组列出已加载的 Hook（名字、事件、动作类型、`[once]`/`[async]`）及来源文件 | 可用 |
| `/worktree` | | 管理 git Worktree：`create <名字>`、`list`、`enter <名字>`、`exit [--remove] [--discard]`、`remove <名字> [--discard]`（见下文「Worktree 隔离」） | 不可用 |
| `/exit` | `/quit` | 退出（回复进行中会先取消） | 可用 |

回复进行中输入「不可用」的命令会提示「请等待当前任务完成」。未知命令提示「输入 /help 查看可用命令」；不接受参数的命令带了参数会提示「/命令 不接受参数」。

**补全菜单**：输入 `/` 后，输入框下方实时列出匹配的命令（按名称前缀，最多 8 行，超出可滚动）：

- ↑↓ 选择，**Enter** 执行高亮的命令，**Tab** 把命令名补进输入框（便于给 `/plan` 接着写任务），**Esc** 关闭菜单
- 输入空格、换行或删掉 `/` 后菜单自动关闭；没有匹配时显示「无匹配命令」

## Skill

Skill 是一份可复用的操作规程（SOP）：一个带 YAML 元信息的 Markdown 文件。每个 Skill 自动成为斜杠命令 `/名字 [参数]`（在 `/help` 和补全菜单里以 `[skill]` 结尾），回复进行中不可用。

```markdown
---
name: changelog              # 必填，小写字母开头，只含小写字母、数字、-、_
description: 根据最近的提交更新 CHANGELOG   # 必填，一句话
tools: [bash, read_file, edit_file]        # 可选：工具白名单，不写表示不限制
mode: inline                 # 可选：inline（共享，默认）或 fork（独立子对话）
context: none                # 可选，仅 fork：none（默认）/ recent（最近 3 轮）/ full（完整历史）
model: deepseek-reasoner     # 可选，仅 fork：供应商名，或当前供应商下的模型名
---
1. 运行 git log 查看……
用户补充：$ARGUMENTS
```

- **占位符**：`$ARGUMENTS` 替换为命令后的参数；`$SKILL_DIR` 替换为 Skill 所在目录。正文里没有 `$ARGUMENTS` 而你给了参数时，参数会附在正文末尾。
- **存放位置**（同名时前者覆盖后者）：项目 `.mycoder/skills/` > 用户 `~/.mycoder/skills/` > 内置。每个 Skill 可以是单个 `名字.md`，也可以是一个目录：入口 `SKILL.md`，再加模板、示例、脚本、参考文档等附带文件（模型用 `load_skill` 的 `file` 参数读取）。
- **两阶段加载**：系统提示词里只有每个 Skill 的名字和说明；模型判断你的请求匹配某个 Skill 时，会调用 `load_skill` 把完整规程加载进来。激活的规程固定出现在环境信息之后，每次请求都在，压缩上下文也不会丢；可以同时激活多个。`/clear`、`/resume` 会清空已激活的 Skill。
- **两种模式**：
  - `inline`：激活规程后在当前对话里执行，过程和结果留在主历史。
  - `fork`：开一个独立子对话执行，过程实时显示，但主历史只留下一条说明和子对话的最终摘要。
- **工具白名单**：有 Skill 激活时，模型只看到这些 Skill 白名单里的工具（并集），外加始终可用的 `load_skill`。启动时白名单里写了不存在的工具（包括没连上的 MCP 工具），mycoder 会打印错误并退出。
- **热更新**：改了 Skill 文件不用重启——下次运行时用新内容；新增或删除的文件在下次输入（或打开补全菜单）时生效，对话区会提示变化。解析失败的文件会被跳过并在启动时提示，不影响其它 Skill。
- **内置 Skill**：

  | 命令 | 模式 | 作用 |
  | --- | --- | --- |
  | `/commit [要求]` | inline | 查看改动，按约定式提交规范写提交信息并提交（不 push） |
  | `/review [范围]` | fork（完整历史） | 只读审查本次对话涉及的改动，返回按严重程度排序的问题清单 |
  | `/test [范围]` | fork（最近 3 轮） | 识别项目类型、运行测试并汇总失败原因 |

  在项目或用户目录放一个同名 Skill 即可覆盖内置版本。

## Hook

Hook 让你在 Agent 生命周期的固定时刻自动做事：拦截危险的工具调用、写完代码自动格式化、给模型补充上下文、通知外部系统。每条规则由「事件 + 条件 + 动作」组成，写在 YAML 里：

```yaml
hooks:
  - name: no-env-write              # 必填，唯一；用于日志、/hooks 和 only_once
    event: PreToolUse               # 必填
    if:                             # 可选：all_of（全部满足）或 any_of（任一满足），二选一
      all_of:
        - field: tool_name
          match: { type: exact, value: write_file }
        - field: tool_input.path
          match: { type: glob, value: "**/.env*" }
    action: { type: shell, command: "echo 不要写 .env >&2; exit 2" }
    timeout: 5s                     # 可选：默认 30s，范围 0.1s–10m
  - name: fmt
    event: PostToolUse
    async: true                     # 可选：后台执行，不等待（拦截类事件不允许）
    if: { any_of: [ { field: tool_input.path, match: { type: regex, value: "\\.py$" } } ] }
    action: { type: shell, command: "ruff format ." }
  - name: zh
    event: SessionStart
    only_once: true                 # 可选：每个会话只执行一次
    action: { type: prompt, text: 请用中文回复 }
```

- **配置文件**：项目 `.mycoder/hooks.yaml` 和用户 `~/.mycoder/hooks.yaml`，两者叠加，项目级先执行，同一文件内按书写顺序；名字重复时保留先加载的一条。写错的规则被跳过，启动时在终端和对话区给出 ⚠ 提示，不影响其它规则和启动。加载到项目级 Hook 时，对话区会提醒「已启用 N 条项目级 Hook……它们会自动执行」——打开别人的仓库前先看看它的 `hooks.yaml`。
- **事件**：

  | 层级 | 事件 | 时机 | 额外字段 |
  | --- | --- | --- | --- |
  | 会话 | `SessionStart` / `SessionResume` / `SessionEnd` | 启动及 `/clear` 后 / `/resume` 后 / 退出、`/clear`、`/resume` 时 | — |
  | 轮次 | `UserPromptSubmit`（可拦截） | 你直接输入的消息发出前 | `prompt` |
  | 轮次 | `Stop` | 一轮正常结束（出错、取消不触发） | `iterations` |
  | 消息 | `PreUserMessage` | 每次请求模型前 | `prompt`、`iteration` |
  | 工具 | `PreToolUse`（可拦截） | 参数校验之后、权限确认之前 | `tool_name`、`tool_input` |
  | 工具 | `PostToolUse` | 每个工具结果出来后（包括被拒绝的） | 另加 `tool_result`（前 2000 字）、`is_error` |
  | 系统 | `PreCompact` / `PostCompact` | 压缩开始前 / 成功后 | `trigger`，Post 另有 `before_tokens`、`after_tokens` |
  | 系统 | `Notification` | 需要你确认、或请求出错时 | `kind`（approval / error）、`detail` |

  每个 payload 都有 `event`、`session_id`、`cwd`、`mode`。
- **条件**：`field` 用点号取 payload 里的字段（如 `tool_input.command`），`match.type` 为 `exact` / `glob` / `regex`（搜索，不锚定）/ `not`（`inner` 里再写一个 match）。glob 中 `*` 不跨 `/`、`**` 跨目录，Windows 上不区分大小写。
- **动作**：
  - `shell`：用 bash 工具同一个 shell（Windows 为 PowerShell）执行 `command`，payload 以 JSON 从 stdin 传入。退出码 0 = 通过，**2 = 拦截**（stderr 作为原因），其它 = 失败。
  - `prompt`：把 `text` 作为 `<system-reminder>` 附在下一次请求里（只发一次，不进历史）。
  - `http`：向 `url` 发请求（`method` 默认 POST，可选 `headers`、`body` 模板，`{tool_name}` 这类占位符取 payload 字段；不写 body 时发送 payload JSON）。2xx 且返回 `{"decision": "block", "reason": "…"}` 表示拦截。
  - `subagent`：占位，目前只记一条日志。
- **拦截**：`PreToolUse` 被拦时工具不执行，`[hook 名字] 原因` 作为工具结果交给模型，让它换个做法；`UserPromptSubmit` 被拦时消息不会发出，对话区显示原因，原文退回输入框。第一条拦截生效后，同一事件后面的规则不再执行。
- **失败不影响主流程**：超时、命令出错、HTTP 失败都只写日志（`mycoder.log`，不含 payload 内容），Agent 照常继续。按 Esc 取消一轮时，正在执行的 Hook 会被一并终止。退出时最多等 5 秒让后台 Hook 收尾。

## SubAgent

主 Agent 可以调用 `Agent` 工具，把一个子任务交给子 Agent 独立完成，只把最终结果带回主对话，避免探索过程撑满主上下文。

- **两种路径**（同一个工具，按 `subagent_type` 区分）：
  - 写了 `subagent_type`：按角色定义启动，从**空对话**开始，只带角色的系统提示和你给的任务；
  - 不写：**Fork**，继承主 Agent 当前的完整对话、系统提示和工具列表（首个请求命中前缀缓存），总是在后台运行。
- **内置角色**：`general-purpose`（全部工具）、`Explore`（只读探索，不能写文件）、`Plan`（只读规划，计划模式）。
- **自定义角色**：Markdown + YAML frontmatter，放在项目 `.mycoder/agents/` 或用户 `~/.mycoder/agents/`；同名时 项目 > 用户 > 内置（名字不区分大小写）。写错的文件被跳过，启动时提示。

  ```markdown
  ---
  name: reviewer                 # 必填：字母开头，字母数字 - _，最长 32
  description: 只读审查改动      # 必填：主 Agent 据此选角色
  tools: [read_file, grep, glob] # 可选：白名单，不写 = 不限制
  disallowedTools: [bash]        # 可选：黑名单
  model: inherit                 # 可选：inherit（默认）/ 供应商名 / 当前供应商下的模型名
  maxTurns: 20                   # 可选：最多几轮请求，默认 50
  permissionMode: plan           # 可选：default / acceptEdits / plan / bypassPermissions / dontAsk
  background: false              # 可选：true 时总在后台运行
  ---
  你是代码审查者……（系统提示正文）
  ```
- **运行方式**：子 Agent 非交互地一直跑，直到模型不再调用工具，返回最后一条回复。它和主 Agent 共享供应商、权限规则（本会话已批准的规则对子 Agent 同样生效）、Hook；对话、Skill 激活、token 计数各自独立。
- **权限**：子 Agent 没写 `permissionMode` 时沿用主 Agent 的模式；主 Agent 在计划模式时子 Agent 一律计划模式。仍需确认的操作会弹到主界面，标题带 `[来自 SubAgent 名字]`。`dontAsk` 表示按模式本该询问的操作直接放行（黑名单、沙箱、deny 规则仍然有效）。
- **工具过滤**：子 Agent 永远拿不到 `Agent` 和任务工具（不能嵌套）；后台子 Agent 只保留基础工具（读写改、glob、grep、bash、load_skill）和 MCP 工具；再按角色的黑白名单过滤。
- **后台任务**：三种方式进入后台——模型传 `run_in_background: true`（或角色 `background: true`）、前台运行超过 120 秒（等待你审批的时间不计）、你按 **Esc** 把正在前台运行的子 Agent 转入后台（没有前台子 Agent 时 Esc 仍是取消）。任务结束时对话区出现 `⚑ 后台任务 … 已完成`，结果以 `<task-notification>` 附在下一次请求里（只发一次，不进历史）。主 Agent 可用 `TaskList` / `TaskGet` / `TaskStop` 查看和停止任务，用 `SendMessage` 给跑完的有名字的任务续派工作。退出 mycoder 时仍在运行的后台任务会被取消。
- **关闭后台**：配置文件里写 `enable_subagent_background: false`，所有子 Agent 都在前台同步运行，Fork 不可用。

## Worktree 隔离

在 git 仓库根目录启动 mycoder 时，可以用 git Worktree 给子 Agent 或你自己开一份独立的工作目录：同一个仓库、各自的分支，互不干扰。Worktree 放在 `.mycoder/worktrees/<名字>`，分支名为 `worktree-<名字>`（名字里的 `/` 换成 `+`）。不在仓库根目录时这一功能静默关闭。

- **隔离子 Agent**：在角色定义里加 `isolation: worktree`。每次调用都会基于当前 HEAD 新建一个 `agent-a<7 位十六进制>` Worktree，子 Agent 的工作目录和沙箱都收窄到这份副本，任务开头会附上 `<worktree-context>` 说明父目录与工作目录。子 Agent 结束时（完成、出错、达到轮次上限或被取消）：没有任何修改就自动删除；有未提交的修改或新的 commit 就保留，结果末尾注明 `[Worktree 保留在 <路径>，分支 <分支>]`。后台运行、Esc 转后台、SendMessage 续派都适用（续派时若已删除会用同一名字重建）。合并交给你用 git 决定。
- **`/worktree` 命令**：`create` 新建手动 Worktree（不会被自动清理）；`list` 列出全部（`*` 当前所在、`[手动]`）；`enter` 让主 Agent 切进去——之后所有工具的相对路径、沙箱、系统提示里的环境信息、MYCODER.md 与笔记都按该目录取，进程工作目录不变；`exit` 回到项目目录（系统提示与切换前逐字相同，提示词缓存不受影响），加 `--remove` 同时删除；`remove` 删除指定 Worktree。删除前会检查未提交修改和新 commit，有就拒绝，确认放弃时加 `--discard`。
- **会话恢复**：当前所在的 Worktree 记录在 `.mycoder/worktree_session.json`，下次启动自动回到那里；记录指向的目录已不存在或文件损坏时清空并提示。
- **创建后初始化**：复制 `mycoder.yaml`、`.mycoder/settings.local.yaml`；主仓库配置了 `core.hooksPath` 或有 `.husky/` 时，让 Worktree 使用同一份 hooks（只写 Worktree 自己的配置）；把 `node_modules`、`.venv`、`vendor` 链接过去而不是重新安装（Windows 无符号链接权限时改用 junction，删除 Worktree 前先拆链接，不会删到原目录）；`.worktreeinclude` 里列出的 glob（如 `*.env`）会把被 git 忽略、但运行需要的文件复制过去。
- **过期清理**：启动时和之后每小时，删除超过 24 小时、没有修改、也没有只存在于自己分支上的 commit 的 `agent-a*` Worktree；手动创建的和当前所在的从不自动删除。
- **搜索**：在项目目录里用 Glob / Grep 时自动跳过 `.mycoder/worktrees/`。
- 建议在 `.gitignore` 加入 `.mycoder/worktrees/` 和 `.mycoder/worktree_session.json`，缺少时启动会提示。

## Agent Team

主 Agent 可以作为 **Lead** 组建一支长期存在的团队：队员各自在自己的 Worktree 里工作，干完一段就空闲等待，收到新消息再在原对话里继续。需要在 git 仓库根目录启动。

- **工具**：`TeamCreate` / `TeamDelete` 建删团队；`Agent(team_name=..., name=...)` 派生队员（加 `plan_mode_required: true` 时队员先交计划、等 Lead 批准）；`TeamTaskCreate` / `TeamTaskGet` / `TeamTaskList` / `TeamTaskUpdate` 维护带依赖的共享任务清单（有团队后才对 Lead 可见）；`SendMessage` 发消息，`name` 填队员名、`lead` 或 `*`（广播），`type` 可选 `shutdown_request` / `shutdown_response` / `plan_approval_request` / `plan_approval_response`。普通子 Agent 看不到这些工具，队员不能再派生队员。
- **存储**：`~/.mycoder/teams/<团队>/` 下有 `config.json`（成员、后端、活跃状态）、`tasks.json` 和 `mailbox/<agent_id>.json`；多个进程同时读写时用锁文件互斥（重试 + 超过 10 秒的旧锁视为失效）。队员的 Worktree 是 `.mycoder/worktrees/team-<团队>+<队员>`，分支 `worktree-team-<团队>+<队员>`。
- **后端**（建团时检测一次）：在 tmux 里 → tmux 窗格；在 Windows Terminal 里（有 `WT_SESSION` 且能找到 `wt`）→ `wt split-pane` 新窗格；装了 tmux → 后台 tmux 会话；否则同进程后台任务。窗格里的队员是独立的 `mycoder --team-member` 进程，每秒看一次邮箱。
- **汇报**：队员每段工作结束时，最后一条回复作为 `[idle] 名字 (reason: available)` 写进 Lead 的邮箱；Lead 每秒收一次，对话区出现 `⚑ 收到 N 条队员消息`，内容以 `<team-update>` 附在下一次请求里；Lead 空闲时自动开始一轮处理。
- **权限**：队员一律免询问运行，沙箱收窄到自己的 Worktree（以及系统临时目录）。合并由 Lead 在项目根目录用 `git merge worktree-team-<团队>+<队员> --no-ff` 完成。
- **`/team` 命令**：`list` 列出团队；`info <团队>` 看成员、Worktree、窗格和任务数；`delete <团队> [--force]` 删除团队（结束队员、删除它们的 Worktree 与会话；有活跃成员时要加 `--force`）；`kill <队员>` 强制结束一名队员（Worktree 保留）。
- **重启后**：只加载属于当前项目的团队；窗格已不在的队员标为空闲。给同进程队员发消息时，会从它的会话存档重建对话再继续。
- **Coordinator 模式**：配置里写 `features: {coordinator_mode: true}` **并且**设置环境变量 `MYCODER_COORDINATOR_MODE=1` 才开启（启动时决定，运行中不变）。状态栏显示 `[COORDINATOR]`；主 Agent 只剩派人、团队、任务、消息和读类工具（外加 bash 用来合并），系统提示要求它按 Research → Synthesis → Implementation → Verification 推进、派完就停手。`features: {fork_teammate: true}` 时，不写 `subagent_type` 的队员继承 Lead 的对话上下文（默认是 general-purpose）。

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

- `/plan`（或 Shift+Tab 切到 plan）进入计划模式，状态栏显示黄色 `PLAN`。这时模型只能用 Read / Glob / Grep 调研代码并给出分步计划，不能写文件、改文件或执行命令。
- `/plan 给项目加日志` 会切换模式并立刻把后面的文字作为问题发出。
- 看过计划后输入 `/do`，切回 default 模式，mycoder 会自动发出“按计划执行”的指令，模型开始动手。
- 模式会一直保持到下一次切换。

## 权限系统

每个工具调用在执行前依次经过五层检查，前一层有结论就不再往下：

1. **危险命令黑名单**：格式化磁盘、递归删除根目录 / 用户目录 / 系统目录、删除卷影副本、关机等命令直接拒绝。黑名单内置，**不能通过配置或模式关闭**。
2. **项目目录沙箱**：文件工具只能访问启动目录（项目根）之内的路径；先解析 `..`、符号链接和 junction，再判断，防止绕出项目。
3. **规则**：三层配置文件里的 `deny` / `ask` / `allow` 规则合并判定，deny > ask > allow。
4. **模式**：没有规则命中时按当前模式决定放行还是询问。
5. **人工确认**：需要确认时在对话区显示待批准块，等你选择。

被拒绝的调用不会中断任务：拒绝原因作为工具结果交回模型，由它换一种做法。

### 规则

规则写法是 `工具名(模式)`，工具名为 Bash / Read / Write / Edit / Glob / Grep：

| 规则 | 含义 |
| --- | --- |
| `Bash` | 所有命令 |
| `Bash(git status)` | 正好是 `git status` |
| `Bash(git diff*)` | 以 `git diff` 开头的命令 |
| `Read(.env)` | 读取项目根下的 `.env` |
| `Edit(src/**/*.py)` | 修改 `src` 下任意层的 `.py` 文件 |

复合命令（`&&`、`||`、`;`、`|`）会拆成几段：任何一段命中 deny / ask 就按 deny / ask 处理；放行要求每一段都被 allow 规则覆盖，所以 `Bash(git *)` 不会顺带放行 `git status; Remove-Item x`。

模式前缀（与 Hook 条件同一套匹配语法）：

| 写法 | 含义 |
| --- | --- |
| `Bash(=git push)` | 精确匹配，`*` 等字符按字面处理 |
| `Bash(~^npm (run|test))` | 正则（搜索，不锚定） |
| `Bash(!git *)` | 取反：不以 `git ` 开头的命令（可嵌套，如 `!~…`） |
| `Bash(\=x)` | 反斜杠转义：以 `=`、`~`、`!` 开头的普通 glob |

没有前缀的写法和以前一样是 glob。

### 配置文件

| 层 | 位置 | 说明 |
| --- | --- | --- |
| 用户级 | `~/.mycoder/settings.yaml` | 对所有项目生效 |
| 项目级 | `<项目>/.mycoder/settings.yaml` | 可以提交到 git |
| 本地级 | `<项目>/.mycoder/settings.local.yaml` | 只在本机生效，已加入 `.gitignore`；“永久允许”写到这里 |

写法见 `settings.example.yaml`。文件格式有误时该文件（或该条规则）被忽略，启动时在对话区显示警告，不会因此放宽权限。

### 模式

| 模式 | 状态栏 | 只读工具 | 写文件 | 执行命令 |
| --- | --- | --- | --- | --- |
| default | 青色 `DEFAULT` | 放行 | 询问 | 询问 |
| acceptEdits | 绿色 `ACCEPT EDITS` | 放行 | 放行 | 询问 |
| plan | 黄色 `PLAN` | 放行 | 不提供 | 不提供 |
| bypassPermissions | 红色 `BYPASS` | 放行 | 放行 | 放行 |

启动模式取配置里的 `default_mode`（本地级 > 项目级 > 用户级），都没写时为 default。空闲时按 **Shift+Tab** 切换，切换后一直保持。bypassPermissions 下黑名单和项目目录限制依然有效。

### 待批准块

需要确认时，对话区出现黄色边框的待批准块，显示工具、完整命令或路径以及询问原因：

| 选项 | 效果 |
| --- | --- |
| 1. 允许本次 | 只放行这一次 |
| 2. 本会话允许 | 本次运行内同样的调用不再询问（退出即失效） |
| 3. 永久允许 | 写入本地级配置的 allow 列表，以后都不再询问 |
| 4. 拒绝本次 | 不执行，告诉模型被拒绝 |

↑↓ 选择、Enter 确认，或直接按数字键；按 Esc / Ctrl+C 取消整个任务。由 `ask` 规则触发的询问只提供“允许本次”和“拒绝本次”。

## MCP 客户端

mycoder 可以连接 [MCP](https://modelcontextprotocol.io/) server，把它们提供的工具加进工具集。协议由官方 Python SDK `mcp` 处理：先按 `2026-07-28` 探测，server 不支持时在同一连接上自动回退到 `initialize` 握手。

### 配置

两层，按 server 名合并，同名时项目级整体覆盖用户级：

| 层 | 位置 |
| --- | --- |
| 用户级 | `~/.mycoder/config.yaml` 里的 `mcp_servers` 段（与 providers 同一个文件） |
| 项目级 | `<项目根>/.mycoder.yaml`（可以提交到仓库） |

```yaml
mcp_servers:
  github:
    type: stdio                 # 必填：stdio 或 http
    command: npx                # stdio 必填
    args: ["-y", "@modelcontextprotocol/server-github"]
    env:
      GITHUB_TOKEN: "${GITHUB_TOKEN}"
  remote:
    type: http
    url: "https://mcp.example.com/mcp"   # http 必填
    headers:
      Authorization: "Bearer ${EXAMPLE_TOKEN}"
```

- `env` 和 `headers` 的值可以写 `${VAR}`，启动时从环境变量取值，所以密钥不用写进文件。未定义的变量按空串处理并告警。`command`、`args` 和名字不展开。
- server 名只能包含字母、数字、`_` 和 `-`。字段缺失或 `type` 非法的 server 会被跳过并告警。
- 完整示例见 `docs/ch07/mcp-servers.example.yaml`。

### 启动

- 进入界面前，mycoder 并发连接所有 server，终端显示“正在连接 N 个 MCP server…”。
- 每个 server 最多等 30 秒；连不上的只跳过它自己，不影响启动。
- 进入界面后，对话区显示每个 server 的连接结果（工具数、协议版本）和告警。
- 工具集在启动时确定，改配置后重启生效。
- stdio server 的 stderr 写入 `~/.mycoder/logs/mcp/<server>.log`。
- 退出时关闭所有连接、结束子进程，最多等 5 秒。

### 工具与权限

- **命名**：远端工具在 mycoder 里叫 `mcp__<server>__<tool>`，例如 `mcp__github__create_issue`。
- **默认询问**：每次调用都询问，待批准块显示本次调用的参数。远端声明只读（`readOnlyHint`）的工具直接放行，并且在 `/plan` 中可用。
- **规则**：可以写进 allow / ask / deny（不带括号）：
  ```yaml
  permissions:
    allow: [mcp__github__*]          # github server 的全部工具
    deny:  [mcp__github__delete_*]
  ```
- **记住批准**：“本会话允许 / 永久允许”记住的是该工具的精确名。
- **黑名单和沙箱**：只作用于内置工具，不作用于 MCP 工具。
- **超时与错误**：每次调用最多 30 秒；超时或出错时，错误原因回灌给模型，任务继续。
- **只回灌文本**：远端返回的图片等非文本内容会被丢弃。
- **日志**：MCP 调用的日志只记工具名、耗时和成败，不记参数和返回内容。

暂不支持：resources / prompts / sampling、断线重连、OAuth（请在 headers 里放静态 token）。

## 上下文管理

长会话里历史会越积越多，mycoder 分两层控制上下文大小：

1. **大工具结果落盘**：单个工具结果超过 50000 字节，或一次回复的全部工具结果合计超过 200000 字节时，完整内容保存到 `<项目>/.mycoder/sessions/<会话 id>/tool-results/`，上下文里只留前 20 行（最多 2048 字节）的预览和文件路径，模型需要时可以用 Read 分段读取。界面上的工具结果不受影响。
2. **自动摘要压缩**：每次请求前估算上下文 token 数（服务端上次报告的数量 + 新增字符 ÷ 3.5），达到 `context_window − 33000` 时，先让模型把较早的对话总结成摘要（用户请求、关键概念、文件、错误与修复、待办、当前工作、下一步等 9 节），最近至少约 10000 token、5 条消息原样保留。摘要之后附上最近读写过的 5 个文件的当前内容和可用工具清单，模型可以接着干活。

对话区会显示 `正在压缩上下文...` 和 `已压缩，token 从 X 降至 Y`。其他情况：

| 情况 | 行为 |
| --- | --- |
| 输入 `/compact` | 立即压缩（历史太短时提示「上下文较短，无需压缩」）；压缩中可按 Esc 取消，历史保持原样 |
| 请求仍报「上下文过长」 | 显示 `上下文撞墙，自动压缩中...`，紧急压缩后重试一次；仍失败则报错，可以 `/compact` 后重试 |
| 摘要请求本身太长 | 先逐组丢弃最早的对话（3 次），再每次丢弃最早的 20% |
| 自动压缩连续失败 3 次 | 本会话停用自动压缩，手动 `/compact` 成功后恢复 |

- `.mycoder/sessions/` 已加入 `.gitignore`；30 天前的会话目录在启动时自动清理（见下一节）。
- 日志只记录压缩的触发方式、前后 token、耗时和成败，以及落盘的条数和字节数，不记录摘要、工具结果或文件内容。

## 项目记忆与会话恢复

### 项目指令 MYCODER.md

在下面三个位置写 Markdown 指令（技术栈、代码规范、注意事项），启动时按优先级从高到低拼接进系统提示，排在前面的优先：

1. `<项目>/MYCODER.md`
2. `<项目>/.mycoder/MYCODER.md`
3. `~/.mycoder/MYCODER.md`（所有项目通用）

独占一行的 `@include 相对路径` 会被替换为那个文件的内容（路径相对于写这一行的文件），最多嵌套 5 层；环路、跳出项目目录（用户级是 `~/.mycoder/`）的路径、二进制文件不会加载，原位置留一条 `<!-- ... -->` 说明。指令只在启动时读一次，修改后重启生效。

### 会话存档与 /resume

每个会话的对话实时追加到 `<项目>/.mycoder/sessions/<会话 id>/conversation.jsonl`（会话 id 形如 `20261125-143022-a1b2`，每行一条消息，第一行带模型名；压缩时写一行 `{"type":"compact"}` 再写压缩后的历史）。进程崩溃最多丢掉最后一行。

输入 `/resume` 打开历史会话列表（标题、时间、模型、大小）：直接打字按标题过滤，↑↓ 选择，Enter 恢复，Esc 取消。恢复后对话区重绘之前的内容，新消息继续写进那个会话的文件。恢复时会自动跳过坏行、丢掉没有结果的工具调用；暂停超过 6 小时会提醒模型上下文可能过时；历史太长会先压缩一次。模型回复中不能 `/resume`。

30 天前的会话目录在启动时后台清理；ch08 旧格式 id（`1717000000-abc12345`）的目录不显示也不清理。

### 自动笔记（长期记忆）

一轮对话正常结束后，如果这是本会话的第 5、10、15… 轮，或者你的消息里有「记住 / 记忆 / 别忘 / remember / memo」，mycoder 会在后台让模型整理笔记，不影响你继续对话：

- 四类笔记：用户偏好、纠正反馈、项目知识、参考资料；每条一个带 frontmatter 的 Markdown 文件。
- 项目级放 `<项目>/.mycoder/memory/`，跨项目的放 `~/.mycoder/memory/`，各有一个索引 `MEMORY.md`。
- 索引（不是全文）在启动时和每次更新后放进系统提示，模型需要细节时自己读笔记文件；索引超过 25KB / 200 行时截断。
- 笔记文件可以手动编辑或删除；退出时如果还有笔记在整理，会显示「正在保存记忆…」并最多等 15 秒。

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

左侧是模式徽标（Coordinator 模式时后面跟 `[COORDINATOR]`）和 `Shift+Tab 切换` 提示，右侧是 `↑输入 ↓输出` 累计 token（每次请求都会重发完整历史，所以输入数会随轮次快速增长）和模型名。

> 为什么不用 Shift+Enter：大多数终端发送 Shift+Enter 时和普通 Enter 完全一样，程序无法区分；Ctrl+J 在几乎所有终端里都能可靠识别，不需要额外设置。

## 开发

```powershell
uv venv
uv pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check src tests
```

文档按章节放在 `docs/chNN/`（spec / plan / task / checklist），当前为 `docs/ch08/`。
