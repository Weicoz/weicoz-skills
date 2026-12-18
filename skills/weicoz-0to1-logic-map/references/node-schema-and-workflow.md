# 逻辑地图 6 层 9 类 Schema 与建模范式（参考细则）

## 一、`docs/logic-map/map.json` 字段契约

```json
{
  "schema_version": 1,
  "project": "demo-app",
  "updated_at": "2026-12-19",
  "nodes": [
    {
      "id": "CAP-001",
      "type": "CAP",
      "title": "免登录上传并预览结果",
      "summary": "访客无需注册即可跑通首次核心结果预览，付费导出再收钱",
      "files": ["src/app/page.tsx"],
      "depends_on": ["FLOW-001"],
      "rules": ["RULE-001"],
      "tests": ["TEST-001"]
    }
  ]
}
```

### 字段校验规则（由 `scripts/logic_map.mjs validate` 强制执行）

| 字段 | 类型 | 必填 | 约束说明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | number | 是 | 当前固定为 `1` |
| `project` | string | 是 | 非空项目标识 |
| `updated_at` | string | 是 | `YYYY-MM-DD` 日期字符串 |
| `nodes[].id` | string | 是 | 唯一，格式 `^(CAP|PAGE|UI|ACT|FLOW|API|STORE|RULE|TEST)-[0-9]{3,}$`，前缀必须与 `type` 一致 |
| `nodes[].type` | string | 是 | 9 类枚举之一：`CAP` / `PAGE` / `UI` / `ACT` / `FLOW` / `API` / `STORE` / `RULE` / `TEST` |
| `nodes[].title` | string | 是 | 简短人话标题（建议 `<= 40` 字） |
| `nodes[].summary` | string | 是 | 1 句业务/契约语义，严禁粘贴大段代码 |
| `nodes[].files` | string[] | 否 | 相对项目根目录的源码/测试文件路径 |
| `nodes[].depends_on` | string[] | 否 | 引用的上游/下游支撑节点 ID，不得自环或悬空 |
| `nodes[].rules` | string[] | 否 | 关联的不可破坏约束，仅允许指向 `RULE-*` |
| `nodes[].tests` | string[] | 否 | 关联的验收测试节点，仅允许指向 `TEST-*` |

### 覆盖门禁（Coverage Guardrail）

每个高风险执行节点（`CAP`、`ACT`、`FLOW`、`API`）必须满足：`rules.length + tests.length >= 1`。未挂任何约束或测试的节点会在 `validate` 中被标记为 `UNCOVERED_CORE_NODE`。

## 二、0→1 独立站最值得建模的 4 条核心链路

不必把每个纯静态按钮都建节点，重点覆盖**一旦改坏就会丢单、扣错钱或泄露数据**的 4 条主链路：

1. **首屏体验与留存输入链**：`PAGE`（首页）→ `UI`（上传/示例卡）→ `ACT`（触发核心转换）→ `RULE`（登录不丢已传内容 + 免费次数上限）→ `TEST`（核心转换单测）；
2. **收款与 Webhook 发货链**：`UI`（付费墙）→ `ACT`（发起结账）→ `API`（创建 Checkout + Webhook 验签回调）→ `STORE`（订单幂等表与点数账本）→ `RULE`（严禁 `/success` 前端开权 + 5 分钟查单兜底 + 幂等防双扣）→ `TEST`（Webhook 验签与重放测试）；
3. **鉴权与防刷成本熔断链**：`ACT`（发起推理）→ `API`（Turnstile 校验 + 四维限流 + 原子预扣费）→ `STORE`（用量计数器）→ `RULE`（先鉴权预扣费再调外部 API + 单日熔断）→ `TEST`（并发超限拦截测试）；
4. **隐私清理与数据隔离链**：`API`（文件上传与定时清理）→ `STORE`（临时对象存储）→ `RULE`（开发/生产库物理隔离 + 临时文件按承诺周期自动删除）→ `TEST`（删除接口与过期清理测试）。

## 三、3 个常见维护反模式

1. **把所有工具函数都塞进地图**：节点膨胀到上百个后没人维护；控制在一张核心图 **15–45 个节点**，只覆盖跨模块契约与关键业务链路。
2. **只手改 `INDEX.md` 不改 `map.json`**：`INDEX.md` 是脚本派生视图，始终只改 `map.json` 再跑 `render`。
3. **改完代码忘记跑 `impact` 与 `validate`**：建议在项目 Git pre-commit 或 CI 中加入 `node <logic_map.mjs> validate --dir . --strict-exit`。
