# 双路验证核查（同家独立子代理 + 跨家模型）

本参考配套 `SKILL.md` 第 6、10 节，用于在全检阶段防止执行方自评、假绿测试、私改评分标准与越级定级。

与 `weicoz-code-review` 的边界分工：
- `weicoz-code-review` 审查**代码实现本身**（逻辑、规范、边界、缺陷）。
- `weicoz-verify` 双路核查审查**验证结果与证据链的可信度**（结论行一致性、评分标准完整性、测试是否真能抓错、四级状态与页面/UX 是否漏项）。

---

## 1. 触发范围与单 Harness 优雅降级

- **默认触发**：仅在**全检**（阶段门、合并前、交付/发版前）执行。
- **豁免**：秒级检查、快检、纯文档或纯文案改动（除非用户明确要求）。
- **两路并行与独立性**：
  - **A 路（同家独立子代理）**：由当前宿主派上下文干净的子代理，不传主会话自评结论，只传验证证据包与核查要点。
  - **B 路（跨家模型核查）**：先识别当前检验宿主与模型家族，再按优先级选择首个**非同家族**且可用的外部提供方，送入同一份只读证据包。
- **单 Harness / 单模型支持**：
  - 当环境中没有其他可用 Harness 或异家族模型时，**自动静默降级为单路（同家独立子代理）审查**，不报错、不阻断流程；汇报写 `已降级单路（仅当前宿主可用，由同家独立子代理完成）`。
  - 仅当用户**主动要求跨家**（传入 `--require-cross`、设置 `WEICOZ_VERIFY_CROSS_REQUIRED=1` 或对话中明确指定必须跨家）且无可用异家族模型时，才返回退出码 `3` 并标注 `未验证（缺：可用异家族提供方）`。

---

## 2. 传输层优先级（Orca 默认 → ACP 兜底 → CLI 兜底）

通过 `WEICOZ_VERIFY_CROSS_TRANSPORT` 控制（默认 `auto`；可显式指定 `orca`、`acp`、`cli`）：

1. **Orca Orchestration（默认首选）**：
   - 当 `orca status --json` 可达且目标提供方 CLI 已安装时命中。
   - 使用 `scripts/cross-verify.mjs prepare` 生成只读证据包 `--spec-file` 与标准 `orca orchestration worker-start --environment local --worktree current --agent <id> [--model <m>] --spec-file <path>` 命令。
   - 由主会话派发该 Orca worker（并与 A 路子代理并行启动），随后结束本轮等待 `worker_done` 异步唤醒汇总。**不得在脚本内轮询 Orca，也不得在 Orca 可用时绕过 Orca 直接起 shell 调用其他 Harness CLI。**
2. **ACP（stdio JSON-RPC，兜底 1）**：
   - 当环境未安装或未运行 Orca 时自动启用。
   - 原生支持：`agy acp`、`dsh --profile acp`、`kimi acp`。
   - `codex` / `claude` 可通过 `WEICOZ_VERIFY_CODEX_ACP_CMD` / `WEICOZ_VERIFY_CLAUDE_ACP_CMD` 接入外部 ACP 适配器。
   - 客户端在握手时声明禁用读写与终端能力，并自动拒绝任何权限请求，保证严格只读。若 `auto` 模式下 ACP 失败，自动继续兜底到 CLI。
3. **只读非交互 CLI（兜底 2）**：
   - Orca 与 ACP 均不可用时最终兜底：
     - `agy`：`agy -p <prompt> --model <m> --sandbox --disable-slash-commands --output-format text --print-timeout <t>s`
     - `codex`：`codex exec --sandbox read-only [-m <m>] -`
     - `claude`：`claude -p <prompt> [--model <m>] --tools ""`
     - `kimi`：`kimi -p <prompt> [-m <m>] --plan --output-format text`
     - `dsh`：`dsh --profile headless --approval-policy never -`

---

## 3. 提供方优先级与模型家族防撞家

开源默认优先级（全量可配置）：

`agy`（Gemini Neon 审查默认） > `codex` > `claude` > `kimi` > `dsh`（DeepSeek-V4.1 Flash）

| Provider ID | 默认家族 (`family`) | Orca `--agent` | 默认 CLI | 默认模型 |
| --- | --- | --- | --- | --- |
| `agy` | `google` | `antigravity` | `agy` | 常规核查 `gemini-4-neon-medium` / `--deep` `gemini-4-neon-high`（审查层禁用 Helium，且避免默认落到 Claude 撞家） |
| `codex` | `openai` | `codex` | `codex` | 留空（沿用本机配置） |
| `claude` | `anthropic` | `claude` | `claude` | 留空（沿用本机配置） |
| `kimi` | `moonshot` | `kimi` | `kimi` | 留空（沿用本机配置） |
| `dsh` | `deepseek` | `dsh` | `dsh` | 留空（沿用本机配置） |

