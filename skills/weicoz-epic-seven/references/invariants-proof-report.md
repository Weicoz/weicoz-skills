# weicoz-epic-seven 隐式不变量形式化验证与对抗证明报告（I1–I14）

- **生成时间 (UTC)**：`2026-12-08T02:14:25Z`  
- **规则版本**：`v2.2`（基线 `Origin-2026.12`）  
- **验证预算**：`trials=50000`，`seed=20261208`，总耗时 `2.92s`

## 1. 不变量总览矩阵

| ID | 不变量 | 验证方法 | 试次数 | 修复前 | 修复后 | 结论摘要 |
| :--- | :--- | :--- | ---: | :--- | :--- | :--- |
| **I1** | calc_gs / est_ingame_es 副词条单调不减性 | 代数证明 + 边界穷举 + 随机模糊 | 6205 | `PROVED` | `PROVED` | 全权重/除数严格为正，锚点双维非递减，完成 990 组全词条×等级×阶段极值边界穷举与 5215 次随机模糊。 |
| **I2** | 速度副词条 +1 判定单调不退化为 ❌止损 | 对抗边界穷举 + 随机模糊 | 3073 | `PROVED` | `PROVED` | 覆盖 spd=3->4/11->12/16->17、rolls=None vs 显式 rolls、+15 高变换潜能边缘与右三固值全阶段共 900 组对抗边界及 2173 次随机模糊。 |
| **I3** | Lv85+15 重铸非退化性 (reforged_gs/es/spd >= 原值) | 代数证明 + 边界穷举 + 随机模糊 | 5484 | `PROVED` | `PROVED` | reforge_lv90_gains 全表非负且随跳数非递减、主属锚点 27.5>=25.0；完成 269 组 11词条×1..6跳及不可重铸恒等穷举与 5215 次随机模糊。 |
| **I4** | 变换石合法性（主/副唯一、部位禁区、速度/核心保护、6部位×1..6跳） | 全空间边界穷举 + 随机模糊 | 3037 | `PROVED` | `PROVED` | 穷举全 6 部位 × rolls 1..6 × Lv85/88/90 × +9/+12/+15 × allow_speed_target × modified(速度/核心/固值) 共 864 组并叠加 2173 次随机模糊。 |
| **I5** | 变换石收益数值精确自洽且有限 | 随机模糊 | 2173 | `PROVED` | `PROVED` | eff_gain == round(post_eff - pre_eff, 1) 且 post_total == round(pre_total + net_delta, 1)，全部数值均为有限浮点。 |
| **I6** | 止损结论与变换石推荐/高潜能严格互斥 | 随机模糊 | 2607 | `PROVED` | `PROVED` | evaluate_piece 出口门禁对全部 ❌ 判定强制置 recommended=False 且 high_mod_potential=False。 |
| **I7** | 规则真源全维度代数单调性（账号三档/轨道A/B/变换石双表） | 代数穷举 | 130 | `PROVED` | `PROVED` | 全量穷举校验 gear_rules.json 共 130 项跨档位/跨阶段/跨跳数单调约束。 |
| **I8** | 快速选择清包安全子集不变量 (quick-select ∩ (🔥|✅|⚠️) == ∅) | 分层对抗模糊 + 6 类归因与最小反例缩减 | 13578 | `COUNTEREXAMPLE FOUND` | `COUNTEREXAMPLE FOUND` | 在 early/mid_late/endgame 及默认/normal/abundant 库存画像下共测 13578 件 Lv85+0 装；epic_known_normal_abundant 冲突=0，可修复代码缺陷类=0，原生 UI 结构限制类=4。 |
| **I9** | 锁定装 (locked/l) 永不进入淘汰/出售清单 | 批量审计模糊 | 2100 | `PROVED` | `PROVED` | 执行 21 批次 × 100 件完整背包审计；is_locked 同时识别 locked 与 l，所有淘汰分支均先分流至 *_locked_skipped。 |
| **I10** | 未知新套装保护单调性（普通套 -> 未知套绝不变严） | 随机模糊 | 2173 | `PROVED` | `PROVED` | 未知新套自动归类 scarcity='unknown'，享稀缺宽容且经 _protect_unknown 拦截全部 ❌ 结论。 |
| **I11** | 强化阶段连续性（绿灯装获满跳有效词条升级不跌穿止损） | 代数最坏跃迁穷举 + 随机模糊 | 2224 | `COUNTEREXAMPLE FOUND` | `PROVED` | 完成 51 组全 (rank,lv,enh,stage) 代数跃迁差值核验与 2173 次随机模糊；全部相邻 3 级跃迁均满足 min_gain >= req_jump。 |
| **I12** | 黄金夹具 (47条) 与实盘全量装备回归零偏移 | 确定性回归 | 1944 | `PROVED` | `PROVED` | 逐条核验 47 条 golden_cases.json 全部通过；实盘 1897 件语义/数值零偏移（diff=0；原版无序 set 同分平局确定化 36 件，I11 阈值文案更新 1 件）。 |
| **I13** | 协同单调性（+0 红装 0 固值同分移除协同绝不从 ❌ 升级为 ⚠️/✅） | 配对同分边界穷举 + 随机模糊 | 3056 | `COUNTEREXAMPLE FOUND` | `PROVED` | 构造 3056 组同等级/同套装/同部位/同ES/同速的 (有协同, 无协同) +0 0固值红装对，校验移除协同绝不提升判定等级。 |
| **I14** | 变换石库存保留底线不变量 (remaining >= min_reserve) | 非空洞双向探测 + 单件边界 + 批量竞争模糊 | 863 | `SKIPPED` | `PROVED` | 双向实测支持键结构 ['tuple', 'colon', 'stat_only']，覆盖 int/dict/默认规则底线共 863 次（放行 339 次、触底拦截 99 次），零破底线且入参无篡改。 |

