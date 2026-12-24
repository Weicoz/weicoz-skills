---
name: weicoz-0to1-ship
version: 1.4.0
description: >
  0→1 首单破冰、P95 单位经济、双 MoR 收款容灾与工程上线门禁（V4.5）：贯彻四件套 ≤1/3 工时红线、像素级模仿 6 层单、生产基建五件套与 PageSpeed/LCP/CLS 性能门禁、双对话隔离 TDD 与 exit 2/Hook 护栏（12%→0%）、SPEC 过期审计、发布前 4 转化通道硬检、Waffo+Dodo 双 MoR（严禁 Creem 直提支付宝）与 14/30 天硬结算。用于“怎么收第一笔钱”“选海外收款”“上线前生产审计”“算 AI 定价”“14天没付费诊断”。
---

# 首单破冰、经济模型与上线门禁（weicoz-0to1-ship · V4.5）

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

形态判据、**四件套工时红线（落地页 + 登录 + 支付 ≤ MVP 总耗时 `1/3`，核心功能 ≥ `2/3`）**与**像素级模仿 6 层对照单**见 [references/validation-and-mvp.md](references/validation-and-mvp.md)；AI 工程防翻车纪律（Goal Coding 8 要素、两阶段交接、悬案取证法、**双对话隔离 TDD + `PostToolUse` 禁 `test | tail` 吞退出码并显式 `exit 2` + Hook 硬护栏 12%→0% + SPEC 防静默过期 Audit**）见 [references/engineering-launch-audit.md](references/engineering-launch-audit.md)：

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

### Step 3：双 MoR 容灾、生产基建五件套、性能门禁与 130+ 上线审计

支付/基建五件套/性能门禁/防薅细则见 [references/compliance-payments.md](references/compliance-payments.md)，130+ 条生产级审查清单与工程防翻车细则见 [references/engineering-launch-audit.md](references/engineering-launch-audit.md)：

- **海外收款双 MoR 容灾（严禁单押 Creem）**：个人优先 **`Waffo Pancake`（大陆个人可用作主）+ `Dodo Payments`（备）**，公司可选 **`Clinkbill`**；**Creem 拒付风险高且严禁直提支付宝（收不到款）**，不得作唯一主力通道；上线前双通道小额自测跑通收款与提现（均以官网最新费率与条款为准）。
- **生产基建五件套与性能硬门禁**：必配 ① **Turnstile `Managed` 前后端双验**（禁裸前端）、② **Cloudflare R2 永久转存**（禁存 AI 临时 URL；大文件用 R2 预签名前端直传绕 100MB 限制）、③ **Resend 自有域名非阻塞发信**（`try-catch` 隔离）、④ **Cron + `CRON_SECRET` Bearer 鉴权**、⑤ **Crisp/邮箱/社群 + 5 处高冲动反馈触点**；上线必过 **PageSpeed 移动 `>60` / 桌面 `>80`、`LCP < 2.5s`、`CLS < 0.1`、首屏 `< 3s`**。
- **统计闭环、发布前 4 转化通道与工程防翻车**：统计首选 **`A7s.ai`** + **`Microsoft Clarity`**；发布前核验 **4 转化通道**（邮件订阅、Footer/Navbar 入口、OG 分享图、`Made by` 署名）与公开页 SSR/`robots.txt`/GSC+Bing/`/llms.txt`；正式收钱前必跑 **130+ 生产审计 Prompt + SPEC 过期 Audit**，核心测试走**双对话隔离 TDD** 与显式 **`exit 2`** Hook 拦截（跳过率 `12% → 0%`）。

### Step 4：前 10 客非自动化冷启动与 14/30 天硬裁决

- **前 10 客 7 步笨功夫（严禁沉迷自动发帖/自动外链）**：按 [references/validation-and-mvp.md](references/validation-and-mvp.md) 执行——1h 客户时间审计 → 一度/二度热引荐（熟人不计入陌生人实付）→ 线下/小会/小晚宴与公开吐槽区真人出没（Reddit **严禁猫狗图刷 karma**，必须遵循 2026 CQS 规则）→ `≤75` 词人话触达（先给 20 分钟真实诊断再要 30 分钟）；首两周每日查 GSC、`A7s.ai` 与 Clarity 愤怒点击。
- **Day 14 诊断线**：最多调 **2 轮**（第 1 轮查购买理由与价格锚点、第 2 轮查付费墙位置），且**必须在 Day 14 前用完**；14 天内 0 次“用户主动问怎么买”即判需求不痛（若核实流量全为羊毛党则先换源重算 14 天）。
- **Day 30 判决死线（严禁滑坡延期；提前达标可立即毕业）**：
  - 达到 **`stranger_paid_orders >= 10` 且 `visitor_conversion_rate >= 1%` 且 `refund_rate <= 10%`** → 写入 `graduated_at` 并置 `stage: N4_GROWTH_SCALE`，正式转交 **`weicoz-0to1-grow`** 进入放量期；
  - Day 30 任一项未达标（且从未毕业）→ 无条件执行归档止损（复制快照至 `0to1/archive/<active_id>-<date>.yaml`，在 `0to1/state.yaml` 置 `stage: N5_ARCHIVED` 并重置 `active_id` / `locked_at` / `launched_at` / `graduated_at` 与订单指标），保留通用模板与收款底座，回到 `weicoz-0to1-scout` 切下一个候选。
