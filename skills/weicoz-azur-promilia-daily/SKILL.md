---
name: weicoz-azur-promilia-daily
version: 1.2.0
description: >-
  通过 ok-ap（ok-script）本地 MCP 编排《蓝色星原：旅谣》（AzurPromilia）日常流水线：
  支持模拟器严格互斥防卡死守卫（默认 Fail-Closed 拒启）、隔离桌面提权互动启动与升级版权模态框阻塞 MCP 1 次安全重启自愈（--wait-mcp 默认 90s）、
  带 15s 弱加载 OCR 到达守卫与页签核验的纯 OCR 巡检主力角色「星赐」缺口并自动映射首领挑战/武备获取关卡
  （默认排除基础训练）、可选只读接入 weicoz-local-ai-suite 视觉定位与异常诊断（locate 子命令及 run/scan-xingci --local-ai-diag，默认关闭、未配置或退出码 2/3/503 优雅降级）、
  自动备份并切换游戏内自动战斗防 CombatTeamError、
  以及家园升级弹窗/切页超时/大月卡 30s 跳转超时有界自愈与副本中断后的确定性续跑和一键急停。
  用于“跑 ok-ap 日常”“跑家园和每日委托”“看角色星赐缺什么就打什么”等场景；
  家园劳作与奇波牧场重配委派 weicoz-azur-promilia-homestead。
---

# 《蓝色星原：旅谣》ok-ap 日常与星赐缺口智能刷本 SOP

一句话：通过 `ok-ap` 内置 Streamable HTTP MCP 驱动日常（家园每日 → 按主力「星赐」缺口选定日常委托 → 每日收菜），全程纯 OCR 判读，零高清截图堆叠主上下文。

## 0. 职责边界

- **本 Skill 负责**：拉起游戏与 `ok-ap`、纯 OCR 盘点角色「星赐」材料缺口并映射副本、备份与修改 `CommissionDailyTask.json`、执行日常与异常处理、监控领取进度及一键停止。
- **家园重配委派**：当家园每日触发 **家园等级提升**（打工/牧场/良田上限增加）或奇波变动需要重新排班时，委派 `weicoz-azur-promilia-homestead`。
- **版本/玩法攻略委派**：角色培养建议、配队或活动机制查询委派 `weicoz-game-guide`。

## 1. 环境变量约定（全部外置，零硬编码）

所有本机安装路径通过环境变量或 CLI 参数传入（模板见仓库根目录 `.env.example`）：

- `OK_AP_DIR`：`ok-ap` 根目录，同时兼容传统 PyAppify 安装包目录（含 `ok-ap.cmd` 与 `data/apps/ok-ap/working/`）与源码/Fork 目录（含 `main.py`、`.venv/Scripts/pythonw.exe` 及根目录 `configs/`、`logs/`）
- `AZUR_PROMILIA_EXE`：游戏主程序 `AzurPromilia.exe` 绝对路径（可选，未设时尝试从 `ok-ap` 的 `configs/devices.json` 读取 `pc_full_path`）
- `OK_AP_BACKUP_DIR`：修改 `ok-ap` 配置前的备份目录（默认当前目录下 `backup/`）
- `OK_AP_MCP_CONN_DIR`：可选，覆盖 MCP 连接描述目录（默认按布局自动解析：安装包目录为 `<OK_AP_DIR>/data/apps/ok-ap/working/logs/mcp/connections`，源码/Fork 目录为 `<OK_AP_DIR>/logs/mcp/connections`）
- `OK_AP_EMULATOR_PROCESSES`：可选，逗号/空白分隔追加的安卓模拟器互斥检测进程名（如 `CustomEmu.exe,Waydroid*`），与内置常见模拟器列表合并生效
- `LOCAL_AI_SUITE_URL` / `LOCAL_AI_SUITE_TOKEN` / `LOCAL_AI_SUITE_TIMEOUT`：可选，复用 `weicoz-local-ai-suite` 环境变量（仅在显式调用 `locate` 或开启 `--local-ai-diag` 时生效；未配置或退出码 `2`/`3`/`503` 内存护栏一律优雅降级跳过，全程脱敏不回显 Token/IP）

## 2. 标准 5 步命令流