## 2. I8 快速选择冲突桶修复前后对比

| 冲突类别 | 属性 | 修复前命中 | 修复后命中 | 说明 |
| :--- | :--- | ---: | ---: | :--- |
| `epic_known_normal_abundant` | 可修复代码缺陷 | 0 | 0 | 已知普通/充裕套 Lv85+0 红装误伤（严重度 P0：必须为 0） |
| `epic_scarce_low_es_step11` | 可修复代码缺陷 | 14 | 0 | 稀缺套 Lv85+0 无协同低分红装 Step 11 提前放行（可修复代码缺陷） |
| `epic_scarce_tol_edge` | 原生 UI 结构限制 | 16 | 10 | 稀缺套 +0 1.0 ES 容差边缘（early 23.0–23.9 / endgame 25.0–25.9，原生 UI 无套装过滤） |
| `heroic_green_overlap` | 原生 UI 结构限制 | 124 | 128 | 紫装 +0 绿灯线 (21/22/23) 与原生单一分数滑块 (24/24/26) 重叠（原生 UI 结构限制） |
| `endgame_heroic_wh_3spd` | 原生 UI 结构限制 | 46 | 47 | 大后期紫武/头 3 速赌速（Track B heroic_wh_min_spd=3 vs endgame heroic_spd=4） |
| `unknown_future_set` | 原生 UI 结构限制 | 284 | 322 | 未知新套装保护（原生 UI 缺乏未知套装排除项） |

## 3. 详细证明与最小缩减反例

### I1. calc_gs / est_ingame_es 副词条单调不减性 — `PROVED`

- **方法**：代数证明 + 边界穷举 + 随机模糊（试次数 `6205`）
- **证明 / 覆盖**：全权重/除数严格为正，锚点双维非递减，完成 990 组全词条×等级×阶段极值边界穷举与 5215 次随机模糊。

### I2. 速度副词条 +1 判定单调不退化为 ❌止损 — `PROVED`

- **方法**：对抗边界穷举 + 随机模糊（试次数 `3073`）
- **证明 / 覆盖**：覆盖 spd=3->4/11->12/16->17、rolls=None vs 显式 rolls、+15 高变换潜能边缘与右三固值全阶段共 900 组对抗边界及 2173 次随机模糊。

### I3. Lv85+15 重铸非退化性 (reforged_gs/es/spd >= 原值) — `PROVED`

- **方法**：代数证明 + 边界穷举 + 随机模糊（试次数 `5484`）
- **证明 / 覆盖**：reforge_lv90_gains 全表非负且随跳数非递减、主属锚点 27.5>=25.0；完成 269 组 11词条×1..6跳及不可重铸恒等穷举与 5215 次随机模糊。

### I4. 变换石合法性（主/副唯一、部位禁区、速度/核心保护、6部位×1..6跳） — `PROVED`

- **方法**：全空间边界穷举 + 随机模糊（试次数 `3037`）
- **证明 / 覆盖**：穷举全 6 部位 × rolls 1..6 × Lv85/88/90 × +9/+12/+15 × allow_speed_target × modified(速度/核心/固值) 共 864 组并叠加 2173 次随机模糊。

### I5. 变换石收益数值精确自洽且有限 — `PROVED`

