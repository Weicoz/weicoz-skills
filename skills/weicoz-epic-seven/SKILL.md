---
name: weicoz-epic-seven
version: 2.3.3
description: >-
  《第七史诗》（Epic Seven）国际服操作 SOP、21 项安全红线与 e7-ops-engine（e7ctl）统一路由入口。
  自动化脚本与规则真源（gear_rules.json v2.2）位于独立仓 e7-ops-engine（41 个 e7ctl 子命令，含 post-gate 收尾门禁与不可篡改回执），本 Skill 保留薄转发桩 scripts/e7_cli.py 与 11 份按需参考 SOP。
  用于处理 Origin 8.8 日/周/双周/月常与多区服重置、次元探查 1–5 阶自动与 6–10 阶手控、抓包体检、新抽评估/技能防浪费/378+ 神器与知识罐/素材总账、装备清理/强化/重铸/打石/多波次配装机审与 post-gate 收尾门禁回执、实机换装/祝福/远征/降临/商店、重登自愈、故障单与 STOVE 攻略核验。
---

# 《第七史诗》统一操作与配装决策 SOP（v2.3.3）

全部自动化脚本、规则真源（`gear_rules.json` v2.2）、配装策略模板与图标资产位于独立工程仓 **`e7-ops-engine`**（统一 CLI：`e7ctl`，共 **41 个子命令**）。本 Skill 保留纯标准库薄转发桩 `scripts/e7_cli.py` 与 11 份 `references/*.md`，聚焦作业 SOP、21 项不可违背红线与 CLI 门禁入口。完整人类手册见 [`README.md`](./README.md)。

默认直接调用 `e7ctl <子命令>`（兼容 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>`）；实机写操作默认 `--dry-run`（0 点击），显式 `--execute` / `--apply` 才执行。确定性检查统一下沉至 `e7ctl post-gate` / `regear-report` / `regear-lint` / `verify-live-apply` / `ledger-audit` 代码门禁，不再靠冗长文字清单手工核对。

## 0. `references/` 按需加载索引

| 场景 / 何时读取 | 文档 | 核心内容 |
| :--- | :--- | :--- |
| 查 41 子命令、环境变量、命令模板或历史变更 | [`references/e7ctl-commands-and-env.md`](./references/e7ctl-commands-and-env.md) | `e7ctl` 全量 41 子命令路由、`post-gate` / `regear-lint` / `verify-live-apply` 参数与退出码契约（`0/1/2/11..15`）、环境变量与变更记录 |
| 执行 Origin 8.8 日/周/双周/月常或排程 | [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md) | 已移除旧日常防过时、多区服重置时区、日/周/双周/月常闭环、MuMu 互斥与提速不降标铁律 |
| 刷次元探查（星之旅程·归途）1–5 阶或 6–10 阶 | [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md) | 跨账号 1–5 阶全自动（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、零英雄硬编码）、雇佣契约选卡与 6–10 阶手控速查 |
| 新抽角色评估扩编或规划技能强化 | [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md) | 只读抓包 + 等待室提醒、`e7calc`/`CeciliaBot`/STOVE 一手查源、专武绑定加权/暂缓、逐级 `enhance[]` 魔罗戈拉/催化剂防浪费 |
| 规划 378+ 神器配置、吃卡或知识罐 | [`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md) | 378+ 神器门禁入口、Tier S0/S1/A/B 四级红线（知识罐默认不动由用户亲自安排）、`ARTIFACT_5STAR_CUM_EXP` 与 `9.6` 金币/EXP 口径 |
| 核算卸装费、重铸精髓或成长素材总账 | [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md) | `e7ctl ledger-audit` 门禁入口、双项卸装费、6 类 `RAW code` 精髓路由、无属性企鹅/同体扣花/6 觉符文基准表 |
| 多波次配装审查、`post-gate` 门禁或实机落盘核验 | [`references/regear-review-checklist.md`](./references/regear-review-checklist.md) | `post-gate` 统一门禁命令、11 条 `POST-E7-*` 只读 Rule-ID 速查表、C 类人工前置确认卡与语义对抗审查 |
| 评估装备胚子、强化止损或变换石打石 | [`references/enhance-rules.md`](./references/enhance-rules.md) | ES/GS 换算、`AccountProfile`、双轨止损、K1–K8、变换石双表与魔石/快速选择安全参数 |
| 涉及 PvE 保护区、旧 `+15` 或跨模式拆装 | [`references/pve-safety.md`](./references/pve-safety.md) | 全简体中文规范、PvE 讨伐/远征/裂痕保护区、PvP/PvE 防拆装与旧 `+15` 零占格衣架梯次下放 |
| 执行 ADB/`nemu_ipc` 标定或清包整理 | [`references/adb-ops-templates.md`](./references/adb-ops-templates.md) | 1280×720 纯 ADB/`nemu_ipc` 坐标模板、整理模式顶栏守卫与金丝雀校验规范 |
| 核对规则不变量证明或 I8 冲突归因 | [`references/invariants-proof-report.md`](./references/invariants-proof-report.md) | I1–I14 规则不变量形式化证明与 I8 快速选择冲突归因报告 |

