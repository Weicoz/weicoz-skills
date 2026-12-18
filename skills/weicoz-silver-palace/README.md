# weicoz-silver-palace：《白银之城》只读盘点、离线算账与 `sp-ops-engine` 入口（v1.0.0）

面向开源玩家与维护者的使用手册（Agent 精炼入口见 [`SKILL.md`](./SKILL.md)）。

本 Skill 采用与 `weicoz-epic-seven` 一致的**双仓解耦 + 纯标准库薄转发桩**架构：
- **本开源仓（`weicoz-silver-palace`）**：仅维护精炼作业 SOP、6 条安全红线与零第三方依赖的薄转发桩 [`scripts/sp_cli.py`](./scripts/sp_cli.py)，确保零私有路径、零密钥、零私网 IP、零真实 UID。
- **独立私有工程仓（`sp-ops-engine`，统一 CLI：`spctl`）**：承载秒级只读盘点、OpenVINO OCR 视觉解析、1.0.1 一手解包离线算账、`STATUS.md` 脱敏同步与兑换码校验。
- **`ok-script` 生态（`ok-sp-plus`）**：严格遵守**零改上游源码**原则，仅经环境变量 `OK_SP_DIR` 只读对接其外部资源或基础能力，不污染上游仓库。

---

## 一、架构分层与双仓协同

```text
┌─────────────────────────────────────────────┐
│  weicoz-skills / weicoz-silver-palace       │
│  - SKILL.md / README.md (SOP 与 6 条红线)    │
│  - scripts/sp_cli.py (纯标准库薄转发桩)      │
│  - tests/test_sp_cli.py (离线单测)           │
└──────────────────────┬──────────────────────┘
                       │ 透传 argv / stdio / 退出码
                       ▼
┌───────────────────────────────────────────────────────────┐
│  sp-ops-engine (独立私有工程仓，CLI: spctl，7 大子命令)     │
│  - paths / doctor : 脱敏路径核对与 0 点击环境窗口体检       │
│  - inspect        : 离线回放 / 0 输入单帧 / 受控只读巡检    │
│  - plan / bench   : 1.0.1 离线算账与端到端性能压测          │
│  - sync-status    : 0 明文 UID 脱敏同步 STATUS.md          │
│  - redeem         : 默认 dry-run 兑换码校验与受控领取       │
└──────────────┬─────────────────────────────┬──────────────┘
               │ 只读引用（零改源码）          │ 读取 1.0.1 真源
               ▼                             ▼
┌────────────────────────────┐  ┌───────────────────────────┐
│ ok-sp-plus (OK_SP_DIR)     │  │ 1.0.1 解包数据与 OV 缓存   │
│ - 上游源码保持干净不动      │  │ - SP_GAME_DATA_PATH       │
│ - 提供基础识别/生态兼容     │  │ - SP_OV_CACHE_DIR         │
└────────────────────────────┘  └───────────────────────────┘
```

---

## 二、安装与环境变量配置

### 1. 安装 `sp-ops-engine`（`spctl`）

推荐使用 `uv` 安装独立引擎仓：

```powershell
# 方式 A（推荐）：以 editable tool 安装 spctl 到系统 PATH
uv tool install -e /path/to/sp-ops-engine

# 方式 B：在引擎仓内同步独立 .venv，并配置目录变量
uv --directory /path/to/sp-ops-engine sync
$env:SP_OPS_ENGINE_DIR = "/path/to/sp-ops-engine"

# 方式 C：显式指定 spctl 可执行文件路径（最高优先级）
$env:SP_CTL_BIN = "/path/to/spctl"
```

### 2. `scripts/sp_cli.py` 四级自动发现顺序

通过 `python skills/weicoz-silver-palace/scripts/sp_cli.py <子命令>` 调用时，薄转发桩按以下顺序定位 `spctl`（命中即止，内置 `_same_file` 防止自递归）：

1. 环境变量 `SP_CTL_BIN`（显式指定路径或命令名；若指向无效目标立即 Fail-Closed 报错 `127`，不静默降级）
2. 系统 `PATH` 中的 `spctl`
3. `SP_OPS_ENGINE_DIR/.venv/Scripts/spctl.exe`（POSIX 为 `.venv/bin/spctl`）
4. `uv run --project <SP_OPS_ENGINE_DIR> spctl`

四级均未命中时，向 `stderr` 打印中文安装与配置指引并返回退出码 `127`。

### 3. 环境变量清单

全部变量模板已同步至仓库根目录 [`.env.example`](../../.env.example)（严禁将真实路径或凭据提交进开源仓）：

