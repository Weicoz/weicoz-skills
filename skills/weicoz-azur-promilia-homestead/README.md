# weicoz-azur-promilia-homestead：《蓝色星原：旅谣》家园重配 SOP 与 `ap-ops-engine` 入口（v2.0.0）

面向人类玩家与维护者的使用手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)）。

自 **v2.0.0** 起，《蓝色星原：旅谣》（AzurPromilia）家园的 100× 确定性视觉解析器（ZNCC + 本地 CPU OCR）、公测 1.0.0.30 实机坐标表、高速实机驱动、精确匈牙利配队求解器、默认槽位模板与无隐私 UI 模板库已整体迁移至独立工程仓 **`ap-ops-engine`**，由统一 CLI **`apctl homestead`** 对外提供服务。

本 Skill 聚焦三件事：
1. **标准 5 步重配作业流**：`preflight` 预检 → `scan` / `parse` 100× 本地解析 → 按需人工复核 `review_crops/` 单格小图 → `plan` 精确匈牙利算法与实时余量守卫推算 → `apply`（默认 `--dry-run` / `--canary` / `--execute`）+ `verify` 闭环回读。
2. **核心配队公式与公测 1.0.0.30 实机校准红线**：最省奇波餐桌（喂食箱）公式、牧场去童工满编原则、9 工种真值顺序、4 阶段安全执行顺序以及公测 1.0.0.30 实机交互约束。
3. **纯标准库兼容转发桩**：`scripts/homestead.py` 为 ~140 行纯 Python 标准库薄转发桩（零第三方依赖），将旧命令原样透传至 `apctl homestead ...` 并保留退出码与 stdio；历史 6 个重型业务脚本与旧单测已清理，由 `scripts/test_homestead_stub.py` 验证转发桩契约。

---

## 一、架构与仓间分工

```text
┌─────────────────────────────────────────────────┐
│  weicoz-skills / weicoz-azur-promilia-homestead │
│  - SKILL.md / README.md (5 步 SOP 与实机红线)    │
│  - scripts/homestead.py (纯标准库薄转发桩)       │
└────────────────────────┬────────────────────────┘
                         │ 透传 argv / stdio / 退出码
                         ▼
┌─────────────────────────────────────────────────────────────┐
│  ap-ops-engine (独立工程仓，CLI: apctl homestead，7 个子命令) │
│  - assets/ : 默认槽位模板与无隐私 UI 模板库                  │
│  - rules/  : 精确匈牙利配队求解器 + 实时在牧余量守卫          │
│  - vision/ : 100x ZNCC + Fail-Closed 单例 FastOcrEngine     │
│  - ui/     : 公测 1.0.0.30 验证坐标表与 HomesteadFastDriver  │
│  - driver/ : Win32 内存抓屏 / orca 回退 / 双守卫 / 故障单     │
│  - flows/  : preflight / scan / parse / plan / apply /      │
│              verify / bench                                 │
└─────────────────────────────────────────────────────────────┘
```

---

## 二、安装 `ap-ops-engine` 与 `homestead.py` 发现顺序

### 1. 安装方式

离线配队求解（`plan`）与路径/故障单核验仅需 Python 3.10+ 标准库；家园扫描、100× 视觉解析与实机闭环（`scan` / `parse` / `apply` / `verify` / `bench`）需安装 `[vision]` 可选依赖：

```powershell
# 方式 A（推荐）：以 editable tool 安装 apctl 到系统 PATH（含视觉 OCR 后端）
uv tool install -e "/path/to/ap-ops-engine[vision]"

# 方式 B：在 ap-ops-engine 仓库内同步独立 .venv 并配置目录环境变量
uv --directory /path/to/ap-ops-engine sync --extra vision
$env:AP_OPS_ENGINE_DIR = "/path/to/ap-ops-engine"

# 方式 C：显式指定 apctl 可执行文件
$env:AP_OPS_ENGINE_BIN = "/path/to/apctl"
```

