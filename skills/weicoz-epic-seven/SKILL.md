---
name: weicoz-epic-seven
version: 1.0.4
description: >-
  《第七史诗》（Epic Seven）国际服一站式运维、配装分析、强化止损与安全清包总入口：
  支持 Windows 内置 pktmon 兼容虚拟网卡代理抓包导出最新全量英雄与装备 JSON（零 Npcap）、
  全简体中文账号体检与一速上限推算、+0/+3/+6/+9/+12 双轨强化止损与 K1–K8 跨界角色保底评估、
  基于 ADB + 像素熔断的背包/仓库安全清仓，以及“权威攻略站交叉核实 + 当前账号实况个体化分析”决策闭环。
  用于处理《第七史诗》配装采数、账号诊断、装备强化决策、清背包/清仓库、资源/副本攻略与挂机工具协作。
---

# 《第七史诗》统一操作与配装决策 SOP

一句话：所有《第七史诗》非挂机类操作（抓包采数、全中文账号体检、强化止损评估、安全清包/清仓库、攻略路由）统一走本 Skill；长时间无人值守刷本与剧情连推转交挂机工具（如 AutoEpicSeven），保持零耦合。

## 0. 能力矩阵与职责路由

| 需求类型 | 执行入口 | 说明 |
| :--- | :--- | :--- |
| 实时抓包导最新英雄/装备 JSON | `scripts/e7_cli.py capture` | Windows 内置 `pktmon` 直连 TUN/物理网卡抓 TCP `3333/5222` 经 Fribbels 接口解码，兼容代理且无需装 Npcap |
| 全中文账号体检、一速上限、闲置极品与重铸清单 | `scripts/e7_cli.py analyze` | 自动加载 Fribbels 简体中文译名表，输出全中文英雄/套装诊断，严格划出 PvE 保护名单 |
| `+0/+3/+6/+9/+12` 强化止损与 K1–K8 跨界保底 | `scripts/e7_cli.py eval` | 批量扫描未满级装备（自动计算 `AccountProfile` 动态校准与稀缺套分级保护），或 `--single [--stage early\|mid_late\|endgame]` 1 秒评估单件胚子；规则详见 `references/enhance-rules.md` |
| 背包旧 `+15` 与好胚结构审计 | `scripts/e7_cli.py audit` | 按 Lv90 重铸后预期 ES/速度审计 `+15`、兼容 `locked`/`l` 锁字段硬保护、输出 UI 碰撞风险提醒、未知新套装兜底与 `herodata.json` 时效提醒 |
| 背包 / 装备保管箱（仓库）安全清仓 | `scripts/e7_cli.py clean-bag` / `clean-vault` | 纯 ADB 调用游戏原生「快速选择」，内置 `1280x720` 分辨率核验、蓝光页签熔断与 Pillow fail-closed 复选框回读校验，默认 `--dry-run`；导航/编队/撤退坐标模板见 `references/adb-ops-templates.md` |
| 版本更新、卡池、活动、玩法机制与资源规划攻略 | `weicoz-game-guide` + 账号实况交叉分析 | 先经官方主源 + 1–2 个活跃权威攻略站核实机制与日期，再结合玩家实时导出/实屏数据输出个体化决策，结论必须列明证据出处 |
| 长时间无人值守刷本 / 剧情推进 / 秘密商店连刷 | 转交本机挂机工具（如 AutoEpicSeven） | 涉及长时间状态机循环与定时调度的任务不塞进本 Skill |

## 1. 环境变量约定（全部外置，零硬编码）

所有本机路径与设备参数通过环境变量或 CLI 参数注入（模板见仓库 `.env.example`）：

- `E7_ADB_PATH`：模拟器 `adb.exe` 路径（未设时尝试 PATH 中的 `adb`）
- `E7_ADB_SERIAL`：ADB 设备序列号（如 `127.0.0.1:<adb-port>`）
- `E7_PACKAGE_NAME`：游戏包名（国际服默认 `com.stove.epic7.google`）
- `E7_PKTMON_COMP_ID`：Windows `pktmon comp list` 中游戏流量经过的网卡组件 ID（如 TUN 虚拟网卡 ID，留空时可先运行 `capture --list-nics` 查询）
- `E7_FRIBBELS_DIR`：Fribbels 安装目录（用于自动读取 `data/py`、`data/cache/herodata.json` 与 `data/locales/zh/translation.json`）
- `E7_EXPORT_JSON`：最新实时导出 JSON 的默认读写路径
- `E7_LOG_DIR`：清包预演截图与日志目录（默认当前目录下 `e7_logs/`）
- `E7_FRIBBELS_API_URL`：可选，Fribbels 解包接口地址（默认官方公开端点）

## 2. 常用命令速查

```powershell
$CLI = "<skill-dir>\scripts\e7_cli.py"

# 1) 查本机网卡组件 ID 并实时抓包导出最新全量 JSON（兼容虚拟网卡代理，需管理员终端）
python "$CLI" capture --list-nics
python "$CLI" capture --comp-id <ID> --out "<path-to-export.json>"

# 2) 全中文账号体检（英雄池、光暗5★、一速上限、背包闲置极品、优先重铸清单）
python "$CLI" analyze --json "<path-to-export.json>"

# 3) +0/+3/+6/+9/+12 强化止损与 K1–K8 跨界保底评估（批量自动动态校准 / 单件支持 --stage early|mid_late|endgame）
python "$CLI" eval --json "<path-to-export.json>"
python "$CLI" eval --single "lv=85 rank=红 enh=9 set=毁灭套 gear=衣服 main=固定防 subs=生命%:22,防御%:12,暴击伤害%:14,效果抗性%:8" --stage mid_late

# 4) 背包旧 +15（Lv90 重铸预估 + 锁字段保护 + UI 碰撞提醒）与好胚结构审计
python "$CLI" audit --json "<path-to-export.json>"

# 5) 背包 / 装备保管箱安全清仓（默认 --dry-run 仅预选截屏，采用红队 v2.1 安全值：max-score=24、heroic-spd=3、epic-spd=3、不勾选右三固值、保护异界传说；核对无误后加 --execute）
python "$CLI" clean-bag --dry-run
python "$CLI" clean-bag --execute --action extract
python "$CLI" clean-vault --dry-run
python "$CLI" clean-vault --execute --action extract
```

