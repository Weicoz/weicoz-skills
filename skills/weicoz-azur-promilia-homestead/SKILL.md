---
name: weicoz-azur-promilia-homestead
version: 1.1.0
description: >-
  通过 orca computer 在 Windows 上读取并重新配置《蓝色星原：旅谣》（AzurPromilia）家园的劳作管理与奇波牧场，
  内置纯本地 OCR + HSV/像素模板解析器（零 LLM 读图依赖 + Fail-Closed 单格小图复核）、
  确定性最优配队算法（匈牙利最大权匹配 + 牧场去童工满编）与批扫/解析/干跑/闭环核验脚本。
  用于有新奇波入库、家园升级/新开建筑或野外矿点、或奇波餐桌（喂食箱）耗粮过快需要重新推算最省资源、利益最大化配队时复用。
---

# 《蓝色星原：旅谣》家园重配与优化 SOP

通过 `orca computer` 批量读取全小屋奇波与建筑现状，结合纯 Python 确定性算法按「最低奇波餐桌（喂食箱）耗粮 + 全产线顶配提速 + 牧场去童工满编」原则完成重配与闭环核验。

## 0. 脚本化极速路径（优先使用，省 Token、零手算误差）

本 Skill 自带脚本位于 `<skill-dir>/scripts/`：
- `scripts/coords.py`：`1920×1080` 基准坐标表、自适应分辨率缩放与小屋网格 `(row, col)` 坐标计算。
- `scripts/local_parser.py`（v1.1.0 新增）：纯本地小屋截图 OCR（自动探测 `pponnxcr`，零硬编码路径）+ HSV/RGB 像素模板解析器，识别皇冠（`gold/silver/bronze/none`）、阶段、状态、9 工种数值与正负词条；带 **Fail-Closed 置信度守卫**（默认 `< 0.80` 或数值不可解析时绝不猜值，打标 `needs_review: true` 并导出单格小图至 `review_crops/`），输出标准 `roster.json` 与 `parse_report.json`。
- `scripts/optimize.py`：匈牙利最大权二分匹配（劳作全局最优）+ 牧场去童工/保掉落多样性/保优先物种计算器，输出分阶段 `plan.json` 与 Markdown 摘要。
- `scripts/homestead.py`：封装 `orca computer` 的一键 `preflight` / `scan`（支持 `--auto-parse`）/ `parse` / `apply`（默认 `--dry-run`，加 `--execute` 实操）/ `verify`。
- `scripts/config.default.json`：家园建筑/矿点/牧场槽位配置模板（升级家园或新开矿点时修改对应数量）。

可选环境变量（见仓库 `.env.example`）：
- `AZUR_PROMILIA_APP`：目标窗口/进程选择器，默认 `AzurPromilia`。
- `OK_AP_LOG_PATH`：可选，若本机同时运行 `ok-ap`，指向其 `ok-script.log` 供 `preflight` 排查抢焦冲突；留空跳过检查。

**标准 5 步命令流（v1.1.0 纯本地解析优先，零模型读图）**（游戏窗口位于前台且停在「家园中枢」）：
```powershell
$S = '<skill-dir>\scripts'
# 1) 体检游戏窗口分辨率、截图能力与可选 ok-ap 空闲态
python "$S\homestead.py" preflight
# 2) 一键批扫家园现状 + 全部奇波小屋，并自动本地解析输出 run\roster.json 与 run\parse_report.json
python "$S\homestead.py" scan --out-dir .\run --max-cabins 6 --auto-parse
#    （亦可分步对已有 manifest.json 离线解析；无 pponnxcr 时可加 --fallback-needs-review 仅导单格小图）
python "$S\homestead.py" parse --manifest .\run\manifest.json --out-roster .\run\roster.json
# 3) 检查 run\parse_report.json：仅当 needs_review_count > 0 时，人工或只读子代理复核 run\review_crops\ 极小单格图并补齐对应格
# 4) 确定性推算最优劳作 + 牧场方案（无 LLM 手算误差）
python "$S\optimize.py" --roster .\run\roster.json --config "$S\config.default.json" --out .\run\plan.json --markdown .\run\plan.md
# 5) 先干跑核对坐标与计数，确认后再实操并自动回读验证
python "$S\homestead.py" apply --plan .\run\plan.json
python "$S\homestead.py" apply --plan .\run\plan.json --execute
python "$S\homestead.py" verify --out-dir .\run\verify
```

**`roster.json` 约定格式（由 `local_parser.py` 本地解析产出，`needs_review` 字段兼容 `optimize.py`）**：
```json
{
  "cabin_rows": {"1": 7, "2": 7, "3": 7, "4": 7, "5": 5},
  "qibos": [
    {
      "cabin": 5, "row": 2, "col": 1,
      "name": "铜冠穿甲蜥", "species": "穿甲蜥",
      "crown": "bronze", "stage": "adult", "status": "已派驻",
      "stats": {"mining": 49}, "pos_traits": ["mining"], "neg_traits": []
    }
  ]
}
```
- `crown`：`gold` / `silver` / `bronze` / `none`
- `stage`：`adult` / `baby` / `unknown`
- `status`：`已派驻` / `放牧中` / `战斗小队` / `解谜小队` / `骑乘小队` / `空闲`
- `stats` 键名：`fire` / `handcraft` / `lumber` / `element` / `farming` / `watering` / `mining` / `care` / `forging`

