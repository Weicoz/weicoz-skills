# `e7ctl` 子命令路由、环境变量、常用命令与变更记录

当需要查阅 `e7ctl` 全部 41 个子命令分类、门禁子命令（含 `post-gate`）参数与退出码契约、引擎发现顺序、环境变量清单、常用 PowerShell 命令模板或历史版本变更时按需读取本文档。

## 1. `e7ctl` 41 个子命令路由

默认直接调用 `e7ctl <子命令>`；兼容旧入口 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机写操作子命令默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行实机动作。

| 分类 | 子命令（`e7ctl`） | 职责说明 |
| :--- | :--- | :--- |
| 资产与环境体检（2） | `paths` / `driver-status` | 查看 `e7-ops-engine` 生效资产路径（`--redact` 脱敏）、规则真源与已装 extras；脱敏探测 AES、Fribbels、ADB、MuMu `nemu_ipc` 就绪态 |
| 抓包与外部联动（2） | `capture` / `sync-aes` | Windows `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码（含 `--dynamic-wait`、`--min-heroes`、`--expect-lv90-ids` 门禁）；按 `AccountProfile` 同步 AES 自动整理参数 |
| 离线规则与核账（5） | `analyze` / `eval` / `mod` / `audit` / `ledger-audit` | 全简体中文账号体检与重铸清单；`+0~+15` 双轨止损与 K1–K8 评估；变换石双表潜能分析；背包旧 `+15` 与好胚结构审计；纯标准库离线只读核账（重铸精髓路由/双项卸装费/神器吃卡与 EXP/养成素材） |
| 配装审核与落盘核验（5） | `regear-plan` / `regear-report` / `regear-lint` / `verify-live-apply` / `post-gate` | 声明式多波次配装编排；15 项机械硬门禁与交互式 HTML 报告（`--artifacts-plan` 联动一手神器机制）；L1–L6 交付物离线只读 Lint（支持 `--emit-receipt`）；实机落盘六维抓包回读核验（支持 `--emit-receipt`）；**B1 声明式收尾门禁流水线与不可篡改 `gate_receipt.json` 签发/验签器** |
| 装备实机流水线（7） | `lock` / `dispose` / `clean-bag` / `clean-vault` / `smart-clean` / `find-bag` / `vault-move` | 按 ID 与 `--auto-i8` 自动上锁/解锁；整理模式精准出售/萃取；纯 ADB/`nemu_ipc` 快速清仓；Lock-Guard + 系统快速选择多波清包；背包内置筛选；保管箱批量取出（`<=20`） |
| 强化敲铁重铸换装（6） | `select-batch` / `batch-enhance` / `craft` / `reforge` / `equip` / `apply-mod` | 批量强化选装与 5 重门禁状态机；钢铁工坊 10 连敲铁/炼金塔炼制；无损重铸 5 重门禁；零金币全自动换装（`--only` 补穿）；变换石 6 重门禁打石 |
| 刷本探查活动巡检与团战（10） | `expedition` / `advent` / `dim-explore` / `artina-blacksmith` / `delegate` / `blessing-assign` / `gvg-defense` / `gvg-attack` / `daily-audit` / `shop-audit` | 远征像素极速轮转（单房硬锁、天空石禁、动态体力 floor）；降临编队/情报采录/试阵；次元探查 1–5 阶高速全自动（`MAX_AUTO_STAGE=5` 硬锁，见 `DIM_EXPLORE_SOP.md`）；阿蒂娜铁匠之路零 Token 引擎；通用原生托管；星座祝福 6×5 塞槽；团战防御与出刀；按子区服重置点日清；商店清点与批准式购买 |
| 自愈故障与核验（4） | `recover` / `faults` / `inspect` / `fact-check` | 23 态分级重登自愈（桌面拉起、强更零副作用 Fail-Closed、每 180s 连线守候、可选 `--local-ai-diag`）；统一故障单去重/脱敏管理；纯只读实屏巡检；STOVE 官方主源攻略核验 |
| 外部工具与攻略 | MCP `autoepicseven` / `fribbels`、`weicoz-game-guide` | 长时间挂机走 AutoEpicSeven；原生 `backend.jar` 全员重配走 Fribbels；版本/卡池/副本攻略经官方主源与活跃站交叉核实 |

## 2. 核心门禁子命令参数与退出码契约

### 2.1 `e7ctl post-gate`（统一收尾门禁与不可篡改 `gate_receipt.json` 签发/验签器）

- **三种运行模式（通过参数切换，均为离线只读校验 + 隔离运行态回执落盘）**：
  1. **列出规则（`--list-rules`）**：配合 `--tier fast|full` 与 `--json-out` 导出已注册的 B1 声明式规则清单（共 11 条：`fast` 10 条 + `full` 1 条 P2）。
  2. **执行收尾门禁（默认）**：
     - 档位：`--tier fast|full`（默认 `fast`，`<3s` 快检；`full` 追加 `POST-E7-REPO-DIRTY-001` P2 工作树提示）。
     - 校验目标（至少传一项）：`--plan-dir <dir>`（编排 L1–L6 `regear-lint`）、`--manifest` + `--pre-raw` + `--post-raw`（三参必须同时传入，编排 `verify-live-apply`）、`--repo-dir <dir>`（绑定 `HEAD SHA` 并检测 Windows 分支前缀大小写冲突）、`--artifact <path>`（可重复，纳入隐私扫描与 SHA-256 绑定，缺失即 Fail-Closed P0）。
     - 透传控制：`--skip-phase3-s0`（透传至 `verify-live-apply`）、`--skip-node-check`（透传至 `regear-lint`）、`--strict-exit`（存在任意 P0/P1 返回 `1`；仅 P2 告警仍返回 `0`）、`--json-out`。
     - 回执落盘：`--emit-receipt [AUTO_OR_PATH]`（默认 `auto` 写入隔离运行态目录，**不入 Git**；路径优先级 `E7_GATE_RECEIPT_DIR` → Windows `%LOCALAPPDATA%/e7-ops-engine/receipts` → POSIX `~/.local/state/e7-ops-engine/receipts`）、`--no-receipt`（跳过落盘）、`--receipt-out <path>`（严禁 `autosave.json`，默认拒写 Git 工作树内）、`--allow-in-repo-receipt`（仅限隔离测试）。
  3. **验签回执（`--verify-receipt <receipt.json>`）**：可选搭配 `--repo-dir <dir>`、`--expected-head-sha <sha>`、`--artifact <path>`（可重复，断言必选产物已被覆盖）与 `--json-out`。
- **精确退出码契约**：
  - `0`：门禁通过 / 仅 P2 告警 / 验签通过；
  - `1`：传入 `--strict-exit` 且存在任意 P0/P1 阻断项；
  - `2`：参数错误（缺校验目标、实机三参不全、非法 `--tier`）、目标不可读或回执写入路径违规（`autosave.json` 或 Git 工作树内）；
  - `11`（`RECEIPT_MISSING`）：回执文件不存在；
  - `12`（`ARTIFACT_HASH_MISMATCH`）：产物缺失、内容 SHA-256 篡改或必选产物未被回执覆盖；
  - `13`（`HEAD_SHA_STALE`）：回执 `head_sha` 与 `--expected-head-sha` 或仓库当前 `HEAD` 不一致；
  - `14`（`RECEIPT_GATE_NOT_GREEN`）：回执非绿（`ok != true` / `exit_code != 0` / 存在 P0 或 P1）；
  - `15`（`RECEIPT_TAMPERED`）：回执 JSON 损坏、缺必填字段、`receipt_sha256` 自校验失败、Schema/类型非法或空壳回执。

### 2.2 `e7ctl regear-lint`（L1–L6 交付物离线只读 Lint）

- **参数清单**：`--dir <plan_dir>`（自动发现交付物目录全部核心文件）或按需显式指定 `--base` / `--plan` / `--raw` / `--summary` / `--audit` / `--ledger-audit` / `--artifacts-plan` / `--strategy-md` / `--growth-md` / `--hero-research` / `--manifest` / `--html` / `--policy` / `--rationales` / `--vault-preview`；控制项 `--out-json <path>`（禁写 `autosave.json`）、`--emit-receipt [AUTO_OR_PATH]`（可选落盘不可篡改回执至隔离运行态目录）、`--skip-node-check`、`--strict-exit`、`--json-out`。
- **退出码契约**：`0` 通过；`1` 传 `--strict-exit` 存在 P0/P1，或空目录/15 项输入全未解析命中 `NO_DELIVERABLES_RESOLVED`（强制返回 `1`）；`2` 缺参、路径不存在或 `--out-json` 指向 `autosave.json`。

### 2.3 `e7ctl verify-live-apply`（实机落盘六维抓包回读核验）

- **参数清单**：必填 `--manifest` / `--pre-raw` / `--post-raw`；可选 `--plan`、`--policy`、`--pve-protected`、`--skip-phase3-s0`（跳过 Phase 3 并反向强断言神器与 `limitBreak` 零变更）、`--out-json <path>`（禁写 `autosave.json`）、`--emit-receipt [AUTO_OR_PATH]`（可选落盘回执）、`--strict-exit`、`--json-out`。输出 `retry_only_heroes` / `retry_only_arg` 供 `e7ctl equip --only` 补穿。
- **退出码契约**：`0` 通过；`1` 传 `--strict-exit` 存在任意 P0/P1 缺失或偏差；`2` 缺必填参数、路径/JSON 非法或 `--out-json` 指向 `autosave.json`。

### 2.4 `e7ctl regear-report --artifacts-plan`（15 项机审 + 一手神器机制联动）

- 传入 `--artifacts-plan <artifacts_plan.json>` 启用一手神器机制真源（每 `+3` 级跳 1 阶、三层属性与有效暴率折算、0% 触发与同池减伤拦截）；搭配 `--strict-exit` 在存在任意 P0/P1 时返回 `1`。

### 2.5 已注册 `POST-E7-*` 规则速查表

<!-- rule-index: readonly -->
| Rule ID | 触发阶段 | 级别 | 档位 | 门禁命令 |
| :--- | :--- | :---: | :---: | :--- |
| `POST-E7-001` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-002` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-003` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-004` | `pre_handoff` | P1 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-005` | `pre_handoff` | P1 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-006` | `post_live_apply` | P0 | `fast` | `e7ctl post-gate --manifest <m> --pre-raw <pre> --post-raw <post> --strict-exit` |
| `POST-E7-008` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --plan-dir <dir> --strict-exit` |
| `POST-E7-PRIV-001` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --plan-dir <dir> --artifact <f> --strict-exit` |
| `POST-E7-GIT-CASE-001` | `pre_commit` | P0 | `fast` | `e7ctl post-gate --repo-dir <repo> --strict-exit` |
| `POST-E7-ARTIFACT-HASH-001` | `pre_handoff` | P0 | `fast` | `e7ctl post-gate --artifact <f> --strict-exit` |
| `POST-E7-REPO-DIRTY-001` | `pre_handoff` | P2 | `full` | `e7ctl post-gate --tier full --repo-dir <repo>` |

