# weicoz-azur-promilia-daily — 《蓝色星原：旅谣》ok-ap MCP 日常编排（v1.2.0）

面向人类玩家与开发者的完整说明手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)，委托关卡与坐标参考见 [`references/commissions.md`](./references/commissions.md)）。

`weicoz-azur-promilia-daily` 基于 Python 3.10+ 标准库（零第三方依赖），通过 `ok-ap` 内置 Streamable HTTP MCP 编排《蓝色星原：旅谣》（AzurPromilia）的每日流水线：拉起应用与游戏 → 纯 OCR 巡检主力「星赐」材料缺口 → 备份并配置委托关卡 → 运行家园每日 / 委托每日 / 每日收菜及确定性有界自愈。

---

## 一、核心能力与 v1.2.0 加固特性

1. **安卓模拟器与 AP 严格互斥防卡死守卫（v1.2.0）**
   - `okap_daily.py launch` 在启动 `AzurPromilia` 前检测本机运行中的常见安卓模拟器进程（默认覆盖 `MuMuNxDevice`、`MuMuVMMHeadless`、`MuMuPlayer`、`MuMuManager`、`NemuHeadless`、`NemuPlayer`、`ldvboxheadless`、`Ld9BoxHeadless`、`dnplayer`、`HD-Player`、`Bluestacks`、`Nox`、`NoxVMHandle`、`MEmu`、`MEmuHeadless`）。
   - 支持通过环境变量 `OK_AP_EMULATOR_PROCESSES` 或 CLI `--emulator-process`（支持逗号分隔与通配符 `*`/`?`）扩展进程列表。
   - 默认严格 **Fail-Closed**：检测到模拟器或进程检查异常时直接拒启（返回退出码 `3` 与结构化错误 `EMULATOR_COEXIST_BLOCKED` / `EMULATOR_CHECK_FAILED`），防止 16GB 内存机器卡死；仅在显式传入 `--allow-emulator-coexist` 时覆写放行；传入 `--no-game` 或游戏已在运行时不触发阻断。

2. **`ok-ap` 升级首次版权模态框阻塞 MCP 1 次安全重启自愈（v1.2.0）**
   - `launch` 默认 `--wait-mcp` 放宽至 **`90s`**，兼容高负载下的 OpenVINO 模型初始化。
   - 等待 MCP 连接文件就绪期间，若同时检测到：
     1. MCP 连接目录尚未就绪；
     2. `logs/ok-script.log`（本次新增段或运行中尾部）出现 `update success, show copyright`；
     3. `main_window.json` 已写入新版本；
   - 则自动执行**最多 1 次**安全重启：仅终止并重启 `ok-ap`（`pythonw.exe` / `python.exe` 且命令行含 `ok-ap`、不含 `okap_daily.py`，**绝不强杀或重启 `AzurPromilia`**），随后重新等待 MCP 就绪并在结果 JSON 的 `copyright_modal_recovery` 中回报完整诊断。

3. **`scan-xingci` 弱加载 OCR 到达守卫（v1.2.0）**
   - 取消按 `c` 后的固定 `sleep(5.5)`，改为最长 **`15s`** 的 OCR 轮询（`--char-page-timeout` 可调），直到 OCR 命中 `星赐` / `DETAILS` / `临阶度`。
   - 点击「星赐」页签优先按 OCR 文本盒中心定位，未命中文本盒时回退归一化坐标 `(0.165, 0.955)`。
   - 点击后继续轮询验证 OCR 已真实进入星赐界面（命中 `临阶度` / `未赐予` / `可赐予` / `已赐予` / `前往升级` / `全部赐予`，`--xingci-tab-timeout` 默认 `8s`），确认进入后再扫描 4 个槽位。
   - 角色页加载超时或星赐页签未验证通过时按 **Fail-Closed** 中止（返回 `CHAR_PAGE_LOAD_TIMEOUT` / `XINGCI_TAB_NOT_READY`、非零退出码与空 `slots`），杜绝弱加载误报全 0。

4. **可选接入 `weicoz-local-ai-suite` 视觉定位与只读异常诊断（v1.2.0）**
   - 仅用 Python 标准库调用本机 `local_ai_suite.py` CLI（或直连 `LOCAL_AI_SUITE_URL`），不修改 `ok-ap` 上游源码，绝不进入高频战斗循环；未配置或遇到退出码 `2` / `3` / `503 host_memory_guard` / 超时一律优雅降级，绝不阻塞主流程；输出全程脱敏（隐藏 Token 与非回环 IP）。
   - 新增只读子命令 `locate --target <描述> [--screenshot <路径>]`：对已有截图或运行中游戏单帧调用 `parse` + `locate`（可选 `--decide-choice`），返回控件表与像素/归一化坐标候选（退出码与 `weicoz-local-ai-suite` 对齐：`0` 成功 / `2` 未配置跳过 / `3` 内存护栏或不可达降级）。
   - `run --local-ai-diag`（默认关闭）：仅在遇到 `BIG_MONTH_CARD_TIMEOUT` / `Unknown page` / `TimeoutError`（如卡在空编队「09/第九小队」）且有可用截图时，调用 `parse` + `decide` 输出只读 `local_ai_diag` 诊断附注（`read_only: true, auto_clicked: false`，绝不替用户点击任何消费按钮）。
   - `scan-xingci --local-ai-diag`（默认关闭）：仅在常规 OCR 未找到「星赐」页签或「前往获取」按钮时，触发最多 1 次 `locate` 坐标定位兜底。

