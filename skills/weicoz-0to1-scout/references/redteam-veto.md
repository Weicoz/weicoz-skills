# 红队泼冷水、8 条硬红线与透明打分规范

## 一、第 0 问与四格填空前置门（填不满禁止写代码）

每个候选方向在写代码前必须先答完 **第 0 问（People Market Fit）** 与 **四格填空**：
- **第 0 问（`pmf_why_me`）**：产品 100% 可被 AI 复刻时，**为什么是我**能持续触达这类用户并建立不可抄走的长期信任？（背景与选品框架见 [selection-frameworks-v43.md](selection-frameworks-v43.md)）
- **四格填空**：**什么具体的人**（拒绝“中小企业/创作者”等泛标签）＋ **在什么具体场景下** ＋ **现在怎么凑合并付出什么代价（钱/时间）** ＋ **愿意花多少钱解决什么具体问题**。

## 二、5 组强制魔鬼代言人泼冷水 Prompt（先让 AI 当反方辩手）

AI 天生讨好用户，最危险的是用同样热情把烂想法做成产品级。别问「这想法怎么样」，要问「**这想法最可能在哪里崩**」，按阶段对候选方向依次执行以下 5 组 Prompt，直到泼不出硬伤为止：

1. **需求苏格拉底追问（写代码前）**：
   > “我怀疑我没说清楚，你先别写代码，要像苏格拉底一样追问我，先帮助我完善需求。”
2. **技术方案零情绪 CR（方案出来后）**：
   > “我有哪 3 个隐含假设没确认？哪里过度工程？我想要你给我来一次极不友好、一点情绪价值都不给的 Code Review。”
3. **偏见投资人挑刺（立项/调定价时）**：
   > “请扮演一个刚听完我竞争对手路演、已经对我有偏见的投资人。说出你最不想投我的 3 个理由；再指出我自以为是的优势里、最经不起推敲的那一个。”
4. **赛道 5 年死法对照（准备杀入市场前）**：
   > “请列出过去 5 年这个赛道死掉的产品，按死法分类（如无分发、大厂原生覆盖、免费替代过强、边际成本失控、一次性用完即走、合规封号、交付过重）。它们当年也跟我一样自信。我现在哪一点，跟它们当年最像？”
5. **5 年后后悔的自己写信（重大投入 / All-in 决策前）**：
   > “请扮演 5 年后已经因为这个决定后悔了的我，给现在的我写一封信。具体到我会失去什么、具体到我现在哪个自欺最致命。不许安慰，越无情越好。”

## 三、第 0 闸门与 8 条一票否决红线（`score_opportunity.mjs` 确定性校验）

| 编号 | 字段来源（JSON） | 红线定义 | 核验要点 |
| :---: | :--- | :--- | :--- |
| **V0** | `pmf_why_me` / `veto_checks.people_market_fit`（可选，向后兼容） | 未过 `People Market Fit` 第 0 问 | 显式 `people_market_fit === false` 直接一票否决；省略两字段时保持兼容旧 Schema，但输出非阻断提醒要求立项前补齐“为什么是我”依据 |
| **V1** | `veto_checks.four_box_complete` | 四格填空不完整 | `!== true` 即否决：说不出具体用户、场景、现行替代代价与问题 |
| **V2** | 由 `evidence.*` 自动计算 | 缺少真实痛点或付费行为证据 | 须满足（`pain_mentions >= 3` 且 `pain_platforms >= 2`）或 `verified_paid_behavior === true` |
| **V3** | `veto_checks.has_distribution_path` | 无清晰首周分发触达路径 | `!== true` 即否决：答不出“无壁垒时代为什么是我拿到前 300 精准用户” |
| **V4** | `veto_checks.data_ip_clean` | 数据源/IP/商标合规不干净 | `!== true` 即否决：依赖无 `LICENSE` 仓库、未授权爬虫商用或域名/产品名含商标词（须先查 USPTO & EU 商标库） |
| **V5** | `veto_checks.payment_compliant` | 触碰支付通道禁区或灰产 | `!== true` 即否决：涉及外挂代挂、侵权、灰产擦边或支付通道禁售类目 |
| **V6** | `veto_checks.model_upgrade_friend` | 基础模型升级 10 倍会清零价值 | `!== true` 即否决：只做基础模型短期缺陷补丁，而非随模型变强而受益的交付层 |
| **V7** | `veto_checks.delivery_within_budget` | 交付重量超出启动预算与周期 | `!== true` 即否决：重硬件/重审批/长开发，无法在低预算内完成首单闭环 |
| **V8** | `veto_checks.real_pay_testable` | 无法设计真金白银首单验证 | `!== true` 即否决：只能靠口头夸赞或免费 Waitlist，无法在 7–14 天内测真实付费 |

> **数据源合规三条合法路**：① 官方付费/授权 API；② 明确允许商用的开源/公开许可（MIT/Apache 等，无 `LICENSE` 默认保留所有权利）；③ 改为“用户上传/本地解析自有数据，产品只做纯处理工具”。

## 四、5 维透明评分锚点（满分 100）

