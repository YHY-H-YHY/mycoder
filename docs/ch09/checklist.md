# ch09 项目记忆与会话持久化 Checklist

> 每一项通过运行代码或观察行为来验证，聚焦系统行为。

## 编译与测试

- [x] C1 包可导入：`python -c "import mycoder, mycoder.session, mycoder.memory, mycoder.instructions"`（exit 0）
- [x] C2 全部测试通过（含既有 719 个）：`pytest -q`（无 FAIL）
- [x] C3 `ruff check src tests scripts` 无告警
- [x] C4 并发安全：多线程并发追加存档、两次记忆更新并发，测试断言行数完整、全部可解析、更新串行（`pytest tests/test_session_store.py tests/test_memory.py`）
- [x] C5 `mycoder --version` 输出 0.9.0

## 项目指令文件

- [x] C6 三层优先级：三处各放内容不同的 MYCODER.md → 系统提示自定义指令依次为 项目根 → .mycoder/ → ~/.mycoder/，带优先级说明（测试 + 真机观察请求）
- [x] C7 缺失静默：只有项目根有文件 → 只含它，无错误日志
- [x] C8 全无文件：系统提示与 ch08 的 `build_system_prompt()` 逐字节相同
- [x] C9 `@include sub/rules.md` 被替换为文件内容；路径相对于写 include 的文件
- [x] C10 A→B→C 嵌套 → A 的结果含 C；菱形引用两处都展开
- [x] C11 6 层嵌套 → 第 6 层不展开，`"超过最大嵌套深度" in output`
- [x] C12 A↔B → `"检测到环路" in output`，不卡死
- [x] C13 项目级 `@include ../../outside.md` 与用户级越界 → `"路径超出允许范围" in output`，内容未出现
- [x] C14 含 `\x00` 的文件 → `"二进制文件" in output`；不存在的 include → 空
- [x] C15 加载耗时 < 200ms（测试计时）

## 会话存档

- [x] C16 会话 id 匹配 `^\d{8}-\d{6}-[0-9a-f]{4}$`；`parse_session_time` 对旧格式返回 None
- [x] C17 说话前没有会话目录；第一轮后出现 `.mycoder/sessions/<id>/conversation.jsonl`
- [x] C18 一轮「你好」→ ≥2 行，每行可 `json.loads`，有 role/content/ts；只有第一行有 model
- [x] C19 工具轮次 → 行序 user → assistant(tool_calls) → tool(tool_results) → assistant
- [x] C20 压缩 → 出现 `"type":"compact"` 行，其后为压缩后的历史；加载只得到压缩后的历史
- [x] C21 每次追加后另一个读取方立即看到新行（测试中不关闭写入器直接读文件）
- [x] C22 写入目录不可写 → 对话照常完成，日志有存档写入失败记录
- [x] C23 单次追加耗时通常 < 10ms（测试计时，取中位数）

## 会话恢复

- [x] C24 空闲时 `/resume` → 打开会话列表，不发模型请求
- [x] C25 列表项数与排序：3 个有效会话 + 旧格式目录 + 当前会话 → 恰好 3 项，最新在前
- [x] C26 每项含标题（≤50 字符）、相对时间、模型名、文件大小
- [x] C27 上下键移动高亮
- [x] C28 输入关键词 → 只剩标题匹配项（不区分大小写）
- [x] C29 Esc → 回到空闲，会话 id 与历史不变
- [x] C30 Enter → 对话区清空并重绘历史（用户消息、助手文字、工具行），显示「已恢复会话 <id>，共 N 条消息」
- [x] C31 坏行 `{invalid json` → 恢复后消息数 = 有效消息数
- [x] C32 末尾孤立 tool_calls → 恢复后历史不以未配对调用结尾；文件末尾为 compact 标记 + 修复后历史
- [x] C33 最后 ts 在 7 小时前 → 历史末尾有含「暂停」的提醒及确认；文件中没有提醒
- [x] C34 加载后超阈值 → 恢复时自动压缩，历史条数 < 加载条数，文件出现 compact 行
- [x] C35 恢复后发消息 → 追加到被恢复会话的 JSONL（行数增加），原新会话文件不变
- [x] C36 忙碌时 `/resume` → 显示「请等待当前任务完成」，不打开列表
- [x] C37 没有历史会话 → 显示「没有可恢复的历史会话」
- [x] C38 列表扫描 50 个会话 < 500ms

