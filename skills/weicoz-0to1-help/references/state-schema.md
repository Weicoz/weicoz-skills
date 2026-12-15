# 0→1 套件统一状态契约（`0to1/state.yaml`）

`weicoz-0to1-help`（只读）、`weicoz-0to1-scout`（写入选品状态）与 `weicoz-0to1-ship`（写入上线与验证状态）共享唯一路径 `0to1/state.yaml`。

## 标准字段定义

```yaml
schema_version: 1
project_slug: example-tool
stage: N2_LOCKED_UNSHIPPED
active_id: cand-01
acquisition_mode: seo
launched_at: null
paywall_adjustments_used: 0
stranger_paid_orders: 0
visitor_conversion_rate: 0
refund_rate: 0
notes: "one-line status note"
```

| 字段 | 类型 | 允许值与语义 | 写入方 |
| :--- | :--- | :--- | :--- |
| `schema_version` | integer | 固定 `1` | `scout` / `ship` |
| `project_slug` | string | 项目短名（kebab-case） | `scout` |
| `stage` | enum | `N0_NO_IDEA` \| `N1_POOL_OPEN` \| `N2_LOCKED_UNSHIPPED` \| `N3_LIVE_14D_DIAG` \| `N4_GROWTH_SCALE` | `scout` / `ship` |
| `active_id` | string \| null | 唯一锁定推进项 ID；全否决或未锁定时必须为 `null` | `scout` |
| `acquisition_mode` | enum | `seo` \| `social_direct` \| `managed_agent` | `scout` |
| `launched_at` | string \| null | 公网上线日期（`YYYY-MM-DD`），未上线填 `null` | `ship` |
| `paywall_adjustments_used` | integer | 14 天内已用付费墙/定价调整轮次（`0`–`2`） | `ship` |
| `stranger_paid_orders` | integer | 非熟人真实到账订单数 | `ship` |
| `visitor_conversion_rate` | number | 整站访客付费转化率小数（如 `0.015` 表示 `1.5%`） | `ship` |
| `refund_rate` | number | 退款率小数（如 `0.05` 表示 `5%`） | `ship` |

## 节点自动裁决规则（`status.mjs`）

当文件存在时，脚本同时校验真实指标与 `stage` 字段，防止指标已越界但未更新 `stage`：

1. `stranger_paid_orders >= 10` 且 `visitor_conversion_rate >= 0.01` 且 `refund_rate <= 0.10` → 判为 **`N4_GROWTH_SCALE`**。
2. 否则若 `launched_at` 为非空日期 → 判为 **`N3_LIVE_14D_DIAG`**（并计算已上线天数，提示是否超过 Day 14 或 Day 30）。
3. 否则若 `active_id` 非空 → 判为 **`N2_LOCKED_UNSHIPPED`**。
4. 否则若 `0to1/opportunity-pool.md` 存在或 `stage == N1_POOL_OPEN` → 判为 **`N1_POOL_OPEN`**。
5. 其余情况 → **`N0_NO_IDEA`**。
