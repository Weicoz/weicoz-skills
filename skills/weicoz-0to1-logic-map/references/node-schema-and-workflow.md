# 逻辑地图 6 层 9 类 Schema 与建模范式（参考细则）

## 一、`docs/logic-map/map.json` 字段契约

```json
{
  "schema_version": 1,
  "project": "demo-app",
  "updated_at": "2026-12-19",
  "nodes": [
    {
      "id": "CAP-001",
      "type": "CAP",
      "title": "免登录上传并预览结果",
      "summary": "访客无需注册即可跑通首次核心结果预览，付费导出再收钱",
      "files": ["src/app/page.tsx"],
      "depends_on": ["FLOW-001"],
      "rules": ["RULE-001"],
      "tests": ["TEST-001"]
    }
  ]
}
```

### 字段校验规则（由 `scripts/logic_map.mjs validate` 强制执行）

| 字段 | 类型 | 必填 | 约束说明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | number | 是 | 当前固定为 `1` |
| `project` | string | 是 | 非空项目标识 |
| `updated_at` | string | 是 | `YYYY-MM-DD` 日期字符串 |
| `nodes[].id` | string | 是 | 唯一，格式 `^(CAP|PAGE|UI|ACT|FLOW|API|STORE|RULE|TEST)-[0-9]{3,}$`，前缀必须与 `type` 一致 |
| `nodes[].type` | string | 是 | 9 类枚举之一：`CAP` / `PAGE` / `UI` / `ACT` / `FLOW` / `API` / `STORE` / `RULE` / `TEST` |
| `nodes[].title` | string | 是 | 简短人话标题（建议 `<= 40` 字） |
| `nodes[].summary` | string | 是 | 1 句业务/契约语义，严禁粘贴大段代码 |
| `nodes[].files` | string[] | 否 | 相对项目根目录的源码/测试文件路径 |
| `nodes[].depends_on` | string[] | 否 | 引用的上游/下游支撑节点 ID，不得自环或悬空 |
| `nodes[].rules` | string[] | 否 | 关联的不可破坏约束，仅允许指向 `RULE-*` |
| `nodes[].tests` | string[] | 否 | 关联的验收测试节点，仅允许指向 `TEST-*` |

### 覆盖门禁（Coverage Guardrail）

每个高风险执行节点（`CAP`、`ACT`、`FLOW`、`API`）必须满足：`rules.length + tests.length >= 1`。未挂任何约束或测试的节点会在 `validate` 中被标记为 `UNCOVERED_CORE_NODE`。

## 二、0→1 独立站最值得建模的 4 条核心链路

不必把每个纯静态按钮都建节点，重点覆盖**一旦改坏就会丢单、扣错钱或泄露数据**的 4 条主链路：

1. **首屏体验与留存输入链**：`PAGE`（首页）→ `UI`（上传/示例卡）→ `ACT`（触发核心转换）→ `RULE`（登录不丢已传内容 + 免费次数上限）→ `TEST`（核心转换单测）；
2. **收款与 Webhook 发货链**：`UI`（付费墙）→ `ACT`（发起结账）→ `API`（创建 Checkout + Webhook 验签回调）→ `STORE`（订单幂等表与点数账本）→ `RULE`（严禁 `/success` 前端开权 + 5 分钟查单兜底 + 幂等防双扣）→ `TEST`（Webhook 验签与重放测试）；
3. **鉴权与防刷成本熔断链**：`ACT`（发起推理）→ `API`（Turnstile 校验 + 四维限流 + 原子预扣费）→ `STORE`（用量计数器）→ `RULE`（先鉴权预扣费再调外部 API + 单日熔断）→ `TEST`（并发超限拦截测试）；
4. **隐私清理与数据隔离链**：`API`（文件上传与定时清理）→ `STORE`（临时对象存储）→ `RULE`（开发/生产库物理隔离 + 临时文件按承诺周期自动删除）→ `TEST`（删除接口与过期清理测试）。

> **衔接需求调研与 UX 验收（V1.2）**：新建、复制旧底座、旧站重构或跨窗口交接进入建图时，先对照 `../weicoz-0to1-ship/references/research-ux-acceptance.md` 核验 `E__ → R__ → T__` 与桌面/移动 UX 路径已齐备；把关键需求 `R__` 落到 `CAP`/`FLOW`/`RULE` 节点，把同样本复测点 `T__` 落到 `TEST` 节点，确保改码后按原脱敏样本复测不丢覆盖。

## 三、3 个常见维护反模式

