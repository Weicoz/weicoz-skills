# 《第七史诗》配装与养成方案交付门禁与人工审查 SOP

本规范适用于全员配装、新抽扩编、378+ 神器同步配置、逐级技能强化、分波次换装、养成素材总账与 Step 6 变换石精修任务。全部可机检规则已下沉为 `e7-ops-engine` 确定性代码门禁（`e7ctl regear-report` / `regear-lint` / `verify-live-apply` / `post-gate`），本文仅保留 **1 行可执行 CLI 门禁入口 + 只读 Rule-ID 速查表 + C 类人工主观判断红线**。

---

## 一、可执行 CLI 门禁入口（交付前 / 落盘后 / 回执验签）

```powershell
# 1) 交付前 15 项机审 + 一手神器机制折算 + 交互式 HTML 报告（P0/P1 返回 exit 1）
e7ctl regear-report --base "<base.json>" --plan "<plan.json>" --raw "<raw.json>" --artifacts-plan "<artifacts_plan.json>" --rationales "<rationales.json>" --out-audit-json "<regear_audit.json>" --out-html "<regear_review.html>" --strict-exit

# 2) 交付前统一收尾门禁（编排 L1–L6 + 零隐私 + 产物 SHA-256 + 落盘不可篡改 gate_receipt.json 至运行态目录）
e7ctl post-gate --tier fast --plan-dir "<plan_dir>" --repo-dir "<repo_dir>" --strict-exit

# 3) 实机落盘抓改后全量包后，执行六维回读门禁（默认不动 S0 时加 --skip-phase3-s0）
e7ctl post-gate --tier fast --manifest "<live_manifest.json>" --pre-raw "<pre_export.json>" --post-raw "<post_export.json>" --skip-phase3-s0 --strict-exit
# 若输出非空 retry_only_arg，回传补穿：e7ctl equip --base "<post_export.json>" --plan "<plan.json>" --only "<retry_only_arg>" --dry-run

# 4) 交接/收尾前独立验签回执（精确退出码：0 通过 / 11 缺失 / 12 产物篡改 / 13 HEAD 过期 / 14 门禁非绿 / 15 回执篡改）
e7ctl post-gate --verify-receipt "<gate_receipt.json>" --repo-dir "<repo_dir>" --json-out
```

- 阻断策略：`blocking_severities = ("P0", "P1")`——存在任意 P0/P1 时 `--strict-exit` 返回退出码 `1` 并必须重算收敛至 P0 = 0 且 P1 = 0；仅存在 P2 提示时返回 `0` 并在 `warnings` 展示。
- Fail-Closed 铁律：缺失参数/路径、`--out-json` 指向 `autosave.json` 或回执写入 Git 工作树默认返回 `2`；空交付目录命中 `NO_DELIVERABLES_RESOLVED` 强制拦截（详见 [`e7ctl-commands-and-env.md`](./e7ctl-commands-and-env.md)）。

---

## 二、只读 Rule-ID 速查表（实现真源在 `e7ctl post-gate --list-rules --tier full`）

<!-- rule-index: readonly -->
| Rule ID | 触发阶段 | 级别 | 门禁命令 |
| :--- | :--- | :---: | :--- |
| `POST-E7-001` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-002` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-003` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-004` | `pre_handoff` | P1 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-005` | `pre_handoff` | P1 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-006` | `post_live_apply` | P0 | `e7ctl post-gate --manifest <m> --pre-raw <pre> --post-raw <post> --strict-exit` |
| `POST-E7-008` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --strict-exit` |
| `POST-E7-PRIV-001` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <plan_dir> --artifact <f> --strict-exit` |
| `POST-E7-GIT-CASE-001` | `pre_commit` | P0 | `e7ctl post-gate --repo-dir <repo_dir> --strict-exit` |
| `POST-E7-ARTIFACT-HASH-001` | `pre_handoff` | P0 | `e7ctl post-gate --artifact <f> --strict-exit` |
| `POST-E7-REPO-DIRTY-001` | `pre_handoff` | P2 | `e7ctl post-gate --tier full --repo-dir <repo_dir>` |

---

## 三、C 类人工主观判断与不可逾越授权红线

代码门禁全绿后，以下无法纯代码替代的主观价值裁决与授权边界仍须人工把关：

### 1. 换装前强制透明确认与逐角色批复

<!-- human-gate: POST-E7-025 换装前必须获用户逐角色明确批复 -->
- **严禁未经逐角色批复先动手**：未获用户明确批准前，严禁在实机拆装、穿装、砸罐、点技能或消耗变换石；仅给总分摘要不构成有效确认。
<!-- human-gate: POST-E7-025 前置确认卡与交互式HTML人工审查内容 -->
- **前置确认卡与交互式 HTML 审核报告必备内容**（由 `e7ctl regear-report` 生成）：
  1. 每名角色的配装思路、属性取舍与英雄等待室提醒；
  2. 改前/改后 8 维与 EHP/GS 对比及 6 部位逐件来源明细（原装留用 / 背包闲置 / 保管箱 / 原持有者）；
  3. 378+ 神器与四级强化方案（Tier S1 知识罐默认 0 消耗由用户亲自安排，已强化 `>=+1` 副卡单独表供人工裁决，见 [`artifact-powder-sop.md`](./artifact-powder-sop.md)）；
  4. 逐级 `enhance[]` 技能截停依据与魔罗戈拉/传说催化剂净省核算（见 [`hero-roster-skill-sop.md`](./hero-roster-skill-sop.md)）；
  5. 金币与通用成长素材总账（见 [`cost-materials-ledger-sop.md`](./cost-materials-ledger-sop.md)）与 Step 6 变换石推荐/拦截摘要；
  6. 逐角色批复按钮（`✓ 批准换装` / `🔒 留原装` / `✎ 需微调`）与审批回执导出。
- 确认后的配装思路、波次划分与原装锁定名单须归档至项目方案文档，供后续迭代复用。

### 2. 独立只读子代理语义对抗复审（聚焦代码难以覆盖的实战语境）

<!-- human-gate: POST-E7-026 独立只读子代理语义与实战机制复审 -->
- 代码门禁（`regear-report` + `post-gate`）全绿后，派发独立只读子代理（优先 Antigravity 只读子代理或 Claude Code，不使用 Codex）聚焦以下 **语义与实战取舍维度**复审（确定性数值/ID/冲突/隐私/语法交由代码门禁负责，不重复手工验算）：
  1. **英雄机制与对局阈值语境**：核实特殊被动与版本改版后的隐藏门槛（如智武 S2 自带 `+50%` 暴率、必暴/不可暴击角色免堆暴率、深渊优芬妮 `2,000+` 防线、午夜盛宴莉莉亚斯压血穿防、先手速命与反手高抗配比）。
  2. **高分闲置极品与主力梯队取舍**：评估刚产出高分 `Lv88/90` 极品是否值得给 T0/T1 换代，以及低性价比伪升级（换 `5–6` 件提升微弱）是否建议锁定原装省金币。
  3. **波次隔离与旧 `+15` 梯次下放**：确认分波次（Wave 1..N）推进顺序不跨波透支未退役装备，换下二档 `+15` 按 [`pve-safety.md`](./pve-safety.md) 优先梯次下放作零占格衣架。
  4. **Step 6 变换石定位与实屏库存确认**：变换石仅在终版落地后由 `e7ctl mod` / `e7ctl apply-mod` 执行；动手前需实屏确认游戏内变换石库存，严守不洗掉速度（除非特批）与 `min_reserve` 预留底线。
