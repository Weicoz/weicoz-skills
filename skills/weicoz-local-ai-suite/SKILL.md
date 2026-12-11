---
name: weicoz-local-ai-suite
version: 1.1.0
description: 调用内网部署的本地按需多模态与决策模型网关（RapidOCR、D3-mini 默认决策、D3-flash 按需独占、OmniParser v2、Qwen3-VL-4B、VLX-2B），用于高频噪音过滤、中文 OCR、GUI 控件解析与坐标定位、`weicoz-session-recall` 阶段 3 毫秒级重排，以及与 `ego-browser` 结合的单脚本本地多步闭环加速。零第三方依赖，断连或 503 内存护栏触发时以退出码 3 优雅降级；每次使用后必须在回答中强制详细披露调用场景、耗时与所调用模型。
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

## 5. 强制调用披露规范（每次使用必须输出）

只要本次任务调用或尝试调用了 `weicoz-local-ai-suite`（含直接 CLI、通过 `ego-bridge` 在 `ego-browser nodejs` 中调用，或经 `rerank-recall` 等上层流程间接调用），**必须在回复用户的正文中强制附带「本地模型调用明细（weicoz-local-ai-suite）」小节**，不得省略、不得含糊带过。

### 必报字段（缺一不可）
1. **调用场景与目的**：明确说明在哪个业务步骤/子任务中调用、输入对象是什么（如某张截图/Banner 图/某段文本/N 条候选会话）、为什么由本地网关处理。
2. **调用命令 / 接口路由**：写明实际执行的子命令或网关路径（如 `health`、`ocr`、`parse`、`locate`、`chat`、`decide`、`rerank-recall`、`ego-bridge`、`unload`）。
3. **实际调用的模型**：逐次列出实际触发推理的模型名（如 `rapidocr`、`d3-mini`、`d3-flash`、`omniparser`、`qwen3-vl-4b`、`vlx-2b`）；若仅执行了 `health` / `ego-bridge` / `unload` 未触发推理模型，必须明确写「无推理模型（仅网关状态巡检 / 脚本生成 / 内存卸载）」，不得把未调用的模型混写进列表。
4. **耗时明细与总耗时**：逐次写明客户端端到端耗时（取 CLI 输出的 `client_elapsed_ms` 或实测耗时）及网关推理耗时（取返回的 `latency_ms`，无则标「网关未返回」），并在文末汇总**本地调用总次数**与**总耗时**。
5. **结果与降级说明**：简述每次调用的产出摘要（如识别文字条数、定位坐标、选中项、重排条数）；若发生超时、网关离线、退出码 `3`（`503 host_memory_guard`）或跳过本地模型改走其他路径（如改用 DOM 源码提取），必须如实注明原因与回退方式，严禁脑补或虚报。

### 强制输出模板

```markdown
### 本地模型调用明细（weicoz-local-ai-suite）
- **总计**：共调用 N 次，本地累计耗时 X ms（推理耗时合计 Y ms）；涉及推理模型：`model_a`、`model_b`（或「无推理模型」）。

| # | 调用场景与输入 | 命令 / 路由 | 实际调用模型 | 客户端耗时 | 网关推理耗时 | 结果 / 降级状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | 网关健康与内存护栏预检 | `health` (`GET /health`) | 无推理模型（常驻 `rapidocr`） | 420 ms | — | 成功，`pool_ok=true` |
| 2 | 识别首页 Banner 宣传图文字 | `ocr` (`POST /v1/ocr`) | `rapidocr` | 365 ms | 318.5 ms | 成功，识别 3 条文本 |

- **未调用本地模型说明**（若任务中部分环节走原生流程或降级回退）：写明哪些环节未走本地模型及原因（例如「其余页面通过 DOM 提取，未调用 `d3-mini`/`omniparser`/`qwen3-vl-4b`」）。
```

> **例外边界**：仅当用户明确要求「只输出可直接复制发送给第三方的纯话术（如微信消息）」时，可将该明细放在话术分隔线外或上一轮汇报中，不得因压缩风格（如 `weicoz-ste` / `caveman`）而删除本节。

## 6. 验证与测试

```bash
python3 "$SKILL_DIR/scripts/test_local_ai_suite.py"
```
