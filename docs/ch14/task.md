# ch14 Worktree 隔离 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/worktree/__init__.py` | 公开导出 |
| 新建 | `src/mycoder/worktree/slug.py` | 名字校验、扁平名 |
| 新建 | `src/mycoder/worktree/model.py` | 数据结构与错误类型 |
| 新建 | `src/mycoder/worktree/git.py` | git 子进程、文件系统读取、变更检测 |
| 新建 | `src/mycoder/worktree/session.py` | 会话文件读写 |
| 新建 | `src/mycoder/worktree/setup.py` | 创建后初始化、链接 |
| 新建 | `src/mycoder/worktree/manager.py` | WorktreeManager |
| 修改 | `src/mycoder/permission/engine.py` | cwd 基准、scoped |
| 新建 | `src/mycoder/context/workspace.py` | 工作区上下文缓存 |
| 修改 | `src/mycoder/subagent/definition.py`、`parser.py`、`catalog.py` | isolation |
| 新建 | `src/mycoder/agent/worktree_run.py` | 租约、说明文本 |
| 修改 | `src/mycoder/agent/loop.py` | switch_workspace、isolation、权限 cwd |
| 修改 | `src/mycoder/agent/agent_tool.py` | 隔离分支 |
| 修改 | `src/mycoder/tools/text.py`、`glob.py`、`grep.py` | 跳过 `.mycoder/worktrees` |
| 修改 | `src/mycoder/command/ui.py` | 协议 |
| 新建 | `src/mycoder/command/worktree.py` | `/worktree` |
| 修改 | `src/mycoder/command/builtins.py` | 注册 |
| 新建 | `src/mycoder/tui/worktree_control.py` | 适配器 |
| 修改 | `src/mycoder/tui/app.py` | 接入 |
| 修改 | `src/mycoder/cli.py` | 接入 |
| 修改 | `.gitignore`、`pyproject.toml`、`src/mycoder/__init__.py`、`README.md` | 条目、版本、文档 |
| 新建 | `tests/worktree_support.py` 与 10 个测试文件 | 见各任务 |
| 新建 | `scripts/acceptance/ch14/e2e.py` | 真机验收 |

## T1 名字校验与数据结构

**文件：** `worktree/slug.py`、`worktree/model.py`、`worktree/__init__.py`、`tests/test_worktree_slug.py`
**依赖：** 无
**步骤：**
1. `SlugError(ValueError)`；`validate_slug`：空 →「名字不能为空」；>64 →「名字过长」；含空段 →「不能有空的路径段」；段为 `.`/`..` →「不能包含 . 或 .. 路径段」；段含非法字符 →「只能包含字母、数字、.、_、-」。
2. `flat_slug`。
3. `model.py` 按 plan 定义全部数据结构；`Worktree.to_meta/from_meta`（datetime 用 ISO 字符串；缺字段返回 None）；`WorktreeSession.to_dict/from_dict`。
4. 测试 AC1 的全部合法/非法名字。

**验证：** `pytest tests/test_worktree_slug.py -q`

## T2 git 封装

**文件：** `worktree/git.py`、`tests/worktree_support.py`、`tests/test_worktree_git.py`
**依赖：** T1
**步骤：**
1. `git_env()`、`run_git()`（DEVNULL stdin、UTF-8 解码、非零退出抛 `GitError`，消息取 stderr 末行）。
2. `private_gitdir()`、`read_head_sha()`（HEAD 为 SHA 直接返回；`ref: refs/heads/x` 先读 `<commondir>/refs/heads/x`，再查 `packed-refs`；worktree 的私有目录里 `commondir` 文件指向共享目录）。
3. `has_changes(wt, base, ignore)`、`has_unique_commits(wt, branch)`。
4. `worktree_support.py`：`make_repo(tmp_path)` 建一个有一次提交的仓库（本地 user.name/email，`core.autocrlf=false`），`git(repo, *args)` 同步辅助函数。
5. 测试：`git_env` 内容；`read_head_sha` 与 `git rev-parse HEAD` 一致（含 `git pack-refs --all` 之后）；干净/修改/新文件/新 commit/忽略链接/出错 六种 `has_changes`；`has_unique_commits` 无独有 commit 为 False、提交后为 True。

**验证：** `pytest tests/test_worktree_git.py -q`

## T3 会话持久化

**文件：** `worktree/session.py`（测试在 T5 的 `test_worktree_manager.py`）
**依赖：** T1
**步骤：** `load_session`（不存在/空/`null` → None；损坏 → ValueError）；`save_session`（写 `<file>.tmp` 再 `os.replace`；None 写 `null`）。

**验证：** 见 T5。

## T4 创建后初始化

