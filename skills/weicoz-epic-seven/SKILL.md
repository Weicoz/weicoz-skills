---
name: weicoz-epic-seven
version: 2.3.2
description: >-
  《第七史诗》（Epic Seven）国际服操作 SOP、21 项安全红线与 e7-ops-engine（e7ctl）统一路由入口。
  自动化脚本与规则真源（gear_rules.json v2.2）位于独立仓 e7-ops-engine（40 个 e7ctl 子命令），本 Skill 保留薄转发桩 scripts/e7_cli.py 与 11 份按需参考 SOP。
  用于处理 Origin 8.8 日/周/双周/月常与多区服重置、次元探查 1–5 阶自动与 6–10 阶手控、抓包体检、新抽评估/技能防浪费/378+ 神器与知识罐/素材总账、装备清理/强化/重铸/打石/多波次配装 15 项机审、L1–L6 交付 Lint 与实机落盘六维抓包回读核验、实机换装/祝福/远征/降临/商店、重登自愈、故障单与 STOVE 攻略核验。
---

# 《第七史诗》统一操作与配装决策 SOP（v2.3.2）

全部自动化脚本、规则真源（`gear_rules.json` v2.2）、配装策略模板与图标资产已迁至独立工程仓 **`e7-ops-engine`**（统一 CLI：`e7ctl`）。本 Skill 保留纯标准库薄转发桩 `scripts/e7_cli.py` 与 11 份 `references/*.md` 参考文档，负责作业 SOP、21 项不可违背红线与 `e7ctl` 路由。完整人类手册见 [`README.md`](./README.md)。

默认直接调用 `e7ctl <子命令>`（兼容 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>`）；实机写操作默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行。

## 0. `references/` 按需加载索引

执行对应任务前，按「何时读取」加载相关参考文档，避免遗漏细则：

| 场景 / 何时读取 | 文档 | 核心内容 |
| :--- | :--- | :--- |
| 查 40 子命令、环境变量、命令模板或历史变更 | [`references/e7ctl-commands-and-env.md`](./references/e7ctl-commands-and-env.md) | `e7ctl` 全量 40 子命令路由、`regear-lint`/`verify-live-apply` 退出码契约、环境变量、PowerShell 速查与变更记录 |
| 执行 Origin 8.8 日/周/双周/月常或排程 | [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md) | 已移除旧日常防过时、多区服重置时区、日/周/双周/月常闭环、MuMu 互斥与提速不降标铁律 |
| 刷次元探查（星之旅程·归途）1–5 阶或 6–10 阶 | [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md) | 跨账号 1–5 阶全自动（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、零英雄硬编码）、雇佣契约选卡与 6–10 阶手控速查 |
| 新抽角色评估扩编或规划技能强化 | [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md) | 只读抓包 + 等待室提醒、`e7calc`/`CeciliaBot`/STOVE 一手查源、专武绑定加权/暂缓、逐级 `enhance[]` 魔罗戈拉/催化剂防浪费 |
| 规划 378+ 神器配置、吃卡或知识罐 | [`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md) | 0 冲突/0 错配/0 拆现役锁定 PvE 关键神器、Tier S0/S1/A/B 四级红线、一手神器机制折算与自动化拦截、`ARTIFACT_5STAR_CUM_EXP` 与 `9.6` 金币/EXP 核算 |
| 核算卸装费、重铸精髓或成长素材总账 | [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md) | 无免费 Buff 装备+神器双项卸装费、6 类 `RAW code` 重铸精髓自动路由、无属性企鹅/同体扣花/6 觉符文合并计总 |
| 多波次配装审查、交付 Lint 或实机落盘核验 | [`references/regear-review-checklist.md`](./references/regear-review-checklist.md) | 15 项机审 + `regear-lint` L1–L6 门禁 + 7 维度对抗审查 + `verify-live-apply` 六维抓包回读核验 |
| 评估装备胚子、强化止损或变换石打石 | [`references/enhance-rules.md`](./references/enhance-rules.md) | ES/GS 换算、`AccountProfile`、双轨止损、K1–K8、变换石双表与魔石/快速选择安全参数 |
| 涉及 PvE 保护区、旧 `+15` 或跨模式拆装 | [`references/pve-safety.md`](./references/pve-safety.md) | 全简体中文规范、PvE 讨伐/远征/裂痕保护区、PvP/PvE 防拆装与旧 `+15` 零占格衣架梯次下放 |
| 执行 ADB/`nemu_ipc` 标定或清包整理 | [`references/adb-ops-templates.md`](./references/adb-ops-templates.md) | 1280×720 纯 ADB/`nemu_ipc` 坐标模板、整理模式顶栏守卫与金丝雀校验规范 |
| 核对规则不变量证明或 I8 冲突归因 | [`references/invariants-proof-report.md`](./references/invariants-proof-report.md) | I1–I14 规则不变量形式化证明与 I8 快速选择冲突归因报告 |

