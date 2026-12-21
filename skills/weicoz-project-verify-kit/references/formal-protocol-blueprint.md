# 轨道 B 蓝图：项目级形式化校验 Skill（`.agents/skills/<area>/`）

本文档定义在目标仓中挑选高危核心协议并构建项目级形式化校验 Skill 的方法论，重点覆盖「免外部工具链、直接挂接真实代码的源码级有界穷举并发/崩溃模型校验器」模式。

## 1. 如何挑选最强目标

从目标仓代码中挑选**危害最大、普通单测最难覆盖**的承诺（而非最容易验证的纯函数）：

- **第一优先级（并发与崩溃状态机）**：额度预占/结算/释放账本、幂等解锁/扣费、支付回调重放、租约/分布式锁、队列消费与重试、多步事务崩溃恢复。
- **第二优先级（数据安全与核心不变量）**：账单/财务平账引擎（禁止假通过）、权限/租户隔离策略、二进制/协议解析器边界。

每次建一个 Skill 只聚焦**一个核心域**；若发现接近的第二候选，在交付报告里列出供后续单独立项。

## 2. 工具选型决策表

| 问题类型 | 推荐工具 | 适用条件与理由 |
| --- | --- | --- |
| 并发交错、竞态、幂等重试、单点崩溃恢复（已有真实内存 DB/SQLite/Mock 边界） | **源码级有界穷举模型校验器**（项目原生运行时，如 Node 24 + `node:sqlite` / Python / Go） | **零外部工具安装、零模型-代码漂移**；直接拦截真实 `await`/DB/KV 边界跑确定性 DFS，改业务代码即可实时检出违例，通常数秒完成 |
| 跨服务/多节点协议设计（尚无内存可跑实现，或需向团队展示状态图） | **TLA+ / TLC** + `/statechart` | 在生成 Skill 中仅按名引用 `/statechart` 解读反例与画图，不抄其内部命令或路径 |
| 纯数学/算法/编码解码对全输入域的性质 | **属性测试 / SMT（Z3）/ Lean 4** | 若目标语言无开箱即用证明器，明示原因并对真实代码做高覆盖有界/生成器测试 |

## 3. 源码级有界穷举模型校验器架构（零漂移模式）

当目标逻辑是异步状态机（如 `async function handleUnlock / handleExtract`）+ 真实数据库迁移（如 SQLite/D1）时，按以下四层搭建校验器：

### 3.1 拦截层（原子步界定）

- 用轻量 Proxy 包装共享 `db` / `kv` / 外部客户端，仅为真正读写关键状态表（任务表、账本表、解锁表、配额表、锁表）的原子操作触发调度让出（`isProtocolYield`）。
- 跳过纯展示查询或结算后的无关重型加密/压缩步骤，把状态空间聚焦在所有真实竞态边界上（通常将 1,000–3,000 条调度压进 2–15 秒）。

### 3.2 确定性停泊调度器（无 `setTimeout` 竞态）

- 每个并发 Worker 处于 `'running' | 'parked' | 'done' | 'crashed'` 四态之一。
- 调度循环等待**所有活跃 Worker 都进入 `'parked'` 或 `'done'`**（而非只等单个微任务），彻底免疫 `crypto.subtle` / 文件 I/O 等宏任务带来的非确定性。
- 采用经典无状态模型检验 DFS（维护 `worklist: number[][]` 决策前缀栈）：当 `ready.length > 1` 时按前缀选择并在新分支点把其余 `alt` 推入栈，保证穷举每一条可达交错路径。

### 3.3 高速重置与硬崩溃模型

- **SQLite `SAVEPOINT` 复用**：每个场景只初始化一次迁移与种子数据，每条调度路径外包裹 `SAVEPOINT sched` → `ROLLBACK TO sched; RELEASE sched`，将单次调度开销降低 100 倍以上。
- **真实硬崩溃模型**：模拟 Worker 进程被杀 / Isolate 驱逐——在关键 DB 操作 `k = 1..N` 之前将崩溃 Worker 的 Promise 永久挂起（**不执行 `finally` 块**），随后放行并发请求或重试请求，逐一检验每个断点的可恢复性。

### 3.4 常见金融/并发不变量清单

按需映射为真实表查询断言（每一步执行后 + 终态都检查）：

1. **守恒律（Conservation）**：`available + held + spent === initial` 且无负值。
2. **账本一致性（LedgerIntegrity）**：追加式流水表汇总与当前余额视图严格一致。
3. **单次扣费/幂等性（SingleCharge / Idempotency）**：同一业务键跨所有并发与重试至多结算一次，唯一索引行 ≤ 1。
4. **无未付泄密（NoUnpaidDisclosure）**：返回完整付费数据前，对应账户必须已进入 `spent` 终态；预览模式返回行数不得越界。
5. **静默无泄漏预占（NoLeakedHoldsAtQuiescence）**：全部正常请求结束（或崩溃后重试完成）时，`held === 0`。
6. **租户/归属隔离（OwnerIsolation）**：非归属账号永不获得结果、永不预占、永不扣费。

## 4. 生成 Skill 必备要素（`.agents/skills/<area>/SKILL.md`）

- YAML frontmatter：`name: <area>`（严禁 `verify` 或 `verify-` 前缀）与明确触发 `description`。
- **Properties verified**：每条不变量用一句话说清「承诺什么」+「破了会怎样伤害用户」。
- **Tool choice and why**：说明所选工具与原因。
- **Run the check**：一条可复制执行的命令与退出码含义（`0` 全过、`1` 发现违例、`2` 运行器错误）。
- **Bounds, assumptions, and what is NOT covered**：诚实交代并发上限、崩溃模型与未覆盖区域。
- **Findings / Status**：记录当前提交上的真实运行结果；有违例时用通俗中文/英文写出最短反例步骤。
- **Coverage record & sync commit**：逐文件列出受保护的源码与迁移路径，并写入标准格式：
  ```markdown
  **Sync commit**: `<short-sha>`
  ```
  同时写明：只有确认新增的关键 SQL/状态变更已被校验器覆盖并在新提交重跑后，才允许推进 `Sync commit`。
- **Maintenance**：指向 `/maintain-formal-verification-skill` 与 `verify-kit.mjs check-drift`。

## 5. 强制故障注入自证（Able to fail）

1. 在干净 HEAD 跑校验器，记录基线结果（全过，或仅在待报告的真实发现上失败）。
2. 用带 `trap 'git checkout -- <file>' EXIT` 的临时脚本，在受保护的真实源码中注入一个典型并发/幂等/释放缺陷（例如把幂等 `taskKey` 改为随机值、注释掉 `release`、放宽归属校验）。
3. 重跑校验器，**必须**在数秒内以退出码 `1` 捕获违例并打印精确步骤反例。
4. 确认源码已完整还原（`git diff` 为空），再跑一次校验器证明回到基线状态。
