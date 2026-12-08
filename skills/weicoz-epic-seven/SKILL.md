---
name: weicoz-epic-seven
version: 1.2.0
description: >-
  《第七史诗》（Epic Seven）国际服统一规则真源、配装分析、强化止损、安全清包与 AES/Fribbels 统一驱动入口：
  以 references/gear_rules.json 为单一规则真源并配套 golden_cases.json 跨仓回归夹具，支持 pktmon 代理兼容抓包、
  全中文账号体检与 AccountProfile 成长自适应、+0/+3/+6/+9/+12 双轨强化止损与 K1–K8 跨界保底、
  sync-aes 安全同步自动整理参数、driver-status 脱敏体检、纯 ADB 安全清仓及权威攻略交叉核实。
  用于处理《第七史诗》刷本前参数同步、抓包采数、账号诊断、装备强化决策、清包清仓、敲铁重铸与配装协作。
---

# 《第七史诗》统一操作与配装决策 SOP（v1.2.0）

一句话：本 Skill 以 `references/gear_rules.json`（规则 `v2.2`）为唯一规则真源（`E7_GEAR_RULES_PATH` 可覆盖），统一驱动本机抓包、体检、强化止损、清包与 `AutoEpicSeven` / `Fribbels` 协作；完整人类手册见同目录 [`README.md`](./README.md)。

## 0. 能力矩阵与统一驱动路由

