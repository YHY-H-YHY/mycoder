# ch12 Hook 生命周期挂钩系统 Checklist

> 每一项都通过运行测试、脚本或观察行为来验证；括号里写验证方式。

## 编译与测试

- [x] C1 `ruff check src tests scripts` 无错误（运行命令）
- [x] C2 `pytest -q` 全部通过（运行命令）
- [x] C3 断网运行 `pytest -q -p nonet` 全部通过，外部访问 0 次；HTTP 用例只连 127.0.0.1（运行命令）
- [x] C4 `mycoder --version` 输出 `mycoder 0.12.0`（运行命令）
- [x] C5 只导入 `mycoder.hook` 时，textual 不在 `sys.modules` 里（子进程测试）

## 匹配语法（F1–F4）

- [x] C6 `=git status` 命中 `git status`，不命中 `git status -s`（单元测试 + 权限测试）
- [x] C7 `~^npm (install|test)$` 命中 `npm install`，不命中 `npm run dev`（单元测试 + 权限测试）
- [x] C8 `!~^rm` 命中 `ls -lh`，不命中 `rm -rf .`；`!=foo`、`!git *` 嵌套正确（单元测试）
- [x] C9 `\=x`、`\~x`、`\!x` 按字面开头的 glob 匹配（单元测试）
- [x] C10 空模式、`!` 后为空、正则错误：该规则被跳过，警告里有规则文本和原因，同一文件的其它规则照常生效（权限加载测试）
- [x] C11 allow `Bash(!~^rm)` 不放行 `ls && rm x`；allow `Bash(~^git )` 不放行 `git status; rm y`；allow `Bash(=git status)` 放行 `git status`（权限测试）
- [x] C12 ch06 起的全部权限测试不改动、照常通过；自动生成的精确规则照常生效（运行全量测试）

## 加载与校验（F5–F8、F12–F15）

- [x] C13 两个文件的规则合并：项目级在前，同名时跳过后来的并给出警告；同一文件内的重名同样处理（单元测试）
- [x] C14 以下每一类错误都给出带文件和 Hook 名的警告，并且只跳过出错的那一条（单元测试）：YAML 错误、顶层不是映射、`hooks` 不是列表、条目不是映射、缺 name、name 不合法、未知字段、未知事件、缺 action、动作类型未知、动作缺字段、`if` 同时有 all_of 和 any_of、`if` 有其它键、原子条件缺 field 或 match、match 类型未知、not 缺 inner、正则错误、拦截事件配 async、timeout 格式错或越界、http 的 url 不是 http(s)、headers 不是字符串映射、body 模板用了属性访问
- [x] C15 文件不存在时没有警告；`/hooks` 只列出实际读到的来源（单元测试）
- [x] C16 条件求值：嵌套字段、缺失字段按空串、bool 转 true/false、`value: false` 能匹配 `is_error` 为 false、Windows 路径匹配 `**/*.py`、all_of / any_of（单元测试）

## 动作（F16–F23）

- [x] C17 shell：stdin 收到排好序的单行 JSON（含中文）；退出码 0 为 ok；拦截事件中退出码 2 为 blocked，原因取 stderr；非拦截事件中退出码 2 为 failed；退出码 1 为 failed；超时为 failed 且进程被终止（真实子进程测试）
- [x] C18 http：没有 body 时发 POST 加 JSON；body 模板渲染 `{event}`、`{tool_input[path]}`；2xx 加 `decision: block` 为拦截；2xx 加 `{}` 为放行；500 为 failed；连接被拒为 failed；超时为 failed（本地 HTTP 服务测试）
- [x] C19 prompt 进入待注入队列；subagent 只写占位日志（单元测试）
- [x] C20 执行器抛出意外异常时只写日志，分派按失败处理并继续执行下一条规则（引擎测试）

## 执行控制（F24–F27）

