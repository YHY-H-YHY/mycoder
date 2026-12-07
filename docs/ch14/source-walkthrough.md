# ch14 源码讲解：Worktree 隔离

> 对照版本：项目最终代码（v0.15.0），行号指 `src/mycoder/` 下当前文件。
> 本章提交：`2e95e9d`（单个提交）。

---

## 1. 本章做了什么

用 `git worktree` 给 Agent 一个**隔离的工作副本**：同一个仓库、另一个目录、另一个分支，改坏了不影响主目录。

```
<repo>/                          ← 主工作目录（你的分支）
<repo>/.mycoder/worktrees/
    feature-x/                   ← 分支 worktree-feature-x   （/worktree create，手动）
    agent-a3f9c1e/               ← 分支 worktree-agent-a3f9c1e（子 Agent 临时用，自动清理）
<repo>/.mycoder/worktree_session.json   ← 主 Agent 当前在哪个 Worktree 里
```

三种用法：

| 用法 | 入口 | 谁在 Worktree 里 | 清理 |
| --- | --- | --- | --- |
| 手动 Worktree | `/worktree create/enter/exit/remove` | 主 Agent | 手动；有修改拒绝删除 |
| 隔离的子 Agent | 角色定义 `isolation: worktree` | 子 Agent | 跑完自动清理，有修改则保留 |
| 陈旧清理 | 启动时 + 每小时 | — | 删 24 小时以上、无修改的子 Agent Worktree |

（ch15 的 Team 队员也各自在 Worktree 里工作，复用本章的 `WorktreeManager`。）

---

## 2. 文件地图

| 文件 | 作用 |
| --- | --- |
| `worktree/slug.py` | 名字校验，防路径逃逸 |
| `worktree/model.py` | `Worktree`、`WorktreeSession`、`ExitAction` 等数据结构 |
| `worktree/git.py` | git 子进程；**只读文件**解析 HEAD；变更检测 |
| `worktree/setup.py` | 创建后的四步初始化（本地配置、hooks、大目录链接、.worktreeinclude） |
| `worktree/session.py` | `worktree_session.json` 原子读写 |
| `worktree/manager.py` | `WorktreeManager`：创建 / 进入 / 退出 / 删除 / 自动清理 / 陈旧清扫 |
| `agent/worktree_run.py` | `WorktreeLease`：子 Agent 的 Worktree 租约 + `<worktree-context>` 提示 |
| `context/workspace.py` | 每个目录一份的上下文缓存（环境段、MYCODER.md、记忆） |
| `permission/engine.py` | `scoped(root)`：沙箱换成 Worktree 的权限视图 |
| `command/worktree.py` | `/worktree` 命令解析 |
| `tui/worktree_control.py` | App 侧：调 manager，再切换主 Agent 的工作区 |
| `tools/text.py` | `walk_files` 跳过 `.mycoder/worktrees`（不然 grep 会搜到每份副本） |

---

## 3. 名字安全：`worktree/slug.py`

名字可能来自模型或用户，最后会拼成路径和分支名，所以严格校验：

- 非空、≤ 64 字符；
- 按 `/` 分段，每段只能是 `[A-Za-z0-9._-]+`，不能是 `.` / `..`，不能有空段；

允许 `feat/login` 这种嵌套名，但落到磁盘和分支时用 `flat_slug()` 把 `/` 换成 `+`：目录 `feat+login`、分支 `worktree-feat+login`——**所有 Worktree 都是 `worktrees/` 下的一层目录**，不会因为名字嵌套而散落。

---

## 4. git 交互：`worktree/git.py`

### 4.1 `run_git()`

- 环境变量 `GIT_TERMINAL_PROMPT=0`、`GIT_ASKPASS=""`：**git 永远不弹交互提示**（否则 TUI 里会卡死在等密码）；
- stdin 接 DEVNULL；Windows 下 `CREATE_NO_WINDOW` 不闪黑框；
- 被取消时 kill 子进程；
- 失败时取 stderr **最后一行**作为错误信息（git 的真正原因通常在最后）。

### 4.2 快速恢复：只读文件拿 HEAD（`read_head_sha`）

启动时要扫描所有已有 Worktree。如果每个都 `git rev-parse HEAD`，十几个 Worktree 就是十几个子进程，启动明显变慢。所以直接读文件：

```
<wt>/.git                     内容是 "gitdir: <repo>/.git/worktrees/<name>"
<gitdir>/HEAD                 "ref: refs/heads/worktree-x"  或直接是 SHA
<gitdir>/refs/heads/...       松散 ref
<commondir>/refs/heads/...    共享 ref（commondir 文件指向主 .git）
<commondir>/packed-refs       打包的 ref
```

依次查找，任何一步失败返回 `None`，调用方再退回 git 命令。

### 4.3 变更检测（`has_changes`、`has_unique_commits`）

