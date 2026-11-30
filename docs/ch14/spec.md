# ch14 Worktree 隔离 Spec

## 背景

ch13 让主 Agent 可以把任务交给子 Agent，并支持后台并行。子 Agent 的消息、权限模式、token 计数都已隔离，但**文件系统仍然共享**：主 Agent 和后台子 Agent 会在同一时刻读写同一个工作目录，出现读到对方写了一半的文件、互相覆盖修改等冲突——和两个程序员同时改同一份文件一样。

Git 分支只能做时间维度的隔离（切分支会覆盖工作目录，同一时刻只有一份），解决不了并行问题。需要的是空间维度的隔离：同一个仓库同时挂多个工作目录、共享版本库、各自一个分支——这就是 Git Worktree（Git 2.5+）。

已有的基础：

- 每个工具调用都显式拿到工作目录（`ToolContext.cwd`），工具从不使用进程的当前目录；相对路径都按它解析。
- 权限引擎有项目目录沙箱；本会话批准的规则在主 Agent 与子 Agent 之间共享。
- ch13 的角色定义（Markdown + YAML frontmatter）、Agent 工具、TaskManager（前台、后台、超时/Esc 转后台、SendMessage 续派）。
- ch08 的文件记录、ch09 的 MYCODER.md 和笔记、ch05 的环境信息段。
- ch10 的斜杠命令系统。

缺口：

- 权限引擎按**项目根目录**解析相对路径，而工具按 `ctx.cwd` 解析——两者今天恰好相等，一旦 cwd 指向别处就会出现「检查的路径」和「实际写的路径」不一致。
- 没有任何 Worktree 管理能力，子 Agent 也没有声明隔离需求的方式。

本章在 mycoder 中封装 Worktree 管理，并接入 SubAgent，让后台/并行写文件安全可用。

## 与参考 spec 的差异（适配 mycoder）

| 参考 spec | mycoder 本章 | 原因 |
|---|---|---|
| `mewcode`、`.mewcode/worktrees/` | `mycoder`、`.mycoder/worktrees/` | 项目名 |
| 用 ContextVar 传 cwd，改造 6 个工具 | mycoder 本来就把 cwd 显式放在 `ToolContext` 里传给每个工具；隔离的子 Agent 直接拿一个 cwd 指向 Worktree 的 ToolContext。**新增**：权限检查改为按调用方的 cwd 解析相对路径 | 已有的机制更直接；修补检查与执行不一致的缺口 |
| 隔离子 Agent 的沙箱仍是整个项目 | 隔离子 Agent（以及进入 Worktree 后的主 Agent）的沙箱**收窄到该 Worktree**：碰主目录或其它 Worktree 的文件一律被沙箱拒绝；权限规则按 Worktree 内的相对路径匹配，「永久允许」仍写入主项目的 `settings.local.yaml` | 用户选择（推荐方案）：隔离要彻底 |
| `isolation:worktree` + 后台时强制前台 | **支持后台**：Worktree 在启动前建好，任务结束（完成/失败/取消）时自动清理；超时/Esc 转后台同样适用 | 用户的目标是并行干活，强制前台违背目标；ch13 的后台设施可以直接复用 |
| `Manager.exit` 里 `os.chdir(original_cwd)` 兜底 | mycoder 进程**从不**调用 `os.chdir` | 进程当前目录从未改变，没有需要恢复的东西 |
| 复制 `.mewcode/config.yaml`、`settings.local.yaml` | 复制 `mycoder.yaml`（本地配置，含明文 key）和 `.mycoder/settings.local.yaml` | mycoder 的本地配置文件就是这两个 |
| 用 `git -C <wt> config core.hooksPath` | 写成 **Worktree 专属**配置（`extensions.worktreeConfig` + `git config --worktree`） | Worktree 共享主仓库的 `.git/config`，直接写会改掉主仓库的设置 |
| 只用 symlink；Windows 不保证 | 先尝试 symlink；Windows 上无权限时改用目录联接（junction，无需管理员权限）；删除 Worktree 前先拆掉这些链接 | 开发机是 Windows 且没有创建符号链接的权限；先拆链接防止删除时误删主仓库的依赖目录 |
| 未推送 commit = `rev-list HEAD --not --remotes` | 「HEAD 上有不属于任何其它分支、也不在任何远端的 commit」 | 没有远端的仓库里所有 commit 都算「未推送」，按参考写法清理永远不会生效 |
| 快速恢复只能从目录名还原 | 每个 Worktree 的元信息（原始名字、分支、基准 commit、创建时间、是否手动）存在它私有的 git 目录里，快速恢复读这份文件 | 目录名把 `/` 换成了 `+`，无法还原；基准 commit 决定能否识别「新 commit」 |
| 过期清理只在启动时跑一次 | 启动时跑一次，之后每小时一次 | 用户要求「后台定期清理」 |
| `--resume` 时恢复 Worktree 会话 | 启动时自动恢复：上次进入的 Worktree 仍存在时，主 Agent 直接在其中工作，并提示一行 | mycoder 的 `/resume` 恢复的是对话，与工作目录无关；Worktree 会话独立持久化 |
| 文件内容、系统提示词、项目指令、记忆都按绝对路径做缓存 key | 同左：主 Agent 进入/退出 Worktree 时，环境信息段、MYCODER.md 和笔记按目录绝对路径取（第一次进入时生成，之后复用），切回主目录得到与之前逐字相同的系统提示词 | 用户要求；切换不清缓存 |
| `/worktree` 输出走 `ui.println` | 走对话区提示行 | mycoder 的命令输出方式 |
| 非 git 目录启动时 stderr 警告「降级」 | 静默降级（写日志）；`/worktree` 和 `isolation: worktree` 的调用给出明确错误 | 在非 git 目录里使用 mycoder 很常见，不应每次启动都警告 |

