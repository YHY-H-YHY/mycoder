# ch14 Worktree 隔离 Checklist

> 每一项都通过运行测试、脚本或观察行为来验证；括号里写验证方式。

## 编译与测试

- [x] C1 `ruff check src tests scripts` 无错误（运行命令）
- [x] C2 `pytest -q` 全部通过（运行命令）
- [x] C3 断网运行 `pytest -q -p nonet` 全部通过（运行命令）
- [x] C4 `mycoder --version` 输出 `mycoder 0.14.0`（运行命令）
- [x] C5 只导入 `mycoder.worktree` 时 textual 不在 `sys.modules` 里（子进程测试）

## 名字与管理器（F1–F7）

- [x] C6 AC1 列出的合法名字通过、非法名字被拒并给出原因；`team/alice` 的扁平名为 `team+alice`（单元测试）
- [x] C7 非 git 目录、仓库子目录构造管理器失败；仓库根构造成功并建好 `.mycoder/worktrees/`（单元测试）
- [x] C8 创建 `alice` / `team/alice` 的目录与分支名正确；重复创建报错；元信息文件不出现在 `git status`（单元测试 + 真实 git）
- [x] C9 快速恢复不启动 git 子进程，名字、分支、基准 commit、是否手动都正确；packed-refs 下也能读出 HEAD（单元测试）
- [x] C10 git 子进程环境含 `GIT_TERMINAL_PROMPT=0` 与空 `GIT_ASKPASS`，stdin 关闭（单元测试）

## 创建后初始化（F8–F11）

- [x] C11 `mycoder.yaml`、`.mycoder/settings.local.yaml` 被复制且不覆盖已有文件（单元测试）
- [x] C12 有 `.husky/` 或 `core.hooksPath` 时 Worktree 专属的 `core.hooksPath` 指向主仓库目录的绝对路径，主仓库的 `core.hooksPath` 不变（单元测试 + 真实 git）
- [x] C13 `node_modules` 在 Worktree 中是链接（symlink 或 junction）；拆链接后主仓库的 `node_modules` 内容还在（单元测试）
- [x] C14 `.worktreeinclude` 的 `*.env` 让被忽略的 `.env` 被复制（单元测试）
- [x] C15 初始化某一步抛错时创建仍成功，其余步骤照常（单元测试）

## 变更保护与生命周期（F12–F16）

- [x] C16 变更检测：干净=无；修改、新文件、新 commit=有；链接本身不算；git 出错=有（单元测试）
- [x] C17 有变更时删除被拒且目录还在；`discard` 后目录与分支都被删除（单元测试）
- [x] C18 进入不改变 `os.getcwd()`、会话文件写入；退出后文件内容为 `null`；退出并删除被拒时会话保持；当前会话不能用删除入口删除（单元测试）
- [x] C19 自动清理：手动=保留；临时无变更=删除；有变更=保留并返回路径和分支（单元测试）

## 工作目录与权限（F17–F20）

- [x] C20 cwd 不是项目根时权限检查按 cwd 解析相对路径；主目录下行为不变（单元测试 + ch06 旧测试）
- [x] C21 `scoped` 视图拒绝视图外路径、规则按视图内相对路径匹配、永久允许写回主项目且主引擎可见（单元测试）
- [x] C22 工作区缓存：同一目录只采集一次；A→B→A 系统提示逐字相同；切换后相对路径落在新目录（单元测试）
- [x] C23 主目录 glob / grep 不返回 `.mycoder/worktrees/` 下的文件；在 Worktree 内搜索正常（单元测试）
- [x] C24 主 Agent 的工具列表与参数在进出 Worktree 前后不变（界面测试）

## SubAgent 集成（F21–F23）

- [x] C25 `isolation: worktree` 被解析；非法值警告并回落；缺省为空；角色描述带「Worktree 隔离」（单元测试）
- [x] C26 隔离子 Agent 在临时 Worktree 中写文件：主目录文件不变、Worktree 内已变、结果末尾有保留说明（集成测试，真实 git）
- [x] C27 只读任务后临时 Worktree 被删除、结果无保留说明（集成测试）
- [x] C28 隔离子 Agent 用绝对路径写主目录被沙箱拒绝（集成测试）
- [x] C29 任务正文以 `<worktree-context>` 开头并含父目录与工作目录；环境信息段是 Worktree 的（集成测试）
- [x] C30 后台隔离子 Agent 完成后同样清理/保留；SendMessage 续派已清理的隔离 Agent 时重新创建再清理（集成测试）
- [x] C31 没有管理器时隔离角色返回错误、不启动子 Agent（集成测试）

## /worktree 命令（F24–F29）

- [x] C32 create / list / enter / exit / remove 的输出与调用正确；参数错误显示用法；没有管理器时提示不可用（单元测试）
- [x] C33 `/worktree create ../etc`、`/worktree create ..` 被拒，不创建任何目录（界面测试，真实 git）
- [x] C34 有修改时 `/worktree exit --remove` 报错；加 `--discard` 后删除成功（界面测试）
- [x] C35 `/help` 中有 14 个内置命令（单元测试）

## 持久化、清理与接入（F30–F34）

- [x] C36 会话文件原子写；启动时恢复并在对话区提示；目录被删后启动时清空并警告；损坏时警告并清空（单元测试 + 界面测试）
- [x] C37 过期清理三层过滤：只删命名匹配、足够旧、无变更、无独有 commit 的；跳过当前会话（单元测试）
- [x] C38 App 启动后在后台运行一次过期清理，退出时清理循环被取消（界面测试）
- [x] C39 cli：仓库根传入管理器；非 git 目录传 None 且照常启动；`.gitignore` 缺少条目时出现提示（cli 测试）
- [x] C40 本仓库 `git check-ignore .mycoder/worktrees/x .mycoder/worktree_session.json` 都命中（运行命令）
- [x] C41 日志里有 Worktree 创建 / 删除 / 保留记录，没有提示词、文件内容和 api_key（真机日志检查）

## 端到端（真实 deepseek，`scripts/acceptance/ch14/e2e.py`）

- [x] E1 项目级 `worktree-writer` 角色（`isolation: worktree`、`dontAsk`）把 `scratch.txt` 从 MAIN 改成 SUBAGENT：主目录仍是 MAIN，Worktree 副本是 SUBAGENT，结果带「Worktree 保留」说明，Worktree 目录还在
- [x] E2 同一角色只读 README 并总结：结果不带保留说明，对应的 `agent-a*` 目录已被删除
- [x] E3 `/worktree create demo-feature` → `/worktree list` 含 `[手动]`；分支 `worktree-demo-feature` 存在；`/worktree remove demo-feature --discard` 后目录消失
- [x] E4 在 Worktree 中写入修改后 `/worktree enter` → `/worktree exit --remove` 被拒 → `--discard` 成功
- [x] E5 `/worktree enter cwd-test` 后让模型用 read_file 读 `probe.txt`（只存在于 Worktree）得到内容；`/worktree exit` 后再读失败
- [x] E6 `/worktree create ../etc` 与 `..` 被拒、`normal_one` 成功；日志检查通过
