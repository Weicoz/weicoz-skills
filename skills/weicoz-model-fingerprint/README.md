# weicoz-model-fingerprint

基于开源项目 [Dubias (`Ikaleio/dubias` / `lmfpd`)](https://github.com/Ikaleio/dubias) 的模型指纹检测与全推理等级批量扫测 Skill。

## 特性

- **零全局安装**：不污染本机全局 `node_modules`，按需通过 `npx -y lmfpd@latest`（Node.js ≥ 22）或 `bunx --bun lmfpd@latest`（Bun ≥ 1.5.0）运行。
- **Codex 全推理等级自动扫测**：`sweep --codex-cli --efforts auto` 自动从 `$CODEX_HOME/models_cache.json` 读取目标模型的全部 `supported_reasoning_levels`（如 `low / medium / high / xhigh / max / ultra / persistent`），按档位阶梯超时依次检测，产出单档 JSON、`summary.json` 与 Markdown 对照表。
- **多协议 API 兼容**：支持 OpenAI Responses API（`responses`）、Chat Completions（`chatcompletion`）、Anthropic Messages（`message`）与 Gemini（`gemini`），并支持 `--tokenizer` 独立词表探针。
- **异常自动标注**：自动计算 Top-1 / Top-2、目标模型在参考库中的实际排名、有效样本数、重试次数，并自动标记 `MISMATCH`、`LOW_CONFIDENCE (<75%)`、`PARTIAL`、`NOT_MODEL`、`ERROR`。
- **离线汇总**：`summarize` 支持直接读取已有 Dubias JSON 报告聚合输出，不消耗额外配额。

## 使用示例

```bash
# 环境与模型支持档位检查
node scripts/run_dubias.mjs doctor --model gpt-6.3-astra

# 批量测试 gpt-6.3-astra 全部推理等级（各 1 轮，2 档并发）
node scripts/run_dubias.mjs sweep --codex-cli -m gpt-6.3-astra --efforts auto --level-parallel 2 --out-dir ./dubias-gpt63

# 单档多轮复测（例如置信度低于 75% 时）
node scripts/run_dubias.mjs detect --codex-cli -m gpt-6.3-astra -e xhigh -n 3 --output ./xhigh-r3.json

# API 模式（环境变量传入密钥，避免命令行留痕）
export DUBIAS_BASE_URL="https://api.openai.com/v1"
export DUBIAS_API_KEY="sk-..."
node scripts/run_dubias.mjs detect -m gpt-6.3-astra -a responses -e high --output ./api-high.json

# 离线汇总
node scripts/run_dubias.mjs summarize --input ./dubias-gpt63
```

## 自测

```bash
node --test scripts/test_run_dubias.mjs
```

## 注意事项

- Dubias 的置信度是**参考样本库闭集内的校准后验概率**，不是官方后台路由的绝对证明。
- 当本机 Codex 配置了较多 MCP 服务器或 Hook 时，`codex exec` 冷启动耗时增加，建议适当放宽 `--timeout` 或保持默认阶梯超时。
- 详细解读规范见 [references/interpretation.md](references/interpretation.md)。