## 目标

- **G1** Worktree 管理器封装完整生命周期：创建（含快速恢复）、进入、退出、删除；内部状态的修改互斥。
- **G2** 名字（slug）严格校验，防止模型输入触发路径遍历。
- **G3** Worktree 落在仓库内不被追踪的 `.mycoder/worktrees/<扁平名>/`，分支 `worktree-<扁平名>`；嵌套名里的 `/` 换成 `+`。
- **G4** 创建后做四类环境初始化（本地配置、git hooks、大目录链接、`.worktreeinclude` 列出的被忽略文件），全部尽力而为，失败只警告。
- **G5** 目录已存在时快速恢复：只读文件系统，不启动 git 子进程。
- **G6** 不切换进程目录：工作目录显式随每个工具调用传递；权限检查与工具执行按同一个目录解析路径。
- **G7** 路径相关的上下文（文件记录、环境信息、项目指令、笔记）以绝对路径为 key，进出 Worktree 不清缓存。
- **G8** 删除保护：有未提交修改或新 commit 时默认拒绝删除，必须显式放弃。
- **G9** 角色定义可声明 `isolation: worktree`：启动时自动建 Worktree、注入路径说明、在其中运行，结束后无变更则删除、有变更则保留并把路径和分支告诉主 Agent。
- **G10** 后台定期清理过期的临时 Worktree，三层过滤（命名、时间、变更）保证不误删。
- **G11** 当前 Worktree 会话持久化，下次启动时恢复；指向的目录不存在时清空。
- **G12** `/worktree` 命令让用户手动创建、列出、进入、退出、删除 Worktree；手动创建的不参与自动清理。
- **G13** 主 Agent 的工具列表与参数不变（不暴露 cwd 字段），既有测试不破坏。

## 功能需求

### 一、名字校验

- **F1** 名字规则：非空；总长 ≤ 64；按 `/` 分段，每段只含字母、数字、`.`、`_`、`-`，且不能是 `.` 或 `..`；不允许空段（即不允许 `//`、开头或结尾的 `/`）。不合法时报错并说明具体原因（中文）。
- **F2** 扁平名：把名字里的 `/` 换成 `+`，用于目录名和分支名（`team/alice` → 目录 `team+alice`、分支 `worktree-team+alice`）。

### 二、管理器

- **F3** 管理器绑定一个仓库根目录。构造时校验该目录是 git 仓库的根（`git rev-parse --show-toplevel` 与之相同，大小写和分隔符按平台规范化后比较）；否则失败，mycoder 在没有管理器的情况下照常启动。
- **F4** 构造时：确保 `.mycoder/worktrees/` 存在；读取会话文件（见 F24）；扫描 `.mycoder/worktrees/` 下的子目录，用快速恢复（F7）还原已有 Worktree 的列表。
- **F5** 每个 Worktree 记录：原始名字、绝对路径、分支名、基准引用、创建时的 commit、创建时间、是否手动创建。元信息保存在该 Worktree 私有的 git 目录中（不在工作目录里，不会出现在 `git status`），随 Worktree 删除。
- **F6 创建**：
  1. 校验名字；名字已在列表中则报错「Worktree 已存在」；
  2. 目录已存在 → 快速恢复（F7），返回；
  3. 否则执行 `git worktree add -B <分支> <目录> <基准>`（`-B`：上次残留的同名分支被重置而不是报错）。git 子进程关闭交互：`GIT_TERMINAL_PROMPT=0`、`GIT_ASKPASS` 置空、stdin 关闭；失败时清理残留目录并报错（含 git 的错误输出）；
  4. 执行创建后初始化（F8–F11），任何一步失败只记一条警告；
  5. 读出 HEAD commit，写元信息，加入列表。