**文件：** `worktree/setup.py`、`tests/test_worktree_setup.py`
**依赖：** T2
**步骤：**
1. `copy_local_files`、`link_large_dirs`/`make_link`（`os.symlink(target_is_directory=True)`，`OSError` 且 Windows 时 `_winapi.CreateJunction`）、`is_link`（`is_symlink` 或 `os.path.isjunction`）、`remove_links`（`os.unlink` 符号链接；junction 用 `os.rmdir`）。
2. `setup_hooks`：读主仓库 `git config --get core.hooksPath`（相对路径按仓库根解析），没有时看 `.husky/`；有则 `git config extensions.worktreeConfig true`（在主仓库执行）+ `git -C wt config --worktree core.hooksPath <绝对路径>`。
3. `copy_included`：解析 `.worktreeinclude`；`git ls-files --others --ignored --exclude-standard` 列出被忽略文件；`fnmatch` 匹配相对路径或文件名；`shutil.copy2`，不覆盖。
4. `post_create` 依次调用四步，每步 `try/except Exception` 收集警告。
5. 测试 AC5：每一步的效果；主仓库 `core.hooksPath` 不变；某一步抛错时其余步骤照常、返回警告；`remove_links` 后链接目标内容还在。

**验证：** `pytest tests/test_worktree_setup.py -q`

## T5 WorktreeManager 生命周期

**文件：** `worktree/manager.py`、`tests/test_worktree_manager.py`
**依赖：** T2、T3、T4
**步骤：**
1. 构造：toplevel 校验（规范化比较）、建目录、读会话（失效/损坏 → 清空 + `warnings`）、扫描目录快速恢复。
2. `create`：校验 → 锁 → 已存在报错 → 目录存在则快速恢复 → `git worktree add -B` → `post_create`（警告写日志）→ `read_head_sha` → 写元信息 → 加入列表。
3. `enter`、`exit(action, opts)`、`remove(name, opts)`、`auto_cleanup`、`list/get/path_for`、`random_agent_name`、`is_ignored_by_git`（`git check-ignore -q` 两个路径）。
4. 测试 AC2–AC4、AC6–AC9、AC15：构造失败场景；创建两种名字；重复创建；元信息不在 `git status`；快速恢复期间 `run_git` 未被调用（monkeypatch）且字段正确；进入不改 `os.getcwd()`；退出写 `null`；删除保护与放弃；当前会话不能删除；自动清理三种结果；会话文件原子写、失效清空、损坏清空。

**验证：** `pytest tests/test_worktree_manager.py -q`

## T6 过期清理

**文件：** `worktree/manager.py`（`sweep_stale`）、`tests/test_worktree_sweep.py`
**依赖：** T5
**步骤：** 实现三层过滤；测试 AC16：匹配+旧+干净 → 删；手动命名 → 留；太新 → 留；有修改 → 留；有独有 commit → 留；当前会话 → 留；`random_agent_name` 匹配 `EPHEMERAL`。目录时间用 `os.utime` 调旧。

**验证：** `pytest tests/test_worktree_sweep.py -q`

## T7 权限 cwd 与视图

**文件：** `permission/engine.py`、`tests/test_permission_scoped.py`
**依赖：** 无
**步骤：**
1. `_target(tool, args, base)`；`check/rules_for/remember` 接收 `cwd`。
2. `scoped(root)`：`copy.copy(self)`，新 `Sandbox(root)`、`root`，`_local_path` 保留原值；`local_path` 属性读 `_local_path`。
3. 测试 AC10：cwd 为子目录时相对路径按子目录解析；视图拒绝视图外路径（含主目录）；规则 `Edit(src/**)` 在视图内对 `src/a.py` 生效；视图里 `remember(ALLOW_ALWAYS)` 写到主项目文件，且主引擎也看到该规则。

**验证：** `pytest tests/test_permission_scoped.py tests/test_permission*.py -q`

## T8 工作区缓存与 Agent 切换

**文件：** `context/workspace.py`、`agent/loop.py`、`tests/test_workspace.py`
**依赖：** T7
**步骤：**
1. `Workspace`、`WorkspaceCache`（realpath + normcase 作 key）。
2. `Agent.switch_workspace`；`_gate`/`_approve` 传 `cwd=self.ctx.cwd`；`build_child` 新参数 `cwd`、`permissions`、`isolation`。
3. 测试：同一目录只采集一次；切到 B 再切回 A 系统提示逐字相同；切换后工具读相对路径落在新目录；切换后沙箱拒绝旧目录的绝对路径。

**验证：** `pytest tests/test_workspace.py -q`

## T9 isolation 字段

**文件：** `subagent/definition.py`、`parser.py`、`catalog.py`、`tests/test_subagent_parser.py`、`tests/test_subagent_catalog.py`
**依赖：** 无
**步骤：** `Definition.isolation: str = ""`；解析 `isolation`（`worktree` 大小写不敏感；空/缺省为 ""；其它值警告）；`describe()` 对隔离角色追加「（Worktree 隔离）」。测试 AC12。

**验证：** `pytest tests/test_subagent_parser.py tests/test_subagent_catalog.py -q`

## T10 隔离子 Agent

