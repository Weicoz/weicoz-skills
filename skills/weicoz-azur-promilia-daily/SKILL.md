---
name: weicoz-azur-promilia-daily
version: 1.3.0
description: >-
  通过 ok-ap（ok-script）本地 MCP 编排《蓝色星原：旅谣》（AzurPromilia）日常与有界家园任务：
  支持模拟器严格互斥防卡死守卫（默认 Fail-Closed 拒启）、隔离桌面提权互动启动、死 PID 陈旧 MCP 连接过滤与实探探活（--wait-mcp 默认 180s）及版权模态框 1 次安全重启自愈、
  前台置前守卫（ensure_foreground 防 InputFocusError）、冷启动 ensure_main(150s) 自动登录与 WGC→BitBlt 回退容错、
  F4→委托页 5s PageNotFoundError 淡入宽限续跑、带 15s 弱加载 OCR 到达守卫的纯 OCR 巡检主力「星赐」缺口并映射首领/武备关卡（默认排除基础训练）、
  有界家园任务（--mill 单轮磨坊、--orders 仅交现成中高级订单严禁 24h 等待、--seed-shop 零勾选零点击跳过、--all-homestead 预设）与脱敏只读周常审计（--audit-weekly / audit-weekly）、
  可选只读接入 weicoz-local-ai-suite 定位与诊断（默认关闭、503 优雅降级）、以及大月卡 30s 超时 1 次有界自愈和一键急停。
  用于“跑 ok-ap 日常”“同时自动完成家园任务”“看角色星赐缺什么就打什么”等场景；
  家园劳作与奇波牧场重配委派 weicoz-azur-promilia-homestead。
---

# 《蓝色星原：旅谣》ok-ap 日常与有界家园任务 SOP（v1.3.0）

一句话：通过 `ok-ap` 内置 Streamable HTTP MCP 编排全链路日常（前台置前 + `ensure_main` → 家园每日 → 单轮磨坊 → 现成中高级订单 → 已配置种子购买 → 按「星赐」缺口选定委托 → 每日收菜 → 脱敏周常审计），全程纯 OCR 判读。完整手册见 [`README.md`](./README.md)，关卡与坐标参考见 [`references/commissions.md`](./references/commissions.md)。

## 0. 职责边界

- **本 Skill 负责**：拉起游戏与 `ok-ap`、纯 OCR 盘点「星赐」缺口并映射副本、备份与修改 `CommissionDailyTask.json`、执行日常与有界家园任务、只读周常审计、监控与一键急停。
- **家园重配委派**：触发 **家园等级提升** 或奇波变动需要重排工位/牧场时，委派 `weicoz-azur-promilia-homestead`。
- **版本/玩法攻略委派**：角色培养、配队或活动机制查询委派 `weicoz-game-guide`。

## 1. 环境变量约定（全部外置，零硬编码）

所有路径通过环境变量或 CLI 参数传入（模板见仓库根目录 `.env.example`）：

- `OK_AP_DIR`：`ok-ap` 根目录，兼容 PyAppify 安装包（`ok-ap.cmd` + `data/apps/ok-ap/working/`）与源码/Fork 目录（`main.py` + `.venv/Scripts/pythonw.exe` + 根目录 `configs/`、`logs/`）
- `AZUR_PROMILIA_EXE`：`AzurPromilia.exe` 绝对路径（可选，未设时读 `configs/devices.json` 的 `pc_full_path`）
- `OK_AP_BACKUP_DIR`：修改配置前备份目录（默认 `./backup`）
- `OK_AP_MCP_CONN_DIR`：可选，覆盖 MCP 连接目录（默认按布局自动解析 `logs/mcp/connections`）
- `OK_AP_EMULATOR_PROCESSES`：可选，逗号/空白分隔追加的安卓模拟器互斥进程名
- `LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT`：可选，复用 `weicoz-local-ai-suite`（仅 `locate` 或 `--local-ai-diag` 生效；未配置或 `2`/`3`/`503` 一律优雅降级并脱敏）

## 2. 标准命令流

```powershell
$CLI = "<skill-dir>\scripts\okap_daily.py"

# 1) 真实互动桌面拉起 ok-ap 与游戏（--wait-mcp 默认 180s；跳过死 PID 陈旧 JSON 并实探探活；可选 --prune-stale-mcp）
python "$CLI" launch
# 确需与模拟器共存时须显式覆写：python "$CLI" launch --allow-emulator-coexist

# 2) 纯 OCR 巡检主力前 4 槽位「星赐」缺口（15s 到达守卫 + 页签核验，默认排除基础训练）
python "$CLI" scan-xingci --slots 4 --exclude-basic-training

# 3) 备份并写入目标委托与自动战斗策略（未绑定角色头像时务必开启 --in-game-auto true）
python "$CLI" configure --stage "焚灼之域" --in-game-auto true

# 4) 执行标准日常（向后兼容：仅跑家园每日 + 委托 + 收菜）
python "$CLI" run --homestead --commission --claim --watch

# 4b) 执行完整日常 + 有界家园任务 + 脱敏周常审计（--all-homestead 等价于 --homestead --mill --orders --seed-shop）
python "$CLI" run --all-homestead --commission --claim --audit-weekly --watch
# 可选细粒度控制：--orders --max-orders 10 [--include-normal-orders] / --mill / --seed-shop

# 5) 独立只读周常审计 / 查状态 / 可选视觉定位 / 一键急停
python "$CLI" audit-weekly
python "$CLI" status
python "$CLI" locate --target "底部星赐页签" --screenshot "<local-image.png>"
python "$CLI" stop --run-id <run_id>
```

