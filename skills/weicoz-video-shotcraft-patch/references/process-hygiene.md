# 过程卫生

## 凭据不进输出

进程列表和环境会带出密钥。`pgrep -fl`、`ps aux`、`ps -E`、`env`、`printenv` 的输出可能含 API key，一旦打进会话就留在日志里。

- 查进程是否存在：`pgrep -q "<模式>"` 看退出码，或 `pgrep -f "<模式>" | wc -l`。
- 要看是谁：`ps -o pid,etime,comm -p <pid>`，只列字段，不列参数。
- 已经打出密钥：立刻告诉用户，建议轮换，汇报时写「已脱敏」代替密钥值。

## 等待后台渲染

- 渲染和长任务用 `run_in_background` 启动，等完成通知。
- `pgrep -f "<模式>"` 会匹配到调用它的那条命令行本身，写成 `until pgrep -f xxx` 的等待循环永远不退出。要在命令里用，把模式写成 `[x]xx` 形式。
- 终止渲染：`pkill -f "<含输出文件名的完整模式>"`，再用 `pgrep -q` 确认。同一台机器上别的工程也可能有 remotion 进程，模式要带本工程的输出文件名。

## 先验后渲

- 改完先对改动处出 3–5 张合成静帧（用带字幕的完整合成）看，通过了再渲全片。批量抽静帧优先调用上游 `video-shotcraft` 的 `assets/scripts/render-stills-fast.mjs`（单浏览器复用 `headless-shell` + `puppeteerInstance`）；**严禁并发拉起多条 `npx remotion still`**（会同时启动多套 Chrome 抢占 CPU）。一次全片渲染加编码可能超过 20 分钟，6 次就是 2 小时。
- 源码改动后先预打包一次 `build/`（`npx remotion bundle src/index.ts --out-dir=build`，或先传 `src/index.ts` 给 `render-stills-fast.mjs` 刷新 `build/`），后续静帧抽查与正式渲染统一传 `build` 复用，不重复打包。
- `.orig*` 等备份与大纹理原件移出 `public/`（放工程外），避免打包时被重复复制进 `build/`。
- 渲染期间不改 `src/`。改了就杀掉重来，一轮渲染到一半才发现改了源，是白烧的。
- 依赖要真装好：`package.json` 声明了不等于装了。`npm ls typescript` 为空、`node_modules/.bin/tsc` 不存在时，先 `npm i -D typescript`，再把 `"check": "tsc --noEmit"` 写进 scripts，渲染前必跑。

## 渲染成本

- 源码改动后先预打包一次 `build/` 供静帧验收与成片渲染复用；批量静帧一律优先走上游 `assets/scripts/render-stills-fast.mjs`，禁止并发拉起多条 `npx remotion still`。`.orig*` 等备份文件移出 `public/`。
- 画面和音频分开渲染：画面用 `--muted`，音轨用 `--codec=mp3`（不渲帧，快），再用 ffmpeg 封装。画面没变时音轨可复用。
- 带字幕版与无字幕版各渲一份无声画面，音轨按需混合。
- 只改了几个镜头，用 `scripts/render-shots.py`（已预打包时传 `--entry build` 直接复用；传源码入口且重渲多段不相邻区间时脚本自动单次预打包后复用）。
- 中间轮次用 `--scale=0.5` 看构图；字号和遮挡类检查才需要全尺寸。
