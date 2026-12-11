---
name: weicoz-epic-seven
version: 1.17.1
description: >-
  《第七史诗》（Epic Seven）国际服统一规则真源、配装分析、强化止损、安全清包、声明式多波次配装编排、15 项机械硬门禁审核、全自动零金币换装、按 ID 上锁解锁、敲铁炼金、变换石打石、日清与商店巡检、星座祝福塞槽、降临本编队/情报采录/试阵矩阵、远征队像素极速轮转刷本与安全生命之叶补体、分级重登异常自愈状态机（含断线每 3 分钟自动连线检测与连通秒冷重启续跑）、统一异常反馈单系统、通用原生托管、纯只读实屏巡检、官方主源攻略核验及 AES/Fribbels 统一驱动入口：
  以 references/gear_rules.json 为单一规则真源并配套 golden_cases.json 跨仓回归夹具，支持动态环境探测、pktmon 代理兼容抓包、全中文账号体检、双轨强化止损与 K1–K8 保底、regear-plan 多波次编排、regear-report 15 项硬门禁、equip 全自动零金币换装、lock 自动上锁解锁（I8 边界保护）、craft 10 连敲铁/炼金塔定向炼制、apply-mod 属性变换石 6 重门禁实机打石、daily-audit 每日 07:00 日清巡检与抓包增量对比、shop-audit 商店只读清点与确认式购买、blessing-assign 6 座 30 槽星座祝福塞槽、advent 降临本编队/情报/试阵、expedition 远征队像素极速轮转引擎（0.57ms 像素门禁、13ms 微裁 OCR、防卡顿数据就绪校验、光/暗/水 3 远征 × 阶段 3/2/1 全难度零死等快轮、战斗零全屏 OCR、进战网络异常快检、异常自动记单与可选 --auto-recover/--wait-reconnect 断线每 3 分钟连线检测秒重登续刷、单房仅打 1 次四重硬锁、天空石永久硬禁+生命之叶 3 重像素硬锁）、recover 重登/断线/弹窗 15 态分级自愈与有界 3 分钟连线守候（含前台包名/桌面拉起、客户端强更 Fail-Closed、无进展 BACK 早停与永久硬禁消费入口）、faults 统一异常反馈单去重/脱敏/汇总管理、delegate 通用原生托管（0 叶子 0 天空石硬锁）、inspect 纯只读实屏巡检（含 BlessingIconMatcher 纯图标 ZNCC 匹配）、fact-check STOVE 官方核验、sync-aes、driver-status 与纯 ADB 安全清仓。
  用于处理《第七史诗》日常巡检、刷本前同步、抓包采数、账号诊断、装备上锁/清包/强化/敲铁/炼金/重铸/打石、多波次配装编排与审核、实机换装与星座祝福填槽、商店清点采购、远征队全自动刷本、断线每 3 分钟自动连线检测与重登自愈及故障单追踪、原生托管刷本、实屏只读巡检、权威攻略核验与降临本试阵监控。
---

# 《第七史诗》统一操作与配装决策 SOP（v1.17.1）

一句话：本 Skill 以 `references/gear_rules.json`（规则 `v2.2`）为唯一规则真源（`E7_GEAR_RULES_PATH` 可覆盖），统一驱动本机抓包、体检、强化止损、清包与 `AutoEpicSeven` / `Fribbels` 协作；完整人类手册见同目录 [`README.md`](./README.md)。

## 0. 能力矩阵与统一驱动路由

