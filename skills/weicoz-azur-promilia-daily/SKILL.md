---
name: weicoz-azur-promilia-daily
version: 2.0.0
description: >-
  《蓝色星原：旅谣》（AzurPromilia）ok-ap MCP 日常与有界家园任务 SOP、安全红线与 ap-ops-engine（apctl daily）统一入口。
  全部自动化脚本、星赐选关/脱敏规则（daily_rules.py）与 ok-ap MCP 驱动已迁至独立工程仓 ap-ops-engine，由 apctl daily 统一提供 9 个子命令（launch、status、scan-xingci、configure、run、audit-weekly、locate、watch、stop）；
  本 Skill 保留作业 SOP、不可违背红线、委托关卡参考（references/commissions.md）与纯标准库薄转发桩 scripts/okap_daily.py（零第三方依赖，原样透传参数与退出码 0/1/2/3）。
  用于“跑 ok-ap 日常”“同时自动完成家园任务”“看角色星赐缺什么就打什么”等场景；
  家园劳作与奇波牧场重配委派 weicoz-azur-promilia-homestead。
---

# 《蓝色星原：旅谣》ok-ap 日常与有界家园任务 SOP（v2.0.0）

全部自动化脚本、规则（`daily_rules.py`）与 `ok-ap` MCP 驱动已迁至独立工程仓 **`ap-ops-engine`**（统一 CLI：`apctl daily`）。本 Skill 仅保留纯标准库薄转发桩 `scripts/okap_daily.py`（零第三方依赖）、关卡与坐标参考 [`references/commissions.md`](./references/commissions.md) 及精炼操作 SOP 与安全红线；历史重型脚本已彻底迁出清理。完整人类手册见 [`README.md`](./README.md)。

## 0. 职责边界与调用路由

- **本 Skill 负责**：经 `apctl daily`（或兼容薄桩 `scripts/okap_daily.py`）拉起游戏与 `ok-ap`、纯 OCR 盘点「星赐」缺口并映射副本、备份与修改 `CommissionDailyTask.json`、执行日常与有界家园任务、脱敏只读周常审计、监控与一键急停。
- **家园重配委派**：触发 **家园等级提升** 或奇波变动需要重排工位/牧场时，委派 `weicoz-azur-promilia-homestead`。
- **版本/玩法攻略委派**：角色培养、配队或活动机制查询委派 `weicoz-game-guide`。

## 1. 发现顺序与环境变量（零硬编码）

`scripts/okap_daily.py` 按以下优先级定位 `apctl` 并透传全部参数至 `apctl daily ...`（命中即止，全部缺失时输出安装指引并返回退出码 `127`）：

1. 环境变量 `AP_OPS_ENGINE_BIN`（显式指定 `apctl` 可执行路径或命令名）
2. 系统 `PATH` 中的 `apctl`（推荐：`uv tool install -e /path/to/ap-ops-engine`）
3. `AP_OPS_ENGINE_DIR/.venv/Scripts/apctl.exe`（POSIX 为 `.venv/bin/apctl`）
4. `uv run --directory <AP_OPS_ENGINE_DIR> apctl`

全部环境变量模板维护于仓库根 [`.env.example`](../../.env.example)：
- **引擎发现**：`AP_OPS_ENGINE_BIN`、`AP_OPS_ENGINE_DIR`、`AP_FAULT_DIR`、`AP_DISABLE_AUTO_FAULT_LOG`
- **`ok-ap` 与游戏**：`OK_AP_DIR`（兼容 PyAppify 安装包与源码/Fork 双布局）、`AZUR_PROMILIA_EXE`（留空读 `devices.json`）、`OK_AP_BACKUP_DIR`（默认 `./backup`）、`OK_AP_MCP_CONN_DIR`（默认自动解析 `logs/mcp/connections`）
- **互斥与视觉兜底**：`AP_EMULATOR_PROCESSES` / `OK_AP_EMULATOR_PROCESSES`（逗号/空白分隔追加模拟器进程名）、`LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT` / `LOCAL_AI_SUITE_CLI`（仅 `locate` / `--local-ai-diag` 生效，未配置或 `503` 优雅降级并脱敏）

## 2. 标准命令流与退出码契约

默认直接调用 `apctl daily <子命令>`；兼容旧入口 `python skills/weicoz-azur-promilia-daily/scripts/okap_daily.py <子命令>` 原样透传全部参数、stdio 与退出码（`0` 成功、`1` 业务/部分失败、`2` 未配置或 MCP 未就绪、`3` 模拟器阻断或网关 503 降级、`127` 未找到 `apctl`）。

```powershell
# 兼容写法：$CLI = "skills\weicoz-azur-promilia-daily\scripts\okap_daily.py"; python "$CLI" <子命令>

# 1) 真实互动桌面拉起 ok-ap 与游戏（--wait-mcp 默认 180s；过滤死 PID 陈旧 JSON 并实探探活）
apctl daily launch
# 确需与模拟器共存时须显式覆写：apctl daily launch --allow-emulator-coexist

# 2) 纯 OCR 巡检主力前 4 槽位「星赐」缺口（15s 到达守卫 + 页签核验，默认排除基础训练）
apctl daily scan-xingci --slots 4 --exclude-basic-training

# 3) 备份并写入目标委托与自动战斗策略（未绑定角色头像时务必开启 --in-game-auto true）
apctl daily configure --stage "焚灼之域" --in-game-auto true

# 4) 执行标准日常 / 完整日常 + 有界家园任务 + 脱敏周常审计
apctl daily run --homestead --commission --claim --watch
apctl daily run --all-homestead --commission --claim --audit-weekly --watch
# 可选细粒度控制：--orders --max-orders 10 [--include-normal-orders] / --mill / --seed-shop

# 5) 独立只读周常审计 / 查状态 / 可选视觉定位 / 一键急停
apctl daily audit-weekly
apctl daily status
apctl daily locate --target "底部星赐页签" --screenshot "<local-image.png>"
apctl daily stop --run-id <run_id>
```

