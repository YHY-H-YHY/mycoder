# ch11 Skill 系统 Tasks

## 文件清单

| 操作 | 文件 | 职责 |
|---|---|---|
| 新建 | `src/mycoder/skills/{__init__,model,parser,catalog,active,render,tool,history}.py` | Skill 核心包 |
| 新建 | `src/mycoder/skills/builtin/{commit,review,test}/SKILL.md`、`review/checklist.md` | 内置样板 |
| 新建 | `src/mycoder/command/skills.py` | Skill 命令注册与重新注册 |
| 修改 | `src/mycoder/command/{model,registry,builtins,ui,__init__}.py` | `skill` 标记、`unregister`、删除 `/review`、新增 `/skills`、UI 协议 |
| 修改 | `src/mycoder/prompt/{modules,builder}.py` | 「可用 Skill」槽位 |
| 修改 | `src/mycoder/context/session.py` | `active_skills` |
| 修改 | `src/mycoder/tools/registry.py` | `specs(allowed, always)` |
| 修改 | `src/mycoder/agent/loop.py` | 钉住、收窄、拦截、fork |
| 修改 | `src/mycoder/tui/app.py`、`tui/resume.py` | 运行 Skill、热更新、选择模型；去掉 REVIEW_DIRECTIVE |
| 修改 | `src/mycoder/cli.py` | 加载、校验、注册、提示 |
| 新建 | `tests/test_skills_{parser,catalog,render,tool}.py`、`tests/test_loop_skills.py`、`tests/test_tui_skills.py` | 测试 |
| 修改 | `tests/test_command_builtins.py`、`test_command_registry.py`、`test_tui_commands.py`、`test_tui.py`、`test_cli.py`、`test_prompt_builder.py`、`test_tui_resume.py`（如有引用） | 适配 |
| 修改 | `README.md`、`pyproject.toml`、`src/mycoder/__init__.py` | 文档、版本 0.11.0 |
| 新建 | `scripts/acceptance/ch11/e2e.py`、`docs/ch11/acceptance.md` | 验收 |

## T1: 数据模型

**文件：** `skills/model.py`　**依赖：** 无

1. 定义 `NAME_RE`、`ExecMode`、`ForkContext`、`Tier`（`label` 属性：项目/用户/内置）。
2. 定义冻结的 dataclass `Skill`，包含 plan 中的全部字段，以及 `directory` 属性和 `resources()`。`resources()` 用 `os.walk` 遍历，按路径排序；深度超过 3 层的不进入；跳过以 `.` 开头的条目和 `__pycache__`；排除入口文件；最多返回 50 个，路径用 posix 形式。

**验证：** `python -c "import mycoder.skills.model"` 成功。

## T2: 解析

**文件：** `skills/parser.py`　**依赖：** T1

1. `split_frontmatter(text)`：去掉 BOM，统一换行符。第一行必须是 `---`，在后面找到单独一行的 `---`；`yaml.safe_load` 的结果必须是 dict（空 frontmatter 视为缺字段）。不满足时抛 `SkillParseError`（缺少 frontmatter / 没有结束标记 / YAML 格式错误 / 不是映射）。
2. `parse_skill(path, tier, is_directory)`：
   - 读取前先检查大小，超过 256 KB 报错；
   - 读取失败、不是 UTF-8 时报错；
   - 校验字段：name 匹配 NAME_RE；description 是非空字符串，多行合并为一行；tools 可以是列表（每项非空字符串）或逗号分隔的字符串（去空白、去空项），用元组保存；mode、context 取枚举值，非法报错；model 是非空字符串或不写。
3. 错误消息用中文，形如「缺少 name」「mode 取值非法：xxx（可选 inline、fork）」。

**验证：** T13 的解析测试全绿。

## T3: 目录（Catalog）

**文件：** `skills/catalog.py`　**依赖：** T2

1. `SkillRoots.default(cwd)`：项目级是 `cwd/.mycoder/skills`，用户级是 `paths.mycoder_home()/skills`，内置是 `Path(__file__).parent/"builtin"`。
2. `_candidates(root)`：根目录下按名字排序。`*.md` 文件作为单文件型；含 `SKILL.md` 的子目录作为目录型。不存在的根目录返回空。
3. `load()`：按 `ordered()` 的顺序扫描。解析失败时加一条警告「跳过 Skill 文件 {path}：{原因}」，并写 warning 日志（只记路径和原因类别）。同级重名时给出警告；跨级同名只写 info 日志。最后记录指纹，写日志「skills loaded: n (skipped m)」。
4. 实现 `skills`、`get`、`names`。
5. `fresh(name)`：重新 `parse_skill` 原路径，并做三项检查：解析是否成功、名字是否没变、白名单是否合法（已知工具集合非空时才检查）。任何一项失败，返回 `(缓存, 警告)`；成功则更新缓存并返回 `(新版本, None)`。
6. 实现 `changed()` 和 `reload()`。`reload()` 记下旧的 `{name: (path, body, frontmatter 字段)}`，重新 `load()`，计算 `CatalogDiff`，返回 `(diff, 警告)`。
7. 实现 `set_known_tools`、`tool_errors`、`reject_unknown_tools`。错误文案：「Skill {name}（{path}）：tools 中的 {tool} 不存在。可用工具：…」。

