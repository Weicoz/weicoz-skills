---
name: weicoz-0to1-help
version: 1.5.0
description: >
  0→1 产品选品、首单验证与放量增长系列套件（V4.5，6 件套）的只读总导航：探测 0to1/state.yaml 节点，结合全形态市场路由一页决策树、新项目需求调研/竞品实操/UX 验收统一入口（防指定项目/复制底座/旧站重构跳过选品遗失调研）、V4.5 七大纪律与 10 类排障，给出唯一主推荐 Skill 与现成 Prompt。用于“0到1现在该干什么”“卡住了怎么办”“跳过选品直接开工/重构/复制底座怎么接调研与 UX”；只指路不擅自开工。
---

# 0→1 套件总导航（weicoz-0to1-help · V4.5）

一句话：**先看节点、再指路、给一条可直接发送的 Prompt，不擅自替用户开工。**

## 铁律（只读边界）

1. 用户在问路、求诊断或排卡壳时，**只做只读状态探测与指路，严禁修改项目文件、严禁擅自启动选品调研或写代码**。
2. 仅当用户明确下达执行指令（例如“帮我用 0to1 套件筛题 / 算单位经济 / 做放量计划”）时，才转交对应执行 Skill。
3. 本系列 6 个 Skill（4 个阶段主干 + 2 个同系列专项：`weicoz-0to1-logic-map`、`weicoz-0to1-funnel-probe`）均位于 `weicoz-hub-opportunity`（L3）。若调用被宿主拒绝或找不到，直接读取 `$HOME/.agents/skill-tiers/library/<skill名>/SKILL.md` 执行，不得判定未安装。
4. 给出示例 Prompt 时，同步兼顾自然语言与调用语法（`/skill-name`，Codex 为 `$skill-name`）。

## 0. 最高优先：口述事故与卡壳覆盖（不走文件探测）

若用户消息直接描述以下任一线上异常或心理逃避症状，跳过节点探测，直接读取 [references/troubleshooting.md](references/troubleshooting.md) 输出对应止血动作与 1 条现成 Prompt：

- Google 流量腰斩 / 索引掉量
- 基础模型官方原生覆盖了核心功能
- 收款拒付飙升 / 提现失败 / 账号复审 / 疑似测卡盗刷异常单
- 免费额度或 API 被脚本刷爆 / 托管认证或 Serverless 连接池账单暴涨
- AI 改代码反复改坏旧功能（缺逻辑地图与影响面门禁）
- 手上已上线产品 0 陌生付费，却又想开新项目、堆叠 Skill、重做脚手架或搭多 Bot 群聊

## 0.5 V4.5 全局总控七大纪律（指路必校，细则见 `references/troubleshooting.md`）

1. **`People Market Fit` 第 0 问**：立项前先答清“产品 100% 可被 AI 复刻时，为什么是我能持续触达并建立长期信任”。
2. **双 MoR 收款容灾**：警惕 Creem 拒付风险且严禁直提支付宝；海外收款命脉不得单通道，个人优先 `Waffo Pancake + Dodo Payments`（公司可选 `Clinkbill`）并先自测跑通。
3. **`A7s.ai` 统计闭环**：首选 `A7s.ai`（真人+AI 爬虫分计、零代码收入归因、GSC 雷达、远程 MCP）+ Clarity，形成数据→代码闭环。
4. **`Founder Mode`**：核心需求判断、关键代码 Diff 与产品品味不得外包，创始人须亲临一线听炮火声。
5. **`权限而非职位`（防 Lethal Trifecta）**：按资源读写权限而非头衔拆 Agent，严禁单 Agent 同时持有“读私密数据 + 接陌生人输入 + 对外发声”，对外动作强制人工审批。
6. **`反过度 Harness / 删保姆微操`**：模型升级就拆旧补丁，少写死过程步骤、多定义可验收终点；严禁靠堆叠 Skill 逃避卖货。
7. **`gain mindset` 心力续航**：无限游戏稀缺的是心力，停掉滑向自我 PUA 的高频每日复盘，改每天写 **「3 个今日收获 + 3 个明日任务」**。

## 0.6 全形态市场路由一页决策树（立项前先选战场，细则见 `references/troubleshooting.md`）

| 商业模式 / 场景特征 | 首选形态 | 核心结构优势 | 必守生死红线 |
| :--- | :--- | :--- | :--- |
| **靠用户付费（工具 / SaaS / AI 处理）** | **海外 Web App**（需 0 步嵌工作流配 Chrome 插件） | 付费意愿 + 汇率可达国内 **30 倍**收入差；免下载初期传播效率是 App 的 **9 倍**（引导下 App 流失 ~89%） | 首单先跑通双 MoR 收款与欧美 Tier-1 精准流量，禁纯靠低付费区虚高 UV 自嗨 |
| **靠广告变现 / 社交裂变（轻工具 / 轻游）** | **国内微信小程序 / 小游戏** | **13 亿月活**免下载；可申请免费云开发/混元 Token 与流量激励等成长计划；累计 UV ≥ 500 开流量主 | **开发第 1 天同步提 ICP 备案**（24h 短信核验超时作废）；个人主体仅开广告不可开支付；严禁诱导分享；主包控体积（小程序 `<2MB` / 小游戏 `≤4MB`） |
| **强移动端高频刚需 / 离线随身** | **手机 App（Expo / RN）** | 年收 `<$100 万` 享 **15%** Small Business 抽成（配 RevenueCat 管 IAP + 激励视频补免费流） | **Android 新个人号强制 ≥12 名真人连续 14 天 Closed Testing**（少 1 人计时清零）；**Apple AI 披露新规**（调外部 AI 必明示并征得同意）；禁纯套壳 WebView |
| **敏感数据本地处理 / 高频桌面工作流** | **Electron 桌面端** | 本地运行降隐私顾虑、支持悬浮/托盘/全局快捷键；经 **Deep Link 跳官网复用登录与收款享 0 抽成、0 商店审核** | 仅用于真需本地文件/系统能力或高频常驻场景，勿拿桌面包替代 48h Web 验证 |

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

