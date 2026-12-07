# ch06 必须懂的工程事

ch06 给 mycoder 装上了**权限系统**。到 ch05 为止，模型可以写任意路径、执行任意命令，包括 `Remove-Item -Recurse C:\`。ch06 规定：一次工具调用在真正执行前，必须依次穿过五层检查：

```
① 危险命令黑名单 → ② 路径沙箱 → ③ 可配置规则 → ④ 权限模式兜底 → ⑤ 问用户
```

任何一层给出了「放行」或「拒绝」，就不再往下走（短路）。只有前面都说「需要确认」，才会弹窗问用户。

代码在新的 `src/mycoder/permission/` 包里：

| 文件 | 职责 |
| --- | --- |
| `blacklist.py` | 第 ① 层：一组正则，匹配高危命令 |
| `sandbox.py` | 第 ② 层：判断路径是否在项目目录内 |
| `rules.py` | 第 ③ 层：`Bash(git *)` 这类规则的解析、匹配、裁决 |
| `settings.py` | 读取三层配置文件（用户级、项目级、本地级） |
| `engine.py` | 把 ①~④ 串起来；记住用户的「本会话允许」「永久允许」 |
| `types.py` | 模式、裁决、选项等类型 |

第 ⑤ 层（问用户）不在这个包里，在 `agent/loop.py`，因为它要和界面打交道。

这一章最值得学的有三件事：

| | 要解决的问题 | ch06 的做法 |
| --- | --- | --- |
| ① 异步：中途停下来等人 | 循环跑到一半，要等用户点「允许」，可能等几分钟，还要能取消 | 用 `asyncio.Future` 当「约定」：Agent 等，界面填答案 |
| ② 安全判定的工程原则 | 怎么判断「安全」才不会被绕过 | 分层短路、默认最严、先解析再比较、复合命令拆开判 |
| ③ 状态：拒绝和「记住」 | 被拒了怎么办？用户说「以后都允许」存在哪？ | 拒绝变成结果回灌；放行规则分内存和文件两种 |

---

## 一、异步：循环中途停下来，等用户点按钮

### 1. 要解决的问题

模型要写文件，default 模式下需要用户确认。这时：

- Agent 的循环必须**停在这里**，等用户选择；
- 用户可能马上选，也可能去倒杯水、几分钟后才回来；
- 等待期间，界面要正常工作（能滚动、能看前面的内容）；
- 用户也可能不想选了，直接按 Esc 取消整个回合。

问题是：Agent 在后台任务里，按钮在界面上。**后台任务怎么「等」一个界面上的按钮？**

### 2. `asyncio.Future`：一张「取件单」

`Future` 可以理解为一张**取件单**：现在还没有结果，将来某个时刻会有人把结果填进去。

- 等待的一方：`await future`，在结果填进来之前一直挂起（不占资源，事件循环照常去干别的）；
- 填结果的一方：`future.set_result(值)`，等待方立刻被唤醒，拿到这个值。

ch06 的流程：

```python
# agent/loop.py：Agent 这一侧
async def _approve(self, p, verdict, emit) -> Choice:
    future = asyncio.get_running_loop().create_future()          # ① 开一张空的取件单
    emit(ApprovalRequested(p.call.id, p.display_name, _detail(p),
                           verdict.reason, verdict.choices, future))   # ② 把取件单随事件发给界面
    choice = await future                                        # ③ 等着，直到有人填结果
    ...
    return choice
```

```python
# tui/widgets.py：界面这一侧（ApprovalPrompt，待批准块）
def _choose(self, choice):                                       # 用户按了 1~4 或回车
    future = self.request.future
    if not future.done():
        future.set_result(choice)                                # ④ 填上结果 → Agent 被唤醒
```

```
Agent（后台任务）                             界面
  create_future()
  emit(ApprovalRequested(future)) ──事件──▶  显示待批准块：
  await future   ……挂起……                      ● Write(report.md)
                                                default 模式下文件写需要确认
                                                > 1. 允许本次
                                                  2. 本会话允许
                                                  3. 永久允许
                                                  4. 拒绝本次
                                              用户按 1
  ◀──────────── future.set_result(ALLOW_ONCE)
  被唤醒，继续执行 write_file