| 环境变量 | 是否必填 | 用途说明 |
| :--- | :---: | :--- |
| `SP_CTL_BIN` | 可选 | 显式指定 `spctl` 可执行文件路径（发现链最高优先级） |
| `SP_OPS_ENGINE_DIR` | 可选 | 本地 `sp-ops-engine` 仓库目录（用于发现 `.venv` 内 `spctl` 或 `uv run --project`） |
| `OK_SP_DIR` | 可选 | 本地 `ok-sp-plus` 目录路径（零改上游源码，仅作生态协同与只读探测） |
| `SP_OV_CACHE_DIR` | 可选 | OpenVINO 模型编译缓存目录，避免每次冷启动重复编译导致盘点变慢 |
| `SP_GAME_DATA_PATH` | 可选 | 《白银之城》1.0.1 一手解包数据文件或目录路径（供 `plan` 与规则校验使用） |

---

## 三、速通指南

### 1. 0 点击体检（首次接入必跑）

在不触发任何鼠标点击或按键的前提下，验证引擎路径、依赖缓存与游戏窗口护栏（进程名、16:9 比例、UIPI 权限）：

```powershell
# 通过薄转发桩或直接调用 spctl（paths 输出默认已脱敏）
python skills/weicoz-silver-palace/scripts/sp_cli.py paths --json
python skills/weicoz-silver-palace/scripts/sp_cli.py doctor

# 游戏已打开时，执行单帧只读抓取（0 键鼠输入）
spctl inspect --live --snapshot-only
```

### 2. 离线回放与 1.0.1 算账（无需启动游戏）

直接使用已有截图目录进行离线识别回放、性能压测与养成/资源算账：

```powershell
spctl inspect --from-shots "<shots_dir>"
spctl plan --snapshot "<snapshot.json>"
spctl bench --shots-dir "<shots_dir>"
```

### 3. 受控实机只读巡检与状态同步

当需要采集多页面汇总或全量盘点数据时，必须显式传入 `--confirm-readonly-nav` 并限定 `--live-scope`：

```powershell
# 轻量摘要巡检（仅采集关键概览页）
spctl inspect --live --confirm-readonly-nav --live-scope summary

# 全量只读巡检
spctl inspect --live --confirm-readonly-nav --live-scope full

# 预览脱敏后的 STATUS.md 变更（默认即 dry-run，0 文件写入；确认差异后加 --write 落盘）
spctl sync-status --snapshot "<snapshot.json>" --target "<STATUS.md>"

# 预览兑换码校验结果（默认即 dry-run，0 实机输入；显式授权后加 --execute 执行）
spctl redeem --codes "<CODE1>"
```

---

## 四、安全边界（不可违背）

1. **严禁正式主号开高频机械挂机**：工具链定位于只读盘点、离线算账与低频辅助，严禁在正式主号上挂高频循环机械脚本。
2. **默认 dry-run / 0 输入**：所有实机导航与写操作默认不发送键鼠事件、不覆写文件，需用户显式确认后按最小范围执行。
3. **四重窗口门禁 Fail-Closed**：实机采集前强制校验**前台焦点 + 精确进程名 + 16:9 比例 + UIPI 权限一致**，任一项不达标即刻终止。
4. **0 明文 UID 脱敏与外发内存涂黑**：任何文本报告、日志、`STATUS.md` 与外部传输内容不得携带真实 UID；截图外发或归档前必须在内存中涂黑 UID 区域。
5. **1.0.1 一手解包与多源交叉核验**：所有数值计算与攻略结论锚定 1.0.1 一手解包数据，并与官方公告/多源交叉比对。
6. **写操作与攻略方案先过对抗式审查**：正式执行 `redeem`、`sync-status` 落盘或重大养成/配队方案前，必须先经独立只读对抗式审查并获用户确认。

---

## 五、测试与验证方式

```powershell
# 1) 本 Skill 薄转发桩离线单元测试（零第三方依赖，unittest / pytest 均兼容）
python -m unittest skills/weicoz-silver-palace/tests/test_sp_cli.py -v
# 若本机已安装 pytest：
python -m pytest skills/weicoz-silver-palace/tests/test_sp_cli.py -v

# 2) 校验仓库 README.md 分组覆盖（零漏分组）
$env:WEICOZ_SKILLS_REPO = (Get-Location).Path
node skills/weicoz-ask/scripts/ask.mjs --check

# 3) 校验 Skill 元数据与开源卫生（如使用 Git Bash / POSIX 环境）
bash scripts/validate-skills.sh --no-links
```

---

## 六、版本演进摘要

- **v1.0.0**：新建《白银之城》开源薄转发 Skill，提供 `SKILL.md`、`README.md`、纯标准库转发桩 `scripts/sp_cli.py` 与离线测试 `tests/test_sp_cli.py`，同步仓根 `.env.example` 与 `README.md` 索引。
