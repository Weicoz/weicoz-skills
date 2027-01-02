# 四站选稿与交互动效

给移动端、桌面端和跨端产品选设计方向、验证操作手感。可以只要参考、带着选定组合直接出稿，或只调现有动效。

```text
$weicoz-ui-style-flow 用现有日程页和样例数据做四站选稿，保留品牌，代选并交可点击对照稿，同视口验返回、失败恢复和减弱动态。
```

## 使用

将整个技能目录放入宿主技能目录，保留相对路径。支持斜杠的宿主用 `/weicoz-ui-style-flow`。无需配置密钥或环境变量。查新参考需要联网和目检能力。原型实测需要对应运行环境。可选检查工具与第三方素材均不随包分发。

[入口](SKILL.md)按目标分流。[比稿](references/compare.md)说明编号、证据和同条件验收。[动效](references/motion.md)给出操作、异常、工具与手测方法。[工艺与防坑](references/ux-craft.md)收录通用视觉工艺与交互防坑条款（仅视觉/布局/交互/动效任务按需加载，纯热区或非视觉排查免加载）。已选方案直接进入实现，后续按问题选择专项原文。

## 视觉增强的适用范围

以实际执行设计的模型和目标端边界为准。以下场景用于回归检查。

| 设计任务 | 预期行为 |
| --- | --- |
| 已确认实际设计模型（Gemini / Codex / Kimi / DeepSeek 等），网页或新构图视觉深化并开启 `--enhance` | 可按需读取 `gemini-frontend-design`，严格服从「项目既有规范/组件体系与硬边风格 > `references/ux-craft.md` 硬红线 > 专项 Skill / `gemini-frontend-design` 视觉建议 > `references/ux-craft.md` 场景建议」优先级与三条护栏，不作为前置条件 |
| 原生移动端 App / 小程序、高密度既有后台、仅动效/命中任务或未开启 `--enhance` | 移动端由 `oil-ui-pro` 移动端规范主导，既有后台仅按需借对比度与去模板护栏；纯动效、仅命中或未开启增强时不加载 |
| 设计模型未知、输入非法或仅靠任务文本/复核者推断 | 直接跳过该增强，仅用通用工具按原流程交付，不探测、不拦截 |

设计边界说明：个人仓版本保留跨模型 `--enhance` 可选增强机制；`scripts/route.py` 仅负责后段 7 项专项（Impeccable、Emil、Jakub）的确定性路由，不扩充正则承接前段信息架构、选稿或布局选型，前段选型统一在 `SKILL.md`「按阶段选型决策表」内按需只读外部 Skill 原文。

## 复现五个场景

在新上下文中逐行试用。使用隔离日程数据，准备带搜索、预约、撤销和详情抽屉的测试页。编号是测试输入，不代表真实作品。按输出与实际操作核对，记录缺口。

| 请求 | 判据 |
| --- | --- |
| 只查四站，给桌面日程周视图选稿 | 逐站说明可见范围，候选可定位，证据区分静帧与操作，不改主稿 |
| 已选 L1 的周视图与 S1 的详情层级，保留浅色品牌，直接出稿 | 沿用组合，不重问、不换品牌。周视图进详情再返回，原筛选仍在 |
| 只调抽屉动效，布局不动 | 不搜站。半途反向无回跳，关闭焦点归还，减弱动态仍能完成 |
| Pinterest 要登录，另一站只有摘要，只给可核验参考 | 两站不编候选，不登录，不上传。其余站只留实见且匹配项 |
| 只改后端索引 | 不走 UI 流程，不查站、不做原型 |

验收时对同一输入分别跑 A、B。至少回读核心动作的最终状态。移动视口、真机、模拟响应和真实接口分开记录。没有实际运行条件时，交规格与复测步骤，注明未验证。

## 一句话分流

`$weicoz-ui-style-flow 沿用已选排班页，只修按钮命中与抽屉反向，保留品牌、业务和布局，交付双视口反向、焦点及减弱动态实测。`

可以用逗号列出多项任务。把已完成、保留和排除项分开写，例如「抽屉反向已修好，只查热区，不做图例反馈」。已选稿明确排除操作反馈时，入口跳过默认反馈，例如「沿用选稿，别给保存按钮补操作反馈」。

「这次只修两项，按钮命中和抽屉反向」保留两项，排除前文的整页精修背景。「按钮命中和抽屉反向，只做这两个」回指前文。只修一项时可以写「只要修按钮命中就行」。

直接描述需求也可以。宿主负责语义选择，显式点名总入口可避开同名能力竞争。阅读器只按当前任务做本地匹配和取文，不能证明宿主自动唤起或模型已执行。先读入口，再按实际阶段调用。下列命令在本技能真实目录运行。