**验证：** T13 的目录测试全绿。

## T4: 激活态、渲染与 fork 历史

**文件：** `skills/active.py`、`skills/render.py`、`skills/history.py`　**依赖：** T1

1. `ActiveSkills`：内部用 list 保存，同名时原位替换。`allowed_tools()` 在没有激活项、或任一项 `tools is None` 时返回 None，否则返回白名单的并集。
2. `render_body`：
   - 先替换 `$SKILL_DIR`；
   - 正文含 `$ARGUMENTS` 时替换为参数；
   - 不含、但参数非空时，在末尾追加「## 用户输入」一节和参数。
3. `catalog_section`：
   - 开头是标题「# 可用 Skill」；
   - 接着一段说明：先调用 load_skill 加载匹配的 Skill，完整规程会出现在环境信息「已激活的 Skill」一节；也可以由用户输入 /名字 运行；
   - 然后每个 Skill 一行 `- name：description`。

   列表为空时返回空字符串。
4. `active_section`：
   - 开头是标题「# 已激活的 Skill」和一句「按这些规程执行，冲突时以规程为准」；
   - 每个 Skill 一个「## Skill：name」小节。目录型的小节先写一行目录和附带文件，并说明附带文件用 `load_skill(name, file)` 读取，然后是正文。
5. `active_entry(skill, args)` 返回 `ActiveSkill`。同时定义 INLINE_TRIGGER、FORK_SUFFIX、FORK_REQUEST、FORK_FAILED 四段文案。
6. `fork_history`：
   - `none` → `[]`；
   - `full` → 整个列表的副本；
   - `recent` → 找到所有 role 为 user 的位置，从倒数第 3 个开始截取；不足 3 个就取全部。

**验证：** T13 的渲染测试全绿。

## T5: load_skill 工具

**文件：** `skills/tool.py`、`skills/__init__.py`　**依赖：** T3、T4

1. 定义 `LoadSkillTool`：
   - description：「加载一个 Skill：激活后完整规程会出现在环境信息中；传 file 时读取该 Skill 附带的文件」。
   - parameters：`name` 必填，`file` 可选。
2. `run`：
   - **name 不存在**：返回错误「未知 Skill：x。可用：a, b」，没有任何 Skill 时说明没有可用的 Skill。
   - **没有传 file**：`fresh(name)` 后调用 `activate(skill)`，返回「已激活 Skill「x」，完整规程已加入环境信息。」；目录型追加附带文件列表；`fresh` 有警告时一并附上。
   - **传了 file**：单文件型直接报错；否则解析路径并 resolve，检查它在目录内、是文件、不超过 100 KB、能按 UTF-8 解码，通过后返回内容。summary 写成「读取附带文件 file」。
3. `__init__.py` 导出所有公开名字。

**验证：** T13 的工具测试全绿。

## T6: 内置样板

**文件：** `skills/builtin/...`　**依赖：** T2

1. `commit/SKILL.md`：inline，tools 为 bash、read_file、grep、glob。SOP 分步：
   - 用 git status、git diff 看改动；只暂存与任务相关的文件，不用 `git add -A`；
   - 看 git log 了解提交风格；
   - 提交信息格式为 `<type>(<scope>): <subject>`，正文说明原因；
   - 不 push、不 amend、不跳过 hook；
   - 最后报告提交的 hash；
   - 写入 `$ARGUMENTS`。
2. `review/SKILL.md`：fork，context 为 full，tools 为 read_file、grep、glob、bash。SOP：
   - 第一步调用 `load_skill(name="review", file="checklist.md")` 取得清单；
   - 用 git diff 和读取文件确认改动；
   - 只审查不修改；
   - 输出按严重程度分组，每条写清位置、问题和建议；
   - 最后一条回复就是审查结果。

   `review/checklist.md` 是审查清单。
3. `test/SKILL.md`：fork，context 为 recent，tools 为 bash、read_file、glob、grep。SOP：
   - 按标志文件识别项目类型（pyproject.toml/pytest、package.json、go.mod、Cargo.toml、pom.xml/build.gradle、Makefile）；
   - `$ARGUMENTS` 非空时只跑匹配的测试；
   - 不修改文件；
   - 汇总通过和失败数，以及失败的用例、原因和位置。

