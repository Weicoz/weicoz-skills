---
name: weicoz-epic-seven
version: 2.0.0
description: >-
  《第七史诗》（Epic Seven）国际服操作 SOP、安全红线与 e7-ops-engine（e7ctl）统一路由入口。
  全部自动化脚本、规则真源（gear_rules.json v2.2）、配装策略模板与图标资产（stat_icons/blessing_icons）已迁至独立工程仓 e7-ops-engine，由 e7ctl 统一提供 32 个子命令（paths、driver-status、sync-aes、capture、analyze、eval、mod、audit、regear-plan、regear-report、equip、advent、expedition、recover、faults、delegate、inspect、fact-check、lock、dispose、craft、apply-mod、daily-audit、shop-audit、blessing-assign、clean-bag、clean-vault、find-bag、select-batch、batch-enhance、reforge、vault-move）；本 Skill 保留作业流程、不可违背红线与纯标准库薄转发桩 scripts/e7_cli.py。
  用于处理《第七史诗》日常巡检、抓包采数、账号体检、装备上锁/清包/强化/敲铁/炼金/重铸/打石、多波次配装编排与 15 项机械审核、实机换装与星座祝福填槽、商店采购、远征与降临本刷本、断线连线检测与重登自愈、故障单管理、原生托管、只读实屏巡检及 STOVE 官方攻略核验。
---

# 《第七史诗》统一操作与配装决策 SOP（v2.0.0）

全部自动化脚本、规则真源（`gear_rules.json` v2.2）、配装策略模板与图标资产已迁至独立工程仓 **`e7-ops-engine`**（统一 CLI：`e7ctl`）。本 Skill 仅保留 126 行纯标准库薄转发桩 `scripts/e7_cli.py` 与 5 份规则/操作参考文档（`references/*.md`），负责作业 SOP、不可违背红线与 `e7ctl` 路由；历史重型脚本与迁出资产已于 Phase 5 彻底清理。完整人类手册见 [`README.md`](./README.md)。

## 0. 能力矩阵与 `e7ctl` 路由

默认直接调用 `e7ctl <子命令>`；兼容旧入口 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机写操作子命令默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行实机动作。

