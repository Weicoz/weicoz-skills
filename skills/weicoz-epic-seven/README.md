# weicoz-epic-seven：《第七史诗》操作 SOP 与 `e7-ops-engine` 入口（v2.3.3）

面向人类玩家与维护者的使用手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)）。

自 **v2.0.0** 起，《第七史诗》（Epic Seven，国际服 Origin 版本）全部自动化脚本、规则单一真源（`gear_rules.json` v2.2）、配装策略模板（`regear-policy-template.json`）与视觉图标资产（`stat_icons/`、`blessing_icons/`）已迁移至独立工程仓 **`e7-ops-engine`**，由统一 CLI **`e7ctl`** 对外提供服务。**v2.1.0** 进一步沉淀了全账号一体化扩编、逐级技能强化、378+ 神器/知识罐与金币/成长素材总账 SOP；**v2.2.0** 新增 Origin 8.8 完整日常 / 周常 / 双周 / 月常操作规范、已移除旧日常防过时清单、国际服多子区服重置时间规范、MuMu 与大型 3D PC 游戏互斥护栏及「关键节点状态核验 + 提速不降标」准则；**v2.3.0** 新增「次元探查（星之旅程·归途）」跨账号通用与高速通关 SOP（1–5 阶 `e7ctl dim-explore` 全自动硬锁与刷满舰桥/攻防研究/主题 + 6–10 阶手控机制速查表）。

本 Skill 聚焦三件事：
1. **作业流程与决策 SOP**：Origin 8.8 日/周/双周/月常闭环与多区服重置排程、次元探查（星之旅程·归途）跨账号 1–5 阶速推与 6–10 阶手控机制速查、6 步装备整理流水线、ES/GS 换算口径、`AccountProfile` 阶段基线，以及全账号一体化扩编、逐级技能强化、378+ 神器与知识罐、金币与成长素材总账规范。
2. **不可违背的安全红线**：萃取/出售前置明细授权、金丝雀校验、`e7ctl post-gate` 代码强门禁与不可篡改回执验签、天空石永久硬禁、次元探查 `MAX_AUTO_STAGE=5` 硬锁与零耗边界、MuMu/3D 游戏互斥、提速不降标核验与 Fail-Closed 熔断规则。
3. **向后兼容转发桩**：`scripts/` 下仅保留 126 行纯 Python 标准库薄转发桩 `scripts/e7_cli.py`（零第三方依赖），将旧调用（含 `dim-explore` 等全量命令）透传至 `e7ctl`；历史 57 个重型 `.py` 脚本、`golden_cases.json` 及已迁入 `e7-ops-engine/assets/` 的规则 JSON 与图标资产已彻底删除，`references/` 维护 11 份规则、命令路由、养成、日常、探查与操作 SOP 文档。

---

## 一、架构与仓间分工

```text
┌─────────────────────────────────────┐
│  weicoz-skills / weicoz-epic-seven  │
│  - SKILL.md / README.md (SOP 与红线) │
│  - references/*.md (规则与审核细则)  │
│  - scripts/e7_cli.py (纯标准库转发桩) │
└──────────────────┬──────────────────┘
                   │ 透传 argv / stdio / 退出码
                   ▼
┌─────────────────────────────────────────────────────────┐
│  e7-ops-engine (独立工程仓，CLI: e7ctl，41 个子命令)      │
│  - assets/ : gear_rules.json (v2.2)、模板与图标真源      │
│  - rules/  : 0 第三方依赖离线评估、多波次配装与 15 项审核 │
│  - driver/ : nemu_ipc 截屏、持久 ADB、pktmon 抓包、故障单 │
│  - vision/ : CPU OCR 与图标 ZNCC 匹配（按需选装 extras）  │
│  - flows/  : 装备、远征、降临、次元探查、托管、日清、自愈 │
└───────────┬─────────────────────────────┬───────────────┘
            ▼                             ▼
┌───────────────────────┐     ┌───────────────────────────┐
│ AutoEpicSeven (AES)   │     │ Fribbels Optimizer        │
│ - sync-aes 参数同步    │     │ - 原生 backend.jar 配装   │
│ - MCP: autoepicseven  │     │ - MCP: fribbels / 导数    │
└───────────────────────┘     └───────────────────────────┘
```

