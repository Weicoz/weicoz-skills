# weicoz-0to1-grow

0→1 套件第 4 阶段（`N4_GROWTH_SCALE` · V4.5）：在产品跨过 `≥ 10` 笔陌生人实付、`≥ 1%` 访客转化率与 `≤ 10%` 退款率之后，负责 `A7s.ai` 数据→代码增长闭环、2026 GEO 9 步清单、跨项目外链资产台账、PH 实操纠偏、14 天双档验收、Affiliate 三级分成、反机翻多语种试点、慢工留存、B 类品牌复利与矩阵复制准入裁决。

## 设计原则

- **硬门槛防偷跑**：`scripts/growth_gate.mjs` 强读 `0to1/state.yaml`，未达 `N4` 阈值直接阻断并导回 `weicoz-0to1-ship`；
- **零重复造轮子**：所有深度 SEO/GEO/外链/退订/A/B 测试动作全部显式委派 `weicoz-hub-seo` 与 `weicoz-hub-marketing` 的现有上游 Skill；
- **风险前置与复利导向**：把单一渠道依赖（>70%）、高流失（>25%/月）、批量机翻风险与过早开第二条线转化为确定性红灯告警，并用「自增强飞轮」与「B 类信任容器」对抗 AI 应用大盘增速躺平。

## 文件结构

- `SKILL.md`：N4 准入、外部委派矩阵、4 步放量流程与复制底座独立调研/UX 验收衔接红线。
- `scripts/growth_gate.mjs`：零依赖 N4 准入校验与 4 项增长风险门禁脚本（支持 `--strict-exit` 与 `--human`）。
- `scripts/growth_gate.test.mjs`：单元测试与 CLI 冒烟测试。
- `references/seo-geo-multilang.md`：2026 GEO 9 步清单（SSR/SSG 原始 HTML、5 大 AI Bot、首段 40–120 字答案前置、Reddit/YouTube 78.2% 背书、SOS/Qwoted、每周一 10 Prompt 手测）、`A7s.ai` 远程 MCP 数据→代码闭环、跨项目外链资产台账、PH 纠偏（已废 Notify Page、≤100 票/h）、反机翻单语种试点、GSC 死刑线与 AITDK 5 项硬指标。
- `references/retention-ltv.md`：触发源矩阵、Cancel Flow/Dunning、10→100 单 5 步顺序、慢工提留存、B 类品牌复利容器、自增强飞轮判据、14 天双档验收与 Affiliate 三级分成框架。

## 运行测试

```bash
node --test scripts/growth_gate.test.mjs
```