```

注意这里**两边互不认识**：Agent 不知道界面长什么样，界面也不知道 Agent 内部怎么跑。它们之间只通过「事件 + 取件单」沟通。这延续了 ch04 的解耦思路：事件流原本是单向的（Agent → 界面），`Future` 给它加了一条**回程通道**。

### 3. 等多久都没关系

`await future` 期间，后台任务是**挂起**的，不占 CPU，也不阻塞界面。用户等 3 秒还是 3 分钟，对程序没有任何区别。所以这里**不需要超时**。

对比 ch03：工具要超时，是因为外部进程可能永远不结束；而这里等的是人，人总会做出选择，或者按 Esc 取消。

### 4. 等待时按 Esc：取件单作废

用户在待批准块出现时按了 Esc：

```
turn.cancel()
 → 后台任务停在 await future 处，收到 CancelledError
 → future 本身也被取消（状态变成「已取消」）
 → CancelledError 往上冒：executor → _run 的 except CancelledError（ch04 的收尾逻辑）
 → 这个调用还没结果 → 补「已取消」占位结果 → 写入历史 → TurnEnded(CANCELLED)
```

界面这边，待批准块收到通知后变成「已取消」状态。还有一个小细节：如果用户恰好在取消的同时按了数字键，`future` 已经被取消了，再 `set_result` 会抛异常。所以界面在填结果前先检查一下：

```python
if not future.done():         # 已经被取消（或已经填过）就不再填
    future.set_result(choice)
```

> **往 `Future` 里填结果之前，先检查 `done()`。** 等待方可能已经不等了。

### 5. 需要确认的调用，单独成一批

ch04 讲过：连续的只读调用会合成一批，用 `gather` 并发执行。ch06 加了一条：**需要用户确认的调用，哪怕是只读的，也单独成一批。**

```python
# executor.py
needs_approval = asks is not None and asks[index] is not None
if call.concurrent_safe and not needs_approval:
    current.append(index)        # 只有「不需要确认」的只读调用才能合批
```

什么时候只读调用会需要确认？用户写了 ask 规则，比如 `Read(.env)`：读 .env 文件之前要问一下。

为什么要单独成一批？如果它和其他只读调用一起并发，就会出现：别的工具还在跑，屏幕上弹出确认框；或者同一批里有两个调用需要确认，同时弹出两个框。**一次只问一件事**，用户才不会搞混。

### 6. 一个真实的坑：焦点被抢走

验收时发现：待批准块出现后，用户如果按了 Shift+Tab（本来是切换模式的快捷键），焦点会从待批准块跳到输入框，之后再按数字键就没反应了，回合就卡在那里。

原因是：忙碌时「切换模式」被禁用，于是这个按键落到了 Textual 默认的行为上，也就是切换焦点。修复办法是：只要 Agent 就绪，Shift+Tab 始终由应用自己处理，忙碌时什么也不做，不让它「漏」下去；待批准块在作答前也吞掉 Tab / Shift+Tab。

> **「等待用户输入」的状态下，要确保用户的输入一定能到达等待的地方。** 一个按键被别的组件截走，表现出来就像「程序卡死了」。

### 记住这一点

> **后台任务等界面上的操作，用 `Future`：一方 `await`，另一方 `set_result`。等人不需要超时；取消时 `await` 处会抛出 `CancelledError`，沿用 ch04 的收尾逻辑即可；填结果前先检查 `done()`。**

### 自检

> **问**：待批准块出现时，用户什么都不做，去吃了个午饭。这一小时里 mycoder 在干什么？占 CPU 吗？
>
> **答**：后台任务挂起在 `await future` 上，什么都不做，不占 CPU。界面照常响应滚动等操作。用户回来按个数字键，`set_result` 唤醒后台任务，循环继续。

---

## 二、安全判定的工程原则

这一节不讲每条规则怎么写，而是讲**设计安全检查时的几条通用原则**。

### 1. 分层 + 短路，顺序很重要

```python
# engine.py，_check 的结构（简化）
# 1. 黑名单（只针对 bash，任何模式都生效）
if 命中黑名单:      return 拒绝
# 2. 沙箱（只针对文件类工具）
if 路径在项目外:    return 拒绝
# 3. 规则（deny > ask > allow）
if 命中 deny:       return 拒绝
if 命中 ask:        return 问用户
if 命中 allow:      return 放行
# 4. 模式兜底
return 按模式和工具类别决定：放行 或 问用户
```

**顺序决定了谁能推翻谁。** 黑名单排在最前面，所以：

- 用户写了 `Bash` 这条 allow 规则（允许所有命令）？没用，黑名单在规则之前就拒绝了；
- 切到 bypassPermissions 模式（什么都不问）？也没用，黑名单在模式之前就拒绝了。

这就是 spec 里说的「黑名单不可绕过」：它不是靠一个「不允许关闭」的开关实现的，而是靠**排在最前面**实现的。

第 ④ 层「模式兜底」只会给出「放行」或「问用户」，**从不直接拒绝**：

| 模式 | 只读 | 文件写 | 命令执行 |
| --- | --- | --- | --- |
| default | 放行 | 问 | 问 |
| acceptEdits | 放行 | 放行 | 问 |
| plan | 放行 | 问 | 问 |
| bypassPermissions | 放行 | 放行 | 放行 |

### 2. 默认最严（fail closed）

**拿不准的时候，按最危险的情况处理。** ch06 里这条原则出现了好几次：

```python
def categorize(tool_name, read_only) -> Category:
    if tool_name in WRITE_TOOLS: return Category.WRITE
    if tool_name in EXEC_TOOLS:  return Category.EXEC
    if read_only:                return Category.READ
    return Category.EXEC   # 不认识的工具：按最危险的「命令执行」处理
