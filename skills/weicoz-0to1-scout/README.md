# weicoz-0to1-scout

0→1 阶段选品、关键词词簇粗筛、红队一票否决与舍九取一门禁 Skill。

## 设计目标

- 用确定性脚本取代拍脑袋打分，避免沉没成本偏见和确认偏误；
- 区分 `seo`、`social_direct`、`managed_agent` 三类获客模式，不拿搜索量误杀服务或托管型 Agent 机会；
- 承接 Semrush/Ahrefs CSV/TSV 导出表（UTF-8/UTF-16LE，中英文表头）到候选机会池的标准化转换，严格控制单次选品不超过 3 小时，并通过 `--state` 硬守护 30 天单标的锁定。

## 文件结构

- `SKILL.md`：工作流、采集委派矩阵与硬门禁规则。
- `scripts/filter_keywords_csv.mjs`：零依赖 CSV/TSV 关键词多表头识别与新手闭区间过滤脚本（支持中英文表头、逗号/制表符/分号与 UTF-16LE，自动过滤 `near me`，按 KDRoi 排序输出 JSON）。
- `scripts/score_opportunity.mjs`：确定性 8 红线阻断、跨平台证据门禁、30 天锁定检查、同分决胜与透明加权排序脚本（支持 0-ACTIVE 返回重采与 `--strict-exit`）。
- `scripts/scout.test.mjs`：两套脚本的 `node --test` 单元测试（含全 8 条红线、三模式正反例、锁定态与 CLI 冒烟）。
- `references/sources-playbooks.md`：需求分层、新手词簇标准、4 类 SERP 禁区与多源信号口径。
- `references/redteam-veto.md`：四格填空、3 组反方追问、8 条否决枚举、评分锚点与三模式候选 JSON Schema。

## 运行测试

```bash
node --test scripts/scout.test.mjs
```