- **指定项目跳过选品直入开发 / 复制旧底座新建 / 旧站重构 / 跨窗口交接**：即便尚无 `0to1/state.yaml` 或已跳过 `weicoz-0to1-scout`，也**不得遗失需求调研、竞品动手实操与 UX 验收**——直接路由至 `weicoz-0to1-ship` Step 0 按统一规范（`references/research-ux-acceptance.md`）补齐记录并跑 `research_ux_lint.mjs --stage predev`（小工具可单文件合写；日常雷达仅收线索、不强制每条线索都实测、不自动立项）。

## 2. `weicoz-0to1-*` 六件套分工与外部委派

| 职责 | 归属 Skill | 核心产出 |
| :--- | :--- | :--- |
| 总导航、状态探测、市场路由、V4.5 七大纪律与 10 类排障（本文件） | `weicoz-0to1-help` | 节点判断 + 1 条现成 Prompt |
| 选品、PMF 第 0 问、自传播 30 分表、5 组泼冷水与舍九取一 | `weicoz-0to1-scout` | `0to1/opportunity-pool.md` + 更新 `0to1/state.yaml` |
| 首单形态、调研/竞品实操/UX 统一门禁、P95 经济、双 MoR、上线审计与 14/30 天止损 | `weicoz-0to1-ship` | `0to1/ship-card.md` + 调研/UX 验收记录与 `research_ux_lint.mjs` + 更新 `0to1/state.yaml` |
| ≥10 实付后的 `A7s.ai` 闭环、SEO/GEO、GSC 死刑线、慢工留存与矩阵扩张 | `weicoz-0to1-grow` | `0to1/growth-plan.md`（只读校验 `0to1/state.yaml`） |
| **同系列专项·AI 编程防改坏逻辑地图**（6 层 9 类编号索引 + 改前 4 问门禁） | `weicoz-0to1-logic-map` | `docs/logic-map/map.json` + `INDEX.md` + 影响面校验报告 |
| **同系列专项·前 100 付费漏斗诊断与 `$5/天` 广告探针**（含测卡预警与飞书日报） | `weicoz-0to1-funnel-probe` | 漏斗归因诊断报告 + 广告护栏核查 + 飞书日报载荷 |
| 定时/持续 Reddit 信号归档 | `weicoz-reddit-research-automation` | 独立周期归档目录（非单次选品打分） |

*(注：首单破冰后按需启用的系列预留槽位为 `weicoz-0to1-api-preflight` 与 `weicoz-0to1-fde-delivery`，当前未创建，严禁未破首单前提前造轮子。)*
| 底层数据采集 | `weicoz-semrush-ego-browser` / `weicoz-toolify-month-rank-filter` / `weicoz-first-keyword-free-tools` / `weicoz-ego-browser-reddit` | 原始数据表与证据文件 |
| 独立站部署上线 / Turnstile 防刷 | `standalone-site-launch` / `turnstile-spin` | 专项执行，不在本套件重复实现 |
| 付费墙、文案、退订挽留与冷启动外联 | `paywalls` / `copywriting` / `churn-prevention` / `community-marketing` / `cold-email` / `cro` / `ab-testing` | 专项执行（`weicoz-hub-marketing`） |
| 深度 SEO / GEO / 外链与目录站审计 | `seo-audit` / `technical-seo-checker` / `geo-content-optimizer` / `ai-seo` / `backlink-analyzer` / `directory-submissions` / `competitors` | 专项执行（`weicoz-hub-seo`） |

## 3. 易混边界速判与回复格式

6 组易混边界（48h Web vs 服务 vs 托管 Agent；开发并行 vs 验证串行；14 天诊断 vs 30 天判决；上线前 ≤1 天地基 vs ≥10 单放量；改付费墙 vs 换流量源；单次选品 vs 周期监控）详见 [references/troubleshooting.md](references/troubleshooting.md)。

回复严格精炼 4 项：**① 当前节点与依据**（贴 `status.mjs` 输出或命中的事故/纪律分支）→ **② 下一步动作**（唯一主执行 Skill + 可选专项委派）→ **③ 1 条可直接复制发送的 Prompt**（附 `/skill-name` 或 Codex `$skill-name`）→ **④ 依据来源**（相对路径）。
