# weicoz-local-ai-suite

面向内网按需多模态与决策模型网关的零依赖客户端 Skill（Python 3 标准库实现，兼容 DSH、Codex、Claude Code、Antigravity、Kimi Code）。

## 1. 设计目标

1. **System 1 内网前门**：把高频低复杂度分类、中文 OCR、UI 控件定位、`session-recall` 重排和 `ego-browser` 局部多步闭环留在内网 0.17s–1.3s 完成，减少云端 Token 消耗与看图延迟。
2. **零侵入兼容升级**：所有逻辑封装在独立 Skill 内，不改 `ego-browser`、`agent-recall` 或 Orca 内置 Skill 源码。
3. **开源卫生与优雅降级**：端点与 Token 全部经环境变量读取，不硬编码任何内网 IP/路径/密钥；网关离线、超时或触发宿主机 `503 host_memory_guard` 时统一返回退出码 `3`，由调用方无缝回退云端模型。

## 2. 环境变量配置

在 `~/.zsh_secrets`（或当前环境）中配置，详见仓库根目录 `.env.example`：

```bash
export LOCAL_AI_SUITE_URL="http://127.0.0.1:8100"   # 替换为你的内网网关地址
export LOCAL_AI_SUITE_TOKEN=""                      # 可选：网关开启 Bearer 鉴权时填写
export LOCAL_AI_SUITE_TIMEOUT="60"                  # 可选：单次推理超时秒数（默认 60）
```

## 3. 子命令一览

| 命令 | 说明 | 默认模型 |
| :--- | :--- | :--- |
| `health` | 查询网关版本、各模型可用性、宿主机内存/Swap 与护栏状态 | 网关 + `RapidOCR` |
| `ocr <image>` | 提取图片中文字、置信度与坐标框 | `RapidOCR` |
| `parse <image>` | 提取界面可点击控件列表与像素中心点（支持 `--caption`） | `OmniParser v2` |
| `locate <image> --target <desc>` | 按自然语言定位目标像素坐标 `[x, y]` | `Qwen3-VL-4B` |
| `chat --prompt <text> [--image <img>]` | 轻量多模态/文本问答 | `Qwen3-VL-4B` |
| `decide --state <text> ...` | 调用 `/v1/systemone` 做 `choice` / `noul` / `score` 决策 | `d3-mini` |
| `rerank-recall --query <text>` | 消费 `recall ... --json` 结果并按贴合度 0–100 倒序重排 | `d3-mini` |
| `ego-bridge [--out <path>]` | 渲染带本机端点的 `ego-browser nodejs` ESM 闭环助手 | — |
| `unload [--model <name>]` | 主动卸载重模型释放内存 | — |

## 4. `ego-browser` 本地闭环示例

`ego-browser nodejs` 运行在独立 Node.js 进程中，不继承 shell 环境变量。推荐两步调用：

```bash
# 第 1 步：解析真实目录并用当前环境变量生成临时 ESM 助手（不入库）
SKILL_DIR="$(for d in ~/.agents/skill-tiers/library/weicoz-local-ai-suite ~/.agents/skills/weicoz-local-ai-suite; do [ -d "$d/scripts" ] && { readlink -f "$d"; break; }; done)"
python3 "$SKILL_DIR/scripts/local_ai_suite.py" ego-bridge --out /tmp/ego-m6-helper.mjs

# 第 2 步：在 ego-browser nodejs 内直接 import 并闭环执行
ego-browser nodejs <<'EOF'
const m6 = await import("file:///tmp/ego-m6-helper.mjs");
const task = await taskSpace("visual click demo");
const page = task.page("p1");
await page.goto("https://example.com");

const shot = await page.screenshot({ path: "/tmp/ego-shot.png" });
const loc = await m6.locate(shot, "页面主操作按钮");
if (loc.ok && loc.center) {
  await page.mouse.click(loc.center[0], loc.center[1], { label: "click target via local vlm" });
} else {
  // 退出或回退原生 snapshot
  console.log({ fallback: true, reason: loc.reason });
}
EOF
```

更多闭环模板见 [references/ego-browser-loop.mjs](references/ego-browser-loop.mjs)。

## 5. `weicoz-session-recall` 阶段 3 集成

```bash
SKILL_DIR="$(for d in ~/.agents/skill-tiers/library/weicoz-local-ai-suite ~/.agents/skills/weicoz-local-ai-suite; do [ -d "$d/scripts" ] && { readlink -f "$d"; break; }; done)"
recall 飞书 收款 --all --limit=10 --json | \
  python3 "$SKILL_DIR/scripts/local_ai_suite.py" rerank-recall \
    --query "上次飞书收款多维表对账是怎么处理的" --top 5
```

- 退出码 `0`：直接按返回的 `relevance_score`（0–100）倒序呈现给用户。
- 退出码 `3`：网关离线或宿主机内存护栏拦截，立刻退回当前 Harness 大模型原生重排。

## 6. 强制调用披露规范

凡是在任务中使用或尝试使用了本 Skill（含 CLI、`ego-bridge` 与 `rerank-recall`），Agent **必须**在给用户的回答中详细列出调用明细，包含：调用场景与输入、命令/路由、实际调用模型（区分推理模型与无推理巡检）、客户端耗时（CLI 自动附带 `client_elapsed_ms`）与网关推理耗时（`latency_ms`）、结果摘要或降级回退说明。完整模板见 [SKILL.md](SKILL.md)。

## 7. 验收与测试

```bash
python3 skills/weicoz-local-ai-suite/scripts/test_local_ai_suite.py
```
