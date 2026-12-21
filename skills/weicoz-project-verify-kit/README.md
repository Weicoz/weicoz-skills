# weicoz-project-verify-kit

为任意代码库快速搭建、验证并持续维护两套项目级验证 Skill（落盘在目标仓 `.agents/skills/`）：

1. **UI / 应用验收 Skill（`.agents/skills/verify/`）**：隔离启动、只读健康检查（`doctor`）、双视口/多主题真实浏览器或 CLI 驱动取证（前后截图、ARIA 快照、样式/溢出指标与副作用核对）、按进程组安全清理，以及四段式功能图谱。
2. **核心协议形式化校验 Skill（`.agents/skills/<area>/`）**：针对并发抢占、幂等扣费、崩溃恢复或核心计算不变量，构建直接运行在真实代码与内存数据库上的有界穷举模型校验器（零外部 JVM/TLA+/Lean 依赖、零模型漂移），通过临时故障注入证明可捕获真实缺陷，并用 `Sync commit` 追踪代码漂移。

## 为什么做成「全局搭建器 + 项目级产物」

| 层级 | 职责 | 变化频率 |
| --- | --- | --- |
| 全局 Skill（本仓库） | 沉淀搭建规范、蓝图模板、通用勘察/校验/漂移检测脚本 | 跨项目稳定复用 |
| 项目级 Skill（目标仓 `.agents/skills/`） | 固化该项目的启动命令、隔离配置、`data-testid` 功能地图、真实表结构与业务不变量 | 随目标仓代码同仓演进 |

## 目录结构

```text
skills/weicoz-project-verify-kit/
├── SKILL.md                                 # Agent 执行入口（v1.0.0）
├── README.md                                # 人类与开源使用手册（本文件）
├── references/
│   ├── ui-verify-blueprint.md               # 轨道 A：项目级 verify 蓝图与功能图谱契约
│   └── formal-protocol-blueprint.md         # 轨道 B：源码级并发/崩溃形式化校验蓝图
└── scripts/
    ├── verify-kit.mjs                       # 零依赖 CLI：inspect / validate / check-drift
    └── tests/
        └── verify-kit.test.mjs              # 自动化单元测试（node:test）
```

## 内置脚本命令

环境要求：Node.js `>= 20`（纯标准库，无第三方依赖）。

```bash
# 1. 只读勘察目标仓（技术栈、测试框架、高危状态机候选、可用形式化工具）
node skills/weicoz-project-verify-kit/scripts/verify-kit.mjs inspect --repo /path/to/repo

# 2. 校验目标仓生成的 .agents/skills/ 结构、frontmatter、功能图谱与路径合规
node skills/weicoz-project-verify-kit/scripts/verify-kit.mjs validate --repo /path/to/repo

# 3. 检查形式化验证 Skill 覆盖的源码自 Sync commit 以来是否发生漂移
node skills/weicoz-project-verify-kit/scripts/verify-kit.mjs check-drift \
  --skill /path/to/repo/.agents/skills/<area>/SKILL.md \
  --repo /path/to/repo

# 4. 运行本 Skill 自身单元测试
node --test skills/weicoz-project-verify-kit/scripts/tests/verify-kit.test.mjs
```

## 跨 Harness 兼容性

本 Skill 与其生成的 `.agents/skills/` 产物遵循开放 Agent Skill 规范，支持 Antigravity、Claude Code、Codex、DSH 与 Kimi Code。不修改目标仓的 `CLAUDE.md` 或 `AGENTS.md`，避免破坏宿主或框架原有治理规则。