```

| 拿不准的情况 | 处理 |
| --- | --- |
| 不认识的工具 | 按「命令执行」类，default 模式下要问 |
| 文件工具的路径参数缺失或解析失败 | 直接拒绝（`BAD_PATH`） |
| 配置文件格式错误 | 跳过这个文件或这条规则，**绝不因此多放开权限** |
| 规则写错了 | 跳过这条规则 |

尤其是配置文件那一条。想象一下另一种写法：配置读取失败就当作「没有限制」。那么一个写错的 YAML 文件就能让所有 deny 规则失效。**出错时宁可多问，也不能多放。**

### 3. 路径沙箱：先解析，再比较

要判断「这个路径在不在项目目录里」，最直觉的写法是比较字符串前缀：

```python
str(path).startswith(str(project_root))     # ❌ 有三个漏洞
```

**漏洞 1：符号链接 / 目录联接（junction）**

项目里有一个链接 `D:\proj\docs`，它实际指向 `C:\Windows`。模型请求写 `docs\system.ini`：

```
字面路径：D:\proj\docs\system.ini     ← 看起来在项目里
真实路径：C:\Windows\system.ini        ← 实际在项目外
```

所以必须**先解析出真实路径，再比较**：

```python
real = Path(os.path.realpath(current))       # 解析所有链接，得到真实路径
```

**漏洞 2：目标文件还不存在**

模型要新建 `D:\proj\a\b\c\new.txt`，其中 `a\b\c` 这几层目录都还没创建。`realpath` 对不存在的路径无法解析链接。所以 ch06 的做法是：**往上找到最近的已存在的祖先目录，解析它，再把剩下的部分拼回去**：

```python
while not os.path.lexists(current):          # 一层层往上，直到找到存在的目录
    missing.append(current.name)
    current = current.parent
real = Path(os.path.realpath(current))       # 解析这个存在的祖先
for name in reversed(missing):               # 再把不存在的部分拼回去
    real = real / name
```

如果 `a` 本身是一个指向项目外的链接，解析祖先时就会暴露出来。

**漏洞 3：前缀相同但不是同一个目录**

```
项目根：  D:\proj
目标：    D:\project2\secret.txt
startswith("D:\proj")  →  True   ❌
```

所以比较时要加上路径分隔符：

```python
def contains(self, path) -> bool:
    key = os.path.normcase(str(path)).rstrip("\\/")
    return key == self._key or key.startswith(self._key + os.sep)   # 必须是 "D:\proj\" 开头
```

`os.path.normcase` 处理的是 Windows 不区分大小写的问题：`D:\PROJ\a.txt` 和 `D:\proj\a.txt` 是同一个文件。

> **路径安全检查的口诀：先变成绝对路径，再解析链接，再统一大小写，最后按「目录 + 分隔符」比较。**

（也要知道它的局限：检查和真正使用之间有一个很短的时间差。如果有人恰好在这个间隙里把目录换成链接，检查就被绕过了。这叫 TOCTOU 问题。对一个本地编程助手来说，这个风险可以接受。）

### 4. 复合命令：拆开判断，deny 和 allow 的标准不一样

用户写了一条 allow 规则 `Bash(git *)`，意思是「git 命令都可以直接执行」。模型发来：

```
git status; Remove-Item -Recurse src
```

如果把整条命令拿去匹配 `git *`，`*` 能匹配后面的任意字符，`Remove-Item` 就被顺带放行了。

所以 ch06 先把命令按 `;`、`&&`、`||`、`|`、换行**拆成几段**（引号里的不拆），再分别判断。而且 deny 和 allow 的标准**故意不对称**：

| 规则 | 什么时候生效 |
| --- | --- |
| deny / ask | **任意一段**命中就生效 |
| allow | **每一段**都被某条 allow 规则命中，才生效 |

```
git status; Remove-Item -Recurse src
  段 1：git status               → 命中 Bash(git *) ✓
  段 2：Remove-Item -Recurse src → 没有 allow 规则命中 ✗
  → allow 不成立 → 交给模式兜底 → default 模式下：问用户