```powershell
$CLI = "<skill-dir>\scripts\okap_daily.py"

# 1) 在真实互动桌面（WinSta0\Default）拉起 ok-ap 与游戏并等待 MCP 就绪（默认 --wait-mcp 90s；内置模拟器互斥 Fail-Closed 守卫与升级版权弹窗 1 次安全重启自愈）
python "$CLI" launch
# 如确需与模拟器共存（仅限大内存环境），须显式覆写：
# python "$CLI" launch --allow-emulator-coexist

# 2) 纯 OCR 巡检主力前 4 名角色「星赐」缺口（内置 15s 角色页到达守卫 + 星赐页签 OCR 定位与进入核验，默认排除基础训练）
python "$CLI" scan-xingci --slots 4 --exclude-basic-training

# 3) 备份并写入目标委托与自动战斗策略（未在 ok-ap 绑定角色头像时务必开启 --in-game-auto）
python "$CLI" configure --stage "焚灼之域" --in-game-auto true

# 4) 启动完整日常（自动清家园升级弹窗、支持副本中断续跑、F4 切页恢复与大月卡 30s 超时 1 次有界自愈）
python "$CLI" run --homestead --commission --claim --watch

# 5) 随时查看当前屏幕/运行态、可选只读视觉定位或一键停止
python "$CLI" status
python "$CLI" locate --target "底部星赐页签" --screenshot "<local-image.png>"
python "$CLI" stop --run-id <run_id>

# 可选（默认关闭）：为 run / scan-xingci 开启 weicoz-local-ai-suite 只读异常诊断 / 一次性坐标兜底
# python "$CLI" run --homestead --commission --claim --watch --local-ai-diag
# python "$CLI" scan-xingci --slots 4 --exclude-basic-training --local-ai-diag
```

> 仅支持 Windows；`launch` 使用一次性高权限交互计划任务突破 Agent 隔离桌面（`exebox-*`），启动后立即注销临时任务。

## 3. 选关决策规则（星赐优先 + 排除基础训练）

1. **优先巡检主力编队「星赐」**：
   - 打开角色页（`C`）后执行最长 `15s` 的 OCR 轮询等待（直到命中 `星赐` / `DETAILS` / `临阶度`，超时按 Fail-Closed 中止，绝不盲扫误报全 0）。
   - 点击「星赐」页签时优先按 OCR 定位坐标点击，未命中文本框时回退 `(0.165, 0.955)`；随后验证 OCR 已真实进入星赐界面（命中 `临阶度` / `未赐予` / `可赐予` / `已赐予` / `前往升级` / `全部赐予`）再开始扫描 4 个槽位。
   - 逐一检查左侧主力槽位（1920×1080 基准见 `references/commissions.md`）：
     - `已赐予` / 无 `未赐予` 标 / 显示「前往升级」→ 当前阶已满，跳过；
     - `可赐予` → 材料已够，无需刷本，跳过；
     - **`未赐予`** → 点开节点进入「星赐信息」，点击「前往获取」，OCR 读取「当前拥有 / 需求 / 副本来源」，匹配 `daily_boss`（首领挑战，30 体力）或 `daily_equipment`（武备获取，40 体力）标准关卡名。
2. **严格排除基础训练**：
   - `daily_material`（`银光闪闪`、`结晶萃取`、`千锤百炼`）默认列入排除名单；仅在用户明确要求刷基础材料时传 `--allow-basic-training`。
3. **无明确缺口时的处理**：
   - 若主力角色当前阶「星赐」全部已满或均为「可赐予」，不得擅自刷基础训练；汇报现状与体力余量，请用户指定目标（如预刷高阶首领或武备）。

## 4. 核心避坑红线（实战血泪总结）

