# 《第七史诗》全账号 378+ 神器同步配置与四级强化 / 知识罐红线 SOP

本规范定义 378+ 全账号神器同步配置（`artifacts_plan.json`）的代码门禁入口、四级强化与知识罐（Bottle of Knowledge）决策红线，以及阶梯 EXP / 金币核算口径。

---

## 一、可执行 CLI 门禁入口与只读 Rule-ID 映射

378+ 神器配置中的全局实例唯一（0 ID 冲突）、100% 职业约束、现役锁定 PvE 神器零拆动、Tier S0 免费同名吃卡四条件与不溢出、一手 69 件神器机制（每 `+3` 级跳 1 阶、有效暴率折算、0% 触发死神器与全队减伤同池重叠）均已固化为确定性代码门禁，交付前统一运行：

```powershell
# 1) 配装 15 项机审联动一手神器机制与有效暴率折算
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --artifacts-plan "<artifacts_plan.json>" --out-html "<review.html>" --strict-exit

# 2) 全目录统一收尾门禁（含 L2 白字对称、L3 神器机制/S0 互锁/PvE16 锁与回执签发）
e7ctl post-gate --tier fast --plan-dir "<plan_dir>" --strict-exit

# 3) 离线只读核账（校验神器卸装费、S0 胚与 EXP/金币预算）
e7ctl ledger-audit --raw "<raw.json>" --plan "<plan.json>" --artifacts-plan "<artifacts_plan.json>" --strict-exit
```

<!-- rule-index: readonly -->
| Rule ID | 触发阶段 | 级别 | 门禁命令 |
| :--- | :--- | :---: | :--- |
| `POST-E7-002` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-004` | `pre_handoff` | P1 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-006` | `post_live_apply` | P0 | `e7ctl post-gate --manifest <m> --pre-raw <pre> --post-raw <post> --strict-exit` |

---

## 二、四级神器强化与知识罐（Bottle of Knowledge）决策红线

神器突破与强化严格划分为 **Tier S0 / Tier S1 / Tier A / Tier B** 四级，按顺位执行：

### 1. Tier S0：0 知识罐免费同名吃卡

- **未强化闲置同名副卡（`+0`、改前改后均未穿戴、官方 `code` 相同）**：由 `e7ctl ledger-audit` 与 `e7ctl post-gate --plan-dir` 自动校验筛选并守卫零交集与不溢出。
<!-- human-gate: POST-E7-025 已强化副卡必须人工逐件裁决 -->
- **已强化副卡（`>= +1`）人工裁决红线**：绝不自动列入免费吃卡清单；必须单独隔离至「已强化副卡人工确认表」（标明等级、已投入经验与潜在二号机价值），由用户逐件拍板。

### 2. Tier S1：知识罐核心质变（C 类人工专属决策）

<!-- human-gate: POST-E7-025 知识罐默认0消耗由用户亲自安排 -->
- **默认先不动（0 消耗基线），全部由用户（号主）亲自安排**：默认不编入必做执行清单、绝不自动执行；仅在用户主动指定或明确授权评估时，按以下 4 条口径提供 **「默认不动 / 保守档 / 进阶档」** 只读参考：
  1. **核验一手获取标签**：从 `CeciliaBot` / STOVE 原文核实 `Collab`（联动）/ `Limited`（限定）/ `Covenant`（常驻），严禁凭搜索 AI 二手摘要猜测； <!-- human-gate: POST-E7-026 一手限定标签核验 -->
  2. **仅限联动或限定 5★ 神器**：常驻圣约 5★ 可经粉末轮换/歪卡自然补齐，绝不消耗知识罐；
  3. **All-or-Nothing 一步拉 `+30`**：优先投向清零关键触发 RNG 断档的质变专武，严禁拆散喂成 `+18/+21/+24` 半成品；
  4. **常备机动底线 `>= 2` 罐**：无论需求多紧迫，始终保留至少 2 罐机动储备。

### 3. Tier A：常规强化石拉满现有上限（不动知识罐）

- 已具备足够突破上限（`+15/+18/+24/+30`）的主力在身神器，仅消耗神器强化石/低星狗粮按实战增益排序拉至现有上限，不动知识罐。

### 4. Tier B：明确避坑红线

1. **任何常驻圣约 5★ 神器**：永久禁砸知识罐。
2. **零技能成长型神器**：`+0` 与 `+30` 被动核心数值完全相同（强化仅加少量白字）的神器，严禁砸罐、严禁抢占高优神器强化石。

---

## 三、神器强化剩余 EXP 与金币精准核算口径（业务真值参考）

具体计算由 `e7ctl ledger-audit` 自动完成，口径如下：

1. **精确阶梯经验模型**：以 5★ 阶梯累积经验表 `ARTIFACT_5STAR_CUM_EXP`（`+0..+30`）乘稀有度系数 `ARTIFACT_EXP_RARITY_SCALE`（5★/4★/3★）扣除当前等级与级内经验求精确 `rem_exp`。
2. **满上限大成功溢出经验保守口径**：预算一律按不预支未确认溢出经验的保守值计提，防止实机喂石断粮，同时在明细表透明展示可继承溢出经验参考值。
3. **保守金币费率**：统一按 **`9.6` 金币 / EXP** 计算 `artifact_enhance_gold = ceil(rem_exp * 9.6)`，汇总入全账号金币总账（见 [`cost-materials-ledger-sop.md`](./cost-materials-ledger-sop.md)）。
