---
name: weicoz-0to1-grow
version: 1.0.0
description: >
  0→1 跨过 ≥10 笔陌生人实付后的放量增长、SEO/GEO 扩张、多语种试点、留存防退订与矩阵复制门禁：先运行 growth_gate.mjs 核验 0to1/state.yaml 是否满足 N4 放量准入及集中度/流失/机翻风险，再按 20%–30% 精力上限编排上游 SEO 与营销专项 Skill。用于“产品已经拿到10单以上怎么放量”“如何做多语种和 GEO 增长”“订阅次月流失太高怎么优化”“什么时候可以开第二个产品”。未达 10 笔陌生人实付时自动拦截回 weicoz-0to1-ship。
---

# 放量增长、GEO 多语种与留存门禁（weicoz-0to1-grow）

一句话：**未达 10 笔陌生人实付严禁放量；达标后先控流失与单一渠道风险，再把 20%–30% 精力投向可复利的 SEO/GEO 与单语种原生试点。**

## 唯一产物与状态契约

- 交付物：`0to1/growth-plan.md`（N4 准入核验、风险止血优先级、30 天 SEO/GEO 与留存执行单、矩阵复制评估）。
- **只读消费**唯一状态文件 `0to1/state.yaml`（契约见 `../weicoz-0to1-help/references/state-schema.md`），不篡改 `active_id` 或 `launched_at`。

## 专项委派矩阵（本 Skill 只管阶段准入、精力配额与风险红线，绝不复制上游专项模板）

| 增长动作 | 委派 Skill | 所属 Hub |
| :--- | :--- | :--- |
| 全站技术 SEO / 抓取 / CWV 体检 | `seo-audit` / `technical-seo-checker` | `weicoz-hub-seo` |
| 单页 GEO 引用优化 / AI 搜索可见度 | `geo-content-optimizer` / `ai-seo` | `weicoz-hub-seo` |
| 竞品替代词页与内容缺口扩张 | `competitors` / `content-gap-analysis` / `site-architecture` | `weicoz-hub-seo` |
| 高权重外链差距与目录站提交 | `backlink-analyzer` / `directory-submissions` / `rank-tracker` | `weicoz-hub-seo` |
| 退订挽留（Cancel Flow）与扣款重试 | `churn-prevention` | `weicoz-hub-marketing` |
| 付费墙分层、定价锚点与转化率实验 | `paywalls` / `cro` / `ab-testing` / `copywriting` | `weicoz-hub-marketing` |
| 站外自有流量池与社区复购 | `community-marketing` / `cold-email` / `analytics` | `weicoz-hub-marketing` |

*(调用 L3 Skill 被宿主拒绝或找不到时，读取 `$HOME/.agents/skill-tiers/library/<name>/SKILL.md` 执行。)*

## 执行流程

### Step 0：运行 N4 准入与风险门禁脚本（强前置）

在启动任何放量动作前，必须先运行零依赖校验脚本：

```bash
node <本skill目录>/scripts/growth_gate.mjs \
  --dir <项目目录> \
  --top-channel-share 0.55 --top-keyword-share 0.40 \
  --monthly-churn 0.12 --weekly-maint-hours 1.5 --locales-planned 1 --human
```

脚本强制执行以下确定性判断（先校验全部指标/JSON 白名单再判准入；加 `--strict-exit` 时未达 N4 退出码 `3`）：
- **准入阻断**：若 `0to1/state.yaml` 未达 `N4` 且未曾毕业（无 `graduated_at`），立即输出 **`BLOCK_RETURN_TO_SCOUT`** 或 **`BLOCK_RETURN_TO_SHIP`** 导回对应前序 Skill；若已毕业（有合法 `graduated_at`）但当前指标回落，输出 **`STABILIZE_DEGRADED_N4`** 暂停扩张并止血（不误导去 Day 30 归档）；
- **4 项放量红灯巡检**：
  1. `CHURN_CRITICAL`（月流失率 `> 25%`）→ **暂停拉新放量**，优先止漏（触发源测试 + `churn-prevention`）；
  2. `TRAFFIC_CONCENTRATION_HIGH`（单一渠道或单关键词流量占比 `> 70%`）→ 强制启动邮件列表/社区自有池与多引擎分散；
  3. `MULTILANG_SPAM_RISK`（首批试点语种数 `> 1` 或启用整站批量机翻）→ 阻断批量机翻，强制收敛为单语种 Top 5 转化页母语级重写试点；
  4. `MATRIX_NOT_READY`（当前主力站每周运维 `>= 2` 小时，或未显式提供 `monthly_churn` / `top_channel_share` / `weekly_maint_hours` 核验项）→ `matrix_expansion_ready: false`，先工程自动化减负并补齐核验项再谈产品 #2。