## 3. 发现顺序与环境变量（零硬编码）

`scripts/e7_cli.py` 按以下顺序自动定位 `e7ctl`（命中即止，全部缺失时输出安装指引并返回退出码 `127`）：

1. `E7_CTL_BIN`（显式指定 `e7ctl` 路径）
2. 系统 `PATH` 中的 `e7ctl`（推荐：`uv tool install -e /path/to/e7-ops-engine`）
3. `E7_OPS_ENGINE_DIR/.venv/Scripts/e7ctl.exe`（POSIX 为 `.venv/bin/e7ctl`）
4. `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`

全部环境变量模板维护于仓库根 `.env.example`：
- **引擎发现、门禁回执与故障钩子**：`E7_CTL_BIN`、`E7_OPS_ENGINE_DIR`、`E7_GATE_RECEIPT_DIR`（回执隔离落盘目录，默认运行态目录不入 Git）、`E7_DISABLE_AUTO_FAULT_LOG`
- **资产与规则覆盖**：`E7_GEAR_RULES_PATH`、`E7_BLESSING_ICONS_DIR`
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

# 配装编排、15 项机审、统一 post-gate 门禁、回执验签与落盘回读
e7ctl regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --artifacts-plan "<artifacts_plan.json>" --out-html "<review.html>" --strict-exit
e7ctl regear-lint --dir "<plan_dir>" --raw "<raw.json>" --base "<base.json>" --plan "<plan.json>" --emit-receipt --strict-exit
e7ctl post-gate --tier fast --plan-dir "<plan_dir>" --repo-dir "<repo_dir>" --strict-exit
e7ctl post-gate --tier fast --manifest "<live_manifest.json>" --pre-raw "<pre_export.json>" --post-raw "<post_export.json>" --skip-phase3-s0 --strict-exit
e7ctl post-gate --verify-receipt "<gate_receipt.json>" --repo-dir "<repo_dir>" --json-out
e7ctl post-gate --list-rules --json-out
e7ctl equip --base "<base.json>" --plan "<plan.json>" --raw-export "<raw.json>" --checkpoint "<ckpt.json>" --dry-run
e7ctl verify-live-apply --manifest "<live_manifest.json>" --pre-raw "<pre_export.json>" --post-raw "<post_export.json>" --plan "<plan.json>" --skip-phase3-s0 --emit-receipt --strict-exit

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

