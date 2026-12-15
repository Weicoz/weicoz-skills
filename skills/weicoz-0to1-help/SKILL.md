---
name: weicoz-0to1-help
version: 1.1.0
description: >
  0→1 产品选品、首单验证与放量增长套件的只读总导航：先通过脚本探测当前目录 0to1/state.yaml 节点，再给出唯一主推荐 Skill、1 条可直接复制发送的提示词与排障依据。用于用户问“0到1现在该干什么”“选品/首单/增长卡住了怎么办”“该用哪个 0to1 skill”“这套 0to1 流程怎么走”时；只指路不擅自开工。
---

# 0→1 套件总导航（weicoz-0to1-help）

一句话：**先看节点、再指路、给一条可直接发送的 Prompt，不擅自替用户开工。**

## 铁律（只读边界）

1. 用户在问路、求诊断或排卡壳时，**只做只读状态探测与指路，严禁修改项目文件、严禁擅自启动选品调研或写代码**。
2. 仅当用户明确下达执行指令（例如“帮我用 0to1 套件筛题 / 算单位经济 / 做放量计划”）时，才转交对应执行 Skill。
3. 本套件 4 个 Skill 位于 `weicoz-hub-opportunity`（L3）。若调用被宿主拒绝或找不到，直接读取 `$HOME/.agents/skill-tiers/library/<skill名>/SKILL.md` 执行，不得判定未安装。
4. 给出示例 Prompt 时，同步兼顾自然语言与调用语法（`/skill-name`，Codex 为 `$skill-name`）。

## 0. 最高优先：口述事故与卡壳覆盖（不走文件探测）

若用户消息直接描述以下任一线上异常或心理逃避症状，跳过节点探测，直接读取 [references/troubleshooting.md](references/troubleshooting.md) 输出对应止血动作与 1 条现成 Prompt：

- Google 流量腰斩 / 索引掉量
- 基础模型官方原生覆盖了核心功能
- 收款拒付飙升 / 提现失败 / 账号复审
- 免费额度或 API 被脚本刷爆
- 手上已上线产品 0 陌生付费，却又想开新项目、写新 Skill 或重做脚手架

## 1. 探测当前阶段节点（只读）

在目标项目目录运行零依赖探测脚本（不修改任何文件）：

```bash
node <本skill目录>/scripts/status.mjs --dir <项目目录>
```

脚本仅读取单一状态契约文件 `0to1/state.yaml`（契约细则见 [references/state-schema.md](references/state-schema.md)）；若当前目录误存 `.0to1/state.json` 会显式报警；若设置了环境变量 `WEICOZ_0TO1_REGISTRY`，会在无状态文件时列出全局活跃项目以防误开新坑。

| 脚本输出节点 | 含义 | 唯一主推荐 Skill |
| :--- | :--- | :--- |
| `N0_NO_IDEA` | 尚无 `0to1/state.yaml` 与机会池 | `weicoz-0to1-scout`（建机会池并筛题） |
| `N1_POOL_OPEN` | 已有候选池、全否决或上一标的已 `N5_ARCHIVED` 止损 | `weicoz-0to1-scout`（跑红队否决与舍九取一） |
| `N2_LOCKED_UNSHIPPED` | 已锁定唯一推进项（30 天锁定期内），尚未上线 | `weicoz-0to1-ship`（定形态、算 P95 经济、过上线清单） |
| `N3_LIVE_14D_DIAG` | 已上线，处于 14 天诊断期或 30 天判决窗口（未达放量线） | `weicoz-0to1-ship`（14 天 2 轮诊断、查 Clarity、冷启动或 Day 30 归档止损） |
| `N4_GROWTH_SCALE` | 已实证达标（陌生人实付 `≥ 10`、转化率 `≥ 1%`、退款率 `≤ 10%`） | `weicoz-0to1-grow`（20%–30% SEO/GEO、多语种试点、留存防退订与矩阵扩张） |

若没有具体目录或意图仍模糊，只问 1 道 5 选 1 问路题：
1. 还没方向，想低成本找 1 个靠谱切口
2. 已有候选点子，想泼冷水排雷并只留 1 个
3. 方向已定，想确定做 Web / 服务 / 托管 Agent 并算定价与首单路径
4. 产品已上线，但没访客 / 没付费 / 退订高，想诊断止损
5. 已稳定拿到 `≥ 10` 笔陌生人付费（或线上遇跌流/模型覆盖/拒付/被刷爆），想放量或 72h 止血

