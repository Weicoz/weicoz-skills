# weicoz-azur-promilia-daily — 《蓝色星原：旅谣》ok-ap MCP 日常与有界家园任务编排（v1.3.0）

面向人类玩家与开发者的完整说明手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)，委托关卡与坐标参考见 [`references/commissions.md`](./references/commissions.md)）。

`weicoz-azur-promilia-daily` 基于 Python 3.10+ 标准库（零第三方依赖），通过 `ok-ap` 内置 Streamable HTTP MCP 编排《蓝色星原：旅谣》（AzurPromilia）的每日全链路流水线：真实桌面拉起与活体探活 → 前台置前与冷启动自动登录 → 有界家园任务（家园每日 / 单轮磨坊 / 现成中高级订单 / 已配置种子购买）→ 纯 OCR 巡检「星赐」缺口选关 → 每日委托 → 每日收菜 → 脱敏只读周常审计。

---

## 一、v1.3.0 核心升级（根治实机 4 大卡点 + 有界家园任务）

1. **陈旧 MCP 连接文件过滤 + 存活实探探活 + `--wait-mcp` 默认升至 `180s`**
   - 16GB 内存 CPU 冷启含 OpenVINO 初始化耗时约 `141s`，`DEFAULT_WAIT_MCP_SEC` 提升至 `180`。
   - 解析 `logs/mcp/connections/<pid>-<port>.json` 时通过系统进程句柄实时校验 PID 存活，自动跳过已退出进程的陈旧连接文件（可选 `--prune-stale-mcp` 清理），绝不因死进程残留 JSON 提前误报 `mcp_ready: true`。
   - `launch` 就绪阶段必须向存活 PID 的连接端点成功完成 MCP `initialize` 探活后才返回 `mcp_ready: true`；`McpClient` 选连接文件同样优先选择存活 PID 的最新文件。

2. **前台置前守卫（根治 `InputFocusError`）**
   - `run`、`scan-xingci`、大月卡自愈与独立周常审计片段在点击/按键/导航前，优先调用 `src.interaction.mouse.ensure_foreground(hwnd, activate=True)`，兼容旧版 `ok-ap` 时捕获 `ImportError` 优雅回退 `executor.interaction.activate()`。

3. **冷启动 `page_login` 自动登录与 WGC→BitBlt 回退容错（`ensure_main`）**
   - `run` 与家园任务在 `clear_popups_to_known` 之前先调用 `d.ensure_main(time_out=150)`；若首次因冷进大世界 + WGC→BitBlt 回退超时但窗口已切入游戏内，先二次核验 `ui_page_appear(page_main)`，未到达时执行最多 1 次有界重试，确保从「开始旅程」登录页与签到/小月卡弹窗稳定进入 `page_main`。

4. **`F4 → page_commission` 5s `PageNotFoundError` 淡入宽限**
   - `CommissionDailyTask.run()` 首次抛出 `PageNotFoundError("Unknown page.")` 时不再立即失败，先以 `0.5s` 步长轮询等待最多 `5.0s` 检查 `page_commission` / 委托子页 / `page_main`，确认到达后立即重试续跑。

5. **有界「家园任务」自动完成与脱敏只读周常审计**
   - `run` 新增向后兼容开关（默认全部 `False`，不破坏原有 `--homestead --commission --claim`）：
     - `--mill`：兼容双版——旧版 `HomeMillTask` 存在时单轮运行并内存覆写 `"循环执行": False`（若同次已跑 `--homestead`，同步覆写 `"先执行家园每日收菜": False` 避免重复进家园），结束后恢复原配置并回 `page_main`；`ok-ap` v0.11.3+ 移除独立 `home_mill_task` 并由新版家园终端 `src.home` 替代后，返回 `skipped: replaced_by_upstream_home_terminal` 安全跳过（零点击、不改动终端排产、不触发失败退出码）。
     - `--orders`：优先适配 v0.11.3+ `src.home.orders.board.OrderBoard`，旧版自动回退 `HomeOrderTask._board()` + `_scan_board()` + `_submit()`；仅提交库存已满的现成订单（默认排除 `tier == 1` / `normal`，可选 `--include-normal-orders`、`--max-orders` 默认 `10`、最多扫描 `3` 轮），**严禁**调用 `HomeOrderTask.run()`、`TerminalRunner`、`_produce()` 或 `_wait_existing()`（防触发新生产或 24h 制作等待死卡），完成后返回 `page_main` 并记录已提交列表与数量。
     - `--seed-shop`：先检查 `SeedShopTask._requested()`；启用种子数为 `0` 时零点击零消费直接返回 `skipped_no_seeds_configured`，仅当用户在配置中勾选了种子才执行购买。
     - `--all-homestead`：快捷预设，等价于 `--homestead --mill --orders --seed-shop`。
     - `--audit-weekly`（及独立只读子命令 `audit-weekly`）：在 `claim` 结束后只读 OCR 巡检 `page_active`（日常活跃、周常活跃与周常任务列表）与 `page_commission`（「往厄残影」剩余次数），对游戏 UID、邮箱、手机号、Bearer Token 与非回环 IP 全量脱敏后返回结构化 `weekly_audit` 并回到 `page_main`。
   - 固定执行顺序：`ensure_foreground + ensure_main(150s)` → `--homestead` → `--mill` → `--orders` → `--seed-shop` → `--commission` → `--claim` → `--audit-weekly`。

---