## 1. 端到端全账号一体化 6 步最优流水线（前置扩编 + 变换石严格后置）

开刷或重配前先用 `e7ctl sync-aes` 同步安全自动整理参数；在游戏内打开一次保管箱并用只读 `e7ctl capture` 同步最新主英雄栏、装备与 **378+ 全量神器库**（显式提醒用户自查**英雄等待室**）。若涉及新抽/未养成角色扩编，先按 `references/hero-roster-skill-sop.md` 完成一手查源与本号专武交叉核验，在实机换装前一次性纳入全局方案，避免二次花金币拆装。

1. **先清 `+0` 废胚**：先用 `audit`/`eval` 列明细并获用户明确授权，单件垃圾装金丝雀验证通过后再放量；仅清占格 `+0` 废胚与已止损半成品，绝不拆卖旧 `+15`。
2. **全量强化库存高优胚**：集中强化神胚、赌速胚与绿灯半成品，每段用 `e7ctl eval --single` 或 `e7ctl batch-enhance` 执行 v2.2 止损，禁止人工自由连点。
3. **按强化后缺口敲铁与炼制**：针对暴露的稀缺套装与部位短板用 `e7ctl craft` 敲铁/炼制并连续强化。
4. **集中无损重铸 `Lv85+15`**：所有待重铸装备按 `RAW code` 前缀自动路由 6 类精髓（见 `references/cost-materials-ledger-sop.md`），用 `e7ctl reforge` 重铸达标成品。
5. **终版抓包 → 装备/378+神器/逐级技能/素材总账一括求解 → 确定性 Lint 与透明确认 → 实机落盘六维回读**：打开保管箱抓终版全量包，一次性合并扩编新角色完成 Fribbels 装备优化 + `artifacts_plan.json` 神器同步配置 + 逐级 `enhance[]` 技能规划 + 双项卸装费/成长素材总账；交付前必过 `e7ctl regear-report --artifacts-plan <artifacts_plan.json> --strict-exit`（15 项机审 + 一手神器机制与有效暴率折算）、`e7ctl regear-lint --dir <plan_dir> --strict-exit`（L1–L6 确定性门禁，路径缺失/空目录 Fail-Closed）与独立只读子代理 7 维度对抗审查，交付完整确认卡与交互式 HTML 报告获逐角色批复后再执行 `e7ctl equip` 与重铸/养成动作（换下二档 `+15` 梯次下放作零占格衣架）；实机落盘后必抓改后包并过 `e7ctl verify-live-apply --manifest <manifest.json> --pre-raw <pre_export.json> --post-raw <post_export.json> [--skip-phase3-s0] --strict-exit` 六维抓包回读核验（精确导出漏穿 `retry_only_heroes` 供 `--only` 补穿闭环）。
6. **最后一步才动变换石**：仅对入选上场的高收益成品、在 `min_reserve` 底线内（默认留 2、速度留 3）用 `e7ctl mod` 与 `e7ctl apply-mod` 点对点微调。

## 2. 引擎发现与快捷入口

`scripts/e7_cli.py` 依次查找 `E7_CTL_BIN` → `PATH` 中 `e7ctl` → `E7_OPS_ENGINE_DIR/.venv` → `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`，全部缺失时输出安装指引并退出 `127`。全部 40 子命令、环境变量与 PowerShell 模板见 [`references/e7ctl-commands-and-env.md`](./references/e7ctl-commands-and-env.md) 与仓根 [`.env.example`](../../.env.example)。

常用起手体检命令：

```powershell
e7ctl paths --redact --json-out
e7ctl driver-status --json-out
e7ctl capture --comp-id <ID> --out "<export.json>" --min-heroes 100
```

## 3. 核心红线（21 项不可违背）