| 需求类型 | 执行入口 | 说明 |
| :--- | :--- | :--- |
| 单一规则真源与跨仓夹具 | `references/gear_rules.json` + `scripts/golden_cases.json` | 规则 `v2.2`：外置全部 ES/GS 权重、套装、11 协同簇、双轨阈值（含 `+9` 非鞋 `>=12` 速、Lv88 单固 `+0` 拦截）、K1–K8（同步享稀缺宽容）、双表上级变换石 `mod_gem`（`reforged`/`unreforged` 1–6 跳）与三档自动整理参数；`gear_eval.load_gear_rules()` 供下游零耦合复用 |
| 公共高速实机驱动底座 | `scripts/e7_fast_driver.py` | 零硬编码统一驱动底座：`discover_adb_and_nemu` 自适应探测 ADB/MuMu/Serial（支持 `E7_AES_CONFIG_JSON`、PATH、只读注册表与通用目录）、`FastScreenCapture`（MuMu 12/15 `nemu_ipc` 11ms 内存直读，降级 `adb_stream`/`adb_pull`）+ `PersistentAdbShell`（持久 `adb shell` 36ms/tap、断线重连）+ `FastOcrEngine` + `has_gold_coin_pixels`；统一赋能全部实机脚本 |
| 统一驱动环境体检 | `scripts/e7_cli.py driver-status` | 脱敏探测 `gear_rules.json`、AutoEpicSeven、Fribbels、ADB、MuMu 12 `nemu_ipc` 与 Pillow 就绪状态 |
| 刷本前同步 AES 安全整理参数 | `scripts/e7_cli.py sync-aes` | 按 `AccountProfile` 阶段生成 `Combat.Combat.RepeatCombat*` JSON；兼容真实两段 `task/data` API 响应并自动透传 `AES_LOCAL_API_TOKEN`；默认 `--dry-run`，`--apply` 经 `E7_AES_CTL` / `E7_AES_API_URL` 推送 |
| 实时抓包导全量 JSON | `scripts/e7_cli.py capture` | Windows 内置 `pktmon` 抓 TCP `3333/5222` 经 Fribbels 解码，兼容虚拟网卡代理且零 Npcap；默认 `--boot-wait 18` / `--lobby-wait 22` + `force-stop` 后固定等 `3s` 防半开流干扰（支持 CLI 覆盖）；补齐 `set_might`→`FervorSet`、`set_weak`→`WeakeningSet`；内置 `--min-heroes`（默认 1，全量推荐 100）与 `--expect-lv90-ids` 机械完整性门禁 |
| 全中文账号体检与重铸清单 | `scripts/e7_cli.py analyze` | 全简体中文英雄/套装诊断、一速上限、闲置极品与统一口径重铸清单（`estimate_reforged_lv90` + `AccountProfile` 零差异对齐 Fribbels），划出 PvE 保护名单 |
| `+0~+15` 强化止损与 K1–K8 保底 | `scripts/e7_cli.py eval` | 批量复用 `evaluate_batch()`（位掩码 + 查表 O(1) 协同匹配）与 `AccountProfile` 校准、Lv85+15 重铸后评估、变换石潜能与稀缺保护，或 `--single [--stage early\|mid_late\|endgame]` 单件评估；细则见 `references/enhance-rules.md` |
| 属性变换石潜能与 Top 改词条清单 | `scripts/e7_cli.py mod` | 区分 Lv90 重铸档与 Lv88/Lv85 未重铸档（均值 0.50、1–6 跳），严守禁洗速度、套装核心定位、扣源词条净收益门槛、已改装重洗门槛与 **库存预留底线 `min_reserve`**（默认留 2、速度留 3，严禁清零），联动 `fribbels_optimize(use_substat_mods=True)` |
| 声明式多波次配装编排器 | `scripts/e7_cli.py regear-plan` + `scripts/regear_pipeline.py` | 声明式策略 JSON（模板 `references/regear-policy-template.json`）驱动：只读导出禁覆写 `autosave.json` → 波次顺序求解（`prefer_original_if_untouched`/`keep_if_worse`/`exclude_sets`/`pure_bag_only`/`max_item_gs`/0 保管箱/锁定 PvE 零改动断言）→ Phase B 严格后置 6 座 30 槽星座祝福（实用角色 `mode=combat` 默认强制从二档池凑完整 `4+2` 实战套装且满足定位约束后最大化 ES，仅显式 `allow_222=true` 接受 `2+2+2`，凑不出严禁静默塞散件并记入 `usable_blessing_unfilled`；仅显式 `pure_mule_heroes`/`allow_offset_scrap=true` 白名单允许纯高 ES 散件）→ Step 6 严格 `totGS>=0` 定位契合变换石筛出 → 自动跑 15 项机械硬门禁，默认 `--dry-run` |
| 配装 15 项机械硬门禁与透明审核报告 | `scripts/e7_cli.py regear-report` + `scripts/regear_report.py` | 0 Token 秒级执行 15 项机械硬门禁（Check #1–#14 保持兼容 + Check #15「实用角色禁无套装散件与定位自洽检查」：覆盖 Phase A/B 全部 6 件非 `pure_mule_heroes` 角色，0 套装/零散 2 件套一律 P0 `USABLE_HERO_BROKEN_SET`，HP 坦克/斗士/精灵师右三攻%主属或攻%畸高血%过低倒挂报 P1 `ROLE_STAT_INVERSION`，支持 `--pure-mule-heroes`/`--allow-222`/`--require-4-plus-2`），输出 `verdict=PASS\|NEEDS_FIX`、`--strict-exit` 与 Orca/浏览器双兼容交互式 HTML 审核报告；SOP 见 `references/regear-review-checklist.md` |
| 高性能实机全自动换装状态机 | `scripts/e7_cli.py equip` + `scripts/equip_runner.py` | 1280×720 简中高性能引擎（全面复用 `e7_fast_driver.py`：`nemu_ipc` 11ms 内存直读 + 持久 `adb shell` 36ms 触控 + `ocr_line` 10ms 单行区 + 左卡 0.2ms 亮带切行批量 `ocr_lines`）：零惯性 Tap-to-Advance 英雄轮盘 + 100% 召回小桶 `(1100,335)` 单步标题栏兜底（含全星级回退与别名容错）+ `enter_s` 防截断/防误触优化（实机 74/74 英雄、357 槽、0 金币、0 失败）→ 实测副词条 1–4 筛选代价模型 + 三大卡顿热点状态确认 + 套装弹窗像素预筛+双 ROI 绝对锚点 `is_set_popup_open()`；三重零风险硬门禁与双格式 checkpoint，默认 `--dry-run` |
| 降临本编队/情报采录与试阵矩阵 | `scripts/e7_cli.py advent` + `scripts/advent_runner.py` | 复用 `e7_fast_driver.py` 的两层解耦自动化：Layer A 原语（大厅清弹窗、战斗→赛季→降临导航、宠物同行 `(88,639)->(482,616)` 与托管 `(224,679)`、3队×4选3 菱形槽与战力增量守卫、属性+职业双筛选 0 翻页、黄色 `+` 防重选与「传送英雄」`keyevent 4` 自愈、跨队占位先覆盖释放指引、战斗中 `? (1004,40)` 攻掠首领、CLEAR/FAILED/跳过/阶段追踪、零损耗撤退 `(1240,40)->放弃战斗->结束`、结算离开 `(126,660)`/下一个难度 `(1180,593)`）+ Layer B 声明式策略执行 + 新增 `--dump-guide`（自动切换 P1/P2/P3 页签滚动采录首领机制并输出 JSON+MD 档案）与 `--trial-matrix`（零换装硬锁、按候选阵顺序试打记录推进深度/Boss 残血/翻车归因、连败 `--max-failures` 熔断对比表）；默认 `--dry-run`，硬守卫严禁自动消耗叶子或天空石买体力；坐标见 `references/adb-ops-templates.md` §10 |
| 远征队像素极速轮转与安全补体 | `scripts/e7_cli.py expedition` + `scripts/expedition_runner.py` | 复用 `e7_fast_driver.py` 的 1280×720 纯 3 远征像素极速引擎（0 大模型读图、单步 `106×–365×` 提速）：0.57ms 像素状态分类器 `classify_screen_pixels()` + 防卡顿数据就绪强门禁 `_wait_recruit_list_ready()` + 13ms 单行微裁 `scan_recruit_rows_fast()`（空行 0 OCR）；默认 `--fast-rotate`（地图私邀优先、阶段 `3/2/1` 全收且 `3>2>1` 优先、刷新冷却 0 等待直切下只、跨首领多轮 `--max-empty-cycles 6`）；进战加载轮询与战斗监控快检持续网络弹窗直接报 `NETWORK_ERROR_POPUP`，战斗中绿血条在屏 0 次全屏 `ocr_boxes()` + 0.35s 双帧旋转 `🔄A (1126,36)` 防误关 AUTO；实机异常自动调用 `fault_tracker` 记单（默认开启、`--dry-run` 严格 0 写单、可用 `--no-record-faults`/`--fault-dir` 控）；默认 Fail-Closed 不自动重登（`--max-net-recoveries 0`），显式开启 `--auto-recover` 或 `--wait-reconnect`（每 180s 自动连线探测，连通即秒冷重启回主地图无缝续刷并保留已跑场次/用叶/天空石/已打房间去重，报告含 `reconnect_probes_total`）仅处理纯网络类 `NETWORK_ERROR_POPUP`；完整保留单房只打 1 次四重硬锁、天空石永久硬禁与生命之叶 3 重像素硬锁；默认 `--dry-run`，坐标见 `references/adb-ops-templates.md` §13 |
| 分级重登与异常自愈状态机 | `scripts/e7_cli.py recover` + `scripts/e7_recovery.py` + `scripts/local_ai_diag.py` | 复用 `e7_fast_driver.py` 与 `fault_tracker.py` 的 15 态画面分类与分级自愈状态机：最高优先级检测前台包名/安卓桌面（`APP_NOT_IN_FOREGROUND`，受控拉起上限 `--max-app-launches 2`，超限 Fail-Closed 返回 `APP_LAUNCH_LIMIT_EXCEEDED`）与简/繁/英客户端强制更新弹窗（`APP_UPDATE_REQUIRED`，0 点击/0 BACK/0 重启/0 连线探针立即 Fail-Closed），以及版本服失败、`code:301/302`、普通断线重试弹窗、标题页、登录公告/签到/消费弹窗（连续无进展 BACK 上限 `--max-popup-back-stagnation 4` 早停 `POPUP_DISMISS_STALLED`）、大厅、战斗、赛季、远征地图与骑士团等；普通断线先重试（`--max-tap-retries 2`），连续错误码/版本服失败受控冷重启（`--max-cold-restarts 1`）；冷重启后仍断联默认立即 Fail-Closed（`NETWORK_UNREACHABLE_AFTER_RESTART`）写故障单，显式开启 `--wait-reconnect` 后进入纯标准库轻量 HTTPS/TLS 连线守候 `wait_for_connectivity()`（每 `--reconnect-interval-s 180` 探测一次，连通即立刻冷重启重登上线，受 `--max-reconnect-probes 20` / `--max-reconnect-wait-s 3600` / 连通重登 2 轮上限熔断返回 `RECONNECT_WATCH_TIMEOUT` 并写脱敏故障单）；支持可选 `--local-ai-diag`（默认关闭，仅在失败写单且存在现场截图时只读调用 `weicoz-local-ai-suite` 提取 OmniParser 控件摘要、可选 Qwen3-VL 坐标候选与 `d3-mini` 5 类归因附注写入故障单，退出码 2/3/503/超时优雅降级且绝不用于点击或消费决策）；永久硬禁点击商店/礼包/天空石/召唤/充值/购买（`SKYSTONE_FORBIDDEN_KEYWORDS`），进游后按 `--target lobby\|battle\|season\|expedition_map\|guild_war` 安全导航；默认 `--dry-run`（0 点击 0 重启 0 sleep 0 联网探测 0 本地 AI 调用） |
| 统一异常反馈单系统 | `scripts/e7_cli.py faults` + `scripts/fault_tracker.py` | 结构化异常反馈单管理（`list` / `show` / `resolve` / `export`）：按 `(script, error_code, page_state, canonical_message)` 稳定根因指纹自动去重累加 `count`（剥离 OCR 噪点/节点后缀/动态目标与步数参数，保留 `code:301/302` 等子错码区分并 100% 兼容历史旧单读取与 `resolve`，`FIXED` 复现自动重开 `OPEN`），支持可选 `local_ai_diag` 结构化只读诊断附注（默认 `None` 完全向后兼容，自动脱敏与体积截断），内置隐私/绝对路径/IP/Token 自动脱敏、并发文件锁与原子写入 `index.json` + `OPEN_FAULTS.md`；默认目录 `E7_FAULT_DIR` 或 `~/.weicoz-e7/faults` |
| 通用原生托管战斗自动化 | `scripts/e7_cli.py delegate` + `scripts/delegate_runner.py` | 覆盖降临/讨伐/精灵祭坛/支线/裂隙（`--mode advent\|hunt\|altar\|sidestory\|rift`）的原生托管状态机：默认 `--dry-run` 且硬锁 `max_leifs=0`、`allow_skystone=False`（天空石永久硬禁，消费叶子需同时传一致 `--max-leifs` 与 `--confirm-max-leifs`）；前置检查宠物同行（支持 `--auto-pet`）与 1 次首通记录；强制勾选「优先使用持有的行动力 `(571,322)`」并像素/OCR 回读确认、按 `--energy-budget` 换算滑块且不超持有体力、开始/确认弹窗全量 OCR 禁词核验；支持 `--action start\|status\|collect`（`check_delegated_status` 只读查运行态供跨游切换安全核对）；坐标见 `references/adb-ops-templates.md` §11 |
| 纯只读零消耗实屏巡检器 | `scripts/e7_cli.py inspect` + `scripts/screen_inspector.py` | 严格只读白名单 + 写操作禁词熔断 + Fail-Closed：`--buffs`（`assert_free_unequip()` 换装前置门禁）、`--blessing-slots`（集成 `BlessingIconMatcher` 11 张属性/职业纯图标 ZNCC 匹配与 `export_blessing_icon_crops`，缺模板/低置信 Fail-Closed 绝不脑补，支持 `E7_BLESSING_ICONS_DIR` 与 `--out-blessing-json` 兼容 Check #12）、`--events`（临期置顶告警）、`--resources`（资产与容量）；默认 `--dry-run` |
| 官方主源攻略核验与反二手门禁 | `scripts/e7_cli.py fact-check` + `scripts/fact_checker.py` | 纯标准库离线可测核验门禁：来源四级分级（`PRIMARY_OFFICIAL` / `ACTIVE_COMMUNITY` / `BLOCKED_STALE` 硬拦 `epic7x.com` / `UNTRUSTED_SUMMARY` 硬拦 AI 与搜索摘要）；STOVE 公告正文拉取与 HTML/JSON/本地文件解析；内置三类确定性核验器（`--mode banner` 卡池是否真限定、`--mode schedule` 活动/降临/维护时间窗与 UTC/UTC+8 换算、`--mode premise` 规则前提断言与自动生成 `live_screen_todo`），输出 JSON+Markdown 证据卡并支持 `--strict-exit`（`FAIL=1` / `NEEDS_LIVE_SCREEN=2`） |
| 清包前按 ID 自动上锁/解锁 | `scripts/e7_cli.py lock` + `scripts/lock_runner.py` | 支持 `--ids`/`--ids-file`/`--auto-i8`（自动筛 I8 四类必锁未锁边界件）、`NemuIpcInput` + 零点击 4×4 预筛 + 固定行 15 框微裁五元组核验 + 触底停滑与三态锁像素守卫；解锁须额外传 `--confirm-unlock` 双重确认，默认 `--dry-run` 严格 0 点击 |
| 整理模式按 ID 精准出售/萃取 | `scripts/e7_cli.py dispose` + `scripts/dispose_runner.py` | 支持 `--action sell\|extract`、`--ids`/`--ids-file`、`--stop-at-confirm` 与 `--allow-max15`；内置普通背包顶栏守卫（整理态禁点 `slot_tabs`）、空选优先防 `[0]` 误读、同 `(gear,set)` 页面外层循环 + 固定行 15 框微裁 + 触底停滑、纯暗底无锁按钮适配、二次确认弹窗 OCR 核验与 4.0s 结算轮询（已退整理态禁点 `reset`）；硬拦已锁/保管箱/已穿戴、`extract` 禁 `enhance>0`/`lv>=88`、`sell` 默认禁 `+15`，默认 `--dry-run`，标定坐标见 `references/adb-ops-templates.md` §4.2 |
| 钢铁工坊敲铁与炼金塔定向炼制 | `scripts/e7_cli.py craft` + `scripts/craft_runner.py` | `--mode forge`（10 连/单敲，金币与材料双底线保护、绿灯/赌速胚自动上锁回读）与 `--mode conversion`（套装+主属定向炼制、转换石预留底线）；严禁自动删/卖/萃废胚，默认 `--dry-run` |
| 属性变换石实机打石状态机 | `scripts/e7_cli.py apply-mod` + `scripts/mod_runner.py` | 6 重硬门禁（+15 满级、禁洗速度、非降分 `totGS>=0`、库存 `min_reserve` 底线、实机五元组核验、最终弹窗全量核验 + 0 禁词）与原子断点续跑，配套 1700 次 M1–M3 属性测试，默认 `--dry-run` |
| 每日 07:00 日清只读与增量对比 | `scripts/e7_cli.py daily-audit` + `scripts/daily_audit.py` | 全程受 `ReadOnlyGuard` 保护：大厅/活动/背包 4 子页签逐格清点 + 前后 Fribbels 导数增量对比（英雄/Lv90/高分新装）+ 临期与溢出告警 + `STATUS.md` 变更草案生成，默认 `--dry-run` |
| 商店只读清点与确认式购买 | `scripts/e7_cli.py shop-audit` + `scripts/shop_auditor.py` | 支持暗影商会/降临交易所/支线商店多页只读清点与优先级评估；`--execute` 强制校验 `--approved-items` 批准清单（缺件 Fail-Closed 0 启动），天空石默认永久硬禁（须双标解锁），默认 `--dry-run` |
| 星座的祝福 6 座 30 槽塞槽器 | `scripts/e7_cli.py blessing-assign` + `scripts/blessing_runner.py` | 前置纯内存强门禁校验 `blessing_plan.json`（Check #12 星座/属性/职业/倍率 + Check #15 防散件），永久硬禁重置与天空石消耗，支持断点续跑与 `>=1600` 分回读，默认 `--dry-run` |
| 背包旧 `+15` 与好胚结构审计 | `scripts/e7_cli.py audit` | 区分已穿戴旧 `+15`（零占格衣架默认保留不拆卖）与背包无主低分 `+15`（优先梯次下放，溢出才可选出售）、Lv90 重铸预估、K8 `+15` 保底、`<=Lv84` 旧装全覆盖、`locked`/`l` 锁保护、UI 碰撞告警、未知新套装兜底与 `herodata.json` 时效提醒 |
| 背包 / 装备保管箱安全清仓 | `scripts/e7_cli.py clean-bag` / `clean-vault` | 统一复用 `e7_fast_driver.py` 共享内存截屏（自动降级 `adb_stream` → `adb_pull`）与持久 `adb shell` 触控 + `mCurrentFocus`/`mFocusedApp` 前台校验 + `1280x720` 校验 + 蓝光页签/保管箱视觉熔断 + 复选框二次回读 + `--confirm-xy` 范围校验 + `--stage` 动态读真源，默认 `--dry-run`；清包前须先锁紫+0 绿灯/稀缺边缘/未知新套（详见 `references/invariants-proof-report.md` I8） |
| 背包内置筛选与详细视图找装 | `scripts/e7_cli.py find-bag` + `scripts/bag_finder.py` | 导出 1280×720 实机标定筛选坐标、详细视图 4×4 网格几何与 `references/stat_icons/*.png` 8 大属性 `17×17` 灰度模板（OpenCV/NumPy/纯标准库 ZNCC，不达阈值 Fail-Closed 返回 `UNKNOWN` 回读右侧中文卡），默认 `--dry-run` |
| 原生「批量强化」确定性状态机 | `scripts/e7_cli.py batch-enhance` + `scripts/batch_enhancer.py` | 复用 `e7_fast_driver.py` 持久 `adb shell` 触控、11ms 内存抓帧与分级 CPU OCR 句柄；保持 5 重硬代码安全门禁（强制 `+3→+6→+9→+12→+15` 单步推进、单帧多卡 8 图标+避图标纯数字 ROI 批读、`validate_enhance_ocr_transition`+`2×` 放大留白重扫兜底、`v2.2` 自动止损取消勾选+像素回读确认、绝不触碰出售/萃取），默认 `--dry-run`、默认黄灯停手（需 `--allow-yellow` 放行）并支持 `--audit-log`/`--out-dir`/`--wave-label` 全量基准落盘 |
| 批量强化智能选装与五元组核验 | `scripts/e7_cli.py select-batch` + `scripts/batch_selector.py` | 离线从 Fribbels 导数按优先级筛出高优胚一键生成 `registry.json`；`--execute` 逐格点选后 OCR 右侧详情卡做五元组核验，不匹配立刻反选绝不误选错装，默认 `--dry-run` |
| 钢铁工坊无损重铸状态机 | `scripts/e7_cli.py reforge` + `scripts/reforge_runner.py` | 接入 `e7_fast_driver.py` 内存直读截屏 + 持久 `adb shell` 触控 + `ocr_line`（顶栏/精髓/金币）+ 亮带切行批量 `ocr_lines`（左预览卡与最终确认弹窗，低置信/缺字段自动回退 `ocr_full` 兜底，单件提速至 12–18s）；绝不放宽 5 重硬门禁与 100% 确认弹窗核验红线（`code` 前缀确定性路由自动过滤 `eus*`、部位蓝光幂等 + 内置精准筛选直达、顶栏在页守卫、确认弹窗 `只能重铸1次 + Lv85→90 + 主属 + 4/4 副属 + 精髓全称 + 200 + 0 禁词`、`0.65s×6` 动态轮询与 `-350k`/`-200` 账实核对），默认 `--dry-run` |
| 装备保管箱批量取出规划与转移 | `scripts/e7_cli.py vault-move` + `scripts/vault_mover.py` | 自动筛保管箱高优待强化（单批硬上限 `<=20` 件）；`--execute` 严格核对 `N/20` 与确认弹窗 `已选择N个装备` 一致才点确认，不一致点取消熔断，默认 `--dry-run` |
| 基准、属性测试与形式化证明 | `scripts/bench_e7.py` / `test_properties.py` / `verify_invariants.py` | 1,897 件实盘与截屏基准；18 类历史 Bug 属性测试（纯标准库确定性 RNG+缩减器）；I1–I14 隐式不变量形式化验证，报告见 `references/invariants-proof-report.md` |
| 挂机刷本 / 全员原生配装 | MCP `autoepicseven` / `fribbels`（或 `E7_AES_CTL` / `E7_FRIBBELS_CTL`） | 长时间无人值守刷本走 AutoEpicSeven；原生 `backend.jar` 全员零冲突重配走 Fribbels |
| 版本、卡池、副本与资源攻略 | `weicoz-game-guide` + 账号实况交叉分析 | 须经官方主源 + 1–2 个活跃权威攻略站交叉核实并结合当前账号实况输出结论 |

