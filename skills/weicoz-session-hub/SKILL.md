---
name: weicoz-session-hub
version: 2.0.3
description: 总控会话协调多个独立编码代理会话（派任务、补指令、收汇报与验收，子会话用户仍可直接介入）。默认优先用 Orca（orchestration / orca-cli）编排受监管 worker（跨机 --on <server>）；仅 Orca 不可用或点名时回退 Herdr pane 或 Claude Code 会话消息（ListAgents / SendMessage）。用于“多会话工作台”“并行跑几个代理并汇总”“总控/主控会话”“跨会话发消息”。单次委派用子代理或单票派单；多 worktree 并行开发用 weicoz-multi-worktree-dev-v3。
---

# 会话总控台

一个**总控会话**负责拆分任务、派发、收汇报和验收；多个**子会话**各自独立运行，用户可随时直接进入任一子会话下指令。总控不替子会话干活，只管分工、边界和验收。

适合：多条独立工作线并行推进、用户需随时介入、且要一处汇总。不适合：一次性小委派（用宿主子代理）或多线争写同一批文件（先串行化）。

## 按需参考文档索引

| 何时读取 | 文档 | 核心内容 |
| :--- | :--- | :--- |
| 需降级走路线二（Herdr pane）或路线三（Claude Code 会话消息）、处理双端混用/Windows/重启恢复或排查常见坑 | [`references/herdr-and-claude-routes.md`](./references/herdr-and-claude-routes.md) | Herdr 开 pane / 标签登记 / 重启恢复 / 已识别与非清单代理 / SendMessage 混用 / Claude Code 9 条规则 / 完整常见坑 |

## 选路线

| 路线 | 总控宿主 | 子会话 | 汇报方式 |
|---|---|---|---|
| 一（默认）. Orca | 任何能执行 `orca` 命令的宿主 | `orca orchestration worker-start` 起的受监管 worker（或 `orca-cli` 独立会话，跨机 `--on <server>`） | Orca 原生邮箱唤醒（`worker_done` / `question` / `escalation`），并读 `worker-read` 与产物 |
| 二（备选）. Herdr pane | 任何能执行 `herdr` 命令的宿主 | `herdr agent` 清单代理走代理命令；其他（如 DSH）按普通命令启动 | 读 pane 输出并回读产物；Claude 子会话可混用 `SendMessage` |
| 三. 会话消息 | 仅 Claude Code（需 `ListAgents`、`SendMessage`） | 本机 Claude Code 会话、后台任务、云端/Remote Control 会话 | 本机 `SendMessage` 回复；云端不可回发，走分支/PR |

- 默认走路线一（Orca）。仅当 `orca status --json` 不可用、目标机未接入 Orca 或用户点名 Herdr 时降级路线二。
- 仅当 Orca 与 Herdr 均不可用、用户点名会话消息，或子会话是云端/Remote Control/已有 Claude Code 会话时走路线三（无 `ListAgents` 工具不可走）。
- 各路线可按环境实际能力混用。总控不在 Herdr 内（`HERDR_ENV != 1`）时不得从外部操控用户 Herdr 会话：改走路线一 Orca、请用户在 Herdr 内开总控，或经同意改路线三并说明原因。

## 开工前

1. **列出工作线**：每条线写清目标、输入、产出、范围与可验证完成判据（文件、提交、测试命令、页面，不能只写“做完”）。跨机任务优先走已配对 Orca server（`--on <server>`），未接入 Orca 再经 Herdr 跨机，均须用户要求或授权。
2. **定唯一写入者**：同一文件、同一分支、同一外部状态（数据库、部署、对外消息）只定一者写入；并行改代码用独立分支或 worktree。
3. **准入检查**：新开会话或派重活前运行本技能 `scripts/hub-gate`（Windows：`python scripts\hub-gate`）。任一超限不放行：每核负载（1 分钟负载 ÷ 核数）> 1.5、空闲内存 < 10%、可用磁盘 < 10 GB、已用交换 > 15 GB（可用 `SESSION_HUB_*` 覆盖；Windows 改采 CPU 利用率上限 85% `SESSION_HUB_MAX_CPU_PCT` 与页面文件已用量）。
   - 退出码 `0` 放行；`3` 不放行（原样告知算法与结论，附高占用进程，用户明确强制才开）；`2` 指标不可采集交用户决定；脚本不可用时人工按同四项核查并写算法。无会话数上限，只看四项。
4. **授权不扩大**：子会话只继承本次授权范围；提交、推送、部署、付费、对外发送照旧须用户授权，派单时写明。

## 路线一（默认）：Orca（orchestration / orca-cli）

