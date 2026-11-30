# ch14 Worktree 隔离 验收报告

日期：2026-11-30　版本：0.14.0　环境：Windows，venv，git 2.55，真实模型 deepseek（`thinking=False`）

## 汇总

| 项目 | 结果 |
|---|---|
| `pytest -q` | **1369 passed, 1 skipped**（ch13 结束时 1262） |
| `pytest -q -p nonet`（断网） | 1369 passed, 1 skipped，拦截外部访问 0 次 |
| `ruff check src tests scripts` | All checks passed |
| `mycoder --version` | `mycoder 0.14.0` |
| 真机 e2e `scripts/acceptance/ch14/e2e.py` | **21/21 PASS**（约 30 秒） |
| checklist | C1–C41、E1–E6 全部通过（47/47） |

跳过的 1 个仍是 ch06 的符号链接用例（本机无权创建符号链接）。本机同样没有符号链接权限，所以 `node_modules` 链接在测试和真机里走的都是 junction 回退路径。

新增测试文件（大多直接操作真实的临时 git 仓库）：

| 文件 | 用例函数 | 内容 |
|---|---|---|
| `test_worktree_slug.py` | 4 | 6 种合法名、13 种非法名及原因、扁平名、只导入 `mycoder.worktree` 时不加载 textual |
| `test_worktree_git.py` | 6 | 子进程环境、stdin 关闭、纯文件读取 HEAD（含 packed-refs）、变更检测 6 种情况、独有 commit |
| `test_worktree_setup.py` | 7 | 本地配置复制且不覆盖、husky / `core.hooksPath` 两种 hooks（主仓库配置不变）、无 hooks、大目录链接与拆除、`.worktreeinclude`、某一步失败只记警告 |
| `test_worktree_manager.py` | 17 | 构造（仓库根 / 子目录 / 非 git）、创建与重名、坏基准、快速恢复不起 git、元信息缺失、进入 / 退出、退出删除保护、删除与当前会话、链接目标保留、自动清理三种结果、会话文件恢复 / 失效 / 损坏 / 原子写、`.gitignore` 检查 |
| `test_worktree_sweep.py` | 4 | 三层过滤（6 个 Worktree 只删 1 个）、合并到 main 的 commit、出错跳过、临时名格式 |
| `test_permission_scoped.py` | 4 | cwd 基准、沙箱视图、规则按视图内相对路径匹配、永久允许写回主项目并共享 |
| `test_workspace.py` | 5 | 每个目录只采集一次、`put` 优先、主 Agent 进出后系统提示逐字相同且工具列表不变、glob 跳过 Worktree 目录 |
| `test_agent_worktree.py` | 7 | 写文件后保留并注明、只读后删除、绝对路径写主目录被拒、`<worktree-context>` 与环境信息、无管理器、后台运行、SendMessage 续派时重建 |
| `test_command_worktree.py` | 8 | 5 个子命令、非法名、列表格式、错误提示、10 种用法错误、不可用提示 |
| `test_tui_worktree.py` | 7 | 界面里完整的 create / list / enter / exit、`exit --remove` 保护、非法名、启动恢复会话、启动时过期清理与退出取消、无管理器、cli 加载 |

另外 `test_subagent_parser.py` 增加了 4 个 `isolation` 用例；6 个旧测试里写死的内置命令数从 13 / 16 更新为 14 / 17。

## 实现过程中调整的规格

- **ch13 的 `test_approval_time_not_counted` 不再用 bash**：这个用例把子 Agent 自动转后台的阈值设成 0.3 秒，靠 bash 审批来验证「等待审批的时间不计时」。可本机启动一次 PowerShell 要将近 0.7 秒，超过了阈值。我在未改动的 HEAD 副本里单独跑这个用例，同样失败，说明是本机环境变化导致的，和本章改动无关。现在它改用 write_file 触发审批，测的还是同一件事。
- **glob / grep 跳过 Worktree 目录的做法**：plan 原本打算给 `walk_files` 加一个 `skip_paths` 参数。最终改成直接在遍历时跳过「`.mycoder` 下的 `worktrees`」目录，效果相同，也不用改两个工具的调用方。在 Worktree 内部搜索时不受影响。
- **`has_unique_commits` 的参数**：plan 里写的是 `--exclude=refs/heads/<分支>`，但 `--exclude` 用于 `--branches` 时要写短名，带前缀就排除不掉自己的分支，结果永远判为没有独有 commit。测试发现后改成 `--exclude=<分支>`。

## 编译与测试（C1–C5）

- [x] C1 `ruff check src tests scripts`：All checks passed
- [x] C2 `pytest -q`：1369 passed, 1 skipped
- [x] C3 `pytest -q -p nonet`：1369 passed, 1 skipped，blocked 0
- [x] C4 `mycoder --version` → `mycoder 0.14.0`
- [x] C5 `test_worktree_slug.py::test_no_textual`：子进程只导入 `mycoder.worktree`，输出 `False`

## 名字与管理器（C6–C10）

- [x] C6 `test_valid` / `test_invalid` / `test_flat`
- [x] C7 `test_construct`：非 git 目录和仓库子目录都报「不是 git 仓库根目录」，仓库根成功并建好 `.mycoder/worktrees`
- [x] C8 `test_create`：`alice` → `worktree-alice`，`team/alice` → `team+alice`；重名报「已存在」；创建后 Worktree 内和主仓库的 `git status --porcelain` 都为空
- [x] C9 `test_fast_restore`：monkeypatch 让 `run_git` 一被调用就抛错，重新构造管理器和对已有目录调用 `create` 都成功，且字段正确；`test_read_head_sha` 在 `git pack-refs --all` 之后仍读出正确的 HEAD
- [x] C10 `test_env`（`GIT_TERMINAL_PROMPT=0`、`GIT_ASKPASS=""`）、`test_run_git_stdin_closed`（`hash-object --stdin` 立即返回空 blob）

