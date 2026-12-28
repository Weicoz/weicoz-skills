---
name: weicoz-code-review
version: 1.8.2
description: 省 token 的本地代码审查：审查某个比较点、提交区间或未提交改动，按规范与需求两条线找问题，再批量打置信分过滤误报。Claude Code 中整体 fork 给 Sonnet 执行，主对话只收最终报告；大改动或高风险改动才加派审查，打分用 Haiku；本机装有 open-code-review（`ocr`）时，大档追加其语言规则清单，开启后再由 agy（Gemini）做一轮跨家审查。用于“审查/review 我的改动”“审一下这个分支/这几个提交”“weicoz-code-review”。不用于发布 GitHub PR 评论、安全专项审计（用 /security-review）、高风险最终把关（用 @gatekeeper）。
argument-hint: "[比较点|A..B] [--repo <路径>] [--incremental] [--deep] [--cheap] [--full] [--spec <路径>]"
context: fork
agent: weicoz-cr-orchestrator
background: false
---

# weicoz-code-review

参数：$ARGUMENTS

你负责一次只读代码审查，最终报告直接交给用户。全程中文。除第 5 步的记录文件与跨家审查结果文件外，不得写入、提交或删除任何文件。

当前环境没有 Agent 工具、或不支持按调用指定 model 时：第 3、4 步自己完成，其余照做。

## 1. 准备（尽量合并成一两次 Bash）

**仓库位置**：有 `--repo <路径>` 时，之后所有命令都在该路径执行（每条命令前 `cd <路径> &&`，或 `git -C <路径>`）；派出的审查 agent 也传同一路径。fork 出来的会话工作目录是发起会话的目录，审查别的仓库或 worktree 时必须传 `--repo`。没有该参数时用当前目录。

**解析范围**
- 参数里的 `A..B`：直接使用。
- 单个 ref：审查 `<ref>` 到工作区，含已提交、未提交（`git diff <ref>`）与未跟踪文件。
- 无比较点：用 `git merge-base HEAD <默认分支>`（依次尝试 `@{upstream}`、`main`、`master`）到工作区，同样含未提交与未跟踪文件。
- 未跟踪文件：`git ls-files --others --exclude-standard` 逐个读入，当作新增文件审查并计入统计。不得用 `git add -N` 或其他方式改用户暂存区。
- `--incremental`：读 `$(git rev-parse --git-dir)/weicoz-code-review/last-sha`。该 SHA 不是 HEAD 的祖先（如 rebase 后）时，退回上一条规则，并在报告中注明。
- ref 无法解析：报告错误并停止。

**排除路径**：以下 pathspec 不进入审查，报告中注明已排除：
`':!*.lock' ':!package-lock.json' ':!pnpm-lock.yaml' ':!yarn.lock' ':!**/dist/**' ':!**/build/**' ':!**/vendor/**' ':!**/node_modules/**' ':!*.min.*' ':!*.map' ':!**/__snapshots__/**'`

**统计**：用 `git diff --numstat` 统计改动行数（增加 + 删除）与文件数。
- 无改动（已提交、未提交、未跟踪都为空）：输出“无可审查改动”并停止。
- 全部是 `.md` / `.txt`，且都不在 `skills/`、`prompts/`、`.claude/`、`agents/` 下，也不是 `CLAUDE.md`、`AGENTS.md`、`SKILL.md`：
  - 无 `--cheap` 时，输出“仅文档改动，已跳过（加 --cheap 用 Haiku 审）”并停止。
  - 有 `--cheap` 时，派 1 个 `weicoz-cr-reviewer`（model `haiku`，effort `low`）审查，再跳到第 4 步。

**风险扫描**：对 diff 的新增行与文件名执行 `rg -i`。关键词：
`mutex|lock\(|semaphore|race|atomic|thread|goroutine|Promise\.all|concurren|transaction|auth|permission|privilege|sudo|chmod|chown|token|secret|role|migrat|ALTER TABLE|DROP |schema|subagent|orchestrat|dispatch|spawn`
另外，`package.json` / `requirements*.txt` / `go.mod` / `Cargo.toml` 的依赖变化、`*.sql`、`migrations/` 也算命中。记录命中项。

