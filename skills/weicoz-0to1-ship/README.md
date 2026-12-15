# weicoz-0to1-ship

0→1 阶段首单破冰、形态裁决、P95 单位经济核算、上线前技术地基与 14/30 天止损门禁 Skill。

## 设计原则

- 严格遵守单一职责：聚焦阶段决策门、单位经济脚本与硬止损线；独立站部署、Turnstile 接入、付费墙细改、退订挽留与达标后的放量增长显式委派给 `weicoz-0to1-grow` 及对应专项 Skill；
- 消除“均值算毛利”和“免费额度每日重置”导致的 AI 成本爆仓；订阅模式明确按单月 P95 API 成本乘以留存月数口径计算，消除低估陷阱；
- 把“上线前 ≤1 天技术地基 + 首两周每日查 GSC”划归上线前必做清单，与拿到 ≥10 笔陌生人实付后的深度放量严格解耦。

## 文件结构

- `SKILL.md`：4 步主流程、委派矩阵与 14/30 天硬门槛（含 Day 30 `N5_ARCHIVED` 归档重置协议）。
- `scripts/unit_economics.mjs`：零依赖单位经济与免费额度核算脚本（支持 `one_time` 与 `subscription` 单周期口径、浮点容差、费率边界校验与 `--strict-exit`）。
- `scripts/unit_economics.test.mjs`：单元测试与 CLI 冒烟测试。
- `references/validation-and-mvp.md`：形态裁决树、托管 Agent 5 天轻验证、前 10 单冷启动与 14/30 天诊断止损表。
- `references/compliance-payments.md`：支付通道、反薅羊毛与隐私最小合规清单（附核实日期与官网复核提示）。

## 运行测试

```bash
node --test scripts/unit_economics.test.mjs
```
