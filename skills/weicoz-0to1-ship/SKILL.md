---
name: weicoz-0to1-ship
version: 1.3.0
description: >
  0→1 首单破冰、产品形态裁决、P95 单位经济核算、双 MoR 收款容灾、AI 工程上线门禁与 14/30 天止损（V4.4）：锁定选品后裁决 48h Web/人工服务/托管 Agent，贯彻 $20 最穷栈与沙箱 CPU 秒计费，用脚本算清 P95 毛利与免费上限，接入 Waffo+Dodo 双 MoR（严禁前端开权/防测卡/防机刷）与 A7s.ai 统计，过 130+ 生产级审查 Prompt 后用前 10 客笨功夫与 4 道人性阻力拆解拿首单（可联动同系列 logic-map 防改坏与 funnel-probe 漏斗探针），按 Day 14/30 硬结算。用于“怎么收第一笔钱”“选海外收款通道”“上线前安全工程审计”“算 AI 定价与免费次数”“上线 14 天没付费怎么诊断”。
---

# 首单破冰、经济模型与上线门禁（weicoz-0to1-ship · V4.4）

一句话：**开发可以并行，验证必须串行；先压低固定成本并备好双收款通道，过上线审计后用笨功夫收下真金白银首单。**

## 唯一产物与状态契约

- 交付物：`0to1/ship-card.md`（首单形态、单位经济表、上线前检查单、前 10 单冷启动与 14/30 天裁决记录）。
- 同步更新唯一状态文件 `0to1/state.yaml`（字段定义见 `../weicoz-0to1-help/references/state-schema.md`）：
  - 上线当日填 `launched_at` 并置 `stage: N3_LIVE_14D_DIAG`；
  - 记录每次付费墙调整（`paywall_adjustments_used <= 2`）与实付/转化/退款数据；
  - 提前或在 Day 30 首次达放量线时写入 `graduated_at: YYYY-MM-DD`、升级 `stage: N4_GROWTH_SCALE` 并交接 `weicoz-0to1-grow`（已毕业后指标回落转 `N4_DEGRADED` 由 `grow` 止血，禁止误走 Day 30 归档）；
  - Day 30 未达标（或 `N2` 锁定满 30 天仍未上线）时执行归档重置（复制快照至 `0to1/archive/`，置 `stage: N5_ARCHIVED` 并清空 `active_id` / `locked_at` / `launched_at` / `graduated_at` 与订单指标；若配了 `WEICOZ_0TO1_REGISTRY` 同步移除该路径）。

## 专项委派矩阵（本 Skill 只管阶段决策门与硬阈值，不复制专项模板）

| 专项工作 | 委派 Skill | 备注 |
| :--- | :--- | :--- |
| 独立站域名、部署与生产上线 | `standalone-site-launch` | 商用免费托管优先允许商用的平台，避免在禁止商用的免费层接支付 |
| AI 编程防改坏逻辑地图（6 层 9 类编号索引） | `weicoz-0to1-logic-map` | 核心页面/接口 ≥3 个后建立，改前强制过 4 问影响面门禁 |
| 前 100 付费漏斗归因、`$5/天` 精准探针与测卡巡检 | `weicoz-0to1-funnel-probe` | 上线后拆曝光/点击/注册/付费断层，含飞书日报与异常单标红 |
| Cloudflare Turnstile 接入 | `turnstile-spin` | 仅需 Managed 模式挂在发起生成请求点 |
| 付费墙结构与落地页文案优化 | `paywalls` / `copywriting` | 14 天内最多配合调 2 轮 |
| 社区冷启动、外联与邮件 | `community-marketing` / `cold-email` | 按版规发干货，避免硬广封号 |
| 退订挽留（Cancel Flow）与 Dunning | `churn-prevention` | 首推给暂停不给折扣 + 开放文本框 |
| 跨过 ≥10 实付后的深度放量 | `weicoz-0to1-grow` | 未达 10 单前不得大兴土木做大规模外链、多语种与内容工程 |

*(调用 L3 Skill 被宿主拒绝或找不到时，读取 `$HOME/.agents/skill-tiers/library/<name>/SKILL.md` 执行。)*

## 执行流程

### Step 1：首单形态裁决与极简工程协作

形态判据见 [references/validation-and-mvp.md](references/validation-and-mvp.md)，AI 工程开发纪律（**Goal Coding 8 要素完成契约**、**两阶段交接**：探索期放手发散→定型期人夺方向盘刻入品味、**悬案取证法**：复杂 Bug 禁让 AI 猜而先设计取证监控）见 [references/engineering-launch-audit.md](references/engineering-launch-audit.md)：

1. **周末内可标准化交付确定结果** → **48h 单页 Web MVP**（贯彻 **`$20` 最穷技术栈**如单机 VPS + SQLite WAL + 轻量静态栈压成本分母获无限 Runway；免登录出首张结果 + 预设示例 + 1 档一次性支付/点数包破订阅疲劳）。
2. **需理解场景、来回沟通、交付因人而异** → **零代码先卖人工服务/报告**（现成支付链接先跑 3–5 单，按“重复 3 次分水岭”抽共性再写代码）。
3. **存在已有重复 SOP 且做错有实际损失** → **5 天托管 Agent 轻验证**（Day 2 手工交付 3 人 → Day 3 报价收钱手工跑 → Day 4 封 Skill 挂主机 → Day 5 接通讯渠道并保留人工确认；首版严禁自动写操作；需沙箱时优先 CPU 秒计费如 Cloudflare，警惕 E2B 吐字空转烧时长）。