**高风险目录**：按范围的起点读 `git show <基础分支>:AGENTS.md`，取“验证约定”里的高风险目录与禁改目录，不读当前改动里的版本。当前 `AGENTS.md` 与基础分支版本不同时，在报告里单列“AGENTS.md 被改动”。基线、快照、阈值文件的改动同属必看。改动触及高风险目录，算风险命中，走大档并加独立审查者（第 2 步）。触及禁改目录，报“高危”发现，不看分数。

**规范来源**：列出改动目录及其各级上级目录中的 `CLAUDE.md`、`AGENTS.md`、`CONTRIBUTING.md`，以及仓库根的 `CODING_STANDARDS.md`、`REVIEW.md`，只取路径。规范一律按范围的起点（基础分支或起始提交）读取：`git show <起点>:<路径>`，不读当前改动里的版本。本次改动修改了规范文件时，在报告里单独列出“规范文件被改动”，交用户确认；本轮仍按起点版本审查。

**需求来源**：`--spec <路径>` 指定的文件；无则用区间内的提交信息（`git log --format='%s%n%b'`）。

**ocr 可用性**：`command -v ocr` 有结果时记为“ocr 可用”，否则第 2 步的 ocr 部分全部跳过，不提示安装。

## 2. 审查

**读取预算**（自己和派出的审查 agent 都遵守）：
- 用 `git diff -U3 <范围> -- <排除 pathspec>` 读 diff。
- 需要上下文时，用 `rg -n` 定位调用点，再用 `sed -n 'a,bp'` 只读相关函数。
- 不整份读取超过 200 行的文件。

**分档**
- **小档**：改动 ≤200 行，且无风险命中。你独自完成两条线，不派 agent。
- **大档**：改动 >200 行，或有风险命中。
  - **必须**先派 1 个 `weicoz-cr-reviewer`（model `sonnet`，effort `medium`），不得省略。只传：范围、排除 pathspec、需求来源、风险命中项，以及 `--deep`（有则传）。它负责需求与缺陷线。
  - 触及高风险目录时，另派 1 个独立 `weicoz-cr-reviewer`（model `sonnet`），不传第一个审查者的结论，只审缺陷线；合并去重。
  - 你负责规范线，等它返回后合并去重。
  - ocr 可用时，用 `ocr delegate rule --repo <仓库> <改动文件…>` 取按语言分组的缺陷清单（不调用 LLM），原样传给上面的 `weicoz-cr-reviewer` 作为检查清单补充。输出为空或报错时跳过，不重试。

**跨家审查**（大档，`ocr` 与 `agy` 都可用，且环境变量 `WEICOZ_CR_OCR=1` 时才做；否则跳过，不提示）
- 目的：由 Gemini（agy）独立挑问题，满足“写和审不是同一家”。ocr 只做文件筛选与规则解析（delegate 模式，不调用 ocr 的模型，无需配置 ocr 模型）。不传本次其他审查者的结论。
- 命令：`bash <本 Skill 目录>/scripts/agy-cross-review.sh <仓库> <范围参数> [--background-file <需求文件>] [--deep] > "$(git rev-parse --git-dir)/weicoz-code-review/agy.json"`（先 `mkdir -p` 该目录）。
  - `A..B`：`--from A --to B`；单个提交：`--commit <sha>`。
  - 到工作区的范围：起点之后有提交时用 `--from <起点>`（只审到 HEAD，报告注明“跨家审查未覆盖未提交改动”）；只有未提交改动时不加范围参数。
  - 两档模型：审查层默认用 `WEICOZ_CR_AGY_MODEL`（默认 `gemini-4-neon-medium`，避免用 Helium 做独立审查）；传 `--deep` 或触及高风险目录时加 `--deep`，自动切换 `WEICOZ_CR_AGY_DEEP_MODEL`（默认 `gemini-4-neon-high`）。超时可用 `WEICOZ_CR_AGY_TIMEOUT`（默认 `600s`）覆盖。
- 与 Sonnet 审查者并行启动（后台执行），等两边都返回再合并。
- 读 `agy.json` 的 `structured_output.findings`，与其他线去重；保留的每条在问题陈述前标 `[agy]`，一并进入第 3 步打分，不因来源加分。
- 退出码非 0、超时或 `status` 不是 `SUCCESS`：报告“档位”行后追加 `跨家审查未完成：<报错首行>`，其余流程照常。

