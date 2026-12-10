# weicoz-epic-seven — 《第七史诗》统一规则真源与配装/运维中枢（v1.17.1）

面向人类玩家、开发者与开源社区的完整操作手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)）。

`weicoz-epic-seven` 将《第七史诗》（Epic Seven，国际服 Origin 版本）的装备评估规则、账号成长自适应校准、游戏内自动整理基线、实时抓包采数、安全清仓与第三方工具编排收敛到同一套零硬编码框架中，实现 **规则只写一份，多工具零漂移协同**。

---

## 一、总控架构（单一真源 → 统一驱动）

```text
                    ┌──────────────────────────────────────────────┐
                    │   Single Source of Truth (单一规则真源)        │
                    │   references/gear_rules.json (v2.2)          │
                    │   + scripts/golden_cases.json (47 黄金用例)   │
                    └──────────────────────┬───────────────────────┘
                                           │ load_gear_rules(path=None)
                                           │ (优先 E7_GEAR_RULES_PATH)
              ┌────────────────────────────┼────────────────────────────┐
              ▼                            ▼                            ▼
┌──────────────────────────┐ ┌──────────────────────────┐ ┌──────────────────────────┐
│  e7_cli.py (本 Skill)     │ │  AutoEpicSeven (AES)     │ │  Fribbels Optimizer      │
│  - capture (pktmon抓包)   │ │  - sync-aes 自动整理推送  │ │  - 原生 backend.jar 优化  │
│  - analyze / eval / audit│ │  - 无人值守刷本/日常调度   │ │  - MCP 零冲突穿装/回滚    │
│  - regear-report 15项审核│ │  - MCP: autoepicseven    │ │  - MCP: fribbels         │
│  - regear-plan 多波编排  │ │  - CLI: E7_AES_CTL       │ │  - CLI: E7_FRIBBELS_CTL  │
│  - equip 全自动零金换装  │ │  - 配置探测:              │ │  - 导数/译名:             │
│  - lock / craft / reforge│ │    E7_AES_CONFIG_JSON    │ │    E7_FRIBBELS_DIR       │
│  - apply-mod 变换石打石  │ │  - 本机 API:             │ │  - 解包端点:              │
│  - daily-audit 日清巡检  │ │    E7_AES_API_URL        │ │    E7_FRIBBELS_API_URL   │
│  - shop-audit 商店清点   │ │                          │ │                          │
│  - blessing-assign 塞槽  │ │                          │ │                          │
│  - advent / expedition   │ │                          │ │                          │
│  - recover / faults      │ │                          │ │                          │
│  - delegate / inspect    │ │                          │ │                          │
│  - fact-check            │ │                          │ │                          │
│  - clean-bag/clean-vault │ │                          │ │                          │
│  - driver-status 体检     │ │                          │ │                          │
└──────────────────────────┘ └──────────────────────────┘ └──────────────────────────┘
```

- **零耦合集成**：本 Skill 不硬编码任何下游仓库路径、私有 IP、凭据或账号 ID；所有外部工具均通过环境变量（`E7_AES_CTL`、`E7_AES_API_URL`、`E7_FRIBBELS_CTL`、`E7_FRIBBELS_DIR` 等）或 MCP 服务约定解耦协作。
- **跨仓 0 漂移校验**：`references/gear_rules.json` 对外暴露标准 JSON Schema 与 `gear_eval.load_gear_rules()` 接口；`scripts/golden_cases.json` 供 `weicoz-skills` 与 `Fribbels-Epic-7-Optimizer` 共同执行回归校验。
- **公共高速实机驱动底座（`scripts/e7_fast_driver.py`）**：将实机验证 100% 稳定的高速能力抽象为统一底座，统一赋能 `equip_runner.py`、`advent_runner.py`、`expedition_runner.py`、`delegate_runner.py`、`screen_inspector.py`、`reforge_runner.py`、`batch_enhancer.py` 与 `adb_cleaner.py`：
  - `FastScreenCapture`：优先 MuMu 12/15 `nemu_ipc` 共享内存直读（~11ms，OpenGL bottom-up 自动 `cv2.flip(0)` + `RGBA2BGR`，`snap()` 零落盘返回内存 BGR ndarray），异常或缺失 DLL 时平滑降级 `adb_stream` → `adb_pull`；
  - `PersistentAdbShell`：持久 `adb shell` 管道（~36ms/tap、断线自动重连、0% 漏点，支持 `tap()`/`swipe()`/`exec()`，严禁默认走 MuMu 15 `nemu_ipc` 触控）；
  - `FastOcrEngine` + `wait_until` + `has_gold_coin_pixels`：懒加载 `pponnxcr` / `OCR_MODEL.zhs`（强制 `CPUExecutionProvider`），提供 `ocr_line()`（~10ms 单行区）、`ocr_lines()`（批量识别）、`find_bright_bands()`（0.2ms NumPy 亮带切行）、`ocr_full()`（低置信/歧义兜底）、`wait_until()` 轻量内存轮询与非 OCR 视觉金币像素守卫。

---

## 二、三大设计原则

1. **通用与零硬编码**
   - 全部路径、设备序列号、网卡组件 ID 与 API 端点外置为环境变量或 CLI 参数；
   - `driver-status` 默认输出脱敏报告（隐藏宿主机用户名与 Token 明文）。
2. **伴随账号成长自动收紧（`AccountProfile`）**
   - 批量评估时根据全号 `Lv85+15` 中位 GS、`Lv90` 件数与各部位 Top-5 副速分布，自动划分 `early`（前中期）/ `mid_late`（中后期）/ `endgame`（大后期）；
   - 自动校准 `+15` 重铸淘汰 ES 线（`74 / 80 / 84`）、`+0` 严格度（`-1.0 / 0.0 / +1.0`）、各部位高速保护线（短板自动保底 `≥ 12` 速，成熟部位自动上浮至 `13–15` 速）以及全号实时套装/部位稀缺度保护（总件数 `< 30` 或单部位 `<= 2` 享 `1.0` ES 黄线宽容，成长至 `>= 100` 富余套自动收紧）。
3. **紧跟版本更新防误杀**
   - 遇到官方新版本新增的未知套装 ID（不在 `gear_rules.json` 的 `sets.zh` 中），自动归入 `unknown` 最高保护级并输出 `未知新套装(请核对版本更新)`，绝不自动淘汰；
   - 自动检测 `herodata.json` 缓存时效（超过 30 天提示更新），并在每次分析/审计头部打印规则版本（`v2.2`）与游戏基线（`Origin-2026.12`）。

---

## 三、估 ES 与经典 GS 换算口径

讨论强化与清包阈值时必须严格区分 **ES（游戏内装备分数）** 与 **GS（经典副词条分）**：

- **经典副词条分（GS）**：
  - `攻% / 血% / 防% / 命中% / 抗性%`：`× 1.0`
  - `暴击率%`：`× 1.6`；`暴击伤害%`：`× 1.14`；`速度`：`× 2.0`
  - 固定值（Lv85 等效折算）：`固定攻 ÷ 11`、`固定血 ÷ 56`、`固定防 ÷ 6`
- **估算游戏内 ES**：`ES ≈ 经典 GS + 主属性强化加分`（按真实等级校准）：

| 装备真实等级 | +0 | +3 | +6 | +9 | +12 | +15 | 备注 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Lv70** | +3.0 | +6.0 | +9.0 | +12.5 | +16.0 | +20.0 | 旧级装备 |
| **Lv78** | +3.5 | +7.0 | +10.5 | +14.0 | +18.0 | +22.5 | 含 Origin `esh1_*` 赠装（标称 Lv56 实为 Lv78 主属） |
| **Lv85** | +4.0 | +8.0 | +12.0 | +16.0 | +20.0 | +25.0 | 可重铸至 Lv90（按 `rolls` 精确预估 `reforged_es` / `reforged_spd`） |
| **Lv88** | +4.5 | +8.5 | +13.0 | +17.5 | +21.5 | +26.5 | 不可重铸，终生按当前 ES 判定 |
| **Lv90** | +4.5 | +9.0 | +13.5 | +18.0 | +22.5 | +27.5 | 重铸成品 |

