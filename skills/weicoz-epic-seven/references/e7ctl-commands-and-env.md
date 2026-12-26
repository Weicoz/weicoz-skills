# `e7ctl` 子命令路由、环境变量、常用命令与变更记录

当需要查阅 `e7ctl` 全部 40 个子命令分类、门禁子命令参数与退出码契约、引擎发现顺序、环境变量清单、常用 PowerShell 命令模板或历史版本变更时按需读取本文档。

## 1. `e7ctl` 40 个子命令路由

默认直接调用 `e7ctl <子命令>`；兼容旧入口 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机写操作子命令默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行实机动作。

| 分类 | 子命令（`e7ctl`） | 职责说明 |
| :--- | :--- | :--- |
| 资产与环境体检（2） | `paths` / `driver-status` | 查看 `e7-ops-engine` 生效资产路径（`--redact` 脱敏）、规则真源与已装 extras；脱敏探测 AES、Fribbels、ADB、MuMu `nemu_ipc` 就绪态 |
| 抓包与外部联动（2） | `capture` / `sync-aes` | Windows `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码（含 `--dynamic-wait` 动态就绪早停、`--min-heroes`、`--expect-lv90-ids` 门禁）；按 `AccountProfile` 同步 AES 自动整理参数 |
| 离线规则与核账（5） | `analyze` / `eval` / `mod` / `audit` / `ledger-audit` | 全简体中文账号体检与重铸清单；`+0~+15` 双轨止损与 K1–K8 评估；变换石双表潜能分析；背包旧 `+15` 与好胚结构审计；纯标准库离线只读核账（重铸精髓路由/双项卸装费/神器吃卡与 EXP/养成素材） |
| 配装审核与落盘核验（4） | `regear-plan` / `regear-report` / `regear-lint` / `verify-live-apply` | 声明式多波次配装与 Phase B 6×5 实战套装优先编排；15 项机械硬门禁与交互式 HTML 报告（支持 `--artifacts-plan` 启用一手神器机制折算与拦截）；L1–L6 六维配装交付物离线只读 Lint 门禁；实机落盘后全量抓包六维确定性核验（导出漏穿 `retry_only_heroes`） |
| 装备实机流水线（7） | `lock` / `dispose` / `clean-bag` / `clean-vault` / `smart-clean` / `find-bag` / `vault-move` | 按 ID 与 `--auto-i8` 自动上锁/解锁；整理模式精准出售/萃取（8.0s 结算轮询）；纯 ADB/`nemu_ipc` 快速清仓与计数对账；Lock-Guard + 系统快速选择强对账多波清包；背包内置筛选；保管箱批量取出（`<=20`） |
| 强化敲铁重铸换装（6） | `select-batch` / `batch-enhance` / `craft` / `reforge` / `equip` / `apply-mod` | 批量强化选装与 5 重门禁逐阶段状态机；钢铁工坊 10 连敲铁/炼金塔定向炼制；无损重铸 5 重门禁；零金币全自动换装（支持 `--only` 补穿）；变换石 6 重门禁打石 |
| 刷本探查活动巡检与团战（10） | `expedition` / `advent` / `dim-explore` / `artina-blacksmith` / `delegate` / `blessing-assign` / `gvg-defense` / `gvg-attack` / `daily-audit` / `shop-audit` | 远征像素极速轮转（单房硬锁、天空石禁、动态体力 floor 门禁）；降临编队/情报采录/试阵；次元探查 1–5 阶跨号高速全自动（`MAX_AUTO_STAGE=5` 硬锁，见 `DIM_EXPLORE_SOP.md`）；阿蒂娜的铁匠之路零 Token 全自动引擎；通用原生托管；星座祝福 6×5 塞槽；团战防御编队与三层核验；骑士团团战出刀自动化与断线续战恢复；按所属子区服重置点日清；商店清点与批准式购买 |
| 自愈故障与核验（4） | `recover` / `faults` / `inspect` / `fact-check` | 23 态分级重登自愈（含桌面脱离拉起、强更零副作用 Fail-Closed、每 180s 连线守候与可选 `--local-ai-diag`）；统一故障单去重/脱敏管理；纯只读实屏巡检；STOVE 官方主源攻略核验 |
| 外部工具与攻略 | MCP `autoepicseven` / `fribbels`、`weicoz-game-guide` | 长时间挂机走 AutoEpicSeven；原生 `backend.jar` 全员重配走 Fribbels；版本/卡池/副本攻略经官方主源与活跃站交叉核实 |

## 2. 核心门禁子命令参数与退出码契约

以下三个离线只读门禁子命令（均默认 0 实机点击）共同构成「交付前机审 → 交付物全目录 Lint → 实机落盘抓包回读」三段确定性闭环：

### 2.1 `e7ctl regear-lint`（L1–L6 六维配装交付物离线只读 Lint）

- **参数清单**：
  - 输入定位：`--dir <plan_dir>`（自动发现交付物目录内 `plan_summary.json`、`REGEAR_AUDIT*.json`、`LEDGER_AUDIT*.json`、`artifacts_plan.json`、`REGEAR_STRATEGY*.md`、`HERO_GROWTH_PLAN*.md`、`hero_research.json`、`live_execution_manifest*.json`、`REGEAR_REVIEW*.html`、`policy.json`、`rationales*.json`、`vault_preview_summary*.json`）；亦支持按需显式指定单文件路径 `--base`、`--plan`、`--raw`、`--summary`、`--audit`、`--ledger-audit`、`--artifacts-plan`、`--strategy-md`、`--growth-md`、`--hero-research`、`--manifest`、`--html`、`--policy`、`--rationales`、`--vault-preview`。
  - 控制与输出：`--out-json <lint_report.json>`（**严禁指向 `autosave.json`**）、`--skip-node-check`（跳过 HTML 内联 `<script>` 的 `node --check` 校验）、`--strict-exit`（存在任意 P0/P1 返回退出码 `1`）、`--json-out`（仅输出结构化 JSON）。
- **六维检查范围（L1–L6）**：
  - `L1` 单源派生与跨文件一致性（Step 6、双项卸装费、背包/保管箱/重铸、禁旧版残留、禁洗白 `audit_gate.ok`）；
  - `L2` 8 维非零面板、有效暴率断暴与 `_eff_base` 单边白字污染守卫；
  - `L3` 一手神器机制违规拦截、S0 吃卡不溢出、`safe_free_fodders ∩ assigned = ∅` 与 PvE16 神器 0 拆动；
  - `L4` 负向回退、零暴禁爆伤/暴击套、纯非攻禁穿透套、RAW 同名多体已穿保护与 `vault_preview` 0 冲突；
  - `L5` 英雄升星花与同族抵花（不吃唯一/6★ 本体）、4★/5★ 6 觉符文与催化定额算术校验；
  - `L6` HTML 内联 JS `node --check`、神器列渲染、全目录零隐私扫描与 Phase 1/2 实机清单交接链拓扑序。
- **退出码契约（Fail-Closed）**：
  - `0`：校验通过（或未传 `--strict-exit` 且非空目录）；
  - `1`：门禁拦截——传入 `--strict-exit` 且存在 P0/P1，**或空目录/15 项输入全部未解析命中 `NO_DELIVERABLES_RESOLVED`（即便未传 `--strict-exit` 也强制返回 `1`，拒绝空跑 PASS）**；
  - `2`：参数/路径/安全错误——未传 `--dir` 且未传任何交付物路径、指定的 `--dir` 或任一显式文件路径不存在/读取失败，或 `--out-json` 文件名为 `autosave.json`。

### 2.2 `e7ctl verify-live-apply`（实机落盘后全量抓包六维确定性核验）

- **参数清单**：
  - 必填输入：`--manifest <live_manifest.json>`、`--pre-raw <pre_export.json>`、`--post-raw <post_export.json>`；
  - 可选输入：`--plan <plan.json>`（额外校验留用槽位未被意外篡改）、`--policy <policy.json>`（自动读取 `pve_protected`）、`--pve-protected <heroes_or_json>`（逗号分隔或 JSON 路径）；
  - 控制与输出：`--skip-phase3-s0`（跳过 Phase 3 S0 执行并反向强断言神器总数与全部 `limitBreak` 0 变更、0 缺失、0 知识罐）、`--out-json <verify_report.json>`（**严禁指向 `autosave.json`**）、`--strict-exit`（存在任意 P0/P1 返回退出码 `1`）、`--json-out`（仅输出结构化 JSON）。
- **六维核验与补穿输出**：
  - 覆盖 Phase 1 装备槽位逐槽核验、Phase 2 神器换装（精确 ID + `+0/LB0` 改前无主闲置副本容差 + 原持有者释放与第三方未误拆）、Phase 3 S0 突破（或 `--skip-phase3-s0` 反向强断言）、Phase 4 Lv90 重铸完好性、Phase 5 成长星级/刻印/技能与受保护同族 6★/唯一本体完好性、PvE16 锁 100% 一致性；
  - 输出 `retry_only_heroes` 与逗号拼接字段 `retry_only_arg`，可直接回传 `e7ctl equip --only "<retry_only_arg>"` 精确补穿漏槽。
- **退出码契约（Fail-Closed）**：
  - `0`：全部六维核验通过（或未传 `--strict-exit`）；
  - `1`：传入 `--strict-exit` 且存在任意 P0/P1 缺失或偏差；
  - `2`：缺少 `--manifest` / `--pre-raw` / `--post-raw` 任一必填参数、任一指定路径不存在或 JSON 非法，或 `--out-json` 文件名为 `autosave.json`。

### 2.3 `e7ctl regear-report --artifacts-plan`（15 项机审 + 一手神器机制联动）

- 传入可选参数 `--artifacts-plan <artifacts_plan.json>` 后自动启用一手神器机制真源（每 `+3` 级跳 1 阶成长、静态/条件/全队三层属性折算、有效暴率校准与 0% 触发/全队减伤同池重叠违规拦截）；
- 搭配 `--strict-exit` 时，存在任意 P0/P1 违规返回退出码 `1`。

## 3. 发现顺序与环境变量（零硬编码）

`scripts/e7_cli.py` 按以下顺序自动定位 `e7ctl`（命中即止，全部缺失时输出安装指引并返回退出码 `127`）：

1. `E7_CTL_BIN`（显式指定 `e7ctl` 路径）
2. 系统 `PATH` 中的 `e7ctl`（推荐：`uv tool install -e /path/to/e7-ops-engine`）
3. `E7_OPS_ENGINE_DIR/.venv/Scripts/e7ctl.exe`（POSIX 为 `.venv/bin/e7ctl`）
4. `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`

全部环境变量模板维护于仓库根 `.env.example`：
- **引擎发现与故障钩子**：`E7_CTL_BIN`、`E7_OPS_ENGINE_DIR`、`E7_DISABLE_AUTO_FAULT_LOG`
- **资产与规则覆盖**：`E7_GEAR_RULES_PATH`、`E7_BLESSING_ICONS_DIR`（留空默认加载 `e7-ops-engine` 内置资产）
- **外部工具与抓包**：`E7_AES_DIR`、`E7_AES_CTL`、`E7_AES_API_URL`、`E7_AES_API_TOKEN`、`E7_AES_CONFIG`、`E7_AES_CONFIG_JSON`、`E7_FRIBBELS_CTL`、`E7_FRIBBELS_DIR`、`E7_FRIBBELS_API_URL`、`E7_EXPORT_JSON`、`E7_PKTMON_COMP_ID`、`E7_HTTP_PROXY`
- **模拟器、网络与诊断**：`E7_ADB_PATH`、`E7_ADB_SERIAL`、`E7_NEMU_FOLDER`、`E7_NEMU_INSTANCE_ID`、`E7_CAPTURE_BACKEND`、`E7_TOUCH_BACKEND`、`E7_NEMU_ROTATE_TOUCH`、`E7_PACKAGE_NAME`、`E7_ANDROID_PACKAGE`、`E7_CONNECTIVITY_PROBE_URL`、`E7_PROXY_URL`、`E7_LOG_DIR`、`E7_FAULT_DIR`、`LOCAL_AI_SUITE_URL`、`LOCAL_AI_SUITE_TOKEN`、`LOCAL_AI_SUITE_TIMEOUT`

## 4. 常用命令速查

```powershell
# 资产与环境体检（兼容写法：python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>）
e7ctl paths --redact --json-out
e7ctl driver-status --json-out

