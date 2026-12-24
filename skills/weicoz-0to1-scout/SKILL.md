---
name: weicoz-0to1-scout
version: 1.5.0
description: >
  0→1 产品选品、关键词词簇筛选与红队一票否决门禁（V4.5）：过 People Market Fit 第 0 问、「无网络效应+有迁移成本」护城河、API 可行性 3 问与 ELO 95% CI 低价替代、STEP/SOAP、五栏证据分记与区分 0/缺值、「蹭词/功能词/品牌站」与 301 安全窗、Google Trends 四阶验真、5 组魔鬼代言人 Prompt 与 8 条红线脚本，锁唯一项并衔接 ship 竞品实操与 UX 验收。用于“找需求/选品”“评估点子”“筛词表”“红队泼冷水”。
---

# 选品与红队门禁（weicoz-0to1-scout · V4.5）

一句话：**先答“为什么是我（People Market Fit）”，再证伪打分、舍九取一；全部不过则输出 `0` 个推进项并回到采集，绝不从烂选项里矮子拔将军。**

## 唯一产物与状态契约

- 交付物：`0to1/opportunity-pool.md`（至多 10 个候选，1 页决策卡）。
- 同步更新唯一状态文件 `0to1/state.yaml`（契约见 `../weicoz-0to1-help/references/state-schema.md`）：
  - 锁定唯一 `active_id` 时：写入 `stage: N2_LOCKED_UNSHIPPED`、`locked_at: YYYY-MM-DD`、并重置 `launched_at: null`、`paywall_adjustments_used: 0`、`stranger_paid_orders: 0`、`visitor_conversion_rate: null`、`refund_rate: null`（防止沿用旧标的的上线日期与指标）；
  - 全部否决时：置 `active_id: null`、`locked_at: null`、`stage: N1_POOL_OPEN`。
- **30 天单标的锁死与多产品目录约束**：一旦锁定 `1` 个推进项，暂停选品 30 天，立刻转交 `weicoz-0to1-ship`；已有 `0to1/state.yaml` 的目录运行 `score_opportunity.mjs` 必须传入 `--state 0to1/state.yaml`（文件不存在时脚本退出码 `2`；仅首次空目录初始化时省略 `--state`）。`N2` 未满 30 天或满 30 天未归档、`N3` 在验期间、`N4` 已毕业目录均保持锁定——已毕业产品 #1 启动产品 #2 须在新项目目录新建独立 `0to1/state.yaml`；仅主人明确拍板时才可用 `--force-override`（输出自动留痕 `lock_overridden: true`）。

## 采集委派（不重复造采集器）

涉及外部抓取时显式委派对应 Skill（调用被拒或找不到时读取 `$HOME/.agents/skill-tiers/library/<name>/SKILL.md`）：

| 数据来源 | 委派 Skill | 降级与口径规则 |
| :--- | :--- | :--- |
| Semrush 关键词表 | `weicoz-semrush-ego-browser` | 无代理/账号时降级 `weicoz-first-keyword-free-tools` 并显式标 `proxy`，禁止凭 `proxy` 直接判通过 |
| Toolify 增长月榜 | `weicoz-toolify-month-rank-filter` | 按月独立抓取，显式核验分页与官网回链 |
| Reddit 真实抱怨 | `weicoz-ego-browser-reddit` / `last30days` | 必须读 OP + 评论区找凑合方案与价值锚点，不凭标题下结论；周期定时监控归 `weicoz-reddit-research-automation` |
| 中文平台四信号 | `last30days-cn` / `weicoz-last30days-cn-bridge` | 只取求助/替代/吐槽/交易四信号，剔除纯收藏教程伪需求 |

## 执行流水线（单次选品硬上限 ≤ 3 小时）

### Step 0：防重开检查与第 0 立项闸门（People Market Fit）