---

## 二、安装 `e7-ops-engine` 与 `e7_cli.py` 发现顺序

### 1. 安装方式

推荐通过 `uv` 安装 `e7ctl`（纯离线核心零第三方依赖；需要实机 OCR 与 `pktmon` 抓包时追加 `--extra all`）：

```powershell
# 方式 A（推荐）：以 editable tool 安装 e7ctl 到系统 PATH
uv tool install -e /path/to/e7-ops-engine            # 纯标准库核心（0 第三方依赖）
uv tool install -e "/path/to/e7-ops-engine[all]"     # 完整视觉 OCR 与 pktmon 抓包能力

# 方式 B：在 e7-ops-engine 仓库内同步独立 .venv 并设置目录变量
uv --directory /path/to/e7-ops-engine sync --extra all
$env:E7_OPS_ENGINE_DIR = "/path/to/e7-ops-engine"
```

### 2. `scripts/e7_cli.py` 自动发现顺序

调用 `python skills/weicoz-epic-seven/scripts/e7_cli.py <子命令>` 时，转发桩按固定优先级定位 `e7ctl`（命中即止）：

1. 环境变量 `E7_CTL_BIN`（显式指向 `e7ctl` 可执行文件或命令名；若配置了不存在路径则立即报错）
2. 系统 `PATH` 中的 `e7ctl`
3. `E7_OPS_ENGINE_DIR/.venv/Scripts/e7ctl.exe`（Linux/macOS 为 `.venv/bin/e7ctl`）
4. `uv run --project <E7_OPS_ENGINE_DIR> e7ctl`

四级均未命中时，向 `stderr` 打印安装与配置指引并返回退出码 `127`。

---

## 三、核心口径速查

### 1. 估 ES 与经典 GS 换算

- **经典副词条分（GS）**：`攻%/血%/防%/命中%/抗性% × 1.0`、`暴击率% × 1.6`、`暴击伤害% × 1.14`、`速度 × 2.0`；固定值折算为 `固定攻 ÷ 11`、`固定血 ÷ 56`、`固定防 ÷ 6`。
- **估算游戏内 ES**：`ES ≈ 经典 GS + 主属性强化加分`（规则详见 [`references/enhance-rules.md`](./references/enhance-rules.md)）：

| 装备真实等级 | +0 | +3 | +6 | +9 | +12 | +15 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Lv70** | +3.0 | +6.0 | +9.0 | +12.5 | +16.0 | +20.0 |
| **Lv78** | +3.5 | +7.0 | +10.5 | +14.0 | +18.0 | +22.5 |
| **Lv85** | +4.0 | +8.0 | +12.0 | +16.0 | +20.0 | +25.0 |
| **Lv88** | +4.5 | +8.5 | +13.0 | +17.5 | +21.5 | +26.5 |
| **Lv90** | +4.5 | +9.0 | +13.5 | +18.0 | +22.5 | +27.5 |

### 2. 各阶段游戏内自动整理基线（`sync-aes` 真源）

参数定义于 `e7-ops-engine` 的 `assets/gear_rules.json`（`account_stages.stages.*.auto_arrange`）：

| 账号阶段 | 处置模式 | 分数上限 | 紫装保速 | 红装保速 | 右三固值 | 不选异界传说 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`early`** | `Extract` | `24` | `>= 3` | `>= 3` | `false` | `true` |
| **`mid_late`** | `Extract` | `24` | `>= 3` | `>= 3` | `false` | `true` |
| **`endgame`** | `Extract` | `26` | `>= 4` | `>= 3` | `false` | `true` |

> I8 形式化验证提醒：使用游戏原生「快速选择」清 `+0` 前，必须先运行 `e7ctl lock --auto-i8` 保护四类边界件（紫 `+0` 绿灯胚、大后期紫武/头 3 速胚、稀缺套 1.0 ES 容差边缘件、未知新套装）。详情见 [`references/invariants-proof-report.md`](./references/invariants-proof-report.md)。

### 3. 端到端 6 步最优流水线