「这个 Worktree 能不能删」的依据：

```python
status --porcelain 有输出（忽略我们自己建的 node_modules 等链接）→ 有修改
rev-list --count <创建时的 commit>..HEAD > 0                       → 有新 commit
任何 git 失败                                                    → 当作有修改（fail closed）
```

**fail closed** 是本章贯穿的原则：拿不准就保留。删掉用户的工作是不可逆的，多留一个目录只是占点空间。

`has_unique_commits` 用于陈旧清扫：HEAD 上有没有「不在任何其他本地分支或远程上」的 commit——如果用户已经把它合并或推送了，就可以安全删除。

---

## 5. 生命周期：`worktree/manager.py`

### 5.1 构造（`manager.py:62`）

```python
top = git rev-parse --show-toplevel
if top != repo_root: raise WorktreeError(NOT_REPO_ROOT)
```

**只在仓库根目录启用**。在子目录里启动 mycoder，Worktree 的路径映射（父项目的 `src/a.py` 对应 Worktree 的哪里）会变复杂，所以干脆不支持——`cli.load_worktrees()` 捕获错误，`worktree_manager = None`，相关功能全部隐藏。

然后加载会话文件、扫描 `worktrees/` 下每个目录 `_restore()`：从私有 gitdir 读 `mycoder-worktree.json` 元数据；没有元数据（比如用户手动 `git worktree add` 的）就推断一个，`manual=True`（**不认识的一律当手动，绝不自动删**）。

### 5.2 创建（`create`，`manager.py:151`）

```python
async with self._lock:
    git worktree add -B worktree-<flat> <path> <base_ref>
    失败 → 删目录 + worktree prune，抛错
    post_create(...)                  # 四步初始化，失败只警告
    head = read_head_sha(path)        # 记住起点，后面判断「有没有新 commit」
    写 <gitdir>/mycoder-worktree.json # 元数据放在 git 私有目录，不污染工作区
```

`-B` 而不是 `-b`：如果同名分支已存在（上次清理时 `branch -D` 失败），直接重置而不是报错。

一把 `asyncio.Lock` 保护所有修改操作：两个子 Agent 同时创建、清扫和删除并发，都不会互相踩。

### 5.3 创建后初始化（`worktree/setup.py`）

新 Worktree 只有 git 跟踪的文件。要能直接跑起来，还缺：

| 步骤 | 做什么 | 为什么 |
| --- | --- | --- |
| A 本地配置 | 复制 `mycoder.yaml`、`.mycoder/settings.local.yaml` | 这些通常被 gitignore |
| B git hooks | 如果主仓库配了 `core.hooksPath` 或有 `.husky/`，给 Worktree 设置同样的路径（`--worktree` 级配置） | 相对路径的 hooksPath 在 Worktree 里会指错 |
| C 大目录链接 | `node_modules`、`.venv`、`vendor` 建符号链接 | 不用每个 Worktree 重装依赖；Windows 没权限建 symlink 时退回 **junction** |
| D .worktreeinclude | 列出的被忽略文件（如 `.env`）复制过去 | 项目运行必需但不进 git 的文件 |

每一步独立 try，失败变成警告——Worktree 本身已经可用。

删除时先 `remove_links()` **只删链接本身**：否则 `rmtree` 可能顺着链接把主仓库的 `node_modules` 删掉。

### 5.4 进入 / 退出（`enter` / `exit`）

```python
enter(name): 记录原分支、原 HEAD → 写 worktree_session.json（原子替换）
exit(KEEP):  会话文件写 null
exit(REMOVE): 先检查修改（除非 --discard）→ 清会话 → _remove_locked
```

会话文件持久化的意义：**下次启动 mycoder 直接回到上次所在的 Worktree**（`app._start_worktrees`，`tui/app.py:402`）。会话文件损坏或指向的目录不在了 → 清空 + 警告，不会卡住启动。

### 5.5 删除（`_remove_locked`，`manager.py:256`）

```python
remove_links → git worktree remove --force → sleep 0.1 → 目录还在就 rmtree + prune → git branch -D
```

那 0.1 秒是 Windows 的教训：`worktree remove` 刚返回时锁文件可能还没释放，立刻 `branch -D` 会失败。

### 5.6 自动清理与陈旧清扫

**`auto_cleanup(name)`**（子 Agent 跑完时调用）：手动的或有修改的 → 保留并告知路径；否则删除。

**`sweep_stale(cutoff)`**（`manager.py:291`），三层过滤，层层保守：

1. 名字必须匹配 `agent-a[0-9a-f]{7}`——**只动子 Agent 的临时 Worktree**，用户的绝不碰；
2. 目录修改时间早于 24 小时前；
3. 没有修改、没有独有 commit。

再加上：不是当前会话所在的 Worktree；单个目录出任何异常都跳过，不影响其他。App 启动时跑一次，之后每小时一次（`tui/app.py:414`）。