公式：`总分 = 3×pay_intent + 3×distribution + 2×personal_edge + 1×delivery_ease + 1×compounding`

| 维度（0–10 分） | 权重 | 2 分（低） | 5 分（中） | 8–10 分（高） |
| :--- | :---: | :--- | :--- | :--- |
| `pay_intent` 付费意图 | ×3 | 免费替代充斥、仅轻微不便 | 有明确省时需求，需教育付费 | 已有频繁付费行为/外包/昂贵软件替代 |
| `distribution` 分发清晰度 | ×3 | 无聚集地、强平台封杀自推 | 有公开社区或搜索词簇，需按规冷启动 | 精准高意图流量直达（老丑站词簇或自有垂直圈） |
| `personal_edge` 个人优势 | ×2 | 全陌生领域、零现成资产 | 具备通用技术栈与模板 | 有垂直场景深认知、现成合规引擎或稳定 SOP |
| `delivery_ease` 交付轻便度 | ×1 | 重硬件/多端审批/数月研发 | 1–2 周可出可用版本 | 周末 48h 内可出单核 Web 或零代码服务收首单 |
| `compounding` 长期复利 | ×1 | 单次热点、易被抄走归零 | 可延续数季，有轻度数据沉淀 | 嵌进工作流/外部周期复购/可跨品类复用 |

- **门槛与决胜**：无红线否决且 `总分 >= 60` 方可进入排序；最高分唯一项标 `ACTIVE`，其余标 `WATCH`；同分按 `pay_intent → distribution → personal_edge` 顺序决胜，仍完全打平时输出 `TIE_NEEDS_HUMAN` 交人拍板；全部不达标输出 `active_id: null` 与 `RETURN_TO_COLLECTION`。

## 五、三模式候选输入 JSON Schema（供 `score_opportunity.mjs` 读取）

每条候选必须带**非空唯一字符串 `id`**、显式 **`acquisition_mode`**（`seo` | `social_direct` | `managed_agent`）与对应的模式检查块；V4.3 新增可选字段 **`pmf_why_me`**（第 0 问理由字符串）、**`product_class`**（`"A"` 爆品信息差 / `"B"` 品牌复利）与 **`veto_checks.people_market_fit`**（布尔值，仅显式为 `false` 时触发 `V0` 否决，缺省完全兼容既有输入）：

```json
{
  "candidates": [
    {
      "id": "cand-seo-01",
      "name": "Invoice CSV Cleaner",
      "acquisition_mode": "seo",
      "product_class": "B",
      "pmf_why_me": "长期服务跨境财务群体，能直达核心社区并理解实际对账格式痛点",
      "veto_checks": {
        "people_market_fit": true,
        "four_box_complete": true,
        "has_distribution_path": true,
        "data_ip_clean": true,
        "payment_compliant": true,
        "model_upgrade_friend": true,
        "delivery_within_budget": true,
        "real_pay_testable": true
      },
      "evidence": {
        "pain_mentions": 5,
        "pain_platforms": 2,
        "verified_paid_behavior": true,
        "data_source_type": "real"
      },
      "seo_metrics": {
        "volume": 1200,
        "kd": 11,
        "cpc": 1.8,
        "has_outdated_serp_competitor": true,
        "hits_serp_no_go_zone": false
      },
      "scores": {
        "pay_intent": 7,
        "distribution": 7,
        "personal_edge": 7,
        "delivery_ease": 8,
        "compounding": 7
      }
    },
    {
      "id": "cand-social-02",
      "name": "Boutique Audit Concierge",
      "acquisition_mode": "social_direct",
      "veto_checks": {
        "four_box_complete": true,
        "has_distribution_path": true,
        "data_ip_clean": true,
        "payment_compliant": true,
        "model_upgrade_friend": true,
        "delivery_within_budget": true,
        "real_pay_testable": true
      },
      "evidence": {
        "pain_mentions": 4,
        "pain_platforms": 2,
        "verified_paid_behavior": true
      },
      "social_checks": {
        "reachable_community_verified": true,
        "manual_cost_or_sop_verified": true
      },
      "scores": {
        "pay_intent": 8,
        "distribution": 7,
        "personal_edge": 8,
        "delivery_ease": 8,
        "compounding": 6
      }
    },
    {
      "id": "cand-agent-03",
      "name": "Weekly Vendor PO Watcher",
      "acquisition_mode": "managed_agent",
      "veto_checks": {
        "four_box_complete": true,
        "has_distribution_path": true,
        "data_ip_clean": true,
        "payment_compliant": true,
        "model_upgrade_friend": true,
        "delivery_within_budget": true,
        "real_pay_testable": true
      },
      "evidence": {
        "pain_mentions": 3,
        "pain_platforms": 2,
        "verified_paid_behavior": true
      },
      "managed_agent_checks": {
        "has_existing_sop": true,
        "read_only_or_human_approval_v1": true,
        "reachable_community_verified": true,
        "high_manual_replacement_value": true
      },
      "scores": {
        "pay_intent": 9,
        "distribution": 6,
        "personal_edge": 7,
        "delivery_ease": 6,
        "compounding": 8
      }
    }
  ]
}
```