- [x] C21 同一事件的规则按顺序串行；拦截后不再执行后续规则（引擎测试）
- [x] C22 only_once：同一会话只执行一次（失败也算一次）；新会话重新计数（引擎测试 + Agent 测试）
- [x] C23 async 规则不等待结果，也不参与拦截；`drain` 等到时间后取消剩余任务（引擎测试）
- [x] C24 分派过程中被取消时，`CancelledError` 向外传播，shell 进程被终止（Agent 测试 + 真实子进程测试）

## 生命周期与集成（F9–F11、F28–F32）

- [x] C25 每个事件都在规定时刻触发，带规定的字段（Agent 测试 + 界面测试）：
  - SessionStart：启动、`/clear`；SessionResume：`/resume`；SessionEnd：`/clear`、`/resume`、退出时各一次；
  - UserPromptSubmit：只有普通消息触发，斜杠命令和 Skill 不触发；
  - Stop：只在正常结束时触发，取消、出错不触发，fork 只触发一次；
  - PreUserMessage：每次请求前，带 iteration；
  - PreToolUse / PostToolUse（含被拒绝的调用，`is_error` 为 true）；
  - PreCompact / PostCompact：manual 和 auto；
  - Notification：approval 和 error。
- [x] C26 PreToolUse 拦截（Agent 测试）：
  - 工具未执行，也没有询问权限；
  - 结果为失败，内容是 `[hook 名] 原因`；
  - 下一次请求的历史里能看到这个结果。
- [x] C27 PreToolUse 只对通过了参数校验、计划模式检查和白名单检查的调用触发（Agent 测试）
- [x] C28 注入（Agent 测试）：
  - SessionStart 的 prompt 出现在第一次请求的补充提醒里，不在第二次请求里；
  - 计划模式下排在计划提醒之后；
  - 不进入历史和存档。
- [x] C29 UserPromptSubmit 拦截（界面测试）：
  - 对话区显示 `[hook 名] 原因`，输入框里退回原文；
  - 历史不变，没有发出请求；
  - 等待期间按 Esc，同样退回原文、不显示「已取消」。
- [x] C30 没有 Hook 时：请求内容与 ch11 相同，不创建子进程，也不新增后台任务（Agent 测试）
- [x] C31 `/hooks`：分组、标记、来源都正确，空时显示「没有已加载的 Hook」，回复进行中也可用；内置命令共 13 条（命令测试 + 界面测试）
- [x] C32 启动（cli 测试）：
  - 加载警告打印到 stderr，并作为 ⚠ 提示显示；
  - 有项目级 Hook 时显示安全提示；
  - 坏配置不影响启动；
  - 退出后 SessionEnd 被执行，后台 Hook 最多等待 5 秒。
- [x] C33 日志里有 Hook 名、事件、结果，没有 payload 内容、HTTP 头和 api_key（单元测试 + 真机日志检查）

## 端到端（真实 deepseek，`scripts/acceptance/ch12/e2e.py`）

- [x] E1 PreToolUse shell 拦截 write_file：工具结果为 `[hook block-write] …`，文件没有被创建，模型继续回应；把同一 Hook 换成退出码 0 后，文件被创建
- [x] E2 SessionStart prompt：第一次请求的补充提醒里有注入文本，第二次请求没有
- [x] E3 PostToolUse async shell：模型写 `.py` 文件后，后台命令产生标记文件，对话不等待它
- [x] E4 UserPromptSubmit 拦截 `(?i)delete`：显示拦截提示，输入框退回原文，历史不变，没有发出请求
- [x] E5 Stop http：本地服务收到一次 POST，请求体中 `event` 为 Stop
- [x] E6 PreToolUse http：本地服务对 bash 返回 block，bash 被拦截，read_file 正常执行
- [x] E7 坏配置（async 配在 PreToolUse 上、未知事件、all_of 与 any_of 同时出现）：在进程内调用真实的 `cli.run`（只把 TUI 的运行替换掉，子进程会被全屏界面卡住），stderr 里有对应警告，启动没有因此中止
- [x] E8 `/hooks` 列出合并后的规则和两个来源；`/clear` 后 only_once 的 PreUserMessage 再次执行；日志检查通过
