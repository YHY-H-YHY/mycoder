# 验收脚本

各章端到端验收用的脚本，不属于 pytest 测试套件。

- 会调用真实模型接口：读取 `~/.mycoder/config.yaml` 里的第一个 provider，产生少量 token 费用。
- 每个场景都用临时项目目录。ch06、ch07 的权限配置和 MCP 用户级配置用隔离的临时 home，不读写真实的 `~/.mycoder/settings.yaml`。
- 只打印 PASS/FAIL 和必要的摘要，不打印文件内容、提示词、凭据或 api_key。
- 截图、报告等输出写在脚本所在目录，已被 `.gitignore` 忽略。

在仓库根目录、用 venv 的 Python 运行：

```bat
set PYTHONIOENCODING=utf-8
.venv\Scripts\python.exe scripts\acceptance\ch07\ui_smoke.py          :: 全部场景
.venv\Scripts\python.exe scripts\acceptance\ch07\ui_smoke.py s9       :: 只跑一个场景
```

| 目录 | 内容 |
|---|---|
| `ch05/` | `ui_smoke.py`：系统提示与环境信息的 TUI 场景；`compare.py`：新旧系统提示的效果对比；`env_probe.py`：环境信息探测；`nonet.py`：断网 pytest 插件 |
| `ch06/` | `ui_smoke.py`：权限系统场景（模式切换、待批准块、黑名单、沙箱、永久允许）。危险命令另有一层保护钩子，绝不会真正执行 |
| `ch07/` | `ui_smoke.py`：MCP 场景 1–11；`http_server.py`：场景 9 用的本地 HTTP MCP server；`everything_probe.py`：可选的 server-everything 连接探测（需要 Node）；`send_ctrl_c.py`、`echo_pids.ps1`：场景 12 真实终端里的退出和残留进程检查 |
| `ch08/` | `ui_smoke.py`：上下文管理场景 e1（小窗口自动压缩）、e2（大工具结果落盘）、e3（`/compact` 与未知命令）、e4（非法 `context_window` 启动报错），最后扫描日志 |
| `ch09/` | `e2e.py`：项目记忆与会话持久化场景 E1–E9（冷启动存档、MYCODER.md 分层与 @include、工具记录、自动笔记、`/resume` 恢复、记忆注入、坏行与崩溃尾行、过期清理），用户级目录隔离 |
| `ch10/` | `e2e.py`：斜杠命令场景 E1–E8（纯本地命令、补全菜单、`/plan` `/do`、`/review`、回复中的命令、`/clear` 后 `/resume`、未知命令与多余参数、命令名冲突阻止真实 cli 启动） |
| `ch11/` | `e2e.py`：Skill 场景 E1–E8（目录与 `/skills`、模型主动 `load_skill`、`/commit` inline 真实提交、`/review` fork full、`/test` fork recent、热更新增删改、`/clear` 清空激活、白名单未知工具阻止真实 cli 启动）+ 日志脱敏检查 |
| `ch12/` | `e2e.py`：Hook 场景 E1–E8（PreToolUse shell 拦截 write_file 及退出码 0 放行、SessionStart prompt 只进第一次请求、PostToolUse async shell 不阻塞、UserPromptSubmit 拦截后原文退回、Stop / PreToolUse http 走本地服务、坏配置在 `cli.run` 中只警告不中止、`/hooks` 两个来源、`/clear` 后 only_once 重置）+ 日志脱敏检查 |
| `ch13/` | `e2e.py`：SubAgent 场景 E1–E6（Explore 子 Agent 只读调查、`run_in_background` 与 `<task-notification>`、Fork 前缀一致与缓存命中、dontAsk 角色与 `[来自 SubAgent …]` 审批、TaskList / TaskGet / SendMessage 续派、日志检查） |
| `ch14/` | `e2e.py`：Worktree 隔离场景 E1–E6（在临时 git 仓库中：`isolation: worktree` 角色改文件后主目录不变、Worktree 保留并注明；只读任务后 Worktree 自动删除；`/worktree create / list / remove`；`exit --remove` 变更保护与 `--discard`；主 Agent `enter` 后相对路径落在 Worktree、`exit` 后恢复；非法名字被拒）+ 日志检查 |
| `ch15/` | `e2e.py`：Agent Team 场景 E1–E8（临时 git 仓库里：TeamCreate + 同进程队员在自己的 Worktree 写文件并提交、Lead 自动收到 idle 通知；Lead 合并分支；plan_mode_required 队员提交计划→Lead 批准→default 模式执行；shutdown_request / response 离队、Worktree 保留；模拟 `wt split-pane` 启动独立队员进程、pid 文件与 `/team kill`；Coordinator 徽标与无写工具；`/team list / info / delete --force` 清理），+ 日志检查 |

断网跑全量测试：

```bat
set PYTHONPATH=scripts\acceptance\ch05
.venv\Scripts\python.exe -m pytest -q -p nonet
```