**验证：** `Catalog(SkillRoots(空, 空, builtin)).load()` 没有警告，3 个 Skill 的字段与 spec F6 一致（T13）。

## T7: prompt、session 与 registry 改动

**文件：** `prompt/modules.py`、`prompt/builder.py`、`context/session.py`、`tools/registry.py`　**依赖：** T4

1. 槽位 90 改名为「可用 Skill」，`build_system_prompt` 增加 `skills=""` 参数。
2. `SessionRuntime.__init__` 增加 `self.active_skills = ActiveSkills()`。
3. `ToolRegistry.specs` 增加 `allowed` 和 `always` 两个参数。

**验证：** 现有的 `test_prompt_builder`、`test_tool_registry`、`test_context_session` 全绿。

## T8: Agent 钉住与收窄

**文件：** `agent/loop.py`　**依赖：** T5、T7

1. 构造参数加 `catalog`、`skills_text`；传入 catalog 时注册 `LoadSkillTool`（已存在就跳过）。
2. 新增 `_rebuild_stable()`，`_remember` 改为调用它。
3. 新增 `set_skill_catalog`、`activate_skill`、`_system()`、`_tools(mode)`、`allowed_tools()`。
4. `_run`：每次迭代开头计算 `tools = self._tools(mode)`。`_request`、`_estimate`、`_compact` 内部改用 `self._system()`。
5. `_prepare`：加入白名单拦截，错误文案 `SKILL_BLOCKED = "当前激活的 Skill 未开放工具 {name}，本次调用未执行。可用工具：{tools}"`。
6. `needs_compaction`、`_run_compact` 改用 `_tools`。

**验证：** `test_loop*.py` 全绿；T14 前半部分全绿。

## T9: fork 执行

**文件：** `agent/loop.py`　**依赖：** T8

1. 实现 `start_fork(skill, args, mode=Mode.DEFAULT, provider=None) -> Turn` 和 `_run_fork`，步骤见 plan。
2. 写日志：「skill fork %s: context=%s tools=%s model=%s」，只记名字、计数和模型名。

**验证：** T14 中 fork 部分全绿（三种 context、工具列表、主历史多出两条、取消、指定 provider）。

## T10: 命令包

**文件：** `command/model.py`、`registry.py`、`skills.py`、`builtins.py`、`ui.py`、`__init__.py`　**依赖：** T3

1. `Command` 增加 `skill: bool = False`；`Registry` 增加 `unregister(name)`。
2. 实现 `sync_skill_commands`。冲突时的提示文案：「Skill {name} 与内置命令 /{owner} 同名，未注册斜杠命令（模型仍可通过 load_skill 加载）」。
3. `builtins`：删除 review 和 REVIEW_DIRECTIVE；新增 `skills` 命令，说明为「列出可用的 Skill（* 表示已激活）」。输出格式：
   - 第一行「可用 Skill（* 已激活）：」；
   - 之后每行一个 Skill：标记位（`*` 或空格）、名字、模式、来源、说明，按显示宽度用 `pad` 对齐；
   - 没有 Skill 时提示 `NO_SKILLS = "没有可用的 Skill"`。
4. UI 协议加三个方法。

**验证：** 调整后的 `test_command_*` 全绿。

## T11: TUI 接入

**文件：** `tui/app.py`、`tui/resume.py`　**依赖：** T8、T9、T10

1. 新参数 `skills`。`_activate` 时把 catalog 和目录文本传给 Agent，并调用 `set_known_tools`。
2. 实现 UI 的 `run_skill`、`skills`、`active_skills`，以及 `_provider_for`。
3. 实现 `refresh_skills()`，在提交输入的开头和输入框内容等于 `/` 时调用。没有 agent 时只更新 catalog 和命令。
4. resume.py 的 SHOWN_AS 只保留 `/do`。

**验证：** T15 全绿。

## T12: CLI 接入

**文件：** `cli.py`　**依赖：** T10、T11

1. `run` 加载 catalog，并传给 `run_app`。
2. `run_app` 做白名单校验（失败时返回 1，并向 stderr 打印「Skill 校验失败：」开头的每一条错误）、调用 `sync_skill_commands`、组装提示列表，把 skills 传给 App。
3. 记日志：skills 数量和失败数量。

**验证：** `test_cli` 全绿（含新增的校验失败用例）。

## T13: Skill 核心单元测试

**文件：** `tests/test_skills_parser.py`、`test_skills_catalog.py`、`test_skills_render.py`、`test_skills_tool.py`　**依赖：** T1–T6

