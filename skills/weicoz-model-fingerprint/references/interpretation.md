# Dubias 结果解读与实战避坑指南

## 1. 原理与口径边界

- Dubias 每次向目标模型发送 3 道独立题目（不同语种/措辞），要求模型不使用任何工具直接输出约 300 个 1–355 的整数。
- 每条回复需包含至少 80 个有效整数且覆盖目标数量 ≥ 55% 才算有效；1–2 条有效样本可排序但无校准置信度，3 条全部有效才产出校准置信度。
- **闭集约束**：Dubias 只在参考样本库（如 90 个已知模型）中排名。若真实应答模型未入库、刚热更新或路由到了近似变体，样本库中最接近的其他模型仍可能排第 1。
- **汇报口径**：必须明确说明「置信度反映与参考库样本的统计相似度，不能单独作为官方换模型的绝对证明」。
- **前三名与轮间变化口径**：
  - 单轮与多轮结果均必须给出每轮原始 `analysis.results` 的第 1、第 2、第 3 名模型名及各自校准 `probability` 百分比（两位小数）。
  - 多轮综合前三按模型 ID 统一计算**全轮可校准同口径均值**并标明口径；同时独立保留 Top-1 跨轮最低值用于 `LOW_CONFIDENCE` 等判定。
  - 若某轮或某候选非 `reference_calibrated`、候选不足三名或某轮缺失，明确标记「不可校准」/「不足三名」/「缺轮不补零」，禁止错配名次、把 `score` 当置信度或缺失补零。

## 2. 状态标记与处置建议

| 标记 | 触发条件 | 建议动作 |
| --- | --- | --- |
| `MATCH` | Top-1 命中目标模型且置信度 ≥ 75% | 样本与目标模型指纹一致 |
| `LOW_CONFIDENCE` | Top-1 置信度 < 75% | 按 Dubias 作者建议换新题多轮复测（`-n 3`） |
| `MISMATCH` | Top-1 与请求模型不一致 | 记录 Top-1、Top-2 与目标模型实际排名，并复测 2–3 轮交叉核验 |
| `ROUND_DISAGREEMENT` | 多轮检测中 Top-1 投票共识 `< 2/3` 轮 | 存在上游漂移或不稳定路由，阻断门禁并保留全部轮次原始报告 |
| `REQUEST_MISMATCH` | 报告内 `request.model`/`effort` 与外部指定目标冲突 | 禁止用旧报告或他档报告替代当前目标，必须按目标重跑 |
| `PARTIAL` | 任一轮有效样本 < 3 或完成轮次不足（无校准置信度） | 检查超时或格式截断，调大 `--timeout` 或重跑（不靠多轮相加凑样本） |
| `NOT_MODEL` | 数列特征更像程序生成/等差/排序 | 检查模型是否偷偷调用 Python/脚本或按规律报数 |
| `ERROR` | 进程退出非 0、超时或全部样本失败 | 检查网络、登录态、MCP 冷启动耗时或档位兼容性 |

## 3. Codex CLI 模式常见问题

1. **MCP / Hook 冷启动拉长耗时**：`lmfpd --codex-cli` 每次采样都会启动独立 `codex exec` 进程。若用户 `~/.codex/config.toml` 启用了多个 MCP 服务或 Hook，单次进程可能多耗 20–60 秒；默认 120s 容易偶发超时触发重试，建议按档位设置阶梯超时（`150s`–`420s`）。
2. **`--strict-config` 报错**：若 Codex 提示未知配置字段，`run_dubias.mjs` 会自动补加 `--no-codex-strict-config` 重试。
3. **`ultra` 与 `persistent` 档位**：
   - `ultra` 含自动任务委派指令，`persistent` 含长时验证指令；面对「直接报 300 个数」时，这类档位可能深度推理耗时数分钟，甚至尝试调用工具检查自身输出（`lmfpd` 会把非 `agent_message`/`reasoning` 的 `item.completed` 判为 `Unexpected Codex CLI item type` 失败）。
   - 出现此类失败时，应如实报告「超时/触发工具调用被 Dubias 拒收」，不得与指纹不匹配混淆。

## 4. API 模式与 Tokenizer 探针

- **双协议支持**：
  - OpenAI Responses API：`-a responses`（或 `DUBIAS_PROTOCOL=responses`）
  - OpenAI Chat Completions：`-a chatcompletion`（或 `DUBIAS_PROTOCOL=chat`）
  - Anthropic Messages：`-a message`；Gemini：`-a gemini`
- **Tokenizer 探针**：API 模式可加 `--tokenizer`（额外约 12 条极短请求），核验服务端分词器是否与声明模型匹配；多模型可能共用同一分词器，仅作辅助佐证。
- **离线重算**：`npx lmfpd@latest --input report.json --json` 或 `node scripts/run_dubias.mjs summarize --input <dir>` 可在不花额度下重新汇总。