先运行 `orca status --json` 确认 `runtime.reachable` 为 `true`，再运行 `orca skills get orchestration` 读取版本匹配指南（单向交接/终端控制读 `orca skills get orca-cli`；跨机加读 `--reference references/placement-and-remote.md`）。

1. **派发工作线**：用 `orca orchestration worker-start --environment local`（跨机 `--on <server>`）启动，并行写同仓加 `--worktree new-child --name <工作线>` 或 `--worktree new-top-level --repo id:<repoId> --name <工作线>`；启动后**直接结束本轮**等待原生唤醒，严禁轮询或跑 watch 脚本。
   - **可选路由预检与失败升级阶梯（只读）**：用户未显式指定代理/模型/effort 且已设置 `MODEL_EVAL_BENCH_DIR`（存在 `"$MODEL_EVAL_BENCH_DIR/scripts/orca-route.mjs"`）时，派发前先运行 `node "$MODEL_EVAL_BENCH_DIR/scripts/orca-route.mjs" --domain <域> --level <1-3> --risk <L|M|H> --mode repo [--layer <层位>] [--risk-tag <红线标签>] [--failed <模型:档位>] --card`（多条工作线或多项目并行时必须加 `--multi-project`，以自动规避跨机 Kimi 1 并发并核对实时水位、GPT ≥ 75% 指纹门禁与失败升级预案：常规失败新开会话直升 `Neon medium`、高风险失败新开会话升 `Neon high` 或过门禁 `Codex high`、连续 2 轮失败熔断交人工）；未配置时回退默认选型，严禁绕过确认自动派单。
2. **读进度与纠偏**：用 `orca orchestration worker-read --dispatch <dispatch_id>` 读输出，用 `orca orchestration send --to dispatch:<dispatch_id>` 续派或纠偏。
3. **验收与收尾**：收到 `worker_done` 后回读 diff 与实跑判据；通过且不再续聊用 `orca orchestration worker-release --dispatch <dispatch_id>` 释放（留给用户继续对话加 `--keep-open` 或调 `worker-keep-open`）。

## 路线二 / 三入口速览

- **路线二（Herdr pane）**：确认 `HERDR_ENV=1`，遵循复用优先、交替切分、`hub|<总控 pane ID>|<工作线>|<状态>|<ListAgents 名，可省>` 标签登记（`scripts/hub-ls` 恢复）、`timeout` 不重发、`blocked` 交用户审批。完整细则见 [`references/herdr-and-claude-routes.md`](./references/herdr-and-claude-routes.md) 第 1 节。
- **路线三（Claude Code 会话消息）**：`ListAgents` + `SendMessage`，本机可设 `notify_when_idle: true`（不轮询），云端不可回发须走分支/PR，权限不转嫁。完整细则见 [`references/herdr-and-claude-routes.md`](./references/herdr-and-claude-routes.md) 第 2 节。

## 派单说明模板

```text
【工作线】<名称> 派单：<一句话目标>
总控：<路线一写 Orca Run/Dispatch；路线二写总控 pane；路线三写“回复本消息的 from”>
输入：<文件、票据、链接、前置结论>
范围：只改 <路径/分支>；不得改 <路径>；不得提交、推送、部署（除非这里写明已授权）
完成判据：<可验证的检查，如命令与预期输出、文件路径、页面>
产出：<交付物位置>
汇报：完成、失败或受阻时，报告「状态、改动文件、验证命令与结果、未完成项」。
  路线一：按 Orca worker_done / orchestration reply 上报。
  路线二：输出在本 pane 末尾，以 "[汇报]" 开头。
  路线三本机会话：用 SendMessage 回复，to 填本消息的 from 属性。
  路线三云端会话：把汇报写进 <分支或 PR>，不要尝试回发。
```

第一行即预览，必须能单独看懂。汇报状态只用四种：已完成且已验证、已完成未验证、失败（附关键报错）、受阻（附需要谁做什么）。

## 验收、汇总与防坑红线

- 子会话声称“完成”或 Herdr 显示 `done` 不等于结果正确；总控必须亲自回读 diff、跑判据命令、检查文件/页面。
- 不通过打回原会话并附证据，禁止总控悄悄改写造成双写入者。
- 给用户汇总按工作线列：状态、证据（`路径:行号`、提交号、完整命令）、待决策项；未跑检查标“未验证”。
- 收尾只关标签以 `hub|<总控 pane ID>|` 开头且状态为“已验收”的无用 pane（`herdr pane close <pane_id>`），无本总控标签一律不关。
- 高危禁忌（详见 [`references/herdr-and-claude-routes.md`](./references/herdr-and-claude-routes.md) 第 3 节）：不叫云端会话回发、不同写一文件/分支、不超时重发 Herdr 单、不把被拒操作转派宽权限子会话、不漏打 Herdr 标签。
