---
name: weicoz-0to1-funnel-probe
version: 1.2.0
description: >
  0→1 系列前 100 付费用户漏斗归因与精准探针（V1.2 / 套件 V4.5）：定位曝光×点击×激活×付费断层，内置 200 欧美样本标尺、商业化 UV 坐标系与跳出率红灯线、$5/天 Search 探针护栏、测卡标红、上游 27 条 6 类正则脱敏、单条独立反馈自进化闭环、上线后全链复核与 48h/7d/14d 控制变量复盘回填（更新原始决策及 R__/T__）。用于“拆解转化漏斗”“上线没付费找断层”“配5美元广告探针”“排查测卡盗刷”“上线后复盘回填”。
---

# 前 100 付费漏斗归因与精准探针（weicoz-0to1-funnel-probe · V1.2）

一句话：**先算清曝光/点击/激活/付费到底断在哪一环，再用 `$5/天` 精准样本 + 录屏 + 测卡预警跑出真实首单，绝不盲改代码或瞎烧广告费。**

## 适用边界与系列定位

- **所属系列**：`weicoz-0to1-*` 套件 B 层专项转化与冷启动探针（配合 `weicoz-0to1-ship` 的 14/30 天诊断与 `weicoz-0to1-grow` 放量前排查使用）。
- **核心原则**：
  - 不满 **200 名欧美 Tier-1 精准访客** 前，不得轻率宣布“需求证伪”；
  - 参照**商业化 UV 坐标系与跳出率红灯线**：订阅 `$10k/月 ≈ 10–30 万` 发达国家 UV；精准流量跳出率 **`< 40%` 优、`< 50%` 合格、`> 70%` 红灯**（细则见 `references/ads-probe-and-triage.md`）；
  - 每周只改 **1 处**对应瓶颈变量（不一次性乱改文案+价格+功能）；
  - 发现 **0 核心使用却直接付款** 或频繁换卡异常单，立即主动全额退款防拒付率突破 `0.5%`；
  - 复盘与反馈闭环遵循**上游 27 条 6 类正则脱敏**（喂给 AI 前先剥离密钥/身份/财务/客户/隐私/营收）与**单条独立反馈文件自进化闭环**（逐条落盘防覆盖，约 **10 次覆盖 80% 规律 / 50 次趋近 100% 贴合业务**）；
  - **上线后全链复核与复盘回填**：上线后完整复核**到达 → 开始 → 首个有效结果 → 结账 → 实付 → 成功交付 → 退款**，按 **48 小时、7/14 天**及项目约定周期控制变量复盘渠道/产品/定价/交付，并将新证据回填原始决策（`docs/project.md` / `0to1/ship-card.md`）并更新对应 `R__` 需求与 `T__` 用例（统一规范见 `../weicoz-0to1-ship/references/research-ux-acceptance.md`）。

## Step 1：运行确定性漏斗诊断与风控巡检脚本

将当前周期数据（来自 `A7s.ai` / Clarity / 支付后台 / 广告后台）整理为 JSON（完整字段见 [references/ads-probe-and-triage.md](references/ads-probe-and-triage.md)），运行零依赖诊断脚本：

```bash
node <本skill目录>/scripts/funnel_probe.mjs diagnose --in <0to1/funnel-metrics.json> --human
```

脚本确定性输出 4 类裁决（加 `--strict-exit` 时存在阻断告警退出码 `3`）：
1. **四环转化率拆解**：`CTR`（点击率）、`核心激活率`、`付费墙触达率`、`付费墙转化率`、`整站访客付费率`、`退款率`；
2. **200 精准样本标尺检查**：精准访客 `< 200` 时标出 `SAMPLE_BELOW_200`，提示先补齐精准流量再判生死；
3. **唯一主瓶颈定性**：按优先级锁定 `ZERO_TRAFFIC` / `LOW_AD_CTR` / `FIRST_SCREEN_DROP` / `PAYWALL_OR_PRICING_DROP` / `HIGH_REFUND_RISK` / `HEALTHY_READY_TO_SCALE`，并给出对应 1 项改版动作；
4. **双风控护栏巡检**：
   - **测卡盗刷标红（`CARD_TESTING_ALERT`）**：自动揪出 `core_actions === 0` 却产生付费或单客尝试 `>= 3` 张卡的异常订单；
   - **Google Ads 探针护栏**：检查是否误开 PMax、是否超 `$10/天` 探针预算、是否单次调价 `> +20%`、是否未排除低付费地区。

## Step 2：按瓶颈执行最小改版动作（每周只改 1 处）

详细 SOP 见 [references/ads-probe-and-triage.md](references/ads-probe-and-triage.md)：

| 诊断结果 | 对应 1 项高杠杆动作 |
| :--- | :--- |
| `ZERO_TRAFFIC` / `SAMPLE_BELOW_200` | 按 `$5/天` 精准搜索词探针 SOP 开单组 Search 广告（禁 PMax、锁欧美 Tier-1、排印度等低付费区），或去垂直社区真答攒满 200 精准访客 |
| `LOW_AD_CTR`（`CTR < 2%`） | 只改广告标题与精准意图词匹配，不碰落地页代码 |
| `FIRST_SCREEN_DROP`（激活 `< 20%`） | 按 **4 道人性阻力**（惯性/费力/情绪/逆反）看 20 条 Clarity 录屏：加一键脱敏示例 Demo、确保登录不丢已传/已填状态 |
| `PAYWALL_OR_PRICING_DROP`（付费墙 `< 3%`） | 改 **三行极简定价卡片**（压低未付放弃率），在报税季/节假日挂倒计时横幅，或针对二次点击付费墙用户测试挽留券 |
| `CARD_TESTING_ALERT` | 立即对异常订单主动全额退款并拉黑账号/IP，严守 `< 0.5%` 拒付生死线 |

## Step 3：可选飞书自定义机器人日报（默认演练不外发）

生成结构化运营日报载荷（默认只打印 JSON，绝不未经指令外发）：

```bash
node <本skill目录>/scripts/funnel_probe.mjs digest --in <0to1/funnel-metrics.json>
```

仅当用户明确要求推送飞书群且已配置环境变量 `WEICOZ_0TO1_FEISHU_WEBHOOK_URL` 时，才加 `--send` 执行发送：

```bash
node <本skill目录>/scripts/funnel_probe.mjs digest --in <0to1/funnel-metrics.json> --send
```
