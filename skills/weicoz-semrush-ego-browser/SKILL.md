---
name: weicoz-semrush-ego-browser
version: 2.0.0
description: >
  Use when the user wants to operate a configured Semrush proxy through a real browser,
  especially Keyword Magic Tool, Keyword Overview, Keyword Strategy Builder, or filters
  using KD, Volume, and CPC thresholds. Use this skill for repeatable Semrush
  extraction and CSV/JSON output via ego-browser v2.3.1; never invent metrics or treat shell HTML as a successful table.
allowed-tools: Bash(ego-browser:*), Bash(node:*), Bash(mkdir:*), Bash(date:*), Bash(test:*)
---

# Semrush via Ego Browser

通过 `ego-browser`（v2.3.1）真实渲染页面读取 Semrush 数据。若当前环境 `ego-browser` 不可用、代理未配置或登录态失效，必须记录真实失败信号并交由用户认证接管或转交免费初筛技能 `weicoz-first-keyword-free-tools`（输出标注 `proxy`），严禁编造指标。

## 配置

- `WEICOZ_SEMRUSH_PROXY_HOST`：代理域名，不得在 skill 中硬编码。
- `WEICOZ_SEMRUSH_FID`：可选项目/文件夹 id。
- URL 中的登录参数（例如 `__gmitm`）只从用户已打开的结果页继承，输出日志与报告时自动脱敏为 `[redacted]`。

## ego-browser v2.3.1 主路径

调用前先按 `ego-browser` 技能规范通过 stdin（`ego-browser nodejs`）执行脚本（沙箱拒绝 heredoc 时改用 `ego-browser nodejs -e` 或管道 stdin）：

1. 检查 `listTaskSpaces()`：若同名任务空间已存在且状态为 `ready`，用 `useTaskSpace(name)`；若为 `finished`，用 `claimTaskSpace(name)`；否则用 `createTaskSpace(name)` 并复用 `task.page("p1")`。
2. 用 `await page.goto(targetUrl)` 打开 `https://${WEICOZ_SEMRUSH_PROXY_HOST}/analytics/keywordmagic/`，只修改 `q`、`db`、`fid`、`filter` 参数。
3. 轮询 `await page.evaluate(...)` 等待 `.sm-kmt-table__table` 渲染完成，同时兼容 Semrush **英文与中文表头**（`Intent`/`意图`、`Volume`/`搜索量`、`KD %`/`KD`、`CPC (USD)`/`CPC`、`SF`、`Updated`/`已更新`）。
4. 核对筛选控件标签与每一行数值，确保严格满足 `minVolume`、`maxVolume`、`maxKd`、`minCpc`（支持 `--inclusive` 闭区间用于新手词簇 `100–5000 / KD 0–14% / CPC ≥ 1`）。
5. 仅在结果验证通过且保存后，在独立一步调用 `await task.finish({ keep: [] })` 关闭任务空间；**发生报错、验证码或需用户登录接管时，不得调用 `task.finish()`**。

### Keyword Magic 质量闸门

以下任一项不成立，运行失败（非零退出），不得返回成功：

- 页面标题包含 `Keyword Magic Tool`；
- URL 的 `q`、`db`、`fid` 与本次请求一致；
- 渲染表格存在数据行且行数 `> 0`；
- 抽取行全部满足请求的 Volume / KD / CPC 阈值。

shell HTML、登录页、builder 起始页、旧 query 的残留页均判为失败；登录/验证码阻塞与功能失败分开报告。

### Keyword Overview & Keyword Manager

- `/analytics/keywordoverview/`：用 `page.goto()` 打开并经 `page.evaluate()` 读取 summary、countries、variations、questions、clusters。
- `keywordmanager/list`：若页面回退到 builder，如实报告回退，不得声称拿到了稳定列表。

## 可复用脚本

```bash
# 单词提取（支持 --inclusive 闭区间与 --maxVolume）
node scripts/keywordmagic-filter-runner.mjs \
  --query "pdf compressor" --db us --fid "$WEICOZ_SEMRUSH_FID" \
  --seed-url "<verified-filter-url>" \
  --minVolume 100 --maxVolume 5000 --maxKd 14 --minCpc 1 --inclusive --limit 20

# 西语词根批量提取（带断点续跑 checkpoint）
node scripts/spanish-tool-roots-batch.mjs \
  --seed-url "<verified-filter-url>" --maxKd 40 --minCpc 0.1 --limit 20
```

- 两个脚本均通过 `spawnSync('ego-browser', ['nodejs'], { input: source })` 经 stdin 调用，规避脆弱的单引号转义。
- `spanish-tool-roots-batch.mjs` 直接读取 `keywordmagic-filter-runner.mjs` 的扁平 JSON 输出（`row_count`、`rows`）。

## 失败与安全边界

- 403/429、验证码、登录过期：标记为「认证阻塞」，保留 TaskSpace 交用户接管，不调 `task.finish()`。
- 无 Semrush 账号/代理时：不得伪造 SEO KD，改用 `weicoz-first-keyword-free-tools` 并显式标 `proxy`。
- 严格只读：不执行加词、建列表、导出私密账户数据或任何写操作；不关闭用户既有 tab。
