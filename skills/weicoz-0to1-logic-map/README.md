# weicoz-0to1-logic-map

0→1 系列 AI 编程防改坏逻辑地图系统（V1.0，隶属 `weicoz-0to1-*` 套件）：用 6 层 9 类编号索引与改前 4 问影响面门禁，解决 Vibe Coding “修一个 Bug 炸三个旧功能”的回归顽疾。

## 核心能力

- **6 层 9 类确定性图谱**：统一使用 `CAP`、`PAGE`、`UI`、`ACT`、`FLOW`、`API`、`STORE`、`RULE`、`TEST` 九类编号，串联产品能力、页面交互、后端存储与不可破坏的业务/风控硬约束；
- **规则必读化**：通过 `render` 生成紧凑的 `docs/logic-map/INDEX.md`，挂入 `AGENTS.md` / `CLAUDE.md` 必读指针，避免 AI 忽略架构约束；
- **零依赖确定性 CLI**：提供 `init`、`validate`、`impact`、`render` 四个子命令，自动检测重复 ID、悬空引用、自环及未挂 `RULE`/`TEST` 的裸奔节点，并按 BFS 输出上下游波及面与改前 4 问清单。

## 文件结构

- `SKILL.md`：三段强制闭环工作流、6 层 9 类规范与改前 4 问门禁。
- `references/node-schema-and-workflow.md`：`map.json` 字段契约、常见建模范式（如付款/登录/核心转化链路）与维护反模式。
- `scripts/logic_map.mjs`：零依赖 Node ESM 脚本（`init` / `validate` / `impact` / `render`）。
- `scripts/logic_map.test.mjs`：单元测试与 CLI 端到端测试。

## 快速使用

```bash
node scripts/logic_map.mjs init --dir /path/to/project --project demo-app
node scripts/logic_map.mjs validate --dir /path/to/project --strict-exit --human
node scripts/logic_map.mjs impact --dir /path/to/project --node FLOW-001 --human
node scripts/logic_map.mjs render --dir /path/to/project
```

## 运行测试

```bash
node --test scripts/logic_map.test.mjs
```