## 1. 端到端全账号一体化 6 步最优流水线

开刷或重配前先用 `e7ctl sync-aes` 同步自动整理参数，在游戏内打开一次保管箱并用只读 `e7ctl capture` 同步最新英雄、装备与 378+ 神器库（提醒用户自查**英雄等待室**）。若涉及新抽扩编，先按 `references/hero-roster-skill-sop.md` 完成一手查源与专武核对，在实机换装前一次性纳入全局方案。

1. **先清 `+0` 废胚**：先 `e7ctl audit` / `e7ctl eval` 列明细获用户明确授权，单件垃圾装金丝雀验证通过后再放量；绝不拆卖旧 `+15`。
2. **全量强化库存高优胚**：用 `e7ctl eval --single` 或 `e7ctl batch-enhance` 按 v2.2 止损规则分段推进。
3. **按缺口敲铁与炼制**：用 `e7ctl craft` 补齐稀缺套装/部位短板并连续强化。
4. **集中无损重铸 `Lv85+15`**：由 `e7ctl reforge` 按 `RAW code` 自动路由 6 类精髓执行重铸。
5. **终版抓包 → 一括求解 → 代码门禁与人工批复 → 实机落盘回读**：
   - 交付前门禁：`e7ctl regear-report --artifacts-plan <artifacts_plan.json> --strict-exit` + `e7ctl post-gate --plan-dir <plan_dir> --strict-exit`（自动覆盖 L1–L6、隐私、哈希与回执落盘，详见 `references/regear-review-checklist.md`）；
   - 人工裁决：经独立只读子代理语义对抗复审并交付完整前置确认卡与交互式 HTML，获逐角色批复后再执行 `e7ctl equip` / 重铸 / 养成（二档 `+15` 梯次下放）； <!-- human-gate: POST-E7-025 逐角色确认批复 -->
   - 落盘回读：`e7ctl post-gate --manifest <manifest.json> --pre-raw <pre.json> --post-raw <post.json> [--skip-phase3-s0] --strict-exit`（失败按 `retry_only_arg` 传 `e7ctl equip --only` 补穿闭环）。
6. **最后一步才动变换石**：仅对上场高收益成品，在 `min_reserve` 底线内用 `e7ctl mod` 与 `e7ctl apply-mod` 微调。

## 2. 引擎发现与快捷入口

`scripts/e7_cli.py` 依次查找 `E7_CTL_BIN` → `PATH` 中 `e7ctl` → `E7_OPS_ENGINE_DIR/.venv` → `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`，全部缺失时输出安装指引并退出 `127`。全部 41 子命令与环境变量见 [`references/e7ctl-commands-and-env.md`](./references/e7ctl-commands-and-env.md) 与仓根 [`.env.example`](../../.env.example)。

```powershell
e7ctl paths --redact --json-out
e7ctl driver-status --json-out
e7ctl capture --comp-id <ID> --out "<export.json>" --min-heroes 100
e7ctl post-gate --list-rules --json-out
```

## 3. 核心红线（21 项不可违背）