---

## 6. 主 Agent 切换工作区

### 6.1 每目录上下文缓存（`context/workspace.py`）

system prompt 里有「环境段」（cwd、git 状态、平台）、MYCODER.md、记忆目录——都跟目录相关。进入 Worktree 后要换成 Worktree 的版本。

```python
class WorkspaceCache:
    def get(self, cwd) -> Workspace:      # 按 realpath 作 key
        没有就 _load(cwd)                  # 收集环境、读指令文件、建 MemoryManager
        return 缓存的                      # 永不淘汰
```

**永不淘汰**是故意的：从 Worktree 退回主目录时拿回**完全相同的**环境段文本 → system prompt 逐字节相同 → ch05 的前缀缓存继续命中。如果重新收集，git 状态、时间等一变，缓存就全废了。

### 6.2 `use_workspace()`（`tui/app.py:423`）

```python
ws = cache.get(path)
home = (ws.cwd == 主目录)
permissions = self.permissions if home else self.permissions.scoped(ws.cwd)
agent.switch_workspace(ws.cwd, permissions, ws.environment, ws.instructions, ws.memory)
```

`Agent.switch_workspace()`（`agent/loop.py`）替换 `ctx.cwd`、权限引擎、指令、记忆，重建 stable prompt。**对话历史不动**——进出 Worktree 不丢上下文。

### 6.3 权限视图：`PermissionEngine.scoped(root)`（`permission/engine.py:117`）

```python
view = copy.copy(self)
view.sandbox = Sandbox(root, self.sandbox.extra)
```

浅拷贝：**规则集、各层状态、会话级允许都共享**，只有沙箱根换成 Worktree。效果：

- 在 Worktree 里，文件工具只能访问 Worktree 内部（主目录反而成了沙箱外）；
- 「本会话允许」「永久允许」的规则照样生效，永久规则仍写回主项目的配置。

本章同时修正了：权限检查解析相对路径时用**调用者的 cwd**（`check(..., cwd=self.ctx.cwd)`），而不是引擎的 root——否则 Worktree 里的 `src/a.py` 会被解析到主目录。

---

## 7. 隔离的子 Agent：`agent/worktree_run.py`

角色定义里写 `isolation: worktree`（ch13 的 parser 已支持）。`AgentTool.run()`（`agent_tool.py:215`）：

```python
wt = await self.worktrees.create(random_agent_name(), "HEAD", manual=False)   # agent-aXXXXXXX
env = self.environment_for(wt.path)                     # Worktree 的环境段
isolated = {"cwd": wt.path,
            "permissions": parent.permissions.scoped(wt.path),
            "isolation": WorktreeLease(self.worktrees, wt_name, parent.ctx.cwd)}
task_text = build_worktree_notice(parent.ctx.cwd, wt.path) + "\n\n" + prompt
```

`<worktree-context>` 提示告诉子 Agent：你在隔离副本里、父目录不可访问、上下文中的父路径要换成你的路径、改之前先重读。

**`WorktreeLease`** 由 `run_to_completion()` 使用（ch13 §6.2）：

- `ensure()`：开始前确认 Worktree 在。SendMessage 续跑一个已完成的子 Agent 时，它的 Worktree 可能已被清理——用同名重建；
- `release()`：无论成功、失败、取消都调用 `auto_cleanup`；被保留时返回「[Worktree 保留在 … 分支 …]」追加到结果里，主 Agent 和用户就知道去哪里找修改。

---

## 8. `/worktree` 命令

```
/worktree create <名字>                 创建（manual=True）
/worktree list                          列出，* 标记当前
/worktree enter <名字>                  进入：主 Agent 切换工作区
/worktree exit [--remove] [--discard]   退出；--remove 同时删除；--discard 放弃修改
/worktree remove <名字> [--discard]
```

`command/worktree.py` 只做参数校验，真正的操作走 `UI.worktrees()` 返回的 `AppWorktreeControl`（ch10 命令层不依赖 App 的设计）。git 操作是异步的，用 `ui.run_async()` 放到 Textual worker 里，不阻塞界面。

启动时 `cli.load_worktrees()` 还会检查 `.mycoder/worktrees/` 和会话文件是否被 gitignore，没有就提示——否则 `git add .` 会把整个 Worktree 当作嵌入仓库提交进去。

---

## 9. 思考题

1. 为什么只在仓库根目录启用 Worktree？
2. 启动时为什么不用 `git rev-parse` 而是直接读 `.git` 文件？
3. 「有没有修改」的判断为什么在 git 出错时返回 True？
4. 陈旧清扫的三层过滤，各自防的是什么误删？
5. `WorkspaceCache` 为什么永不淘汰？
6. `scoped()` 为什么用浅拷贝而不是新建一个 PermissionEngine？
7. 删除 Worktree 前为什么要先删链接？
