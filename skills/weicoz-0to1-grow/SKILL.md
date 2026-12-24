---
name: weicoz-0to1-grow
version: 1.4.0
description: >
  0→1 跨过 ≥10 笔陌生人实付后的放量增长、A7s.ai 数据→代码闭环、2026 GEO 9 步清单与品牌复利门禁（V4.5）：先跑 growth_gate.mjs 核验 N4 准入与红灯，执行 SSR 原始 HTML+5 大 AI Bot+答案前置 GEO、跨项目外链资产台账、PH 防扣票、14 天双档验收与 Affiliate 三级分成；复制底座开新项目时强制在新目录独立补齐调研/竞品实操/UX 验收。用于“拿到10单以上怎么放量”“做 GEO/SEO 增长”“何时复制底座开第二个产品”。未达 10 实付拦截回 ship。
---

# 放量增长、数据闭环与品牌复利门禁（weicoz-0to1-grow · V4.5）

一句话：**未达 10 笔陌生人实付严禁放量；达标后先止漏并控单点风险，再靠 `A7s.ai` 数据→代码闭环、慢工提留存、信任容器与自增强飞轮做长期复利。**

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

### Step 1：20%–30% 精力配额执行 `A7s.ai` 数据闭环与双引擎 SEO/GEO

详细清单见 [references/seo-geo-multilang.md](references/seo-geo-multilang.md)，目标是压低付费投放（广告 `< 1%`）、构建 **自然搜索 + 直接访问 `> 85%`** 双引擎：

1. **`A7s.ai` 远程 MCP 数据→代码闭环**：通过 `https://a7s.ai/mcp`（41 工具）或 `Ask AI` 19 模块一键导出喂给编码 Agent，每周自动巡检并直改 4 类信号——**低垂果实词**（排名第 4–20 冲前 3）、**关键词内耗**（同词多页合并）、**AI 摘要截胡**（转交互/一手对比承接）、**404/5xx 与谷歌点击对照**（修坏链止掉流）。
2. **2026 GEO 9 步清单与商业意图页**：优先做 `竞品 Alternative` 对比页与窄领域原创数据页；严格执行 **SSR/SSG 原始 HTML（禁 CSR 空壳）+ `robots.txt` 放行 5 大 AI 搜索 Bot + 首段 40–120 字答案前置（吃 `44.2%` 引用）+ Reddit (`46.4%`) / YouTube (`31.8%`) = `78.2%` 社交背书 + Source of Sources / Qwoted 替代 HARO + 每周一手工 10 Prompt 抽检**（Reddit 严守 2026 CQS 规则，**严禁刷猫狗图攒 karma**）。
3. **跨项目外链资产台账与 Multi-Platform Launch 叠加**：上线首日即发外链（月流 `≥ 1000`、即时收录标黄建台账、日发 `5` 条）并叠发 `5–10` 站；Product Hunt 严守 **2025-09 已废除 Notify Page、防扣票控 `≤ 100 票/h`、Maker Comment 决定高转化**；单一渠道/主词占比 `> 70%` 时强制沉淀邮件列表与社区自有池。

### Step 2：反机翻多语种扩张试点

- **硬红线**：严禁一次性批量机翻 50–100 页上线（易触发搜索引擎大规模低质内容降权与 `hreflang`/canonical 冲突）。
- **单语种试点 SOP**：按搜索量与低 KD 缺口挑 **1 个**目标语种（常见优先西语/日语/德语/法语/葡语）→ 仅重写转化最高的 **Top 5 页面**（母语级术语、本地货币与合规页对齐）→ 配置双向自指 `hreflang` 与独立 `canonical` → 观察 30 天收录与实付转化达标后，再扩第 2 个语种。

### Step 3：慢工提留存、B 类品牌复利与 LTV 扩张

详细框架（含 10→100 单 5 步严格顺序、信任容器清单、**14 天双档验收**与 **Affiliate 三级分成框架**）见 [references/retention-ltv.md](references/retention-ltv.md)：

1. **触发源与 Cancel Flow 止漏**：区分周期订阅 vs 一次性/点数包；委派 `churn-prevention` 上线「首推暂停 1 个月 + 开放退订原因框」与 `0/3/7` 天 Dunning；改价前必重跑 `../weicoz-0to1-ship/scripts/unit_economics.mjs` 复核 P95 毛利。
2. **慢工打磨关键路径与底层一致性**：进入 N4 后切向「更慢地更好」，慢改关键路径拉升人均访问页数与直访留存；针对核心退订痛点（如生图多轮改图崩坏/文字错乱/抠图割裂）升级底层一致性能力直接修补退订漏斗。
3. **B 类品牌复利与信任容器**：对抗大盘 22% 躺平与老客 +6% 低净扩——持续沉淀**长期私域/邮件列表**、**外围小工具开源降共创门槛**、**YouMind 式 AI 持续更新 GitHub `Awesome-xxx` 资源仓导流**，以及用高密度实操内容养成**高纯度筛选容器**。

### Step 4：自增强飞轮校验与矩阵复制判定（何时启动产品 #2）

扩张或开产品 #2 前先过**自增强飞轮判据**（「**今天做一遍是否让明天再做一遍更容易？**」——远离每天归零消耗创意库存的套壳内容营销，聚焦越用越强的产品/模板/案例飞轮）。仅当主力产品同时满足以下条件（且 `growth_gate.mjs` 输出 `matrix_expansion_ready: true`）时，才允许复制通用底座，**并在新的独立项目目录**新建 `0to1/state.yaml` 后调用 `weicoz-0to1-scout` 开第 2 个标的（严禁在产品 #1 目录原地覆盖状态）：
- 主力产品每周日常运维 `< 2` 小时（无高频人工救火）；
- `monthly_churn`、`top_channel_share`、`weekly_maint_hours` 三项均已显式核验且全部脱离红灯区间；
- 明确采用与当前产品共用同一批目标人群或同一套技术底座的相邻切口，避免每次从零重来；
- **复制底座防遗失调研红线**：基于旧底座复制的新项目，开工前必须在**新独立目录**按 `../weicoz-0to1-ship/references/research-ux-acceptance.md` 独立完成需求调研、竞品动手实操、UX 取舍与 `research_ux_lint.mjs --stage predev` 校验，**严禁拿旧项目的竞品结论、样本或临时账号/付款授权继承给新项目**。
