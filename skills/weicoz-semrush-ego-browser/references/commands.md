# 浏览器命令（`ego-browser` v2.3.1）

## Keyword Magic

通过 `ego-browser nodejs`（stdin；沙箱拒绝 heredoc 时改用 `-e`）执行：

```javascript
// 注意：ego-browser 脚本不继承环境变量，调用前将 host/fid/query 写入脚本
const task = await createTaskSpace('semrush keyword research');
const page = task.page('p1');
await page.goto('https://<WEICOZ_SEMRUSH_PROXY_HOST>/analytics/keywordmagic/?q=<query>&db=us', {
  waitUntil: 'domcontentloaded',
});
console.log(await page.snapshot());
```

确认数据已提取并保存后，在新一轮单独关闭（报错或需人工接管时不调用 `finish`）：

```javascript
const task = await useTaskSpace('semrush keyword research');
await task.finish({ keep: [] });
```

## 带页面筛选验证与 JSON 输出（推荐）

```bash
node scripts/keywordmagic-filter-runner.mjs \
  --query '<query>' --db us --fid "$WEICOZ_SEMRUSH_FID" \
  --seed-url '<verified-filter-url>' \
  --minVolume 100 --maxVolume 5000 --maxKd 14 --minCpc 1 --inclusive --limit 20
```

## 降级与阻塞规则

- 403/429、验证码或登录失效：标为「认证阻塞」，保留 TaskSpace 交用户接管。
- 无 Semrush 代理或账号时：转交 `weicoz-first-keyword-free-tools` 并显式标 `proxy`，禁止伪造 SEO KD。
