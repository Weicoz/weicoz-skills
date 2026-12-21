# 轨道 A 蓝图：项目级 UI / 应用验收 Skill（`.agents/skills/verify/`）

本文档定义在任意目标仓落地 `.agents/skills/verify/` 的标准架构、驱动脚本设计、功能图谱契约与自证门槛。

## 1. 目录结构

```text
<repo>/.agents/skills/verify/
├── SKILL.md                 # frontmatter: name: verify + 六大标准章节
├── scripts/
│   └── verify-app.mjs       # 可执行隔离驱动：launch / doctor / drive / cleanup
└── features/
    ├── README.md            # 前置条件、驱动约定、取证标准与功能索引
    ├── <feature-1>.md       # 严格 4 个 H2
    ├── <feature-2>.md
    └── ...                  # 建议覆盖 3–5 个核心用户旅程
```

## 2. `SKILL.md` 必填章节

YAML frontmatter 必须包含 `name: verify` 与明确描述（点名应用名、交互面与何时触发），**不得**写 `disable-model-invocation: true`。正文必须包含以下六节（全部填真实命令与路径，零占位符）：

1. **Launch**：从空数据目录达到可用状态的完整命令（含资产复制、建库/迁移、种子数据）、就绪判据（不仅是端口监听，而是首页 HTTP 200 且前端水合/健康检查完成）、隔离机制说明。
2. **Doctor**：一条只读自检命令，回答「这个实例值得驱动吗」——进程存活、端口归属、当前 `git HEAD` 与启动版本一致、核心构建产物/字体/接口可访问。
3. **Drive**：真实调用命令与目标仓稳定选择器（优先 `data-testid`、ARIA role/name、路由路径，禁用脆弱坐标与 DOM 下标），以及如何衔接仓库已有 E2E 套件。
4. **Evidence**：证据落盘目录（必须在仓库外，如 `/tmp/<app>-verify-proof-<run-id>`）与交付内容：操作前截图、操作后截图、结果页 ARIA 快照、计算样式/水平溢出/字体加载 JSON，以及副作用核对（真实下载文件大小与文件名、数据库回读、URL/存储状态）。明示本地替身（stand-in）桩化的外部边界，不得将桩化路径报为生产已验证。
5. **Cleanup**：仅终止本次 `launch` 记录的进程组（`PGID`），确认端口关闭、清理 `/tmp` 下的 PID/日志临时文件；**绝对保留**证据目录。严禁按进程名 `pkill`/`killall`。
6. **Helpers**：列出随 Skill 分发的可执行脚本与完整调用方式，并指向 `/maintain-verification-skill`。

## 3. 隔离驱动脚本关键工程模式

### 3.1 零冲突隔离启动

- 绑定 `127.0.0.1` + 临时端口 `0`（由 OS 分配）或独立随机端口；
- 独立临时数据目录 / 内存持久化模式（不读写开发者 `.dev.vars` 或日常本地库）；
- 关闭遥测与外部埋点（如浏览器 `addInitScript` 禁用第三方分析脚本）；
- `spawn(..., { detached: true })` 建立独立进程组，将 `{ runId, pid, pgid, port, url, gitSha, logFile }` 写入临时状态文件；
- 退出前按 `-pgid` 发送 `SIGTERM`，超时 3 秒再 `SIGKILL`，最后 TCP 探针确认端口已释放。

### 3.2 零外部加载器自包含

如果目标仓的业务代码使用无扩展名 TypeScript 导入（如 `import ... from './money'`），独立 `.mjs` 驱动脚本不要直接导入这些 `.ts` 源码，改用小型内联或 JSON 夹具数据，确保 `node .agents/skills/verify/scripts/verify-app.mjs` 在标准运行时上零额外参数直接运行。

### 3.3 视口与主题矩阵

Web 应用驱动建议默认支持：
- `--viewport desktop|phone|both`（桌面 `1440×900`、手机 `390×844`）
- `--scheme light|dark|both`
- 每轮自动采集：`overflowPx = scrollWidth - clientWidth`、`document.fonts` 已加载字体集合、关键弹窗/按钮几何防重叠断言。

## 4. 功能图谱契约（`features/*.md`）

每份功能文件以 `# <功能名>` 和一段用户视角概述开头，随后**按顺序严格使用 4 个 H2**：

```markdown
# <Feature Title>

One paragraph describing the user-visible behavior and outcome.

## Sub-features
- `<id>` one-line behavior description.

## How to get to it (user POV)
- Concrete UI entry point, URL, shortcut, or CLI invocation.

## Driving it with <harness>
Preconditions:
- Instance passes `doctor --run <run-id>`.

- **<Step name>.** Exact literal command + observable result.

## Gotchas
- Real traps discovered from the codebase (hydration wait, hidden mobile controls, stubbed boundaries).
```

## 5. 交付前必做端到端自证

使用带 `trap` 兜底清理的命令跑完整链路一次：

1. `launch --run selfproof`
2. `doctor --run selfproof`（退出码 `0`）
3. `drive --run selfproof --feature <top-feature> --out /tmp/<app>-selfproof-out`（退出码 `0`）
4. `cleanup --run selfproof`（退出码 `0`，确认 `portClosed: true`）
5. 列出 `/tmp/<app>-selfproof-out/<top-feature>/` 确认 `proof.json`、前后截图与 ARIA 快照在清理后依然完整存在。