> 提示：`clean-bag` / `clean-vault` 执行模式强制依赖 `Pillow`（用于左侧蓝光页签熔断与复选框像素回读），缺失时 fail-closed 报错中止（仅显式 `--dry-run` 可带警告预演），建议使用装有 `Pillow` 的 Python 环境运行。

## 3. 核心红线（执行必守）

1. **绝不用旧导出档冒充当前现状**：动手分析前先核对 JSON 文件修改时间；若明显过期，先用 `capture` 实时抓最新数据。
2. **全简体中文输出**：向用户汇报英雄名、套装名、部位名与属性名时，一律使用游戏内官方简体中文名（可附常用简称），不得只丢英文名。
3. **PvP / PvE 双栖兼得与防拆装铁律（高拆装成本保护）**：
   - 拆装与配队必须同时兼顾 PvP 主力与 PvE 刷本需求，详见 `references/pve-safety.md`；
   - **能零换装直接用现成双栖/PvP 角色通关时，严禁拆装备**；
   - **严禁拆走现役 PvP 主力装备转给 PvE 工具人**（后期频繁拆装金币成本极高，拆下往往难以还回）；
   - **纯 PvE 专用角色优先穿背包“二档 PvE 实用闲置装”**（如 Lv56–85 活动送装、高命中/高血防但非 PvP 稀缺的高分装），**不与 PvP 主力抢夺 Lv88/90 顶级高速/高分闲置极品**，做到一次穿定、长期免拆。
4. **最低成本养卡与改动前先确认**：
   - 当副本所需角色等级或技能不足时，优先复用现成 6★ 满装角色免费试打；确需拉新卡时只选高性价比泛用卡，并按**最低可用技能等级**（仅点核心减 CD/触发率关键档，其余留 0 级，实测能过即止）控人参；
   - 任何涉及英雄升级、点技能、拆穿装备的调整，**动手前必须先把完整方案与逐件变动清单交用户确认**。
5. **MuMu 必须使用纯 ADB + OCR 逐步核验**：
   - MuMu 模拟器内所有点击、滑动与读屏一律走纯 ADB，严禁跨页盲连点；复用并沉淀经过实测的页面坐标与操作脚本至 `references/adb-ops-templates.md`。
6. **清理不可逆操作二次防呆**：
   - `clean-bag` / `clean-vault` 默认 `--dry-run`，不删除任何装备；两者均强制核验 `1280x720` 分辨率并套用红队 v2.1 安全值（`--max-score 24` 原生刻度、`--heroic-spd 3`、`--epic-spd 3`、默认不勾选右三件固定主属，仅显式传 `--flat-right` 才勾选，默认保护异界传说装）；缺失 `Pillow` 时执行模式 fail-closed 直接中止；
   - `--execute` 未传 `--confirm-xy` 时强制停在游戏二次确认弹窗等待核对；
   - 严禁未经确认在「自动选择」里勾选 `Lv.85` / `Lv.86+` 或取消保护异界传说装；
   - 处理旧等级 `+13~15` 装前，必须先按速度降序锁定高速度旧装与高分旧装。
7. **拒绝多图上下文膨胀**：批量巡检多张游戏截图时，优先用本地 OCR 或轻量只读子代理提取纯文本，严禁往主会话堆叠大量高清 PNG。
8. **攻略必须带权威证据核实 + 账号实况个体化分析（硬性交付规范）**：
   - **禁止凭旧记忆给机制/版本结论**：任何副本、门票（如光谱核心）、套装、活动、卡池、角色构筑或体力/资源规划建议，动手答复前必须核对本地攻略库或实时检索 **1 个官方主源**（STOVE 国际服/繁中公告、`epic7.gg` 官方战绩库）+ **1–2 个活跃权威攻略站/社区交叉源**（如 `epic7db.com`、`Fribbels Hero Library`、`epic7rtastats.com`、巴哈姆特、`r/EpicSeven`、GameKee（引用国际服时须核对区服进度））；严禁采信已停更站（如 `epic7x.com`）与旧版内容农场。
   - **必须展示证据与区分事实/建议**：每条核心攻略结论必须标注**来源站点/公告出处、核实日期**（及实屏/导数证据），明确区分“通用攻略站事实”与“面向当前账号的个体化判断”。
   - **必须结合玩家当前实况分析**：不得只搬运通用攻略；必须结合最新实时导出 JSON 与游戏内实屏数据（英雄池、套装数量与高速缺口、打铁/重铸/强化石余量、当前 Buff、PvE 保护名单）给出定制优先级。
   - **发现旧笔记过时必须主动纠偏**：若新核验结果与本地攻略库旧记录冲突，答复时明确点名更正，并同步更新本地攻略文档与 `CHANGELOG.md`。
