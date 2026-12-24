# weicoz-0to1-ship

0→1 阶段首单破冰、形态裁决、P95 单位经济核算、双 MoR 收款容灾、生产基建五件套、AI 工程上线门禁与 14/30 天止损 Skill（V4.5）。

## 设计原则

- 严格遵守单一职责：聚焦阶段决策门、单位经济脚本、双 MoR 容灾与上线前生产审计；独立站部署、Turnstile 接入、付费墙细改、退订挽留与达标后的放量增长显式委派给 `weicoz-0to1-grow` 及对应专项 Skill；
- 消除“均值算毛利”、“单押单一收款通道”和“免费额度每日重置”导致的成本或现金流爆仓；倡导 `$20` 最穷技术栈压分母、沙箱按 CPU 秒计费避坑，并以 `A7s.ai` + Clarity 形成数据闭环；
- 把 Goal Coding 8 要素、两阶段交接、悬案取证法、130+ 生产级审查清单及 YC 前 10 客 7 步非自动化笨功夫前置到首单上线阶段，与 ≥10 笔陌生人实付后的放量扩张严格解耦。

## 文件结构

- `SKILL.md`：4 步主流程、委派矩阵与 14/30 天硬门槛（含 Day 30 `N5_ARCHIVED` 归档重置协议）。
- `scripts/unit_economics.mjs`：零依赖单位经济与免费额度核算脚本（支持 `one_time` 与 `subscription` 单周期口径、浮点容差、费率边界校验与 `--strict-exit`）。
- `scripts/unit_economics.test.mjs`：单元测试与 CLI 冒烟测试。
- `references/validation-and-mvp.md`：形态裁决树、重复 3 次分水岭、四件套 ≤1/3 工时红线、像素级模仿 6 层对照单、48h 施工清单（含发布前 4 转化通道硬检）、4 道人性阻力、YC 前 10 客 7 步笨功夫（含 Reddit 2026 CQS 纠偏）与 14/30 天诊断止损表。
- `references/compliance-payments.md`：海外双 MoR 容灾（Waffo Pancake 大陆个人主 + Dodo Payments 备 / Clinkbill，警示 Creem 且严禁直提支付宝）、生产基建五件套（Turnstile/R2/Resend/Cron/5 触点反馈）与 PageSpeed/LCP/CLS 性能门禁、防刷 5 红线、`A7s.ai` 统计、`$20` 极简栈与隐私底线。
- `references/engineering-launch-audit.md`：Goal Coding 8 要素、两阶段交接、悬案取证法、上线前 130+ 条生产级工程审查清单及 V4.5 双对话隔离 TDD、`exit 2` Hook 硬护栏（跳过率 12%→0%）、SPEC 防静默过期 Audit 与逻辑地图纪律。

## 运行测试

```bash
node --test scripts/unit_economics.test.mjs
```