# 抓包、同步与离线评估
e7ctl sync-aes --json "<export.json>" --dry-run
e7ctl capture --comp-id <ID> --out "<export.json>" --min-heroes 100
e7ctl analyze --json "<export.json>"
e7ctl eval --single "lv=85 rank=紫 enh=9 set=暴击套 gear=项链 main=暴击伤害% subs=速度:12:4,攻击%:7:1,生命%:6:1"
e7ctl mod --json "<export.json>"
e7ctl audit --json "<export.json>"
e7ctl ledger-audit --raw "<raw.json>" --plan "<plan.json>" --artifacts-plan "<artifacts_plan.json>" --strict-exit

# 多波次配装编排、15 项机械审核、L1–L6 交付 Lint、换装与落盘六维回读
e7ctl regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --artifacts-plan "<artifacts_plan.json>" --out-html "<review.html>" --strict-exit
e7ctl regear-lint --dir "<plan_dir>" --raw "<raw.json>" --base "<base.json>" --plan "<plan.json>" --out-json "<lint_report.json>" --strict-exit
e7ctl equip --base "<base.json>" --plan "<plan.json>" --raw-export "<raw.json>" --checkpoint "<ckpt.json>" --dry-run
e7ctl verify-live-apply --manifest "<live_manifest.json>" --pre-raw "<pre_export.json>" --post-raw "<post_export.json>" --plan "<plan.json>" --skip-phase3-s0 --out-json "<verify_report.json>" --strict-exit

