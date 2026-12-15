# weicoz-0to1-grow

0→1 套件第 4 阶段（`N4_GROWTH_SCALE`）：在产品跨过 `≥ 10` 笔陌生人实付、`≥ 1%` 访客转化率与 `≤ 10%` 退款率之后，负责 SEO/GEO 放量编排、反机翻多语种试点、留存防退订与矩阵复制准入裁决。

## 设计原则

- **硬门槛防偷跑**：`scripts/growth_gate.mjs` 强读 `0to1/state.yaml`，未达 `N4` 阈值直接阻断并导回 `weicoz-0to1-ship`；
- **零重复造轮子**：所有深度 SEO/GEO/外链/退订/A/B 测试动作全部显式委派 `weicoz-hub-seo` 与 `weicoz-hub-marketing` 的现有上游 Skill；
- **风险前置**：把单一渠道依赖（>70%）、高流失（>25%/月）、批量机翻风险与过早开第二条线转化为确定性红灯告警。

## 文件结构

- `SKILL.md`：N4 准入、外部委派矩阵与 4 步放量流程。
- `scripts/growth_gate.mjs`：零依赖 N4 准入校验与 4 项增长风险门禁脚本（支持 `--strict-exit` 与 `--human`）。
- `scripts/growth_gate.test.mjs`：单元测试与 CLI 冒烟测试。
- `references/seo-geo-multilang.md`：GEO 引用清单、Bing/IndexNow 同步、反机翻单语种试点与 72h 跌流应急表。
- `references/retention-ltv.md`：触发源矩阵、Cancel Flow/Dunning 清单与矩阵复制准入条件。

## 运行测试

```bash
node --test scripts/growth_gate.test.mjs
```