1. **先列明细获明确授权后再萃取/出售**：任何萃取或出售实机操作（含 1 件金丝雀装、快速选择或批清）动手前必须展示完整装备明细表并获用户明确授权，未授权严禁删装。
2. **批量实机前必须单件垃圾装金丝雀验证**：清包、萃取、出售、强化、敲铁、重铸放量前，先用 1 件获授权的无争议垃圾装跑通坐标校准、四/五元组 OCR 核对、二次弹窗核对与结果回读。
3. **禁止用过期导出档决策**：分析前核对导出时间，过期先打开一次保管箱并用 `e7ctl capture` 重抓。
4. **全简体中文输出**：英雄、套装、部位与属性统一用官方简体中文名，未知新套装强制保留提示不误杀。
5. **旧 `+15` 零占格衣架与 PvP/PvE 防拆装**：已穿戴旧 `+15` 占 0 格默认保留；换下二档 `+15` 梯次下放给 PvE 或仓管；严禁拆现役 PvP 主力装给 PvE 工具人（见 `references/pve-safety.md`）；英雄升级、点技能与拆穿装须先获确认。
6. **变换石后置与预留底线**：变换石仅在终版配装后（第 6 步）微调上场高收益成品，严守 `min_reserve` 底线（默认留 2、速度留 3），禁止强化前消耗或清空库存。
7. **纯 ADB/`nemu_ipc` 零容错护栏**：优先 `nemu_ipc` 共享内存截屏与本地 CPU OCR，禁止跨页盲点与主会话堆大图；`clean-bag`/`clean-vault` 默认 `--dry-run`，强制 `1280x720` 与 `Pillow` Fail-Closed，绝不取消保护异界传说装。
8. **攻略权威交叉核实**：引用官方主源加 1–2 个活跃权威站并标注日期（禁用停更站 `epic7x.com`），结合当前账号导出/实屏数据输出结论。
9. **换装前强制透明 HTML 确认、确定性 Lint 与落盘回读核验**：交付前必须过 `regear-report --artifacts-plan --strict-exit`（15 项机审 + 一手神器机制折算）、`regear-lint --dir <plan_dir> --strict-exit`（L1–L6，路径缺失/空目录 Fail-Closed）及独立只读子代理 7 维度对抗审查（P0/P1 收敛），交付交互式 HTML 报告获逐角色确认后再实机换装；落盘后必过 `verify-live-apply --strict-exit` 六维抓包回读并按 `retry_only_heroes` 补穿漏槽（见 `references/regear-review-checklist.md`）。
10. **钢铁工坊重铸弹窗全量识图**：按 `code` 前缀过滤 `eus*` 不可重铸装，每件前校验顶栏在页，点击确认前必对弹窗核验 `只能重铸1次`、`Lv85→90`、主属、`4/4` 副属、精髓全称、`200` 与零禁词。
11. **实机执行逐人/逐批实时汇报**：执行 `equip`、`reforge` 或 `batch-enhance` 时，每完成 1 名角色或 1 批装备立即汇报进度、耗时与消耗，严禁长时间静默跑完全程。
12. **星座的祝福先实屏核对 6 座 30 槽**：依 STOVE 公告 10773265，祝福面板为 6 座×5 槽共 30 槽（含 1 通用星座，噩梦需 1600 分），填槽前必须实屏核对当季各槽「星座 + 属性 + 职业 + 倍率」限制。
13. **降临与托管严禁自动买体力**：`advent` 与 `delegate` 默认 `--dry-run`，禁止自动消耗生命之叶或天空石补体（`delegate` 耗叶须双标 `--max-leifs` / `--confirm-max-leifs` 一致，天空石永久硬禁）。
14. **实用角色实战套装优先**：未列入 `pure_mule_heroes` 的角色默认实用角色，Phase B 必须凑合法 `4+2`（或显式 `allow_222` 放行 `2+2+2`）并满足定位约束，凑不出记 `usable_blessing_unfilled`，Check #15 机械拦截无套装散件（P0）与定位倒挂（P1）。
15. **远征单房只打 1 次、天空石永久硬禁与自愈防消费**：`expedition` 强制 `once_per_room=True` 四重硬锁、天空石永久硬禁与生命之叶 3 重像素硬锁；`recover` 永久硬禁点击商店/礼包/天空石/召唤/充值/购买，遇客户端强更（`APP_UPDATE_REQUIRED`）0 点击 Fail-Closed，`--wait-reconnect` 与 `--local-ai-diag` 严格有界降级。
16. **新抽评估一手查源与专武绑定交叉核验**：评估前必跑只读 `e7ctl capture` 并提醒自查英雄等待室；机制与强度仅认 `e7calc` + `CeciliaBot` + STOVE 原文，**严禁采信搜索引擎 AI 二手摘要**；交叉核对本号神器库，缺 97–99% 绑定专武标暂缓/降顺位、持亲妈专武加权，并在实机换装前一次性扩编进方案（见 `references/hero-roster-skill-sop.md`）。
17. **最优性价比逐级技能强化防浪费尾档**：规划技能前必查一手逐级 `enhance[]` 表，**严禁对回血、辅助、固伤打断、控场工具人点纯浪费白字伤害尾档**（固伤不吃技能增伤），优先保障 100% 穿防纯血核心与反击/烧魂高倍率主 C，并核算净省魔罗戈拉与传说催化剂（见 `references/hero-roster-skill-sop.md`）。
18. **378+ 神器同步配置与四级强化/知识罐铁律**：严守 `0` ID 冲突、`0` 职业错配、`0` 拆现役锁定 PvE 关键神器；以 `regear-report --artifacts-plan` 与 `regear-lint` 机械校验一手神器机制（每 `+3` 级跳 1 阶、有效暴率折算、0% 触发与同池减伤拦截）；Tier S0 吃卡须 `raw_eq=None && plan_eq=None && level==0 && 同 code`（`>=+1` 副卡人工确认）；Tier S1 **知识罐默认先不动（0 消耗基线），由用户亲自安排且绝不自动执行**，授权评估时核验限定/联动标签并按联动/限定 5★ + 一步 `+30` + 留 `>=2` 罐给只读参考；Tier B 禁常驻 5★ 与零技能成长型砸罐/高优喂石；EXP 按 `ARTIFACT_5STAR_CUM_EXP` / `9.6` 金币/EXP 核算（见 `references/artifact-powder-sop.md`）。
19. **双项卸装费、`RAW code` 重铸路由、通用成长素材总账与 L1–L6 门禁**：无免费 Buff 必算装备（`Lv85-90=50k / Lv70-78=25k / Lv56=10k`）与神器去重（`5★=50k / 4★=25k / 3★=5k`）双项卸装费；6 类重铸精髓按 `RAW code` 自动路由禁手填；企鹅按无属性通用（`5,500 / 16,500 / 49,500`）扣 `RAW exp`、精灵之花扣 6★ 与同体（每 5★ 同体抵 `4` 最上级）、6 觉符文 `45/22/18` 合并 `10:1` 合成与直耗；全交付物由唯一 `PLAN` / `artifacts_plan.json` 派生，交付前必过 `regear-lint --dir <plan_dir> --strict-exit`（L1–L6 含零隐私与 HTML JS 语法，路径缺失/空目录 Fail-Closed），落盘后必过 `verify-live-apply` 六维回读（见 `references/cost-materials-ledger-sop.md` 与 `references/regear-review-checklist.md`）。
20. **Origin 8.8 日/周/月常防过时、多区服重置、互斥与安全提速铁律**：严禁照搬已移除旧日常（深渊净化、欧勒毕斯之心旧每日收菜［新版保留圣域月常遗物净化 `SanctuaryMonthly`］、指挥总部、迷宫罗盘）；调度按所属子区服锚定重置点（Global `10:00 UTC`/北京时间 `18:00`、亚/韩/日 `18:00 UTC`/`02:00`、欧服 `03:00 UTC`/`11:00`）；日常严守 `Burnout` + `0` 叶/`0` 天空石、自动萃取按 `AccountProfile`（`early/mid_late`: `24` 分/紫 `>=3` 速/红 `>=3` 速，`endgame`: `26` 分/紫 `>=4` 速/红 `>=3` 速；全档右三固值 `false`、保护异界传说 `true`）、秘密商店 `OnlyFree=true`、竞技场 `IgnoreUngearedHeroPopup` 默认 `false`（授权方开且 `0` 天空石禁词拦截）、欧多马顿塔 `0` 石/默认 `0` 叶；宿主机运行大型 3D PC 游戏时严禁并行拉起 MuMu；提速不降标（见 `references/daily-weekly-routine-sop.md`）。
21. **次元探查（星之旅程·归途）1–5 阶自动硬锁与 6–10 阶手控边界**：`e7ctl dim-explore` 锁定 `MAX_AUTO_STAGE = 5`（`>5` Fail-Closed）、`0` 体力/`0` 门票/`0` 天空石/禁生命之叶与魔罗戈拉、默认 `--dry-run` 且零英雄硬编码（动态选满装 4 人）；非舰桥主页局内续打必传 `--assume-stage <1..5>`；刷满舰桥 Lv.5 / 攻防研究 / 主题 Lv.50 后，6–10 阶转人工逐回合手控并严守一心死亡与机制速查表（见 `references/DIM_EXPLORE_SOP.md`）。
