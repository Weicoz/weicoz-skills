# weicoz-artifact-review

面向**设计方案、PRD、架构文档、调研报告与阶段交付成果**的双路 / 多端跨模型盲审 Skill。

## 核心特点

- **双路默认 + 多端可扩展**：
  - `dual`（默认）：同家上下文干净子代理 + 1 家异家族模型盲审。
  - `panel`（可选）：自动挑出多位**互不相同模型家族**的审查者并行红队挑刺。
- **三层传输通道（Orca 默认 → ACP 兜底 → 只读 CLI 兜底）**：
  - 安装并运行 Orca 时，默认生成标准 `--spec-file` 与 `orca orchestration worker-start` 命令，异步等待 `worker_done` 回调，不轮询、不绕过 Orca。
  - 无 Orca 环境自动降级至标准 ACP（stdio JSON-RPC，只读拒写）或只读非交互 CLI。
- **单 Harness / 单模型开箱即用**：
  - 环境仅有一个 Harness 或单模型时，自动优雅降级为同家独立子代理盲审，不报错、不阻断（仅 `--require-cross` 时强制要求跨家）。
- **确定性结果聚合（`synthesize`）**：
  - 自动归并多路 JSON 结果，区分「强共识阻塞项」「单路独见风险」「分歧与待用户裁决项」，生成标准 Markdown 汇总报告。

## 快速上手

```bash
# 1. 体检当前环境与路由（零 LLM 调用）
node skills/weicoz-artifact-review/scripts/artifact-review.mjs doctor --human --current-provider agy --current-model gemini-4-neon-high

# 2. 双路盲审备料（自动按 Orca > ACP > CLI 择路）
node skills/weicoz-artifact-review/scripts/artifact-review.mjs prepare \
  --artifact docs/architecture-plan.md \
  --kind plan \
  --title "新架构方案评审" \
  --current-provider agy --current-model gemini-4-neon-high

# 3. 多端（3 异家族）红队并行盲审备料
node skills/weicoz-artifact-review/scripts/artifact-review.mjs prepare \
  --mode panel --reviewers 3 \
  --artifact docs/architecture-plan.md \
  --kind plan --title "三端红队评审" \
  --current-provider agy --current-model gemini-4-neon-high

# 4. 聚合多路审查结果 JSON 生成最终报告
node skills/weicoz-artifact-review/scripts/artifact-review.mjs synthesize \
  --inputs /tmp/a.json,/tmp/b.json \
  --out /tmp/review-summary.md
```

## 测试

```bash
node --test skills/weicoz-artifact-review/tests/
```