5. **既有稳定防错与有界自愈（v1.0.0–v1.1.0）**
   - 隔离桌面提权交互计划任务拉起 `WinSta0\Default`；
   - 单会话 `McpClient` 复用 `mcp-session-id` 与全链路 MCP Bearer Token 脱敏（`redact_secrets`）；
   - 默认排除 `daily_material` 基础训练，备份原 `CommissionDailyTask.json` 后写入目标关卡与 `"使用游戏内自动战斗"`；
   - 家园收获/升级弹窗清理、委托 `F4` 切页超时续跑、以及 `ClaimDailyTask` 大月卡 `page_big_month_card` 30s 跳转超时最多 1 次独立补领（绝不重跑已完成的家园与委托）。

---

## 二、环境变量配置（零硬编码）

全部本机路径与扩展项经环境变量或命令行参数注入（见仓库根目录 [`.env.example`](../../.env.example)）：

| 变量名 | 必填 | 说明 |
| :--- | :---: | :--- |
| `OK_AP_DIR` | 是（或传 `--ok-ap-dir`） | `ok-ap` 根目录，同时兼容传统 PyAppify 安装包目录（含 `ok-ap.cmd` 与 `data/apps/ok-ap/working/`）与源码/Fork 目录（含 `main.py`、`.venv/Scripts/pythonw.exe` 及根目录 `configs/`、`logs/`） |
| `AZUR_PROMILIA_EXE` | 否 | `AzurPromilia.exe` 绝对路径；未设时尝试从 `configs/devices.json` 的 `pc_full_path` 读取 |
| `OK_AP_BACKUP_DIR` | 否 | 修改 `CommissionDailyTask.json` 前的备份目录（默认 `./backup`） |
| `OK_AP_MCP_CONN_DIR` | 否 | 覆盖 MCP 连接描述目录（默认按布局自动解析：安装包目录 `<OK_AP_DIR>/data/apps/ok-ap/working/logs/mcp/connections`，源码/Fork 目录 `<OK_AP_DIR>/logs/mcp/connections`） |
| `OK_AP_EMULATOR_PROCESSES` | 否 | 逗号/空白分隔追加的安卓模拟器检测进程名（用于 `launch` 互斥守卫） |
| `LOCAL_AI_SUITE_URL` | 否 | `weicoz-local-ai-suite` 网关根地址（仅在 `locate` 或 `--local-ai-diag` 时使用；留空自动跳过） |
| `LOCAL_AI_SUITE_TOKEN` | 否 | `weicoz-local-ai-suite` 可选 Bearer 鉴权令牌（仅内存与子进程环境变量传递，绝不回显） |
| `LOCAL_AI_SUITE_TIMEOUT` | 否 | `weicoz-local-ai-suite` 单次推理超时秒数（默认 `30`） |

---

## 三、常用命令速查

```powershell
$CLI = "skills\weicoz-azur-promilia-daily\scripts\okap_daily.py"

# 1. 拉起 ok-ap 与游戏（默认 --wait-mcp 90s，严格启用模拟器互斥守卫与版权弹窗 1 次自愈）
python "$CLI" launch
# 可选：扩展检测进程名或显式允许与模拟器共存
python "$CLI" launch --emulator-process "CustomEmu.exe"
python "$CLI" launch --allow-emulator-coexist

# 2. 纯 OCR 巡检主力前 4 槽位「星赐」缺口（内置 15s 到达守卫 + 页签核验，排除基础训练）
python "$CLI" scan-xingci --slots 4 --exclude-basic-training

# 3. 备份并配置目标委托与游戏内自动战斗
python "$CLI" configure --stage "焚灼之域" --in-game-auto true

# 4. 执行完整日常（家园 + 委托 + 收菜，含大月卡 30s 超时 1 次有界自愈）
python "$CLI" run --homestead --commission --claim --watch

# 5. 只读查状态 / 可选视觉定位 / 一键急停
python "$CLI" status
python "$CLI" locate --target "底部星赐页签" --screenshot "screen.png"
python "$CLI" stop --run-id <run_id>

# 可选（默认关闭）：开启 local-ai-suite 只读异常诊断 / 一次性坐标兜底
python "$CLI" run --homestead --commission --claim --watch --local-ai-diag
python "$CLI" scan-xingci --slots 4 --exclude-basic-training --local-ai-diag
```

---

## 四、离线验收命令

本 Skill 的单测完全离线运行，不启动或触碰运行中的游戏与模拟器：

```bash
python -m py_compile skills/weicoz-azur-promilia-daily/scripts/okap_daily.py skills/weicoz-azur-promilia-daily/scripts/test_okap_daily.py
python -m unittest discover -s skills/weicoz-azur-promilia-daily/scripts -p "test_*.py" -v
bash scripts/validate-skills.sh --no-links
```