## 1. 端到端 6 步最优流水线（变换石严格后置）

> 开刷前先用 `sync-aes` 同步安全自动整理参数；整理前打开一次保管箱 `capture` 抓包并跑 `audit`/`eval`。

1. **先清 `+0` 废胚**：列明细获用户授权，单件金丝雀通过后再放量；仅清真正占格的 `+0` 废胚与已确认失败半成品，**绝不拆卖旧 `+15` 成品**。
2. **全量强化库存高优胚**：集中强化库存神胚、赌速胚与绿灯半成品，每段用 `eval --single` 或确定性状态机 `e7_cli.py batch-enhance`（原生「批量强化」波次提速 20–40x，5 重硬代码安全门禁：单步推进、单帧多卡图标+避图标数字解析、`2×` 留白重扫、v2.2 止损自动取消勾选+像素回读确认与 Fail-Closed 熔断，严禁凭肉眼或模型自由发挥连点）。
3. **按强化后新缺口敲铁与炼制**：针对强化后暴露的稀缺套装与部位短板集中敲铁/炼制并连续强化。
4. **集中无损重铸 `Lv85+15`**：统一进钢铁工坊无损重铸 `recommend_reforge` 达标 `Lv85+15` 成品。
5. **终版抓包 → 一括最优配装 → 对抗审查与透明 HTML 确认**：游戏内打开一次保管箱抓 1 次终版全量包，用 Fribbels 原生优化器一括最优零冲突配装；必须运行 `e7_cli.py regear-report` 过 7 项确定性预审并派**独立只读子代理（Antigravity/Claude Code，不用 Codex）**完成 7 维度对抗式审查（P0/P1 必收敛复审通过），交付交互式 HTML 审核报告获用户逐角色确认并归档配装思路后方可实机换装（T0/T1 换下的二档 `+15` 梯次下放给 PvE/2 线/仓管作「零占格衣架」）。
6. **最后一步才动变换石**：仅对最终配装器选入上场的高收益成品、严格在 `min_reserve` 预留底线内点对点微调，**绝不在强化前消耗、绝不清空变换石库存**。

