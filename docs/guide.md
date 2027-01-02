# 使用指南

从[主仓清单](../README.md)查找并挂载技能。用 [Help](../skills/weicoz-ask/) 按任务检索。

## 对照具体需求查云平台能力

用 `node skills/weicoz-ask/scripts/ask.mjs 云平台 具体需求` 查入口。

「`$weicoz-cloud-explain` 按上文的预约需求查当前项目。有人取消时只提醒第一位候补，哪些能配置，哪些要定制？用白话讲现状和缺口，附代码依据。」

可以直接描述业务效果，也可以指定需求材料。已有明确需求时无需重复。只有项目名时先问想实现什么效果。见[示例与复验](../skills/weicoz-cloud-explain/README.md)。

## 界面设计与离线对比

用 `$weicoz-ui-pro 简化 设置页，保留所有开关` 指定[设计目标](../skills/weicoz-ui-pro/references/goal-directives.md)。单页改前改后用 [compare](../skills/weicoz-ui-pro/references/style-explorer.md)，多步流程用 [flow](../skills/weicoz-ui-pro/references/flow-compare.md)。

在 `skills/weicoz-ui-pro` 下运行 `python3 scripts/build_explorer.py manifest.json` 生成离线对比页。用 `python3 scripts/check_inline_js.py before-after.html flow-compare.html` 检查已生成页面的内联脚本语法，只传实际文件。

运行 `python3 scripts/sync_upstream.py` 只检查差异。显式指定 `--upstream` 或 `OIL_UI_PRO_UPSTREAM` 优先，自动探测先查 `~/.agents/skill-tiers/local-sources/oil-ui-pro`，再查各宿主安装目录。加 `--apply` 写入同步结果，并移除上游已删除的文件。

用 `python3 -m unittest discover -s tests -v` 运行回归。macOS 上，`google-chrome` 软链若导致浏览器探针超时，改用直接执行应用内二进制的启动脚本。长页截图用例 `test_review_pack_webp_bounds_and_size` 在本机 Node 22.22.3 和 24.15.0 上连接中断，在 23.11.0 上通过。

## 四站选稿与交互动效

```sh
node skills/weicoz-ask/scripts/ask.mjs 四站选稿 交互动效
```

调用 `$weicoz-ui-style-flow`，附页面、目标端、品牌约束和样例数据。只要参考时注明「只查四站」。已有选择时给出每页采用的编号。只调动效时给测试页和操作路径。

一句话即可，例如「沿用已选排班页，只修按钮命中和抽屉反向，保留品牌与布局，交付两档视口操作证据」。入口按阶段选择本地原文，缺失时用内置判据。无需另点三套工具。多项目标可以分项列出，例如「只修两项：按钮命中，整页视觉精修」。限定范围时可以写「排班页视觉优化里，只要修按钮命中就行，别把抽屉反向也改了」。

见[调用与隔离测试](../skills/weicoz-ui-style-flow/README.md)、[同数据对照](../skills/weicoz-ui-style-flow/references/compare.md)、[动效检查](../skills/weicoz-ui-style-flow/references/motion.md)、[工艺与防坑](../skills/weicoz-ui-style-flow/references/ux-craft.md)（仅视觉/布局/交互/动效任务按需加载，纯热区或非视觉排查免加载）和[逐页防复发](../skills/weicoz-ui-style-flow/references/regression.md)。前段信息架构、选稿与布局选型按入口「按阶段选型决策表」按需只读外部 Skill 原文，`scripts/route.py` 保持仅分流后段 7 项专项。