1. **防重开检查**：若项目已存在 `0to1/state.yaml`，先核对其是否处于未满 30 天的锁定态（或已上线未完成 Day 30 归档 `N5_ARCHIVED`）。未满 30 天且未止损归档时，禁止开启新一轮选品，直接提醒用户回到 `weicoz-0to1-ship`。
2. **第 0 问 `People Market Fit` 与选品前置框架**：AI 拉平产品供给、大盘应用增速躺平（22%，老客净扩 +6%）的现实下，开工前必须先过「**为什么是我能持续触达并赢得不可抄走的长期信任？**」并优先锁定 **「无网络效应 + 有迁移成本」** 护城河。完整选品框架（`Proven / Better / New`、`What's almost possible`、`接化发×结构洞×Primitive`、`/office-hours` 开工前 6 问、自传播一句话 30 分表、**API 可行性 3 问 + 四要素先验货 + AA/Arena ELO 95% CI 低价替代**、**暗影复刻 `STEP` 与服务产品化 `SOAP` 量化标准**、2025 后新域名榜单闸门、高时薪人群担责避险、`A 类爆品信息差 vs B 类品牌复利`与「脏、碎、近」50%–70% 毛利重算）见 [references/selection-frameworks-v43.md](references/selection-frameworks-v43.md)。

### Step 1：收集候选（上限 10 个）与 CSV/TSV 粗筛

阅读 [references/sources-playbooks.md](references/sources-playbooks.md)，按当前资源选 1–2 个来源采集候选（每个候选必须显式声明 `acquisition_mode`: `seo` / `social_direct` / `managed_agent`）。

若拿到 **Semrush / Ahrefs 导出的 CSV 或 TSV**（支持 UTF-8 / UTF-16LE、逗号/制表符/分号分隔与中英文表头），直接运行零依赖过滤脚本（默认按新手闭区间 `100 <= volume <= 5000`、`0 <= kd <= 14`、`cpc >= 1.0`，自动排除本地 `near me` 词，输出 JSON）：

```bash
node <本skill目录>/scripts/filter_keywords_csv.mjs \
  --in <keywords.csv> --out <0to1/keywords-filtered.json> \
  --min-volume 100 --max-volume 5000 --min-kd 0 --max-kd 14 --min-cpc 1.0 --kd-floor 1.0 --top 20
```

- Google Keyword Planner 导出表默认不含标准 `KD` 列（且常含区间字符串如 `100 - 1K`），须先走 `weicoz-first-keyword-free-tools` 做免费预筛并补查真实 `KD` 后再入表。
- 仅筛选 `seo` 类候选时使用此脚本；**非 SEO 类（`social_direct` / `managed_agent`）不得拿搜索量指标误杀**。
- 新手 SEO 最关键判据是 **“首页存在老旧简陋站点 + 同任务词簇”**，单个小词养不活产品；站型明确区分 **「蹭词站 / 功能词站 / 品牌站」**（商业品牌词仅 3–4 个月 `301` 安全窗），新词必过 **Google Trends 四阶验真**（全球 → 柱状色深 → `7d→30d→90d→1y` → `GPTs=5000` 标尺，细则见 `references/sources-playbooks.md`）。
- **证据分栏与查询口径**：需求来源留原始链接、日期与查询市场，**搜索数据 / 买家评价 / 外包雇用 / 竞品标价 / 自家陌生人实付**必须分开记录；搜索数据**区分 `0` 与缺值（`null`）且严禁加总同义词**，代理查询先验域名与数据库不泄露参数；日常线索雷达仅收线索不强制逐条实测，正式立项后再备直接竞品/免费替代/付费标杆与脱敏三样本。

### Step 2：5 组魔鬼代言人泼冷水与红线预审

完整细则与 5 组可复制反方 Prompt 见 [references/redteam-veto.md](references/redteam-veto.md)。每个候选在打分前必须逐项核验：

