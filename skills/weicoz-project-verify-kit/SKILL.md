---
name: weicoz-project-verify-kit
version: 1.0.0
description: >
  为任意项目搭建可重复执行的「项目级双验证脚手架」：轨道 A 生成隔离可自证的 UI/应用验收 Skill（`.agents/skills/verify/`，含隔离启动、doctor、双视口截图与 ARIA 取证、按 PGID 清理及四段式功能图谱），轨道 B 生成高危状态机/账本/并发协议的源码级形式化校验 Skill（`.agents/skills/<area>/`，零外部工具依赖的确定性 DFS 交错 + 硬崩溃重放校验器、不变量门禁、故障注入自证与 Sync commit 漂移追踪）。凡用户要求给项目建立验证 Skill、补齐端到端验收脚手架、给核心并发/扣费/状态机做形式化校验，或把「UI 验收 + 形式化校验」沉淀到新项目时使用。
whenToUse: 当用户要为当前代码库搭建项目级自动化验收 Skill（verify）与/或核心协议形式化校验 Skill，要求隔离运行、真实取证、故障注入自证且不污染 CLAUDE.md/AGENTS.md 时使用。
---

# 项目级双验证脚手架搭建（weicoz-project-verify-kit）v1.0.0

在目标仓库的 `.agents/skills/` 下落地两套互相补位的项目级验证能力：

- **轨道 A（`.agents/skills/verify/`）**：模拟真实用户的隔离运行驱动 + 功能图谱，证明界面、排版、交互与端到端副作用有效。
- **轨道 B（`.agents/skills/<area>/`）**：针对「出错代价最高、普通单测最难触达」的并发/崩溃/状态机/金融账本逻辑，直接挂载真实代码做有界穷举校验，并记录 `Sync commit` 追踪代码漂移。

> **职责边界**：通用验收三档/双路核查约定归 `weicoz-verify`；若目标采用 TLA+ 或 Lean 4 建模，可视化与反例图委派 `statechart`；本 Skill 负责把目标项目的专属驱动、功能图谱与源码级协议校验落盘并自证。

## 硬护栏（不得违背）

1. **零侵入治理文件**：不得修改目标仓的 `CLAUDE.md` 或 `AGENTS.md`（若需纳入现有规范由用户自行决定）。
2. **发现即发现（Findings stay findings）**：形式化校验在当前代码上检出真实违例时，原样报告最小反例并保留该失败用例；未经用户明确要求，不得修改业务代码，严禁弱化不变量凑绿灯。
3. **强制双自证**：
   - 未实际跑通 `launch → doctor → drive → cleanup` 且确认证据留存的 `verify` Skill 只是草稿，不得交付。
   - 未通过「临时注入真实代码故障 → 校验器捕获违例 → 回滚源码回归基线」的形式化 Skill 只是草稿，不得交付。
4. **跨 Harness 统一目录**：统一落盘在目标仓 `.agents/skills/`（兼容 Antigravity、Codex、Claude Code、DSH、Kimi Code）。形式化 Skill 必须以业务域命名（如 `credit-ledger-protocol`、`order-state-machine`），不得使用 `verify` 或 `verify-` 前缀。
5. **零硬编码路径与凭据**：生成的脚本与文档不得写入宿主机绝对用户名路径、私有 IP、端口或明文密钥；运行时路径通过环境变量或 `PATH` 解析。

## 五步执行流程

### 第 1 步：只读勘察目标仓（不要问能从代码读到的事）

先运行只读勘察脚本，盘点技术栈、测试工具、已有项目 Skill、可用形式化工具及高危状态机候选文件：

```bash
node <本 skill 目录>/scripts/verify-kit.mjs inspect --repo <目标仓路径>
```

> 查找 `<本 skill 目录>`：优先 `~/.agents/skill-tiers/library/weicoz-project-verify-kit`，回退 `~/.agents/skills/weicoz-project-verify-kit`。

根据输出决定落地组合：
- 有 UI / CLI / HTTP 面向用户交互面 → 启用 **轨道 A**。
- 有资金、额度、锁、队列、幂等重试、并发抢占或严苛解析不变量 → 启用 **轨道 B**。
- 两者皆有 → 先落地并自证轨道 A，再落地并自证轨道 B（单目标聚焦最强风险点，次优目标在交付时作为第二候选给出）。

### 第 2 步：落地轨道 A — `.agents/skills/verify/`

完整阅读 [`references/ui-verify-blueprint.md`](references/ui-verify-blueprint.md) 后再编写，确保生成产物包含：