1. **把所有工具函数都塞进地图**：节点膨胀到上百个后没人维护；控制在一张核心图 **15–45 个节点**，只覆盖跨模块契约与关键业务链路。
2. **只手改 `INDEX.md` 不改 `map.json`**：`INDEX.md` 是脚本派生视图，始终只改 `map.json` 再跑 `render`。
3. **改完代码忘记跑 `impact` 与 `validate`**：建议在项目 Git pre-commit 或 CI 中加入 `node <logic_map.mjs> validate --dir . --strict-exit`。

## 四、防漂移同步、规则治理与架构预警护栏（V1.1 / V4.5 新增）

### 1. `sync:map` 单源防漂移脚本规范（供云函数 / 外部 Agent 消费）
当项目同时存在云函数、Worker 或独立只读 Agent（如线上反馈自动归因定位节点 ID）需要消费逻辑地图时，严禁手工复制粘贴形成多份漂移版本：
- **唯一真源**：根目录 `docs/logic-map/map.json`（及派生 `INDEX.md`）；
- **标准 `sync:map` 流程**：在项目 `package.json`（或构建脚本）中固化 `sync:map` 命令，执行顺序为：① 检查源文件存在（**缺失立即 Fail Fast 非零退出**）→ ② 运行 `logic_map.mjs validate --dir . --strict-exit` 与 `render` → ③ 单向覆盖拷贝至云函数/外部 Agent 消费目录（如 `functions/*/logic-map.json`），并在目标目录注释或 `.gitignore` 标明为只读产物、禁手改。

### 2. 单项目 Skills `≤ 10` 纪律与禁嵌套动词链
- **数量上限**：单个项目常驻加载的 Skills 严格控制在 **`≤ 10` 个**（按需按阶段分目录隔离，超量易触发模型上下文串台与指令稀释）；
- **禁 Skill 内部嵌套调用**：不要让 Skill A 内部隐式嵌套调用 Skill B 再调 Skill C（易引发死循环或静默漏触发）；多步串行工作流统一收拢至项目 `CLAUDE.md` / `AGENTS.md` 的 `Skill Using Guide` 动词链显式编排。

### 3. `git stage` 还原点与 `FORBIDDEN` 3 问准入制
- **`git stage` 还原点习惯**：每次让 AI 动手改新功能或跨节点重构前，先把当前跑通的代码 `git add`（`git stage`）暂存为干净检查点；若 AI 改崩，立刻 `git checkout -- .` 一键回到暂存态，不污染已验证代码。
- **`FORBIDDEN` 3 问准入制（防规则通胀失效）**：在 `AGENTS.md` / `CLAUDE.md` / `SKILL.md` 中使用全大写 `FORBIDDEN` 必须同时满足以下 3 问，缺一不可：
  1. AI 在无此约束时**默认就会走错**这条路吗？
  2. 走错会导致**静默失败（silent fail）或高额资金/数据损失**吗？
  3. 人工 Review 是否已经为此纠正/踩坑 **`≥ 2` 次**？
  - 规则文件按三阶段渐进演进：≤30 行全局铁律 → 项目级规范 + `FORBIDDEN` → 超过 200 行或积累 ≥5 个真实坑后再拆分 `rules/`。

### 4. 9 类节点 × 5 大 Code Smell × 90%–95% 单兵原则交叉引用
- **5 大 Code Smell 预警线（节点关联文件命中 `≥ 2` 条即 AI 改码高危区，必须先补齐 `TEST` 节点再拆分重构）**：
  1. `God File`：单文件 **`> 800` 行**；
  2. `God Function`：单函数 **`> 150` 行**（建议超 30 行拆为主调度 + 子函数）；
  3. `Shotgun Surgery`：改 1 个小需求需联动 **`5+` 个文件**；
  4. `Long Parameter List`：函数参数 **`> 5` 个**；
  5. `Circular Dependency`：模块间**循环依赖**（严禁底层反向 import 业务层，模块间只走显式导出接口）。
- **90%–95% 单兵原则与多 Agent 3 问门禁**：实证表明 **90%–95%** 的日常开发任务由单 Agent 配合轻量只读 Subagent 即可高质量完成（盲目上多 Agent 编队消耗约 **`~7x`** token 且易引发合并冲突与上下文割裂）。准备并行派发多 Agent 改代码前，必须结合逻辑地图节点全部回答「是」：
  1. 任务能否按清晰接口契约或独立逻辑地图节点彻底拆开？
  2. 各 Agent 的 `File Ownership`（文件归属）是否完全不重叠、真不撞同一文件？
  3. 当前任务收益是否担得起约 `7x` token 成本与集成审查开销？
  - 若任一为「否」，立即退回单 Agent 串行推进；若确需并行，配只读评估者（无写入权限）且设置 **`≤ 3` 轮**熔断转人工。