## 2. 环境变量约定（全部外置，零硬编码）

模板见仓库根 `.env.example`：
- **规则与驱动**：`E7_GEAR_RULES_PATH`（覆盖规则 JSON）、`E7_AES_DIR` / `E7_AES_CTL` / `E7_AES_API_URL` / `E7_AES_CONFIG` / `E7_AES_CONFIG_JSON`（供 `e7_fast_driver` 自动探测 ADB/MuMu/Serial） / `E7_AES_API_TOKEN`、`E7_FRIBBELS_CTL`
- **抓包、分析与核验**：`E7_FRIBBELS_DIR`、`E7_EXPORT_JSON`、`E7_PKTMON_COMP_ID`、`E7_FRIBBELS_API_URL`、`E7_HTTP_PROXY`（可选，`fact-check` 代理）、`E7_BLESSING_ICONS_DIR`（可选，覆盖 `references/blessing_icons/` 11 张属性/职业模板目录）
- **ADB、截屏与日志**：`E7_ADB_PATH`、`E7_ADB_SERIAL`、`E7_NEMU_FOLDER`（MuMu 12 目录）、`E7_NEMU_INSTANCE_ID`（默认 `0`）、`E7_CAPTURE_BACKEND`（`auto|nemu_ipc|adb_stream|adb_pull`）、`E7_PACKAGE_NAME` / `E7_ANDROID_PACKAGE`（默认 `com.stove.epic7.google`）、`E7_CONNECTIVITY_PROBE_URL`（可选，断线连线探针地址，默认公开页 `https://page.onstove.com/`）、`E7_PROXY_URL`（可选，连线探针代理，优先级高于 `HTTPS_PROXY`/`HTTP_PROXY`，严禁硬编码私有端口）、`E7_LOG_DIR`、`E7_FAULT_DIR`（统一异常反馈单目录，默认 `~/.weicoz-e7/faults`）
- **可选本地视觉诊断附注**：`LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT`（可选，仅在显式开启 `recover --local-ai-diag` 时供 `local_ai_diag.py` 只读调用 `weicoz-local-ai-suite`；未配置时静默跳过，严禁硬编码私有 IP/端口/Token）