1. **第 0 问 + 四格填空 + A/B 分类**：写清 `pmf_why_me`（为什么是我）、具体是谁/具体场景/现行凑合代价/解决何问题，显式标明 **A 类（信息差快打）或 B 类（品牌复利）** 并认领对应代价，先定好名字与购买理由再写代码。
2. **5 组魔鬼代言人泼冷水 Prompt**：依次执行需求苏格拉底追问、技术方案零情绪 CR、偏见投资人挑刺、赛道 5 年死法对照、5 年后后悔的自己写信，直到泼不出致命硬伤。
3. **经济红线与合规核验**：避开视频 AIGC 负毛利陷阱与无重产品的伪 FDE，优先按月/按结果收费承接上游 Token 降价红利；严禁无 `LICENSE` 仓库/未授权爬虫商用；产品名与域名须先查 **USPTO 与 EUIPO 商标库**；避开 4 类 SERP 禁区。

### Step 3：运行确定性打分与舍九取一脚本

把候选整理为 JSON（三模式完整 Schema 见 `references/redteam-veto.md`），运行确定性裁决脚本（若目录已有 `0to1/state.yaml` 须一并传入 `--state`）：

```bash
node <本skill目录>/scripts/score_opportunity.mjs \
  --in <0to1/candidates.json> --state <0to1/state.yaml> --human
```

脚本强制执行以下可复核 fail-closed 逻辑（严禁手工拍脑袋改分）：
- 校验候选 `id` 非空唯一与显式 `acquisition_mode`，若传入 `--state` 且存在未满 30 天未归档的活跃标的直接输出 `LOCKED_ACTIVE_PROJECT`；
- 逐条校验 **第 0 闸门 `V0`（可选 `pmf_why_me` / `people_market_fit` 与 `product_class`，100% 兼容旧 JSON）+ 8 条一票否决红线** 与跨平台证据门槛（提及 `≥ 3` 次且来源 `≥ 2` 平台，或存在明确付费交易实证）；
- 按 `acquisition_mode` 分支校验：`seo` 严格允许 `data_source_type === "real"`、`hits_serp_no_go_zone === false` 与闭区间阈值（支持 `--min-volume/--max-volume/--max-kd/--min-cpc/--min-score` 覆写）；`managed_agent` 校验 SOP + 只读/审批 + 目标客群池 + 高替代价值；`social_direct` 校验可触达社区 + 现存人工代价锚点；
- 透明加权公式（满分 100）：`总分 = 3×付费意图 + 3×分发清晰度 + 2×个人优势 + 1×交付轻便度 + 1×长期复利`；同分按 `付费意图 → 分发清晰度 → 个人优势` 决胜，仍平局则输出 `TIE_NEEDS_HUMAN` 交人拍板；
- 仅在最高分候选项无否决且 `≥ 60` 分时标为唯一 `ACTIVE`，其余标 `WATCH` / `REJECTED`；**全部不过时输出 `active_id: null` 与 `RETURN_TO_COLLECTION`**（加 `--strict-exit` 时非 `PROCEED_TO_SHIP` 退出码 `3`）。

### Step 4：落盘决策卡与状态文件

1. 输出 `0to1/opportunity-pool.md`：包含候选对比表、被否决项原因、唯一 `ACTIVE` 项的四格填空与反方红队结论。
2. 更新 `0to1/state.yaml`（写入 `project_slug`、`stage`、`active_id`（建议加引号）、`acquisition_mode`、`locked_at`，并确保 `launched_at: null`、`graduated_at: null` 及订单/转化/退款字段重置干净）；若设置了 `WEICOZ_0TO1_REGISTRY`，将当前项目目录追加至该索引文件以便跨目录防重开。
3. 提示用户：选品门已关闭，下一步执行 `weicoz-0to1-ship`（Step 0 接续完成竞品动手实操、证据对照表、UX 规格与 `research_ux_lint.mjs --stage predev` 校验，详见 `../weicoz-0to1-ship/references/research-ux-acceptance.md`；或通过 `/weicoz-0to1-help` 核对节点）。
