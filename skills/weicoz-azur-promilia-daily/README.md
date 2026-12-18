# weicoz-azur-promilia-daily：《蓝色星原：旅谣》ok-ap 日常 SOP 与 `ap-ops-engine` 入口（v2.0.0）

面向人类玩家与维护者的使用手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)，委托关卡与坐标参考见 [`references/commissions.md`](./references/commissions.md)）。

自 **v2.0.0** 起，《蓝色星原：旅谣》（AzurPromilia）的 `ok-ap` MCP 日常编排、星赐缺口巡检、脱敏规则与有界家园任务实现已整体迁移至独立工程仓 **`ap-ops-engine`**，由统一 CLI **`apctl daily`** 对外提供服务。

本 Skill 聚焦三件事：
1. **作业流程与决策 SOP**：真实桌面拉起与活体探活 → 前台置前与冷启动自动登录 → 有界家园任务（家园每日 / 单轮磨坊 / 现成中高级订单 / 已配置种子购买）→ 纯 OCR 巡检「星赐」缺口选关 → 每日委托 → 每日收菜 → 脱敏只读周常审计。
2. **不可违背的安全红线**：安卓模拟器严格互斥、死 PID 残留过滤、版权弹窗 1 次自愈、禁止触发 24h 订单生产等待、零凭据/UID 泄露与大月卡 1 次有界自愈。
3. **纯标准库兼容转发桩**：`scripts/okap_daily.py` 为 ~140 行纯 Python 标准库薄转发桩（零第三方依赖），将旧命令原样透传至 `apctl daily ...` 并保留退出码 `0/1/2/3` 与 stdio；`scripts/test_okap_daily.py` 提供离线单测覆盖。

---

## 一、架构与仓间分工

```text
┌─────────────────────────────────────────────┐
│  weicoz-skills / weicoz-azur-promilia-daily │
│  - SKILL.md / README.md (SOP 与避坑红线)     │
│  - references/commissions.md (关卡与坐标)    │
│  - scripts/okap_daily.py (纯标准库转发桩)    │
└──────────────────────┬──────────────────────┘
                       │ 透传 argv / stdio / 退出码 (0/1/2/3)
                       ▼
┌─────────────────────────────────────────────────────────┐
│  ap-ops-engine (独立工程仓，CLI: apctl daily，9 个子命令) │
│  - rules/daily_rules.py  : 星赐选关、脱敏与有界家园规则   │
│  - driver/okap_mcp.py    : 双布局解析、活体探活与提权启动 │
│  - driver/guards.py      : 模拟器互斥与前台焦点守卫       │
│  - flows/daily.py        : launch/status/scan-xingci/   │
│                            configure/run/audit-weekly/  │
│                            locate/watch/stop            │
└──────────────────────┬──────────────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────────────┐
│  ok-ap (ok-script) Streamable HTTP MCP + 游戏客户端      │
└─────────────────────────────────────────────────────────┘
```

---

## 二、安装 `ap-ops-engine` 与 `okap_daily.py` 发现顺序

### 1. 安装方式

纯日常内核零第三方运行时依赖（仅使用 Python 3.10+ 标准库）；若同时需要家园 100× 视觉解析与本地 OCR，追加 `--extra vision`：

```powershell
# 方式 A（推荐）：以 editable tool 安装 apctl 到系统 PATH
uv tool install -e /path/to/ap-ops-engine                 # 纯标准库核心（含全部 daily 子命令）
uv tool install -e "/path/to/ap-ops-engine[vision]"       # 含家园 100x 视觉与本地 OCR

# 方式 B：在 ap-ops-engine 仓库内同步 .venv 并配置目录环境变量
uv --directory /path/to/ap-ops-engine sync
$env:AP_OPS_ENGINE_DIR = "/path/to/ap-ops-engine"

# 方式 C：显式指定 apctl 可执行文件
$env:AP_OPS_ENGINE_BIN = "/path/to/apctl"
```

### 2. `scripts/okap_daily.py` 自动发现顺序

调用 `python skills/weicoz-azur-promilia-daily/scripts/okap_daily.py <子命令>` 时，转发桩按固定优先级定位 `apctl`（命中即止）：

1. 环境变量 `AP_OPS_ENGINE_BIN`（显式指向 `apctl` 可执行文件或命令名；指向不存在路径或自身时 Fail-Closed 报错）
2. 系统 `PATH` 中的 `apctl`
3. `AP_OPS_ENGINE_DIR/.venv/Scripts/apctl.exe`（POSIX 为 `.venv/bin/apctl`）
4. `uv run --directory <AP_OPS_ENGINE_DIR> apctl`

四级均未命中时，向 `stderr` 打印安装与环境变量指引并返回退出码 `127`。

---

## 三、环境变量配置（零硬编码）

全部本机路径与扩展项经环境变量或命令行参数注入（见仓库根目录 [`.env.example`](../../.env.example)）：

