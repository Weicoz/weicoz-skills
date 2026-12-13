# 成果与方案盲审细则（Rubric 与配置参考）

配套 `SKILL.md`，定义 6 大审查维度、缺陷分级、防幻觉纪律与全部环境变量。

---

## 1. 六大审查维度

| 维度 | 核心审查问题 | 典型 P0 / 阻塞示例 |
| --- | --- | --- |
| **目标对齐** | 是否真正解决原始需求与硬约束，有无偷换前提或范围失控 | 方案回避核心约束（如成本/功耗/工期超限 2 倍却只字未提） |
| **逻辑自洽** | 内部数值、接口、物理/资源/成本口径是否一致，隐含假设是否站得住 | 第 2 章预算 500mAh 却在第 4 章依赖 24h 满载 80mA 持续运行 |
| **可行性** | 工程实现、供应链、权限、兼容性、故障恢复与回滚是否存在硬伤 | 依赖已停产器件、无降级/回滚路径、强假设不存在的平台权限 |
| **盲点与替代** | 漏掉的高危场景、极端边界，或存在明显更简洁低成本的替代方案 | 漏掉断网/并发冲突/热失控保护，或过度设计引入 3 层无意义中间件 |
| **证据真实** | 区分已核实事实与估算，防止把「待确认项」混写成「已确认规则」 | 虚构第三方 API 能力、把客户未确认口头设想当强制规则落地 |
| **可验收性** | 里程碑与完成判据是否可量化、可独立验证 | 验收标准全是“体验流畅”“性能良好”等不可判定措辞 |

---

## 2. 缺陷分级与裁决红线

| 级别 | 定义 | 处理动作 |
| --- | --- | --- |
| **阻塞（P0）** | 违背硬约束、存在根本性逻辑/物理矛盾、不可落地或不可逆重大风险 | **必须阻断**，修订后再复审 |
| **高（P1）** | 关键边界缺失、重大隐含假设未核实、明显成本/性能隐患 | 建议修订闭环或由用户明确签字接受风险 |
| **中（P2）** | 局部表达歧义、次要场景欠完善、可进一步简化 | 汇总呈现，视时间决定是否吸收 |
| **低（P3）** | 措辞、排版、次要优化建议 | 仅记录，绝不作阻断项 |

**盲审 3 条纪律**：
1. **无证据不升格**：每条阻塞/高缺陷必须指向原文章节、行号或具体数值；无据泛谈自动降级。
2. **绝不串通**：同一轮内各审查者互不可见，且不可见作者自评。
3. **两轮封顶**：R1 盲审 → 修订 → R2 复审；两轮后仍有未决分歧，直接并列各方证据交用户裁决。

---

## 3. 环境变量清单（全部可选）

所有变量均优先读取 `WEICOZ_ARTIFACT_REVIEW_*`，留空时自动继承 `WEICOZ_VERIFY_*` 对应配置（登记于仓库根目录 `.env.example`）：

| 变量名 | 继承回退 | 说明 |
| --- | --- | --- |
| `WEICOZ_ARTIFACT_REVIEW_ENABLED` | `WEICOZ_VERIFY_CROSS_ENABLED` | 是否启用跨家审查（默认 `1`；`0` 仅走同家子代理） |
| `WEICOZ_ARTIFACT_REVIEW_REQUIRED` | `WEICOZ_VERIFY_CROSS_REQUIRED` | 是否强制跨家（默认 `0` 单 Harness 优雅降级；`1` 缺失则退出码 `3`） |
| `WEICOZ_ARTIFACT_REVIEW_MODE` | 无 | 默认模式：`dual`（默认）或 `panel` |
| `WEICOZ_ARTIFACT_REVIEW_PANEL_SIZE` | 无 | `panel` 模式默认异家族人数（默认 `3`） |
| `WEICOZ_ARTIFACT_REVIEW_TRANSPORT` | `WEICOZ_VERIFY_CROSS_TRANSPORT` | 传输方式：`auto`（Orca > ACP > CLI）、`orca`、`acp`、`cli` |
| `WEICOZ_ARTIFACT_REVIEW_PRIORITY` | `WEICOZ_VERIFY_CROSS_PRIORITY` | 候选优先级（默认 `agy,codex,claude,kimi,dsh`） |
| `WEICOZ_ARTIFACT_REVIEW_EXCLUDE` | `WEICOZ_VERIFY_CROSS_EXCLUDE` | 排除列表（例如不用 Codex 填 `codex`） |
| `WEICOZ_ARTIFACT_REVIEW_PROVIDERS` | `WEICOZ_VERIFY_CROSS_PROVIDER` | 显式锁定审查提供方（逗号分隔） |
| `WEICOZ_ARTIFACT_REVIEW_TIMEOUT` | `WEICOZ_VERIFY_CROSS_TIMEOUT` | ACP/CLI 单次审查超时秒数（默认 `180`） |
| `WEICOZ_ARTIFACT_REVIEW_CURRENT_PROVIDER` / `_MODEL` / `_FAMILY` | `WEICOZ_VERIFY_CURRENT_*` | 显式声明当前发起方模型与家族 |
| `WEICOZ_ARTIFACT_REVIEW_<P>_MODEL` / `_FAMILY` / `_ORCA_AGENT` / `_CLI_BIN` / `_ACP_CMD` | `WEICOZ_VERIFY_<P>_*` | 覆盖单个提供方（`AGY`/`CODEX`/`CLAUDE`/`KIMI`/`DSH`）参数 |