- **v2.3.3（41 子命令 `post-gate` 回执契约同步与文字清单精简）**：同步 `e7-ops-engine` 第 41 个子命令 `e7ctl post-gate`（`--tier fast|full`、`--list-rules`、`--emit-receipt`/`--no-receipt`/`--receipt-out`、`--verify-receipt` 与退出码 `0/1/2/11..15`）及 `regear-lint` / `verify-live-apply` 的 `--emit-receipt` 回执支持；新增环境变量 `E7_GATE_RECEIPT_DIR`；裁剪已被代码门禁接管的冗长文字核对清单，收口为 1 行 CLI 门禁入口 + `POST-E7-*` 只读 Rule-ID 速查表 + C 类人工主观红线。
- **v2.3.2（40 子命令与 L1–L6/实机回读门禁契约同步）**：对齐 40 个 `e7ctl` 子命令全量路由（补齐 `regear-lint`、`verify-live-apply`、`smart-clean`、`artina-blacksmith`、`gvg-attack` 与 `regear-report --artifacts-plan`）。
- **v2.3.1（入口瘦身与按需拆分）**：精简 `SKILL.md` 的 L1 `description` 与正文体积，将全量路由、环境变量与速查迁入本文档。
- **v2.3.0（次元探查 SOP 沉淀）**：新增 `references/DIM_EXPLORE_SOP.md` 与红线 #21。
- **v2.2.0（Origin 8.8 日/周/双周/月常 SOP 沉淀）**：新增 `references/daily-weekly-routine-sop.md` 与红线 #20。
- **v2.1.0（全账号一体化养成/神器/总账 SOP 沉淀）**：新增 `hero-roster-skill-sop.md`、`artifact-powder-sop.md`、`cost-materials-ledger-sop.md`。
- **v2.0.0（引擎解耦与旧资产清零）**：全部重型脚本、规则真源与资产迁至独立工程仓 `e7-ops-engine`（`e7ctl`），本仓保留薄转发桩与 SOP 文档。