### Step 1：20%–30% 精力配额执行 SEO / GEO 复利扩张

详细清单见 [references/seo-geo-multilang.md](references/seo-geo-multilang.md)：

1. **先补商业意图页**：优先围绕已成交用户的真实搜索词做 `竞品 Alternative` 对比页（委派 `competitors`）与同任务词簇矩阵（委派 `content-gap-analysis` / `site-architecture`），不写无转化泛科普。
2. **GEO 引用结构化（双引擎对等）**：用 `geo-content-optimizer` 重构核心转化页——首屏 40–120 字独立直答、可验证的一手实测数据/对比表、FAQ/HowTo Schema、同步提交 **Bing Webmaster / IndexNow**（确保 AI 搜索检索链路可见）并维护 `/llms.txt`。
3. **外链与信任背书**：用 `directory-submissions` 跑高权重目录站提交，用 `backlink-analyzer` 拆解前 3 名竞品可复刻外链源，配合 `technical-seo-checker` 保持抓取与 CWV 健康。
4. **防单点跌流防火墙**：任何单一 Google 关键词或单一渠道占比超过 `70%` 时，在每个核心结果页固定放置邮件订阅/社区入口，把搜索流量沉淀为自有触达池。

### Step 2：反机翻多语种扩张试点

- **硬红线**：严禁一次性批量机翻 50–100 页上线（易触发搜索引擎大规模低质内容降权与 `hreflang`/canonical 冲突）。
- **单语种试点 SOP**：按搜索量与低 KD 缺口挑 **1 个**目标语种（常见优先西语/日语/德语/法语/葡语）→ 仅重写转化最高的 **Top 5 页面**（母语级术语、本地货币与合规页对齐）→ 配置双向自指 `hreflang` 与独立 `canonical` → 观察 30 天收录与实付转化达标后，再扩第 2 个语种。

### Step 3：留存、防退订与 LTV 扩张

详细框架见 [references/retention-ltv.md](references/retention-ltv.md)：

1. **触发源复检**：区分“外部周期触发（真订阅）”与“单次完成即走（买断/赛季包/点数包）”，切忌把单次需求硬塞月订阅制造 60%–80% 次月退订。
2. **Cancel Flow 与扣款挽回**：委派 `churn-prevention` 上线“**首推暂停 1 个月（不立刻打折）+ 开放式退订原因文本框**”与 `0 / 3 / 7` 天失败扣款自动提醒（Dunning）。
3. **付费墙与定价阶梯实验**：跨过稳定流量与 ≥10 单后，才委派 `paywalls` / `cro` / `ab-testing` 做年付锚点、团队档或按量增购实验，并每次同步用 `../weicoz-0to1-ship/scripts/unit_economics.mjs` 复核 P95 毛利安全线。

### Step 4：矩阵复制判定（何时启动产品 #2）

仅当主力产品同时满足以下条件（且 `growth_gate.mjs` 输出 `matrix_expansion_ready: true`）时，才允许复制通用底座（收款/登录/SSR/统计模板），**并在新的独立项目目录**新建 `0to1/state.yaml` 后调用 `weicoz-0to1-scout` 开第 2 个标的（严禁在产品 #1 目录原地覆盖状态）：
- 主力产品每周日常运维 `< 2` 小时（无高频人工救火）；
- `monthly_churn`、`top_channel_share`、`weekly_maint_hours` 三项均已显式核验且全部脱离红灯区间；
- 明确采用与当前产品共用同一批目标人群或同一套技术底座的相邻切口，避免每次从零重来。