## 2. 四件套分工与外部委派

| 职责 | 归属 Skill | 核心产出 |
| :--- | :--- | :--- |
| 总导航、状态探测与排障（本文件） | `weicoz-0to1-help` | 节点判断 + 1 条现成 Prompt |
| 选品、词簇过滤、红队一票否决与舍九取一 | `weicoz-0to1-scout` | `0to1/opportunity-pool.md` + 更新 `0to1/state.yaml` |
| 首单形态裁决、P95 单位经济、上线前 ≤1 天技术地基与 14/30 天止损 | `weicoz-0to1-ship` | `0to1/ship-card.md` + 更新 `0to1/state.yaml` |
| ≥10 实付后的 SEO/GEO 放量、多语种试点、留存与矩阵扩张 | `weicoz-0to1-grow` | `0to1/growth-plan.md`（只读校验 `0to1/state.yaml`） |
| 定时/持续 Reddit 信号归档 | `weicoz-reddit-research-automation` | 独立周期归档目录（非单次选品打分） |
| 底层数据采集 | `weicoz-semrush-ego-browser` / `weicoz-toolify-month-rank-filter` / `weicoz-first-keyword-free-tools` / `weicoz-ego-browser-reddit` | 原始数据表与证据文件 |
| 独立站部署上线 / Turnstile 防刷 | `standalone-site-launch` / `turnstile-spin` | 专项执行，不在本套件重复实现 |
| 付费墙、文案、退订挽留与冷启动外联 | `paywalls` / `copywriting` / `churn-prevention` / `community-marketing` / `cold-email` / `cro` / `ab-testing` | 专项执行（`weicoz-hub-marketing`） |
| 深度 SEO / GEO / 外链与目录站审计 | `seo-audit` / `technical-seo-checker` / `geo-content-optimizer` / `ai-seo` / `backlink-analyzer` / `directory-submissions` / `competitors` | 专项执行（`weicoz-hub-seo`） |

## 3. 6 组易混边界速判

详细说明见 [references/troubleshooting.md](references/troubleshooting.md)：

- **48h Web vs 人工服务 vs 5 天托管 Agent**：周末内能否标准化交付确定结果？能做 Web；需来回沟通先卖服务；已有重复 SOP 且做错有损失做 5 天轻托管 Agent（首版只读/人工审批）。
- **开发并行 vs 验证串行**：0 用户素材库允许多个；同一时间只允许 **1 个** 项目处于上线验证期，其余仅挂着观察。
- **14 天诊断 vs 30 天判决**：付费墙与锚点最多调 **2 轮且必须在 14 天内用完**；后 16 天只验证明确假设，Day 30 硬结算（提前同时满足三项指标可立即毕业进 `N4`）。
- **上线前 ≤1 天技术地基 vs ≥10 单再放量 SEO/GEO**：公开页 SSR、`robots.txt` 放行搜索 Bot（含 `Bingbot`）与首两周每日查 GSC 归 `ship` 上线前完成；大规模外链、多语种与内容工程必须等到 ≥10 笔陌生人实付后交 `weicoz-0to1-grow`。
- **改付费墙 vs 换流量源**：14 天内 0 主动询价先核查流量是否全为羊毛党；若精准仍 0 询价则是需求不痛，非付费墙问题。
- **单次选品 vs 定时监控**：单次打分与舍九取一用 `weicoz-0to1-scout`；周期性 Reddit 归档用 `weicoz-reddit-research-automation`。

## 4. 回复格式（严格精炼）

1. **当前节点与依据**：贴出 `status.mjs` 探测结果（或说明命中了哪条口述事故分支）。
2. **下一步动作**：给出 **1 个** 主执行 Skill 及原因（处于排障或放量细分场景时，可附对应专项委派 Skill）。
3. **可直接复制发送的 Prompt**：用 1 个代码块给出清晰提示词（附 `/skill-name` 或 Codex `$skill-name`）。
4. **依据来源**：附对应 `SKILL.md` 或 `references/` 相对路径。