### 2. `scripts/homestead.py` 自动发现顺序

调用 `python skills/weicoz-azur-promilia-homestead/scripts/homestead.py <子命令>` 时，转发桩按固定优先级定位 `apctl`（命中即止）：

1. 环境变量 `AP_OPS_ENGINE_BIN`（显式指向 `apctl` 可执行文件或命令名；指向不存在路径或自身时 Fail-Closed 报错）
2. 系统 `PATH` 中的 `apctl`
3. `AP_OPS_ENGINE_DIR/.venv/Scripts/apctl.exe`（POSIX 为 `.venv/bin/apctl`）
4. `uv run --directory <AP_OPS_ENGINE_DIR> apctl`

四级均未命中时，向 `stderr` 打印安装与环境变量指引并返回退出码 `127`。

---

## 三、`apctl homestead` 子命令与 5 步流速查

| 子命令 | 职责 | 常用示例 |
| :--- | :--- | :--- |
| `preflight` | 预检窗口几何、前台进程名、安卓模拟器互斥与可选 `ok-ap` 空闲态 | `apctl homestead preflight` |
| `scan` | 批量抓屏家园总览与 1..N 号小屋（支持 `--auto-parse`、`--dry-run`） | `apctl homestead scan --out-dir .\run --max-cabins 6 --auto-parse` |
| `parse` | 100× ZNCC + Fail-Closed OCR 解析 `manifest.json` 产出 `roster.json` 与复核报告 | `apctl homestead parse --manifest .\run\manifest.json --out-roster .\run\roster.json` |
| `plan` | 精确匈牙利算法 + 实时在牧余量守卫生成 `plan.json` 与 Markdown 摘要 | `apctl homestead plan --roster .\run\roster.json --out .\run\plan.json --markdown .\run\plan.md --live-ranch-count 18` |
| `apply` | 严格 4 阶段安全执行方案（默认 `--dry-run` 0 点击；支持 `--offline`、`--canary`、`--execute`） | `apctl homestead apply --plan .\run\plan.json --offline` |
| `verify` | 实机重配后抓屏取证核对建筑工作态与 `NUM` 栏（支持 `--dry-run`） | `apctl homestead verify --out-dir .\run\verify` |
| `bench` | 冷/热耗时、加速倍率、OCR 次数与动态小屋全字段准确率实测基准 | `apctl homestead bench --hi-dir <dir> --ground-truth <roster_final.json>` |

> 兼容旧入口：`python skills/weicoz-azur-promilia-homestead/scripts/homestead.py <子命令> [参数...]` 与 `apctl homestead <子命令> [参数...]` 完全等价。

---

## 四、环境变量配置（零硬编码）

全部变量模板维护于仓库根目录 [`.env.example`](../../.env.example)：

| 变量名 | 必填 | 说明 |
| :--- | :---: | :--- |
| `AP_OPS_ENGINE_BIN` | 否 | 显式指定 `apctl` 可执行文件路径（转发桩最高优先级） |
| `AP_OPS_ENGINE_DIR` | 否 | 本地 `ap-ops-engine` 仓库根目录（发现 `.venv` 或回退 `uv run --directory`） |
| `AP_HOMESTEAD_CONFIG_PATH` | 否 | 覆盖家园建筑/矿点/牧场槽位配置 JSON（留空使用包内默认模板并触发提醒） |
| `AP_TEMPLATES_DIR` | 否 | 覆盖无隐私通用 UI 模板库目录（留空使用包内 `assets/templates`） |
| `AZUR_PROMILIA_APP` | 否 | 游戏窗口/进程选择器（默认 `AzurPromilia`） |
| `OK_AP_LOG_PATH` | 否 | 可选 `ok-ap` 的 `ok-script.log` 路径，供 `preflight` 排查抢焦冲突 |
| `ORCA_CLI_COMMAND` | 否 | 回退截屏/输入使用的 `orca` CLI 命令（默认 `orca`） |
| `AP_EMULATOR_PROCESSES` | 否 | 逗号分隔追加的安卓模拟器互斥进程名（不含 `.exe`） |
| `AP_FAULT_DIR` / `AP_DISABLE_AUTO_FAULT_LOG` | 否 | 故障单目录（默认 `~/.ap-ops-engine/faults`）与自动落单开关 |