## 3. 常用命令速查

```powershell
$CLI = "<skill-dir>\scripts\e7_cli.py"
python "$CLI" driver-status
python "$CLI" sync-aes --json "<export.json>" --dry-run
python "$CLI" capture --comp-id <ID> --out "<export.json>" --min-heroes 100 --expect-lv90-ids "<reforge_audit.json>"
python "$CLI" analyze --json "<export.json>"
python "$CLI" eval --json "<export.json>"
python "$CLI" eval --single "lv=85 rank=紫 enh=9 set=暴击套 gear=项链 main=暴击伤害% subs=速度:12:4,攻击%:7:1,生命%:6:1"
python "$CLI" mod --json "<export.json>"
python "$CLI" audit --json "<export.json>"
python "$CLI" regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
python "$CLI" regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --rationales "<rationales.json>" --out-html "<review.html>" --out-audit-json "<audit.json>" --strict-exit
python "$CLI" equip --base "<base.json>" --plan "<plan.json>" --raw-export "<raw.json>" --summary "<summary.json>" --waves "Wave1-T0,Wave2-T1" --only "Mediator Kawerik" --checkpoint "<equip_ckpt.json>" --dry-run
python "$CLI" advent --plan "<advent_plan.json>" --diff hell --team-setup --battle --dry-run
python "$CLI" advent --diff hell --dump-guide --out-report "<boss_guide>" --dry-run
python "$CLI" advent --trial-matrix "<trial_matrix.json>" --max-failures 2 --out-report "<trial_report>" --dry-run
python "$CLI" advent --diff hard --retreat --dry-run
python "$CLI" expedition --bosses all --levels 1,2,3 --max-runs 30 --max-empty-cycles 6 --dry-run
python "$CLI" expedition --bosses moroi,symaqus,gigantes --max-leifs 2 --confirm-max-leifs 2 --auto-recover --max-net-recoveries 2 --dry-run
python "$CLI" expedition --bosses all --max-runs 30 --wait-reconnect --reconnect-interval-s 180 --max-reconnect-wait-s 3600 --dry-run --json-out
python "$CLI" recover --target expedition_map --dry-run --json-out
python "$CLI" recover --target expedition_map --dry-run --local-ai-diag --json-out
python "$CLI" recover --target expedition_map --wait-reconnect --reconnect-interval-s 180 --max-reconnect-probes 20 --dry-run --json-out
python "$CLI" faults list --status OPEN --json-out
python "$CLI" faults resolve FLT-xxxxxxxxxxxx --note "已修复" --commit <sha>
python "$CLI" delegate --mode advent --action start --energy-budget 400 --current-energy 480 --dry-run
python "$CLI" delegate --action status --json-out
python "$CLI" inspect --all --out-json "<inspect.json>" --out-blessing-json "<blessing_slots.json>" --out-md "<inspect.md>" --dry-run
python "$CLI" fact-check --mode banner --stove-id 10773265 --hero "<HeroName>" --single-official --strict-exit
python "$CLI" fact-check --mode premise --local-file "<notice.html>" --claims-json "<claims.json>" --strict-exit
python "$CLI" lock --export "<export.json>" --auto-i8 --dry-run
python "$CLI" dispose --action extract --ids "<id1,id2>" --export "<export.json>" --dry-run
python "$CLI" craft --mode forge --hunt wyvern --slot weapon --max-crafts 10 --dry-run
python "$CLI" craft --mode conversion --set 速度套 --slot 鞋子 --main 速度 --max-count 1 --dry-run
python "$CLI" apply-mod --plan "<mod_plan.json>" --export "<export.json>" --dry-run
python "$CLI" daily-audit --prev-export "<prev.json>" --curr-export "<curr.json>" --skip-screen --dry-run
python "$CLI" shop-audit --shop shadow_merchant --dry-run
python "$CLI" blessing-assign --plan "<blessing_plan.json>" --dry-run
python "$CLI" clean-bag --dry-run
python "$CLI" clean-vault --dry-run
python "$CLI" find-bag --set 速度套 --main 速度 --sub 暴击率% --view detail --dry-run
python "$CLI" vault-move --export "<export.json>" --limit 20 --dry-run
python "$CLI" select-batch --export "<export.json>" --location bag --out-registry "<batch_registry.json>" --dry-run
python "$CLI" batch-enhance --registry "<batch_registry.json>" --stage mid_late --max-stage 15 --out-dir "<logs>" --wave-label "wave1" --dry-run
python "$CLI" reforge --export "<export.json>" --out-dir "<logs>" --dry-run
```

