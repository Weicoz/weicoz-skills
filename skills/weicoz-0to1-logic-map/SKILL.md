---
name: weicoz-0to1-logic-map
version: 1.2.0
description: >
  0→1 系列 AI 编程防改坏逻辑地图系统（V1.2 / 套件 V4.5）：用 6 层 9 类编号节点（CAP/PAGE/UI/ACT/FLOW + API/STORE/RULE/TEST）沉淀 map.json 与必读 INDEX.md，衔接 weicoz-0to1-ship 新项目/旧站重构的需求调研与 UX 验收（E__→R__→T__ 映射节点），并含 sync:map 单源防漂移、Skills ≤10、git stage 还原点、FORBIDDEN 3 问与 5 大 Code Smell 交叉校验。用于“建逻辑地图”“防 AI 改坏旧功能”“旧站重构查影响面”。
---

# AI 编程防改坏逻辑地图（weicoz-0to1-logic-map · V1.2）

一句话：**先建编号逻辑地图、再挂必读上下文、改码前先跑影响面 4 问、改完同步更新索引——绝不让 AI 盲改打断已跑通的旧功能。**

## 适用边界与系列定位

- **所属系列**：`weicoz-0to1-*` 套件 B 层专项工程护栏（配合 `weicoz-0to1-ship` 与 `weicoz-0to1-grow` 使用；`weicoz-0to1-help` 可路由至此）。
- **启用时机**：项目超过 **3 个核心页面或后端接口**、准备接真实收款或进入高频迭代时立即启用；纯 1 页静态落地页无须过度建图。
- **唯一产物**：
  - `docs/logic-map/map.json`：机器可校验的 6 层 9 类节点真值源；
  - `docs/logic-map/INDEX.md`：由脚本确定性渲染的精简总索引，供 `AGENTS.md` / `CLAUDE.md` 强制引用。

## 6 层 9 类编号体系（完整 Schema 见 `references/node-schema-and-workflow.md`）

| 层级 | 节点前缀 | 含义 | 编号示例 |
| :--- | :--- | :--- | :--- |
| **L1 能力目标层** | `CAP` | 对外交付的核心业务能力 | `CAP-001` |
| **L2 页面路由层** | `PAGE` | 独立 URL 页面与落地页 | `PAGE-001` |
| **L3 交互动作层** | `UI` / `ACT` | 关键交互块（弹窗/付费墙）与用户触发动作 | `UI-001` / `ACT-001` |
| **L4 业务流程层** | `FLOW` | 跨步骤端到端业务链路 | `FLOW-001` |
| **L5 接口存储层** | `API` / `STORE` | 后端接口/Webhook 与数据库/KV/缓存表 | `API-001` / `STORE-001` |
| **L6 约束验钞机层** | `RULE` / `TEST` | 不可破坏的业务/支付/安全硬约束与必跑验收点 | `RULE-001` / `TEST-001` |

## 三段强制闭环

### Phase 1：建图与规则必读化（项目首次启用）

1. 在目标项目目录初始化骨架（不覆盖已有文件，重初始化才加 `--force`）：

```bash
node <本skill目录>/scripts/logic_map.mjs init --dir <项目目录> --project <项目名>
```

2. **前置对齐与人话建图**：若经由**指定项目直接开发、旧站重构或跨窗口交接**直接进入建图，先核验已完成或同步补齐 `weicoz-0to1-ship` Step 0 的需求调研、竞品实操、UX 关键路径与 `research_ux_lint.mjs --stage predev` 校验（详见 `../weicoz-0to1-ship/references/research-ux-acceptance.md`）；随后把真实页面、动作、接口、存储、硬约束（如“严禁 `/success` 前端开权”“登录后不清空已传文件”）以及需求 `R__` / 验收 `T__` 对应填入 `docs/logic-map/map.json`（便于开发后用相同脱敏样本复测）。
3. 校验完整性并渲染总索引：