- **F7 快速恢复**：读工作目录里的 `.git` 文件拿到私有 git 目录 → 读其中的元信息；没有元信息时按目录名作名字、视为手动创建；HEAD commit 通过读 `HEAD` 文件和 refs（含 packed-refs）得到。全程不启动 git 子进程。
- **F8 初始化 A（本地配置）**：主仓库存在 `mycoder.yaml`、`.mycoder/settings.local.yaml` 时复制到 Worktree 的同一位置；目标已存在则不覆盖。
- **F9 初始化 B（git hooks）**：主仓库配置了 `core.hooksPath`，或存在 `.husky/` 目录时，把对应目录的绝对路径写成该 Worktree **专属**的 `core.hooksPath`；主仓库自身的配置不变。都没有则跳过（默认的 `.git/hooks` 本来就被所有 Worktree 共享）。
- **F10 初始化 C（大目录链接）**：对 `node_modules`、`.venv`、`vendor`，主仓库存在且 Worktree 中不存在时创建链接：优先符号链接；Windows 上没有权限时用目录联接。
- **F11 初始化 D（被忽略但运行需要的文件）**：项目根有 `.worktreeinclude` 时，每个非空、非 `#` 开头的行是一个 glob 模式；列出主仓库中被忽略的文件，模式命中者（按相对路径或文件名匹配）复制到 Worktree 的同一相对位置；不覆盖已存在的文件。没有该文件则跳过。
- **F12 变更检测**：Worktree 有「变更」指：`git status --porcelain` 有输出（忽略 F10 创建的链接本身），或从创建时的 commit 到 HEAD 有新 commit。任何 git 命令出错都按「有变更」处理（宁可保留）。
- **F13 删除**：先拆掉 F10 的链接，再 `git worktree remove --force`，稍等后删除分支；`git worktree remove` 失败时直接删除目录并 `git worktree prune`。默认先做变更检测，有变更时报错「有未提交的修改或新的 commit」，Worktree 原样保留；显式「放弃修改」时跳过检测。正在作为当前会话的 Worktree 不能用删除入口删除（须先退出）。
- **F14 进入**：把一个已存在的 Worktree 设为当前会话（记录原目录、原分支与 commit、会话 id），持久化会话文件。不切换进程目录。已有其它会话时先要求退出。
- **F15 退出**：结束当前会话，持久化为空；可选同时删除（走 F13 的保护与「放弃修改」选项）；删除被拒时会话保持不变。
- **F16 自动清理**：对一个 Worktree：手动创建的一律保留；无变更则删除；有变更则保留，并返回其路径和分支。

### 三、工作目录与权限

- **F17** 权限检查按**本次调用的工作目录**解析相对路径（与工具执行一致）。主 Agent 在主目录时行为与 ch13 完全相同。
- **F18** 权限引擎可以派生一个以某个目录为沙箱根的视图：共享规则集（本会话批准的规则、settings 文件的规则）和「永久允许」的写入位置（主项目的 `settings.local.yaml`），只有沙箱根和相对路径的基准不同。
- **F19** 主 Agent 进入 Worktree 后，本次及以后的工具调用以 Worktree 为工作目录、沙箱根；退出后恢复主目录。工具列表和参数不变。
- **F20** 路径相关的上下文按目录绝对路径缓存：环境信息段（工作目录、git 状态等，在该目录第一次被用到时采集）、MYCODER.md 指令、项目笔记。主 Agent 进入 Worktree 时换成该目录的内容，退出时换回主目录的内容（与进入前逐字相同）。glob / grep 在主目录中搜索时跳过 `.mycoder/worktrees/`。

### 四、SubAgent 集成