# 装备操作与刷本/活动/团战/自愈/故障单（实机写操作默认 --dry-run）
e7ctl lock --export "<export.json>" --auto-i8 --dry-run
e7ctl smart-clean --export "<export.json>" --dry-run --json-out
e7ctl dispose --action extract --ids "<id1,id2>" --export "<export.json>" --dry-run
e7ctl batch-enhance --registry "<batch_registry.json>" --stage mid_late --dry-run
e7ctl reforge --export "<export.json>" --dry-run
e7ctl expedition --bosses all --levels 1,2,3 --max-runs 30 --dry-run
e7ctl dim-explore --mode status --json-out
e7ctl dim-explore --mode farm --max-stage 5 --auto-upgrade --route-profile fast --max-runs 5 --max-steps 260 --dry-run --json-out
e7ctl artina-blacksmith --dry-run --json-out
e7ctl gvg-attack --plan-json "<gvg_plan.json>" --dry-run --json-out
e7ctl recover --target expedition_map --wait-reconnect --dry-run --json-out
e7ctl faults list --status OPEN --json-out
e7ctl inspect --all --dry-run
e7ctl fact-check --mode banner --stove-id 10773265 --hero "<HeroName>" --single-official --strict-exit
```

## 5. 变更记录

- **v2.3.2（40 子命令与 L1–L6/实机回读门禁契约同步）**：对齐 `e7-ops-engine` 40 个 `e7ctl` 子命令全量路由（补齐 `regear-lint`、`verify-live-apply`、`smart-clean`、`artina-blacksmith`、`gvg-attack` 与 `regear-report --artifacts-plan`）；沉淀 `regear-lint` / `verify-live-apply` 精确参数、Fail-Closed 退出码（`0/1/2` 与 `--out-json` 禁写 `autosave.json`）及一手神器机制自动化校验入口；将交付前 L1–L6 自检与实机落盘六维抓包回读核验统一指向代码门禁。

- **v2.3.1（入口瘦身与按需拆分）**：精简 `SKILL.md` 的 L1 `description` 与正文体积（`<= 400c` / `<= 16KB`），将 `e7ctl` 35 子命令路由表、环境变量全表、PowerShell 速查与历史变更迁入 `references/e7ctl-commands-and-env.md`，全部 21 条红线、6 步流水线与 11 份 `references/` 索引完整保留。
- **v2.3.0（次元探查跨账号通用与高速通关 SOP 沉淀）**：新增 `references/DIM_EXPLORE_SOP.md`，完整沉淀「次元探查（星之旅程·归途）」1–5 阶自动边界与 6–10 阶手控速查、4 条换号高速通关命令与红线 #21。
- **v2.2.0（Origin 8.8 日常/周常/双周/月常与运行护栏 SOP 沉淀）**：新增 `references/daily-weekly-routine-sop.md` 与红线 #20。
- **v2.1.0（全账号一体化养成/神器/总账 SOP 沉淀）**：新增 `hero-roster-skill-sop.md`、`artifact-powder-sop.md`、`cost-materials-ledger-sop.md`，升级 `regear-review-checklist.md` 与红线 #16–#19。
- **v2.0.0（Phase 4–5 引擎解耦与旧资产清零）**：全部重型脚本、规则真源、策略模板与图标资产迁至独立工程仓 `e7-ops-engine`（统一 CLI `e7ctl`），本仓仅保留薄转发桩 `scripts/e7_cli.py` 与规则/SOP 文档（历史 v1.x 摘要见 `README.md`）。