- **方法**：随机模糊（试次数 `2173`）
- **证明 / 覆盖**：eff_gain == round(post_eff - pre_eff, 1) 且 post_total == round(pre_total + net_delta, 1)，全部数值均为有限浮点。

### I6. 止损结论与变换石推荐/高潜能严格互斥 — `PROVED`

- **方法**：随机模糊（试次数 `2607`）
- **证明 / 覆盖**：evaluate_piece 出口门禁对全部 ❌ 判定强制置 recommended=False 且 high_mod_potential=False。

### I7. 规则真源全维度代数单调性（账号三档/轨道A/B/变换石双表） — `PROVED`

- **方法**：代数穷举（试次数 `130`）
- **证明 / 覆盖**：全量穷举校验 gear_rules.json 共 130 项跨档位/跨阶段/跨跳数单调约束。

### I8. 快速选择清包安全子集不变量 (quick-select ∩ (🔥|✅|⚠️) == ∅) — `COUNTEREXAMPLE FOUND`

- **方法**：分层对抗模糊 + 6 类归因与最小反例缩减（试次数 `13578`）
- **证明 / 覆盖**：在 early/mid_late/endgame 及默认/normal/abundant 库存画像下共测 13578 件 Lv85+0 装；epic_known_normal_abundant 冲突=0，可修复代码缺陷类=0，原生 UI 结构限制类=4。

| 类别 | 性质 | 命中次数 | 涉及档位 | 说明 |
| :--- | :--- | ---: | :--- | :--- |
| `epic_scarce_tol_edge` | 原生 UI 限制 | 10 | early, endgame | 稀缺套 +0 1.0 ES 容差边缘（early 23.0–23.9 / endgame 25.0–25.9，原生 UI 无套装过滤） |
| `heroic_green_overlap` | 原生 UI 限制 | 128 | early, endgame, mid_late | 紫装 +0 绿灯线 (21/22/23) 与原生单一分数滑块 (24/24/26) 重叠（原生 UI 结构限制） |
| `endgame_heroic_wh_3spd` | 原生 UI 限制 | 47 | endgame | 大后期紫武/头 3 速赌速（Track B heroic_wh_min_spd=3 vs endgame heroic_spd=4） |
| `unknown_future_set` | 原生 UI 限制 | 322 | early, endgame, mid_late | 未知新套装保护（原生 UI 缺乏未知套装排除项） |

#### I8 最小反例：`epic_scarce_tol_edge`

```json
{
  "stage": "early",
  "profile_mode": "default",
  "auto_arrange": {
    "max_score": 24,
    "heroic_spd": 3,
    "epic_spd": 3
  },
  "es": 23.7,
  "spd": 2,
  "scarcity": "scarce",
  "verdict": "⚠️稀缺套人工确认(估ES=23.7，距+0黄线24.0差<=1.0分，稀缺保护)",
  "item": {
    "level": 85,
    "rank": "Epic",
    "enhance": 0,
    "set": "ReversalSet",
    "gear": "Weapon",
    "main": {
      "type": "Attack",
      "value": 525
    },
    "substats": [
      {
        "type": "CriticalHitDamagePercent",
        "value": 5,
        "rolls": 1
      },
      {
        "type": "HealthPercent",
        "value": 6,
        "rolls": 1
      },
      {
        "type": "AttackPercent",
        "value": 4,
        "rolls": 1
      },
      {
        "type": "Speed",
        "value": 2,
        "rolls": 1
      }
    ]
  }
}
```

#### I8 最小反例：`heroic_green_overlap`

```json
{
  "stage": "early",
  "profile_mode": "default",
  "auto_arrange": {
    "max_score": 24,
    "heroic_spd": 3,
    "epic_spd": 3
  },
  "es": 20.0,
  "spd": 0,
  "scarcity": "scarce",
  "verdict": "⚠️稀缺套人工确认(估ES=20.0，距+0黄线21.0差<=1.0分，稀缺保护)",
  "item": {
    "level": 85,
    "rank": "Heroic",
    "enhance": 0,
    "set": "ReversalSet",
    "gear": "Boots",
    "main": {
      "type": "DefensePercent",
      "value": 65
    },
    "substats": [
      {
        "type": "AttackPercent",
        "value": 4,
        "rolls": 1
      },
      {
        "type": "HealthPercent",
        "value": 8,
        "rolls": 1
      },
      {
        "type": "EffectResistancePercent",
        "value": 4,
        "rolls": 1
      }
    ]
  }
}
```

#### I8 最小反例：`endgame_heroic_wh_3spd`

