---
name: weicoz-artifact-review
version: 1.0.0
description: 面向设计方案、PRD、架构文档、调研报告与阶段交付成果的双路/多端盲审协议：先识别当前模型与家族，默认以「同家独立子代理 + 跨家模型（Orca 优先、ACP/CLI 兜底、单 Harness 自动降级）」并行盲态挑刺，可选 panel 多端红队互评，并确定性聚合共识缺陷、独见风险与分歧待决项。用于“审一下这个方案/文档/PRD/调研报告/交付成果”“跨模型盲审/红队评审方案”。不用于 Git 代码 diff 审查（用 weicoz-code-review）或构建/测试验证门禁（用 weicoz-verify）。
---

# 成果与方案双路/多端盲审（weicoz-artifact-review）

一句话：**先识别当前模型，再让同家独立子代理与异家族模型在盲态下挑刺同一份成果，最后按硬证据聚合共识与分歧。**

职责边界：
- **本 Skill**：审**设计方案、PRD、架构文档、调研报告、图纸参数清单或阶段交付成果**。
- **代码 diff 审查**：委派 `weicoz-code-review`。
- **代码构建与测试验收**：委派 `weicoz-verify`。
- **深度 UI 视觉盲评**：委派 `weicoz-ui-pro`。

---

## 1. 两种审查模式

| 模式 | 适用场景 | 参与阵营 |
| --- | --- | --- |
| **`dual`（默认）** | 常规设计方案、PRD、调研报告、阶段交付物 | **A 路**：同家上下文干净子代理 ＋ **B 路**：1 家异家族模型 |
| **`panel`（可选）** | 高风险核心架构、硬件/软硬一体方案、重大决策 | 至多 N 家（默认 3 家）**互不相同模型家族**并行红队盲评，可选加同家子代理 |

- **单 Harness / 单模型兼容**：当环境没有其他可用 Harness 或异家族模型时，自动优雅降级为**同家独立子代理盲审**，不报错、不阻断；仅当用户主动要求跨家（`--require-cross` 或 `WEICOZ_ARTIFACT_REVIEW_REQUIRED=1`）时，缺失才报「未验证（缺：可用异家族提供方）」。

---

## 2. 传输层与提供方路由（全量可配置）

脚本：`scripts/artifact-review.mjs`（零外部依赖，跨端可用）。

- **传输层优先级**（`WEICOZ_ARTIFACT_REVIEW_TRANSPORT=auto`，可覆写 `orca|acp|cli`）：
  1. **Orca Orchestration（默认首选）**：检测到 `orca status --json` 可达且目标 CLI 已安装时，`prepare` 落盘盲审 `--spec-file` 并输出标准 `orca orchestration worker-start --environment local --worktree current --agent <id> [--model <m>] --spec-file <path>`。由主会话并行派发并等待 `worker_done` 异步唤醒；**严禁在脚本内轮询 Orca 或绕过 Orca 私起 CLI**。
  2. **ACP（stdio JSON-RPC，兜底 1）**：无 Orca 时对原生支持 ACP 的 `agy acp` / `dsh --profile acp` / `kimi acp` 或自定义 `*_ACP_CMD` 走只读 ACP（自动拒绝任何写权限请求）；ACP 失败自动再兜底 CLI。
  3. **只读非交互 CLI（兜底 2）**：无 Orca 且无可用 ACP 时，以严格只读参数调用目标 CLI。
- **开源默认优先级**：`agy`（Gemini Neon）> `codex` > `claude` > `kimi` > `dsh`（DeepSeek-V4.1 Flash）。
- **家族级防撞家**：先识别当前发起模型与家族（`--current-provider/--current-model` > 环境变量 > 宿主特征探测），排除同家族及用户排除项；多端 `panel` 模式下每增加一位审查者自动锁定不同家族。
- **零重复配置继承**：环境变量优先读取 `WEICOZ_ARTIFACT_REVIEW_*`，留空时自动继承 `WEICOZ_VERIFY_CROSS_*` 与 `WEICOZ_VERIFY_<P>_*`（如已配 `WEICOZ_VERIFY_CROSS_EXCLUDE="codex"` 直接生效）。

---

## 3. 执行流程（严格只读盲审）

1. **明确范围与类型**：确定待审成果文件路径（`--artifact`，可多文件）、原始需求/硬约束（`--context` / `--goal` / `--constraints`）与成果类型（`--kind plan|prd|research|deliverable`）。
2. **模型识别与备料**：
   ```bash
   # 先体检路由（可选，零 LLM 调用）
   node <本目录>/scripts/artifact-review.mjs doctor --human --current-provider <宿主> --current-model <模型>

   # 生成盲审 spec 与 Orca 派单计划（dual 默认；多端红队加 --mode panel --reviewers 3）
   node <本目录>/scripts/artifact-review.mjs prepare \
     --artifact <成果.md> [--context <约束.md>] --kind plan \
     --title "<主题>" --goal "<目标>" --constraints "<硬约束>" \
     --current-provider <宿主> --current-model <模型>
   ```
3. **并行盲审（严禁串通）**：
   - **严禁把作者自评或任一路结论传给另一路**。
   - **A 路（同家子代理）**：把 `prepare` 产出的审查维度与成果路径交给干净上下文只读子代理，要求按同一 JSON Schema 输出。
   - **B 路（跨家模型）**：
     - 命中 `orca`：主会话并行执行 `dispatches[].orcaDispatch.commandLine`，随后结束本轮等 `worker_done` 回调。
     - 命中 `acp` / `cli`：运行 `node <本目录>/scripts/artifact-review.mjs run ...` 同步获取结构化 JSON。
     - 命中 `fallback_subagent`：跳过 B 路，由 A 路独立子代理完成并在汇报标明已降级单路。
4. **确定性聚合与裁决**：
   - 收齐各方 JSON 后运行：
     ```bash
     node <本目录>/scripts/artifact-review.mjs synthesize --inputs a.json,b.json --out <汇总报告.md>
     ```
   - 聚合报告按 `阻塞 > 高 > 中 > 低` 分出：**强共识缺陷**（多路共同命中，优先修）、**单路独见风险**（核对证据）、**核心分歧与待用户裁决项**。
5. **修订与复审上限**：
   - 仅在存在阻塞/高缺陷时修订原成果；修订后可跑第 2 轮（`--round 2`）定向复审确认闭环。
   - **最多 2 轮**；2 轮后仍不收敛或存在主观/取舍分歧，直接交用户拍板，不得无限循环。

---

## 4. 汇报模板

```markdown
**审查状态**：<通过 / 需修订 / 不通过>（模式：dual/panel，轮次：R1/R2）
**参审阵营**：A 路 <同家子代理>｜B 路 <跨家模型与通道 / 已降级单路（仅当前宿主可用） / 未验证（原因）>
**强共识阻塞/高缺陷**：<条数；逐条附证据位置>
**独见风险**：<条数；核对结果>
**分歧与待决项**：<双方依据，交用户选择>
**汇总报告**：<路径或正文>
```

详细审查维度、评分口径与全部环境变量见 `references/review-rubric.md`。
