---
name: weicoz-elemental-loop
version: 1.0.0
description: 项目级三件套决策闭环（设计原则 PRINCIPLES.md + 量化目标 GOALS.md + 实证研究 docs/research/*.md）：为长期演进核心仓沉淀硬取舍裁决规则、带基线与护栏的可机检指标，并在新需求/重构前用最低成本可证伪实验产出 adopt/adapt/reject/ask 裁决，配零依赖确定性校验脚本 elemental_lint.py。适用于长期核心仓治理、新需求立项前评估、架构取舍争议；不适用于一次性小单或纯运维脚本。
---

# weicoz-elemental-loop

为长期演进项目建立「原则定取舍 → 目标定成败 → 实证验新需求」三件套闭环，与项目导航 `docs/project.md` 互补而非替代。

- **`docs/project.md`**：记当前阶段、阻塞与交付入口（现状快照）。
- **`docs/PRINCIPLES.md`**：记遇权衡时选哪边的 5–9 条硬裁决规则（`P1`–`Pn`）。
- **`docs/GOALS.md`**：记项目与子系统的量化指标、实测基线、目标、护栏与测法（`G1`–`Gn`）。
- **`docs/research/YYYY-MM-DD-<slug>.md`**：新需求/重构立项前，对照 `P<n>` 与 `G<n>` 做最低成本可证伪验证，输出唯一裁决（`adopt` / `adapt` / `reject` / `ask`）。

## 适用边界

- **适用**：长期演进的核心业务仓、软件工厂母仓、0→1 独立产品矩阵、需减少 Agent 反复追问同类取舍的项目。
- **不适用**：一次性外包小单、纯运维脚本、单次调研；此类任务沿用 `docs/project.md` 即可。

## 位置与唯一真源约定

单仓仅保留一份真源，优先放在 `docs/` 目录以对齐 `docs/project.md`（若仓库根已存在 `PRINCIPLES.md` / `GOALS.md` 则原地沿用，不得双份并存）：

- `docs/PRINCIPLES.md`（模板见 `references/PRINCIPLES.template.md`）
- `docs/GOALS.md`（模板见 `references/GOALS.template.md`）
- `docs/research/YYYY-MM-DD-<slug>.md`（模板见 `references/research-note.template.md`）

## 三步工作流

### 1. 建立或维护设计原则（`PRINCIPLES.md`）

1. **先读证据再起草**：读仓库 `docs/project.md`、`AGENTS.md`、近期提交与历史复盘，提取已反复出现过的真实取舍，不得凭空编造口号。
2. **只写取舍，不写空话或流程**：每条使用稳定编号 `## P<n> — <名称>`，必含三字段：
   - **规则**：写明冲突双方与裁决方向（「当 X 与 Y 冲突时，选 X」）。
   - **依据**：为什么这样裁决（最好附历史事实或约束）。
   - **裁决样例**：给出一条该原则会直接否决或改变的具体提案。
3. **控制规模与优先级**：保持 5–9 条；文件内顺序即冲突时的优先级。流程规范留给 `AGENTS.md`，原则只管「做什么/怎么取舍」。
4. **编号稳定与人工批准**：`P<n>` 永不复用；Agent 可以提出增改建议，但原则写入或修订必须经人明确确认。

### 2. 建立或维护量化目标（`GOALS.md`）

1. **两层结构**：
   - **项目总目标**：3–5 条，标题 `### G<n> — <结果名称>`，从用户或业务结果出发，不写技术实现手段。
   - **子系统目标**：标题 `### <子系统> -> G<n>`，必须追溯到某条项目总目标 `G<n>`。
2. **五字段缺一不可**：
   - **指标**：可测量对象与单位（优先 Agent 可自动跑命令核验的指标）。
   - **基线**：当前实测数值与测量日期（`YYYY-MM-DD`），不得脑补。
   - **目标**：目标值与截止里程碑或日期。
   - **护栏**：追逐该目标时绝不得恶化的反向指标与红线（禁填 `无` / `N/A` / `TBD`）。
   - **测法**：可直接复跑的命令、查询或看板口径。
3. **达成归档**：目标达成后移入 `## 已达成目标` 保留日期与终值，不得静默删除。

### 3. 新需求与重构前跑实证研究（`docs/research/*.md`）

1. **改写为可证伪声明**：「做 X 会让 `G<n>` 指标从 A 变为 B，且不破坏护栏 C，符合 `P<n>`」。说不清改变什么即先澄清。
2. **案头双检（分钟级）**：先查 `PRINCIPLES.md`（是否直接违背某条 `P<n>`）与 `GOALS.md`（基线是否已知、护栏是否受威胁）。明显违规直接判 `reject` 或 `adapt`。
3. **选最低成本可证伪阶梯**（先跑最便宜且能证伪想法的一档，并事前写死采纳/拒绝阈值）：
   1. 查证既有文档、日志、代码与历史数据
   2. 实测当前基线
   3. 限时抛弃式 Spike（放仓库外或独立临时分支，不直接转正）
   4. 离线评估集对比（同步报护栏指标）
   5. 小流量/灰度观察
   6. 完整实现（仅当前述低成本验证未证伪时才进入）
4. **唯一裁决与落盘**：`裁决` 字段只填一个词——`adopt`（采纳）/ `adapt`（改造后采纳）/ `reject`（拒绝并记录否决事实防复发）/ `ask`（仅限无法测量的价值/风险/品味取舍，不得用 `ask` 逃避可测问题）。结论首句先报裁决与证据，并引用实际读过的 `P<n>` / `G<n>` 编号。

## 核心命令（零依赖确定性校验）

脚本位于本 Skill 目录 `scripts/elemental_lint.py`（仅用 Python 3 标准库，兼容中文与英文字段，退出码 `0=通过`、`1=拦截`、`2=运行错误`）：

```bash
# 1. 初始化 docs/PRINCIPLES.md、docs/GOALS.md 与 docs/research/（不覆盖已有文件）
python3 scripts/elemental_lint.py init <目标项目目录>

# 2. 新建带编号索引提示的实证研究记录（不覆盖已有文件）
python3 scripts/elemental_lint.py new-note <目标项目目录> "<研究主题>"

# 3. 校验结构、必填字段、护栏占位符、基线新鲜度与 P<n>/G<n> 引用一致性
python3 scripts/elemental_lint.py check <目标项目目录> --json
python3 scripts/elemental_lint.py check <目标项目目录> --strict --json

# 4. 一屏健康摘要（原则数、目标数、研究裁决分布、过旧基线）
python3 scripts/elemental_lint.py audit <目标项目目录> --json
```

## 红线

- 不得未经人确认单方面落盘或改写 `PRINCIPLES.md` 与项目总目标 `GOALS.md`。
- 不得编造未实测的基线数据，不得在护栏字段填 `无` / `N/A` / `TBD`。
- 不得把 `PRINCIPLES.md` 写成空泛愿景或复制粘贴 `AGENTS.md` 流程条款。
- 未运行 `elemental_lint.py check` 不得宣称三件套结构校验通过。