> 仅支持 Windows；`launch` 经高权限交互计划任务突破隔离桌面（`exebox-*`），启动后立即注销临时任务。
> `run` 内固定执行顺序：`ensure_foreground + ensure_main(150s)` → `--homestead` → `--mill` → `--orders` → `--seed-shop` → `--commission` → `--claim` → `--audit-weekly`。

## 3. 选关决策与有界家园任务规则

1. **星赐优先 + 排除基础训练**：
   - 按 `c` 后最长 `15s` OCR 轮询命中 `星赐`/`DETAILS`/`临阶度`；优先 OCR 坐标点「星赐」页签（回退 `(0.165, 0.955)`）并核验进入后扫 4 槽位；超时 Fail-Closed（`CHAR_PAGE_LOAD_TIMEOUT` / `XINGCI_TAB_NOT_READY`），绝不误报全 0。
   - 仅对 `未赐予` 查「前往获取」匹配 `daily_boss`（30 体力）或 `daily_equipment`（40 体力）；`daily_material` 默认排除（需基础材料须显式传 `--allow-basic-training`）；全满时汇报现状请用户定夺。
2. **有界家园任务（默认关闭，按需开启）**：
   - `--mill`：旧版 `HomeMillTask` 单轮运行并内存覆写 `"循环执行": False`；`ok-ap` v0.11.3+ 由新版家园终端 `src.home` 替代后返回 `skipped: replaced_by_upstream_home_terminal` 安全跳过（零点击、不改排产、不判失败）。
   - `--orders`：优先适配 v0.11.3+ `src.home.orders.board.OrderBoard`（旧版回退 `HomeOrderTask._board()`），仅提交库存已满的现成订单（默认排除 `tier == 1` / `normal`，`--max-orders` 默认 `10`）；**严禁**调用 `HomeOrderTask.run()`、`TerminalRunner`、`_produce()` 或 `_wait_existing()`（杜绝 24h 等待死卡）。
   - `--seed-shop`：启用种子数为 `0` 时零点击零消费直接返回 `skipped_no_seeds_configured`。
   - `--audit-weekly` / `audit-weekly`：只读 OCR 巡检 `page_active` 与 `page_commission`（「往厄残影」），全量脱敏后返回 `weekly_audit` 并回 `page_main`。

## 4. 核心避坑红线（不可违背）

1. **禁止在隔离桌面直接 `Start-Process`**：统一经 `apctl daily launch` 落到 `WinSta0\Default`，避免 WGC 抓屏异常。
2. **陈旧 MCP JSON 过滤与实探探活**：`launch` 默认 `--wait-mcp 180s`（覆盖 16GB CPU 冷启 OpenVINO），过滤死 PID 残留文件并实际完成 MCP `initialize` 探活才判 `mcp_ready=true`。
3. **前台置前守卫防 `InputFocusError`**：所有实机片段在点击/按键/导航前均先调用 `ensure_foreground(hwnd, activate=True)`（旧版回退 `interaction.activate()`）。
4. **冷启动 `page_login` 与 WGC→BitBlt 回退容错**：先调 `ensure_main(time_out=150)`；超时后二次核验 `page_main` 并允许最多 1 次有界重试。
5. **`F4 → page_commission` 5s 淡入宽限**：首次 `PageNotFoundError` 时轮询等待最多 `5.0s` 确认到页后立即重试续跑。
6. **安卓模拟器严格互斥 + 版权弹窗 1 次自愈**：默认 Fail-Closed 拒启防卡死（退出码 `3`，`EMULATOR_COEXIST_BLOCKED`）；升级版权弹窗阻塞 MCP 时仅安全重启 `ok-ap` 1 次，绝不强杀游戏。
7. **单会话复用 + 零凭据/UID 泄露**：复用单个 `McpClient` 防 `HTTP 500`；严禁回显 MCP Bearer Token、非回环 IP 与真实游戏 UID。
8. **自动战斗与大月卡 30s 有界自愈**：未绑定角色头像时配置 `"使用游戏内自动战斗": true` 防 `CombatTeamError`；大月卡超时最多独立补领 1 次（绝不重跑家园/委托），仍失败返回 `partial_failure` 与 `BIG_MONTH_CARD_TIMEOUT`。
9. **只读防误拉与一键急停**：游戏未运行时 `status` 零 `run_code` 只读返回；用户喊停立刻 `stop` 并核验归零；`--local-ai-diag` 默认关闭、绝不自动点消费按钮且 `503` 优雅降级。

## 5. 变更记录

- **v2.0.0（引擎解耦与薄转发桩瘦身）**：全部日常编排脚本、星赐/脱敏规则与 `ok-ap` MCP 驱动迁至独立工程仓 `ap-ops-engine`（统一 CLI `apctl daily`）；本仓 `scripts/okap_daily.py` 替换为纯 Python 标准库薄转发桩（按 `AP_OPS_ENGINE_BIN -> PATH apctl -> AP_OPS_ENGINE_DIR/.venv -> uv run --directory` 发现并原样透传参数与退出码 `0/1/2/3`），`scripts/test_okap_daily.py` 精简为薄桩离线单测，同步升级 `SKILL.md`、`README.md`、`.env.example` 与仓根 `README.md`（历史 v1.x 演进见 [`README.md`](./README.md)）。