---

## 五、公测 1.0.0.30 实机校准与防呆铁律

1. **卡片正文中心双向切换**：公测 1.0.0.30 实屏证实点击左上 `-` 角标无响应，必须点击左侧卡片正文中心 `(CABIN_COL_CENTER_X[col], round(anchor_y + 70))` 触发「派驻/撤下」双向切换；中枢三大入口实屏落点为 `hub_dining (1415, 1010)`、`hub_ranch (1666, 1010)`、`hub_labor (1792, 1010)`。
2. **有界重试、翻页验号与锁定拦截**：实机点击最多 1 次有界重试应对 Unity 动画落帧，超限 Fail-Closed；进场首屋与每次翻页均校验 `read_cabin_label()`，动态按 `cabin_total_rows` 计算滚底锚点，点击前硬拦截锁定小队（战斗/解谜/骑乘）与非法前态。
3. **备用战斗编队弹窗仅点取消**：`phase4_ranch_add` 遇备用战斗编队确认弹窗自动点击「取消」跳过并记 `skipped_combat_team_popup`，严禁点击「确认」。
4. **严格 4 阶段顺序 + 实时余量守卫**：`apply` 严格按「牧场撤下 → 劳作撤下 → 劳作派驻 → 牧场补入」执行；`plan` 推荐传入 `--live-ranch-count` 或 `--ranch-shot` 防牧场溢出（`--ranch-shot` 缺失/不可读 Fail-Closed）。
5. **默认干跑、前台与模拟器双守卫**：实机写操作默认 `--dry-run`（0 点击），建议先 `--canary` 单件验证再全量 `--execute` 并 `verify` 回读；前台焦点校验进程名且模拟器互斥枚举失败一律 Fail-Closed 阻断，异常自动落盘脱敏故障单。

---

## 六、离线验收命令

本仓单测与校验完全离线运行，不启动或触碰游戏与 `ok-ap`：

```powershell
# 本仓库：薄桩语法校验、离线单测与 Skill 规范/隐私门禁
python -m py_compile skills/weicoz-azur-promilia-homestead/scripts/homestead.py skills/weicoz-azur-promilia-homestead/scripts/test_homestead_stub.py
python -m unittest skills/weicoz-azur-promilia-homestead/scripts/test_homestead_stub.py -v
bash scripts/validate-skills.sh --no-links

# ap-ops-engine 仓库：全量单测、不变量门禁、代码规范与基准测试
uv --directory /path/to/ap-ops-engine run pytest
uv --directory /path/to/ap-ops-engine run python tools/verify_invariants.py
uv --directory /path/to/ap-ops-engine run ruff check src tests tools
```

---

## 七、版本演进摘要

- **v2.0.0（引擎解耦与薄转发桩瘦身）**：删除已整体迁入 `ap-ops-engine` 的 6 个重型业务脚本与旧单测（`local_parser.py`、`optimize.py`、`coords.py`、`config.default.json`、`test_local_parser.py`、`test_optimize.py`）；`scripts/homestead.py` 替换为纯标准库薄转发桩（透传至 `apctl homestead ...`），新增 `scripts/test_homestead_stub.py` 与本 `README.md`，并在 `SKILL.md` 沉淀公测 1.0.0.30 实机校准红线。
- **v1.1.0**：引入纯本地 OCR + HSV/RGB 模板解析器与 Fail-Closed 单格复核守卫，彻底去除整屏 LLM 读图依赖。
- **v1.0.0**：建立家园劳作管理与奇波牧场重配 SOP、1920×1080 基准坐标表与匈牙利最大权匹配算法。