1. **禁止在隔离桌面直接 `Start-Process`**：先核对桌面环境，未运行时统一走 `okap_daily.py launch` 经交互计划任务落到 `WinSta0\Default`，否则 `ok-ap` 与游戏进入不可见桌面且 WGC 抓屏异常。
2. **安卓模拟器与 AP 严格互斥防卡死（v1.2.0 新增）**：`launch` 启动 `AzurPromilia` 前默认检测常见安卓模拟器进程（`MuMuNxDevice` / `MuMuVMMHeadless` / `NemuHeadless` / `ldvboxheadless` 等，支持 `OK_AP_EMULATOR_PROCESSES` 与 `--emulator-process` 扩展）。命中或进程检测失败时严格 Fail-Closed 拒启并返回结构化错误（`EMULATOR_COEXIST_BLOCKED` / `EMULATOR_CHECK_FAILED`），防止 16GB 内存机器卡死；仅当用户显式传入 `--allow-emulator-coexist` 才放行。
3. **`ok-ap` 升级首次版权模态框阻塞 MCP 1 次自愈（v1.2.0 新增）**：`launch` 默认 `--wait-mcp` 放宽至 `90s`（兼容高负载 OpenVINO 初始化）。等待期间若检测到 `logs/ok-script.log` 出现 `update success, show copyright` 且 `main_window.json` 已写入新版本但 MCP 仍未就绪，自动仅重启 `ok-ap` 进程 1 次（**绝不强杀或重启 `AzurPromilia`**）并重新等待 MCP 就绪。
4. **`scan-xingci` 弱加载 OCR 到达守卫（v1.2.0 新增）**：取消按 `c` 后的固定 `sleep(5.5)`，改为最长 `15s` 轮询直到 OCR 命中 `星赐` / `DETAILS` / `临阶度`；点击「星赐」页签优先走 OCR 坐标再回退 `(0.165, 0.955)`，并验证进入星赐界面后再扫描 4 个槽位；未达预期页面一律 Fail-Closed 返回错误码（`CHAR_PAGE_LOAD_TIMEOUT` / `XINGCI_TAB_NOT_READY`），杜绝误报全 0。
5. **单会话复用 MCP `mcp-session-id`**：`ok-ap` 的 FastMCP Streamable HTTP 服务端在频繁重建会话时会返回 `HTTP 500`；`okap_daily.py` 内置单连接 `McpClient`，严禁在轮询循环里重复 `initialize`。
6. **禁止回显 MCP Token**：连接文件 `logs/mcp/connections/<pid>-<port>.json` 含本地 Bearer Token，只能由脚本内存读取，严禁打印或写入汇报/日志。
7. **防 `CombatTeamError` 必核「使用游戏内自动战斗」**：若用户未在 `ok-ap`「角色管理」绑定过角色头像，`"使用游戏内自动战斗": false` 进本即报 `CombatTeamError`。在目标关卡已解锁游戏内 `F1` 自动战斗时，配置 `"使用游戏内自动战斗": true` 并备份原文件。
8. **处理弹窗与长加载的确定性自愈**：
   - **家园升级 / 收获弹窗**：`HomeDailyTask.claim()` 后若弹「~收获物品~」或「~家园等级提升~」，先循环点击 `safe_box` 清空弹窗再回 `page_main`；发现家园升级时，在最终汇报提示可用 `weicoz-azur-promilia-homestead` 重配新槽位。
   - **`F4` 委托页 5 秒过渡超时**：若 `DailyTask` 在完成 `家园每日` 后因 `page_commission` 加载超过 5s 报 `Unknown page`，核对当前已到达 `page_commission` 后直接续跑 `CommissionDailyTask` + `ClaimDailyTask`，不重复跑家园。
   - **大月卡 `page_big_month_card` 30s 跳转超时有界自愈（v1.1.0 新增）**：`ClaimDailyTask` 尾步跳转 `page_big_month_card` 触发 30s 超时时，脚本自动识别特征日志/异常并执行**最多 1 次**独立恢复序列（清弹窗 / `Esc` 回 `page_main` → 核验主界面就绪 → 单独补领大月卡，**严禁重跑已完成的 `HomeDailyTask` 与 `CommissionDailyTask`**）。若重试仍超时，返回 `state: "partial_failure"` 并保留前置已完成日常状态，输出结构化告警 `warnings: [{"code": "BIG_MONTH_CARD_TIMEOUT", "unclaimed": true, "action_required": "手动核对大月卡页"}]`，绝不伪装全通、绝不回显 MCP Bearer Token。
   - **副本中途中断/游戏重启**：续跑前先检测 `_game_auto_combat_enabled(frame)`；已在副本内时先调用 `_finish_commission` 领完本轮 3 倍宝箱再继续清剩余体力；若游戏重拉停在登录/加载页，等 `page_main` 就绪再进本。
9. **用户喊「停掉」立即响应**：立刻调用 `stop` 终止 MCP 运行态、取消本地监听任务并核验运行态归零；不强杀游戏进程，如实汇报已消耗体力与已完成/未完成项。
10. **`status` 只读防误拉游戏**：游戏未运行时不得直接调用 `ok-ap` MCP `run_code`（框架 `prepare()` 会自动拉起游戏打断用户其他任务）；`okap_daily.py status` 已前置检测游戏进程，未运行时仅返回配置与连接态。
11. **`weicoz-local-ai-suite` 可选视觉定位与异常诊断边界（v1.2.0 新增）**：默认关闭（`--local-ai-diag` 默认 `False`），绝不进入高频战斗循环，绝不自动替用户点击消费按钮。`locate` 支持对本地 `--screenshot` 或运行中游戏单帧调用 `parse`/`locate`/`decide`；`run --local-ai-diag` 仅在命中 `BIG_MONTH_CARD_TIMEOUT` / `Unknown page` / `TimeoutError`（如卡在空编队 `09/第九小队`）时输出只读 `local_ai_diag` 附注；`scan-xingci --local-ai-diag` 仅在常规 OCR 未命中「星赐」页签或「前往获取」按钮时作一次性 `locate` 兜底。未配置、超时或返回退出码 `2`/`3`/`503` 内存护栏一律静默优雅降级且全程脱敏不回显 Token/IP。
