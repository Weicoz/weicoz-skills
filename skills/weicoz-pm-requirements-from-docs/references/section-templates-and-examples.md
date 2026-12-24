# PM 需求文档骨架与 1–10 节模板示例

撰写 PM 需求简版或客户版需求文档各章节时，按需读取本文档获取标准标题骨架、表格列格式、公式写法、ASCII 闭环与流程图样式、分阶段报价表及 PM 判断示例。

## 1. Required Document Structure

Use this structure unless user asks otherwise (客户版标题改为 `# [项目名] 需求文档`、正文首行标“客户版”，删去第 8 节待确认重点、第 9 节报价工期与第 10 节 PM 判断；获准保留的未知项改置文末 `## 方案确认项`):

```markdown
# [项目名] PM 需求简版

日期：[YYYY-MM-DD]

来源：
- [文件 1]
- [文件 2]

## 1. 项目一句话

## 2. 行业名词解释

## 3. 商业模式与玩法

## 4. 身份与升级规则

## 5. 奖励与结算

## 6. 核心业务流程

## 7. 产品功能范围

## 8. 待确认重点

## 9. 报价与工期预估

## 10. PM 判断
```

If no quote requested, omit section 9 and renumber `PM 判断`.

## 2. Section Guidance (Sections 1–10)

### 1. 项目一句话
Explain in 1–2 short paragraphs: what system is built, how user spends money, how user receives value, what internal unit/asset tracks reward.

```markdown
这是一个“卖 AI 智能盒 + 推广拉新 + 优惠券循环交易 + 积分奖励 + 代理分润”的业务系统。
```

### 2. 行业名词解释
Use a compact table containing only terms needed for later sections (e.g., 平台积分/福豆/金豆、优惠券/进货券、委托代售、平台回购、双轨/链动/滑落、左区/右区、见点奖、级差分润、分红池、分红权、出局).

### 3. 商业模式与玩法
Explain what platform sells, why user buys, how loop continues, where platform/user value comes from, with one ASCII closed-loop diagram:

```text
用户购买产品
  -> 获得权益/券/积分
  -> 继续提货/转卖/回购
  -> 新订单产生新权益
  -> 奖励和结算进入积分账户
```

### 4. 身份与升级规则
Include identity table, obtain conditions, upgrade conditions, and special conditions (real-name verification, address granularity, permanent referral binding, admin manual adjustment, frozen account restrictions, history recalculation question):

```markdown
| 身份 | 获得条件 | 分润比例 | 权益 |
| --- | --- | ---: | --- |
```

### 5. 奖励与结算
Include both summary table and formula table:

```markdown
| 奖励 | 谁拿 | 条件 | 金额 / 比例 | 结算 |
| --- | --- | --- | --- | --- |
```

```markdown
| 奖励 | 公式 | 说明 |
| --- | --- | --- |
```

Formula checklist: direct referral reward, point/view/node reward, agent differential commission, daily device/computing/income split, resale/consignment reward, platform buyback reward, dividend pool inflow, dividend distribution, dividend-right exit, withdrawal deductions, actual payout.

Example formulas (if source lacks details, write “需确认” in 内部版 / return to question loop in 客户版; never invent exact math):

```text
直推奖 = 订单金额 x 直推比例
代理分润 = 订单金额 x (当前代理比例 - 下级已享比例)
算力分润 = 设备数 x 单台日收益 x 身份分润比例
当日入池 = 当日新增订单总额 x 入池比例 + 当日提现总额 x 提现入池比例
实际到账 = 提现金额 x 到账本金比例 x 扣税后比例
```

### 6. 核心业务流程
Use 2–5 short ASCII flows covering main chains (registration/referral, purchase & benefit issuance, positioning/chain/tree, coupon/resale/buyback loop, dividend, device binding/income, withdrawal):

```text
用户下单
  -> 支付成功
  -> 订单完成
  -> 发放权益
  -> 触发奖励/结算
```

Hard rules:
- Any deliverable that is a `需求文档` must contain at least one explicit ASCII business flow in the main body.
- Do not replace ASCII flows with screenshots, Mermaid, or prose-only paragraphs unless explicitly requested.

### 7. 产品功能范围
Keep as grouped bullets (用户端 / 后台 / 结算财务 / 风控 / 设备硬件 if relevant), not exhaustive page inventories.

### 8. 待确认重点（仅内部版）
Always include in 内部版; customer docs often conflict:

```markdown
| 问题 | 文档冲突 / 不清楚点 | PM 需确认 |
| --- | --- | --- |
```

Common open questions: reward base amount (original vs paid), infinite coupon loop, history recalculation after admin edit, missing level/area fallback, frozen vs withdrawable display, settlement timing, hardware API dependency, legal/compliance concerns.

### 9. 报价与工期预估（仅明确要求或销售交接的内部版）
Use phased estimates with explicit scope assumptions:

```markdown
| 阶段 | 范围 | 工期 | 报价 |
| --- | --- | ---: | ---: |
| MVP 基础版 | [small scope] | 6-8 周 | 8-12 万 |
| 核心玩法版 | [reward/core flow] | 10-12 周 | 15-22 万 |
| 完整运营版 | [full matching/dividend/risk] | 14-18 周 | 25-38 万 |
```

State assumptions: includes user app/mini-program, admin, backend, database, basic deployment; excludes hardware R&D, protocol development, legal review, payment license handling; hardware/third-party API uncertainty adds time/cost.

### 10. PM 判断（仅内部版）
State what the system really is, what rules must be confirmed before dev, what to build first, and what to postpone:

```markdown
这不是普通商城。核心不是页面，而是规则闭环：身份怎么来、奖励谁拿、积分怎么进出、权益什么时候失效、后台调整后历史账怎么算。
```