**最低检查量**（两档都适用）：
- 每个新增或改动的函数，都要用 `rg -n` 查一遍调用点。
- 生成物（manifests、logs、快照类 JSON）只看 `--stat`，不读内容。

**规范线**
- 违反规范来源中的明确规则：引用文件与原句。
- 违背被改代码注释中写明的约定。
- 明显的重复，或遗漏可复用的已有实现。

**需求与缺陷线**（小档时由你负责）
- 逻辑错误、边界条件、空值与错误路径、调用方被破坏。
- 与需求或提交意图不符、缺失的需求、超出需求的改动。
- 只读语义的函数产生了写入，或者有副作用的操作缺少清理或保留策略。
- 硬编码的路径、地址、凭据。
- 新增或改变的行为没有对应测试。
- 假测试：只 mock 内部依赖测假返回值、期望值照实现算法再算一遍、靠固定长 sleep 等待、删除或放宽了已有断言。
- 改动的约定、分层、术语，没有同步到 README、ADR、AGENTS.md 等文档。

风险命中只决定档位和是否提示 gatekeeper；具体问题仍要写进问题列表。

**一律不报**
- 不在本次改动中的旧问题。
- lint、类型检查、格式化工具能发现的问题。
- 纯风格偏好。

## 3. 打分

- 无发现：跳过本步。
- 有发现：派 1 个 `weicoz-cr-scorer`（model `haiku`），一次传入全部问题，每条包含：
  - 编号、`路径:行号`、问题陈述；
  - 对应 diff 片段（≤30 行）；
  - 若引用了规范，附规范原句。
- 采用它返回的分数。≥70 分进入正文，<70 分只列标题。

## 4. 输出（默认 ≤300 字；`--full` 时不限条数）

```
范围：<范围>｜<N> 个文件，+<a>/−<d> 行｜已排除：<类别或"无">
档位：小档/大档｜风险：无 / 命中 <关键词或文件>
ocr/agy：规则清单已用 / 跨家审查 <模型> 发现 <N> 条 / 未完成：<原因>   ← 仅在用到 ocr 时出现

## 问题（≥70 分，最多 8 条）
1. [严重/高/中/低] 路径:行号 — 问题；建议：<改法>（<分数>）

## 低置信（<70 分）
- 路径:行号 — <标题>（<分数>）

另有 <N> 条省略，加 --full 查看。   ← 仅在超出上限时出现
建议 @gatekeeper 复核：<涉及点>     ← 仅在风险命中时出现
界面改动：联系图待独立复看（weicoz-verify 第 6 节） ← 仅在改动含页面、组件、样式文件时出现
```

无发现时只输出一行：`未发现问题（范围：…，档位：…）`；改动含页面、组件、样式文件时，再追加上面的“界面改动”提示行。只输出模板内容，不追加过程说明。

## 5. 记录

范围终点是 HEAD 时，把 `git rev-parse HEAD` 写入 `$(git rev-parse --git-dir)/weicoz-code-review/last-sha`，目录不存在就创建。除它和同目录的 `agy.json` 外，不得写其他文件。

## 对抗式审查（条件触发）

对抗式审查是常规审查之外的加强版：审查者上下文干净，不传实现方的结论与自评，目标是找出失败路径与绕过方式，并自己复现，不只读代码下判断。高风险设计方案或执行计划在落地前也可按此流程做干净上下文证伪。

必须做（满足任一条）：
1. 改动触及项目验证约定里的高风险目录，或存档与数据格式、鉴权、支付、并发、对外接口契约。
2. 发版或上传给用户之前，每个发版批次一次，不是每次提交都做。
3. 改的是验证或门本身（评分配置、验证脚本、钩子）。
4. 用户明确要求。

不做：一般文档、文案、数值调参、样式、高风险目录以外的小修小改（以项目快检能覆盖为准）、纯测试补充。这些走本 Skill 的常规审查，或只跑快检。

控制成本：
- 一次只派 1 个审查者。
- 修复后只复审修复部分的 diff，不重审全量。
- 复审只在上一轮有阻塞项时才做。
- 已做过对抗式审查的同一批改动，不重复派。
- 派单时先说明命中的是哪一条触发条件。
