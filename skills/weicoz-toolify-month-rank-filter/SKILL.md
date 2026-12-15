---
name: weicoz-toolify-month-rank-filter
version: 2.0.0
description: >
  Use when the user wants to query Toolify's monthly AI-tool rankings for one month or a month-by-month set, filter by month_visited_count,
  growth, growth_rate, and Toolify category/site type, then return matching tools with both the Toolify detail page and the official website.
  Also use when the user mentions Toolify 月榜、month-top、月访问量、增长、增长率、网站类型、视频与动画、AI 工具排行、Toolify 官网、Toolify 详情页,
  or wants a repeatable workflow that can optionally be saved as Markdown after the table is shown.
---

# Toolify 月榜筛选

Use this skill for Toolify monthly ranking lookups only. Keep the workflow tight: fetch once per month (paginating if `total > per_page`), filter locally, then return a compact result table. If the user asks for multiple months, process each month separately and keep the sections clearly separated.

## Supported request shape

- Exactly one month per run (`YYYY-MM`).
- Optional filters (inclusive ranges): `month_visited_count`, `growth`, `growth_rate` (normalize `10%` -> `0.10`), `site_type` / `category`.
- Optional sort: `sort_by` (`month_visited_count` | `growth` | `growth_rate`, default `growth`), `direction` (`asc` | `desc`, default `desc`).
- Never invent filters the user did not ask for; process multiple categories as separate sections.

## Data source (`ego-browser` v2.3.1)

1. Convert `YYYY-MM` to `YYYY-MM-01`.
2. **Same-origin fetch via `ego-browser` v2.3.1** (or direct Node `fetch()` when no Cloudflare challenge blocks it):
   - In `ego-browser nodejs`, create a TaskSpace with `createTaskSpace("toolify-month-rank")`, open `const page = task.page("p1")`, and **first navigate to the same origin with `domcontentloaded`** (`await page.goto("https://www.toolify.ai/", { waitUntil: "domcontentloaded" })`) so `page.fetch()` inherits same-origin cookies/CORS without waiting on slow third-party assets.
   - Fetch page 1 with relative path:
     ```javascript
     await page.fetch("/self-api/v1/top/month-top?page=1&per_page=50&date=YYYY-MM-01&order_by=<sort_by>&direction=<direction>")
     ```
   - Inspect `data.data` and total/pagination fields (`data.total` / `data.last_page`). If the requested range or category intersection needs more than 50 rows and `last_page > 1`, loop pages (`page=2..N`, capped reasonably) rather than assuming 50 rows equals the entire month.
3. If `site_type` is provided, resolve the matching Toolify category page from `https://www.toolify.ai/zh/Best-AI-Tools-Category`, extract `/zh/tool/` handles via `page.fetch()` (or `page.goto()` + `page.evaluate()` if challenged), and intersect them with the month rows.
4. Filter locally by all requested inclusive numeric bounds and keep the selected sort order.
5. Build each detail URL `https://www.toolify.ai/zh/tool/<handle>` and resolve the official website URL from the top CTA (`to-view-btn` / `打开网站` / `访问网站`), stripping tracking params (`utm_source`, `ref`, `fpr`). If unresolved, fall back to the Toolify detail URL and mark the fallback explicitly.
6. After verified extraction, finish cleanly in a new round with `await task.finish({ keep: [] })`. If a Cloudflare challenge or block appears, inspect the live rendered page in the same TaskSpace; if still blocked, report the block honestly without calling `task.finish()` or guessing rows.

## Failure Modes

| Trigger | First action | If still unclear |
| --- | --- | --- |
| Cloudflare challenge or unexpected HTML | Open the live page in the same TaskSpace and inspect rendered DOM | Report the block honestly and stop; do not guess rows |
| `total > 50` while filtering a niche range | Paginate `page=2..N` via same-origin `page.fetch()` | Note the fetched page cap explicitly |
| Multiple months or categories requested | Split into separate sections/files | Never merge silently into one table |
| Official website cannot be resolved | Fall back to the Toolify detail URL | Mark the fallback explicitly in the final column |
| Filtered result is empty | Report the empty result honestly | Do not widen filters unless asked |

🔴 CHECKPOINT: The output is only valid if the month, filters, pagination coverage, category resolution, and official-link fallback are all explicit.

## Output format

Return a compact table with columns:
`Name` | `Website Type` (when filtered) | `Month Visits` | `Growth` | `Growth Rate` | `Toolify URL` | `Official Website URL`

After the table, ask one short follow-up: whether the user wants the same result saved as a Markdown file under `${WEICOZ_OUTPUT_ROOT:-$PWD}/playground/outputs/toolify-month-rank/` (`YYYY-MM.md` or `YYYY-MM-<category-slug>.md`).

## Example prompts

- `Toolify 2026-04 视频与动画类，筛出月访问量 50万到200万、月增长 20万以上，默认排序，给我结果表`
- `Toolify 2026-04 图像生成与编辑类，筛出月访问量 100万到300万、增长率 10% 到 80%，给我官网和 Toolify 详情页`