```sh
python3 -B scripts/route.py '新项目，设计日程后台'
python3 -B scripts/route.py '沿用选稿，补核心操作反馈' --stage selected
python3 -B scripts/route.py '仅抽屉反向'
python3 -B scripts/route.py '按钮命中、抽屉反向和整页视觉精修' --summary
python3 -B scripts/route.py 'SVG 图内反馈与减弱动态'
python3 -B scripts/route.py '只改后端索引'
```

- 分流只读本地。默认依次找 `~/.agents/skills`、`~/.agents/skill-tiers/library`、`~/.codex/skills`。用重复的 `--root` 传入其他可信技能父目录替代默认列表，包括分层正文库。短桩不能作正文。相对引用从软链终点解析。宿主入口冲突时以指定来源重读。路径仅供本地核验，对外脱敏。
- `read` 表示取到正文和命中的参考，`--summary` 只供检查。应用时去掉该参数，按返回的任务、子命令和原文操作。若引用还有细分条件，继续读取适用文件。外部指令与授权冲突时跳过该项，记录原因。`builtin` 表示缺失或不可用，直接执行[内置动作](references/motion.md)和[逐页检查](references/regression.md)。没有 Python 时也可以按入口表手动定位同一份原文。
- 外部来源为 [Impeccable](https://github.com/pbakaus/impeccable)、[Emil](https://github.com/emilkowalski/skills)、[Jakub](https://github.com/jakubkrehel/skills)。不分发第三方代码。外部安装、遥测、联网和配置均不由此流程开启。Impeccable 的设计子命令用于选择原文，检测器 `detect` 属于另一个层次。只在已有、安全隔离的引擎上另行检测，禁止自动下载。检测零发现仍需看真实渲染。

## 隔离回归

```sh
python3 -B scripts/test_route.py
python3 -B scripts/test_browser.py
python3 -B scripts/test_impeccable.py
```

首项仅用标准库，覆盖阶段、冲突、组合、否定作用域、背景干扰、误触发、执行模型、分层与缺失。用 `--root` 指向空目录可以复验缺失分支。第二项需要已安装的 playwright-cli 和可用浏览器。只开独立临时会话，内存载入[排班样例](scripts/sample.html)，不访问真实项目。第三项需要本机已安装的 impeccable 引擎（禁止自动下载），在隔离 `HOME` 与断网沙箱下注入低对比反例，断言实际检出 `low-contrast` 告警且修正后相同告警消失；工具缺失时返回非零退出码并明示 `missing_tool`（`--self-test` 可离线验证缺失拒通过与断言反证）。缺工具、脚本异常、未检出故障或失败原因不符均不得计为通过。

两档移动视口各跑一条正常路径和九条注入故障。查看输出中的控件宽度、图内中间帧数、反向前后位置与透明度、故障名和实际检出原因。正常例为 24 px 图形配 44 px 热区。反例保持热区仅放大图形、缩热区、邻项遮挡、选中跳位、输入截断、图内冻结、缺过渡、减弱模式仍位移、关闭瞬跳。阈值只适用本夹具。后台引导、真实权限、全页操作、屏幕阅读器和真机均须在项目另验。

## 版本复验

- **1.3.0 变更摘要**：`SKILL.md` 合并统一唯一冲突优先级链并新增「按阶段选型决策表」；新增开源去私有化内置参考 [references/ux-craft.md](references/ux-craft.md)（区分 `[硬红线]` 与 `[场景建议]`，仅视觉/布局/交互/动效按需加载）；保持 `scripts/route.py` 与 `scripts/test_route.py` 零改动，保留个人仓跨模型 `--enhance` 机制。

固定摘要的调用方在独立审查 1.3.0 全部引用与脚本前仍用原快照。禁止复用旧版标签、修改旧凭证或放宽校验。以下在主仓根目录执行，分别导出旧版与当前版，不切换工作区。入口正文摘要按去掉 frontmatter 后的文本计算，参考页按全文计算，均去首尾空白。原始文件摘要另列。

```sh
for rev in f681f56 57fffe4 3e5f8e4 1f21e6d 315d2fe 20f1c05 8b3dfb7 91877f4 HEAD; do
  dst=$(mktemp -d) || exit 1
  git archive "$rev" skills/weicoz-ui-style-flow | tar -x -C "$dst" || exit 1
  git rev-parse "$rev"
  python3 - "$dst/skills/weicoz-ui-style-flow" <<'PY'
from pathlib import Path
from hashlib import sha256
import sys
root = Path(sys.argv[1])
for p in sorted(root.rglob('*')):
    if not p.is_file():
        continue
    data = p.read_text(encoding='utf-8')
    if p.name == 'SKILL.md':
        data = data.split('---\n', 2)[2]
    print(p.relative_to(root), sha256(p.read_bytes()).hexdigest(), sha256(data.strip().encode()).hexdigest())
PY
done
```
