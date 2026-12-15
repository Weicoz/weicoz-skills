# weicoz-0to1-help

0→1 产品选品、首单破冰与放量增长四件套的只读总导航 Skill。

## 适用场景

- 不确定当前项目处于 0→1 哪一阶段，想知道下一步该用哪一个 Skill；
- 遇到流量、转化、留存、支付风控、免费额度被刷或模型覆盖等卡壳问题，需要快速止血方向；
- 需要一条可直接复制发送给 AI Agent 的精准提示词，且不希望导航阶段消耗额外执行动作。

## 核心组件

- `SKILL.md`：只读问路规则、节点映射、6 组易混辨析与跨端回退指引。
- `scripts/status.mjs`：零外部依赖的状态探测脚本，读取 `0to1/state.yaml`（可选 `WEICOZ_0TO1_REGISTRY` 全局索引）并输出标准化节点。
- `references/state-schema.md`：套件共享的 `0to1/state.yaml` 字段契约。
- `references/troubleshooting.md`：8 类高频卡壳排障表与 6 组易混场景详解。

## 快速自检

```bash
node scripts/status.mjs --dir /path/to/project
node --test scripts/status.test.mjs
```

## 可选环境变量

- `WEICOZ_0TO1_REGISTRY`：可选，指向一个纯文本/JSON 活跃项目清单路径，用于在未进入项目子目录时提示已在进行中的 0→1 项目，避免重复开新坑。
