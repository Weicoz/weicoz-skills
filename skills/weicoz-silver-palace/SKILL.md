---
name: weicoz-silver-palace
version: 1.0.0
description: >-
  《白银之城》（Silver Palace）操作 SOP、安全红线与 sp-ops-engine（spctl）统一薄转发入口。
  全部视觉盘点、1.0.1 离线算账规则、OpenVINO OCR 链路与状态同步实现均维护于独立私有工程仓 sp-ops-engine，并与 ok-script 生态 ok-sp-plus 零改上游源码解耦协同；由 spctl 统一提供 7 个子命令（paths、doctor、inspect、plan、bench、sync-status、redeem）。
  本 Skill 仅保留精炼作业 SOP、6 条不可违背安全红线与纯 Python 标准库薄转发桩 scripts/sp_cli.py（零第三方依赖，原样透传参数、stdio 与退出码）。
  用于处理《白银之城》环境与窗口 0 点击体检、离线截图回放盘点、实机单帧只读抓取与受控只读巡检、基于 1.0.1 一手解包数据的养成/资源算账、基准压测、脱敏 STATUS.md 同步与兑换码校验领取。
---

# 《白银之城》只读盘点、离线算账与操作 SOP（v1.0.0）

全部自动化逻辑、1.0.1 一手规则算账引擎、视觉识别链路与状态同步模块均维护于独立私有工程仓 **`sp-ops-engine`**（统一 CLI：**`spctl`**）。本 Skill 坚持开源薄转发桩架构，仅保留精炼作业 SOP、6 条不可违背安全红线与纯 Python 标准库薄转发桩 [`scripts/sp_cli.py`](./scripts/sp_cli.py)（零第三方依赖）。完整人类手册见 [`README.md`](./README.md)。

## 0. 双仓解耦定位与 `spctl` 能力矩阵

### 架构边界
- **`weicoz-silver-palace`（本开源 Skill）**：仅承担 Agent 作业流程、安全门禁与 `sp_cli.py` 参数/stdio/退出码透明转发，严禁复制 `sp-ops-engine` 业务代码或写入私有路径、凭据、IP 与真实 UID。
- **`sp-ops-engine`（独立私有工程仓，CLI：`spctl`）**：负责秒级只读盘点（离线截图回放 / 实机 0 输入抓取 / 受控只读巡检）、基于 1.0.1 一手解包数据的离线算账、基准压测与脱敏 `STATUS.md` 同步。
- **`ok-sp-plus`（`ok-script` 生态上游）**：**严格零改上游源码**。`sp-ops-engine` 仅按外部目录环境变量（`OK_SP_DIR`）只读引用其运行时能力或配置资产，绝不向 `ok-sp-plus` 源码树打私有补丁。

### `spctl` 7 大子命令能力矩阵

默认直接调用 `spctl <子命令>`；兼容入口 `python skills/weicoz-silver-palace/scripts/sp_cli.py <子命令>` 透传全部参数、stdio 与退出码。实机导航与写状态操作默认只读或 dry-run（0 输入、0 落盘）。

| 子命令（`spctl`） | 交互/副作用级别 | 核心职责 |
| :--- | :--- | :--- |
| `paths` | 纯只读（0 窗口依赖） | 输出 `sp-ops-engine` 生效引擎目录、`ok-sp-plus` 路径、OpenVINO 缓存与 1.0.1 数据源路径（输出默认已脱敏，支持 `--json` / `--json-out`） |
| `doctor` | 0 点击环境体检 | 探测依赖就绪态、`OK_SP_DIR` / `SP_OV_CACHE_DIR` / `SP_GAME_DATA_PATH`、游戏精确进程名、16:9 窗口比例与 UIPI 权限一致性 |
| `inspect` | 三档只读盘点 | 支持三档模式：`--from-shots`（纯离线截图回放）、`--live --snapshot-only`（实机单帧只读抓屏，0 键鼠输入）、`--live --confirm-readonly-nav --live-scope full\|summary`（显式确认后的受控只读导航巡检） |
| `plan` | 纯离线算账 | 基于 1.0.1 一手解包数据与最新盘点快照，离线计算角色养成、资源缺口、体能分配与配队优先级 |
| `bench` | 只读基准压测 | 测量截屏、OpenVINO OCR 与规则解析端到端耗时，验证秒级只读盘点性能与缓存命中 |
| `sync-status` | 写文档（默认 dry-run） | 将严格脱敏后的盘点摘要、养成进度与待办同步至 `STATUS.md`（必填 `--snapshot` 与 `--target`），确认差异后加 `--write` 落盘 |
| `redeem` | 受控动作（默认 dry-run） | 核验兑换码清单（必填 `--codes`）、去重与前置门禁；默认仅预演，显式授权并通过审查后加 `--execute` 执行领取 |

## 1. 环境变量与四级自动发现链（零硬编码）

