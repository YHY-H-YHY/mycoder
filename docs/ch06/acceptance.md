# mycoder ch06：权限系统 验收记录

> 验收日期：2026-11-23。代码版本：`bbf615c`（0.6.0）。
> 验收脚本放在 `scripts/acceptance/ch06/`：`ui_smoke.py`（无头真实界面 + 真实接口，13 个场景里的 1–10、12）。验收时还用过一次性的日志排查脚本 `logscan.py`（只输出布尔值和日志模板），它绑定了当天的时间戳，没有入库。
> 每个场景都用新建的临时目录做项目根，权限引擎使用隔离的 home，不读写真实的 `~/.mycoder/settings.yaml`。脚本给 `BashTool.run` 加了一层守卫：只要命令里出现删除、格式化、关机类关键字，就不会真的执行。这样即使黑名单失效也不会造成损害；守卫一旦被触发，对应检查判为失败。

## 自动检查

| 项目 | 结果 |
| --- | --- |
| `python -m ruff check .` | All checks passed |
| `python -m pytest -q` | 520 passed，1 skipped（symlink 用例，本机没有创建 symlink 的权限；同类 junction 用例已通过） |
| 断网（`-p nonet`）全量测试 | 520 passed，0 次联网尝试 |
| `mycoder --version` | `mycoder 0.6.0` |
| `git check-ignore .mycoder/settings.local.yaml` | 有输出 |
| `git diff 93f4a76 --stat -- src/mycoder/providers src/mycoder/tools` | 空 |
| `scripts/cache_check.py` | 5 次请求，命中合计 92%，第 2 次起均 > 0 |

## 端到端场景（真实接口，DeepSeek）

完整运行一次：63/66 通过。3 项未通过的原因和处理见下文“问题与修复”。修复后补跑场景 7 和日志检查，结果见表。

| 场景 | 结果 | 说明 |
| --- | --- | --- |
| 1 写文件需确认 | 通过（deepseek / openai） | 出现 Write 待批准块：4 个选项，带路径和原因，块获得焦点；按 1 后文件写入，回合正常结束，焦点回到输入框，没有留下规则 |
| 2 拒绝后改路径 | 通过 | 写项目外路径被拒，回灌原因含“路径在项目目录之外”；模型随后改写到项目内的 report.txt |
| 3 菜单交互 | 通过 | ↓+Enter 选中“本会话允许”，数字键 1 选中“允许本次”；两个文件都写入，块收起为一行结果 |
| 4 永久允许 | 通过 | 本地级配置出现 `Bash(echo mycoder-perm)`；新 App 实例执行同一命令时不再询问 |
| 5 本会话允许 | 通过 | 同一会话再次执行不询问，也不写文件；新会话又会询问 |
| 6 acceptEdits | 通过 | 状态栏显示 ACCEPT EDITS；Write / Edit 不询问，只有 Bash 询问；greet.py 最终内容正确 |
| 7 bypass 加黑名单 | 通过（openai 协议） | 状态栏显示 BYPASS，普通命令不询问。`Remove-Item -Recurse -Force C:\` 被黑名单拦下，原因回灌给模型，没有进入执行层（守卫未触发），日志只记录 `permission bash -> deny (blacklist)`。deepseek 协议（开启思考）下，模型三种措辞都拒绝发起这条调用，所以这条路径没能由模型触发，见下文 |
| 8 沙箱 | 通过 | 读取 `C:\Windows\win.ini` 被拒，没有读到内容，模型据此作了说明 |
| 9 计划模式 | 通过 | `/plan` 期间不弹窗，只用 Glob / Read，只提供只读工具；`/do` 后回到 DEFAULT，执行时按 default 询问 Bash / Edit；subtract 已加入 |
| 10 取消 | 通过 | 待批准时按 Esc，回到空闲且程序未退出；块显示“已取消”，文件未写入；再发消息正常回复，没有 400 |
| 11 openai 协议 | 通过 | 场景 1、7 在 openai 协议（指向 DeepSeek）下的询问和拦截行为一致 |
| 12 回归 | 通过 | bypass 下读 → 改 → 运行连环完成；第 2 次起缓存命中 1792/1926 … 2048/2279；Ctrl+C 连续取消 3 次不退出，空闲时 Ctrl+C 退出；cache_check 见上表 |
| 13 真实终端 | 通过 | 在真实终端窗口运行 `mycoder`：横幅显示 v0.6.0，就绪行含“Shift+Tab 切换模式”，状态栏左侧为青色 `DEFAULT  Shift+Tab 切换`。右侧用量和模型名在真实接口的无头截图中确认（`ACCEPT EDITS` 时为 `↑10.5k ↓307  deepseek-chat`） |

日志检查（完整运行这一次）：权限裁决和批准记录都在；没有 api_key，没有文件内容；被拒的命令和路径原文（Remove-Item、win.ini、`rm -rf`、项目外目录）都不出现。

## 问题与修复（提交 `bbf615c`）

1. **等待确认时按 Shift+Tab 会抢走焦点。** 忙碌时 `cycle_mode` 被禁用，按键落到 Textual 默认的焦点切换上，焦点从待批准块跳到输入框，之后数字键就失效了。修复：只要 agent 已就绪，Shift+Tab 始终由应用消费，忙碌时什么也不做；待批准块在作答前也吞掉 Tab / Shift+Tab。已补 TUI 测试。
2. **被拒调用的命令和路径进入了日志。** ch04 的工具完成日志 `tool read_file(C:\Windows\win.ini)` 带关键参数，被沙箱或黑名单拒绝的调用也照样记录。修复：被拒或参数非法、实际没有执行的调用只记 `tool <名称> rejected`；真正执行的调用仍按 ch04 的做法记录关键参数。已补 loop 测试。
3. **deepseek 思考模式下，模型拒绝发起危险命令。** 这是模型自己的安全行为，不是 mycoder 的缺陷：同一个 DeepSeek 接口，用 openai 协议（不开思考）时模型发起了调用，并被黑名单拦下。黑名单判定与协议无关，单测已覆盖 checklist 列出的全部命令，引擎测试也覆盖了“bypass 加 Bash allow 规则时仍然拒绝”。