## 二、既有加固能力（v1.0.0–v1.2.0）

1. **安卓模拟器与 AP 严格互斥防卡死守卫**：默认检测常见安卓模拟器进程（支持 `OK_AP_EMULATOR_PROCESSES` 与 `--emulator-process` 扩展），命中或查询异常时 Fail-Closed 返回退出码 `3`（`EMULATOR_COEXIST_BLOCKED` / `EMULATOR_CHECK_FAILED`）；仅显式传入 `--allow-emulator-coexist` 放行。
2. **`ok-ap` 升级版权模态框 1 次安全重启自愈**：检测到本次启动日志出现 `update success, show copyright` 且 `main_window.json` 写入新版本而 MCP 未就绪时，仅安全重启 `ok-ap` 1 次（绝不强杀游戏）。
3. **`scan-xingci` 弱加载 OCR 到达守卫**：按 `c` 后最长 `15s` OCR 轮询到达角色页，优先 OCR 定位点击「星赐」页签并核验进入后再扫 4 槽位，失败 Fail-Closed 绝不误报全 0。
4. **可选 `weicoz-local-ai-suite` 视觉定位与只读异常诊断**：默认关闭（`locate` 子命令与 `--local-ai-diag`），严格安全 ROI + 置信度门禁，未配置或退出码 `2`/`3`/`503` 优雅降级并全程脱敏。
5. **大月卡 30s 跳转超时最多 1 次独立补领**：绝不重跑已完成的家园与委托；仍超时返回 `partial_failure` 与 `BIG_MONTH_CARD_TIMEOUT`。

---

## 三、环境变量配置（零硬编码）

全部本机路径与扩展项经环境变量或命令行参数注入（见仓库根目录 [`.env.example`](../../.env.example)）：

| 变量名 | 必填 | 说明 |
| :--- | :---: | :--- |
| `OK_AP_DIR` | 是（或传 `--ok-ap-dir`） | `ok-ap` 根目录，兼容 PyAppify 安装包布局与源码/Fork 布局（`main.py`） |
| `AZUR_PROMILIA_EXE` | 否 | `AzurPromilia.exe` 绝对路径；未设时尝试从 `configs/devices.json` 的 `pc_full_path` 读取 |
| `OK_AP_BACKUP_DIR` | 否 | 修改 `CommissionDailyTask.json` 前的备份目录（默认 `./backup`） |
| `OK_AP_MCP_CONN_DIR` | 否 | 覆盖 MCP 连接描述目录（默认按布局自动解析 `logs/mcp/connections`） |
| `OK_AP_EMULATOR_PROCESSES` | 否 | 逗号/空白分隔追加的安卓模拟器检测进程名（用于 `launch` 互斥守卫） |
| `LOCAL_AI_SUITE_URL` | 否 | `weicoz-local-ai-suite` 网关根地址（仅 `locate` / `--local-ai-diag` 生效；留空跳过） |
| `LOCAL_AI_SUITE_TOKEN` | 否 | `weicoz-local-ai-suite` 可选 Bearer 鉴权令牌（仅内存与子进程传递，绝不回显） |
| `LOCAL_AI_SUITE_TIMEOUT` | 否 | `weicoz-local-ai-suite` 单次推理超时秒数（默认 `30`） |

---

## 四、常用命令速查

```powershell
$CLI = "skills\weicoz-azur-promilia-daily\scripts\okap_daily.py"

# 1. 拉起 ok-ap 与游戏（默认 --wait-mcp 180s，跳过死 PID 陈旧 JSON 并实探探活）
python "$CLI" launch
python "$CLI" launch --prune-stale-mcp --emulator-process "CustomEmu.exe"
python "$CLI" launch --allow-emulator-coexist

# 2. 纯 OCR 巡检主力前 4 槽位「星赐」缺口（15s 到达守卫 + 页签核验，排除基础训练）
python "$CLI" scan-xingci --slots 4 --exclude-basic-training

# 3. 备份并配置目标委托与游戏内自动战斗
python "$CLI" configure --stage "焚灼之域" --in-game-auto true

# 4. 执行标准日常（向后兼容）或完整日常 + 有界家园任务 + 脱敏周常审计
python "$CLI" run --homestead --commission --claim --watch
python "$CLI" run --all-homestead --commission --claim --audit-weekly --watch
python "$CLI" run --homestead --mill --orders --max-orders 10 --seed-shop --commission --claim --audit-weekly --watch

# 5. 独立只读周常审计 / 查状态 / 可选视觉定位 / 一键急停
python "$CLI" audit-weekly
python "$CLI" status
python "$CLI" locate --target "底部星赐页签" --screenshot "screen.png"
python "$CLI" stop --run-id <run_id>

# 可选（默认关闭）：开启 local-ai-suite 只读异常诊断 / 一次性坐标兜底
python "$CLI" run --all-homestead --commission --claim --audit-weekly --watch --local-ai-diag
python "$CLI" scan-xingci --slots 4 --exclude-basic-training --local-ai-diag
```

---

## 五、离线验收命令

本 Skill 的单测完全离线运行，不启动或触碰运行中的游戏与模拟器：

```bash
python -m py_compile skills/weicoz-azur-promilia-daily/scripts/okap_daily.py skills/weicoz-azur-promilia-daily/scripts/test_okap_daily.py
python -m unittest discover -s skills/weicoz-azur-promilia-daily/scripts -p "test_*.py" -v
bash scripts/validate-skills.sh --no-links
```
