---
name: weicoz-azur-promilia-homestead
version: 2.0.0
description: >-
  《蓝色星原：旅谣》（AzurPromilia）家园劳作管理与奇波牧场重配 SOP、公测 1.0.0.30 实机校准红线与 ap-ops-engine（apctl homestead）统一入口。
  全部 100x 确定性 ZNCC+OCR 视觉解析、公测 1.0.0.30 坐标表、高速实机驱动、精确匈牙利配队求解器、默认槽位模板与无隐私 UI 模板库已迁至独立工程仓 ap-ops-engine，由 apctl homestead 统一提供 7 个子命令（preflight、scan、parse、plan、apply、verify、bench）；
  本 Skill 保留标准 5 步作业流、9 工种真值、最省喂食箱与牧场去童工满编原则、公测 1.0.0.30 实机校准红线与纯标准库薄转发桩 scripts/homestead.py（零第三方依赖，原样透传参数与退出码）。
  用于新奇波入库、家园升级/新开建筑或野外矿点、或奇波餐桌（喂食箱）耗粮过快需要重新推算最省资源、利益最大化配队时复用；
  日常收菜与星赐委托委派 weicoz-azur-promilia-daily。
---

# 《蓝色星原：旅谣》家园重配与优化 SOP（v2.0.0）

全部 100× 视觉解析、公测 1.0.0.30 坐标表、高速实机驱动、精确匈牙利配队求解器、默认槽位模板与无隐私 UI 模板库已迁至独立工程仓 **`ap-ops-engine`**（统一 CLI：`apctl homestead`）。本 Skill 仅保留纯标准库薄转发桩 `scripts/homestead.py`（零第三方依赖）与精炼操作 SOP、公测 1.0.0.30 实机校准红线；历史重型脚本已彻底迁出清理。完整人类手册见 [`README.md`](./README.md)。

## 0. 发现顺序与环境变量（零硬编码）

`scripts/homestead.py` 按以下优先级定位 `apctl` 并透传全部参数至 `apctl homestead ...`（命中即止，全部缺失时输出安装指引并返回退出码 `127`）：

1. 环境变量 `AP_OPS_ENGINE_BIN`（显式指定 `apctl` 可执行路径或命令名）
2. 系统 `PATH` 中的 `apctl`（推荐：`uv tool install -e "/path/to/ap-ops-engine[vision]"`）
3. `AP_OPS_ENGINE_DIR/.venv/Scripts/apctl.exe`（POSIX 为 `.venv/bin/apctl`）
4. `uv run --directory <AP_OPS_ENGINE_DIR> apctl`

全部环境变量模板维护于仓库根 [`.env.example`](../../.env.example)：
- **引擎与资产**：`AP_OPS_ENGINE_BIN`、`AP_OPS_ENGINE_DIR`、`AP_HOMESTEAD_CONFIG_PATH`（留空默认包内配置）、`AP_TEMPLATES_DIR`（留空默认包内模板库）
- **窗口、互斥与故障单**：`AZUR_PROMILIA_APP`（默认 `AzurPromilia`）、`OK_AP_LOG_PATH`（留空跳过）、`ORCA_CLI_COMMAND`（默认 `orca`）、`AP_EMULATOR_PROCESSES`、`AP_FAULT_DIR`、`AP_DISABLE_AUTO_FAULT_LOG`

## 1. 标准 5 步命令流（`apctl homestead` / 兼容薄桩 `scripts/homestead.py`）

默认直接调用 `apctl homestead <子命令>`；兼容旧入口 `python skills/weicoz-azur-promilia-homestead/scripts/homestead.py <子命令>` 原样透传全部参数、stdio 与退出码。游戏窗口须位于前台且停在「家园中枢」：