## 4. 核心红线（不可违背）

1. **先列明细表、获用户明确授权后再萃取/出售**：任何涉及装备萃取或出售的实机操作（**包括 1 件金丝雀测试装、快速选择清理或按表批清**），动手前必须先向用户展示完整装备明细确认表（套装、部位、等级强化、品质、主属性、全部副属性、估 ES/GS、判定原因与动作），必须拿到用户明确授权后才可执行萃取/出售；未获授权严禁删除任何装备。
2. **实机批量操作前必须单件垃圾装金丝雀验证并沉淀回 Skill**：任何实机批量装备脚本（清包/萃取/出售/强化/敲铁/重铸）在正式放量执行前，必须先挑 1 件 100% 无争议底层垃圾装（经第 1 条获授权）做端到端金丝雀实测（校准按钮坐标 → 四元组 OCR 核对 → 二次确认弹窗 OCR 核对 → 完成后库存/结果回读），确认无偏移无异常并将修正坐标与流程沉淀回 Skill 后，才允许批量执行。
3. **绝不用旧导出档冒充当前现状**：动手分析前核对导出时间，过期先用 `capture` 重抓（含打开一次保管箱）。
4. **全简体中文输出**：英雄名、套装名、部位名与属性名一律使用官方简体中文名，未知新套装保留提示不误杀。
5. **旧 `+15` 零占格衣架与 PvP/PvE 防拆装铁律**：角色已穿戴装备占 0 背包/保管箱格，已穿戴旧 `+15` 默认原样保留不拆卖（持续贡献世界首领/活动战力）；T0/T1 主力换下的二档 `+15` 优先梯次下放给 PvE 工具人、远征/迷宫或 2 线/仓管，绝不轻易出售满级 `+15`；严禁拆现役 PvP 主力装备给 PvE 工具人（详见 `references/pve-safety.md`）；英雄升级、点技能与拆穿装动手前须获用户确认。
6. **变换石后置与预留底线**：变换石仅在终版配装后（第 6 步）对入选上场的高收益成品微调，严守 `min_reserve` 底线（默认留 2、速度留 3），绝不在强化前消耗、绝不清空库存。
7. **纯 ADB / `nemu_ipc` 零容错护栏**：优先 `nemu_ipc`（OpenGL bottom-up 垂直翻转，`2.5–5.0 ms/帧`）+ 本地 OCR 读屏，严禁跨页盲点、硬编码强化阶段 Y 坐标与主会话堆大图；`clean-bag`/`clean-vault` 默认 `--dry-run`，强制 `1280x720` 与 `Pillow` fail-closed，未传 `--confirm-xy` 停在二次确认弹窗；绝不取消保护异界传说装。
8. **攻略必须权威交叉核实 + 结合账号实况**：须引用官方主源 + 1–2 个活跃权威站标注来源与日期（禁用停更站 `epic7x.com`），结合玩家实时导出/实屏数据输出个体化决策。
9. **换装前强制透明 HTML 确认 + 独立只读子代理 7 维度对抗审查**：未经用户核对交互式 HTML 审核报告并逐角色确认，严禁实机拆穿装或消耗变换石；每次配装必须过 `regear-report` 确定性预审 + 独立只读子代理（Antigravity / Claude Code，不用 Codex）7 维度对抗审查，P0/P1 必收敛复审通过后方可交付确认，详见 `references/regear-review-checklist.md`。
10. **钢铁工坊重铸确定性直达与最终确认弹窗全量识图铁律**：重铸必须按 `code` 前缀确定性路由（自动过滤 `eus*` 深渊/特殊不可重铸装、`otherworld=615`/`manifest=700`）、部位蓝光幂等检测 + 内置精准筛选直达第 1 格（禁止盲翻）、每件前顶栏在页守卫（同时含「钢铁工坊」与「重铸装备」防跨日切大厅）、点击确认前必先截屏对最终确认弹窗执行 `4/4` 全副词条 + 主属性名值 + `200` + 对应精髓全称 + `只能重铸1次` + 零禁词（`出售/萃取/删除/天空石`）全量识图核验，并以 `0.65s×6` 动态轮询完成页（详见 `references/adb-ops-templates.md` 第 6 节）。
11. **实机执行逐人/逐批实时汇报铁律**：凡执行实机换装（`equip`）、打铁/重铸（`reforge`）或批量强化（`batch-enhance`），每完成 **1 名角色** 或 **1 批装备** 必须立即向用户输出一条实时进度反馈（包含完成明细、单人/单批耗时、金币/材料消耗与累计进度），严禁长时间静默跑完全程后才汇报；全部完成后再统一输出最终汇总报告与总耗时统计。
12. **星座的祝福必须先实屏核对当季 6 座 30 槽限制再填槽**：据 STOVE 官方公告 10773265（2025-06-05）与实证，祝福面板仅有 **6 个祝福星座**（5 属性 Boss 各 1 座 + 1 通用星座，每座 5 槽共 **30 槽**；通用星座可选跳过即 25 槽），每槽带「星座 + 属性 + 职业」硬限制与 `1×/2×` 倍率，噩梦仅需 2 级祝福 `1600` 分，支持天空石重置（冷却 7 天）；规划与填槽前**必须先实屏核对当季 6 座 30 槽属性/职业图标**并填入槽位约束，严禁按已证伪的 12 星座 60 槽仅按星座盲填。
13. **降临本自动化严禁自动买体力与防重选自愈铁律**：`e7_cli.py advent` 默认 `--dry-run`（显式 `--execute` 才实机点击），**硬性禁止自动消耗生命之叶（叶子）或天空石购买/恢复行动力**（配置校验、开战前、战斗轮询与结算全链路拦截并安全取消中止）；管理队伍严禁对已出黄色 `+` 的选中卡片二次点击，误入「传送英雄」详情页自动 `keyevent 4` 自愈，跨队迁移英雄须先覆盖释放原队占位。
14. **实用角色实战套装优先铁律（禁止把有用角色当纯 ES 散件衣架）**：Phase B 祝福填槽默认将所有未显式列入 `pure_mule_heroes`（且未设 `mode: "mule"` / `allow_offset_scrap: true`）的角色视为实用角色，强制在剩余二档 `+15` 池中寻找合法 `4+2` 实战套装（仅显式 `allow_222: true` 接受 `2+2+2`）并满足定位属性约束（生命坦克/斗士/精灵师禁右三攻击%主属与攻%畸高血%过低倒挂、高速启动手优先速度鞋），凑不出时**严禁静默降级为散件**，必须记入 `usable_blessing_unfilled` 与告警；同时 Check #15 对 Phase A/B 全部 6 件实用角色机械拦截无 4 件套散件（P0）与定位倒挂（P1）。
15. **远征队自动化单房只打 1 次与天空石永久硬禁铁律**：`e7_cli.py expedition` 默认 `--dry-run`（严格 0 点击）且 `--max-leifs 0`；**天空石永久硬禁**（`ALLOW_SKYSTONE_HARD_LOCK=False`，拦截全部天空石配置/按钮禁词，且购买生命之叶后必复核顶栏天空石未下降，下降立抛 `SKYSTONE_DECREASED_ABORT`）；仅当 `--max-leifs N` 与 `--confirm-max-leifs N` 相等且左卡 `(495,372)` 奶油黄选中边框 + 绿叶图标 + `80`/持有 `>0` 3 重像素硬锁全通过时才允许补体；单房间严格只打 1 次四重硬锁（`once_per_room`），绝不重复投入行动力复打同一房间。