`scripts/sp_cli.py` 按固定优先级定位 `spctl`（命中即止，防自递归；四级均未命中时向 `stderr` 输出中文安装指引并返回退出码 `127`）：

1. **`SP_CTL_BIN`**：显式指定 `spctl` 可执行文件路径或命令名（若配置了无效路径则 Fail-Closed 直接报错 `127`，不静默回退）
2. **系统 `PATH` 中的 `spctl`**：推荐通过 `uv tool install -e /path/to/sp-ops-engine` 全局安装
3. **`SP_OPS_ENGINE_DIR/.venv/...`**：自动探测 `.venv/Scripts/spctl.exe`（Windows）与 `.venv/bin/spctl`（POSIX）
4. **`uv run --project <SP_OPS_ENGINE_DIR> spctl`**：目录有效且 `PATH` 中存在 `uv` 时的兜底执行方式

全部环境变量模板已同步至仓库根目录 [`.env.example`](../../.env.example)（均为空值占位）：
- **引擎发现**：`SP_CTL_BIN`、`SP_OPS_ENGINE_DIR`
- **生态与加速缓存**：`OK_SP_DIR`（`ok-sp-plus` 根目录，零改源码只读引用）、`SP_OV_CACHE_DIR`（OpenVINO 模型编译缓存目录）
- **规则真源覆盖**：`SP_GAME_DATA_PATH`（1.0.1 一手解包游戏数据路径）

## 2. 常用命令速查

```powershell
# 兼容转发桩写法（与直接调用 spctl 等效）：
# python skills/weicoz-silver-palace/scripts/sp_cli.py <子命令> [参数...]

# 1) 路径核对（输出默认已脱敏）与 0 点击环境/窗口体检
spctl paths --json
spctl doctor

# 2) 三档只读盘点：离线截图回放 / 实机 0 输入单帧抓取 / 受控只读导航巡检
spctl inspect --from-shots "<shots_dir>"
spctl inspect --live --snapshot-only
spctl inspect --live --confirm-readonly-nav --live-scope summary
spctl inspect --live --confirm-readonly-nav --live-scope full

# 3) 1.0.1 离线算账与性能基准
spctl plan --snapshot "<snapshot.json>"
spctl bench --shots-dir "<shots_dir>"

# 4) 脱敏同步 STATUS.md 与兑换码预演（默认即 dry-run；落盘加 --write，实机领取加 --execute）
spctl sync-status --snapshot "<snapshot.json>" --target "<STATUS.md>"
spctl redeem --codes "<CODE1>"
```

> 全量参数与子命令帮助以 `spctl --help` 与 `spctl <subcommand> --help` 为准。

## 3. 不可违背的 6 条安全红线

1. **严禁正式主号开高频机械挂机**：仅允许秒级只读盘点、离线 1.0.1 算账与低频人工主导操作；严禁对正式主号运行无人值守、高频循环机械挂机或自动扫图刷本脚本。
2. **默认 dry-run / 0 输入**：所有实机导航与写状态子命令默认处于只读或 dry-run（0 键鼠输入、0 文件改写）；仅在用户明确传参授权（如 `--confirm-readonly-nav`、`--write`、`--execute`）后按最小范围执行。
3. **前台焦点 + 精确进程名 + 16:9 + UIPI Fail-Closed**：任何实机抓屏或受控导航前，必须同时满足前台焦点命中、精确游戏进程名匹配、标准 16:9 窗口比例及 UIPI 提权权限一致；任一校验失败立刻 Fail-Closed 退出，绝不跨窗盲点。
4. **0 明文 UID 脱敏与外发内存涂黑**：终端输出、日志文件、盘点快照、`STATUS.md` 与任何对外分享载体严禁包含真实游戏 UID；截图在落盘或外发前必须在内存中完成 UID 区域涂黑处理。
5. **1.0.1 一手解包与多源交叉核验**：角色技能、倍率、副本掉落与资源算账必须以 1.0.1 一手解包数据（`SP_GAME_DATA_PATH`）为锚点，并结合官方公告与多个活跃信息源交叉核验，禁用未核实二手口径或过时测试服数值。
6. **写操作/攻略方案先经对抗式审查**：任何涉及账号资源消耗的写操作（含 `redeem` 实机执行、`sync-status` 正式落盘）及配队/抽卡/养成攻略方案，必须先经独立只读对抗式审查收敛 P0/P1 问题并输出确认卡，经用户明确批准后再执行。

## 4. 变更记录

- **v1.0.0**：初始化《白银之城》开源薄转发 Skill，确立与 `sp-ops-engine`（`spctl`）及 `ok-sp-plus`（零改上游源码）的双仓解耦边界、7 大子命令能力矩阵、四级自动发现链与 6 条安全红线，提供纯 Python 标准库薄转发桩 `scripts/sp_cli.py` 与离线单测 `tests/test_sp_cli.py`。