```

这又是「默认最严」：**拒绝要宽松地触发，放行要严格地确认。**

> ⚠️ 局限：拆分只认 `; && || |` 和换行。像 `git log $(rm -rf x)` 这样用 `$(...)` 嵌进去的命令不会被拆开，整条会被当作一段，而这一段是以 `git` 开头的，`Bash(git *)` 就会放行它。所以**带通配符的 allow 规则本身就有风险**，spec 里也明确说了黑名单和拆分都是「启发式防御，不追求穷尽」。这也是为什么「本会话允许」「永久允许」只生成**精确**规则，不自动泛化成通配。

### 5. 规则合并：写在哪层不重要，deny 永远赢

规则可以写在三个文件里：

```
~/.mycoder/settings.yaml                 用户级
<项目>/.mycoder/settings.yaml            项目级（可以提交到 git，团队共享）
<项目>/.mycoder/settings.local.yaml      本地级（不提交，个人设置）
```

很多系统会规定「本地覆盖项目，项目覆盖用户」。ch06 没有这么做：**三层的规则合成一个集合，裁决只看 deny > ask > allow，和规则在哪一层无关。**

好处是简单、可预测：只要任何一层写了 deny，这个操作就一定被拒绝。团队在项目级写的 `Bash(git push --force*)` deny，个人在本地级写一条 allow 也推翻不了。层级只决定一件事：用户选「永久允许」时，新规则写到哪个文件（本地级）。

### 记住这一点

> **安全检查的几条原则：**
> 1. 分层短路，最不可商量的放最前面；
> 2. 拿不准就按最危险处理，出错时宁可多问，不可多放；
> 3. 路径先解析再比较；
> 4. 拒绝宽松触发，放行严格确认；
> 5. 承认启发式有局限，不要假装它是完美的。

### 自检

> **问**：用户切到了 bypassPermissions 模式，模型执行 `rm -rf /`，会怎样？
>
> **答**：被黑名单拒绝。黑名单是第 ① 层，在模式兜底（第 ④ 层）之前就短路了，任何模式和规则都放不开它。拒绝原因作为错误结果回灌给模型。

---

## 三、状态：拒绝变成结果，「记住」分两种

### 1. 拒绝不中断循环（延续 ch03）

ch03 定下的原则：工具出错是「结果」，不是「异常」。ch06 把**被拒绝**也当成一种出错：

```python
# loop.py 的 _gate：第 ①~④ 层拒绝的调用
if checked.decision is Decision.DENY:
    p = dataclasses.replace(p, error=ToolResult.error(checked.reason))
```

被拒的调用被标记成「准备阶段就失败了」，和 ch03 的「未知工具」「参数不是合法 JSON」走同一条路：**不执行，直接产出错误结果，按原顺序回灌**。第 ⑤ 层用户点了「拒绝本次」，也是同样的处理：

```python
USER_DENIED = "用户拒绝了本次调用。请换一种做法，或询问用户原因。"
```

拒绝原因写得很具体，并且区分来源，让模型知道该怎么调整：

| 来源 | 回灌给模型的原因（示例） |
| --- | --- |
| 黑名单 | 命中危险命令黑名单（…），已拒绝执行。这条限制不能通过配置或模式解除。 |
| 沙箱 | 路径在项目目录之外：..\outside.txt。只能访问 D:\proj 内的文件。 |
| deny 规则 | 命中 deny 规则 Bash(git push)，已拒绝。 |
| 用户 | 用户拒绝了本次调用。请换一种做法，或询问用户原因。 |

验收时的真实场景：模型想写项目外的文件，被沙箱拒绝，看到原因后，自己改成写到项目内的 `report.txt`，任务照样完成了。

### 2. 「记住」用户的选择：内存 vs 文件

用户的四个选项：

| 选项 | 执行吗 | 记住吗 | 存在哪 | 有效期 |
| --- | --- | --- | --- | --- |
| 1. 允许本次 | 执行 | 不记 | — | 只此一次 |
| 2. 本会话允许 | 执行 | 记 | **内存**（规则集合里加一条） | 退出 mycoder 就没了 |
| 3. 永久允许 | 执行 | 记 | 内存 + **本地级配置文件** | 重启后仍有效 |
| 4. 拒绝本次 | 不执行 | 不记 | — | — |

```python
def remember(self, tool_name, args, choice):
    texts = self.rules_for(tool_name, args)            # 为这次调用生成精确规则
    for text in texts:
        self.rules.add(Rule(..., Effect.ALLOW, "session"))   # 加进内存的规则集合
    if choice is Choice.ALLOW_ALWAYS:
        for text in texts:
            append_allow(self.local_path, text)        # 再写进 settings.local.yaml