## 1. 前置检查与避坑红线

1. **前台焦点与授权（避坑 `window_not_focused`）**：
   - Windows 拒绝非前台进程将 3D 游戏窗口强制拉到最前。动手前必须确认用户已手动将游戏切到前台（建议停在「家园中枢」），且已获前台接管授权。
   - 遇 `window_not_focused` 报错时，严禁循环重试 `--restore-window`，立刻停止并提示用户切前台。
2. **过渡动画防抓黑屏/模糊**：
   - 切换全屏子界面有约 0.3–0.6s 过渡动画。严禁依赖 `click` 自带截屏判读新页面；脚本统一用 `--no-screenshot` + 等待 + `get-app-state --screenshot-format jpeg --screenshot-max-edge 1280` 抓图。
3. **纯本地解析优先与主上下文零大图堆叠**：
   - 小屋解析默认走 `homestead.py parse` / `scan --auto-parse`（`local_parser.py` 纯本地 OCR + HSV 模板），严禁把整屏小屋截图直接塞进主上下文。
   - 仅当 `parse_report.json` 中存在 `needs_review_count > 0`（置信度 `< 0.80` 或数值不可解析）时，才对 `review_crops/` 中导出的单格小图做人工或只读子代理定点复核。

## 2. 基准 1920×1080 坐标与 9 工种真值对照

`scripts/coords.py` 内置全量基准坐标并按实际窗口宽高自动等比例缩放。

右栏 `NUM` 从上到下 9 个工种固定顺序（用于核对 OCR 与 `expected_num`）：
1. **火焰** = `fire`（燃火：烹饪锅、熔炉）
2. **爪印** = `handcraft`（手工：共鸣石台、装备/木雕加工；**极易与伐木木头图标混淆，调整后必须核对 `NUM` 栏**）
3. **木头** = `lumber`（伐木：林果园、锯木台）
4. **灰白岩峰/火花** = `element`（元素：元素祭坛、元素石炉、炼金台；**不是采矿**）
5. **绿芽** = `farming`（耕作：耕作小屋播种与收获）
6. **水滴** = `watering`（浇水：耕作小屋浇水）
7. **蓝晶矿** = `mining`（采矿：采石场、风铜矿场、野外矿点）
8. **紫猫/兔头** = `care`（照料：奇波牧场照料、投食点、孵化桩）
9. **铁砧** = `forging`（锻造：锻造铺）

- 数值右侧柱状上升图标 = 正面生产词条（如 `采矿先锋·II` 开采间隔 -5%）；交叉图标 = 负面词条（算法自动减分规避）。
- 皇冠/底座：`金冠 > 银冠 > 铜冠 > 无冠`，区分精英度与成长阶段。

## 3. 核心优化原则与闭环核验

1. **劳作管理（最省喂食箱公式）**：
   - 刚需名额 = `家内矿场 + 野外矿点`（采矿） + `伐木点数` + `元素祭坛数` + `耕作小屋数 × (2 耕作 + 1 浇水)` + `牧场照料(1) + 投食点 + 孵化桩` + 按需待命（1 燃火 + 1 手工 + 有锻造铺时 1 锻造）。
   - `工作台`（1 秒即时）不专配奇波；不塞满 `25/25` 防止低分奇波抢岗降速和额外耗粮。
   - **野外矿点坑点**：家内 `建筑管理` 不展示大世界野外矿点。执行后若某家内矿场呈 `空闲中`，说明野外矿点占用了采矿名额，在配置文件调高 `mines_outdoor` 重算补人。
2. **奇波牧场（满编去童工公式）**：
   - 放养槽位必须填满（牧场放养奇波不额外消耗餐桌饱食度）。
   - 拒绝童工：同物种优先用金/银/铜冠成年体替换无冠幼年体（成年满额产出约 120 vs 幼年约 80），并保住已有掉落品类与当前高价订单所需产出（如加杜产软绒/兽角、蛋鸡产蛋）。
3. **安全执行顺序与必做核验**：
   - `apply` 严格按 **1) 牧场撤下 → 2) 劳作撤下 → 3) 劳作派驻 → 4) 牧场补入** 顺序执行，确保刚从劳作退出的高冠成年体可直接补进牧场。
   - 每次 `--execute` 后必须运行 `verify`，确认所有持续产出建筑与 `耕作小屋` 均为 `工作中`、`家园中枢` 无 `未放养` 且 `NUM` 栏与 `plan.json` 的 `expected_num` 一致。

> 职责边界：本 Skill 专注家园劳作与牧场配队重配；使用 `ok-ap` 执行日常收菜、按角色「星赐」缺口选关刷每日委托与自动收菜请委派 `weicoz-azur-promilia-daily`。