- **v2.2 核心止损与防误杀要点**（细则见 [`references/enhance-rules.md`](./references/enhance-rules.md)）：
  - **轨道 B `+9` 紫装非鞋边界修复**：所有非鞋装备在 `+9` 达到 `≥ 12` 速（含紫暴击项链等衣/链/戒 `+9` 12 速，仅差 1 跳即 16–18 速）一律保护，`+12` 开第 4 条维持 `≥ 12` 速不误杀；
  - **所有鞋子不进轨道 B**；消除 3 速速度套/稀缺套倒挂；
  - **单固定值 Lv85+ 红装全覆盖**：`+0` 同时覆盖 Lv85（`ES ≥ 28.0+delta`）与 Lv88+（`ES ≥ 31.0+delta`）并强制其余 3 条同向协同，彻底堵住 Lv88 单固分裂垃圾直通绿灯；`+3~+12` 仅在固定值吸收跳点（`rolls ≥ 2`）或未过线无跨界保底时止损；
  - **Lv85+15 评估、重铸推荐与审计全链路统一**：`evaluate_piece`、`recommend_reforge` 与 `audit_inventory` 全部按 `estimate_reforged_lv90()` + `AccountProfile` 动态淘汰线 + 高速保护 + **K8 单条极值保底** + 稀缺套保护判定（并排除深渊 Gaveleet's 等不可重铸特装）；旧等级 `+15` 审计覆盖 `<= Lv84`（消除 Lv81–84 审计黑洞）；
  - **K1–K8 跨界保底**：K1–K7 需同时过阶段黄灯线（稀缺套同步享 `1.0` ES 宽容）+ 套装/主属兼容 + 核心单条阈值（`+6≥12%` / `+9≥16%` / `+12≥20%`）；仅 K8 单条极值怪可无视黄灯线直保并贯穿 `+15` 淘汰池；
  - **属性变换石（上级变换石）双表精算（`mod_gem` v2.2）**：
    - 严格拆分 **`reforged_greater_ranges`**（Lv90）与 **`unreforged_greater_ranges`**（Lv88 不可重铸 & Lv85 未重铸）双表并补齐 `rolls=1..6`（与 Fribbels `constants.js` 零漂移对齐），采用均值 `expected_roll_quality = 0.50` 杜绝乐观虚高；
    - **禁洗速度 + 尊重套装核心定位 + 净收益门槛**：默认禁止洗入速度（除非显式 `allow_speed_target=True`）、禁止洗掉未锁定速度与套装核心属性（命中套不洗命中、抗性套不洗抗性、暴击/毁灭套不洗双暴）；需同时满足 `effective_gs_gain ≥ 4.0` 且 `net_total_gs_delta ≥ -2.0`（已改装重洗额外要求 `≥ +3.0`，速度重洗需 `≥ +1.5` 速）；
    - **过滤止损垃圾、紫+0 与库存预留底线（`min_reserve`）**：止损装、`<=Lv84` 旧装与紫装 `+0` 一律禁止推荐与高潜能标记；`+9/+12` 仅过黄/绿线且 `rolls == 1` 给潜力提示，`rolls == 2` 仅限 `+15` 高分/高速主力件；批量推荐支持 `gem_inventory` + `min_reserve` 库存底线保护（规则默认每类留 2 颗、`Speed` 留 3 颗，严禁清零），联动 `fribbels_optimize(use_substat_mods=True)` 自动求解最优变换石组合。
  - **v1.2.0–v1.2.1 工程强化与实机校准沉淀**：
    - **热路径加速与极速截屏**：`gear_eval.py` 引入 11-bit 位掩码 + 256 项预编译协同查表 + `evaluate_batch()` 批量引擎；`adb_cleaner.py` 集成零硬编码 MuMu 12 `nemu_ipc` 共享内存截屏适配层（OpenGL bottom-up 垂直翻转，实测 `2.5–5.0 ms/帧`，较 ADB `452 ms/帧` 提速 `90x–180x`，自动降级 `adb_stream` → `adb_pull`）；`capture_pktmon.py:SET_MAP` 补齐 `set_might`→`FervorSet`、`set_weak`→`WeakeningSet`。
    - **形式化验证与修复闭环**：修复 I11 紫装 `+9→+12` 满跳暴伤舍入断崖（`heroic.yellow["12"]`: `66.0→65.5`）、I13/I8-1 `+0` 稀缺套 Step 11 低分无协同倒挂、以及 `audit_inventory` 在 `ref_spd==12` 时的静默漏桶；详见 [`references/invariants-proof-report.md`](./references/invariants-proof-report.md)。
    - **旧 `+15` 梯次下放与零占格衣架原则**：穿在角色身上的装备占 0 背包/保管箱格；已穿戴旧 `+15` 默认原样保留不拆卖，主力换下的二档 `+15` 优先梯次下放给 PvE 工具人/远征/2 线/仓管角色，绝不轻易出售满级 `+15`（详见 [`references/pve-safety.md`](./references/pve-safety.md)）。
    - **2026-12-08 实机金丝雀校准与详细视图图标模板沉淀（v1.2.1–v1.2.2）**：沉淀背包内置筛选全量 1280×720 坐标、`4×4` 详细视图几何与 8 张官方 `17×17` 属性灰度模板（`references/stat_icons/*.png` + `scripts/bag_finder.py` + `e7_cli.py find-bag`，实机交叉验证 20/20 = 100%，支持 OpenCV/NumPy/纯标准库 ZNCC 且 Fail-Closed 拒判）、逐段强化零容错四重锁与原生「批量强化」波次提速；并清理生产代码分号拼行与超长单行、`verify_invariants.py` 默认对仅剩 `fixable=False` 的原生 UI 限制返回退出码 `0`（支持 `--strict-ui` 严查），详见 [`references/adb-ops-templates.md`](./references/adb-ops-templates.md)。
    - **原生「批量强化」与全链路装备操作正式自动化（v1.2.3–v1.3.0）**：
      - `scripts/batch_enhancer.py` + `e7_cli.py batch-enhance`（默认 `--dry-run`、默认黄灯停手 `stop_on_yellow=True`，需 `--allow-yellow` 放行）：固化 5 重硬代码门禁、四边青蓝窄带外框 + 大成功紫白闪光三态守卫、`pponnxcr` 纯 CPU 单例 OCR、徽章与副词条 `2×` 留白重扫、成功/大成功自然跨级与 `--audit-log`/`--out-dir`/`--wave-label` 正常/熔断双保底审计落盘；
      - `scripts/batch_selector.py` + `e7_cli.py select-batch`：离线从 Fribbels 导数按优先级生成标准 `registry.json`，`--execute` 实机五元组核验不匹配自动反选；
      - `scripts/reforge_runner.py` + `e7_cli.py reforge`：钢铁工坊无损重铸 5 重门禁与真机确定性直达（`code` 前缀确定性路由与 `eus*` 不可重铸自动过滤、`otherworld=615`/`manifest=700` 真机标定坐标、部位蓝光幂等检测 + 内置精准筛选直达第 1 格禁止盲翻、每件前顶栏在页守卫防跨日切大厅、预览页 `85→90` + `4/4` 副属与确认弹窗 `4/4` 全副词条 + 主属 + `200` + 对应精髓全称 + `只能重铸1次` + 零禁词全量核验、`0.65s×6` 动态轮询完成页、精髓 `min_reserve=400` 与金币/精髓账实核对）；
      - `scripts/vault_mover.py` + `e7_cli.py vault-move`：装备保管箱高优待强化批量取出规划（硬上限 `<=20` 件）与确认弹窗件数一致硬校验。
    - **配装透明确认铁律与 7 维度对抗式审查闭环（v1.4.0）**：
      - `references/regear-review-checklist.md`：固化换装前强制透明 HTML 确认铁律与独立只读子代理（优先 Antigravity / Claude Code，不用 Codex）7 维度对抗式审查门禁（英雄机制与隐藏阈值、属性过溢/断暴、高分闲置极品利用、PvE 0 改动与 3★/4★ 护盾、分波次隔离、性价比与零占格衣架、Step 6 变换石定位契合与预留底线），P0/P1 必收敛复审通过才可交付确认；
      - `scripts/regear_report.py` + `e7_cli.py regear-report`：提供 7 项确定性结构预审 `audit_regear_plan()`、Step 6 变换石角色定位过滤器 `filter_mod_gem_recommendations()` 与单文件自包含、Orca 内联/普通浏览器双兼容交互式 HTML 审核报告生成（含 8 维面板对照、6 部位逐件来源/原装对照、波次筛选、实时搜索与 `✓ 批准换装 / 🔒 留原装 / ✎ 需微调` 审批回执一键复制导出）。
    - **钢铁工坊重铸真机全链路硬门禁加固（v1.4.1）**：
      - **顶栏顺位修正与 `code` 确定性路由**：实机逐格标定并修正 `otherworld=(615,110)` 邪念碎片 / `manifest=(700,110)` 显现之石；新增 `route_hunt_by_code()` 覆盖 `eal85*` / `ecp6*` / `_chaos` / `ecw6*` / `edw6*` / `ecg6*` / `edg6*` / `ecb6*` / `edb6*` / `ecq6*` / `edq6*` / `ecd6*` / `edd6*`，并自动过滤 `eus*` 深渊/特殊不可重铸装；
      - **部位蓝光幂等检测 + 内置精准筛选直达（禁止盲翻）**：检测部位图标底部蓝光条（`y=172..180, x±20` Blue 均值 `> 85.0`）避免重复点击反选关闭；复用 `bag_finder` 套装与属性坐标执行精准筛选与副属性降序直达第 1 格（默认仅校前 8 格，仅降级回退允许最多 4 页翻页去重），全批次结束自动重置回 `All` 并恢复按装备分数排序 `(1055, 445)`；
      - **在页守卫 + 最终确认弹窗 `4/4` 全量识图核验 + 动态轮询**：每件前及批次重置前校验顶栏同时含「钢铁工坊」与「重铸装备」（防 18:00 跨日重置签到切回大厅盲点）；精髓读取后移至点选网格有预览之后；预览页强校 `85→90 + 主属 + 4/4 副属`，最终确认弹窗先截屏强校 `只能重铸1次 + 200 + 对应精髓全称 + 零禁词（出售/萃取/删除/天空石）+ 主属名值 + 4/4 全副词条`（消除 85/90 图标角标漏读误拦）；确认后以 `0.65s × 6` 动态轮询「完成重铸」。
    - **全链路机械化硬门禁与声明式多波次配装编排（v1.5.0）**：
      - `scripts/regear_report.py` 扩展至 **14 项确定性机械硬门禁**（0 Token 秒级拦截历史 P0/P1）：新增 Check #8 变换石真实 `total_gs_delta>=0` + `KIT_PROTECTED_SOURCES` + 源存在/未改/目标不重复校验、Check #9 保管箱 0 取出/护盾 0 借用/纯背包隔离（`GS<=68`）、Check #10 机制套装硬冲突（AoE 禁穿透/零暴禁暴击套与 CR 上限/必暴半暴红线）、Check #11 5 系星座属性 `herodata` 0 错配与 6/6 实穿及克制输出 `CR>=85%`、Check #12 星座祝福满编/0 重复/0 冲突/逐槽 ES 0 偏差重算（初版误设 12 座 60 槽，已于 v1.8.0 修正为官方 6 座 30 槽逐槽硬校验）、Check #13 高分极品（`GS>=72`/`SPD>=16`）流向仓管告警 + 核心主力 EHP/输出反降级 + Wave 1–3 残留 Lv85 可重铸件告警（支持显式豁免如 `Harsetti:Boots`），输出结构化 `verdict=PASS|NEEDS_FIX` 并支持 `--strict-exit`；
      - `scripts/regear_pipeline.py` + `references/regear-policy-template.json` + `e7_cli.py regear-plan`（默认 `--dry-run`）：声明式策略驱动的多波次配装编排器，严禁覆盖 `autosave.json`，支持 `prefer_original_if_untouched` / `keep_if_worse` / `exclude_sets` / `pure_bag_only` / `max_item_gs` / 0 保管箱过滤 / PvE 零改动硬断言 / Phase B 严格后置星座祝福填槽（已于 v1.8.0 升级为 6 座 30 槽逐槽约束选人填槽） / Step 6 严格 `totGS>=0` 变换石筛出 / 自动 14 项机械自检；
      - `scripts/capture_pktmon.py` + `e7_cli.py capture` 新增 `--min-heroes`（默认 1，全量推荐 100）与 `--expect-lv90-ids` 机械完整性门禁，防止登录段 TCP 丢包解出 0 英雄残包或漏验重铸结果。
    - **实机全自动换装确定性状态机（v1.5.1）**：
      - `scripts/equip_runner.py` + `e7_cli.py equip`（默认 `--dry-run`，`--allow-paid-gold` 默认 `False`）：将 1280×720 国际服简中全量标定与救援者艾庭（Savior Adin）5/5 部位同屏第 1 行全中、0 金币实耗金丝雀验证流程固化为确定性状态机；
      - **全域内置筛选找英雄**：英雄页筛选抽屉 `(1148, 92)` 按属性/职业/级别精准过滤，右侧列表 OCR 模糊匹配官方简中名并强校验左上角标题 ROI `(55, 12, 360, 58)`，再进装备页签 `(42, 172)` 与管理装备 `(575, 638)`；
      - **管理装备页六重同屏内置筛选**：右上 6 部位页签 + 装备分数排序 + 套装多选弹层（必先 `All (179, 166)` 复位再选目标套装并点安全顶栏 `(300, 100)` 关闭）+ 主属性 + 4 副属性弹层 + 5×3 网格扫码与左卡 `(20, 140, 365, 680)` 全词条校验，漏读单位数自动对 `(220, 295, 360, 445)` 执行 `2×` 放大留白重扫；
      - **三重零风险硬门禁**：按英雄原子应用（任一部位失败即点重置 `(415, 670)` 并跳过）、免费换装 0 金币硬锁（确认按钮 `(660, 495, 880, 565)` 含「更换装备」且零非零金币数字，否则点取消 `(532, 528)` Fail-Closed 熔断全批次，确认 `(769, 529)` 后回读顶栏金币 `(680, 10, 960, 55)` 核对 0 消耗）、每完成 1 名英雄原子落盘 `--checkpoint` 断点续跑并跳出管理装备 `(28, 35)`。
    - **Wave 1 真机换装 4 项确定性边界修复（v1.5.2）**：
      - **英雄列表裁剪框修正与短名盲区回退**：列表 OCR ROI 修正为从 `y=120` 起取 `(970, 120, 1265, 635)`（防切掉第 0/1 行 `y=145/204`）；对 2–3 字短名角色（如 `智武`/`雷伊`/`露亚`）新增未识别行探针回退（遍历标准槽位 `y=(263,325,387,447,507,567,145,204)` 中 `±22px` 无已识别名字的行，点击 `(1100, ry+10)` 回读左上角标题栏 `(55,12,360,58)` 确认）；
      - **主/副属性弹窗强制关闭修复**：实机确认 `main` / `sub1..sub4` 选中后同样不会自动关闭，统一在 `set` / `main` / `sub1..sub4` 每次选完后固定追加点击顶部安全空白区 `(450, 100)` 关闭弹窗；
      - **智能 `sub1` 排序优化（`order_substats_for_sub1`）**：基于全量非保管箱同桶 `(gear, set, main_type, frozenset(sub_types))` 统计最小严格落后副属性作 `sub1`（并列优先 `Speed`，再按数值降序），实测午时戏水芙兰 5/5、新月露娜 4/5、海上幽灵佛里蒂丝 3/4 槽 `p0#0` 首格命中；
      - **左卡窄 ROI 与 3 页 30 格翻页**：左侧装备卡 ROI 收窄至 `(20, 215, 365, 560)` 提速且保持 100% 精度（保留 `(220, 295, 360, 445)` 2× 重扫兜底），网格翻页上限升至 3 页（30 格）覆盖极少数 10–14 件同桶情形。
    - **高性能全自动换装引擎重构与真机烟测验证（v1.6.0）**：
      - **截屏与触控提速**：截屏优先 MuMu 12/15 `nemu_ipc` 共享内存直读（~11ms 零 PNG 落盘，自动降级 `adb`；目录支持 `--nemu-folder`/`E7_NEMU_FOLDER`/`--adb` 上级动态探测），触控改用持久 `adb shell` 管道（~36ms/tap、0% 漏点，规避 MuMu 15 `nemu_ipc` 触控漏释放）；
      - **极速 OCR（17x–240x）**：页面标题 `(60,14,290,54)`、金币 `(718,14,875,52)`（修正 9 位金币首位裁切）、排序纯文字 `(1142,88,1238,120)` 与确认按钮 `(670,500,870,560)` 改走 `~10ms` `ocr_single_line`；左卡采用 0.2ms NumPy 亮带切行 `(x=45..350, y=242..545)` + 单次批量 `ocr_lines`（~150ms）与英雄面板 `no_item_card` 秒拒、20ms 右列 2× 批量重扫与 `<=1` 项歧义 full OCR 兜底；
      - **零惯性 Tap-to-Advance 英雄轮盘**：严禁滑动英雄列表，采用固定 8 行批量 `ocr_lines` + 点击底部已填充卡 `(1100, adv_y)` 等 `0.52s` 自动居中翻 5 行，保留 `<=3` 字短名探针；
      - **状态化筛选器、最优最小副属性集与竞态根除**：同角色同套装直接跳过；主/副单选自动关闭 + `(620,248,1160,290)` 视觉关闭等待 + `g0` 瞬态防抖重试彻底根除协调者卡威利武器 `7836420947` 漏检；维护 `filter_state` 保留最长公共前缀 `k` 并严格 `3->k` 逆序清 `All` 杜绝左移；新增 `best_minimal_subs()` 反算 1..4 项最小副属性子集；确认按钮升级 OCR + 黄橙金币像素双锁，CLI 新增 `--raw-export`/`--summary`/`--only` 与双格式 checkpoint 分阶段耗时记录，实机 `--only "Mediator Kawerik"` 6/6 槽 `51.43s` 一次通过且 `0` 金币实耗。
    - **100% 召回小桶标题栏兜底与 `enter_s` 提速优化（v1.6.1）**：
      - **小桶单步标题栏兜底（根治暗色立绘短名/乱码漏选）**：快速 8 行 `ocr_lines` 未命中时不再直接报 `hero_not_found`，重套筛选回顶后循环单步点击 `(1100, 335)`（每次精确前进 1 名英雄、零跳人）并读 10ms 清晰左上角标题栏 `(60, 14, 290, 54)`（支持 `HERO_ZH_ALIASES` 通用别名与 `>=0.65` 单字容错，未果再放宽星级为 `All` 兜底 1 次），实机核实 14 名漏选角色官方简中名与 `zh/translation.json` 100% 一致；
      - **`enter_s` 7.5s 悬崖根治**：定位并修复 `_wait_until` 默认 `max_polls=40`（`~2.76s`）提前截断 2.8s 加载触发 7.5s 重试、切人轮盘动画吞首击、`manage_equip_btn` 移至死中心 `(575, 665)` 及入页 0.35s 淡入解锁与排序淡入等待跳过 3 次多余排序点击；实机 `--only "Belian,Yulha"` 2/2 选人命中、12/12 槽全通过且 `0` 金币（`Belian` `enter_s=2.67s`、`41.11s`；`Yulha` 经 `bucket_walk step=1` 命中 `62.21s`）。
    - **公共高速驱动抽取与全实机流程统一提速重构（v1.7.0）**：
      - **抽取公共高速驱动 `scripts/e7_fast_driver.py`**：基于 v1.6.1 实机 74/74 英雄、357 槽、0 金币、0 失败的稳定高速底座，统一抽取 `FastScreenCapture`（`nemu_ipc` 11ms 零落盘 BGR 直读 + 平滑降级 `adb_stream`/`adb_pull`）、`PersistentAdbShell`（36ms/tap 持久管道 + 断线自动重连，严禁默认走 MuMu 15 `nemu_ipc` 触控）、`FastOcrEngine`（`ocr_line`/`ocr_lines`/`find_bright_bands`/`ocr_full`）、`wait_until` 与 `has_gold_coin_pixels`；
      - **四大实机脚本统一接入（100% 兼容接口与安全门禁）**：`equip_runner.py` 消重瘦身直接复用驱动与视觉金币守卫；`reforge_runner.py` 接入内存直读 + 持久 `adb` + 单行/亮带批量 OCR（单件提速目标 80s→12–18s），低置信/缺字段自动回退 `ocr_full` 且绝不放松确认弹窗 100% 核验红线（`只能重铸1次` + `Lv85→90` + 主属 + `4/4` 副属 + 精髓全称 + `200` + `0` 禁词）；`batch_enhancer.py` 替换单次 `adb` 进程为 `PersistentAdbShell` 并复用高速截屏与分级 CPU OCR 句柄（保持 `+3/+6/+9/+12` 必检止损不变）；`adb_cleaner.py` 复用共享内存截屏与持久 `adb` 触控（保持全部清包/保管箱红队安全参数与二次弹窗停驻不变）；
      - **强化 `capture_pktmon.py` 默认登录等待**：依据 2026-12-08 实测（`22/12` 偶发早停丢登录包、`18/22` 稳定抓全 304 英雄 / 298KB），将 `--boot-wait` 默认调为 `18`、`--lobby-wait` 默认调为 `22`，并在 `am force-stop` 后固定等 `3s` 防 TCP 半开流干扰（保留命令行显式覆盖）；
      - **固化「实机执行逐人/逐批实时汇报铁律」**：凡执行实机换装、打铁/重铸或批量强化，每完成 1 名角色或 1 批装备立即输出一条实时进度反馈（明细/耗时/金币消耗/累计进度），收尾统一输出最终汇总报告与耗时统计。
    - **修正「星座的祝福」官方 6 座 30 槽与逐槽硬校验规则（v1.8.0）**：
      - **官方实证纠偏（STOVE 公告 10773265, 2025-06-05）**：废除历史错误前提（12 星座×5 槽=60 槽、仅按图鉴星座分组、无属性/职业校验）；确认祝福面板实际仅有 **6 个祝福星座**（5 属性 Boss 各 1 座 + 1 通用星座，每座 5 槽共 **30 槽**；通用星座可选跳过即 25 槽），每个槽位各自拥有「**星座 + 属性 + 职业**」硬限制与 `1×/2×` 倍率，噩梦仅需 2 级祝福 `1600` 分，支持天空石重置（冷却 7 天）；
      - **`regear_report.py` Check #12 硬校验升级**：`DEFAULT_BLESSING_SLOTS` 改为 `30`（向后兼容显式 `expected_slots` 与 `skip_universal`）；当槽位声明 `required_zodiac`/`constellation`、`required_attribute`/`element`、`required_role`/`class` 时，结合 `herodata.json`（兼容 Fribbels `ram/bull/...` 星座键与 `assassin/manauser` 职业键及中英文别名）严格校验英雄真实星座/属性/职业，任一不符报 **P0 阻断**；若槽位未声明属性/职业限制则给出显式 **WARN**（`BLESSING_SLOT_CONSTRAINT_UNDECLARED`，提示必须先实屏核验当季 6 座 30 槽属性与职业图标再填槽），并按 `1×/2×` 倍率加权重算逐槽与分星座 ES；
      - **`regear_pipeline.py` Phase B `fill_blessing_slots` 升级**：默认 6 座×5 槽=30 槽（支持 `slots` / `constellations` / `heroes` 三种格式与 `skip_universal` 跳过通用星座），支持槽位级 `constellation`/`required_attribute`/`required_role`/`multiplier`(1或2) 按 MRV 最少候选 + `2×` 倍率优先自动过滤选人并优先为 `2×` 槽分配高 ES 剩余装备，同步更新 `references/regear-policy-template.json` 至 schema `1.8`。
    - **降临本通用编队/导航/宠物托管与战斗结算监控自动化沉淀（v1.9.0）**：
      - **新增通用模块 `scripts/advent_runner.py` + `e7_cli.py advent`**（完全基于 `scripts/e7_fast_driver.py` 复用 `nemu_ipc` + 持久 `adb shell` + `FastOcrEngine`，零硬编码个人路径/账号/私有 IP）：
        - **Layer A 可复用原语**：大厅入场清弹窗、战斗→赛季→降临导航与难度切换（`hard/hell/epic_hell`）、宠物同行配置 `(88,639)->(482,616)` 与托管入口 `(224,679)`、3队×4选3 菱形槽位（12 槽几何不变量）与战力 OCR 增量守卫、属性+职业双筛选 0 翻页选人（先点 `all` 复位防反选）、黄色 `+` 防重选与误入详情页「传送英雄」自动 `keyevent 4` 自愈、跨队占位检测与先覆盖释放自动排程/指引、同队槽位互换、备战页 `(616,658)` 与战斗中 `? (1004,40)` 攻掠首领读取、战斗监控状态机（`CLEAR`/`FAILED`/`跳过`/阶段追踪/心跳血量）、零损耗安全撤退（暂停 `1240,40` → 放弃战斗 `639,274` → 结束 `748,460`）以及结算页离开 `(126,660)` / 下一个难度 `(1180,593)`；
        - **Layer B 声明式编队与执行**：支持 `--plan <json>` 或 `--team1/--team2/--team3` 与 `--diff`/`--navigate`/`--pet`/`--team-setup`/`--boss-guide`/`--battle`/`--retreat`；默认 `--dry-run` 严格 0 点击输出完整执行计划，显式 `--execute` 才执行实机点击；全链路硬守卫严禁自动消耗生命之叶或天空石购买/恢复行动力；
      - **补全 2026-12-09 实屏标定坐标模板**：在 `references/adb-ops-templates.md` 新增 §10「降临本（战斗→赛季→降临）3队×4选3编队、宠物托管与战斗监控实测坐标模板」与 5 项实屏防踩坑清单，并配套 `scripts/test_advent_runner.py` 全量离线单测。
    - **实用角色实战套装优先铁律与 Check #15 机械硬门禁（v1.10.0）**：
      - **Phase B 分层防散件改造（`scripts/regear_pipeline.py` + `references/regear-policy-template.json` schema `1.10`）**：根治 v3.1 实盘配装将兼任祝福槽的实用角色（小泡芙、岚、沛伊拉、戴丝蒂娜、克劳乌等）按纯 ES 散件衣架填充导致 20/24 无 4 件套或克劳乌歪成高攻低血的事故；默认所有未显式列入 `pure_mule_heroes`（且未声明 `mode: "mule"` / `allow_offset_scrap: true`）的祝福角色一律视为实用角色（`mode: "combat"`），由精确组合求解器 `_solve_blessing_combat_build` 在剩余二档 `+15` 池中寻找合法 `4+2` 实战套装（仅显式 `allow_222: true` 接受 `2+2+2`）并满足角色定位约束（生命坦克/斗士/精灵师禁右三攻击%主属及攻%畸高血%过低倒挂、高速启动手优先速度鞋），在合法候选中再最大化 ES/GS；若剩余池无法凑出合法实战套装，**严禁静默降级为散件**，必须显式记入 `usable_blessing_unfilled` 与告警；
      - **新增 Check #15「实用角色禁无套装散件与定位自洽检查」（`scripts/regear_report.py` + `e7_cli.py`）**：保持 Check #1–#14 编号与语义 100% 兼容，升级至 15 项机械硬门禁；对 Phase A 与 Phase B 中所有已穿 6 件且未显式列入 `pure_mule_heroes` 的角色执行两项硬核验：(a) 套装完整性（P0 `USABLE_HERO_BROKEN_SET`，0 套装或仅零散 2 件套一律阻断）；(b) 基础定位自洽守卫（P1 `ROLE_STAT_INVERSION`，拦截 `hp_bruiser`/`hp_tank`/`soul_weaver` 穿攻击%右三或高攻低血倒挂及 `opener` 穿非速%鞋）；`e7_cli.py regear-report` 新增 `--pure-mule-heroes`/`--allow-222`/`--require-4-plus-2`，并在 CLI 摘要与交互式 HTML 报告中清晰呈现 Check #15 核验结果与受影响角色明细。
    - **原生托管、纯只读实屏巡检、官方主源攻略核验与降临情报/试阵矩阵集成（v1.11.0）**：
      - **通用原生托管战斗自动化（`scripts/delegate_runner.py` + `e7_cli.py delegate`）**：覆盖 `advent`/`hunt`/`altar`/`sidestory`/`rift` 五类副本；默认 `--dry-run`、硬锁 `max_leifs=0` 且 `allow_skystone=False`（天空石永久硬禁，消费叶子需同时传一致 `--max-leifs` 与 `--confirm-max-leifs`）；托管前置检查宠物同行（支持 `--auto-pet` 自动同行 `(88,639)->(482,616)`）与 1 次首通记录；强制勾选「优先使用持有的行动力 `(571,322)`」并像素/OCR 回读确认、按 `--energy-budget`（默认 80/格）校准滑块不超持有体力、开始/确认弹窗全量 OCR 禁词核验；提供 `--action start|status|collect` 与 `check_delegated_status()` 只读运行态查验（供跨游切换前安全核对）；
      - **纯只读零消耗实屏巡检器（`scripts/screen_inspector.py` + `e7_cli.py inspect`）**：内置 `ReadOnlyGuard`（严格只读动作白名单 + 写操作禁词与高危弹窗熔断）与 Fail-Closed 解析语义（未读到返 `null`/`UNCONFIRMED`，绝不伪装 `0` 或已完成）；集成 `--buffs`（大厅 Buff 与免费换装状态 + `assert_free_unequip()` 换装前置硬门禁）、`--blessing-slots`（采录当季星座的祝福 6 座 30 槽，支持 `--skip-universal` 与 `--out-blessing-json` 直接兼容 Check #12）、`--events`（活动中心逐页逐档核验与 `--urgent-days` 临期置顶告警）及 `--resources`（大厅核心资产与装备背包/保管箱容量），支持 `--mock-frames-dir` 离线走通与 `--execute` 实时只读采数；
      - **官方主源攻略核验与反二手摘要门禁（`scripts/fact_checker.py` + `e7_cli.py fact-check`）**：纯标准库实现来源四级分级（`PRIMARY_OFFICIAL` / `ACTIVE_COMMUNITY` / `BLOCKED_STALE` 硬拦 `epic7x.com` / `UNTRUSTED_SUMMARY` 硬拦 AI 与搜索摘要）、STOVE 官方公告正文拉取与 HTML/JSON/本地文本统一解析（支持 `E7_HTTP_PROXY` / `--proxy`）；内置卡池限定核验（`--mode banner`）、活动/维护时间窗提取与时区换算（`--mode schedule`）、规则前提断言与自动生成 `live_screen_todo`（`--mode premise`），输出 JSON+Markdown 证据卡并支持 `--strict-exit`（`FAIL=1`、`NEEDS_LIVE_SCREEN=2`）；
      - **降临首领三阶段情报采录与零损耗试阵矩阵（`scripts/advent_runner.py` + `e7_cli.py advent`）**：在既有降临编队与监控能力之上新增 `--dump-guide`（自动切换攻掠首领 P1/P2/P3 页签滚动采录并按 7 类机制规则提取结构化 JSON+Markdown 档案）与 `--trial-matrix`（硬锁零换装与零买体力，按候选阵容顺序试打记录推进深度/Boss 残血/5 类翻车归因，支持 `--max-failures` 连败熔断与 `--out-report` 输出对比排名表），与既有全部 `advent` 参数 100% 向后兼容。
    - **全链路实机自动化闭环与动态探测/图标匹配集成（v1.12.0）**：
      - **动态零硬编码环境探测与星座祝福纯图标 ZNCC 匹配器（`e7_fast_driver.py` + `screen_inspector.py` + `references/blessing_icons/README.md`）**：新增 `discover_adb_and_nemu()` 按「显式入参 > 环境变量（含 `E7_AES_CONFIG_JSON`）> AES 配置文件 > PATH > 只读注册表 > 通用盘符目录」自适应探测 ADB/MuMu/Serial；新增 `BlessingIconMatcher` 与 `export_blessing_icon_crops()`（支持 `E7_BLESSING_ICONS_DIR` 覆盖，11 张属性/职业无损灰度模板，`min_score>=0.78` + `min_margin>=0.06` Fail-Closed 门禁，缺模板或低置信绝不脑补）；
      - **按 ID 自动上锁解锁与钢铁工坊敲铁/炼金塔定向炼制（`lock_runner.py` / `e7_cli.py lock` + `craft_runner.py` / `e7_cli.py craft`）**：`lock` 支持 `--ids`/`--ids-file`/`--auto-i8`（自动保护 I8 四类边界件）、五元组核验、三态锁像素守卫与 `--unlock --confirm-unlock` 双重确认；`craft` 支持 `--mode forge`（10 连/单敲、金币/材料双底线、绿灯/赌速胚自动上锁回读）与 `--mode conversion`（套装+主属定向炼制、转换石预留底线），全链路严禁自动删/卖/萃废胚；
      - **属性变换石 6 重门禁实机打石状态机（`mod_runner.py` / `e7_cli.py apply-mod`）**：打通 Check #8 / `e7_cli mod` 到实机打石的最后一公里，强制执行 +15 满级、禁洗速度、非降分 `totGS>=0`、库存 `min_reserve` 底线、实机五元组核验与最终弹窗全量核验（0 禁词），支持原子断点续跑并配套 1700 次 M1–M3 属性测试；
      - **日清巡检、商店确认式购买与星座祝福 6 座 30 槽塞槽器（`daily_audit.py` / `e7_cli.py daily-audit` + `shop_auditor.py` / `e7_cli.py shop-audit` + `blessing_runner.py` / `e7_cli.py blessing-assign`）**：`daily-audit` 提供全程 `ReadOnlyGuard` 保护的大厅/活动/背包 4 子页签逐格清点 + 前后 Fribbels 导数增量对比与 `STATUS.md` 草案；`shop-audit` 覆盖暗影商会/降临交易所/支线商店只读清点与 `--approved-items` 确认式购买（天空石默认硬禁）；`blessing-assign` 前置纯内存 Check #12/#15 强门禁、永久硬禁重置与天空石消耗，支持断点续跑与 `>=1600` 分回读；全部 6 个新子命令均默认 `--dry-run` 严格 0 点击。
    - **换装引擎副词条 1–4 实测代价模型、三大卡顿热点强校验与套装弹窗绝对锚点（v1.12.1）**：
      - **副词条 1–4 实测筛选代价模型（`equip_runner.py:best_minimal_subs`）**：基于实机遥测参数（选 1 项副词条 `SUBSTAT_FILTER_STEP_COST_S=1.4s`、扫 1 格 `TILE_SCAN_COST_S=2.0s`、每超出 1 页 `GRID_PAGE_TILES=12` 附加 `EXTRA_PAGE_PENALTY_S=2.5s`）自动求解最优最小 1–4 项副属性子集，在同桶装备密集时自动增加过滤项直达前排格位、大幅降低翻页与扫格耗时；
      - **三大卡顿热点状态确认防连环错位**：新增热点 A（点击「更换装备」确认后轮询闭窗 + 按钮恢复灰态回读，超时重校验并安全重试防漏生效）、热点 B（退出管理装备页后轮询确认返回英雄页并兼作无未保存变更二次验证）、热点 C（进入管理装备页轮询确认右侧装备网格非加载空白/暗屏态，正常首帧即过零额外 sleep），配合格位点击视觉差分重试彻底消除低帧/卡顿引发的链式误点；
      - **套装多选弹窗绝对状态锚点（`is_set_popup_open()`）**：先 0ms 黑底像素预筛（`set_popup_black_patch` / `is_set_popup_dark_backdrop`）再经攻击/速度套装双 ROI OCR 确认弹窗真实开闭状态并适当放宽选项点击间隔，经 10 名角色实机 A/B 验证通过，`test_equip_runner.py` 新增 7 项（共 18 项）离线回归单测全绿。
    - **远征队全自动刷本与安全生命之叶补体模块集成（v1.13.0）**：
      - **新增模块 `scripts/expedition_runner.py` + `scripts/test_expedition_runner.py` + `e7_cli.py expedition`**（完全复用 `e7_fast_driver.py` 共享内存截屏、持久 `adb shell` 与本地 OCR，默认 `--dry-run` 严格 0 点击，经独立红队审查 `VERDICT: PASS` 与多波实机闭环验证）：
        - **主地图动态识图与招募轮转**：动态识别远征主地图 3 张首领通缉卡（不写死固定位置）及默认首领→远征队槽位映射（支持 `--team-map` / `--team-names` 覆写）；优先非公开招募（邀请通缉）、兜底公开招募并支持下滚扫第 2 页与自动刷新防死循环，覆盖阶段 `1/2/3`（可选 `--prefer-high-level`）；
        - **单房间严格只打 1 次四重硬锁（`once_per_room`）**：招募列表状态与已完成房间键去重、房间页已参加拦截、准备战斗页已参加拦截、战后记录闭环，杜绝同一房间重复耗体；灰态扫荡自动回退进战（`--allow-sweep` 默认关闭）；准备页以 5 队亮蓝高亮像素相对比对切队并防卡顿重复点击 `战斗开始`；
        - **天空石永久硬禁 + 生命之叶 3 重像素硬锁与双确认上限**：`ALLOW_SKYSTONE_HARD_LOCK=False` 拦截所有天空石绕过与按钮禁词；默认 `--max-leifs 0`（体力不足优雅取消停机 `OUT_OF_STAMINA`）；仅当 `--max-leifs N` 与 `--confirm-max-leifs N` 相等，且左卡 `(495,372)` 奶油黄选中边框 + 绿叶图标 + `80`/持有 `>0` 3 重像素硬锁全通过时才允许点击购买 `(748,550)`，购后核验弹窗关闭且顶栏天空石 ROI `(875,16,962,52)` 未下降（下降即 `SKYSTONE_DECREASED_ABORT` 熔断）；
        - **双帧旋转 AUTO、被抢杀自愈与一键领奖**：战斗右上 `🔄A (1126,36)` 采用 0.35s 双帧旋转差分 + 连续 2 轮静止门禁防误关 AUTO 并隔离战中 HUD 伤害量误判；被抢杀/远征结束弹窗自动点击 `点击关闭 (642,479)` 跳过继续；按 `--claim-interval` 与收尾自动回主地图点击 `查看全部结果 (861,665)` 领奖并落盘 JSON + Markdown 审计与断点续跑 checkpoint；完整 1280×720 坐标标定见 `references/adb-ops-templates.md` §13。
    - **纯 3 远征像素极速轮转引擎（v1.14.0）**：
      - **0.57ms 像素状态分类器（`classify_screen_pixels`）**：热路径彻底摆脱 4.3s 全屏 DBNet OCR（单步检测实测 `106×–365×` 提速、0 大模型读图、兼容 NumPy 与纯 Python 2D list、`frame=None` 优雅回退），覆盖 `r0_mean`/`lit_rows`（招募行亮起 `>=22.0`）、`map_green`（主地图右下绿按钮）、`slot_blue`（准备页 5 槽亮蓝）、`leaf_green`（体力弹窗绿叶）、`hp_green`（战斗顶栏首领血条）与 `tab_active_gold`（招募页 3 页签暖金激活校验）；
      - **防卡顿数据刷新就绪强门禁 + 13ms 单行微裁扫描**：`_wait_recruit_list_ready()` 严格区分「行已渲染（`row_mean>=22.0`）」「网络加载中（无行且无空提示，持续轮询不误判空列表）」与「服务器确认空列表（`r0_mean<15.0` 且 `(805,395,1025,440)` 明确读出 `没有招募`）」；`scan_recruit_rows_fast()` 仅对亮起行跑 4 框 13ms `ocr_line()`（阶段/人数/入场/发现者），空行 0 OCR 直接跳过；
      - **战斗零全屏 OCR 监控 + 3 远征 × 3 难度零死等轮转**：战斗期间只要 `hp_green >= 800` 全程 0 次全屏 `ocr_boxes()` + 纯像素 0.35s 双帧 AUTO 校验，血条消失后用微裁 `ocr_line()` 秒识结算并直点左下 `远征队列表 (129,660)`；默认开启 `--fast-rotate`（地图私邀 `poster_count > 0` 优先、阶段 `3/2/1` 全收且默认 `3>2>1` 优先、刷新冷却中 0 等待直切下只首领、`--max-refreshes` 默认 `1`、`--max-empty-cycles` 默认 `6`，可用 `--no-fast-rotate` 回退传统单首领深刷），全部硬安全红线（天空石永久硬禁、生命之叶 3 重硬锁与双确认、单房仅打 1 次四重硬锁、`--dry-run` 严格 0 点击）100% 保留，`test_expedition_runner.py` 扩展至 51 项回归测试全绿。
    - **统一异常反馈单系统、分级重登异常自愈状态机与远征自愈闭环（v1.15.0）**：
      - **统一异常反馈单系统（`scripts/fault_tracker.py` + `e7_cli.py faults`）**：提供 `list / show / resolve / export` 全套管理命令；按 `(script, error_code, page_state, normalized_message)` 生成 12 位稳定指纹去重累加 `count`（`FIXED` 再次复现自动重开 `OPEN`），全字段隐私/路径/IP/Token 自动脱敏、并发锁与原子写入 `index.json` + `OPEN_FAULTS.md`，默认存储目录 `E7_FAULT_DIR` 或 `~/.weicoz-e7/faults`；
      - **分级重登/异常自愈状态机（`scripts/e7_recovery.py` + `e7_cli.py recover`）**：13 态画面分类器精准识别版本服失败、`code:301/302`、断线重试弹窗、标题页、登录公告/签到/促销弹窗、大厅、战斗菜单、赛季大厅、远征主地图与骑士团（拆出强促销弹窗词与常驻导航商店词消除假阳）；遇普通断线先点重试（`--max-tap-retries 2`），遇连续错误码或版本服失败在 `--max-cold-restarts 1` 上限内执行冷重启，重启后仍断联立即 Fail-Closed（`NETWORK_UNREACHABLE_AFTER_RESTART`）并自动写故障单；永久硬禁点击任何商店/礼包/天空石/召唤/充值/购买按钮，进游后按 `--target lobby|battle|season|expedition_map|guild_war` 安全导航，默认 `--dry-run` 严格 0 点击 0 重启；
      - **远征执行期自动记单、进战网络快检与可选纯网络自愈**：`expedition_runner.py` 在 `--execute` 捕获 `ExpeditionSafetyError` 时自动调 `fault_tracker.record_fault()` 写单并在错误报告附带 `fault_ticket`（`--dry-run` 严格 0 写入，支持 `--no-record-faults`/`--fault-dir`）；`_start_battle_with_stamina_guard()` 进战加载轮询实时识别「网络连接异常 / 点击重试 / 与服务器的连接已中断」等弹窗立即返回 `NETWORK_ERROR_POPUP`；新增可选 `--auto-recover` 与 `--max-net-recoveries`（默认 `0` 保持 Fail-Closed，显式开启仅对纯网络类 `NETWORK_ERROR_POPUP` 调 `e7_recovery` 回到远征主地图续刷，绝不绕过天空石/生命之叶/`once_per_room`/干跑硬红线）。
    - **断线每 3 分钟自动连线检测与连通秒冷重启重登续跑（v1.16.0）**：
      - **轻量 HTTPS/TLS 连通性探针与有界 3 分钟守候（`scripts/e7_recovery.py` + `e7_cli.py recover`）**：新增纯标准库零第三方依赖探针 `probe_connectivity()`（`HEAD`，405 自动回退极小字节 `GET`；URL 优先级 `--probe-url > E7_CONNECTIVITY_PROBE_URL > https://page.onstove.com/` 并严格限定 `http/https` scheme；代理优先级 `--proxy-url > E7_PROXY_URL > HTTPS_PROXY/HTTP_PROXY > 直连`，严禁硬编码私有端口；TLS 握手成功且收到任意非 5xx HTTP 状态码即判定 `online=True`，异常/5xx 自动调用 `fault_tracker.sanitize_text` 脱敏）；新增有界巡检 `wait_for_connectivity()`（默认关闭保持 Fail-Closed，显式开启 `--wait-reconnect` 后冷重启仍断联时每 `--reconnect-interval-s 180` 检测一次，一旦报通立刻重置本轮网络计数并触发 `am force-stop` + `launch_app` 重登直达 `--target`；受 `--max-reconnect-probes 20` / `--max-reconnect-wait-s 3600` / 连通重登连续失败 2 轮三重上限熔断返回 `RECONNECT_WATCH_TIMEOUT` 并写入含脱敏 `reconnect_probe_log` 的结构化故障单；`--dry-run` 严格 0 sleep 0 探测 0 点击）；
      - **远征任务级无缝接入（`scripts/expedition_runner.py` + `e7_cli.py expedition`）**：新增 `--wait-reconnect`、`--reconnect-interval-s`、`--max-reconnect-wait-s`、`--max-reconnect-probes`、`--probe-url`、`--proxy-url`（传 `--wait-reconnect` 且 `max_net_recoveries==0` 时自动安全提升至 `2` 并在策略/日志明示，严禁绕过 `--dry-run`、天空石永久硬禁、生命之叶双标确认与 `once_per_room=True` 四大红线）；进战加载或战斗监控捕获持续 `NETWORK_ERROR_POPUP` 后自动透传给 `E7RecoveryRunner` 守候至连通重登回 `expedition_map`，完整保留已跑 `runs`、`leifs_used`、`skystones_before/after` 与 `completed_room_keys` 继续跑完剩余场次，JSON/Markdown 报告新增 `reconnect_probes_total`、`reconnect_wait_elapsed_s` 与 `net_recovery_log` 明细。
    - **可选接入 `weicoz-local-ai-suite` 失败现场只读视觉诊断附注（v1.17.0）**：
      - **零依赖轻量适配器（`scripts/local_ai_diag.py`）**：纯 Python 标准库实现，仅从 `LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT` 或本机已安装的 `weicoz-local-ai-suite` CLI（兼容 `~/.agents/skill-tiers/library/weicoz-local-ai-suite` 与 `~/.agents/skills/weicoz-local-ai-suite`）发起只读诊断，零硬编码私有 IP/端口/Token/路径；提供 `diagnose_unknown_screen(image_path, context_hint, enabled=False, timeout_s=8.0)` 提取 OmniParser 控件 Top-N、可选 Qwen3-VL-4B 目标坐标候选与 `d3-mini` 5 类故障归因（`network_disconnect` / `maintenance` / `ui_drift` / `popup_overlay` / `script_bug`），全部输出经 `fault_tracker.sanitize_text` 脱敏并限制 4KB 体积防膨胀；未配置、退出码 2/3、HTTP 503 内存护栏或超时时绝对优雅降级，永不抛未捕获异常、永不重跑热循环；
      - **故障单与恢复状态机 opt-in 接入（`fault_tracker.py` + `e7_recovery.py` + `e7_cli.py recover`）**：`fault_tracker.record_fault()` 新增可选 `local_ai_diag=None` 参数（100% 向后兼容既有 schema 与指纹去重，自动脱敏限容并在 `OPEN_FAULTS.md` 输出只读摘要）；`recover` 新增默认关闭的 `--local-ai-diag` 与 `--local-ai-timeout`（默认 `8.0s`），仅在失败写单路径（`UNKNOWN_SCREEN_TIMEOUT` / `MAX_STEPS_EXCEEDED` / 断线失败）且存在现场截图时写入附注，日常热路径与 `--dry-run` 严格 0 延迟 0 调用，严禁将小模型输出直接用于点击或消费决策。
    - **恢复状态机 15 态加固与故障单稳定根因指纹去重（v1.17.1）**：
      - **桌面脱离检测与受控拉起（`APP_NOT_IN_FOREGROUND`）**：在 `e7_recovery.py` 最高优先级支持只读 ADB `dumpsys` 前台包名探针（`parse_foreground_package()` + 可注入 `foreground_pkg_fn`，探针异常/离线安全降级不阻断游戏内恢复）与纯 OCR 安卓/MuMu 桌面特征兜底，彻底消除桌面「Play商店」误判 `LOGIN_POPUP` 连按 BACK；命中后受控拉起目标包名并在 `--max-app-launches`（默认 `2`）超限时 Fail-Closed 返回 `APP_LAUNCH_LIMIT_EXCEEDED`。
      - **客户端强制更新零副作用熔断（`APP_UPDATE_REQUIRED`）与 BACK 无进展早停（`POPUP_DISMISS_STALLED`）**：覆盖简/繁/英客户端强更弹窗高置信短语且严防误伤普通公告/促销/大厅，命中时即使启用 `--wait-reconnect` 也立即 Fail-Closed（0 点击/0 BACK/0 冷重启/0 联网探针）；`LOGIN_POPUP` 连续无进展 BACK 达到 `--max-popup-back-stagnation`（默认 `4`，忽略状态栏时钟跳变）即早停写单，避免白耗步数。
      - **同根因指纹防分裂（`fault_tracker.py` + `e7_recovery.py`）**：`e7_recovery.py` 不再将原始噪声 OCR 拼入 `VERSION_SERVER_ERROR` 错误消息；`fault_tracker.py` 增强 `normalize_message()`（折叠嵌入 OCR 括号串、应用版本/节点后缀 `HK`/`SG`、动态目标与步数指标）并为稳定根因错误码按规范键生成一致指纹（保留 `code:301/302` 等子错码区分度），同时 100% 向后兼容读取与 `resolve` 历史旧 `fault_id` / `fingerprint` 故障单。

