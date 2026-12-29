---
name: weicoz-model-fingerprint
version: 1.1.0
description: 使用开源项目 Dubias（lmfpd，免全局安装 npx 按需运行）检测 LLM 真实模型指纹、排查是否疑似降智/偷换模型，并支持自动发现并批量扫测 Codex 本地模型全部推理等级、多协议 API（responses/chatcompletion）检测、Tokenizer 探针与离线结果汇总。用户说“测模型指纹/是不是变傻了/降智/换壳/用 Dubias 或 lmfpd 测一下/测试模型所有推理等级”时使用。
---

# weicoz-model-fingerprint

基于开源项目 [Dubias (`Ikaleio/dubias` / `lmfpd`)](https://github.com/Ikaleio/dubias)，通过让模型独立生成 3 组 1–355 随机整数并比对参考样本库，评估 API 或本地 Codex CLI 背后的模型统计指纹。

**核心原则：免全局安装**，默认经 `npx -y lmfpd@latest`（Node.js ≥ 22）或 `bunx --bun lmfpd@latest`（Bun ≥ 1.5.0）按需执行。

## 快速命令

统一入口脚本：`scripts/run_dubias.mjs`（零第三方依赖，纯 Node.js ≥ 22 标准库）。

```bash
SCRIPT="${CLAUDE_SKILL_DIR:-$HOME/.agents/skills/weicoz-model-fingerprint}/scripts/run_dubias.mjs"

# 1. 环境与模型推理等级体检（自动读 Codex models_cache.json）
node "$SCRIPT" doctor --model gpt-6.3-astra

# 2. 单档位检测（本地 Codex CLI，无需 API Key）
node "$SCRIPT" detect --codex-cli -m gpt-6.3-astra -e xhigh -n 3 --output ./xhigh.json

# 3. 批量扫测模型全部推理等级（--efforts auto 自动发现支持档位）
node "$SCRIPT" sweep --codex-cli -m gpt-6.3-astra --efforts auto --out-dir ./dubias-gpt63

# 4. OpenAI / 第三方 API 检测（兼容 responses 与 chatcompletion）
node "$SCRIPT" detect -b "$DUBIAS_BASE_URL" -k "$DUBIAS_API_KEY" -m "$DUBIAS_MODEL" -a responses --tokenizer

# 5. 离线汇总已有 Dubias JSON 报告（不发请求）
node "$SCRIPT" summarize --input ./dubias-gpt63
```

## 工作流程

1. **先跑 `doctor`**：核实 Node.js ≥ 22（或 Bun ≥ 1.5.0）、`codex` CLI 版本，以及目标模型在本地 `models_cache.json` 中声明的 `supported_reasoning_levels`。
2. **选定模式执行**：
   - **本地 Codex CLI**：传 `--codex-cli`；脚本在遇到 `Unknown Codex config field` 时自动带 `--no-codex-strict-config` 重试一次。
   - **批量推理等级测试**：用 `sweep --efforts auto`（或逗号指定 `--efforts low,medium,high,xhigh,max,ultra,persistent`）；默认串行（`--level-parallel 1`）并按档位分配阶梯超时（`low/medium` 150s → `xhigh` 240s → `max` 360s → `ultra/persistent` 420s），可加 `--level-parallel 2` 提速。
   - **HTTP API 模式**：通过环境变量 `DUBIAS_BASE_URL`、`DUBIAS_API_KEY`、`DUBIAS_MODEL`、`DUBIAS_PROTOCOL`（留空按 URL 自动识别 `responses` / `chatcompletion`）传入，禁止把真实密钥写入仓库或报告。
3. **解读与复测**：
   - **必报前三名与置信度**：无论是单轮还是多轮，`detect`/`sweep`/`summarize` 最终汇报都**必须告诉用户第一名、第二名、第三名及各自校准 `probability` 百分比（保留两位小数）**。
   - **轮间排名变化与同口径均值**：多轮按每轮原始 `analysis.results` 展示前三名并保留轮间排名变化；综合前三按模型 ID 在全轮可校准同口径下计算均值并明确标明，同时独立保留 Top-1 跨轮保守最低值与现有判定（禁止错配名次、把 `score` 当置信度或缺失补零）。
   - **不可校准与不足三名**：当 `probability_status` 非 `reference_calibrated`、候选不足三名或某轮缺失时，必须明确标记「不可校准」/「不足三名」/「缺轮不补零」。
   - Top-1 与请求模型不一致 → 标记 `MISMATCH`；报告内声明的模型/档位与调用参数冲突 → 标记 `REQUEST_MISMATCH`。
   - 多轮检测（`-n >= 2`）按**每轮独立投票 + 跨轮最低置信度（保守下界）**聚合；少于 `2/3` 轮达成一致 → 标记 `ROUND_DISAGREEMENT`；任一轮有效样本 `< 3` 或未完成全部轮次 → 标记 `PARTIAL`（不通过跨轮累计凑样本）。
   - Top-1 保守置信度 `< 75%` → 标记 `LOW_CONFIDENCE`，按 Dubias 作者建议更换题目多轮复测（`-n 3`）。
   - `ERROR` / `PARTIAL` / `NOT_MODEL` → 与「疑似换模型」严格区分，单独列明超时、工具调用拦截或样本不足原因。

## 环境变量

全部可选（API 模式若未传 CLI 参数则读取），均已在仓库 `.env.example` 登记：

| 变量 | 说明 |
| --- | --- |
| `DUBIAS_BASE_URL` | API 根地址或完整端点（回退 `BASE_URL` / `OPENAI_BASE_URL`） |
| `DUBIAS_API_KEY` | API 密钥（回退 `API_KEY` / `OPENAI_API_KEY`，永不回显） |
| `DUBIAS_MODEL` | 目标模型名（回退 `MODEL`） |
| `DUBIAS_PROTOCOL` | 协议覆盖：`responses` / `chatcompletion` / `message` / `gemini`（留空自动推断） |
| `DUBIAS_RUNNER` | 运行器覆盖：`auto` / `npx` / `bunx` |
| `DUBIAS_PACKAGE` | 可选锁定 `lmfpd` 版本号（如 `lmfpd@0.2.0`，留空默认 `lmfpd@latest`） |
| `DUBIAS_CODEX_CLI` | 自定义 `codex` 可执行路径（回退 `CODEX_CLI`） |
| `DUBIAS_OUTPUT_DIR` | `sweep` 默认报告输出目录（回退 `$WEICOZ_OUTPUT_ROOT/dubias-reports`） |

## 关键红线

- **不得全局安装 `lmfpd`**：始终经 `npx` / `bunx` 临时运行，保持宿主机环境干净。
- **不得把统计置信度表述为实锤证明**：Dubias 仅在参考样本库闭集内排序；必须附注「统计相似度推测，非官方路由实锤」。
- **不得把超时或工具拦截混为降智**：`ultra`/`persistent` 等超长推理档可能超时或试图调用工具，必须按运行日志如实分类。

详细口径、档位特性与离线复算参考：[references/interpretation.md](references/interpretation.md)。