> 仅支持 Windows；`launch` 经高权限交互计划任务突破隔离桌面（`exebox-*`），启动后立即注销临时任务。
> `run` 内固定执行顺序：`ensure_foreground + ensure_main(150s)` → `--homestead` → `--mill` → `--orders` → `--seed-shop` → `--commission` → `--claim` → `--audit-weekly`。

## 3. 选关决策与有界家园任务规则

1. **星赐优先 + 排除基础训练**：
   - 打开角色页（`c`）后最长 `15s` OCR 轮询命中 `星赐`/`DETAILS`/`临阶度`；优先 OCR 坐标点「星赐」页签（回退 `(0.165, 0.955)`）并核验进入后扫 4 槽位；超时 Fail-Closed（`CHAR_PAGE_LOAD_TIMEOUT` / `XINGCI_TAB_NOT_READY`），绝不误报全 0。
   - 仅对 `未赐予` 查「前往获取」匹配 `daily_boss`（30 体力）或 `daily_equipment`（40 体力）；`daily_material` 默认排除（需基础材料须显式传 `--allow-basic-training`）；全满时汇报现状请用户定夺。
2. **有界家园任务（默认关闭，按需开启）**：
   - `--mill`：兼容双版——旧版 `HomeMillTask` 存在时单轮运行并内存覆写 `"循环执行": False`（若同次已跑 `--homestead`，同步覆写 `"先执行家园每日收菜": False` 防重复进家园），结束后恢复配置并回 `page_main`；`ok-ap` v0.11.3+ 移除独立磨坊并由新版家园终端 `src.home` 接管后，以 `skipped: replaced_by_upstream_home_terminal` 安全跳过（不触发失败退出码、不改动终端排产）。
   - `--orders`：优先适配 v0.11.3+ `src.home.orders.board.OrderBoard`（逐行扫描并仅提交库存已满的现成订单，默认排除 `tier == 1` / `normal`，支持 `--include-normal-orders`、`--max-orders` 默认 `10`、`HomeReadError` 重扫），旧版自动回退 `HomeOrderTask._board()` + `_scan_board()` + `_submit()`；**严禁**调用 `HomeOrderTask.run()`、`TerminalRunner`、`_produce()` 或 `_wait_existing()`（杜绝触发新生产或 24h 等待死卡），完成后回 `page_main`。
   - `--seed-shop`：先查 `SeedShopTask._requested()`；启用种子数为 `0` 时零点击零消费直接返回 `skipped_no_seeds_configured`。
   - `--audit-weekly` / `audit-weekly`：只读 OCR 巡检 `page_active`（日常/周常活跃与周常任务列表）及 `page_commission`（「往厄残影」剩余次数），对 UID/邮箱/手机/Token/非回环 IP 全量脱敏后返回 `weekly_audit` 并回 `page_main`。

## 4. 核心避坑红线（实战血泪总结）

1. **禁止在隔离桌面直接 `Start-Process`**：统一经 `okap_daily.py launch` 落到 `WinSta0\Default`，避免 WGC 抓屏异常。
2. **陈旧 MCP JSON 过滤与实探探活（v1.3.0）**：`launch` 默认 `--wait-mcp 180s`（覆盖 16GB CPU 冷启 OpenVINO ~141s），解析 `<pid>-<port>.json` 时校验 PID 存活并发送 MCP `initialize` 探活，绝不因死进程残留文件误报 `mcp_ready=true`；`McpClient` 同样优先选存活 PID 最新连接。
3. **前台置前守卫防 `InputFocusError`（v1.3.0）**：`run`、`scan-xingci`、家园任务与大月卡自愈片段在点击/按键/导航前均先调用 `src.interaction.mouse.ensure_foreground(hwnd, activate=True)`（`ImportError` 优雅回退 `interaction.activate()`）。
4. **冷启动 `page_login` 与 WGC→BitBlt 回退容错（v1.3.0）**：`run` 与家园任务在 `clear_popups_to_known` 之前先调 `d.ensure_main(time_out=150)`；若因冷进大世界 + WGC 回退超时但窗口已在游戏内，自动二次核验 `ui_page_appear(page_main)` 并允许最多 1 次有界重试。
5. **`F4 → page_commission` 5s 淡入宽限（v1.3.0）**：`CommissionDailyTask.run()` 首次抛出 `PageNotFoundError("Unknown page.")` 时先轮询等待最多 `5.0s`（每 `0.5s` 检查 `page_commission` / `page_main`），确认到达后立即重试续跑。
6. **安卓模拟器严格互斥 + 版权弹窗 1 次自愈**：默认 Fail-Closed 拒启防 16GB 卡死（`EMULATOR_COEXIST_BLOCKED`）；升级版权弹窗阻塞 MCP 时仅安全重启 `ok-ap` 1 次，绝不强杀游戏。
7. **单会话复用 + 零凭据/UID 泄露**：复用单个 `McpClient` 防 `HTTP 500`；严禁回显 MCP Bearer Token、非回环 IP 与游戏 UID。
8. **自动战斗与大月卡 30s 有界自愈**：未绑定角色头像时配置 `"使用游戏内自动战斗": true` 防 `CombatTeamError`；大月卡超时最多独立补领 1 次（绝不重跑家园/委托），仍失败返回 `partial_failure` 与 `BIG_MONTH_CARD_TIMEOUT`。
9. **只读防误拉与一键急停**：游戏未运行时 `status` 不调用 `run_code`；用户喊停立刻 `stop` 并核验归零；`--local-ai-diag` 默认关闭、绝不自动点消费按钮且 503 优雅降级。