```powershell
# 兼容写法：$CLI = "skills\weicoz-azur-promilia-homestead\scripts\homestead.py"; python "$CLI" <子命令>

# 1) 预检游戏窗口几何、前台焦点、安卓模拟器互斥与可选 ok-ap 空闲态
apctl homestead preflight

# 2) 一键批扫家园总览 + 1..N 号小屋并 100x ZNCC+OCR 本地解析（亦支持对已有 manifest.json 离线 parse）
apctl homestead scan --out-dir .\run --max-cabins 6 --auto-parse
apctl homestead parse --manifest .\run\manifest.json --out-roster .\run\roster.json --out-report .\run\parse_report.json --review-dir .\run\review_crops

# 3) 检查 run\parse_report.json：仅当 needs_review_count > 0 时，人工或只读子代理复核 run\review_crops\ 单格小图并补齐对应格

# 4) 精确匈牙利算法 + 实时在牧余量守卫推算最优方案（推荐传入 --live-ranch-count 或 --ranch-shot 防溢出）
apctl homestead plan --roster .\run\roster.json --out .\run\plan.json --markdown .\run\plan.md --live-ranch-count 18
# 可选覆盖槽位配置：--config <custom_homestead_config.json>（未传时注入 BUILDING_SLOTS_DEFAULT_UNCONFIRMED 告警）

# 5) 严格 4 阶段安全执行（默认 --dry-run 0 点击；建议先 --canary 单件验证，确认后 --execute 并 verify 回读）
apctl homestead apply --plan .\run\plan.json --offline
apctl homestead apply --plan .\run\plan.json --execute --canary
apctl homestead apply --plan .\run\plan.json --execute
apctl homestead verify --out-dir .\run\verify

# 辅助体检：资产路径 / 速度与准确率基准 / 故障单查询
apctl paths --redact --json-out
apctl homestead bench --hi-dir <homestead_hi_dir> --ground-truth <roster_final.json>
apctl faults list --json-out
```

**`roster.json` 约定字段**：`cabin_rows`（每屋行数）与 `qibos[]`（`cabin`、`row`、`col`、`name`、`species`、`crown`: `gold/silver/bronze/none`、`stage`: `adult/baby/unknown`、`status`: `已派驻/放牧中/战斗小队/解谜小队/骑乘小队/空闲`、`stats` 9 工种数值、`pos_traits`、`neg_traits`、`needs_review`）。

## 2. 9 工种真值对照（右栏 `NUM` 从上到下固定顺序）

1. **火焰** = `fire`（燃火：烹饪锅、熔炉）
2. **爪印** = `handcraft`（手工：共鸣石台、装备/木雕加工；**极易与伐木混淆，调整后必核 `NUM` 栏**）
3. **木头** = `lumber`（伐木：林果园、锯木台）
4. **灰白岩峰/火花** = `element`（元素：元素祭坛、元素石炉、炼金台；**不是采矿**）
5. **绿芽** = `farming`（耕作：耕作小屋播种与收获）
6. **水滴** = `watering`（浇水：耕作小屋浇水）
7. **蓝晶矿** = `mining`（采矿：采石场、风铜矿场、野外矿点）
8. **紫猫/兔头** = `care`（照料：奇波牧场照料、投食点、孵化桩）
9. **铁砧** = `forging`（锻造：锻造铺）

- 数值右侧上升柱状图标 = 正面生产词条；交叉图标 = 负面词条（算法自动减分规避）；皇冠优先序 `金冠 > 银冠 > 铜冠 > 无冠`。

## 3. 核心优化原则

1. **劳作管理（最省喂食箱公式）**：
   - 刚需名额 = `家内矿场 + 野外矿点`（采矿）+ `伐木点数` + `元素祭坛数` + `耕作小屋数 × (2 耕作 + 1 浇水)` + `牧场照料(1) + 投食点 + 孵化桩` + 按需待命（1 燃火 + 1 手工 + 有锻造铺时 1 锻造）。
   - `工作台`（1 秒即时）不专配奇波；不塞满 `25/25` 防止低分奇波抢岗降速和额外耗粮。
   - **野外矿点坑点**：家内 `建筑管理` 不展示大世界野外矿点。执行后若家内矿场呈 `空闲中`，调高配置中的 `mines_outdoor` 重算补人。