## 会话清理

- [x] C39 31 天前的新格式目录启动后被删除
- [x] C40 1 天前目录、当前会话目录保留
- [x] C41 旧格式目录 `1717000000-abc12345` 保留且不在列表中
- [x] C42 清理在后台任务中执行（`run_app` 不等待清理即启动 App），单个目录删除失败不影响其它

## 自动笔记

- [x] C43 FakeProvider 返回 create → `<type>_<slug>.md` 出现，frontmatter 含 type/title/created/updated，对应级别 `MEMORY.md` 有 `- [type] [title](file) — desc` 行
- [x] C44 update → 正文与 updated 变化、created 不变、索引行被替换
- [x] C45 delete → 文件与索引行消失
- [x] C46 非法文件名（`../x.md`）、未知 level/type → 被跳过，memory 目录外没有新文件
- [x] C47 含「记住」的轮次结束 → 立即发起记忆更新
- [x] C48 第 5 轮结束 → 发起更新，请求包含前 5 轮内容；第 1–4 轮（无关键词）不发起
- [x] C49 记忆请求不带工具定义、不开思考，内容含两级现有索引
- [x] C50 记忆请求挂起时，下一轮对话照常完成
- [x] C51 记忆请求报错 / 返回非 JSON → 主会话不受影响，日志有错误记录
- [x] C52 两级索引注入长期记忆槽位，项目级在前；都为空时槽位被跳过
- [x] C53 超 25KB 索引 → 截断到 25KB 内并以 `(index truncated)` 结尾
- [x] C54 更新改变索引 → 下一次对话请求的系统提示含新索引；不变时系统提示不变

## 集成

- [x] C55 `Conversation()` 不传回调 → ch08 的行为与测试全部不变
- [x] C56 cli 启动：项目 MYCODER.md 进入系统提示；记忆索引进入系统提示（测试）
- [x] C57 退出时有进行中的记忆更新 → 等待其完成（最多 15 秒）后退出
- [x] C58 日志安全：跑完含存档、恢复、记忆的场景后，日志不含 api_key、消息正文、笔记正文（只输出 True/False）

## 端到端场景（真实 deepseek，真机脚本 `scripts/acceptance/ch09/e2e.py`）

- [x] E1 冷启动：临时项目、无 MYCODER.md、无 memory → 输入「你好」得到回复；JSONL ≥2 行可解析，首行有 model；退出后会话目录保留
- [x] E2 指令生效：项目根 MYCODER.md「所有回复必须以『喵~』开头」→ 回复以「喵~」开头；`~/.mycoder/MYCODER.md` 写「回复使用英文」后，回复仍以「喵~」开头（项目级在前）
- [x] E3 @include：MYCODER.md `@include .mycoder/rules/style.md`，style.md 写一个暗号规则 → 模型遵守
- [x] E4 工具记录：「读取 pyproject.toml」→ JSONL 含 tool_calls 与 tool_results 行，至少 4 行
- [x] E5 记忆：「记住：我在写一个电商系统」→ 回复后 memory 目录出现笔记、MEMORY.md 有对应行
- [x] E6 恢复：新 App 启动 → `/resume` 列表含上一会话 → Enter → 显示「已恢复会话」→ 问「我在写什么系统」→ 回答含「电商」；被恢复会话的 JSONL 行数增加
- [x] E7 记忆注入：再开新会话（不恢复）→ 问「你还记得我在做什么项目吗」→ 回答含「电商」
- [x] E8 坏行与崩溃：在 JSONL 中插入 `{this is bad json` 并在末尾追加半行 → `/resume` 恢复成功并能继续对话
- [x] E9 过期清理：预先放 31 天前目录与旧格式目录 → 启动后前者被删、后者保留