- **F21** 角色 frontmatter 新增可选字段 `isolation`：取值 `worktree` 表示需要隔离；缺省或空为不隔离；其它值警告后按不隔离处理。角色列表的描述里为隔离角色标注「Worktree 隔离」。
- **F22** Agent 工具启动 `isolation: worktree` 的角色时：
  1. 没有管理器（非 git 仓库根）→ 工具返回错误，不启动；
  2. 用 `agent-a` + 7 位随机十六进制作为名字创建临时 Worktree（创建失败 → 工具返回错误）；
  3. 子 Agent 的工作目录、沙箱根都是该 Worktree，环境信息段是该 Worktree 的；
  4. 任务正文前加 Worktree 说明（F23）；
  5. 子 Agent 结束（完成、失败、达到轮次、取消）后自动清理（F16）；保留时在结果末尾追加 `[Worktree 保留在 <路径>，分支 <分支>]`；
  6. 前台、后台、超时/Esc 转后台都适用；SendMessage 续派一个已被清理的隔离 Agent 时，用同一名字重新创建 Worktree（路径不变），续派结束后再自动清理。
- **F23** Worktree 说明以 `<worktree-context>` 标签包住，写明父目录、自己的工作目录、父 Agent 提到的绝对路径需要把父目录前缀换成自己的目录、只能访问自己目录内的文件、编辑前先在本目录重新读取。

### 五、/worktree 命令

- **F24** `/worktree create <名字>`：创建手动 Worktree，提示路径和分支。
- **F25** `/worktree list`：每行 `名字  路径  分支` 加标记 `[当前]`、`[手动]`；没有时提示「没有 Worktree」。
- **F26** `/worktree enter <名字>`：进入（F14、F19），提示路径。
- **F27** `/worktree exit [--remove] [--discard]`：退出当前会话（F15）；`--remove` 同时删除，`--discard` 跳过变更保护。没有当前会话时提示。
- **F28** `/worktree remove <名字> [--discard]`：删除指定 Worktree（F13）。
- **F29** 子命令或参数错误时显示用法；回复进行中不可用（与其它改变界面状态的命令一致）；没有管理器时提示「当前目录不是 git 仓库根目录，Worktree 不可用」。命令本身不进对话历史。`/worktree` 成为第 14 个内置命令。

### 六、持久化与清理

- **F30** 会话文件 `.mycoder/worktree_session.json`，字段名小写下划线；原子写（先写临时文件再替换）；没有会话时内容为 `null`（清空而不删除）。
- **F31** 启动时读取：内容为 `null`/空 → 无会话；指向的目录已不存在 → 清空并警告一行；JSON 损坏 → 警告并清空，不影响启动。会话有效时，主 Agent 直接在该 Worktree 中工作，对话区提示「已恢复 Worktree 会话 <名字>」。
- **F32 过期清理**：遍历 `.mycoder/worktrees/`，三层过滤：① 名字匹配 `agent-a` + 7 位十六进制（只清临时 Worktree）；② 目录修改时间早于截止时间，且不是当前会话；③ 无变更（F12），且 HEAD 上没有「不属于任何其它分支、也不在任何远端」的 commit。三层都通过才删除；任何检查出错都保留。
- **F33** 启动后在后台跑一次过期清理（截止时间为 24 小时前），之后每小时一次；不阻塞启动和对话。
- **F34** 启动时若 `.mycoder/worktrees/` 或会话文件没有被 git 忽略，对话区提示一行，建议加入 `.gitignore`；不自动修改用户的 `.gitignore`。本仓库自己的 `.gitignore` 加上这两项。

## 非功能需求

- **N1** 主 Agent 的工具列表和参数稳定；主目录下的系统提示词与 ch13 逐字相同。
- **N2** 创建后初始化的失败不阻塞创建；只有 `git worktree add` 本身失败时创建才失败。
- **N3** 管理器的状态修改受锁保护；耗时的 git 操作按需持锁，不跨用户交互持锁。
- **N4** mycoder 不调用 `os.chdir`。
- **N5** 会话文件损坏只警告，不阻断启动；Worktree 功能不可用时其余功能照常。
- **N6** ch02–ch13 的既有测试全部通过。
- **N7** 错误消息和命令输出为中文；日志不记录提示词和文件内容。
- **N8** 只导入 Worktree 管理模块不会加载 TUI 框架。

## 不做的事

