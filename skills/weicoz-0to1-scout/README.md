# weicoz-0to1-scout

0→1 阶段选品、关键词词簇粗筛、红队一票否决与舍九取一门禁 Skill（V4.4）。

## 设计目标

- 在写代码前先过第 0 闸门 `People Market Fit`（为什么是我），并显式区分 A 类爆品信息差与 B 类品牌复利；
- 用确定性脚本取代拍脑袋打分，避免沉没成本偏见和确认偏误，且新增可选字段（`pmf_why_me`、`people_market_fit`、`product_class`）100% 向后兼容旧 Schema；
- 区分 `seo`、`social_direct`、`managed_agent` 三类获客模式，不拿搜索量误杀服务或托管型 Agent 机会；
- 承接 Semrush/Ahrefs CSV/TSV 导出表（UTF-8/UTF-16LE，中英文表头）到候选机会池的标准化转换，严格控制单次选品不超过 3 小时，并通过 `--state` 硬守护 30 天单标的锁定。

## 文件结构

- `SKILL.md`：工作流、采集委派矩阵与硬门禁规则。
- `scripts/filter_keywords_csv.mjs`：零依赖 CSV/TSV 关键词多表头识别与新手闭区间过滤脚本（支持中英文表头、逗号/制表符/分号与 UTF-16LE，自动过滤 `near me`，按 KDRoi 排序输出 JSON）。
- `scripts/score_opportunity.mjs`：确定性第 0 问校验 + 8 红线阻断、跨平台证据门禁、30 天锁定检查、同分决胜与透明加权排序脚本（支持 0-ACTIVE 返回重采与 `--strict-exit`）。
- `scripts/scout.test.mjs`：两套脚本的 `node --test` 单元测试（含 V4.3 向后兼容与 `V0` 闸门、全 8 条红线、三模式正反例、锁定态与 CLI 冒烟）。
- `references/selection-frameworks-v43.md`：V4.4 实战选品框架（People Market Fit、Proven/Better/New、What's almost possible、接化发×结构洞×Primitive、/office-hours 6 问、自传播一句话 30 分表、2025 后新域名榜单闸门、高时薪人群担责避险、A/B 分类与「脏、碎、近」50%–70% 毛利红线）。
- `references/sources-playbooks.md`：需求分层、Google 裸搜 2 指标、新手词簇标准、4 类 SERP 禁区、国家含金量红线、人工收费降维检验与多源信号口径。
- `references/redteam-veto.md`：第 0 问与四格填空、5 组魔鬼代言人泼冷水 Prompt、红线枚举、评分锚点与三模式候选 JSON Schema。

## 运行测试

```bash
node --test scripts/scout.test.mjs
```