| 变量名 | 必填 | 说明 |
| :--- | :---: | :--- |
| `AP_OPS_ENGINE_BIN` | 否 | 显式指定 `apctl` 可执行文件路径（转发桩最高优先级） |
| `AP_OPS_ENGINE_DIR` | 否 | 本地 `ap-ops-engine` 仓库根目录（用于发现 `.venv` 内 `apctl` 或回退 `uv run --directory`） |
| `OK_AP_DIR` | 是（或传 `--ok-ap-dir`） | `ok-ap` 根目录，兼容 PyAppify 安装包布局与源码/Fork 布局（`main.py`） |
| `AZUR_PROMILIA_EXE` | 否 | `AzurPromilia.exe` 绝对路径；未设时尝试从 `configs/devices.json` 的 `pc_full_path` 读取 |
| `OK_AP_BACKUP_DIR` | 否 | 修改 `CommissionDailyTask.json` 前的备份目录（默认 `./backup`） |
| `OK_AP_MCP_CONN_DIR` | 否 | 覆盖 MCP 连接描述目录（默认按布局自动解析 `logs/mcp/connections`） |
| `AP_EMULATOR_PROCESSES` / `OK_AP_EMULATOR_PROCESSES` | 否 | 逗号/空白分隔追加的安卓模拟器检测进程名（用于 `launch` 互斥守卫） |
| `LOCAL_AI_SUITE_URL` / `TOKEN` / `TIMEOUT` / `CLI` | 否 | `weicoz-local-ai-suite` 可选只读定位/诊断配置（仅 `locate` / `--local-ai-diag` 生效；留空跳过） |
| `AP_FAULT_DIR` / `AP_DISABLE_AUTO_FAULT_LOG` | 否 | 统一故障单目录（默认 `~/.ap-ops-engine/faults`）与自动落单开关 |

---

## 四、常用命令速查与退出码

直接调用 `apctl daily <子命令>`，或通过兼容薄桩 `python skills/weicoz-azur-promilia-daily/scripts/okap_daily.py <子命令>` 调用（参数 100% 兼容，`--ok-ap-dir` 与 `--mcp-conn-dir` 写在子命令前后均可）：

```powershell
# 0. 验证转发桩与引擎路径（退出码 0）
python skills/weicoz-azur-promilia-daily/scripts/okap_daily.py --help
apctl paths --redact --json-out

# 1. 拉起 ok-ap 与游戏（默认 --wait-mcp 180s，跳过死 PID 陈旧 JSON 并实探探活）
apctl daily launch
apctl daily launch --prune-stale-mcp --emulator-process "CustomEmu.exe"
apctl daily launch --allow-emulator-coexist

# 2. 纯 OCR 巡检主力前 4 槽位「星赐」缺口（15s 到达守卫 + 页签核验，排除基础训练）
apctl daily scan-xingci --slots 4 --exclude-basic-training

# 3. 备份并配置目标委托与游戏内自动战斗
apctl daily configure --stage "焚灼之域" --in-game-auto true

# 4. 执行标准日常或完整日常 + 有界家园任务 + 脱敏周常审计
apctl daily run --homestead --commission --claim --watch
apctl daily run --all-homestead --commission --claim --audit-weekly --watch
apctl daily run --homestead --mill --orders --max-orders 10 --seed-shop --commission --claim --audit-weekly --watch

# 5. 独立只读周常审计 / 查状态 / 可选视觉定位 / 监听与一键急停
apctl daily audit-weekly
apctl daily status
apctl daily locate --target "底部星赐页签" --screenshot "screen.png"
apctl daily watch --run-id <run_id>
apctl daily stop --run-id <run_id>
```

**退出码契约**：`0` 成功、`1` 业务或部分失败（如 `BIG_MONTH_CARD_TIMEOUT`）、`2` 配置缺失或 MCP 未就绪、`3` 模拟器互斥阻断或网关 `503` 降级、`126` 无执行权限、`127` 未找到 `apctl`、`130` 人工中断。

---

## 五、离线验收命令

本仓单测与校验完全离线运行，不启动或触碰游戏与 `ok-ap`：

```powershell
# 本仓库：薄桩语法校验、离线单测与 Skill 规范/隐私门禁
python -m py_compile skills/weicoz-azur-promilia-daily/scripts/okap_daily.py skills/weicoz-azur-promilia-daily/scripts/test_okap_daily.py
python -m unittest skills/weicoz-azur-promilia-daily/scripts/test_okap_daily.py -v
bash scripts/validate-skills.sh --no-links

# ap-ops-engine 仓库：全量单测、不变量门禁与代码规范
uv --directory /path/to/ap-ops-engine run pytest
uv --directory /path/to/ap-ops-engine run python tools/verify_invariants.py
uv --directory /path/to/ap-ops-engine run ruff check src tests tools
```

---

## 六、版本演进摘要

- **v2.0.0（引擎解耦与薄转发桩瘦身）**：全部 `ok-ap` 日常编排、星赐选关/脱敏规则与 MCP 驱动整体迁至独立工程仓 `ap-ops-engine`（统一 CLI `apctl daily`）；本仓 `scripts/okap_daily.py` 替换为纯标准库薄转发桩，`scripts/test_okap_daily.py` 替换为薄桩单测，同步精简 `SKILL.md`、`README.md` 与环境变量模板。
- **v1.3.0**：新增死 PID 陈旧 MCP 连接过滤与实探探活（`--wait-mcp` 默认 `180s`）、`ensure_foreground` 前台守卫、`ensure_main(150s)` 冷启动与 WGC→BitBlt 容错、`F4` 委托页 5s 淡入宽限、有界家园任务（兼容 `ok-ap` v0.11.3+ 家园终端与 `OrderBoard`）及脱敏只读周常审计。
- **v1.0.0–v1.2.0**：建立高权限交互计划任务启动、安卓模拟器严格互斥守卫、升级版权模态框 1 次自愈、15s 弱加载 OCR 星赐巡检、可选 `weicoz-local-ai-suite` 定位诊断与大月卡 30s 超时 1 次有界补领。
