---
name: weicoz-local-ai-suite
version: 1.0.0
description: 调用内网部署的本地按需多模态与决策模型网关（RapidOCR、D3-mini 默认决策、D3-flash 按需独占、OmniParser v2、Qwen3-VL-4B、VLX-2B），用于高频噪音过滤、中文 OCR、GUI 控件解析与坐标定位、`weicoz-session-recall` 阶段 3 毫秒级重排，以及与 `ego-browser` 结合的单脚本本地多步闭环加速。零第三方依赖，断连或 503 内存护栏触发时以退出码 3 优雅降级。
whenToUse: 需要把高频分类/分流、批量截图 OCR、UI 控件定位、`session-recall` 候选重排或 `ego-browser` 无 DOM/多步循环交给本地内网模型以节省云端 Token 与延迟时使用。
---

# 本地多模态模型套件客户端（weicoz-local-ai-suite）

面向内网按需模型网关的统一 CLI 与 `ego-browser` 闭环扩展。不往各机器散装脚本，不修改上游或宿主 Skill 源码。

下文 `$SKILL_DIR` 指真实脚本目录（兼容 `weicoz-skill-tiers` L2/L3 桩与原生软链）：

```bash
SKILL_DIR="$(for d in ~/.agents/skill-tiers/library/weicoz-local-ai-suite ~/.agents/skills/weicoz-local-ai-suite; do [ -d "$d/scripts" ] && { readlink -f "$d"; break; }; done)"
CLI="python3 $SKILL_DIR/scripts/local_ai_suite.py"
```

## 1. 环境变量与退出码约定

- `LOCAL_AI_SUITE_URL`（必填）：网关根地址，例如 `http://127.0.0.1:8100` 或局域网地址；仅保存在本机 `~/.zsh_secrets`，不得写入仓库。
- `LOCAL_AI_SUITE_TOKEN`（可选）：开启鉴权时的 Bearer Token。
- `LOCAL_AI_SUITE_TIMEOUT`（可选）：单次推理超时秒数，默认 `60`；健康检查探测默认 `2.5s`。
- **退出码契约**：
  - `0`：本地调用成功，stdout 输出标准 JSON。
  - `2`：配置或参数缺失（如未设 `LOCAL_AI_SUITE_URL`），按指引提示配置。
  - `3`：**需要优雅降级**（网关不可达、连接超时或触发 `503 host_memory_guard` 内存保护）。上层 Skill 或 Agent 收到 `3` 时必须直接回退云端模型或原生流程，不得死循环重试。

## 2. 引擎选型与分工（守住边界）

| 任务类型 | 命令 / 路由 | 默认模型 | 定位与边界 |
| :--- | :--- | :--- | :--- |
| 健康与水位检查 | `health` | 网关 + `RapidOCR` | 读取 6 引擎状态、宿主机 `free_pct` / `swap_used_mb` 与护栏状态 |
| 隐私回单 / 截图中文 OCR | `ocr <img_path>` | `RapidOCR`（常驻） | ~340ms，零额外内存；原图全程不出内网 |
| 高频文本分流 / 过滤 / 决策 | `decide` | `d3-mini`（默认） | ~170ms，零新增 Swap；适合群消息/日报/邮件初筛与结构化选择 |
| 复杂文本/带图高难决策 | `decide --model d3-flash` | `d3-flash`（按需独占） | 仅在低频高难判断且 `solo_ok=true` 时使用 |
| 结构化 UI 控件表提取 | `parse <img_path>` | `OmniParser v2` | ~215–470ms；与 `d3-mini`（0.40s）或 `qwen3-vl-4b`（1.19s）可热同驻 |
| 自然语言目标坐标定位 / 看图 | `locate` / `chat` | `Qwen3-VL-4B` | 像素坐标误差 1–4px；带图定位优先于让 `d3-mini` 盲看稀疏截图 |
| `session-recall` 阶段 3 重排 | `rerank-recall` | `d3-mini`（默认） | 直接消费 `recall ... --json` 输出，0–100 贴合度倒序重排 |
| 立即释放重模型内存 | `unload [--model <m>]` | — | 任务结束或宿主压力高时主动释放 |

> **视觉分工红线**：`d3-mini` 强项在文本与结构化控件表决策，不适合直接盲看稀疏或复杂截图；带图界面操作必须走 `parse / ocr -> decide`（`OmniParser + D3-mini`）或 `locate / chat`（`Qwen3-VL-4B`）。

## 3. 核心命令

```bash
# 1. 健康与内存护栏巡检
$CLI health

# 2. 中文 OCR（回单/报错截图）
$CLI ocr /path/to/image.png

# 3. 文本决策分流（默认 d3-mini；--choice 传 key=描述）
$CLI decide \
  --state '微信群消息：@客服 下单支付报 500 半小时无人响应' \
  --choice 'escalate=未回复的客户故障或紧急报错' \
  --choice 'ignore=正常闲聊或已解决致谢'

# 4. 结构化 UI 控件提取（OmniParser v2）
$CLI parse /path/to/screen.png --conf 0.05

# 5. 自然语言像素坐标定位（Qwen3-VL-4B）
$CLI locate /path/to/screen.png --target '右上角红色关闭按钮'

# 6. weicoz-session-recall 阶段 3 本地重排（退出码 3 自动回退当前大模型）
recall 飞书 --all --limit=10 --json | $CLI rerank-recall --query '上次飞书收款多维表对账怎么做' --top 5

# 7. 生成 ego-browser nodejs 可直接注入的本地闭环助手代码
$CLI ego-bridge --out /tmp/ego-m6-helper.mjs
```

## 4. 与 `ego-browser` 结合（单脚本本地闭环提速）

- **不修改 `ego-browser` 原 Skill**，保持上游可升级。
- **何时结合**：仅在 (a) Canvas/图表/无 DOM 语义弹窗需视觉坐标点击，(b) 网页图片/不可复制文本需本地 OCR，或 (c) 明确边界内的多步机械翻页/点选/批量列表降噪时使用。普通 DOM 明确步骤直接走 `ego-browser` 原生 `page.snapshot()` + `@ref`。
- **环境变量注意**：`ego-browser nodejs` 不继承 shell 的 `process.env`。先运行 `$CLI ego-bridge --out /tmp/ego-m6-helper.mjs` 生成带本机端点（读取自环境变量，不入库）的临时 ESM 助手，再在 `ego-browser nodejs` 中 `import` 使用；完整模式见 [references/ego-browser-loop.mjs](references/ego-browser-loop.mjs)。

## 5. 验证与测试

```bash
python3 "$SKILL_DIR/scripts/test_local_ai_suite.py"
```