| 分类 | 子命令（`e7ctl`） | 职责说明 |
| :--- | :--- | :--- |
| 资产与环境体检 | `paths` / `driver-status` | 查看 `e7-ops-engine` 生效资产路径（`--redact` 脱敏）、规则真源与已装 extras；脱敏探测 AES、Fribbels、ADB、MuMu `nemu_ipc` 就绪态 |
| 抓包与外部联动 | `capture` / `sync-aes` | Windows `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码（含 `--min-heroes`、`--expect-lv90-ids` 门禁）；按 `AccountProfile` 同步 AES 自动整理参数 |
| 离线规则与配装 | `analyze` / `eval` / `mod` / `audit` | 全简体中文账号体检与重铸清单；`+0~+15` 双轨止损与 K1–K8 评估；变换石双表潜能分析；背包旧 `+15` 与好胚结构审计 |
| 多波次配装审核 | `regear-plan` / `regear-report` | 声明式多波次配装与 Phase B 6 座 30 槽实战套装优先编排；15 项确定性机械硬门禁（含 Check #15 防实用角色散件）与交互式 HTML 审核报告（`--strict-exit`） |
| 装备实机流水线 | `lock` / `dispose` / `clean-bag` / `clean-vault` / `find-bag` / `vault-move` | 按 ID 与 `--auto-i8` 自动上锁/解锁；整理模式精准出售/萃取（8.0s 结算轮询）；纯 ADB/`nemu_ipc` 快速清仓；背包内置筛选；保管箱批量取出（`<=20`） |
| 强化敲铁重铸换装 | `select-batch` / `batch-enhance` / `craft` / `reforge` / `equip` / `apply-mod` | 批量强化选装与 5 重门禁逐阶段状态机；钢铁工坊 10 连敲铁/炼金塔定向炼制；无损重铸 5 重门禁；零金币全自动换装；变换石 6 重门禁打石 |
| 刷本巡检与祝福 | `expedition` / `advent` / `delegate` / `blessing-assign` / `daily-audit` / `shop-audit` | 远征像素极速轮转（单房只打 1 次四重硬锁、天空石永久硬禁、生命之叶 3 重硬锁）；降临编队/情报采录/试阵矩阵；通用原生托管；星座祝福 6×5 塞槽；每日 07:00 日清；商店清点与批准式购买 |
| 自愈故障与核验 | `recover` / `faults` / `inspect` / `fact-check` | 15 态分级重登自愈（含桌面脱离拉起、强更零副作用 Fail-Closed、每 180s 连线守候与可选 `--local-ai-diag`）；统一故障单去重/脱敏管理；纯只读实屏巡检；STOVE 官方主源攻略核验 |
| 外部工具与攻略 | MCP `autoepicseven` / `fribbels`、`weicoz-game-guide` | 长时间挂机走 AutoEpicSeven；原生 `backend.jar` 全员重配走 Fribbels；版本/卡池/副本攻略经官方主源与活跃站交叉核实 |

## 1. 端到端 6 步最优流水线（变换石严格后置）

开刷前先用 `e7ctl sync-aes` 同步安全自动整理参数；整理前在游戏内打开一次保管箱并用 `e7ctl capture` 抓包。

1. **先清 `+0` 废胚**：先用 `audit`/`eval` 列明细并获用户明确授权，单件垃圾装金丝雀验证通过后再放量；仅清占格 `+0` 废胚与已止损半成品，绝不拆卖旧 `+15`。
2. **全量强化库存高优胚**：集中强化神胚、赌速胚与绿灯半成品，每段用 `e7ctl eval --single` 或 `e7ctl batch-enhance` 执行 v2.2 止损，禁止人工自由连点。
3. **按强化后缺口敲铁与炼制**：针对暴露的稀缺套装与部位短板用 `e7ctl craft` 敲铁/炼制并连续强化。
4. **集中无损重铸 `Lv85+15`**：用 `e7ctl reforge` 重铸 `recommend_reforge` 达标 `Lv85+15` 成品。
5. **终版抓包 → 一括最优配装 → 对抗审查与透明 HTML 确认**：打开保管箱抓终版全量包，经 Fribbels 原生优化器全员配装；运行 `e7ctl regear-report --strict-exit` 过 15 项硬门禁并派独立只读子代理（Antigravity 或 Claude Code，不用 Codex）完成 7 维度对抗审查，交付交互式 HTML 审核报告获用户逐角色确认后，再用 `e7ctl equip` 实机换装（换下二档 `+15` 梯次下放给 PvE/仓管作零占格衣架）。
6. **最后一步才动变换石**：仅对入选上场的高收益成品、在 `min_reserve` 底线内（默认留 2、速度留 3）用 `e7ctl mod` 与 `e7ctl apply-mod` 点对点微调。

## 2. 发现顺序与环境变量（零硬编码）

`scripts/e7_cli.py` 按以下顺序自动定位 `e7ctl`（命中即止，全部缺失时输出安装指引并返回退出码 `127`）：

1. `E7_CTL_BIN`（显式指定 `e7ctl` 路径）
2. 系统 `PATH` 中的 `e7ctl`（推荐：`uv tool install -e /path/to/e7-ops-engine`）
3. `E7_OPS_ENGINE_DIR/.venv/Scripts/e7ctl.exe`（POSIX 为 `.venv/bin/e7ctl`）
4. `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`

全部环境变量模板维护于仓库根 [`.env.example`](../../.env.example)：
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
e7ctl recover --target expedition_map --wait-reconnect --dry-run --json-out
e7ctl faults list --status OPEN --json-out
e7ctl inspect --all --dry-run
e7ctl fact-check --mode banner --stove-id 10773265 --hero "<HeroName>" --single-official --strict-exit
```

## 4. 核心红线（不可违背）

