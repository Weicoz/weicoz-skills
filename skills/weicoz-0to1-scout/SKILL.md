---
name: weicoz-0to1-scout
version: 1.0.0
description: >
  0→1 产品选品、关键词词簇筛选与红队一票否决门禁：通过四格填空、多源痛点与词簇过滤、3 组反方红队追问、8 条硬红线和透明加权脚本，把至多 10 个候选压缩为 1 个唯一推进项（或全否决重采）。用于“帮我找需求/做选品”“评估这个创业点子值不值得做”“筛 Semrush CSV 词簇”“给候选方向泼冷水排序”。
---

# 选品与红队门禁（weicoz-0to1-scout）

一句话：**先证伪、再打分、舍九取一；全部不过则输出 `0` 个推进项并回到采集，绝不从烂选项里矮子拔将军。**

## 唯一产物与状态契约

- 交付物：`0to1/opportunity-pool.md`（至多 10 个候选，1 页决策卡）。
- 同步更新唯一状态文件 `0to1/state.yaml`（契约见 `weicoz-0to1-help/references/state-schema.md`）：锁定唯一 `active_id` 时置 `stage: N2_LOCKED_UNSHIPPED`；全部否决时置 `active_id: null`、`stage: N1_POOL_OPEN`。
- 一旦锁定 `1` 个推进项，**暂停选品 30 天**，立刻转交 `weicoz-0to1-ship` 验证首单。

## 采集委派（不重复造采集器）

涉及外部抓取时显式委派对应 Skill（调用被拒或找不到时读取 `$HOME/.agents/skill-tiers/library/<name>/SKILL.md`）：

| 数据来源 | 委派 Skill | 降级与口径规则 |
| :--- | :--- | :--- |
| Semrush 关键词表 | `weicoz-semrush-ego-browser` | 无代理/账号时降级 `weicoz-first-keyword-free-tools` 并显式标 `proxy`，禁止凭 `proxy` 直接判通过 |
| Toolify 增长月榜 | `weicoz-toolify-month-rank-filter` | 按月独立抓取，显式核验分页与官网回链 |
| Reddit 真实抱怨 | `weicoz-ego-browser-reddit` / `last30days` | 必须读 OP + 评论区找凑合方案与价值锚点，不凭标题下结论；周期定时监控归 `weicoz-reddit-research-automation` |
| 中文平台四信号 | `last30days-cn` / `weicoz-last30days-cn-bridge` | 只取求助/替代/吐槽/交易四信号，剔除纯收藏教程伪需求 |

## 执行流水线（单次选品硬上限 ≤ 3 小时）

### Step 1：收集候选（上限 10 个）与 CSV 粗筛

阅读 [references/sources-playbooks.md](references/sources-playbooks.md)，按当前资源选 1–2 个来源采集候选（每个候选必须明确 `acquisition_mode`: `seo` / `social_direct` / `managed_agent`）。

若拿到 Semrush / Ahrefs / Keyword Planner 导出 CSV，直接运行零依赖过滤脚本（默认按新手闭区间 `100 <= volume <= 5000`、`0 <= kd <= 14`、`cpc >= 1.0`）：

```bash
node <本skill目录>/scripts/filter_keywords_csv.mjs \
  --in <keywords.csv> --out <0to1/keywords-filtered.json> \
  --min-volume 100 --max-volume 5000 --min-kd 0 --max-kd 14 --min-cpc 1.0 --top 20
```

- 仅筛选 `seo` 类候选时使用此脚本；**非 SEO 类（`social_direct` / `managed_agent`）不得拿搜索量指标误杀**。
- 新手 SEO 最关键判据是 **“首页存在老旧简陋站点 + 同任务词簇”**，单个小词养不活产品。

### Step 2：红队泼冷水与 8 条硬红线预审

完整细则与 3 组反方追问模板见 [references/redteam-veto.md](references/redteam-veto.md)。每个候选在打分前必须逐项核验：

1. **四格填空**：具体是谁（说得出人/岗位而非泛标签）、具体场景、目前如何凑合与付出什么代价、解决什么具体问题。
2. **反方红队 3 问**：以挑剔投资人找 3 个拒绝理由、对照赛道 5 年常见死法对号入座、设想失败后最隐蔽的自欺点。
3. **合规与商标零成本核验**：严禁无 `LICENSE` 仓库/未授权爬虫数据商用（无许可证默认保留所有权利）；上线前把候选产品名与域名去 **USPTO 与欧盟商标库** 查重；避开 4 类 SERP 禁区（搜索页直出视频、AI 摘要直答、官方内置工具、强品牌 Sitelinks）。

### Step 3：运行确定性打分与舍九取一脚本

把候选整理为 JSON（格式见 `references/redteam-veto.md`），运行确定性裁决脚本：

```bash
node <本skill目录>/scripts/score_opportunity.mjs --in <0to1/candidates.json> --human
```

脚本强制执行以下可复核逻辑（严禁手工拍脑袋改分）：
- 逐条校验 **8 条一票否决红线** 与跨平台证据门槛（提及 `≥ 3` 次且来源 `≥ 2` 平台，或存在明确付费交易实证）；
- 按 `acquisition_mode` 分支校验（仅 `seo` 模式跑词簇闭区间与 SERP 禁区硬检；`managed_agent` / `social_direct` 改验具体触达人群池与重复 SOP/人工替代成本）；
- 透明加权公式（满分 100）：`总分 = 3×付费意图 + 3×分发清晰度 + 2×个人优势 + 1×交付轻便度 + 1×长期复利`；
- 仅在最高分候选项无否决且 `≥ 60` 分时标为唯一 `ACTIVE`，其余标 `WATCH` / `REJECTED`；**全部不过时输出 `active_id: null` 与 `RETURN_TO_COLLECTION`**。

### Step 4：落盘决策卡与状态文件

1. 输出 `0to1/opportunity-pool.md`：包含候选对比表、被否决项原因、唯一 `ACTIVE` 项的四格填空与反方红队结论。
2. 更新 `0to1/state.yaml`（设置 `project_slug`、`stage`、`active_id`、`acquisition_mode`）。
3. 提示用户：选品门已关闭，下一步执行 `weicoz-0to1-ship`（或通过 `/weicoz-0to1-help` 核对节点）。