- Worktree 之间的合并策略（交给上层用 `git merge` / `cherry-pick`）
- 跨 Worktree 的代码同步、文件监视
- 多 Agent 并行编排 / Agent Team（下一章）
- 专用的合并工具
- 跨 mycoder 进程共享 Worktree 会话（同一仓库同一时刻只支持一个实例管理会话）
- git 操作的重试与退避（删除时等待 0.1 秒避开锁文件竞争即可）
- Fork 路径的隔离（Fork 继承父的上下文与工作目录）

## 验收标准

- **AC1** 名字 `alice`、`team/alice`、`v1.0`、`a_b` 合法；空、65 个字符、`..`、`./x`、`a//b`、`/x`、`a/`、`a b`、`a;b`、`../etc` 不合法且有原因（F1、F2）。
- **AC2** 在非 git 目录或仓库子目录构造管理器失败；在仓库根构造成功并建好 `.mycoder/worktrees/`（F3、F4）。
- **AC3** 创建 `alice` 得到 `.mycoder/worktrees/alice/` 和分支 `worktree-alice`；创建 `team/alice` 得到 `team+alice` 和 `worktree-team+alice`；重复创建报错；`git status` 看不到元信息文件（F5、F6）。
- **AC4** 目录已存在时创建/启动走快速恢复，期间不启动 git 子进程，名字、分支、基准 commit、是否手动都还原正确（F7）。
- **AC5** 初始化 A–D：`settings.local.yaml` 被复制；有 `.husky/` 时 Worktree 的 `core.hooksPath` 指向它而主仓库的配置不变；`node_modules` 在 Worktree 中是链接；`.worktreeinclude` 写 `*.env` 时被忽略的 `.env` 被复制；任何一步失败创建仍成功（F8–F11）。
- **AC6** 变更检测：干净时为无变更；改文件、新建文件、新 commit 都算有变更；链接本身不算；git 出错算有变更（F12）。
- **AC7** 有变更时删除被拒、目录还在；`--discard` 时目录和分支都被删除；删除不会动到主仓库的 `node_modules` 内容（F13）。
- **AC8** 进入不改变进程当前目录、写好会话文件；退出后会话文件内容为 `null`；退出并删除被拒时会话保持（F14、F15）。
- **AC9** 自动清理：手动创建的保留；临时且无变更的被删除；有变更的保留并返回路径和分支（F16）。
- **AC10** 工作目录不是项目根时，权限检查按该目录解析相对路径；派生视图的沙箱拒绝视图之外的路径、规则按视图内相对路径匹配、「永久允许」写入主项目的文件（F17、F18）。
- **AC11** 主 Agent `/worktree enter` 后，相对路径的读写落在 Worktree，系统提示词的工作目录是 Worktree；`/worktree exit` 后系统提示词与进入前逐字相同；工具列表不变；主目录 glob 不返回 `.mycoder/worktrees/` 下的文件（F19、F20）。
- **AC12** `isolation: worktree` 被解析；非法值警告并回落；角色描述带「Worktree 隔离」标注（F21）。
- **AC13** 隔离子 Agent：在临时 Worktree 中运行，任务正文以 `<worktree-context>` 开头；写文件只落在 Worktree，主目录不变；用绝对路径写主目录被沙箱拒绝；有变更时结果末尾带保留说明，无变更时 Worktree 被删除；后台运行同样如此；没有管理器时工具报错（F22、F23）。
- **AC14** `/worktree create/list/enter/exit/remove` 按 F24–F29 工作；`create ../etc` 被拒；`exit --remove` 在有修改时报错，加 `--discard` 后成功；`/help` 列出 14 个内置命令（F24–F29）。
- **AC15** 会话文件原子写、启动时恢复；目录被外部删除后启动时清空并警告；文件损坏时警告并清空（F30、F31）。
- **AC16** 过期清理只删除命名匹配、足够旧、无变更且没有独有 commit 的临时 Worktree；跳过当前会话；启动时在后台运行（F32、F33）。
- **AC17** `.gitignore` 缺少条目时启动提示；本仓库的 `.gitignore` 已包含两项（F34）。
- **AC18** `ruff check` 无错误、`pytest` 全部通过、断网测试通过、`mycoder --version` 为 0.14.0（N1–N8）。
- **AC19** 真实 deepseek 端到端：隔离子 Agent 改文件后主目录文件不变、Worktree 副本已变且被保留；只读任务后 Worktree 被自动删除；`/worktree` 手动流程与变更保护；进入 Worktree 后主 Agent 读到只在 Worktree 中的文件、退出后读不到。
