# weicoz-0to1-ship

0→1 阶段首单破冰、形态裁决、P95 单位经济核算、双 MoR 收款容灾、AI 工程上线门禁与 14/30 天止损 Skill（V4.4）。

## 设计原则

- 严格遵守单一职责：聚焦阶段决策门、单位经济脚本、双 MoR 容灾与上线前生产审计；独立站部署、Turnstile 接入、付费墙细改、退订挽留与达标后的放量增长显式委派给 `weicoz-0to1-grow` 及对应专项 Skill；
- 消除“均值算毛利”、“单押单一收款通道”和“免费额度每日重置”导致的成本或现金流爆仓；倡导 `$20` 最穷技术栈压分母、沙箱按 CPU 秒计费避坑，并以 `A7s.ai` + Clarity 形成数据闭环；
- 把 Goal Coding 8 要素、两阶段交接、悬案取证法、130+ 生产级审查清单及 YC 前 10 客 7 步非自动化笨功夫前置到首单上线阶段，与 ≥10 笔陌生人实付后的放量扩张严格解耦。

## 文件结构

- `SKILL.md`：4 步主流程、委派矩阵与 14/30 天硬门槛（含 Day 30 `N5_ARCHIVED` 归档重置协议）。
- `scripts/unit_economics.mjs`：零依赖单位经济与免费额度核算脚本（支持 `one_time` 与 `subscription` 单周期口径、浮点容差、费率边界校验与 `--strict-exit`）。
- `scripts/unit_economics.test.mjs`：单元测试与 CLI 冒烟测试。
- `references/validation-and-mvp.md`：形态裁决树、重复 3 次分水岭、48h 施工清单（含脱敏 Demo 与登录保留状态）、4 道人性阻力、YC 前 10 客 7 步笨功夫、`$5/天` 精准探针（联动 `weicoz-0to1-funnel-probe`）与 14/30 天诊断止损表。
- `references/compliance-payments.md`：海外双 MoR 容灾（Waffo Pancake + Dodo Payments / Clinkbill，警示 Creem）、防前端开权/防机刷/防测卡/零造假/Test-Live 隔离 5 红线、`A7s.ai` 统计、`$20` 极简栈与价格刺客预警、沙箱计费避坑、反薅 4 联防与隐私底线。
- `references/engineering-launch-audit.md`：Goal Coding 8 要素、两阶段交接、悬案取证法、上线前 130+ 条生产级工程审查清单及 V4.4 规则必读化/逻辑地图（联动 `weicoz-0to1-logic-map`）/API 四要素/开发生产库隔离纪律。

## 运行测试

```bash
node --test scripts/unit_economics.test.mjs
```