覆盖以下内容：
- **解析**：合法文件；tools 两种写法；每一类错误；BOM 和 CRLF；超过 256 KB。
- **附带文件**：50 个、3 层的限制，隐藏文件和 `__pycache__`。
- **目录**：三级覆盖和逐级删除；同级重名；解析失败时不影响其它 Skill。
- **fresh**：成功重读；改坏后回退并给出警告；名字变化；白名单变坏。
- **热更新与校验**：changed/reload 的 diff；tool_errors 和 reject_unknown_tools；内置样板。
- **渲染**：占位符；目录段和激活段的格式与空值；ActiveSkills 的原位替换和并集。
- **fork_history**：三种 context，且 recent 结果的第一条一定是用户消息。
- **load_skill**：激活；未知名字；file 读取；越界、过大、二进制文件；单文件型没有附带文件；read_only。
- **依赖检查**：用子进程确认 `mycoder.skills` 不导入 textual；`NAME_RE` 与 command 包的一致。

**验证：** `pytest -q tests/test_skills_*.py` 全绿。

## T14: Agent 测试

**文件：** `tests/test_loop_skills.py`　**依赖：** T8、T9

覆盖以下内容：
- **系统提示词**：有 Skill 时 stable 含目录、不含正文；没有 Skill 时与 ch10 相同。
- **load_skill 激活**：下一次请求的环境段里有正文，工具结果里没有；激活两个 Skill 的顺序；同名原位替换。
- **工具收窄**：工具列表等于白名单加 load_skill；有不限制的 Skill 时不收窄；计划模式下也有 load_skill。
- **拦截**：调用白名单外的工具被拦截，且工具没有执行；load_skill 不需要确认。
- **压缩**：压缩后指令仍在。
- **新会话**：`switch_session` 之后指令清空。
- **fork**：
  - none、recent、full 三种 context 下子请求的消息；
  - 子请求的工具列表；
  - 主历史多出两条消息，最后一条是子对话的最终回复；
  - 子对话出错或没有输出时写「未完成」；
  - 取消时写「已取消」；
  - 传入的 provider 被使用；
  - 用 load_skill 加载 fork Skill 时只钉住、不开子对话。

**验证：** `pytest -q tests/test_loop_skills.py` 全绿。

## T15: 界面测试与旧用例迁移

**文件：** `tests/test_tui_skills.py` 和需要调整的旧测试　**依赖：** T11、T12

1. **新增用例**：
   - `/help` 和补全菜单里有 Skill 命令（以 `[skill]` 结尾）；
   - inline：对话区显示的文字、请求内容和激活的正文（含参数）；
   - fork：对话区显示子对话的工具行，主历史和存档都只多两条；
   - 回复进行中运行 Skill 命令被拒绝；
   - `/skills` 的输出和 `*` 标记；
   - `/clear` 清掉已激活的 Skill；
   - 热更新：新增、修改、删除文件，以及改坏后回退；
   - 与内置命令同名时的提示；
   - 运行中热更新引入不存在的工具时，只拒绝这个 Skill；
   - 指定模型：用供应商名时使用该供应商，用模型名时替换模型。
2. **旧用例迁移**：
   - ch10 中 `/review` 相关的用例改为 `/skills`，或删除；
   - `COMMAND_NAMES` 里的 `/review` 换成 `/skills`；
   - `test_cli` 改为断言 12 条内置命令加 3 条 Skill 命令，并新增白名单校验失败的用例。

**验证：** `pytest -q` 全绿。

## T16: 文档、版本与验收

**依赖：** T1–T15

1. README 增加「Skill」一节：文件格式、三级目录、两种模式、白名单、内置样板、`/skills`、热更新。版本改为 0.11.0。
2. 写 `scripts/acceptance/ch11/e2e.py`，用真实 deepseek 跑以下场景：
   - E1：启动后的目录和 `/skills`；
   - E2：模型主动调用 load_skill；
   - E3：inline 运行 `/commit`，在临时 git 仓库里真实提交；
   - E4：fork 运行 `/review`，主历史只多两条；
   - E5：fork 运行 `/test`，在临时 Python 项目里跑测试；
   - E6：热更新（修改、新增、删除）；
   - E7：`/clear` 清空已激活的 Skill，白名单收窄后又恢复；
   - E8：白名单中有不存在的工具，真实 cli 以退出码 1 结束；
   - 另外检查日志里没有正文和参数。
3. 写 `docs/ch11/acceptance.md`，勾选 checklist，在 `scripts/acceptance/README.md` 加上 ch11 一行，然后提交。

**验证：** e2e 全部 PASS；`ruff check`、`pytest -q`、`pytest -q -p nonet` 全绿；`mycoder --version` 输出 0.11.0。

## 执行顺序

```
T1 → T2 → T3 → T5 → T8 → T9 → T11 → T12 → T15 → T16
      ↘ T6   T4 ↗  T7 ↗      T10 ↗
T13 在 T6 之后，T14 在 T9 之后
```
