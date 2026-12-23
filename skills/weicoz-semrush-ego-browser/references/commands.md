# 浏览器命令（`ego-browser` v2.3.1）

## Keyword Magic

通过 `ego-browser nodejs`（stdin；沙箱拒绝 heredoc 时改用 `-e`）执行：

```javascript
// 注意：ego-browser 脚本不继承环境变量，调用前将 host/fid/query 写入脚本
const task = await createTaskSpace('semrush keyword research');
const page = task.page('p1');
await page.goto('https://<WEICOZ_SEMRUSH_PROXY_HOST>/analytics/keywordmagic/?q=<query>&db=us', {
  waitUntil: 'domcontentloaded',
  timeout: 45000,
});
// 共享面板 SPA 冷启动可能耗时 40–60s；若超时但已 commit，继续在当前 page 等待渲染
console.log(await page.snapshot());
```

确认数据已提取并保存后，在新一轮单独关闭（报错或需人工接管时不调用 `finish`）：

```javascript
const task = await useTaskSpace('semrush keyword research');
await task.finish({ keep: [] });
```

## 带页面筛选验证与 JSON 输出（推荐，确认平台条款允许后再运行）

```bash
node scripts/keywordmagic-filter-runner.mjs \
  --query '<query>' --db us --fid "$WEICOZ_SEMRUSH_FID" \
  --seed-url '<verified-filter-url>' \
  --minVolume 100 --maxVolume 5000 --maxKd 14 --minCpc 1 --inclusive --limit 20 --maxWaitSec 45
```

## 降级与阻塞规则

- 403/429、验证码、登录失效（`dashboard_login_required`）或登录页提示「登录过期或无效」：标为「认证阻塞」，保留 TaskSpace 交用户接管。
- 若共享面板公告严禁第三方脚本/Bot/抓取：立刻停跑批量脚本，报告封号风险，改为人工操作或低频授权只读查看。
- 凭据仅存本地 `~/.zsh_secrets`（`WEICOZ_SEMRUSH_LOGIN_URL` / `WEICOZ_SEMRUSH_USER` / `WEICOZ_SEMRUSH_PASS`），日志与报告禁止回显。
- 无 Semrush 代理或账号时：转交 `weicoz-first-keyword-free-tools` 并显式标 `proxy`，禁止伪造 SEO KD。