1. **清 `+0` 废胚**：先 `audit`/`eval` 列明细获授权，单件金丝雀通过后再放量；保留旧 `+15` 成品。
2. **强化高优胚**：用 `eval --single` 或 `batch-enhance` 按 v2.2 规则分段止损。
3. **按缺口敲铁与炼制**：用 `craft` 针对稀缺套装与部位短板补齐并连续强化。
4. **集中无损重铸**：按 `RAW code` 前缀自动路由 6 类精髓后，用 `reforge` 将 `recommend_reforge` 达标 `Lv85+15` 升至 Lv90。
5. **终版抓包与一体化配装/养成决策**：打开一次保管箱只读 `capture` 抓全量包（提醒核对英雄等待室）→ 一次性扩编新抽角色（一手查源 + 专武库交叉核验）→ Fribbels 配装 + 378+ 神器同步配置 + 逐级 `enhance[]` 技能规划 + 双项卸装费与成长素材总账 → `e7ctl regear-report --artifacts-plan --strict-exit`（15 项机审 + 一手神器机制折算）+ `e7ctl post-gate --plan-dir <plan_dir> --strict-exit`（统一收尾门禁与不可篡改回执）+ 独立只读子代理语义对抗复审 → 用户批复完整确认卡与 HTML 报告后再 `equip` 实机换装（换下二档 `+15` 梯次下放给 PvE 或仓管），落盘后必过 `e7ctl post-gate --manifest <m> --pre-raw <pre> --post-raw <post> --strict-exit` 六维回读核验并按 `retry_only_arg` 补穿漏槽。
6. **变换石后置微调**：仅对最终上场高收益成品在 `min_reserve` 底线内（默认留 2、速度留 3）执行 `mod` / `apply-mod`。

### 4. 全账号一体化、日常与探查 SOP 文档导航（`references/` 共 11 份）

