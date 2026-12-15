---
name: weicoz-epic-seven
version: 2.3.0
description: >-
  《第七史诗》（Epic Seven）国际服操作 SOP、安全红线与 e7-ops-engine（e7ctl）统一路由入口。
  全部自动化脚本、规则真源（gear_rules.json v2.2）、配装策略模板与图标资产（stat_icons/blessing_icons）已迁至独立工程仓 e7-ops-engine，由 e7ctl 统一提供 35 个子命令（paths、driver-status、sync-aes、capture、analyze、eval、mod、audit、ledger-audit、regear-plan、regear-report、equip、advent、expedition、dim-explore、gvg-defense、recover、faults、delegate、inspect、fact-check、lock、dispose、craft、apply-mod、daily-audit、shop-audit、blessing-assign、clean-bag、clean-vault、find-bag、select-batch、batch-enhance、reforge、vault-move）；本 Skill 保留作业流程、Origin 8.8 完整日常/周常/双周/月常与多区服重置 SOP、次元探查（星之旅程·归途）跨账号 1–5 阶高速自动化与 6–10 阶手控 SOP、全账号一体化评估/技能/神器/养成总账 SOP、不可违背红线与纯标准库薄转发桩 scripts/e7_cli.py。
  用于处理《第七史诗》Origin 8.8 日常/周常/双周/月常闭环与多区服重置排程、次元探查（星之旅程·归途）换号速推 1–5 阶刷满舰桥/攻防研究/主题与 6–10 阶机制手控、抓包采数、账号体检、新抽角色评估扩编与逐级技能防浪费强化、378+ 神器同步配置与知识罐红线、双项卸装费/重铸精髓自动路由/通用成长素材总账、装备上锁/清包/强化/敲铁/炼金/重铸/打石、多波次配装编排与 15 项机械审核、实机换装与星座祝福填槽、商店采购、远征与降临本刷本、断线连线检测与重登自愈、故障单管理、原生托管、只读实屏巡检及 STOVE 官方攻略核验。
---

# 《第七史诗》统一操作与配装决策 SOP（v2.3.0）

全部自动化脚本、规则真源（`gear_rules.json` v2.2）、配装策略模板与图标资产已迁至独立工程仓 **`e7-ops-engine`**（统一 CLI：`e7ctl`）。本 Skill 仅保留 126 行纯标准库薄转发桩 `scripts/e7_cli.py` 与 10 份规则/操作参考文档（`references/*.md`），负责作业 SOP、不可违背红线与 `e7ctl` 路由；历史重型脚本与迁出资产已于 Phase 5 彻底清理。完整人类手册见 [`README.md`](./README.md)。

## 0. 能力矩阵、`references/` 索引与 `e7ctl` 路由

### 参考文档按需加载索引（`references/`）