1. `.agents/skills/verify/SKILL.md`：含完整 YAML frontmatter（`name: verify` + 明确触发描述）及 `Launch`、`Doctor`、`Drive`、`Evidence`、`Cleanup`、`Helpers` 六节，无任何占位符。
2. 可执行驱动脚本（如 `.agents/skills/verify/scripts/verify-app.mjs`，`chmod +x`）：
   - `launch --run <id>`：隔离临时端口（`--port 0`）与独立数据目录，等待真实就绪（不仅是端口开放，还需核心路由 200 与前端水合/健康探针通过），记录 `pid`/`pgid`/`port`/`gitSha`。
   - `doctor --run <id>`：只读核验进程存活、端口归属、`git HEAD` 与启动时一致、核心资源正常。
   - `drive --run <id> --feature <slug> --out <仓外目录>`：走真实用户路径（`data-testid` / ARIA role，禁内部 setter），留存操作前后截图、ARIA 快照、计算样式/溢出指标与真实副作用（下载文件/落库回读）。
   - `cleanup --run <id>`：仅按记录的 `pgid` 回收本次启动的进程组，严禁 `pkill`/`killall`，且**绝不删除** `<out>` 证据目录。
3. `.agents/skills/verify/features/`：包含 `README.md` 索引与 3–5 个核心功能图谱，每份图谱严格采用 4 个 H2：`Sub-features`、`How to get to it (user POV)`、`Driving it with <harness>`、`Gotchas`。

### 第 3 步：落地轨道 B — `.agents/skills/<area>/`

完整阅读 [`references/formal-protocol-blueprint.md`](references/formal-protocol-blueprint.md) 后再编写：

1. **选最强目标**：找「出错直接伤用户（扣费、数据丢失、权限越界、假通过）且普通单测测不到并发/崩溃时序」的模块。
2. **按问题与环境选工具**：
   - 并发交错 / 崩溃恢复且目标仓用 Node/TS/Python/Go 等自带内存 SQLite/可拦截边界 → 优先**源码级有界穷举校验器**（确定性停泊调度器 DFS 穷举全部可行交错 + 每一步硬崩溃重放 + DB `SAVEPOINT` 复用），零外部工具链、零模型漂移、数秒级可复跑。
   - 纯设计期多节点分布式协议或需要状态图给业务方审阅 → 选 TLA+，并在生成 Skill 中指明用 `/statechart` 解读结果（只按名引用，不复制 `/statechart` 内部路径与参数）。
3. **写全覆盖记录与 `Sync commit`**：在 `.agents/skills/<area>/SKILL.md` 用一句话说清每条不变量与破坏后果，明示有界范围与未覆盖边界，列出全部覆盖文件/函数并记录当前确认的 `**Sync commit**: \`<short-sha>\``。

### 第 4 步：强制双自证

- **轨道 A 自证**：真实执行一次 `launch` → `doctor` → `drive`（至少 1 个完整功能，覆盖目标视口）→ `cleanup` → 确认端口已关闭且仓外证据目录内 `proof.json` 与截图完整留存。
- **轨道 B 自证**：
  1. 在干净代码上跑一遍全量校验，记录通过场景数、探索路径/状态数，以及任何真实检出的违例。
  2. 用带 `trap` 回滚保护的临时故障注入（如删去冲突约束、把幂等键改为随机值、去掉释放调用），证明校验器在真实代码上直接报 FAIL 并打印准确反例步骤。
  3. 回滚故障注入（确认 `git diff` 归零），重跑校验确认回到基线结果。
- **仓库检查**：运行目标仓自身的 `lint` 与 `typecheck`，确保新增脚本 0 错误 0 警告。

### 第 5 步：结构校验与维护闭环

运行本 Skill 自带的结构校验与漂移检查脚本：

```bash
node <本 skill 目录>/scripts/verify-kit.mjs validate --repo <目标仓路径>
node <本 skill 目录>/scripts/verify-kit.mjs check-drift --skill <目标仓>/.agents/skills/<area>/SKILL.md --repo <目标仓路径>
```

交付汇报必须包含：
- 生成文件清单与一键运行命令；
- 轨道 A 自证证据路径、未覆盖的外部/生产边界；
- 轨道 B 选型依据、校验边界、调度路径与状态数、故障注入捕获记录，以及任何真实发现（含最短反例步骤）；
- 候选第二形式化目标（若有接近项）；
- 后续维护入口：UI 变更后跑 `/maintain-verification-skill`，协议代码变更后先跑 `check-drift` 再用 `/maintain-formal-verification-skill` 对齐并推进 `Sync commit`。