```json
{
  "stage": "endgame",
  "profile_mode": "default",
  "auto_arrange": {
    "max_score": 26,
    "heroic_spd": 4,
    "epic_spd": 3
  },
  "es": 16.9,
  "spd": 3,
  "scarcity": "scarce",
  "verdict": "🔥赌速达标(紫装武/头当前3速 >= +0红线3速，试+3)，优先继续强化",
  "item": {
    "level": 85,
    "rank": "Heroic",
    "enhance": 0,
    "set": "RevengeSet",
    "gear": "Helmet",
    "main": {
      "type": "Health",
      "value": 525
    },
    "substats": [
      {
        "type": "Defense",
        "value": 25,
        "rolls": 1
      },
      {
        "type": "Speed",
        "value": 3,
        "rolls": 1
      },
      {
        "type": "Attack",
        "value": 30,
        "rolls": 1
      }
    ]
  }
}
```

#### I8 最小反例：`unknown_future_set`

```json
{
  "stage": "early",
  "profile_mode": "default",
  "auto_arrange": {
    "max_score": 24,
    "heroic_spd": 3,
    "epic_spd": 3
  },
  "es": 16.0,
  "spd": 0,
  "scarcity": "unknown",
  "verdict": "⚠️未知新套装保护(未知新套装:FutureQuantumSet(请核对版本更新)，绝不误杀，请人工复核；原判:❌止损(右三件固值主属且未达赌速线，建议萃取))",
  "item": {
    "level": 85,
    "rank": "Heroic",
    "enhance": 0,
    "set": "FutureQuantumSet",
    "gear": "Boots",
    "main": {
      "type": "Attack",
      "value": 525
    },
    "substats": [
      {
        "type": "DefensePercent",
        "value": 4,
        "rolls": 1
      },
      {
        "type": "AttackPercent",
        "value": 4,
        "rolls": 1
      },
      {
        "type": "EffectResistancePercent",
        "value": 4,
        "rolls": 1
      }
    ]
  }
}
```

### I9. 锁定装 (locked/l) 永不进入淘汰/出售清单 — `PROVED`

- **方法**：批量审计模糊（试次数 `2100`）
- **证明 / 覆盖**：执行 21 批次 × 100 件完整背包审计；is_locked 同时识别 locked 与 l，所有淘汰分支均先分流至 *_locked_skipped。

### I10. 未知新套装保护单调性（普通套 -> 未知套绝不变严） — `PROVED`

- **方法**：随机模糊（试次数 `2173`）
- **证明 / 覆盖**：未知新套自动归类 scarcity='unknown'，享稀缺宽容且经 _protect_unknown 拦截全部 ❌ 结论。

### I11. 强化阶段连续性（绿灯装获满跳有效词条升级不跌穿止损） — `PROVED`

- **方法**：代数最坏跃迁穷举 + 随机模糊（试次数 `2224`）
- **证明 / 覆盖**：完成 51 组全 (rank,lv,enh,stage) 代数跃迁差值核验与 2173 次随机模糊；全部相邻 3 级跃迁均满足 min_gain >= req_jump。

### I12. 黄金夹具 (47条) 与实盘全量装备回归零偏移 — `PROVED`

- **方法**：确定性回归（试次数 `1944`）
- **证明 / 覆盖**：逐条核验 47 条 golden_cases.json 全部通过；实盘 1897 件语义/数值零偏移（diff=0；原版无序 set 同分平局确定化 36 件，I11 阈值文案更新 1 件）。

### I13. 协同单调性（+0 红装 0 固值同分移除协同绝不从 ❌ 升级为 ⚠️/✅） — `PROVED`

- **方法**：配对同分边界穷举 + 随机模糊（试次数 `3056`）
- **证明 / 覆盖**：构造 3056 组同等级/同套装/同部位/同ES/同速的 (有协同, 无协同) +0 0固值红装对，校验移除协同绝不提升判定等级。

### I14. 变换石库存保留底线不变量 (remaining >= min_reserve) — `PROVED`

- **方法**：非空洞双向探测 + 单件边界 + 批量竞争模糊（试次数 `863`）
- **证明 / 覆盖**：双向实测支持键结构 ['tuple', 'colon', 'stat_only']，覆盖 int/dict/默认规则底线共 863 次（放行 339 次、触底拦截 99 次），零破底线且入参无篡改。

## 4. 复现命令

```bash
python scripts/verify_invariants.py --trials 50000 --seed 20261208
python scripts/verify_invariants.py --trials 50000 --seed 20261208 --report-md references/invariants-proof-report.md
```