| 文档 | 覆盖范围与关键硬口径 |
| :--- | :--- |
| [`references/e7ctl-commands-and-env.md`](./references/e7ctl-commands-and-env.md) | `e7ctl` 全量 41 子命令分类路由、`post-gate` / `regear-lint` / `verify-live-apply` / `regear-report --artifacts-plan` 精确参数、回执签发/验签与 Fail-Closed 退出码契约（`0/1/2/11..15`）、环境变量清单、PowerShell 速查与版本变更记录 |
| [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md) | 「次元探查（星之旅程·归途）」跨账号通用与高速通关 SOP：1–5 阶 `e7ctl dim-explore` 全自动边界（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、零账号英雄硬编码动态选满装 4 人、自动刷满舰桥 Lv.5 / 攻防技术研究 / 主题等级 Lv.50）；4 条换号标准命令（`status` / `farm` / `continue --assume-stage`）；雇佣契约流派、高速避战路线（`BOSS > 缺心营火 > 宝箱 > 营火 > 事件 > 商店 > 普通战 > 精英战`）与战利品/事件/营火铁律；6–10 阶人工手控机制速查表（一心死亡惩罚、克属 `-25`/非克属 `-8`/免疫剧毒、1 王倒数 1 换人、2 王点名换前排防拘留、3 王四阶段、狂气罗库鲁斯与 20 魂复活怪） |
| [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md) | Origin 8.8 已移除旧日常防过时清单（深渊净化/欧勒毕斯之心旧每日收菜［建筑重做为圣域月常遗物净化 `SanctuaryMonthly`］/指挥总部/迷宫罗盘）；每日 11 项闭环（`Burnout` 0 叶 0 石 + 按 `AccountProfile`/`gear_rules.json` + `e7ctl sync-aes` 分档自动萃取：`early/mid_late` 为 24 分/紫 `>=3` 速/红 `>=3` 速、`endgame` 为 26 分/紫 `>=4` 速/红 `>=3` 速、全档关右三固值/保异界传说、秘密商店 `OnlyFree=true`、竞技场 `IgnoreUngearedHeroPopup` 默认 `false` 与 0 天空石禁词拦截、日常商店/骑士团/免费圣约/宠物/圣域/声望 100 分/邮箱 `<=1d`/网页活动）；每周 6 项（含遗物净化周推进）；双周 2 项（欧多马顿塔 0 石/默认 0 叶 + 考验殿堂）与月常 4 项（团月店/圣域月常遗物净化/三远征 `once_per_room=True`/星座试炼）；国际服子区服重置时区（Global `18:00` / 亚韩日 `02:00` / 欧服 `11:00`）、MuMu 与大型 3D PC 游戏互斥及提速不降标铁律 |
| [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md) | 只读抓包 + 英雄等待室提醒；`e7calc`/`CeciliaBot`/STOVE 一手查源（禁搜索 AI 摘要）；缺高绑定专武暂缓/持亲妈专武加权；逐级 `enhance[]` 防浪费（禁辅助/奶/固伤点纯伤害尾档） |
| [`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md) | 378+ 神器 0 冲突/0 职业错配/0 拆现役锁定 PvE 关键神器（如 16 锁核心队，默认保护名单见 [`pve-safety.md`](./references/pve-safety.md)）；Tier S0（`raw_eq=None && plan_eq=None && level==0 && 同 code`，`>=+1` 人工复核）、Tier S1（**知识罐默认先不动，全部由用户亲自安排**，仅授权评估时先查官方标签并按仅联动/限定 5★ + 一步 `+30` + 留 `>=2` 罐提供「默认不动 / 保守档 / 进阶档」只读参考）、Tier B（禁常驻 5★ 与零技能成长型）；`ARTIFACT_5STAR_CUM_EXP` + `9.6` 金币/EXP |
| [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md) | 无免费 Buff 双项卸装费（装备 `50k/25k/10k` + 神器按星级去重 `50k/25k/5k`）；6 类 `RAW code` 重铸精髓自动路由（`ecw6/edw6` 古龙心脏、`ecb6/edb6` 黄昏精髓、`ecd6/edd6` 恶魔的证据、`ecg6/edg6` 漆黑碎片、`ecq6/edq6` 根源外壳、`eal85` 显现之石）；无属性企鹅 `5,500/16,500/49,500` 扣 `RAW exp`、5★ 同体抵 `4` 最上级花、6 觉符文 `45/22/18` 合并直耗与 10:1 合成 |
| [`references/regear-review-checklist.md`](./references/regear-review-checklist.md) | `e7ctl post-gate` 统一门禁入口、11 条 `POST-E7-*` 只读 Rule-ID 速查表、C 类人工前置确认卡与语义对抗审查 |
| [`references/enhance-rules.md`](./references/enhance-rules.md) | ES/GS 换算、`AccountProfile`、双轨强化止损、K1–K8、变换石双表、魔石与自动整理安全基线 |
| [`references/pve-safety.md`](./references/pve-safety.md) | 全简体中文规范、PvE 现役保护区、PvP/PvE 防拆装与旧 `+15` 零占格衣架原则 |
| [`references/adb-ops-templates.md`](./references/adb-ops-templates.md) | 1280×720 纯 ADB/`nemu_ipc` 导航标定与整理模式页面守卫 |
| [`references/invariants-proof-report.md`](./references/invariants-proof-report.md) | I1–I14 规则形式化证明与 I8 快速选择冲突归因报告 |

---

## 四、环境变量与常用命令

全部变量模板维护于仓库根目录 [`.env.example`](../../.env.example)（零硬编码）：

| 环境变量 | 用途 | 备注 |
| :--- | :--- | :--- |
| `E7_CTL_BIN` | 显式指定 `e7ctl` 可执行文件路径 | `e7_cli.py` 转发桩最高优先级 |
| `E7_OPS_ENGINE_DIR` | 本地 `e7-ops-engine` 工程目录 | 用于定位 `.venv` 内 `e7ctl` 或 `uv run --project` |
| `E7_GATE_RECEIPT_DIR` | 覆盖 `post-gate` / `--emit-receipt` 回执落盘目录 | 默认写入隔离运行态目录（不入 Git） |
| `E7_DISABLE_AUTO_FAULT_LOG` | 设为 `1` 关闭全局实机异常自动落单 | 与 `--no-fault-log` 等效 |
| `E7_GEAR_RULES_PATH` | 覆盖规则真源 `gear_rules.json` 路径 | 留空默认加载 `e7-ops-engine` 包内资产 |
| `E7_BLESSING_ICONS_DIR` | 覆盖星座祝福 11 张图标模板目录 | 留空默认加载 `e7-ops-engine` 包内资产 |
| `E7_AES_*` / `E7_FRIBBELS_*` | AutoEpicSeven 与 Fribbels 联动路径/端点 | 详见根 `.env.example` |
| `E7_ADB_*` / `E7_NEMU_*` / `E7_CAPTURE_BACKEND` | 模拟器 ADB、MuMu `nemu_ipc` 与截屏/触控策略 | 严禁写入私有 IP 或宿主机个人路径 |
| `E7_FAULT_DIR` / `E7_LOG_DIR` | 故障单目录（默认 `~/.weicoz-e7/faults`）与日志目录 | 所有故障单落盘自动脱敏 |
| `E7_CONNECTIVITY_PROBE_URL` / `E7_PROXY_URL` / `E7_HTTP_PROXY` | 断线连线检测探针与公告核验可选代理 | 默认公开官方页 `https://page.onstove.com/` |
| `LOCAL_AI_SUITE_*` | `recover --local-ai-diag` 可选本地只读视觉诊断 | 未配置时静默跳过 |

### 常用命令（`e7ctl` 与兼容转发桩）

```powershell
# 1) 验证转发桩与资产路径（返回 0）
python skills/weicoz-epic-seven/scripts/e7_cli.py paths --redact --json-out
python skills/weicoz-epic-seven/scripts/e7_cli.py driver-status --json-out

# 2) 直接调用 e7ctl 执行离线分析、配装审核与实机状态机（默认 --dry-run）
e7ctl analyze --json "<export.json>"
e7ctl eval --single "lv=85 rank=紫 enh=9 set=暴击套 gear=项链 main=暴击伤害% subs=速度:12:4,攻击%:7:1,生命%:6:1"
e7ctl regear-plan --policy "<policy.json>" --base "<base.json>" --raw "<raw.json>" --dry-run
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --artifacts-plan "<artifacts_plan.json>" --out-html "<review.html>" --strict-exit
e7ctl regear-lint --dir "<plan_dir>" --raw "<raw.json>" --base "<base.json>" --plan "<plan.json>" --emit-receipt --strict-exit
e7ctl verify-live-apply --manifest "<live_manifest.json>" --pre-raw "<pre_export.json>" --post-raw "<post_export.json>" --skip-phase3-s0 --emit-receipt --strict-exit
e7ctl post-gate --tier fast --plan-dir "<plan_dir>" --repo-dir "<repo_dir>" --strict-exit
e7ctl post-gate --verify-receipt "<gate_receipt.json>" --repo-dir "<repo_dir>" --json-out
e7ctl post-gate --list-rules --json-out
e7ctl expedition --bosses all --levels 1,2,3 --max-runs 30 --dry-run
e7ctl dim-explore --mode status --json-out
e7ctl dim-explore --mode farm --max-stage 5 --auto-upgrade --route-profile fast --max-runs 5 --max-steps 260 --dry-run --json-out
e7ctl recover --target expedition_map --wait-reconnect --dry-run --json-out
e7ctl faults list --status OPEN --json-out
```

全量 41 个子命令参数说明以 `e7ctl --help` 与 `e7ctl <subcommand> --help` 为准。

---

## 五、安全防呆铁律

1. **萃取/出售前必列明细并获明确授权**（含单件金丝雀测试装）。
2. **批量实机前必先单件垃圾装金丝雀验证**，校验坐标、词条与二次确认弹窗。
3. **所有实机写操作子命令默认 `--dry-run`**，`clean-bag`/`clean-vault` 强制 `1280x720` 与 `Pillow` Fail-Closed。
4. **换装与养成前必过 `e7ctl regear-report --artifacts-plan --strict-exit` + `e7ctl post-gate --plan-dir <plan_dir> --strict-exit`（含回执落盘）+ 独立只读子代理语义对抗复审 + 用户完整确认卡与 HTML 逐角色批复，实机落盘后必过 `e7ctl post-gate --manifest <m> --pre-raw <pre> --post-raw <post> --strict-exit` 六维回读核验**（详见 [`references/regear-review-checklist.md`](./references/regear-review-checklist.md)）。
5. **实机批量操作每完成 1 名角色或 1 批装备立即汇报进度**，禁止长静默。
6. **严守 PvP/PvE 防拆装与旧 `+15` 零占格衣架原则**（详见 [`references/pve-safety.md`](./references/pve-safety.md)）。
7. **严守一手查源、逐级技能防浪费、378+ 神器/知识罐四级红线（知识罐默认先不动，由用户亲自安排）与双项卸装费/重铸精髓自动路由/通用成长素材总账口径**（详见 [`references/hero-roster-skill-sop.md`](./references/hero-roster-skill-sop.md)、[`references/artifact-powder-sop.md`](./references/artifact-powder-sop.md) 与 [`references/cost-materials-ledger-sop.md`](./references/cost-materials-ledger-sop.md)）。
8. **天空石永久硬禁、生命之叶双确认与 3 重像素硬锁、远征单房只打 1 次四重硬锁**。
9. **重登自愈永久硬禁消费入口，客户端强更（`APP_UPDATE_REQUIRED`）0 点击 Fail-Closed**，故障单全程脱敏。
10. **严守 Origin 8.8 日常防过时、国际服子区服重置时区、MuMu 与大型 3D PC 游戏互斥及提速不降标铁律**：不照搬已移除旧日常，按所属子区服锚定定时调度（防 Global `18:00` 被误配为亚服 `02:00` 错日），`IgnoreUngearedHeroPopup` 默认 `false` 且内置 0 天空石禁词硬拦截，提速仅删无效长等与重复导航、绝不跳过关键节点核验（详见 [`references/daily-weekly-routine-sop.md`](./references/daily-weekly-routine-sop.md)）。
11. **严守次元探查 1–5 阶硬锁与 6–10 阶手控边界**：`dim-explore` 锁定 `MAX_AUTO_STAGE = 5`（`>5` 严格 Fail-Closed）、`0` 体力/`0` 门票/`0` 天空石与零账号英雄硬编码，默认 `--dry-run`，局内续打必传 `--assume-stage <1..5>`；刷满舰桥 Lv.5 / 攻防技术研究 / 主题等级 Lv.50 后转 6–10 阶人工逐回合手控（详见 [`references/DIM_EXPLORE_SOP.md`](./references/DIM_EXPLORE_SOP.md)）。

---

## 六、验证方式

```powershell
# 本仓库：薄转发桩实跑与 Skill 结构/隐私校验
python skills/weicoz-epic-seven/scripts/e7_cli.py driver-status --json-out
python skills/weicoz-epic-seven/scripts/e7_cli.py paths --redact --json-out
bash scripts/validate-skills.sh --no-links

# e7-ops-engine 仓库：全量单测、形式化不变量与静态检查
uv --directory /path/to/e7-ops-engine run pytest
uv --directory /path/to/e7-ops-engine run python tools/verify_invariants.py
uv --directory /path/to/e7-ops-engine run ruff check src tests tools
```

---

## 七、版本演进摘要

- **v2.3.3（41 子命令 `post-gate` 回执契约同步与文字清单精简）**：对齐 `e7-ops-engine` 41 个 `e7ctl` 子命令（新增 `e7ctl post-gate` B1 声明式收尾门禁与不可篡改 `gate_receipt.json` 签发/验签器，退出码 `0/1/2/11..15`；补充 `regear-lint` / `verify-live-apply` 的 `--emit-receipt` 与环境变量 `E7_GATE_RECEIPT_DIR`）；精简已被代码门禁接管的冗长文字核对步骤，仅保留 1 行 CLI 门禁入口 + 11 条 `POST-E7-*` 只读 Rule-ID 速查表 + C 类人工主观红线。
- **v2.3.2（40 子命令与 L1–L6/实机回读门禁契约同步）**：对齐 `e7-ops-engine` 40 个 `e7ctl` 子命令全量路由（新增 `regear-lint`、`verify-live-apply`、`smart-clean`、`artina-blacksmith`、`gvg-attack` 与 `regear-report --artifacts-plan`）；沉淀 `regear-lint`（L1–L6，路径缺失/空目录 Fail-Closed）与 `verify-live-apply`（六维抓包回读与 `retry_only_heroes` 补穿导出）参数及 `0/1/2` 退出码契约，并在 `artifact-powder-sop.md` 补充一手神器机制真源与自动化校验入口。
- **v2.3.1（入口瘦身与按需拆分）**：精简 `SKILL.md` 的 L1 `description` 与正文体积，将全量 `e7ctl` 路由、环境变量与 PowerShell 速查迁入 `references/e7ctl-commands-and-env.md`。
- **v2.3.0（次元探查跨账号通用与高速通关 SOP 沉淀）**：新增 `references/DIM_EXPLORE_SOP.md`，沉淀「次元探查（星之旅程·归途）」1–5 阶自动化边界（`MAX_AUTO_STAGE=5` 硬锁、0 体力/门票/天空石、零英雄硬编码与自动刷满舰桥/攻防研究/主题 Lv.50）、4 条换号标准命令、雇佣契约流派与高速避战选卡铁律及 6–10 阶手控机制速查表；确认 `scripts/e7_cli.py` 薄转发直达 `e7ctl dim-explore`，并同步更新 `SKILL.md`、`README.md` 与仓根 `README.md`。
- **v2.2.0（Origin 8.8 日常/周常/双周/月常与运行护栏 SOP 沉淀）**：新增 `references/daily-weekly-routine-sop.md`，结构化沉淀 Origin 8.8 已移除旧日常防过时清单（区分欧勒毕斯之心旧每日收菜移除与新版圣域月常遗物净化保留）、每日 11 项闭环、每周 6 项清单、双周 2 项（欧多马顿塔 + 考验殿堂）与月常 4 项（骑士团月店 + 圣域月常遗物净化 + 月度三远征 + 星座试炼）、国际服子区服重置时间规范、MuMu 与大型 3D PC 游戏互斥护栏及「关键节点状态核验 + 提速不降标」准则；同步更新 `SKILL.md`（9 份参考文档导航 + 红线 #20）、`README.md` 与仓根 `README.md`。
- **v2.1.0（全账号一体化养成/神器/总账与交付防回归 SOP 沉淀）**：沉淀 v4.0/v4.1 实盘验证通过的 6 大操作流程与红线，新增 `references/hero-roster-skill-sop.md`、`references/artifact-powder-sop.md`、`references/cost-materials-ledger-sop.md`，扩展 `references/regear-review-checklist.md` 加入 6 项交付防回归红队自检清单，修复 `references/enhance-rules.md` 遗留旧相对链接，并在 `SKILL.md` 与 `README.md` 建立 8 份参考文档导航索引。
- **v2.0.0（Phase 4–5 解耦与清零封板）**：57 个历史重型 `.py` 脚本、`golden_cases.json`、`gear_rules.json` v2.2、`regear-policy-template.json` 与视觉图标资产（`stat_icons/`、`blessing_icons/`）全部迁至独立工程仓 `e7-ops-engine`（`e7ctl`）并从本仓清零；`scripts/` 仅保留 126 行纯标准库薄转发桩 `scripts/e7_cli.py`，`references/` 仅保留 5 份规则与操作文档，同步瘦身文档与环境变量模板。
- **v1.13.0–v1.17.1**：完成远征像素极速轮转引擎、15 态分级重登自愈状态机（含 3 分钟有界连线守候、强更熔断与可选 `weicoz-local-ai-suite` 只读视觉诊断）及统一故障单稳定指纹去重系统。
- **v1.7.0–v1.12.1**：抽取公共高速驱动底座（`nemu_ipc` 共享内存截屏 + 持久 `adb shell` + CPU OCR），闭环上锁、整理出售/萃取、敲铁炼金、实机打石、日清巡检、商店采购、星座祝福 6×5 塞槽、降临本、原生托管、只读实屏巡检与 STOVE 攻略核验。
- **v1.0.0–v1.6.1**：建立 `gear_rules.json` v2.2 单一规则真源、47 黄金用例、I1–I14 形式化验证、多波次配装编排、15 项机械硬门禁 HTML 审核与全自动零金币换装引擎。
