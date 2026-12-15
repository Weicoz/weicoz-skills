# 0→1 套件统一状态契约（`0to1/state.yaml`）

`weicoz-0to1-help`（只读）、`weicoz-0to1-scout`（写入选品与锁定状态）、`weicoz-0to1-ship`（写入上线、验证、毕业与止损状态）与 `weicoz-0to1-grow`（只读校验 `N4` 准入与风险门禁）共享唯一路径 **`0to1/state.yaml`**。

## 标准字段定义

```yaml
schema_version: 1
project_slug: example-tool
stage: N2_LOCKED_UNSHIPPED
active_id: "cand-01"
acquisition_mode: seo
locked_at: 2026-12-15
launched_at: null
graduated_at: null
paywall_adjustments_used: 0
stranger_paid_orders: 0
visitor_conversion_rate: null
refund_rate: null
last_archived_id: null
last_archived_at: null
notes: "one-line status note"
```

| 字段 | 类型 | 允许值与语义 | 写入方 |
| :--- | :--- | :--- | :--- |
| `schema_version` | integer | 固定 `1` | `scout` / `ship` |
| `project_slug` | string | 项目短名（kebab-case） | `scout` |
| `stage` | enum | `N0_NO_IDEA` \| `N1_POOL_OPEN` \| `N2_LOCKED_UNSHIPPED` \| `N3_LIVE_14D_DIAG` \| `N4_GROWTH_SCALE` \| `N4_DEGRADED` \| `N5_ARCHIVED` | `scout` / `ship` |
| `active_id` | string \| null | 唯一锁定推进项 ID（建议引号包裹）；全否决、未锁定或已归档时必须为 `null` | `scout` / `ship` |
| `acquisition_mode` | enum | `seo` \| `social_direct` \| `managed_agent` | `scout` |
| `locked_at` | string \| null | 锁定唯一 `active_id` 的过往/当日 ISO 日期（`YYYY-MM-DD`），用于 30 天锁死计时 | `scout` |
| `launched_at` | string \| null | 公网上线日期（`YYYY-MM-DD`，不得为未来日期），未上线或归档重置后必须为 `null` | `ship` / `scout` |
| `graduated_at` | string \| null | 首次同时达标进入 `N4_GROWTH_SCALE` 的日期（`YYYY-MM-DD`）；写入后即使后续指标回落也转入 `N4_DEGRADED` 止血，禁止误走 Day 30 归档 | `ship` |
| `paywall_adjustments_used` | integer | 14 天内已用付费墙/定价调整轮次（`0`–`2`） | `ship` |
| `stranger_paid_orders` | integer | 非熟人真实到账订单数（非负整数） | `ship` |
| `visitor_conversion_rate` | number \| null | 整站访客付费转化率小数（`[0, 1]`，如 `0.015` 表示 `1.5%`；未统计填 `null`） | `ship` |
| `refund_rate` | number \| null | 退款率小数（`[0, 1]`，如 `0.05` 表示 `5%`；未统计填 `null`，不可留空冒充 `0`） | `ship` |
| `last_archived_id` | string \| null | 最近一次止损归档的旧 `active_id`（可选） | `ship` |
| `last_archived_at` | string \| null | 最近一次止损归档日期（`YYYY-MM-DD`，可选） | `ship` |
| `notes` | string \| null | 一行人工备注（可选，含 `#` 或冒号请加引号） | `scout` / `ship` |

> YAML 书写提醒：三套脚本均剥离引号外行内 `#` 注释，自动兼容纯数字 `active_id` 为字符串，并拒绝未来日期（晚于当日按无效并报警）。

## 归档重置与多产品目录协议

### 1. Day 30 止损（或 N2 锁定满 30 天仍未上线）归档与重置

若上线满 30 天未同时达标，或 `N2` 锁定满 30 天仍未上线：
1. 复制当前 `0to1/state.yaml` 与 `0to1/ship-card.md` 到 `0to1/archive/<active_id>-<YYYY-MM-DD>.yaml`（与 `.md`）留档；
2. 原地更新 `0to1/state.yaml`：置 `stage: N5_ARCHIVED`、`last_archived_id`、`last_archived_at`，并**必须清空** `active_id: null`、`locked_at: null`、`launched_at: null`、`graduated_at: null`、`paywall_adjustments_used: 0`、`stranger_paid_orders: 0`、`visitor_conversion_rate: null`、`refund_rate: null`；
3. 若设置了 `WEICOZ_0TO1_REGISTRY`，从该索引文件移除已归档项目目录；
4. **`N5_ARCHIVED` 仅在 `active_id`、`locked_at`、`launched_at` 均已清空时生效**，防止漏改 `stage` 击穿单标的锁。

### 2. 矩阵复制（产品 #2）独立目录协议

- 每个项目目录的 `0to1/state.yaml` 仅承载 **1 个**产品；
- 产品 #1 达 `N4_GROWTH_SCALE` 且通过 `growth_gate.mjs` 矩阵就绪门禁后，启动产品 #2 **必须在新的独立项目目录**新建 `0to1/state.yaml`，严禁在产品 #1 目录原地运行 `scout` 覆盖状态；
- `weicoz-0to1-scout` 锁定新标的时，若环境设置了 `WEICOZ_0TO1_REGISTRY`，同步将当前项目路径追加至该索引文件。

## 节点自动裁决规则（`status.mjs`）

脚本按以下顺序同时核验真实字段与 `stage`，字段与 `stage` 不一致时自动报警：

1. 若 `stage == N5_ARCHIVED` 且 `active_id` / `locked_at` / `launched_at` 均为空 → 判为 **`N1_POOL_OPEN`**（上一标的已归档），主推荐 **`weicoz-0to1-scout`**。
2. 否则若 `active_id` 非空、`launched_at` 为合法过往/当日日期，且显式三指标满足 `orders >= 10`、`conv >= 0.01`、`refund <= 0.10` → 判为 **`N4_GROWTH_SCALE`**，主推荐 **`weicoz-0to1-grow`**。
3. 否则若 `active_id` 非空、`launched_at` 合法且 `graduated_at` 合法（已毕业产品指标回落）→ 判为 **`N4_DEGRADED`**（严禁触发 Day 30 归档），主推荐 **`weicoz-0to1-grow`**。
4. 否则若 `launched_at` 为合法过往/当日日期 → 判为 **`N3_LIVE_14D_DIAG`**，主推荐 **`weicoz-0to1-ship`**。
5. 否则若 `active_id` 非空 → 判为 **`N2_LOCKED_UNSHIPPED`**（满 30 天仍未上线输出归档止损告警），主推荐 **`weicoz-0to1-ship`**。
6. 否则若 `0to1/opportunity-pool.md` 存在或 `stage == N1_POOL_OPEN` → 判为 **`N1_POOL_OPEN`**，主推荐 **`weicoz-0to1-scout`**。
7. 其余情况 → 判为 **`N0_NO_IDEA`**，主推荐 **`weicoz-0to1-scout`**（若误存 `.0to1/state.json` 显式报警）。