| 需求类型 | 执行入口 | 说明 |
| :--- | :--- | :--- |
| 单一规则真源与跨仓夹具 | `references/gear_rules.json` + `scripts/golden_cases.json` | 规则 `v2.2`：外置全部 ES/GS 权重、套装、11 协同簇、双轨阈值（含 `+9` 非鞋 `>=12` 速、Lv88 单固 `+0` 拦截）、K1–K8（同步享稀缺宽容）、双表上级变换石 `mod_gem`（`reforged`/`unreforged` 1–6 跳）与三档自动整理参数；`gear_eval.load_gear_rules()` 供下游零耦合复用 |
| 统一驱动环境体检 | `scripts/e7_cli.py driver-status` | 脱敏探测 `gear_rules.json`、AutoEpicSeven、Fribbels、ADB、MuMu 12 `nemu_ipc` 与 Pillow 就绪状态 |
| 刷本前同步 AES 安全整理参数 | `scripts/e7_cli.py sync-aes` | 按 `AccountProfile` 阶段生成 `Combat.Combat.RepeatCombat*` JSON；兼容真实两段 `task/data` API 响应并自动透传 `AES_LOCAL_API_TOKEN`；默认 `--dry-run`，`--apply` 经 `E7_AES_CTL` / `E7_AES_API_URL` 推送 |
| 实时抓包导全量 JSON | `scripts/e7_cli.py capture` | Windows 内置 `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码，兼容虚拟网卡代理且零 Npcap；补齐 `set_might`→`FervorSet`、`set_weak`→`WeakeningSet` |
| 全中文账号体检与重铸清单 | `scripts/e7_cli.py analyze` | 全简体中文英雄/套装诊断、一速上限、闲置极品与统一口径重铸清单（`estimate_reforged_lv90` + `AccountProfile` 零差异对齐 Fribbels），划出 PvE 保护名单 |
| `+0~+15` 强化止损与 K1–K8 保底 | `scripts/e7_cli.py eval` | 批量复用 `evaluate_batch()`（位掩码 + 查表 O(1) 协同匹配）与 `AccountProfile` 校准、Lv85+15 重铸后评估、变换石潜能与稀缺保护，或 `--single [--stage early\|mid_late\|endgame]` 单件评估；细则见 `references/enhance-rules.md` |
| 属性变换石潜能与 Top 改词条清单 | `scripts/e7_cli.py mod` | 区分 Lv90 重铸档与 Lv88/Lv85 未重铸档（均值 0.50、1–6 跳），严守禁洗速度、套装核心定位、扣源词条净收益门槛、已改装重洗门槛与 **库存预留底线 `min_reserve`**（默认留 2、速度留 3，严禁清零），联动 `fribbels_optimize(use_substat_mods=True)` |
| 背包旧 `+15` 与好胚结构审计 | `scripts/e7_cli.py audit` | Lv90 重铸预估、K8 `+15` 保底、`<=Lv84` 旧装全覆盖、`locked`/`l` 锁保护、UI 碰撞告警、未知新套装兜底与 `herodata.json` 时效提醒 |
| 背包 / 装备保管箱安全清仓 | `scripts/e7_cli.py clean-bag` / `clean-vault` | 支持 MuMu 12 `nemu_ipc` 共享内存截屏（自动降级 `adb_stream` → `adb_pull`）+ `mCurrentFocus`/`mFocusedApp` 前台校验 + `1280x720` 校验 + 蓝光页签/保管箱视觉熔断 + 复选框二次回读 + `--confirm-xy` 范围校验 + `--stage` 动态读真源，默认 `--dry-run`；清包前须先锁紫+0 绿灯/稀缺边缘/未知新套（详见 `references/invariants-proof-report.md` I8） |
| 基准、属性测试与形式化证明 | `scripts/bench_e7.py` / `test_properties.py` / `verify_invariants.py` | 1,897 件实盘与截屏基准；18 类历史 Bug 属性测试（纯标准库确定性 RNG+缩减器）；I1–I14 隐式不变量形式化验证，报告见 `references/invariants-proof-report.md` |
| 挂机刷本 / 全员原生配装 | MCP `autoepicseven` / `fribbels`（或 `E7_AES_CTL` / `E7_FRIBBELS_CTL`） | 长时间无人值守刷本走 AutoEpicSeven；原生 `backend.jar` 全员零冲突重配走 Fribbels |
| 版本、卡池、副本与资源攻略 | `weicoz-game-guide` + 账号实况交叉分析 | 须经官方主源 + 1–2 个活跃权威攻略站交叉核实并结合当前账号实况输出结论 |

## 1. 端到端 6 步实战闭环

1. **开刷前同步整理参数**：用 `sync-aes` 按当前 `AccountProfile` 同步安全 `RepeatCombat*` 参数（先 `--dry-run` 再 `--apply`）。
2. **刷本/买装后全量抓包**：游戏内打开一次装备保管箱，再执行 `capture` 获取含仓库的 100% 全量实时导出。
3. **分层审计与授权清仓**：先跑 `audit` / `eval` 区分底层垃圾（授权后快速选择一键清）与高分争议件（先锁救回/边界件，再列明细获授权后逐件核对四元组清理），回收强化粉/金币/炼制核心。
4. **先强现有高优库存胚**：优先强化库存中高优 `+0` 赌速胚、绿灯红胚与绿灯半成品，强化途中用 `eval --single` 即时止损。
5. **按短板敲铁、炼制与重铸**：按账号稀缺套与短板部位顺序集中敲铁、炼制并重铸优质 `Lv85+15`。
6. **终版导出与零冲突重配**：重抓一份含保管箱的终版全量导出，经 `fribbels` MCP 原生优化器全员零冲突重配并同步账号状态文档。

## 2. 环境变量约定（全部外置，零硬编码）

模板见仓库根 `.env.example`：
- **规则与驱动**：`E7_GEAR_RULES_PATH`（覆盖规则 JSON）、`E7_AES_CTL` / `E7_AES_API_URL` / `E7_AES_CONFIG` / `E7_AES_API_TOKEN`、`E7_FRIBBELS_CTL`
- **抓包与分析**：`E7_FRIBBELS_DIR`、`E7_EXPORT_JSON`、`E7_PKTMON_COMP_ID`、`E7_FRIBBELS_API_URL`
- **ADB、截屏与日志**：`E7_ADB_PATH`、`E7_ADB_SERIAL`、`E7_NEMU_FOLDER`（MuMu 12 目录）、`E7_NEMU_INSTANCE_ID`（默认 `0`）、`E7_CAPTURE_BACKEND`（`auto|nemu_ipc|adb_stream|adb_pull`）、`E7_PACKAGE_NAME`（默认 `com.stove.epic7.google`）、`E7_LOG_DIR`

## 3. 常用命令速查

```powershell
$CLI = "<skill-dir>\scripts\e7_cli.py"
python "$CLI" driver-status
python "$CLI" sync-aes --json "<export.json>" --dry-run
python "$CLI" capture --comp-id <ID> --out "<export.json>"
python "$CLI" analyze --json "<export.json>"
python "$CLI" eval --json "<export.json>"
python "$CLI" eval --single "lv=85 rank=紫 enh=9 set=暴击套 gear=项链 main=暴击伤害% subs=速度:12:4,攻击%:7:1,生命%:6:1"
python "$CLI" mod --json "<export.json>"
python "$CLI" audit --json "<export.json>"
python "$CLI" clean-bag --dry-run
python "$CLI" clean-vault --dry-run
```

## 4. 核心红线（不可违背）

1. **先列明细表、获用户明确授权后再萃取/出售**：任何涉及装备萃取或出售的实机操作（**包括 1 件金丝雀测试装、快速选择清理或按表批清**），动手前必须先向用户展示完整装备明细确认表（套装、部位、等级强化、品质、主属性、全部副属性、估 ES/GS、判定原因与动作），必须拿到用户明确授权后才可执行萃取/出售；未获授权严禁删除任何装备。
2. **实机批量操作前必须单件垃圾装金丝雀验证并沉淀回 Skill**：任何实机批量装备脚本（清包/萃取/出售/强化/敲铁/重铸）在正式放量执行前，必须先挑 1 件 100% 无争议底层垃圾装（经第 1 条获授权）做端到端金丝雀实测（校准按钮坐标 → 四元组 OCR 核对 → 二次确认弹窗 OCR 核对 → 完成后库存/结果回读），确认无偏移无异常并将修正坐标与流程沉淀回 Skill 后，才允许批量执行。
3. **绝不用旧导出档冒充当前现状**：动手分析前核对导出时间，过期先用 `capture` 重抓（含打开一次保管箱）。
4. **全简体中文输出**：英雄名、套装名、部位名与属性名一律使用官方简体中文名，未知新套装保留提示不误杀。
5. **PvP / PvE 双栖兼得与防拆装铁律**：严禁拆现役 PvP 主力装备给 PvE 工具人；纯 PvE 角色优先穿背包二档闲置装（详见 `references/pve-safety.md`）；英雄升级、点技能与拆穿装方案动手前须获用户确认。
6. **纯 ADB + 本地 OCR 与多重安全熔断**：MuMu 操作严禁跨页盲点与主会话堆大图；`clean-bag`/`clean-vault` 默认 `--dry-run`，强制校验 `1280x720` 与 `Pillow` fail-closed，未传 `--confirm-xy` 停在二次确认弹窗；绝不取消保护异界传说装。
7. **攻略必须权威交叉核实 + 结合账号实况**：须引用官方主源 + 1–2 个活跃权威站标注来源与日期（禁用停更站 `epic7x.com`），结合玩家实时导出/实屏数据输出个体化决策。