```

几个细节：

- **只生成精确规则**：同意执行 `npm test`，记下的是 `Bash(npm test)`，不是 `Bash(npm *)`。命令里的字面 `*` 会被转义，防止它变成通配符。上一节说过，通配规则有风险，这个决定要留给用户自己手写；
- **复合命令每段一条**：同意 `npm install && npm test`，记下两条：`Bash(npm install)` 和 `Bash(npm test)`；
- **写文件失败不影响本次执行**：「永久允许」写配置文件失败（比如没有权限），只在日志里记一条警告，这次调用照样执行，内存里的规则也照样生效；
- **由 ask 规则触发的询问，只给两个选项**：只有「允许本次」和「拒绝本次」。因为 deny > ask > allow，新加的 allow 规则压不过那条 ask 规则，下次照样会问。给出「永久允许」只会误导用户。

### 3. 被拒的调用，参数不写进日志

验收时发现的第二个问题：ch04 的日志会记下工具的关键参数，比如 `tool read_file(C:\Windows\win.ini)`。被沙箱或黑名单拒绝的调用，也照样被记录了。修复后，**没有真正执行的调用只记工具名**：

```python
if call.error is not None:
    log.info("tool %s rejected", call.call.name)        # 被拒或参数非法：只记名字
else:
    log.info("tool %s(%s) %.2fs %s", call.call.name, call.key_arg, ...)
```

被拒的命令和路径往往正是敏感的东西（试图访问的系统文件、危险命令），没必要留在日志里。

### 记住这一点

> **拒绝也是一种结果，原因要具体，让模型能自己调整。**
> **「记住」要区分临时（内存）和永久（文件），而且只记精确的东西，不替用户做泛化。**

### 自检

> **问**：用户在本地级配置里写了 `Bash(npm *)` allow，项目级配置里有 `Bash(npm publish*)` ask。模型执行 `npm publish`，会怎样？
>
> **答**：要问用户，而且只有「允许本次」「拒绝本次」两个选项。ask 规则优先于 allow，与规则写在哪一层无关。

---

## ch06 小结

```
模型请求一次工具调用
  → ch04 的前置检查（工具存在、参数合法、计划模式）
  → ① 黑名单（bash）       ┐
  → ② 沙箱（文件类）        │ 分层短路；拿不准就按最严处理     ← 二
  → ③ 规则 deny>ask>allow  │ 复合命令拆段：拒绝宽松、放行严格
  → ④ 模式兜底              ┘
  → ⑤ 问用户：Future + 事件，await 等待，Esc 可取消              ← 一
  → 放行：执行；拒绝：变成错误结果回灌，循环继续                 ← 三
  → 「本会话允许」记在内存，「永久允许」写进本地配置，都只记精确规则
```

## 自检问题汇总

1. Agent 在后台任务里，按钮在界面上，Agent 是怎么「等」用户点按钮的？等待时按 Esc 会发生什么？
2. 为什么黑名单在 bypassPermissions 模式下也有效？
3. 判断路径是否在项目内，为什么不能直接用 `startswith`？至少说出两个原因。
4. `Bash(git *)` 为什么不会放行 `git status; Remove-Item src`？它有没有漏洞？
5. 「本会话允许」和「永久允许」分别把规则存在哪里？为什么只生成精确规则？

## 下一章预告

ch07 是 **MCP 客户端**：让 mycoder 能接入外部的工具服务器（比如数据库查询、浏览器控制）。工具不再全是自己写的，而是在运行时从外部进程「发现」的。新的挑战包括：管理外部进程的生命周期（启动、断线、退出时清理），以及和一个可能很慢、可能崩溃的外部进程通信。
