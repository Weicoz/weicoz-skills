---
name: weicoz-pm-requirements-from-docs
version: 1.3.2
description: 把客户需求材料（DOCX/PDF/聊天记录/商业模式与奖励方案）整理成精简的 PM 需求文档，覆盖商业模式、行业名词、核心 ASCII 流程图、身份升级、奖励公式、结算周期、待确认重点与可选报价工期。适用于“整理需求/PM 需求文档/商业模式与玩法/补流程图/加报价工期/客户确认版需求文档”或嫌原稿冗长时。
---

# PM Requirements From Docs

Turn messy customer docs into a short PM-readable requirements document. Prioritize clarity, business logic, formulas, and decision points. The output should be more useful than—and not longer than—the source material unless exhaustive detail is explicitly requested.

## On-Demand Reference

| When to read | File | Contents |
| :--- | :--- | :--- |
| Writing the document sections, tables, reward formulas, ASCII closed-loop/business flows, phased quote table, or PM judgement | [`references/section-templates-and-examples.md`](./references/section-templates-and-examples.md) | 10-section document skeleton, identity/reward/formula/open-question/quote tables, ASCII diagram templates, and examples |

## When To Use

Use when user asks to: 根据 doc/docx/pdf 整理需求文档、输出适合产品经理看的需求、解释商业模式和玩法、梳理业务流程图、补身份/升级/奖励/结算周期、加报价和工期，或把客户宣传资料转为可开发需求。

## 出错后果与提问闭环（强制）

> **出错后果**：需求文档（含「商业模式与玩法」）写错影响很大，会失去客户对我们的信任，所以不得出错。任何不确定点都必须问用户，不得推断、补默认值或用模糊说法带过。

- 生成前先读取并执行 `weicoz-jy-design-demand-archive` 第 4 节：共用业务基线前置确认、严格 >90% 把握度、集中工具提问及「保留未知继续」例外均以该节为准。单独调用本 skill 时同样执行；已有确认记录直接复用。
- **本 skill 必问点**：商业模式（卖什么、钱从哪来、谁付给谁、循环怎么闭合）、行业名词含义、身份与升级条件、奖励公式与基数、结算周期、冲突公式、表格还原不确定的行。
- **获准保留的未知项**：客户版进文末 `## 方案确认项`（每条 `第N条` 开头，写问题、选项 A/B/C、我方建议、影响），正文写 `建议值，见方案确认项第N条`；内部版进「待确认重点」。继续整理已有依据内容，不编规则；格式以归档 skill 第 4 节为准。
- 下文 Workflow 与 Failure handling 的“列为待确认 / 需确认”兜底，仅在明确先出内部版、不等回答时适用。

## Core Rule & Workflow

- **篇幅原则**：短材料不超源长度；长材料先出 PM 精简版，仅按需附 appendix；避免堆砌不影响业务流的页面清单；必须暴露矛盾与缺失决策。

1. **Extract source text**：macOS `.docx` 先用 `textutil -convert txt`；失败则解压读 `word/document.xml`；仍失败请用户提供可读文本。表格被压平时结合标题与邻行重建；记录源材料行数以控篇幅。材料完全不可读则请补材料；部分缺口并入提问闭环，不推断补造规则。
2. **Identify business primitives**：产品、价格/支付规则、用户身份、升级条件、奖励与公式、结算周期、交易循环、后台控制、风险与不清点。
3. **Set length and scope**：定篇幅上限；若需报价/工期但范围不明，先写清假设边界再给区间。
4. **Write concise PM document**（套用 [`references/section-templates-and-examples.md`](./references/section-templates-and-examples.md) 骨架与表格）：项目一句话 → 行业名词 → 商业模式与闭环图 → 身份与升级表 → 奖励与公式表 → 核心业务 ASCII 流程图 → 产品功能范围 → 待确认重点（仅内部版）→ 报价与工期（仅用户要求或销售交接）→ PM 判断（仅内部版）。
   - 🔴 CHECKPOINT：对照用户点名需求逐项核对，缺项补齐或标“需确认”（内部版）/ 问清（客户版）。
   - 🔴 CHECKPOINT：交付物为 `需求文档` 时，正文必须含至少 1 个显式 ASCII 业务流程节（建议 2–5 条主链短流程），不得用纯文字、截图或 Mermaid 替代（除非明确要求）。
5. **Verify coverage**：检查必需章节与行数，过长则先压缩功能列表与叙述再交付。

## Failure Handling

| Trigger | First action | Fallback |
| --- | --- | --- |
| Source file unreadable | Try `textutil`, then DOCX XML extraction | Ask user for pasted/exported text |
| Source tables flattened | Rebuild tables from nearby rows and headings | Mark uncertain rows as “需确认”（内部版） |
| Reward formula missing | Derive only if source gives numbers and base amount | Write “公式需确认”（内部版），do not invent |
| Multiple conflicting formulas | Keep both source claims in 待确认重点 | Use no single formula as final truth |
| Output longer than source | Compress feature lists and prose first | Move detail to appendix only if user asks |
| Quote requested but scope unclear | Use phased estimate with assumptions | Mark hardware/API/legal/payment exclusions |
| Business model appears legally risky | Add risk note in PM 判断 / 待确认重点 | Do not give legal conclusion |

## 内部版与客户版

先判定交付对象再套结构：
- **内部版（默认）**：单独使用本 skill 或归档 skill 标明内部版 → 完整 10 节（无报价时省第 9 节），保留「待确认重点」「PM 判断」，缺口可标“需确认”。
- **客户版**：归档 skill 标明客户版，或用户说“给客户看/发客户” →
  - 标题 `# [项目名] 需求文档`，正文首行标注“客户版”。
  - 删去「待确认重点」「PM 判断」与报价工期节（风险/合规提示只留内部版或沟通记录；报价由 `weicoz-project-quote-estimator` 单独出文件）。
  - 数值取自同项目沟通记录「已确认参数表」；冲突公式/缺失基数回到提问闭环，获准保留的未知项按共享规则放文末 `## 方案确认项` 并在正文引用编号。
  - 交付前必须运行归档 skill 门禁：`check_client_ready.py 需求文档路径 --old-term 需确认`；命中“需确认”逐条核对，仅正常业务用语（如“用户需确认收货”）可留，其余回提问闭环。

## Output Rules & Anti-Patterns

- 默认中文、简洁、表格 + ASCII 图优先；不过度设计架构、不隐藏矛盾、不把未确认规则写成定案。
- **落盘路径**：
  - 知识仓默认 `${WEICOZ_OUTPUT_ROOT:-$PWD}/outputs/[项目名]-PM需求与商业模式说明-[date].md`。
  - 明确归档到 `jy-design` 或由归档流调用时，落入 `$WEICOZ_JY_DESIGN_ROOT/YYYYMMDD-项目名/项目名-需求文档-YYYYMMDD.md`（遵循 `weicoz-jy-design-demand-archive` 命名），不得另存 `outputs/` 造成双份。
- **反模式黑名单**：不写得比源材料更长；不逐行照抄原稿结构；不展开成菜单清单；不静默偏袒某一份冲突材料；不编造缺失公式；不给无假设边界的单一固定报价；不把积分/福豆/分红池/回购当普通商城字段；不漏结算周期；内部版不删「待确认重点」；不对合规敏感机制下“安全”定论。

## Verification Checklist

交付前逐项核对：文件存在、行数合理、含行业名词、商业模式与闭环、身份升级条件、奖励公式、结算周期、至少 1 个正文 ASCII 业务流程（`需求文档` 强制）、按需含报价工期、内部版含待确认重点 / 客户版通过 `check_client_ready.py`。