**模型家族去重**：
- 脚本先识别当前检验者（`--current-provider` / `--current-model` > `WEICOZ_VERIFY_CURRENT_*` > 宿主环境变量自动探测），再按模型名推导真实家族（如 `claude-*` → `anthropic`、`gemini-*/neon/helium` → `google`、`deepseek-*` → `deepseek`、`kimi/k3*` → `moonshot`、`gpt-*/codex` → `openai`）。
- 若某个 CLI 底层指向另一家模型（例如 `codex` 底层跑 `deepseek-v4.1-flash`），可设 `WEICOZ_VERIFY_CODEX_MODEL` 或 `WEICOZ_VERIFY_CODEX_FAMILY=deepseek`，避免与 `dsh` 撞家。

---

## 4. 环境变量清单（全部可选）

所有变量均登记在仓库根目录 `.env.example`（留空值）；用户可按需写入本地 `~/.zsh_secrets` 或 shell profile：

| 变量名 | 说明 |
| --- | --- |
| `WEICOZ_VERIFY_CROSS_ENABLED` | 是否启用跨家核查，默认 `1`；设为 `0` 时只走同家独立子代理 |
| `WEICOZ_VERIFY_CROSS_REQUIRED` | 是否强制跨家，默认 `0`（无异家族提供方时优雅降级）；设为 `1` 时缺失即报未验证 |
| `WEICOZ_VERIFY_CROSS_TRANSPORT` | 传输方式：`auto`（默认，Orca > ACP > CLI）、`orca`、`acp`、`cli` |
| `WEICOZ_VERIFY_CROSS_PRIORITY` | 逗号分隔优先级列表，默认 `agy,codex,claude,kimi,dsh` |
| `WEICOZ_VERIFY_CROSS_EXCLUDE` | 逗号分隔排除列表（例如不用 Codex 的环境设为 `codex`） |
| `WEICOZ_VERIFY_CROSS_PROVIDER` | 显式锁定单个跨家提供方（优先级高于 priority/exclude） |
| `WEICOZ_VERIFY_CROSS_TIMEOUT` | ACP/CLI 超时秒数，默认 `180` |
| `WEICOZ_VERIFY_CURRENT_PROVIDER` / `_MODEL` / `_FAMILY` | 显式声明当前检验宿主/模型/家族 |
| `WEICOZ_VERIFY_<P>_MODEL` | 覆盖某提供方（`<P>` 为 `AGY`/`CODEX`/`CLAUDE`/`KIMI`/`DSH`）的默认审查模型名（AGY 默认 `gemini-4-neon-medium`） |
| `WEICOZ_VERIFY_<P>_DEEP_MODEL` | 覆盖某提供方在 `--deep`（深度/重要/高风险）档位的模型名（AGY 默认 `gemini-4-neon-high`） |
| `WEICOZ_VERIFY_<P>_FAMILY` | 覆盖某提供方的模型家族（防底层代理同源撞家） |
| `WEICOZ_VERIFY_<P>_ORCA_AGENT` | 覆盖某提供方在 Orca 中的 `--agent` ID |
| `WEICOZ_VERIFY_<P>_CLI_BIN` | 覆盖某提供方的可执行文件名或路径 |
| `WEICOZ_VERIFY_<P>_ACP_CMD` | 为提供方配置自定义 ACP 启动命令（如外部适配器） |

---

## 5. 常用命令与汇总裁决

```bash
# 1. 体检当前宿主识别、Orca/ACP/CLI 可用性与默认路由（零 LLM 调用）
node <weicoz-verify>/scripts/cross-verify.mjs doctor --human --current-provider claude --current-model claude-sonnet-5-5

# 2. 生成只读证据包与派单计划（Orca 可用时输出标准 worker-start 命令）
node <weicoz-verify>/scripts/cross-verify.mjs prepare \
  --project . --base main \
  --current-provider claude --current-model claude-sonnet-5-5 \
  --verify-cmd "pnpm verify:web" --conclusion "结论：通过" \
  --verify-output-file /tmp/verify.log

# 3. 无 Orca 环境走兜底通道（ACP > CLI）同步执行核查
node <weicoz-verify>/scripts/cross-verify.mjs run \
  --project . --base main \
  --current-provider claude --current-model claude-sonnet-5-5 \
  --verify-cmd "pnpm verify:web" --conclusion "结论：通过" \
  --verify-output-file /tmp/verify.log
```

**汇总裁决规则**：
1. 两路均通过 → 汇报记 `通过`（列明 A 路与 B 路模型及通道）。
2. 任一路命中**阻塞 / 高**缺陷（假绿、越级定级、私改评分标准、漏测核心流程）→ **以更严者为准拦截**，按第 4 节修复后重跑全检；复审只复核修复项，遵守最多两轮上限（仍不过交用户决定）。
3. 两路仅存在**中 / 低**级分歧 → 如实并列呈现双方依据，不私自压掉任一方，交主会话或用户裁决。
4. 跨家通道异常或超时 → 不阻塞死循环，汇报明示 `跨家核查：未验证（原因：…）`；当前阶段保持软门禁，不强改 `verify-gate.mjs` 戳记结构。