1. **先列明细获明确授权后再萃取/出售**：任何萃取或出售实机操作（含 1 件金丝雀测试装、快速选择或按表批清）动手前必须展示完整装备明细表并获得用户明确授权，未授权严禁删装。
2. **批量实机前必须单件垃圾装金丝雀验证**：清包、萃取、出售、强化、敲铁、重铸放量前，必须先用 1 件获授权的无争议垃圾装跑通坐标校准、四/五元组 OCR 核对、二次弹窗核对与结果回读。
3. **禁止用过期导出档决策**：分析前核对导出时间，过期先打开一次保管箱并用 `e7ctl capture` 重抓。
4. **全简体中文输出**：英雄名、套装名、部位名与属性名统一使用官方简体中文名，未知新套装强制保留提示不误杀。
5. **旧 `+15` 零占格衣架与 PvP/PvE 防拆装**：已穿戴旧 `+15` 占 0 背包格默认保留；换下二档 `+15` 梯次下放给 PvE 或仓管；严禁拆现役 PvP 主力装备给 PvE 工具人（见 `references/pve-safety.md`）；英雄升级、点技能与拆穿装须先获确认。
6. **变换石后置与预留底线**：变换石仅在终版配装后（第 6 步）微调上场高收益成品，严守 `min_reserve` 底线（默认留 2、速度留 3），禁止强化前消耗或清空库存。
7. **纯 ADB/`nemu_ipc` 零容错护栏**：优先 `nemu_ipc` 共享内存截屏与本地 CPU OCR，禁止跨页盲点与主会话堆大图；`clean-bag`/`clean-vault` 默认 `--dry-run`，强制 `1280x720` 与 `Pillow` Fail-Closed，绝不取消保护异界传说装。
8. **攻略权威交叉核实**：引用官方主源加 1–2 个活跃权威站并标注日期（禁用停更站 `epic7x.com`），结合当前账号导出/实屏数据输出结论。
9. **换装前强制透明 HTML 确认与独立对抗审查**：必须过 `regear-report` 15 项机械预审及独立只读子代理 7 维度对抗审查（P0/P1 收敛），交付交互式 HTML 报告获逐角色确认后才可实机换装（见 `references/regear-review-checklist.md`）。
10. **钢铁工坊重铸弹窗全量识图**：按 `code` 前缀确定性路由过滤 `eus*` 不可重铸装，每件前校验顶栏在页，点击确认前必对确认弹窗核验 `只能重铸1次`、`Lv85→90`、主属、`4/4` 副属、精髓全称、`200` 与零禁词。
11. **实机执行逐人/逐批实时汇报**：执行 `equip`、`reforge` 或 `batch-enhance` 时，每完成 1 名角色或 1 批装备立即汇报进度、耗时与消耗，严禁长时间静默跑完全程再汇报。
12. **星座的祝福先实屏核对 6 座 30 槽**：依 STOVE 公告 10773265，祝福面板为 6 座×5 槽共 30 槽（含 1 通用星座，噩梦需 1600 分），填槽前必须先实屏核对当季各槽「星座 + 属性 + 职业 + 倍率」限制。
13. **降临与托管严禁自动买体力**：`advent` 与 `delegate` 默认 `--dry-run`，禁止自动消耗生命之叶或天空石补体（`delegate` 消费叶子须双标 `--max-leifs` / `--confirm-max-leifs` 一致，天空石永久硬禁）。
14. **实用角色实战套装优先**：未列入 `pure_mule_heroes` 的角色默认视为实用角色，Phase B 必须凑合法 `4+2`（或显式 `allow_222` 放行 `2+2+2`）并满足定位约束，凑不出时计入 `usable_blessing_unfilled`，Check #15 机械拦截无套装散件（P0）与定位倒挂（P1）。
15. **远征单房只打 1 次、天空石永久硬禁与自愈防消费**：`expedition` 强制 `once_per_room=True` 四重硬锁、天空石永久硬禁与生命之叶 3 重像素硬锁；`recover` 永久硬禁点击商店/礼包/天空石/召唤/充值/购买，遇客户端强更（`APP_UPDATE_REQUIRED`）0 点击立即 Fail-Closed，`--wait-reconnect` 与 `--local-ai-diag` 严格有界降级。

## 5. 变更记录

- **v2.0.0（Phase 4–5 引擎解耦与旧资产清零）**：全部历史重型脚本（57 个 `.py` 脚本与 `golden_cases.json`）、规则真源（`gear_rules.json` v2.2）、策略模板（`regear-policy-template.json`）与图标资产（`stat_icons/`、`blessing_icons/`）迁至独立工程仓 `e7-ops-engine`（统一 CLI `e7ctl`，含 `paths` 共 32 子命令）并从本仓删除；`scripts/` 仅保留 126 行纯标准库薄转发桩 `scripts/e7_cli.py`（按 `E7_CTL_BIN -> PATH e7ctl -> E7_OPS_ENGINE_DIR/.venv -> uv run --project` 发现并透传退出码与 stdio，缺失时输出安装指引），`references/` 仅保留 5 份面向人与代理的规则/操作/标定文档，同步瘦身 `SKILL.md`、`README.md` 与根 `.env.example`（历史 v1.x 变更摘要见 [`README.md`](./README.md)）。