```bash
node <本skill目录>/scripts/logic_map.mjs validate --dir <项目目录> --strict-exit --human
node <本skill目录>/scripts/logic_map.mjs render --dir <项目目录>
```

4. **规则必读化（关键）**：将以下 3 行指针写入项目 `AGENTS.md` 或 `CLAUDE.md`（不内嵌整张大表防占上下文，只放硬触发规则）：

```markdown
## 逻辑地图防改坏硬规
- 修改核心页面、交互、接口、存储或计费逻辑前，必须先读取 `docs/logic-map/INDEX.md` 并查清受影响节点、`RULE` 与 `TEST`。
- 完成核心改动后，必须同步更新 `docs/logic-map/map.json` 并重新生成 `docs/logic-map/INDEX.md`。
```

### Phase 2：改前 4 问影响面门禁（每次改码必过）

动手改任何核心文件前，对拟改节点运行确定性影响面分析（支持逗号分隔多节点）：

```bash
node <本skill目录>/scripts/logic_map.mjs impact --dir <项目目录> --node FLOW-001,API-001 --human
```

编码 Agent 在写第一行改动前，必须用简短清单回答 **4 问**：
1. **改什么节点**：明确本次要改的节点 ID 及对应文件，不顺手乱动无关模块；
2. **波及哪些上下游节点**：列出脚本算出的上游调用方与下游依赖；
3. **哪些 `RULE` 不可破坏**：逐条确认命中 `RULE-*` 不被绕过或回退；
4. **哪些 `TEST` 必须验证**：改完后实跑命中的 `TEST-*` 并附可复核结果。

### Phase 3：改后同步、单源防漂移与架构护栏

1. 新增/删改核心链路或约束时，在同一次提交内更新 `docs/logic-map/map.json`；
2. 重新执行 `render` 与 `validate --strict-exit`，确认零悬空引用、零未覆盖高危节点后方可合并或发版；
3. **`sync:map` 单源防漂移（供云函数 / 外部 Agent 消费）**：项目内若存在云函数或外部 Agent 需要读取逻辑地图副本，必须始终以 `docs/logic-map/map.json` 为唯一真源，通过统一 `sync:map` 脚本先跑 `validate --strict-exit` 再单向同步副本（源文件缺失立即 Fail Fast，严禁手改副本）。

## 纪律红线与 V4.5 治理扩展（细则见 `references/node-schema-and-workflow.md`）

- **严禁把代码实现细节抄进 `map.json`**：节点 `summary` 只写 1 句业务/契约语义，具体实现留在源码里；
- **严禁只建图不挂必读入口**：未在 `AGENTS.md` / `CLAUDE.md` 写硬指针的文档会被模型忽略；
- **每个核心执行节点（`CAP`/`ACT`/`FLOW`/`API`）必须至少关联 1 条 `RULE` 或 `TEST`**，确保没有“无约束裸奔链路”；
- **单项目 Skills `≤ 10` + 禁嵌套改 `CLAUDE.md` 动词链**：超量易上下文串台；多步串行流程统一写在 `CLAUDE.md` / `AGENTS.md` 的动词链中，严禁 Skill 内部互相嵌套防死循环与漏触发；
- **`git stage` 还原点 + `FORBIDDEN` 3 问准入制**：每次让 AI 改新功能前先把当前可用代码 `git stage` 暂存，改坏一键回撤；仅当规则同时满足“AI 默认会走错 + 导致静默失败/高损 + Review 已纠正 `≥ 2` 次”时才使用全大写 `FORBIDDEN`；
- **5 大 Code Smell 与 90%–95% 单兵原则交叉校验**：命中 `≥ 2` 条坏味道（`>800` 行文件 / `>150` 行函数 / 动 `5+` 文件 / `>5` 参数 / 循环依赖）时先补 `TEST` 再拆分重构；**90%–95% 编程任务单 Agent + 轻量只读 Subagent 足够**，上多 Agent 写码前必过 3 问（可按接口拆 / `File Ownership` 不撞文件 / 担得起 `~7x` token 成本）。
