# 0→1 套件统一状态契约（`0to1/state.yaml`）

`weicoz-0to1-help`（只读）、`weicoz-0to1-scout`（写入选品与锁定状态）、`weicoz-0to1-ship`（写入上线、验证与止损状态）与 `weicoz-0to1-grow`（只读校验 `N4` 准入）共享唯一路径 **`0to1/state.yaml`**。

## 标准字段定义

```yaml
schema_version: 1
project_slug: example-tool
stage: N2_LOCKED_UNSHIPPED
active_id: cand-01
acquisition_mode: seo
locked_at: 2026-12-15
launched_at: null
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
| `stage` | enum | `N0_NO_IDEA` \| `N1_POOL_OPEN` \| `N2_LOCKED_UNSHIPPED` \| `N3_LIVE_14D_DIAG` \| `N4_GROWTH_SCALE` \| `N5_ARCHIVED` | `scout` / `ship` |
| `active_id` | string \| null | 唯一锁定推进项 ID；全否决、未锁定或已归档时必须为 `null` | `scout` / `ship` |
| `acquisition_mode` | enum | `seo` \| `social_direct` \| `managed_agent` | `scout` |
| `locked_at` | string \| null | 锁定唯一 `active_id` 的 ISO 日期（`YYYY-MM-DD`），用于 30 天锁死计时 | `scout` |
| `launched_at` | string \| null | 公网上线日期（`YYYY-MM-DD`），未上线或归档重置后必须为 `null` | `ship` / `scout` |
| `paywall_adjustments_used` | integer | 14 天内已用付费墙/定价调整轮次（`0`–`2`） | `ship` |
| `stranger_paid_orders` | integer | 非熟人真实到账订单数（非负整数） | `ship` |
| `visitor_conversion_rate` | number \| null | 整站访客付费转化率小数（`[0, 1]`，如 `0.015` 表示 `1.5%`；未统计填 `null`） | `ship` |
| `refund_rate` | number \| null | 退款率小数（`[0, 1]`，如 `0.05` 表示 `5%`；未统计填 `null`，不可留空冒充 `0`） | `ship` |
| `last_archived_id` | string \| null | 最近一次 Day 30 止损归档的旧 `active_id`（可选） | `ship` |
| `last_archived_at` | string \| null | 最近一次止损归档日期（`YYYY-MM-DD`，可选） | `ship` |
| `notes` | string \| null | 一行人工备注（可选，支持引号内文字） | `scout` / `ship` |

> YAML 书写提醒：`status.mjs` 会剥离引号外的行内 `#` 注释；字符串值含 `#` 或冒号时请用双引号包裹。

## Day 30 止损归档与重置协议

若上线满 30 天仍未同时达标（`stranger_paid_orders >= 10`、`visitor_conversion_rate >= 0.01`、`refund_rate <= 0.10`）：

1. 复制当前 `0to1/state.yaml` 与 `0to1/ship-card.md` 到 `0to1/archive/<active_id>-<YYYY-MM-DD>.yaml`（与 `.md`）留档复盘；
2. 原地更新 `0to1/state.yaml`：
   - 置 `stage: N5_ARCHIVED`、`last_archived_id: <旧 active_id>`、`last_archived_at: <今日 YYYY-MM-DD>`；
   - 重置 `active_id: null`、`locked_at: null`、`launched_at: null`、`paywall_adjustments_used: 0`、`stranger_paid_orders: 0`、`visitor_conversion_rate: null`、`refund_rate: null`；
3. 当 `weicoz-0to1-scout` 锁定下一轮新标的时，写入新 `active_id`、`locked_at`、`stage: N2_LOCKED_UNSHIPPED`，并确保上述上线/订单字段均为初始值。

## 节点自动裁决规则（`status.mjs`）

脚本按以下顺序同时核验真实指标与 `stage` 字段；若 `stage` 与指标推导冲突，除 `N5_ARCHIVED` 正常过渡到 `N1_POOL_OPEN` 外，均会输出显式漂移警告：

1. 若 `stage == N5_ARCHIVED` → 直接判为 **`N1_POOL_OPEN`**（标明上一标的已止损归档，不卡死在 `N3`），提示回 `weicoz-0to1-scout` 启动下一轮。
2. 否则若 `active_id` 非空、`launched_at` 为合法 `YYYY-MM-DD`、且三项指标均显式存在并满足 `stranger_paid_orders >= 10`、`visitor_conversion_rate >= 0.01`、`refund_rate <= 0.10` → 判为 **`N4_GROWTH_SCALE`**（支持早于 Day 30 提前达标毕业），主推荐 **`weicoz-0to1-grow`**。
3. 否则若 `launched_at` 为合法 `YYYY-MM-DD` → 判为 **`N3_LIVE_14D_DIAG`**（计算上线天数，触发 Day 14 / Day 30 与调价超限警告），主推荐 **`weicoz-0to1-ship`**。
4. 否则若 `active_id` 非空 → 判为 **`N2_LOCKED_UNSHIPPED`**（按 `locked_at` 计算 30 天锁死剩余天数），主推荐 **`weicoz-0to1-ship`**。
5. 否则若 `0to1/opportunity-pool.md` 存在或 `stage == N1_POOL_OPEN` → 判为 **`N1_POOL_OPEN`**，主推荐 **`weicoz-0to1-scout`**。
6. 其余情况（无 `0to1/state.yaml` 或 `state.yaml` 中 `active_id` 为空且无机会池）→ 判为 **`N0_NO_IDEA`**，主推荐 **`weicoz-0to1-scout`**（若误存 `.0to1/state.json` 会额外报警）。
