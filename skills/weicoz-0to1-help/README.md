# weicoz-0to1-help

0→1 产品选品、首单破冰与放量增长系列套件（V4.5，6 件套）的只读总导航 Skill。

## 适用场景

- 不确定当前项目处于 0→1 哪一阶段，想知道下一步该用哪一个 Skill；
- 需要在海外付费 Web、国内微信小程序/小游戏、手机 App 与 Electron 桌面端之间做市场与产品形态路由，或确定指定项目直入开发/复制底座/旧站重构如何接需求调研、竞品实操与 UX 验收统一门禁；
- 遇到流量、转化、留存、支付风控（如单一 MoR 拒付）、免费额度被刷、模型覆盖或过度 Harness 逃避卖货等卡壳问题，需要快速止血方向；
- 需要对齐 V4.5 全局总控纪律，或路由至同系列专项 `weicoz-0to1-logic-map` / `weicoz-0to1-funnel-probe` 并获得一条可直接发送的精准提示词。

## 核心组件

- `SKILL.md`：只读问路规则、V4.5 全局七大纪律、全形态市场路由一页决策树、6 件套分工映射与跨端回退指引。
- `scripts/status.mjs`：零外部依赖的状态探测脚本，读取 `0to1/state.yaml`（可选 `WEICOZ_0TO1_REGISTRY` 全局索引）并输出标准化节点。
- `references/state-schema.md`：套件共享的 `0to1/state.yaml` 字段契约。
- `references/troubleshooting.md`：10 类高频卡壳排障表、6 组易混边界详解、V4.5 全局总控七大纪律速查与全形态市场路由决策树详解。

## 快速自检

```bash
node scripts/status.mjs --dir /path/to/project
node --test scripts/status.test.mjs
```

## 可选环境变量

- `WEICOZ_0TO1_REGISTRY`：可选，指向一个纯文本/JSON 活跃项目清单路径，用于在未进入项目子目录时提示已在进行中的 0→1 项目，避免重复开新坑。
