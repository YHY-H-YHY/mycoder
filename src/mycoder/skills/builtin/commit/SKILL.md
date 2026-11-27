---
name: commit
description: 查看当前改动，按约定式提交规范写提交信息并提交
tools: [bash, read_file, grep, glob]
mode: inline
---
按下面的步骤把当前改动提交到 git。

1. 运行 `git status --short` 和 `git diff --staged --stat` 了解改动。
   - 已有暂存内容：只提交暂存的部分。
   - 没有暂存内容：运行 `git diff --stat` 查看未暂存的改动，用 `git add <文件>` 逐个暂存与本次任务相关的文件。不要用 `git add -A` 或 `git add .`，不要暂存密钥、日志、构建产物等无关文件。
   - 没有任何改动：直接告诉用户没有可提交的内容，结束。
2. 运行 `git diff --staged` 阅读具体改动；需要上下文时用 read_file 读相关文件。
3. 运行 `git log --oneline -10`，参考仓库已有的提交风格和语言。
4. 写提交信息：
   - 第一行：`<type>(<scope>): <subject>`，type 取 feat、fix、docs、refactor、test、chore、perf 之一，scope 可省略，subject 不超过 72 个字符、说清做了什么。
   - 改动不止一处时，空一行后用正文简要说明为什么改、改了哪些部分。
   - 语言跟随仓库已有提交；没有历史时跟随用户的语言。
5. 用 `git commit -m "<第一行>" -m "<正文>"` 提交（没有正文时只用一个 -m）。
6. 不要 push，不要 `--amend`，不要用 `--no-verify` 跳过 hook。hook 失败时报告原因，不要绕过。
7. 最后用一两句话报告：提交的短 hash（`git log -1 --oneline`）和提交信息第一行。

用户的补充要求（可能为空）：$ARGUMENTS