| 场景 | 文档 | 核心内容 |
| :--- | :--- | :--- |
| Origin 8.8 日常/周常/月常 | [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md) | Origin 8.8 已移除旧日常防过时、多区服重置时区（Global/亚韩日/欧）、日/周/双周（欧多马顿塔+考验殿堂）/月常（含遗物净化+星座试炼）、MuMu 互斥与提速不降标铁律 |
| 次元探查（星之旅程·归途） | [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md) | 跨账号 1–5 阶全自动连推与刷满舰桥 Lv.5/攻防研究/主题 Lv.50（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、零英雄硬编码）、雇佣契约与高速避战选卡铁律、6–10 阶通用手控机制速查表 |
| 新抽评估与技能强化 | [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md) | 只读抓包 + 等待室提醒、`e7calc`/`CeciliaBot`/STOVE 一手查源、专武绑定加权/暂缓、逐级 `enhance[]` 魔罗戈拉/催化剂防浪费 |
| 378+ 神器与知识罐 | [`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md) | 0 冲突/0 错配/0 拆现役锁定 PvE 关键神器、Tier S0/S1/A/B 四级红线（知识罐默认先不动）、`ARTIFACT_5STAR_CUM_EXP` 与 `9.6` 金币/EXP 核算 |
| 卸装费/重铸/成长总账 | [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md) | 无免费 Buff 装备+神器双项卸装费、6 类 `RAW code` 重铸精髓自动路由、无属性企鹅/同体扣花/6 觉符文合并计总 |
| 配装审查与防回归自检 | [`references/regear-review-checklist.md`](./references/regear-review-checklist.md) | 15 项机审 + 7 维度对抗审查 + 单源派生/Step 6 守卫/零隐私/HTML JS 校验/完整确认卡 6 项防回归红队自检 |
| 强化止损与变换石规则 | [`references/enhance-rules.md`](./references/enhance-rules.md) | ES/GS 换算、`AccountProfile`、双轨止损、K1–K8、变换石双表与魔石/快速选择安全参数 |
| PvE 保护与衣架原则 | [`references/pve-safety.md`](./references/pve-safety.md) | 全简体中文规范、PvE 讨伐/远征/裂痕保护区、PvP/PvE 防拆装与旧 `+15` 零占格衣架梯次下放 |
| ADB 实机导航标定 | [`references/adb-ops-templates.md`](./references/adb-ops-templates.md) | 1280×720 纯 ADB/`nemu_ipc` 坐标模板、整理模式顶栏守卫与金丝雀校验规范 |
| 形式化不变量证明 | [`references/invariants-proof-report.md`](./references/invariants-proof-report.md) | I1–I14 规则不变量形式化证明与 I8 快速选择冲突归因报告 |

默认直接调用 `e7ctl <子命令>`；兼容旧入口 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机写操作子命令默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行实机动作。

| 分类 | 子命令（`e7ctl`） | 职责说明 |
| :--- | :--- | :--- |
| 资产与环境体检 | `paths` / `driver-status` | 查看 `e7-ops-engine` 生效资产路径（`--redact` 脱敏）、规则真源与已装 extras；脱敏探测 AES、Fribbels、ADB、MuMu `nemu_ipc` 就绪态 |
| 抓包与外部联动 | `capture` / `sync-aes` | Windows `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码（含 `--min-heroes`、`--expect-lv90-ids` 门禁）；按 `AccountProfile` 同步 AES 自动整理参数 |
| 离线规则与配装 | `analyze` / `eval` / `mod` / `audit` / `ledger-audit` | 全简体中文账号体检与重铸清单；`+0~+15` 双轨止损与 K1–K8 评估；变换石双表潜能分析；背包旧 `+15` 与好胚结构审计；纯离线只读核账 |
| 多波次配装审核 | `regear-plan` / `regear-report` | 声明式多波次配装与 Phase B 6 座 30 槽实战套装优先编排；15 项确定性机械硬门禁（含 Check #15 防实用角色散件）与交互式 HTML 审核报告（`--strict-exit`） |
| 装备实机流水线 | `lock` / `dispose` / `clean-bag` / `clean-vault` / `find-bag` / `vault-move` | 按 ID 与 `--auto-i8` 自动上锁/解锁；整理模式精准出售/萃取（8.0s 结算轮询）；纯 ADB/`nemu_ipc` 快速清仓；背包内置筛选；保管箱批量取出（`<=20`） |
| 强化敲铁重铸换装 | `select-batch` / `batch-enhance` / `craft` / `reforge` / `equip` / `apply-mod` | 批量强化选装与 5 重门禁逐阶段状态机；钢铁工坊 10 连敲铁/炼金塔定向炼制；无损重铸 5 重门禁；零金币全自动换装；变换石 6 重门禁打石 |
| 刷本探查巡检与祝福 | `expedition` / `advent` / `dim-explore` / `delegate` / `blessing-assign` / `gvg-defense` / `daily-audit` / `shop-audit` | 远征像素极速轮转（单房只打 1 次四重硬锁、天空石永久硬禁、生命之叶 3 重硬锁）；降临编队/情报采录/试阵矩阵；次元探查 1–5 阶跨号高速全自动（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、自动升舰桥/研究，详见 [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md)）；通用原生托管；星座祝福 6×5 塞槽；团战防御编队；按所属子区服重置点日清；商店清点与批准式购买 |
| 自愈故障与核验 | `recover` / `faults` / `inspect` / `fact-check` | 15 态分级重登自愈（含桌面脱离拉起、强更零副作用 Fail-Closed、每 180s 连线守候与可选 `--local-ai-diag`）；统一故障单去重/脱敏管理；纯只读实屏巡检；STOVE 官方主源攻略核验 |
| 外部工具与攻略 | MCP `autoepicseven` / `fribbels`、`weicoz-game-guide` | 长时间挂机走 AutoEpicSeven；原生 `backend.jar` 全员重配走 Fribbels；版本/卡池/副本攻略经官方主源与活跃站交叉核实 |

## 1. 端到端全账号一体化 6 步最优流水线（前置扩编 + 变换石严格后置）

开刷或重配前先用 `e7ctl sync-aes` 同步安全自动整理参数；在游戏内打开一次保管箱并用只读 `e7ctl capture` 同步最新主英雄栏、装备与 **378+ 全量神器库**（显式提醒用户自查**英雄等待室**）。若涉及新抽/未养成角色扩编，先按 [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md) 完成一手查源与本号专武交叉核验，在实机换装前一次性纳入全局方案，避免二次花金币拆装。

1. **先清 `+0` 废胚**：先用 `audit`/`eval` 列明细并获用户明确授权，单件垃圾装金丝雀验证通过后再放量；仅清占格 `+0` 废胚与已止损半成品，绝不拆卖旧 `+15`。
2. **全量强化库存高优胚**：集中强化神胚、赌速胚与绿灯半成品，每段用 `e7ctl eval --single` 或 `e7ctl batch-enhance` 执行 v2.2 止损，禁止人工自由连点。
3. **按强化后缺口敲铁与炼制**：针对暴露的稀缺套装与部位短板用 `e7ctl craft` 敲铁/炼制并连续强化。
4. **集中无损重铸 `Lv85+15`**：所有待重铸装备按 `RAW code` 前缀自动路由 6 类精髓（详见 [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md)），用 `e7ctl reforge` 重铸达标成品。
5. **终版抓包 → 装备/378+神器/逐级技能/素材总账一括求解 → 防回归红队自检与透明确认**：打开保管箱抓终版全量包，一次性合并扩编新角色完成 Fribbels 装备优化 + `artifacts_plan.json` 神器同步配置 + 逐级 `enhance[]` 技能规划 + 双项卸装费/成长素材总账；过 `e7ctl regear-report --strict-exit` 15 项机审、独立只读子代理 7 维度对抗审查及 6 项防回归红队自检（单源派生、零隐私、HTML JS 语法校验），交付完整确认卡与交互式 HTML 报告获逐角色批复后再执行 `e7ctl equip` 与养成动作（换下二档 `+15` 梯次下放作零占格衣架）。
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
e7ctl dim-explore --mode status --json-out
e7ctl dim-explore --mode farm --max-stage 5 --auto-upgrade --route-profile fast --max-runs 5 --max-steps 260 --dry-run --json-out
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
16. **新抽评估一手查源与专武绑定交叉核验**：评估新抽/未养成角色前必跑只读 `e7ctl capture` 并显式提醒检查英雄等待室；技能机制与版本强度仅认 `e7calc` + `CeciliaBot` + STOVE 原文，**严禁采信搜索引擎 AI 二手摘要**；交叉核对本号真实神器库，缺 97–99% 高绑定专武主动标暂缓/降顺位、持亲妈专武主动加权，且须在实机换装前一次性扩编进方案（见 [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md)）。
17. **最优性价比逐级技能强化防浪费尾档**：规划技能前必查一手逐级 `enhance[]` 效果表，**严禁对回血、辅助、固伤打断、控场工具人点纯浪费白字伤害尾档**（固定伤害不吃技能增伤），精准保障 100% 穿防纯血核心与反击/烧魂高倍率主 C，并核算净省魔罗戈拉与传说催化剂（见 [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md)）。
18. **378+ 神器同步配置与四级强化 / 知识罐铁律**：严守 `0` ID 冲突、`0` 职业错配、`0` 拆现役锁定 PvE 关键神器（如 16 锁核心队，默认保护名单见 [`references/pve-safety.md`](./references/pve-safety.md)）；Tier S0 免费同名吃卡必经脚本硬校验 `raw_eq=None && plan_eq=None && level==0 && 同 code`（`>=+1` 副卡单列人工确认绝不自动吃）；Tier S1 **知识罐默认先不动（0 消耗基线），全部由用户亲自安排、不编入必做清单且绝不自动执行**，仅在用户主动指定或授权评估时先核验官方限定/联动标签、按仅限联动/限定 5★ + All-or-Nothing 一步拉 `+30` + 留 `>=2` 罐提供「默认不动 / 保守档 / 进阶档」只读参考；Tier B 严禁对常驻圣约 5★ 或零技能成长型神器砸罐/高优喂石；EXP 按 `ARTIFACT_5STAR_CUM_EXP`/`ARTIFACT_EXP_RARITY_SCALE` 保守核算（透明列大成功溢出）并按 `9.6` 金币/EXP 计强化费（见 [`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md)）。
19. **双项卸装费、`RAW code` 重铸路由、通用成长素材总账与单源交付自检**：无免费换装 Buff 必须同时核算装备（`Lv85-90=50k / Lv70-78=25k / Lv56=10k`）与神器按星级去重唯一卸下事件（`5★=50k / 4★=25k / 3★=5k`）双项卸装费；6 类重铸精髓全由脚本按 `RAW code` 前缀自动路由严禁手填；企鹅按无属性通用（`5,500 / 16,500 / 49,500`）扣 `RAW exp`、精灵之花扣 6★ 与同体（每 5★ 同体抵 `4` 最上级）、6 觉符文 `45/22/18` 须合并 `10:1` 合成与直耗上级计总；全交付物须由唯一 `PLAN` / `artifacts_plan.json` 派生并通过零隐私、HTML JS 语法校验与完整前置确认卡自检（见 [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md) 与 [`references/regear-review-checklist.md`](./references/regear-review-checklist.md)）。
20. **Origin 8.8 日常/周常/月常防过时、多区服重置、互斥与安全提速铁律**：严禁照搬已移除旧日常（深渊净化、欧勒毕斯之心旧每日收菜［建筑已重做为圣域月常遗物净化 `SanctuaryMonthly`］、指挥总部、迷宫罗盘）；定时调度按所属国际服子区服锚定重置点（Global `10:00 UTC`/北京时间 `18:00`、亚/韩/日 `18:00 UTC`/`02:00`、欧服 `03:00 UTC`/`11:00`），禁止默认硬套亚服 `02:00` 错日；日常严守 `Burnout` + `0` 叶/`0` 天空石、战斗结算自动萃取按 `AccountProfile`（真源 `gear_rules.json` + `e7ctl sync-aes`：`early/mid_late` 为 `24` 分/紫 `>=3` 速/红 `>=3` 速，`endgame` 为 `26` 分/紫 `>=4` 速/红 `>=3` 速；全档关右三固值 `false`、保护异界传说 `true`）、秘密商店 `OnlyFree=true`、竞技场 `IgnoreUngearedHeroPopup` 默认 `false`（授权方开且内置 `0` 天空石禁词拦截）与欧多马顿塔双周 `0` 石/默认 `0` 叶；宿主机运行大型 3D PC 游戏时严禁并行拉起 MuMu；日常提速仅消冗余长等与重复导航，绝不降标跳过关键节点核验与安全确认（见 [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md)）。
21. **次元探查（星之旅程·归途）1–5 阶自动硬锁与 6–10 阶手控边界**：`e7ctl dim-explore` 严格锁定 `MAX_AUTO_STAGE = 5`（`>5` Fail-Closed）、`0` 体力/`0` 门票/`0` 天空石/禁生命之叶与魔罗戈拉、默认 `--dry-run` 且零账号英雄硬编码（动态选满装 4 人）；非舰桥主页局内续打必传 `--assume-stage <1..5>`；1–5 阶连推与刷满舰桥 Lv.5 / 攻防技术研究 / 主题等级 Lv.50 后，6–10 阶一律转人工逐回合手控并严守一心死亡与 Boss/精英机制速查表（见 [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md)）。

## 5. 变更记录

- **v2.3.0（次元探查跨账号通用与高速通关 SOP 沉淀）**：新增 [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md)，完整沉淀《第七史诗》「次元探查（星之旅程·归途）」1–5 阶自动边界（`MAX_AUTO_STAGE = 5` 硬锁、0 体力/门票/天空石、零英雄硬编码）与 6–10 阶满研手控机制速查表、4 条换号高速通关标准命令、雇佣契约流派与高速避战选卡铁律；核验 `scripts/e7_cli.py` 零白名单纯透传已直达 `e7ctl dim-explore`；同步更新 `SKILL.md`（10 份 references 导航、`e7ctl` 35 子命令路由与红线 #21）、`README.md` 与仓根 `README.md`。
- **v2.2.0（Origin 8.8 日常/周常/双周/月常与运行护栏 SOP 沉淀）**：新增 [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md)，结构化沉淀 Origin 8.8 已移除旧日常防过时清单（区分欧勒毕斯之心旧每日收菜移除与新版圣域月常遗物净化保留）、每日 11 项闭环、每周 6 项清单、双周 2 项（欧多马顿塔 + 考验殿堂）与月常 4 项（骑士团月店 + 圣域月常遗物净化 + 月度三远征 + 星座试炼）、国际服子区服重置时间规范、MuMu 与大型 3D PC 游戏互斥护栏及「关键节点核验 + 提速不降标」原则；同步更新 `SKILL.md`（9 份 references 导航 + 红线 #20）、`README.md` 与仓根 `README.md`。
- **v2.1.0（全账号一体化养成/神器/总账 SOP 沉淀）**：沉淀 v4.0/v4.1 实盘验证通过的 6 大一体化流程与防回归门禁——新增 `references/hero-roster-skill-sop.md`（新抽评估扩编与逐级 `enhance[]` 技能防浪费）、`references/artifact-powder-sop.md`（378+ 神器同步配置与 Tier S0/S1/A/B 强化/知识罐红线及 EXP/9.6 金币核算）、`references/cost-materials-ledger-sop.md`（无免费 Buff 装备+神器双项卸装费、6 类 `RAW code` 重铸精髓自动路由、无属性企鹅/同体扣花/6 觉符文合并计总），升级 `references/regear-review-checklist.md` 增加 6 项交付防回归红队自检清单，并修复 `references/enhance-rules.md` 迁仓后遗留的旧相对链接；`SKILL.md` 新增 `references/` 8 文档导航索引与红线 #16–#19。
- **v2.0.0（Phase 4–5 引擎解耦与旧资产清零）**：全部历史重型脚本（57 个 `.py` 脚本与 `golden_cases.json`）、规则真源（`gear_rules.json` v2.2）、策略模板（`regear-policy-template.json`）与图标资产（`stat_icons/`、`blessing_icons/`）迁至独立工程仓 `e7-ops-engine`（统一 CLI `e7ctl`，含 `paths` 共 32 子命令）并从本仓删除；`scripts/` 仅保留 126 行纯标准库薄转发桩 `scripts/e7_cli.py`（按 `E7_CTL_BIN -> PATH e7ctl -> E7_OPS_ENGINE_DIR/.venv -> uv run --project` 发现并透传退出码与 stdio，缺失时输出安装指引），`references/` 仅保留 5 份面向人与代理的规则/操作/标定文档，同步瘦身 `SKILL.md`、`README.md` 与根 `.env.example`（历史 v1.x 变更摘要见 [`README.md`](./README.md)）。