2. **奇波牧场（满编去童工公式）**：
   - 放养槽位必须填满（牧场放养不额外消耗餐桌饱食度）；优先用高冠成年体替换无冠幼年体，并保住掉落品类与高价订单产出。
   - **实时在牧余量守卫**：使用 `plan` 时优先传入 `--live-ranch-count` 或 `--ranch-shot` 校验实时余量防溢出（`--ranch-shot` 缺失或不可读 Fail-Closed 中止）。
3. **严格 4 阶段安全执行顺序与必做核验**：
   - `apply` 固定顺序：**1) 牧场撤下 → 2) 劳作撤下 → 3) 劳作派驻 → 4) 牧场补入**，确保刚退出劳作的高冠成年体可直接补进牧场。
   - 每次 `--execute` 后必须运行 `verify`，确认所有持续产出建筑与 `耕作小屋` 均为 `工作中`、`家园中枢` 无 `未放养` 且 `NUM` 栏与 `plan.json` 的 `expected_num` 一致。

## 4. 公测 1.0.0.30 实机校准红线（不可违背）

1. **中枢三入口与卡片正文中心双向切换**：公测 1.0.0.30 实屏校准 `hub_dining (1415, 1010)`、`hub_ranch (1666, 1010)`、`hub_labor (1792, 1010)`；点击左上 `-` 角标无响应，**左侧卡片正文中心 `(CABIN_COL_CENTER_X[col], round(anchor_y + 70))` 才是「派驻/撤下」双向切换开关**（`-` 仅用于徽章检测与只读定位）。
2. **实机点击有界重试与翻页验号**：按 `cabin_total_rows` 动态计算滚底锚点；实机点击最多 1 次有界重试应对 Unity 动画落帧吞点击，超限立即 Fail-Closed；进场首屋与每次翻页均强制校验 `read_cabin_label()`，点击前硬拦截锁定小队（战斗/解谜/骑乘小队）与非法前态。
3. **备用战斗编队弹窗严禁点确认**：`phase4_ranch_add` 遇备用战斗编队确认弹窗时，自动点击「取消」跳过并记录 `skipped_combat_team_popup`，**严禁点击「确认」**拆散战斗编队。
4. **前台焦点进程校验与模拟器严格互斥**：Windows 拒绝后台强抢 3D 窗口焦点，须先由用户切至前台并核验进程名（阻断标题伪造）；遇 `window_not_focused` 立刻停止绝不盲目重试；检测到安卓模拟器或枚举失败一律 Fail-Closed 阻断（除非显式 `--allow-emulator-coexist`）。
5. **默认干跑、金丝雀校验与异常留证**：`apply` 默认 `--dry-run`（0 点击），`scan` / `verify` 支持 `--dry-run` 预演；大批量实操前先 `--canary` 验证首步帧差；异常自动登记脱敏故障单（`apctl faults`）并留存快照；严禁把整屏小屋截图直接塞进主上下文（仅复核 `review_crops/` 单格小图）。

## 5. 变更记录

- **v2.0.0（引擎解耦与薄转发桩瘦身）**：删除迁入 `ap-ops-engine` 的 6 个重型业务脚本与配置（`local_parser.py`、`optimize.py`、`coords.py`、`config.default.json`、`test_local_parser.py`、`test_optimize.py`），将 `scripts/homestead.py` 替换为纯标准库薄转发桩（透传至 `apctl homestead ...`），新增 `scripts/test_homestead_stub.py` 与面向人的 `README.md`，更新 `SKILL.md` 沉淀公测 1.0.0.30 实机校准红线并同步 `.env.example` 与仓根 `README.md`。