## 创建后初始化（C11–C15）

- [x] C11 `test_local_files`
- [x] C12 `test_hooks_husky` / `test_hooks_configured`：Worktree 的 `core.hooksPath` 是主仓库目录的绝对路径，主仓库自己的配置不变或保持未设置
- [x] C13 `test_links_and_removal`、`test_remove_keeps_linked_target`（本机走 junction）
- [x] C14 `test_include`：`*.env` 命中根目录和子目录里的 `.env`，没列出的 `other.log` 不复制
- [x] C15 `test_failure_is_only_a_warning`

## 变更保护与生命周期（C16–C19）

- [x] C16 `test_has_changes`：干净 / 修改 / 新文件 / 链接本身 / 新 commit / git 出错
- [x] C17 `test_remove`：只有新 commit 也被拒；`discard` 后目录、分支和 `git worktree list` 里的记录都清掉
- [x] C18 `test_enter_exit`、`test_exit_remove_protected`、`test_remove_current_refused`
- [x] C19 `test_auto_cleanup`

## 工作目录与权限（C20–C24）

- [x] C20 `test_relative_to_cwd`；ch06 的 78 个权限用例照常通过
- [x] C21 `test_scoped_sandbox`、`test_rules_relative_to_view`、`test_remember_shared_and_written_to_main`
- [x] C22 `test_cache_once_per_dir`、`test_switch_and_back`（`agent._system() == before`）、`test_create_list_enter_exit`（界面里同样逐字相同）
- [x] C23 `test_walk_skips_worktrees`
- [x] C24 `test_switch_and_back` 与 `test_create_list_enter_exit` 比较进出前后的工具列表

## SubAgent 集成（C25–C31）

- [x] C25 `test_isolation_worktree` / `_bad` / `_default`、`test_describe_marks_isolation`；真机 e2e 检查 Agent 工具描述带「（Worktree 隔离）」
- [x] C26 `test_write_kept`
- [x] C27 `test_read_only_removed`
- [x] C28 `test_main_dir_denied`：子 Agent 下一次请求里的工具结果含「项目目录之外」，主目录文件不变，Worktree 因无变更被删除
- [x] C29 `test_notice_and_environment`
- [x] C30 `test_background`、`test_send_message_recreates`（两次运行时 Worktree 都存在，结束后都已删除）
- [x] C31 `test_no_manager`：返回错误，子 Agent 没有发出任何请求

## /worktree 命令（C32–C35）

- [x] C32 `test_command_worktree.py` 全部 8 个用例
- [x] C33 `test_bad_names`（界面 + 真实 git）：`../etc`、`..` 被拒，`worktrees/` 下没有任何目录，`.mycoder/etc` 不存在
- [x] C34 `test_exit_remove_protected`（界面）
- [x] C35 `test_builtins` / `test_help`：14 个内置命令

## 持久化、清理与接入（C36–C41）

- [x] C36 `test_save_session_atomic`、`test_session_restored`、`test_session_gone_cleared`、`test_session_broken_cleared`（3 种损坏）、界面 `test_session_restored`（对话区出现「已恢复上次的 Worktree 会话 kept」）
- [x] C37 `test_three_layers`
- [x] C38 `test_sweep_at_startup`：3 天前的 `agent-a1234567` 在启动后被删除；退出后清理任务已取消
- [x] C39 `test_load_worktrees`：仓库根返回管理器且无警告；非 git 目录返回 `(None, [])`；`.gitignore` 缺条目时给出提示
- [x] C40 本仓库 `git check-ignore .mycoder/worktrees/x .mycoder/worktree_session.json` 两个路径都命中
- [x] C41 真机日志检查：有 `created (worktree-agent-a…`、`removed`、`kept`；没有探针内容、写入的文件内容或 api_key

## 端到端（真实 deepseek）

```
E1 隔离子 Agent 修改文件
  PASS  E1: 主目录 scratch.txt 仍是 MAIN
  PASS  E1: Worktree 副本里是 SUBAGENT 且目录保留  — agent worktrees=1
  PASS  E1: 结果带「Worktree 保留」说明
E2 隔离子 Agent 只读
  PASS  E2: 调用了隔离角色且结果不带保留说明  — 1
  PASS  E2: 只读任务的 Worktree 已删除  — 1 vs 1
E3 /worktree create / list / remove
  PASS  E3: create 成功 / list 含 demo-feature [手动] / 分支存在 / remove --discard 后目录消失
E4 变更保护
  PASS  E4: 有修改时 exit --remove 被拒
  PASS  E4: --discard 后删除成功并回到项目目录
E5 主 Agent 进入 Worktree
  PASS  E5: 进入成功，状态里的目录是 Worktree
  PASS  E5: 在 Worktree 中读到 probe.txt
  PASS  E5: 退出后读不到（项目目录没有 probe.txt）
E6 名字校验与日志
  PASS  E6: ../etc 与 .. 被拒 / normal_one 创建成功
  PASS  E6: 日志记录 Worktree 创建 / 删除 / 保留 / 没有文件内容 / 没有 api_key
RESULTS: 21/21 PASS
```

- [x] E1　- [x] E2　- [x] E3　- [x] E4　- [x] E5　- [x] E6