## 5. 变更记录

- **v1.17.1**：修复 2026-12-11 每日故障单巡检发现的 3 项自愈与记单缺陷：① `e7_recovery.py` 升级至 15 态分类器，新增最高优先级 `APP_NOT_IN_FOREGROUND`（可注入/只读 ADB `dumpsys` 前台包名探针 + 异常安全降级 + 纯 OCR 安卓/MuMu 桌面特征兜底，彻底杜绝桌面 `Play商店` 误判 `LOGIN_POPUP` 连按 35 次 BACK），命中后受控拉起目标包名并受 `--max-app-launches`（默认 2）熔断返回 `APP_LAUNCH_LIMIT_EXCEEDED`；② 新增高于网络重试与登录弹窗优先级的 `APP_UPDATE_REQUIRED` 状态（覆盖简/繁/英客户端强更弹窗且零误伤常规公告/促销/大厅），命中后即使开启 `--wait-reconnect` 亦严格 0 点击/0 BACK/0 冷重启/0 连线探针立即 Fail-Closed 落单；③ 新增 `LOGIN_POPUP` 连续无进展 BACK 早停护栏（`--max-popup-back-stagnation`，默认 4，忽略时钟跳变）返回 `POPUP_DISMISS_STALLED`；④ 修复 `fault_tracker.py` 与 `e7_recovery.py` 同根因指纹分裂（剥离消息内 OCR 噪点、版本/节点后缀 `HK`/`SG` 与动态参数，保留 `code:301/302` 等子错码区分并 100% 向后兼容历史旧单读取与 `resolve`），补齐针对性离线回归单测与 GBK 控制台验证。
- **v1.17.0**：新增可选只读本地视觉诊断适配器 `scripts/local_ai_diag.py`（纯 Python 标准库、零硬编码），并接入 `fault_tracker.py` 与 `e7_recovery.py` / `e7_cli.py recover`：`fault_tracker.record_fault()` 新增可选 `local_ai_diag` 附注字段（默认 `None` 完全向后兼容，自动经 `sanitize_payload` 脱敏与 4KB 体积截断并在 `OPEN_FAULTS.md` 展示只读摘要）；`recover` 新增默认关闭的 opt-in 开关 `--local-ai-diag`（及 `--local-ai-timeout`，默认 `8.0s`），仅在失败写单路径（`UNKNOWN_SCREEN_TIMEOUT` / `MAX_STEPS_EXCEEDED` / 断线守候失败等）且存在现场截图时经 `LOCAL_AI_SUITE_*` 环境变量或本机 `weicoz-local-ai-suite` CLI（兼容 `~/.agents/skill-tiers/library/weicoz-local-ai-suite` 与 `~/.agents/skills/weicoz-local-ai-suite`）调用 `parse`（OmniParser 控件 Top-N）、可选 `locate`（Qwen3-VL-4B 坐标候选）与 `decide`（`d3-mini` 5 类归因：`network_disconnect`/`maintenance`/`ui_drift`/`popup_overlay`/`script_bug`）；未配置/退出码 2/退出码 3/HTTP 503 内存护栏/超时一律优雅降级不阻塞主流程且不重试热循环，严禁把小模型输出直接用于点击或消费决策，补齐 `test_local_ai_diag.py` 及 `fault_tracker`/`e7_recovery` 全量离线回归单测。
- **v1.16.0**：在 `e7_recovery.py` 与 `expedition_runner.py` 落地「任务过程中断线每 3 分钟（180s）自动连线检测，一旦连通立即冷重启重登上线并续跑」机制：新增纯标准库零依赖轻量 HTTPS/TLS 探针 `probe_connectivity()`（HEAD + 405 回退极小 GET、仅允许 `http/https`、代理按 `--proxy-url > E7_PROXY_URL > HTTPS_PROXY/HTTP_PROXY > 直连` 零硬编码）与有界守候循环 `wait_for_connectivity()`（`--wait-reconnect` 默认关闭保持 Fail-Closed，支持 `--reconnect-interval-s 180` / `--max-reconnect-wait-s 3600` / `--max-reconnect-probes 20` / 连通重登 2 轮防死循环熔断，超时返回 `RECONNECT_WATCH_TIMEOUT` 并自动写脱敏故障单）；`expedition` 支持 `--wait-reconnect` 透传并在恢复后完整保留已跑 `runs`、`leifs_used`、`skystones_before/after` 与 `completed_room_keys` 继续跑完剩余场次（严禁绕过干跑/天空石/生命之叶双标确认/`once_per_room` 四大红线），报告补充 `reconnect_probes_total` 与 `net_recovery_log`，同步在 `.env.example` 登记 `E7_CONNECTIVITY_PROBE_URL` 与 `E7_PROXY_URL`。
- **v1.15.0**：集成统一异常反馈单系统（`scripts/fault_tracker.py` + `e7_cli.py faults`）与分级重登/异常自愈状态机（`scripts/e7_recovery.py` + `e7_cli.py recover`），打通 `expedition_runner.py` 实机异常自动记单（`--dry-run` 严格 0 写单、error report 附带 `fault_ticket`、支持 `--no-record-faults`/`--fault-dir`）、进战加载轮询网络异常弹窗直报 `NETWORK_ERROR_POPUP` 与可选 `--auto-recover --max-net-recoveries N` 纯网络断线回远征主地图续刷（默认 `0` 保持 Fail-Closed，绝不绕过天空石/生命之叶/`once_per_room`/干跑硬红线），新增环境变量 `E7_FAULT_DIR` / `E7_ANDROID_PACKAGE`（完整历史见 [`README.md`](./README.md)）。
- **v1.14.0**：升级远征队模块为纯 3 远征像素极速轮转引擎（`scripts/expedition_runner.py` + `scripts/test_expedition_runner.py` 51 项回归测试），新增 0.57ms 像素状态分类器 `classify_screen_pixels()`、防卡顿数据刷新就绪强门禁 `_wait_recruit_list_ready()`、13ms 单行微裁快扫 `scan_recruit_rows_fast()`（空行 0 OCR）、战斗零全屏 OCR 监控（绿血条在屏 0 次 `ocr_boxes()` + 血条消失微裁秒退结算）与默认 `--fast-rotate` 3 远征 × 阶段 3/2/1 全难度零死等轮转（私邀优先、刷新冷却 0 等待直切下只、`--max-empty-cycles 6`，可用 `--no-fast-rotate` 回退），100% 保留全部天空石/生命之叶/单房仅打 1 次硬安全红线（完整历史见 [`README.md`](./README.md)）。
- **v1.13.0**：集成远征队全自动刷本与安全生命之叶补体模块（`scripts/expedition_runner.py` + `scripts/test_expedition_runner.py` + `e7_cli.py expedition`），支持主地图 3 首领动态识图、非公开邀请优先/公开招募自动刷新、全等级 `1/2/3` 筛选、单房间严格只打 1 次四重硬锁（`once_per_room`）、天空石永久硬禁 + 生命之叶 3 重像素硬锁与双确认上限、双帧旋转 `🔄A (1126,36)` AUTO 识别、被抢杀弹窗自动跳过与一键 `查看全部结果 (861,665)` 领奖，同步沉淀 1280×720 远征全页实测坐标模板至 `references/adb-ops-templates.md` §13。
