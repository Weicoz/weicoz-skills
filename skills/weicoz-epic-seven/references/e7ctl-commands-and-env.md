# `e7ctl` 子命令路由、环境变量、常用命令与变更记录

当需要查阅 `e7ctl` 全部 35 个子命令分类、引擎发现顺序、环境变量清单、常用 PowerShell 命令模板或历史版本变更时按需读取本文档。

## 1. `e7ctl` 35 个子命令路由

默认直接调用 `e7ctl <子命令>`；兼容旧入口 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机写操作子命令默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行实机动作。

| 分类 | 子命令（`e7ctl`） | 职责说明 |
| :--- | :--- | :--- |
| 资产与环境体检 | `paths` / `driver-status` | 查看 `e7-ops-engine` 生效资产路径（`--redact` 脱敏）、规则真源与已装 extras；脱敏探测 AES、Fribbels、ADB、MuMu `nemu_ipc` 就绪态 |
| 抓包与外部联动 | `capture` / `sync-aes` | Windows `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码（含 `--min-heroes`、`--expect-lv90-ids` 门禁）；按 `AccountProfile` 同步 AES 自动整理参数 |
| 离线规则与配装 | `analyze` / `eval` / `mod` / `audit` / `ledger-audit` | 全简体中文账号体检与重铸清单；`+0~+15` 双轨止损与 K1–K8 评估；变换石双表潜能分析；背包旧 `+15` 与好胚结构审计；纯离线只读核账 |
| 多波次配装审核 | `regear-plan` / `regear-report` | 声明式多波次配装与 Phase B 6 座 30 槽实战套装优先编排；15 项确定性机械硬门禁（含 Check #15 防实用角色散件）与交互式 HTML 审核报告（`--strict-exit`） |
| 装备实机流水线 | `lock` / `dispose` / `clean-bag` / `clean-vault` / `find-bag` / `vault-move` | 按 ID 与 `--auto-i8` 自动上锁/解锁；整理模式精准出售/萃取（8.0s 结算轮询）；纯 ADB/`nemu_ipc` 快速清仓；背包内置筛选；保管箱批量取出（`<=20`） |
| 强化敲铁重铸换装 | `select-batch` / `batch-enhance` / `craft` / `reforge` / `equip` / `apply-mod` | 批量强化选装与 5 重门禁逐阶段状态机；钢铁工坊 10 连敲铁/炼金塔定向炼制；无损重铸 5 重门禁；零金币全自动换装；变换石 6 重门禁打石 |
| 刷本探查巡检与祝福 | `expedition` / `advent` / `dim-explore` / `delegate` / `blessing-assign` / `gvg-defense` / `daily-audit` / `shop-audit` | 远征像素极速轮转（单房只打 1 次四重硬锁、天空石永久硬禁、生命之叶 3 重硬锁）；降临编队/情报采录/试阵矩阵；次元探查 1–5 阶跨号高速全自动（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、自动升舰桥/研究，详见 `DIM_EXPLORE_SOP.md`）；通用原生托管；星座祝福 6×5 塞槽；团战防御编队；按所属子区服重置点日清；商店清点与批准式购买 |
| 自愈故障与核验 | `recover` / `faults` / `inspect` / `fact-check` | 15 态分级重登自愈（含桌面脱离拉起、强更零副作用 Fail-Closed、每 180s 连线守候与可选 `--local-ai-diag`）；统一故障单去重/脱敏管理；纯只读实屏巡检；STOVE 官方主源攻略核验 |
| 外部工具与攻略 | MCP `autoepicseven` / `fribbels`、`weicoz-game-guide` | 长时间挂机走 AutoEpicSeven；原生 `backend.jar` 全员重配走 Fribbels；版本/卡池/副本攻略经官方主源与活跃站交叉核实 |

## 2. 发现顺序与环境变量（零硬编码）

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

## 3. 常用命令速查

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

# 多波次配装编排、15 项机械审核与换装
e7ctl regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --out-html "<review.html>" --strict-exit
e7ctl equip --base "<base.json>" --plan "<plan.json>" --raw-export "<raw.json>" --checkpoint "<ckpt.json>" --dry-run

# 装备操作与刷本/自愈/故障单（实机写操作默认 --dry-run）
e7ctl lock --export "<export.json>" --auto-i8 --dry-run
e7ctl dispose --action extract --ids "<id1,id2>" --export "<export.json>" --dry-run
e7ctl batch-enhance --registry "<batch_registry.json>" --stage mid_late --dry-run
e7ctl reforge --export "<export.json>" --dry-run
e7ctl expedition --bosses all --levels 1,2,3 --max-runs 30 --dry-run
e7ctl dim-explore --mode status --json-out
e7ctl dim-explore --mode farm --max-stage 5 --auto-upgrade --route-profile fast --max-runs 5 --max-steps 260 --dry-run --json-out
e7ctl recover --target expedition_map --wait-reconnect --dry-run --json-out
e7ctl faults list --status OPEN --json-out
e7ctl inspect --all --dry-run
e7ctl fact-check --mode banner --stove-id 10773265 --hero "<HeroName>" --single-official --strict-exit
```

## 4. 变更记录

- **v2.3.1（入口瘦身与按需拆分）**：精简 `SKILL.md` 的 L1 `description` 与正文体积（`<= 400c` / `<= 16KB`），将 `e7ctl` 35 子命令路由表、环境变量全表、PowerShell 速查与历史变更迁入 `references/e7ctl-commands-and-env.md`，全部 21 条红线、6 步流水线与 11 份 `references/` 索引完整保留。
- **v2.3.0（次元探查跨账号通用与高速通关 SOP 沉淀）**：新增 `references/DIM_EXPLORE_SOP.md`，完整沉淀「次元探查（星之旅程·归途）」1–5 阶自动边界与 6–10 阶手控速查、4 条换号高速通关命令与红线 #21。
- **v2.2.0（Origin 8.8 日常/周常/双周/月常与运行护栏 SOP 沉淀）**：新增 `references/daily-weekly-routine-sop.md` 与红线 #20。
- **v2.1.0（全账号一体化养成/神器/总账 SOP 沉淀）**：新增 `hero-roster-skill-sop.md`、`artifact-powder-sop.md`、`cost-materials-ledger-sop.md`，升级 `regear-review-checklist.md` 与红线 #16–#19。
- **v2.0.0（Phase 4–5 引擎解耦与旧资产清零）**：全部重型脚本、规则真源、策略模板与图标资产迁至独立工程仓 `e7-ops-engine`（统一 CLI `e7ctl`），本仓仅保留薄转发桩 `scripts/e7_cli.py` 与规则/SOP 文档（历史 v1.x 摘要见 `README.md`）。