**文件：** `agent/worktree_run.py`、`agent/loop.py`（`run_to_completion`）、`agent/agent_tool.py`、`tests/test_agent_worktree.py`
**依赖：** T5、T8、T9
**步骤：**
1. `WorktreeLease`、`build_worktree_notice`、`KEPT_NOTE`。
2. `run_to_completion` 按 plan 包上 ensure / release。
3. `AgentTool(..., worktrees=None, environment_for=None)` 与隔离分支；错误文案 `NO_WORKTREE = "当前目录不是 git 仓库根目录，无法使用 Worktree 隔离"`。
4. 测试 AC13（真实临时仓库 + RouteProvider）：前台写文件 → 主目录不变、Worktree 内容已变、结果末尾保留说明；只读任务 → Worktree 被删除、结果无说明；绝对路径写主目录 → 沙箱拒绝；后台运行 → 完成后同样清理/保留；任务正文以 `<worktree-context>` 开头且含两个目录；系统提示的环境信息是 Worktree 的（`environment_for` 被调用）；`worktrees=None` → 错误；SendMessage 续派已清理的隔离 Agent → 重新创建并再次清理。

**验证：** `pytest tests/test_agent_worktree.py tests/test_agent_tool.py -q`

## T11 glob / grep 跳过 Worktree 目录

**文件：** `tools/text.py`、`tools/glob.py`、`tools/grep.py`（测试放 `tests/test_workspace.py`）
**依赖：** 无
**步骤：** `walk_files(root, skip_dirs, skip_paths=())`：剪枝时同时跳过 realpath 落在 `skip_paths` 中的目录；glob/grep 传入 `ctx.cwd / ".mycoder" / "worktrees"`。测试：主目录 glob `**/*.txt` 不含 Worktree 中的文件；在 Worktree 内 glob 正常。

**验证：** `pytest tests/test_workspace.py tests/test_tools*.py -q`

## T12 /worktree 命令

**文件：** `command/ui.py`、`command/worktree.py`、`command/builtins.py`、`tests/test_command_worktree.py`、更新 `tests/test_command_builtins.py`、`tests/test_cli.py`、`tests/test_tui_skills.py` 中的命令数
**依赖：** T1
**步骤：**
1. 协议与数据类；`_worktree` 解析：`create <名字>`、`list`、`enter <名字>`、`exit [--remove] [--discard]`、`remove <名字> [--discard]`；未知/缺参 → 用法；`ui.worktrees()` 为 None → 不可用提示。
2. 注册 `Command("worktree", …, Kind.UI, _worktree, arg_hint="<create|list|enter|exit|remove> [参数]")`。
3. 测试（假 UI + 假 Control，`run_async` 直接 `await`）：每个子命令的调用与输出；`create ../etc` 的错误；`exit` 无会话；`WorktreeHasChangesError` 的提示。

**验证：** `pytest tests/test_command_worktree.py tests/test_command_builtins.py -q`

## T13 App 与 cli 接入

**文件：** `tui/worktree_control.py`、`tui/app.py`、`cli.py`、`.gitignore`、`tests/test_tui_worktree.py`、`tests/test_cli.py`
**依赖：** T8、T10、T12
**步骤：**
1. `AppWorktreeControl`。
2. App：`worktrees` 参数、`WorkspaceCache`、`use_workspace`、`work_dir`、`worktrees()`、`run_async`、会话恢复提示、清理循环（`SWEEP_INTERVAL = 3600`、`SWEEP_AGE = 24h`）、AgentTool 新参数、`on_unmount` 取消循环。
3. cli：`WorktreeManager(cwd)`（`WorktreeError` → None + 日志）；`manager.warnings` → ⚠ 提示；`is_ignored_by_git()` 为 False → 提示；`run_app(worktrees=…)`。
4. `.gitignore` 追加两项。
5. 测试 AC11、AC14、AC15、AC17（Textual pilot + 真实临时仓库）：`/worktree create/list/enter`，进入后主 Agent 的工具读相对路径落在 Worktree、系统提示工作目录变化；`/worktree exit` 后系统提示与之前逐字相同；有修改时 `exit --remove` 报错、`--discard` 成功；启动时恢复会话；cli 在仓库根传入管理器、在非 git 目录传 None；`.gitignore` 提示。

**验证：** `pytest tests/test_tui_worktree.py tests/test_cli.py -q`

## T14 版本、文档、全量测试

**文件：** `pyproject.toml`、`src/mycoder/__init__.py`、`README.md`
**依赖：** T1–T13
**步骤：** 版本 0.14.0；README 新增「Worktree 隔离」一节（`isolation` 字段、`/worktree` 命令、自动/过期清理、`.worktreeinclude`、Windows 链接说明）；运行 `ruff check src tests scripts`、`pytest -q`、`pytest -q -p nonet`、`mycoder --version`。

**验证：** 全部通过。

## T15 真机端到端

**文件：** `scripts/acceptance/ch14/e2e.py`、`docs/ch14/acceptance.md`、`scripts/acceptance/README.md`
**依赖：** T14
**步骤：** 在临时 git 仓库中用无头 MyCoderApp + 真实 deepseek 跑 checklist 的 E1–E6，写验收报告，勾选 checklist，提交。

**验证：** 脚本输出全部 PASS。

## 执行顺序

```
T1 → T2 → T4 → T5 → T6
 │     └→ T3 ↗
 ├→ T12
T7 → T8 ─┐
T9 ──────┼→ T10 → T13 → T14 → T15
T11 ─────┘
```