---

## 四、各阶段推荐游戏内自动整理参数（`sync-aes` 唯一真源）

以下参数定义于 `references/gear_rules.json` 的 `account_stages.stages.*.auto_arrange`，同时服务于游戏内手动设置、`clean-bag`/`clean-vault` 与 `e7_cli.py sync-aes`：

| 账号阶段 | 处置模式 (`GearMode`) | 分数上限 (`EquipmentScore`) | 英雄紫装保护 (`HeroSpeed`) | 传说红装保护 (`LegendarySpeed`) | 必选右三固值 (`FlatMainStatExceptSpeed`) | 不选异界传说 (`ExcludeOtherworldLegendary`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`early`（前中期）** | `Extract` | **`24`** | `≥ 3` | `≥ 3` | `false` | `true` |
| **`mid_late`（中后期）** | `Extract` | **`24`** | `≥ 3` | `≥ 3` | `false` | `true` |
| **`endgame`（大后期）** | `Extract` | **`26`** | `≥ 4` | `≥ 3` | `false` | `true` |

> **原生 UI 安全提醒（I8 形式化验证结论）**：游戏原生「快速选择」对红/紫装共用同一条 `EquipmentScore` 滑块且无套装排除项。使用原生快速选择一键清 `+0` 垃圾前，请先锁定以下四类边界件：紫装 `+0` 绿灯胚（ES 21–25）、大后期紫装武/头 3 速赌速胚、稀缺套 1.0 ES 容差边缘件、以及版本新增未知套装。已知普通/充裕套 Lv85+0 红装已通过 I8 证明零误伤。

---

## 五、端到端最优 6 步流水线 SOP（清废胚 → 强化 → 敲铁炼制 → 重铸 → 一括配装 → 变换石后置）

> **前置准备**：开刷前用 `e7_cli.py sync-aes --json "<导出.json>" --dry-run` / `--apply` 同步安全自动整理参数；整理前在游戏内打开一次「装备保管箱」并用 `e7_cli.py capture` 抓包采数。

每次完整装备整理与练度提升周期，严格按以下 6 步推进，最大化资源利用率并杜绝变换石提前浪费与旧 `+15` 误卖：

1. **步骤 1｜先清 `+0` 废胚（不拆卖旧 `+15`）**
   - 运行 `e7_cli.py audit` 与 `e7_cli.py eval` 列出待清理明细并获用户明确授权；
   - **单件垃圾装金丝雀验证通过后再放量**，仅清理真正占格的 `+0` 废胚与已确认止损的半成品（`+3~+12`），回收强化粉、金币与炼制核心；已穿戴旧 `+15` 零占格默认原样保留，绝不轻易出售满级 `+15` 成品。
2. **步骤 2｜全量强化库存高优神胚 / 赌速胚 / 半成品**
   - 优先强化当前库存中已筛选出的高优 `+0` 赌速胚（轨道 B）、绿灯红胚（轨道 A）与绿灯半成品；
   - 每段（`+3 / +6 / +9 / +12`）用 `e7_cli.py eval --single "..."` 或确定性状态机 `e7_cli.py batch-enhance`（原生「批量强化」波次提速 20–40x，5 重硬代码安全门禁 + Fail-Closed 熔断，默认 `--dry-run`）实时执行 v2.2 止损。
3. **步骤 3｜按强化后新缺口集中敲铁 / 炼制并连续强化**
   - 结合强化后暴露的套装稀缺度与部位高速短板顺序，集中消耗材料敲铁与炼制右三件主属，并连续强化、即时止损。
4. **步骤 4｜集中进钢铁工坊无损重铸达标 `Lv85+15`**
   - 统一重铸 `recommend_reforge` 榜单中达标的 `Lv85+15` 优质成品（按 `estimate_reforged_lv90()` + `AccountProfile` 动态阈值 `reforged_es >= reforge_cull_es` 或高速/未知套保护，与 Fribbels 0 差异）；
   - 通过 `e7_cli.py reforge` 执行真机无损重铸（默认 `--dry-run`）：按 `code` 前缀确定性路由并自动过滤 `eus*` 不可重铸装、部位蓝光幂等检测 + 内置精准筛选直达第 1 格（禁止盲翻）、每件前顶栏在页守卫防跨日切大厅、点击确认前必对最终确认弹窗执行 `4/4` 全副词条 + 主属 + `200` + 对应精髓全称 + `只能重铸1次` + 零禁词全量核验，并以 `0.65s×6` 动态轮询完成页。
5. **步骤 5｜打开一次保管箱抓 1 次终版全量包 → Fribbels 原生一括最优配装 → 对抗审查与透明 HTML 确认**
   - 全部强化与重铸完毕后，游戏内打开一次装备保管箱并执行 `capture` 生成终版全量导出 JSON；
   - 经 `fribbels` MCP（或 `E7_FRIBBELS_CTL`）调用原生 `backend.jar` 全员一括最优零冲突配装；
   - 运行 `e7_cli.py regear-report` 完成 7 项确定性预审与交互式 HTML 生成，并派发**独立只读子代理（Antigravity / Claude Code，不使用 Codex）**按 [`references/regear-review-checklist.md`](./references/regear-review-checklist.md) 逐一审查 7 大维度；若发现 P0/P1 必须重算收敛并经复审通过；
   - 交付交互式 HTML 审核报告由用户逐角色批复确认并归档配装思路后，才可执行游戏内换装；T0/T1 主力换装替换下来的二档 `+15` 成品优先**梯次下放给 PvE 工具人、远征/迷宫或 2 线/仓管角色作「零占格衣架」**，并同步账号状态文档。
6. **步骤 6｜最后一步才动变换石（严守 `min_reserve` 底线）**
   - 仅对最终配装器选入上场的高收益成品、严格在 `min_reserve` 预留底线（默认留 2 颗、`Speed` 留 3 颗）内用 `e7_cli.py mod` 与 `fribbels_optimize(use_substat_mods=True)` 点对点微调；
   - **绝不在强化前消耗、绝不清空变换石库存**。

---

## 六、环境变量与常用命令

所有环境变量模板集中收录于仓库根目录 [`.env.example`](../../.env.example)（全部可选或按需配置，零硬编码）：

| 环境变量 | 用途 | 备注 |
| :--- | :--- | :--- |
| `E7_GEAR_RULES_PATH` | 覆盖单一规则真源 `gear_rules.json` 路径 | 留空默认加载本 Skill `references/gear_rules.json` |
| `E7_AES_CTL` | AutoEpicSeven `aesctl.py` 路径 | 供 `sync-aes` 与 `driver-status` 调用 |
| `E7_AES_API_URL` | AutoEpicSeven 本机控制 API 地址（如 `http://127.0.0.1:22670`） | 备选于 `E7_AES_CTL`，配合 `E7_AES_API_TOKEN` |
| `E7_AES_CONFIG` | AutoEpicSeven 配置实例名 | 可选，未设时使用 AES 默认配置 |
| `E7_AES_CONFIG_JSON` | AutoEpicSeven 实例配置 JSON 路径 | 可选，供 `e7_fast_driver.discover_adb_and_nemu` 自动解析 Serial/MuMu/ADB |
| `E7_FRIBBELS_CTL` | Fribbels `fribbelsctl.py` 路径 | 供统一驱动状态探测与原生配装编排 |
| `E7_FRIBBELS_DIR` | Fribbels 安装目录 | 自动读取 `herodata.json` 与简体中文译名表 |
| `E7_FRIBBELS_API_URL` | Fribbels 解包接口地址 | 可选，留空使用官方公开端点 |
| `E7_EXPORT_JSON` | 最新实时导出 JSON 默认路径 | `analyze`/`eval`/`audit`/`sync-aes` 通用默认输入 |
| `E7_ADB_PATH` / `E7_ADB_SERIAL` | 模拟器 `adb` 路径与设备序列号 | 纯 ADB 操作与清包入口 |
| `E7_NEMU_FOLDER` / `E7_NEMU_INSTANCE_ID` | MuMu 12 安装目录与多开实例号（默认 `0`） | 启用 `external_renderer_ipc.dll` 共享内存极速截屏（约 5 ms/帧） |
| `E7_CAPTURE_BACKEND` | 截屏通道策略 | `auto`（默认：`nemu_ipc` → `adb_stream` → `adb_pull`）或显式指定 |
| `E7_PACKAGE_NAME` / `E7_ANDROID_PACKAGE` | 游戏包名（抓包 / 重登自愈） | 国际服默认 `com.stove.epic7.google` |
| `E7_PKTMON_COMP_ID` | Windows `pktmon` 网卡组件 ID | 留空先用 `capture --list-nics` 查询 |
| `E7_LOG_DIR` | 清包截图与预演日志目录 | 默认当前目录 `e7_logs/` |
| `E7_FAULT_DIR` | 统一异常反馈单存储目录 | 可选，默认 `~/.weicoz-e7/faults` |
| `E7_CONNECTIVITY_PROBE_URL` | 断线连线检测探针 URL（`--wait-reconnect`） | 可选，仅允许 `http/https`，留空默认 `https://page.onstove.com/` |
| `E7_PROXY_URL` | 断线连线检测探针代理 URL | 可选，优先级高于 `HTTPS_PROXY`/`HTTP_PROXY`，留空按系统环境变量或直连（严禁硬编码私有端口） |
| `E7_HTTP_PROXY` | 官方公告核验可选 HTTP/HTTPS 代理 | 可选，供 `fact-check` 拉取 STOVE 公告（`--proxy` 优先覆盖） |
| `E7_BLESSING_ICONS_DIR` | 星座的祝福 11 张属性/职业 ZNCC 模板目录 | 可选，覆盖默认 `references/blessing_icons/` |
| `LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT` | 可选本地多模态异常诊断网关配置（`recover --local-ai-diag`） | 可选，与 `weicoz-local-ai-suite` 共用；未配置时静默跳过，严禁硬编码私有 IP/端口/Token |

### 常用命令速查

```powershell
$CLI = "skills/weicoz-epic-seven/scripts/e7_cli.py"

# 0) 统一驱动与环境脱敏体检
python "$CLI" driver-status

# 1) 按当前账号阶段预览/同步 AutoEpicSeven 自动整理安全参数
python "$CLI" sync-aes --json "<export.json>" --dry-run
python "$CLI" sync-aes --stage mid_late --dry-run
python "$CLI" sync-aes --json "<export.json>" --apply

# 2) 抓包导出 / 体检 / 强化止损 / 结构审计
python "$CLI" capture --list-nics
python "$CLI" capture --comp-id <ID> --out "<export.json>" --min-heroes 100 --expect-lv90-ids "<reforge_audit.json>"
python "$CLI" analyze --json "<export.json>"
python "$CLI" eval --json "<export.json>"
python "$CLI" eval --single "lv=85 rank=紫 enh=9 set=暴击套 gear=项链 main=暴击伤害% subs=速度:12:4,攻击%:7:1,生命%:6:1"
python "$CLI" mod --json "<export.json>"
python "$CLI" mod --single "lv=90 rank=红 enh=15 set=速度套 gear=头盔 main=固定血 subs=攻击%:24:3,暴击率%:12:2,速度:12:3,固定攻:45:1"
python "$CLI" audit --json "<export.json>"
python "$CLI" regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
python "$CLI" regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --rationales "<rationales.json>" --out-html "<review.html>" --out-audit-json "<audit.json>" --strict-exit
python "$CLI" equip --base "<base.json>" --plan "<plan.json>" --raw-export "<raw.json>" --summary "<summary.json>" --waves "Wave1-T0,Wave2-T1" --only "Mediator Kawerik" --checkpoint "<equip_ckpt.json>" --dry-run
python "$CLI" advent --plan "<advent_plan.json>" --diff hell --navigate --pet --team-setup --battle --dry-run
python "$CLI" advent --diff hard --team1 "front:英雄A:ice:knight,back:英雄B:ice:manauser,top:英雄C:ice:ranger" --team-setup --dry-run
python "$CLI" advent --diff hell --dump-guide --out-report "<boss_guide>" --dry-run
python "$CLI" advent --trial-matrix "<trial_matrix.json>" --max-failures 2 --out-report "<trial_report>" --dry-run
python "$CLI" advent --diff hell --retreat --dry-run
# 2.1) 远征队像素极速轮转与安全生命之叶补体（默认 --dry-run、--fast-rotate、--max-leifs 0，天空石永久硬禁）
python "$CLI" expedition --bosses all --levels 1,2,3 --max-runs 30 --max-empty-cycles 6 --dry-run
python "$CLI" expedition --bosses moroi,symaqus,gigantes --levels 1,2,3 --team-map "moroi=5,symaqus=3,gigantes=4" --dry-run
python "$CLI" expedition --bosses all --max-runs 15 --max-leifs 2 --confirm-max-leifs 2 --auto-recover --max-net-recoveries 2 --out-dir "<logs>" --dry-run
python "$CLI" expedition --bosses all --max-runs 30 --wait-reconnect --reconnect-interval-s 180 --max-reconnect-wait-s 3600 --max-reconnect-probes 20 --dry-run --json-out
python "$CLI" expedition --bosses moroi --no-fast-rotate --max-refreshes 8 --dry-run
# 2.2) 分级重登异常自愈（含断线每 3 分钟自动连线检测与可选本地视觉诊断附注）与统一异常反馈单管理（默认 --dry-run 严格 0 点击 0 重启 0 探测 0 本地 AI 调用）
python "$CLI" recover --target expedition_map --dry-run --json-out
python "$CLI" recover --target expedition_map --dry-run --local-ai-diag --json-out
python "$CLI" recover --target expedition_map --wait-reconnect --reconnect-interval-s 180 --max-reconnect-wait-s 3600 --max-reconnect-probes 20 --dry-run --json-out
python "$CLI" recover --target lobby --max-tap-retries 2 --max-cold-restarts 1 --dry-run
python "$CLI" faults list --status OPEN --json-out
python "$CLI" faults show FLT-xxxxxxxxxxxx --json-out
python "$CLI" faults resolve FLT-xxxxxxxxxxxx --note "已修复根因" --commit <sha>
python "$CLI" faults export --status ALL --out "<faults_export.json>"
python "$CLI" delegate --mode advent --action start --energy-budget 400 --current-energy 480 --dry-run
python "$CLI" delegate --action status --json-out
python "$CLI" inspect --all --out-json "<inspect.json>" --out-blessing-json "<blessing_slots.json>" --out-md "<inspect.md>" --dry-run
python "$CLI" fact-check --mode banner --stove-id 10773265 --hero "<HeroName>" --single-official --strict-exit
python "$CLI" fact-check --mode premise --local-file "<notice.html>" --claims-json "<claims.json>" --strict-exit
python "$CLI" lock --export "<export.json>" --auto-i8 --dry-run
python "$CLI" craft --mode forge --hunt wyvern --slot weapon --max-crafts 10 --dry-run
python "$CLI" craft --mode conversion --set 速度套 --slot 鞋子 --main 速度 --max-count 1 --dry-run
python "$CLI" apply-mod --plan "<mod_plan.json>" --export "<export.json>" --dry-run
python "$CLI" daily-audit --prev-export "<prev.json>" --curr-export "<curr.json>" --skip-screen --dry-run
python "$CLI" shop-audit --shop shadow_merchant --dry-run
python "$CLI" blessing-assign --plan "<blessing_plan.json>" --dry-run

# 3) 安全清仓与背包内置筛选（默认 --dry-run，必须先列明细表获授权 + 单件垃圾装金丝雀验证后才可执行）
python "$CLI" clean-bag --dry-run
python "$CLI" clean-vault --dry-run
python "$CLI" find-bag --set 速度套 --main 速度 --sub 暴击率% --view detail --dry-run
python "$CLI" vault-move --export "<export.json>" --limit 20 --dry-run
python "$CLI" select-batch --export "<export.json>" --location bag --out-registry "<batch_registry.json>" --dry-run
python "$CLI" batch-enhance --registry "<batch_registry.json>" --stage mid_late --max-stage 15 --out-dir "<logs>" --wave-label "wave1" --dry-run
python "$CLI" reforge --export "<export.json>" --out-dir "<logs>" --dry-run
```

---

## 七、不可违背的安全防呆铁律

1. **先列明细表、获用户明确授权后再萃取/出售（硬红线）**
   - 任何涉及装备萃取或出售的实机操作——**包括 1 件金丝雀测试装、快速选择清理或按表批清**——动手前必须先向用户展示完整装备明细确认表（套装、部位、等级强化、品质、主属性、全部副属性、估 ES/GS、判定原因与拟执行动作），**拿到用户明确授权后才可执行萃取/出售**；未获授权严禁删除任何装备。
2. **实机批量操作前必须单件垃圾装金丝雀验证并沉淀回 Skill（硬红线）**
   - 任何实机批量装备脚本（清包 / 萃取 / 出售 / 强化 / 敲铁 / 重铸）在正式放量执行前，必须先挑选 **1 件 100% 无争议底层垃圾装**（且先经第 1 条列明细表获授权）完成端到端金丝雀实测：**校准按钮坐标 → 四元组 OCR 核对 → 二次确认弹窗 OCR 核对 → 完成后库存/结果回读**；
   - 确认无坐标偏移、无误选异常，并将修正后的坐标与流程沉淀回本 Skill（`references/adb-ops-templates.md` 与对应脚本）后，才允许放量批量执行。
3. **技术层多重熔断**
   - `clean-bag` / `clean-vault` 默认 `--dry-run`，默认参数全部动态读取 `gear_rules.json`（支持 `--stage`），内置 `mCurrentFocus`/`mFocusedApp` 精确前台校验、`1280x720` 分辨率校验、保管箱进入视觉校验、复选框点击后二次截屏回读确认、`--confirm-xy` 坐标范围校验；缺失 `Pillow` 时执行模式 fail-closed 直接报错中止，未传 `--confirm-xy` 强制停在游戏二次确认弹窗；
   - `audit` 识别 `locked` 与 Fribbels 原始锁键 `l`，严禁已锁装进入任何淘汰清单，并主动告警同外观 UI 碰撞组；
   - 严守 PvP/PvE 防拆装铁律（详见 [`references/pve-safety.md`](./references/pve-safety.md)），绝不拆现役 PvP 主力装备给 PvE 工具人。
4. **换装前强制透明 HTML 确认与独立子代理对抗式审查（硬红线）**
   - 任何全员/分波次换装与 Step 6 变换石精修，必须先跑 `e7_cli.py regear-report` 过 7 项确定性预审并经独立只读子代理（Antigravity / Claude Code，不用 Codex）完成 7 维度对抗式复审（P0/P1 必收敛）；
   - 必须向用户交付交互式 HTML 审核报告（逐角色配装思路、取舍、8 维全数据对比、6 部位逐件来源与原装对照、Step 6 清单与一键审批回执），拿到逐角色确认后方可实机拆穿装或消耗变换石，详见 [`references/regear-review-checklist.md`](./references/regear-review-checklist.md)。
5. **实机执行逐人/逐批实时汇报铁律（硬红线）**
   - 凡执行实机换装（`equip`）、打铁/重铸（`reforge`）或批量强化（`batch-enhance`），每完成 **1 名角色** 或 **1 批装备** 必须立即输出一条实时进度反馈（包含完成明细、本轮耗时、金币/精髓消耗与累计进度），不得长时间静默跑完全程后才统一回报；
   - 全部批次结束后再统一输出最终汇总报告与总耗时统计（含分阶段耗时与审计文件落盘路径）。
6. **星座的祝福先实屏核对当季 6 座 30 槽再填槽（硬红线）**
   - 依 STOVE 官方公告 10773265（2025-06-05）与实证，祝福面板为 **6 座×5 槽=30 槽**（5 属性 Boss 各 1 座 + 1 通用星座，通用星座可选跳过即 25 槽），每槽带「星座 + 属性 + 职业」硬限制与 `1×/2×` 倍率，噩梦仅需 2 级祝福 `1600` 分且支持天空石重置（冷却 7 天）；
   - 启用 Phase B 填槽或运行 `regear-report --blessing-json` 前，**必须先实屏核对当季 6 座 30 槽的属性/职业/倍率图标**并写入策略 `slots`；严禁沿用旧版 12 星座 60 槽假设或跳过属性/职业核验盲填。
7. **降临本自动化零自动买体力硬红线**
   - `e7_cli.py advent` 默认 `--dry-run` 严格 0 点击，显式 `--execute` 才操作实机；
   - 策略校验（`assert_no_auto_stamina_refill`）、开战前、战斗轮询与结算期全链路禁止自动消耗生命之叶（叶子）或天空石购买/恢复行动力，检测到行动力不足/买体力弹窗立即安全取消/关闭并中止（`STAMINA_EXHAUSTED_ABORT`）。
8. **实用角色实战套装优先与禁散件衣架硬红线**
   - 任何未显式列入 `pure_mule_heroes`（或 `mode: "mule"` / `allow_offset_scrap: true`）的角色均视为实用角色，Phase B 祝福填槽必须凑完整 `4+2` 实战套装（仅 `allow_222: true` 放行 `2+2+2`）并满足定位约束，凑不出时**严禁静默降级为散件**，必须显式记入 `usable_blessing_unfilled` 与告警；
   - `regear-report` Check #15 对 Phase A/B 全部 6 件实用角色强制拦截无 4 件套散件（P0）与定位倒挂（P1）。
9. **远征队自动化单房只打 1 次、天空石永久硬禁与生命之叶 3 重像素硬锁红线**
   - `e7_cli.py expedition` 默认 `--dry-run` 严格 0 点击，显式 `--execute` 才操作实机；单房间强制 `once_per_room=True` 四重硬锁，绝不重复耗体复打同一房间；
   - **天空石永久硬禁（`ALLOW_SKYSTONE_HARD_LOCK=False`）**：拒绝一切天空石配置键或按钮禁词；默认 `--max-leifs 0` 遇行动力不足直接点取消 `(530,550)` 优雅停机；仅当 `--max-leifs N` 与 `--confirm-max-leifs N` 为相等正整数，且左卡 `(495,372)` 奶油黄选中边框 + 绿叶图标 + `80`/持有 `>0` 3 重像素硬锁全通过时才允许购买生命之叶，买后必复核顶栏天空石未下降（下降即 `SKYSTONE_DECREASED_ABORT` 熔断）。
10. **重登自愈消费禁词硬锁、有界连线守候与异常反馈单零隐私落盘红线**
    - `e7_cli.py recover` 默认 `--dry-run`（0 点击 0 重启 0 sleep 0 联网探测 0 本地 AI 调用），`SKYSTONE_FORBIDDEN_KEYWORDS` 永久硬禁点击商店/礼包/天空石/召唤/充值/购买，冷重启硬上限 `--max-cold-restarts 1`；冷重启后仍断联默认立即 Fail-Closed 并写单，显式开启 `--wait-reconnect` 后每 180s 自动连线探测并在连通后立即冷重启重登，严格受 `--max-reconnect-probes 20` / `--max-reconnect-wait-s 3600` / 连通重登 2 轮上限熔断返回 `RECONNECT_WATCH_TIMEOUT` 绝不死循环；可选 `--local-ai-diag` 默认关闭，仅在失败写单且存在现场截图时只读生成控件/坐标/归因附注，退出码 2/3/503/超时一律优雅降级，严禁将小模型输出直接用于点击或消费决策；
    - `expedition` 默认 `--max-net-recoveries 0`（不自动重登），显式开启 `--auto-recover` 或 `--wait-reconnect` 时仅对纯网络类 `NETWORK_ERROR_POPUP` 触发自愈并完整保留已跑/用叶/天空石/房间去重状态，绝不绕过任何天空石/生命之叶/`once_per_room`/干跑硬红线；`fault_tracker` 在 `--dry-run` 下严格 0 写入，所有故障单自动脱敏用户路径/IP/凭据。

---

## 八、验证、基准与形式化证明（`weicoz-verify`）

```powershell
# 1) 字节码编译检查（全量 scripts/*.py）
python -c "import glob, py_compile; [py_compile.compile(p, doraise=True) for p in sorted(glob.glob('skills/weicoz-epic-seven/scripts/*.py'))]"

# 2) 全量单元测试 + 18 类历史 Bug 属性测试（纯标准库零依赖）
python -m unittest discover -s skills/weicoz-epic-seven/scripts -p "test_*.py" -v

# 3) 隐式不变量形式化验证（I1–I14；默认仅对可修复缺陷返回 1，加 --strict-ui 严查原生 UI 限制）
python skills/weicoz-epic-seven/scripts/verify_invariants.py --trials 50000

# 4) 可复现性能基准测试（通过 --json 传入导出 JSON，零硬编码路径）
python skills/weicoz-epic-seven/scripts/bench_e7.py --json "<export.json>" --runs 11

# 5) 仓库级 Skill 结构与开源卫生校验
STRICT_HYGIENE=1 bash scripts/validate-skills.sh --no-links
```
