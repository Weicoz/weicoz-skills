# 使用指南

从[主仓清单](../README.md)查找并挂载技能。用 [Help](../skills/weicoz-ask/) 按任务检索。

## 对照具体需求查云平台能力

用 `node skills/weicoz-ask/scripts/ask.mjs 云平台 具体需求` 查入口。

「`$weicoz-cloud-explain` 按上文的预约需求查当前项目。有人取消时只提醒第一位候补，哪些能配置，哪些要定制？用白话讲现状和缺口，附代码依据。」

可以直接描述业务效果，也可以指定需求材料。已有明确需求时无需重复。只有项目名时先问想实现什么效果。见[示例与复验](../skills/weicoz-cloud-explain/README.md)。

## 四站选稿与交互动效

```sh
node skills/weicoz-ask/scripts/ask.mjs 四站选稿 交互动效
```

调用 `$weicoz-ui-style-flow`，附页面、目标端、品牌约束和样例数据。只要参考时注明「只查四站」。已有选择时给出每页采用的编号。只调动效时给测试页和操作路径。

一句话即可，例如「沿用已选排班页，只修按钮命中和抽屉反向，保留品牌与布局，交付两档视口操作证据」。入口按阶段选择本地原文，缺失时用内置判据。无需另点三套工具。多项目标可以分项列出，例如「只修两项：按钮命中，整页视觉精修」。限定范围时可以写「排班页视觉优化里，只要修按钮命中就行，别把抽屉反向也改了」。

见[调用与隔离测试](../skills/weicoz-ui-style-flow/README.md)、[同数据对照](../skills/weicoz-ui-style-flow/references/compare.md)、[动效检查](../skills/weicoz-ui-style-flow/references/motion.md)和[逐页防复发](../skills/weicoz-ui-style-flow/references/regression.md)。
