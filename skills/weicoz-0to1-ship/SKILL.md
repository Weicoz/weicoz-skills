---
name: weicoz-0to1-ship
version: 1.1.0
description: >
  0→1 首单破冰、产品形态裁决、P95 单位经济核算、上线前技术地基与 14/30 天止损门禁：在选品锁定后决定走 48h Web、人工服务还是 5 天托管 Agent，用脚本算清毛利与免费额度上限，核对支付合规与防薅羊毛，并按 Day 14 诊断与 Day 30 硬结算防沉没拖延。用于“怎么收第一笔钱”“该做 Web 还是先卖服务”“算 AI 产品定价与免费次数”“产品上线 14 天没付费怎么诊断”。
---

# 首单破冰、经济模型与 14/30 天止损（weicoz-0to1-ship）

一句话：**开发可以并行，验证必须串行；先收真金白银首单，再谈扩张与放量。**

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
| Cloudflare Turnstile 接入 | `turnstile-spin` | 仅需 Managed 模式挂在发起生成请求点 |
| 付费墙结构与落地页文案优化 | `paywalls` / `copywriting` | 14 天内最多配合调 2 轮 |
| 社区冷启动、外联与邮件 | `community-marketing` / `cold-email` | 按版规发干货，避免硬广封号 |
| 退订挽留（Cancel Flow）与 Dunning | `churn-prevention` | 首推给暂停不给折扣 + 开放文本框 |
| 跨过 ≥10 实付后的深度放量 | `weicoz-0to1-grow` | 未达 10 单前不得大兴土木做大规模外链、多语种与内容工程 |

*(调用 L3 Skill 被宿主拒绝或找不到时，读取 `$HOME/.agents/skill-tiers/library/<name>/SKILL.md` 执行。)*

## 执行流程

### Step 1：首单形态裁决（防重工程逃避卖货）

详细判据见 [references/validation-and-mvp.md](references/validation-and-mvp.md)，按唯一问题切分：

1. **周末内可标准化交付确定结果** → **48h 单页 Web MVP**（首页免登录即用核心功能 + 预设示例 + 1 档一次性支付链接，暂不做复杂月订阅与长文库）。
2. **需理解场景、来回沟通、交付因人而异** → **零代码先卖人工服务/报告**（用现成支付链接收款，跑通 3–5 单抽共性后再产品化）。
3. **存在已有重复 SOP 且做错有实际损失** → **5 天托管 Agent 轻验证**（Day 2 手工交付结果给 3 人 → Day 3 报价收钱手工跑 → Day 4 把 SOP 封装 Skill 挂独立主机 → Day 5 接通讯渠道并保留发送前人工确认；首版严禁自动写操作）。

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

### Step 3：上线前 ≤1 天技术地基、防薅羊毛与合规检查单

完整参考与易变平台注意事项见 [references/compliance-payments.md](references/compliance-payments.md)（所有第三方条款以官网最新文档为准）：

- **反薅羊毛 4 联防**：① **严禁“每日重置”免费额度**（改“首周共 N 次”或“每月 N 次不累积”）；② 发起生成请求点挂 Turnstile Managed（委派 `turnstile-spin`）；③ 后端按账号+IP+设备指纹+支付方式四维限流；④ API Key 仅存后端。
- **合规最小集**：隐私政策 / 服务条款 / 退款政策三页与产品真实行为逐条一致；用户上传文件尽量浏览器本地解析或处理后不落库；显眼放退款入口、可疑单主动全退防拒付（Chargeback）；出海统计优先无 Cookie 的轻量工具（如 Plausible / OpenPanel）规避隐私争议。
- **上线前 ≤1 天技术地基（归本阶段必做，不额外超 1 天）**：仅对公开介绍/案例/示例页做 SSR（登录后工具页勿硬做）；检查模板未默认屏蔽 AI 爬虫并在 `robots.txt` 放行 `Bingbot` / `Googlebot` / AI 搜索 Bot；提交 `sitemap.xml` 至 GSC & Bing；补 `/llms.txt`；首屏不滚动即见 H1 问题与 40–120 字独立直答。

### Step 4：前 10 单冷启动与 14/30 天硬裁决

- **首两周每日必做**：每天看 GSC 抓取与索引（遇“已发现未索引”当日排查）；在 1–2 个目标垂直社区合规发干货并埋 4 收费站（邮件订阅、导航入口、可分享结果图、署名）；挂 Clarity 专看**愤怒点击**与 `feedback@` 邮箱。
- **Day 14 诊断线**：最多调 **2 轮**（第 1 轮查购买理由与价格锚点、第 2 轮查付费墙位置），且**必须在 Day 14 前用完**；14 天内 0 次“用户主动问怎么买”即判需求不痛（若核实流量全为羊毛党则先换源重算 14 天）。
- **Day 30 判决死线（严禁滑坡延期；提前达标可立即毕业）**：
  - 达到 **`stranger_paid_orders >= 10` 且 `visitor_conversion_rate >= 1%` 且 `refund_rate <= 10%`** → 写入 `graduated_at` 并置 `stage: N4_GROWTH_SCALE`，正式转交 **`weicoz-0to1-grow`** 进入放量期；
  - Day 30 任一项未达标（且从未毕业）→ 无条件执行归档止损（复制快照至 `0to1/archive/<active_id>-<date>.yaml`，在 `0to1/state.yaml` 置 `stage: N5_ARCHIVED` 并重置 `active_id` / `locked_at` / `launched_at` / `graduated_at` 与订单指标），保留通用模板与收款底座，回到 `weicoz-0to1-scout` 切下一个候选。