### Step 2：运行 P95 单位经济与免费额度脚本

严禁按均值拍脑袋定价格和免费次数，必须运行零依赖核算脚本（`--p95-api-cost` 为**单周期 P95 API 成本**：一次性买断填单笔成本，订阅模式填**单月**成本并由脚本自动乘以 `--retention-months`）：

```bash
node <本skill目录>/scripts/unit_economics.mjs \
  --billing-model one_time --price 19 \
  --p95-api-cost 1.5 --free-call-cost 0.02 \
  --free-to-paid-rate 0.005 --fee-pct 0.05 --fee-fixed 0.50 --refund-pct 0.10 --human
```

脚本按净边际贡献给出可复核输出（加 `--strict-exit` 时阻断退出码 `3`）：
- **API 成本占总收入比（连续四档，含浮点容差）**：`<=20%` 安全（≥×5） / `20%–33.3%` 警戒（×3–×5） / `33.3%–50%` 压缩（×2–×3） / `>50%` 阻断（<×2）。
- **单免费用户成本上限与免费次数上限**：`net_ltv × free_to_paid_rate / cost_per_free_call`（`0.5%` 为免费试玩池保守反薅假设，刻意严于 Day 30 整站访客付费率 `>= 1%` 硬线）。

### Step 3：双 MoR 容灾、统计基建、防薅与上线前 130+ 生产审计

支付/统计/防薅细则见 [references/compliance-payments.md](references/compliance-payments.md)，130+ 条生产级审查清单与前置 Prompt 见 [references/engineering-launch-audit.md](references/engineering-launch-audit.md)：

- **海外收款双 MoR 容灾（严禁单押 Creem）**：警示 Creem 自 2026-05 自建风控后合法 AI 产品支付/续费拒付飙升；个人无主体优先 **`Waffo Pancake` + `Dodo Payments`**（免公司主体、支持微信支付，Dodo 含 AI 计费与 MCP），公司化复杂订阅/Agent 可选 **`Clinkbill`**（支持 PayPal）；**铁律：收款命脉不得只有一条，必须预备双通道并小额自测跑通收款与提现**（均以官网最新费率与条款为准）。
- **统计闭环与反薅 4 联防**：统计首选 **`A7s.ai`**（免费 5 站 10 万真人 PV + 100 万 AI 爬虫不计费 + 零代码收入归因 + GSC 雷达 + Cloudflare 存档 + 41 工具远程 MCP）+ **`Microsoft Clarity`**（Plausible / OpenPanel 备选）；反薅坚持①禁“每日重置”免费额度、②生成点挂 Turnstile Managed、③后端四维限流、④API Key 隔离与消费熔断告警。
- **≤1 天技术地基与 130+ 上线审计**：公开页 SSR、`robots.txt` 放行 `Googlebot`/`Bingbot`/AI 爬虫、提交 GSC & Bing、补 `/llms.txt`、三合规页一致；正式收钱前**必跑一轮 130+ 生产级审查 Prompt**（重点扫认证越权、金额整数化与支付幂等防双扣、密钥轮换、Agent 死循环成本熔断）。

### Step 4：前 10 客非自动化冷启动与 14/30 天硬裁决

- **前 10 客 7 步笨功夫（严禁沉迷自动发帖/自动外链）**：按 [references/validation-and-mvp.md](references/validation-and-mvp.md) 执行——1h 客户时间审计 → 一度/二度热引荐（熟人不计入陌生人实付）→ 线下/小会/小晚宴与公开吐槽区真人出没 → `≤75` 词人话触达（先给 20 分钟真实诊断再要 30 分钟）；首两周每日查 GSC、`A7s.ai` 与 Clarity 愤怒点击。
- **Day 14 诊断线**：最多调 **2 轮**（第 1 轮查购买理由与价格锚点、第 2 轮查付费墙位置），且**必须在 Day 14 前用完**；14 天内 0 次“用户主动问怎么买”即判需求不痛（若核实流量全为羊毛党则先换源重算 14 天）。
- **Day 30 判决死线（严禁滑坡延期；提前达标可立即毕业）**：
  - 达到 **`stranger_paid_orders >= 10` 且 `visitor_conversion_rate >= 1%` 且 `refund_rate <= 10%`** → 写入 `graduated_at` 并置 `stage: N4_GROWTH_SCALE`，正式转交 **`weicoz-0to1-grow`** 进入放量期；
  - Day 30 任一项未达标（且从未毕业）→ 无条件执行归档止损（复制快照至 `0to1/archive/<active_id>-<date>.yaml`，在 `0to1/state.yaml` 置 `stage: N5_ARCHIVED` 并重置 `active_id` / `locked_at` / `launched_at` / `graduated_at` 与订单指标），保留通用模板与收款底座，回到 `weicoz-0to1-scout` 切下一个候选。