<!-- human-gate: POST-E7-025 删装前人工明细授权 -->
1. **先列明细获明确授权后再萃取/出售**：任何萃取或出售实机操作（含 1 件金丝雀装、快速选择或批清）动手前必须展示完整装备明细表并获用户明确授权，未授权严禁删装。
<!-- human-gate: POST-E7-021 单件金丝雀验收 -->
2. **批量实机前必须单件垃圾装金丝雀验证**：清包、萃取、出售、强化、敲铁、重铸放量前，先用 1 件获授权垃圾装跑通坐标、OCR、二次弹窗与回读验收。
3. **禁止用过期导出档决策**：分析前核对导出时间，过期先打开保管箱并用 `e7ctl capture` 重抓。
4. **全简体中文输出**：英雄、套装、部位与属性统一用官方简体中文名，未知新套装强制保留提示不误杀。
<!-- human-gate: POST-E7-025 升级点技能拆装确认 -->
5. **旧 `+15` 零占格衣架与 PvP/PvE 防拆装**：已穿戴旧 `+15` 默认保留，换下二档梯次下放给 PvE 或仓管，严禁拆现役 PvP 主力装给 PvE 工具人（见 `references/pve-safety.md`）；英雄升级、点技能与拆穿装须先获确认。
6. **变换石后置与预留底线**：变换石仅在终版配装后（第 6 步）经 `e7ctl mod` / `e7ctl apply-mod` 微调并严守 `min_reserve` 底线（默认留 2、速度留 3），禁止强化前消耗。
7. **纯 ADB/`nemu_ipc` 零容错护栏**：优先 `nemu_ipc` 共享内存截屏与本地 CPU OCR，禁止跨页盲点与主会话堆大图；`clean-bag`/`clean-vault` 默认 `--dry-run`，强制 `1280x720` 与 `Pillow` Fail-Closed，绝不取消保护异界传说装。
<!-- human-gate: POST-E7-026 一手权威来源核实 -->
8. **攻略权威交叉核实**：引用官方主源加 1–2 个活跃权威站并标注日期（禁用停更站 `epic7x.com`），结合当前账号导出/实屏数据输出结论。
9. **换装前强制代码门禁、透明确认与落盘回读**：交付前必跑 `e7ctl regear-report --artifacts-plan <artifacts_plan.json> --strict-exit` 与 `e7ctl post-gate --plan-dir <plan_dir> --strict-exit`，经语义对抗复审与逐角色批复后再实机换装；落盘后必跑 `e7ctl post-gate --manifest <m.json> --pre-raw <pre.json> --post-raw <post.json> --strict-exit`（见 `references/regear-review-checklist.md`）。
10. **钢铁工坊重铸弹窗全量识图**：统一经 `e7ctl reforge` 执行（自动过滤 `eus*`、在页顶栏守卫、弹窗主/副词条与精髓双锁及零禁词熔断）。
<!-- human-gate: POST-E7-021 实机逐批实时汇报 -->
11. **实机执行逐人/逐批实时汇报**：执行 `equip`、`reforge` 或 `batch-enhance` 时，每完成 1 名角色或 1 批装备立即汇报进度、耗时与消耗，严禁长静默。
<!-- human-gate: POST-E7-026 祝福6座30槽实屏核对 -->
12. **星座的祝福先实屏核对 6 座 30 槽**：依 STOVE 公告 10773265，祝福面板为 6 座×5 槽共 30 槽（含 1 通用星座，噩梦需 1600 分），填槽前必须实屏核对当季各槽限制。
13. **降临与托管严禁自动买体力**：`e7ctl advent` 与 `e7ctl delegate` 默认 `--dry-run`，严禁自动耗叶或耗天空石补体（`delegate` 耗叶须双标一致，天空石永久硬禁）。
14. **实用角色实战套装优先**：未列入 `pure_mule_heroes` 的角色由 `e7ctl regear-plan` / `e7ctl regear-report --strict-exit` 强制 Check #15 拦截无套装散件（P0）与定位倒挂（P1）。
15. **远征单房硬锁、天空石永久硬禁与自愈防消费**：`e7ctl expedition` 强制 `once_per_room=True` 与天空石硬禁；`e7ctl recover` 永久禁点消费入口，强更（`APP_UPDATE_REQUIRED`）0 点击 Fail-Closed。
<!-- human-gate: POST-E7-026 新抽一手查源与专武核验 -->
16. **新抽评估一手查源与专武绑定交叉核验**：评估前只读 `e7ctl capture` 并提醒自查英雄等待室；机制仅认 `e7calc` + `CeciliaBot` + STOVE 原文，严禁采信搜索 AI 二手摘要；核对本号专武库后于换装前一次性扩编（见 `references/hero-roster-skill-sop.md`）。
<!-- human-gate: POST-E7-025 技能魔罗戈拉防浪费决策 -->
17. **最优性价比逐级技能强化防浪费尾档**：必查一手逐级 `enhance[]` 表，严禁对奶/辅/固伤/控场点纯浪费白字尾档，核算净省魔罗戈拉与传说催化剂并获批复后再执行（见 `references/hero-roster-skill-sop.md`）。
18. **378+ 神器同步配置与知识罐默认不动铁律**：神器冲突/职业/机制/S0 吃卡与 PvE 锁由 `e7ctl regear-report --artifacts-plan` 与 `e7ctl post-gate --plan-dir` 强校验；**Tier S1 知识罐默认 0 消耗且绝不自动执行，由用户亲自安排**，已强化 `>=+1` 副卡单独人工裁决（见 `references/artifact-powder-sop.md`）。
19. **双项卸装费、`RAW code` 精髓路由与成长素材总账门禁**：统一由 `e7ctl ledger-audit --strict-exit` 与 `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` 强校双项卸装费、6 类 `RAW code` 精髓、无属性企鹅/同体扣花/6 觉符文及全目录单源一致性与零隐私（见 `references/cost-materials-ledger-sop.md`）。
20. **Origin 8.8 日/周/月常防过时、多区服重置与互斥铁律**：严禁照搬已移除旧日常；按所属子区服重置点调度（Global `18:00` / 亚韩日 `02:00` / 欧服 `11:00`）；自动整理参数由 `e7ctl sync-aes` 对齐 `gear_rules.json`；宿主机运行大型 3D PC 游戏时严禁并行拉起 MuMu；提速不降标（见 `references/daily-weekly-routine-sop.md`）。
21. **次元探查 1–5 阶自动硬锁与 6–10 阶手控边界**：`e7ctl dim-explore` 锁定 `MAX_AUTO_STAGE = 5`、`0` 体力/门票/天空石、默认 `--dry-run` 且零英雄硬编码，局内续打必传 `--assume-stage <1..5>`；刷满舰桥/攻防研究/主题 Lv.50 后转 6–10 阶人工手控（见 `references/DIM_EXPLORE_SOP.md`）。
