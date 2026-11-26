---
name: weicoz-mail-guard
version: 1.5.0
description: 安全隐私优先的多邮箱管理与事件驱动大模型智能通知系统（mail-guard）。当用户要求“查收邮件”“查验证码”“找登录链接”“看看有没有新邮件”“邮箱摘要”“邮箱待办”“mail-guard”“check email”“fetch 2FA/OTP/magic link”“查QQ/Outlook/Gmail邮箱”“找几个月前的那封邮件”“我忘了这个平台叫什么”或管理后台监听、调整汇总排班、测试邮件推送、重新授权微软邮箱时使用。支持只读无损拉取（PEEK）、零外部资源加载防追踪、本地规则粗筛与大模型提取，并提供全库发件人聚合深检脚本定位历史邮件。遇到验证码与登录链接时必须原样输出纯文本并绝对禁止 Agent 预取点击。
whenToUse: 当用户要求“检查邮箱”“查收邮件”“查验证码”“看看有没有新邮件”“邮箱摘要”“找登录链接”“mail-guard”“check email”“2FA/OTP”、查找记不清发件人的历史邮件，或管理邮件守护监听与排班时使用。
---

# 多邮箱管理与智能告警（weicoz-mail-guard）v1.5.0

基于本地统一 CLI 工具 `mail-guard`，为多邮箱管理提供物理级防追踪、只读无损拉取（`BODY.PEEK[]`）与事件驱动的智能通知。

## 核心设计与安全原则

1. **毫秒级极速热快照 (Cache-First)**：新邮件到达时由后台长连接毫秒级自动同步至本地轻量 SQLite WAL 缓存；查询默认读取热快照，**响应耗时 < 50ms（提速 60x+）**，完全杜绝高频访问导致的邮箱封号与连接限流。
2. **协议级批量直连 (--live 兜底)**：支持 `--live` 参数穿透本地缓存直接请求 IMAP 服务器；采用 Sequence Range 范围切片直接批量 Fetch 最新邮件，彻底砍掉耗时的全量搜索与多次往返。
3. **物理级防追踪**：纯 IMAP 协议拉取，纯文本隔离清洗（仅提取 `text/plain`；纯 HTML 邮件由本地纯离线解析器剥离标签，绝对不发起针对邮件正文内任何外部资源的 HTTP/DNS 请求，100% 阻断 Tracking Pixels 间谍像素）。
4. **状态无损（PEEK）**：所有主动查询与事件驱动抓取均强制采用 `BODY.PEEK[]` 只读模式，绝对不将未读邮件标记为已读。
5. **零 Token 闲置监听与低磁盘损耗**：基于 IMAP IDLE 协议长连接常驻后台（`goimapnotify` / `run_daemon.py`），无邮件时内核级休眠（0% CPU）；SQLite WAL 极小顺序追加，正文限制 2000 字符，保留最新 30 封，**整库 < 1MB，SSD 零磨损，闲置 Token 消耗严格为 0**。
6. **按需单次唤醒大模型**：仅当命中验证码、两步验证、安全告警等目标特征时，单次唤醒大模型或本地免 Key Harness 提取结构化 JSON。
7. **统一推送分发**：无缝联动统一通知调度器 `harness-notify`（路由键 `"mailguard"`），多渠道覆盖系统原生弹窗、Bark、飞书机器人/CLI、Telegram。

---

## 🚨 核心交付纪律：链接与验证码提取规范（强制约束）

> [!IMPORTANT]
> **1. 必须原样输出链接与验证码**：
> 当邮件中包含**登录确认链接（Magic Link）**、**一次性 Token**、**密码重置链接**、**双重认证 (2FA) 验证码**或**重要业务跳转链接**时，Agent **必须且绝对不得遗漏**在最终回复中将纯文本链接和验证码完整呈现（使用独立代码块展示），以便用户直接复制使用。
>
> **2. 严格禁止 Agent 打开或预取链接**：
> Agent **绝对禁止**通过浏览器、`curl`、`fetch`、`read_url_content` 或任何自动化工具去直接访问、点击或预先探测该链接。
> - **原因 1：防止一次性 Token 作废**：Magic Link 和密码重置链接均为单次有效（Single-Use）。自动化请求一旦触碰，Token 立即被服务端消耗作废，用户后续在浏览器点击时将直接遭遇 `Expired` 或 `Invalid Token`。
> - **原因 2：认证会话隔离**：登录必须由用户在自己的宿主浏览器上完成，以绑定用户的真实登录态与指纹环境。
> - **原因 3：防风控误判**：避免 Agent 所在的 IP 或无头特征触发发信方平台的安全风控与封禁。
>
> **3. 刚性拒绝用户自动点击指令**：
> 若用户明确要求“帮我打开邮件里的登录链接”或“帮我点击确认”，Agent **必须礼貌拒绝**，向用户说明该链接为一次性认证 Token，必须由用户在个人浏览器中手动打开。
>
> **4. 待办事项必须标注到达时间与来源邮箱**：
> 凡列入「待处理 / 需关注 / 待办」的邮件，**必须逐条标注**：
> - **来源邮箱**：`qq` / `gmail1` / `gmail2` / `outlook`；同一封出现在多个邮箱时写全（如 `gmail1 + outlook`）。**不得**只写账号简称或省略。
> - **到达时间**：绝对时间（本地时区含日期，如 `10-21 14:51 (+08:00)`）+ 相对时间（如「1 小时前」）。
> **不得**只写日期、只写相对时间、或整条省略时间与来源。原因：用户要按邮箱与时间定位邮件、判断紧急度与是否已过期，缺任一项等于信息不全。
> 已过期的一次性链接必须直接标注「已过期（10 分钟有效，已于 HH:MM 失效）」。

---

## 核心配置与关键路径

- **全局 CLI 命令**：`mail-guard`（位于 `~/.local/bin/mail-guard`）
- **备用脚本路径**：`python3 $HOME/File/git/mail-guard/scripts/cli.py`
- **本地配置文件目录**：`~/.config/mail-guard/`
  - 邮箱账户配置：`~/.config/mail-guard/accounts.json`（严格隔离，禁止提交）
  - 模型与通知环境变量：`~/.config/mail-guard/mail-guard.env`（LLM Provider、Harness、排班 SCHEDULE）
  - 本地极速 SQLite 缓存：`~/.config/mail-guard/cache/mails.db`（WAL 模式，亚秒级读取；**仅保留每账号最近 30 封**，见 `mail-guard/scripts/cache_manager.py:161`，不要用它找历史邮件）
  - 微软 OAuth2 令牌缓存：`~/.config/mail-guard/ms_tokens.json`
  - 历史简报归档：`~/.config/mail-guard/summaries/`（最新报告查看：`cat $(ls -t ~/.config/mail-guard/summaries/*.md | head -1)`）
  - 后台守护日志：`~/.config/mail-guard/mailguard.log`
  - 定时汇总日志：`~/.config/mail-guard/summary.log`
- **统一通知路由配置**：`~/.config/harness-notify/config.json`（路由 key: `"mailguard"`）
- **本 skill 自带深检脚本**：`scripts/gmail_deep.py`（全库发件人聚合 / 正文读取，用于找回历史邮件）
  - 仓库内：`skills/weicoz-mail-guard/scripts/gmail_deep.py`；经 skill 库符号链接调用：`~/.agents/skill-tiers/library/weicoz-mail-guard/scripts/gmail_deep.py`（两者等价）
  - 用法见 §5 全库检索
- **系统自启守护托管**：
  - macOS: `~/Library/LaunchAgents/com.weicoz.mailguard.plist`
  - Linux: `~/.config/systemd/user/mailguard.service`

---

## 常用场景与执行命令

### 1. 查收邮件 / 待办（默认唯一入口：一次调用）

> [!IMPORTANT]
> **查邮件默认只跑一条命令**：`mail-guard brief -n 5 --hours 24`。
> 一条命令即返回：各账号最新邮件、**来源邮箱**、到达时间（本地 +08:00 绝对时间 + 相对时间）、发件人、主题、验证码/链接、正文预览、缓存水位、守护健康；输出 < 6KB、耗时亚秒级（典型 0.4-0.5s）。
> **禁止**为同一次查询串行叠加 `daemon status`、`--live`、大 JSON、多个账号逐个 `query` 试探——这正是端到端变慢的主因。
> **执行方式（双模式，默认主代理直跑）**：
> - **默认（推荐）**：主代理自己执行 `mail-guard brief -n 5 --hours 24`。实测 0.17-0.20 秒，最快。
> - **可选**：用户明确要求「用子代理查邮件」时，派子代理执行同一条命令，标准输出**原样**回传；子代理不做分析、不改写、不打开任何链接，主代理只做整理与交付。
> - 子代理**不得**切换模型或推理等级，沿用当前默认值；无论哪种模式，都不得修改全局推理档。
> - 实测参考：子代理启动开销约 13 秒，是直跑的约 65 倍，故默认不用子代理。
> - 宿主无子代理能力或委派失败时，回退主代理自己执行。

```bash
# 【默认】一次调用出简报（缓存优先，零网络，亚秒级）
mail-guard brief

# 指定时间窗口与每账号条数
mail-guard brief --hours 48 --limit 5

# 只看某个账号（qq / gmail1 / gmail2 / outlook）
mail-guard brief --account outlook --limit 5

# 仅当需要"刚到达、尚未进缓存"的邮件时才加 --live（4 个 IMAP 直连，约 2-15s）
mail-guard brief --live --hours 6

# 仅当需要程序化处理时才用 JSON（体积更大，按需取）
mail-guard brief --json --limit 2
```

**委派提示词模板**（子代理只跑命令、原样回传）：

> 执行 `mail-guard brief -n 5 --hours 24`，把标准输出原样返回；不要分析、不要改写、不要打开或预取任何链接。

**升级到 query 的唯一条件**：`brief` 显示缓存滞后/无命中，或需要关键词、发件人、主题、垃圾箱、全文检索。

```bash
# 关键词检索（找验证码、通知、动态口令）
mail-guard query --keyword "验证码" --limit 3

# 按主题 / 发件人检索并输出完整正文
mail-guard query --subject "GitHub" --limit 3
mail-guard query --from "anthropic.com" --limit 2 --full

# 检查垃圾邮件箱（怀疑重要邮件被误判时）
mail-guard query --account qq --folder Junk --limit 3

# 检索过去 N 天内的邮件（默认 30 天）
mail-guard query --days 7 --limit 5

# 强制直连刷新并看完整正文
mail-guard query --account outlook --limit 1 --live
```

**输出纪律**：`brief` 之后不得再叠加同类查询；确需多轮检索时每轮只加一个过滤条件。主代理收到子代理原文后再整理，同一任务不得重复委派。

> [!WARNING]
> **要找回「几个月前那封邮件」时，`query --keyword` 帮不上忙，直接跳到 §5 全库检索。**
> `query --keyword` 只在最新 `limit*5` 封信头窗口内过滤，旧邮件一律搜不到、且静默返回空，极易被误判成「这封邮件不存在」。

### 2. 每日跨邮箱智能摘要与待办提炼

系统定期全自动扫描所有邮箱，由大模型识别**待办事项 (Action Items)** 与 **重要告警 (Important Alerts)**，过滤营销噪音：

```bash
# 手动触发一次增量汇总（默认过去 8 小时）
mail-guard summary

# 演练模式（仅终端打印，不写本地简报文件、不发推送）
mail-guard summary --dry-run

# 扫描过去指定小时数（如过去 24 小时）
mail-guard summary --hours 24

# 全量无时间限制扫描
mail-guard summary --all-time

# 无重要邮件时也强制发送平安通报
mail-guard summary --always-notify
```

### 3. 后台守护服务与排班管理

```bash
# 查看服务运行状态与监听进程
mail-guard daemon status

# 启动后台守护
mail-guard daemon start

# 重启后台监听并自动应用排班
mail-guard daemon restart

# 停止后台监听
mail-guard daemon stop

# 查看当前每日汇总排班时刻表
mail-guard daemon schedule

# 修改 mail-guard.env 后，同步排班至系统服务（launchd / systemd）
mail-guard daemon schedule --apply

# 实时查看监听日志
mail-guard daemon logs

# 查看定时汇总日志
mail-guard daemon logs --summary
```

> **排班调整 SOP**：编辑 `~/.config/mail-guard/mail-guard.env` 中的 `SUMMARY_SCHEDULE="08:30, 12:00, 15:30, 18:30, 21:30, 00:30"` -> 执行 `mail-guard daemon schedule --apply` -> 执行 `mail-guard daemon schedule` 验证。

### 4. 模型路由、账户与连通性自检

```bash
# 查看大模型调度模式与本地已安装 Harness（Claude / Codex / Kimi / AGY / DSH）
mail-guard model

# 执行端到端轻量结构化提取测试与测速
mail-guard model test

# 查看已配置邮箱账户清单
mail-guard account list

# 邮箱连接连通性全面测试
mail-guard account test

# 微软账户重新授权（Device Code 流程）
mail-guard account auth-ms

# 测试全通道消息推送连通性（桌面弹窗 / harness-notify / 飞书 / Bark）
mail-guard notify

# 运行端到端全链路自检流水线
mail-guard test

# 查看系统各项配置与存储文件路径
mail-guard config
```

### 5. 全库检索：找旧邮件 / 忘了发件人 / 忘了平台名

> [!IMPORTANT]
> **`mail-guard query --keyword` 不是全库检索。** 实现在 `mail-guard/scripts/query_mail.py:315-316`：只取「最新 `limit*5` 封」的 UID 作为扫描窗口，再在 `:340` 只抓其中最新 `limit` 封做本地关键词匹配（`:356`）。
> 后果：几个月前的邮件**永远命中不到**，命令还**正常退出、返回空结果**——看起来就像「没有这封邮件」。这是本 skill 最容易误判的坑。
> 同理，`cache/mails.db` 每账号只保留最新 30 封、`summaries/` 只有简报，**都不是历史检索数据源**，不要在里面翻旧邮件。

**触发场景**：用户说「几个月前那封邮件」「我忘了这个平台/服务叫什么」「正文里提到过 X」「当时邮件里有内容提到 Y」。

**唯一可靠路径**：直连 IMAP 做全库扫描。本 skill 自带 `scripts/gmail_deep.py`（单连接、批量 fetch、断点续跑、全程 `BODY.PEEK` 只读，不回显凭据）：

```bash
S=~/.agents/skill-tiers/library/weicoz-mail-guard/scripts/gmail_deep.py

# 0) 确认账号与「全部邮件」文件夹（Gmail 本地化，见下方坑 1）
python3 $S folders gmail1

# 1) 聚合全库发件域名，按封数升序 —— 稀有发件人就是注册/欢迎/产品邮件的藏身处
python3 $S domains gmail1

# 2) 只对候选发件人抓正文，人工扫读关键词（中文内容必须走这一步）
python3 $S body gmail1 'from:ploy.ai' --chars 3000

# 3) 命中后再精确扩展该发件人的全部邮件
python3 $S list gmail1 'from:ploy.ai'
python3 $S body gmail1 'uid:97802,97849'
```

**为什么是「聚合发件域名」而不是直接关键词搜**（两个反直觉点，实测踩过）：

1. **`from:` 只匹配地址与显示名，不匹配正文**。凭记忆猜平台名（lovable / durable / wegic / base44 / bolt / wix / hostinger / framer / 10web / b12 / mixo / dorik …）逐个 `from:` 探测**全部 0 命中**是常态，不代表邮件不存在。
2. **目标邮件正文很可能是中文**，而 Gmail 的 `X-GM-RAW` **不接受非 ASCII 关键词**（`CHARSET UTF-8` 也照样 `BAD Could not parse command`）。用英文词（如 `coffee`）全库搜到 48 封，全是营销简报——真正的目标邮件正文写的是「办公室挂耳咖啡」。**中文内容只能靠读候选正文，不能靠英文全文检索。**

**实证效率**：5,603 封 → 209 个发件域名（其中 126 个 ≤4 封）→ 锁定 7 封目标邮件，全程约 3 分钟。若按「猜平台名逐个 `from:` 探测」的路子，40 个候选全部落空。

**Gmail IMAP 直连的 4 个硬坑**（`gmail_deep.py` 已内置规避，手写脚本时必踩）：

| # | 现象（原始报错） | 原因 | 正确做法 |
|---|---|---|---|
| 1 | `EXAMINE command error: BAD [b'Could not parse command']`，且 `LOGOUT` 前看不到任何邮件 | 硬编码 `[Gmail]/All Mail`，但中文账号的「全部邮件」是本地化名 `[Gmail]/&YkBnCZCuTvY-` | 遍历 `LIST`，取带 `\All` 属性的那行（`gmail_deep.py folders` 可直接打印） |
| 2 | `EXAMINE command error: BAD [b'Could not parse command']`，本地化名已找对 | 文件夹名含空格，`select()` 未加引号，被当成两个参数 | `mail.select(f'"{folder}"', readonly=True)`，**必须连同引号一起传** |
| 3 | `UID command error: BAD [b'Could not parse command']` | 中文/非 ASCII 关键词走 `X-GM-RAW`，加 `CHARSET UTF-8` 也没用 | 只用 ASCII 查询；中文命中靠本地正文过滤 |
| 4 | `ssl.SSLEOFError: [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1082)` | Gmail 对短时间多次重连限流（`query --live` 同样中招） | 单连接 + 批量 fetch（100/批）；等待约 150 秒自愈，见排障 SOP 第 4 条 |

---

## 异常诊断与自愈排障 SOP

1. **未收到验证码 / 漏信排查**（按序，前一步无果再走下一步）：
   - 步 1：`mail-guard brief --hours 6 -n 3` —— 一次调用看最新信件、缓存水位与守护健康；
   - 步 2：若缓存滞后或无命中，`mail-guard brief --live --hours 6 -n 3` 直连刷新；
   - 步 3：仍无则查垃圾箱 `mail-guard query --account <acc> --folder Junk --limit 3`；
   - 步 4：`mail-guard daemon logs` 查是否因关键词过滤被跳过；仅在怀疑守护异常时才跑 `mail-guard daemon status`。
2. **微软 Outlook 鉴权失败 / Token 过期**：
   - 执行 `mail-guard account auth-ms`；
   - **立即提取输出中的 `verification_uri` (`https://microsoft.com/devicelogin`) 与 `user_code` 提示用户在浏览器完成授权**；
   - 授权成功后执行 `mail-guard daemon restart`。
3. **海外邮箱代理异常 (Gmail / Outlook 握手超时或 403 Port Forbidden)**：
   - 检查本地代理端口：`nc -zv 127.0.0.1 7897`；
   - 确保代理出站节点放通 IMAP SSL `993` 端口（机房/住宅拦截 993 端口会导致 `WRONG_VERSION_NUMBER` 报错）；
   - 在代理客户端（如 Bettbox / Clash）中切换为全端口支持节点（如中转节点）；
   - 如需更改代理端口，编辑 `~/.config/mail-guard/accounts.json` 中的 `"proxy"` 字段后执行 `mail-guard daemon restart`。
4. **IMAP 限流：`SSL: UNEXPECTED_EOF_WHILE_READING`（Gmail 高发，`--live` 与自写脚本都会中招）**：
   - **先判性质**：`curl -x socks5h://127.0.0.1:7897 -sI https://google.com` 能返回 `HTTP/2 204`（或任意响应）即证明**代理正常**，问题在 Gmail 服务端限流，不是网络/代理故障，别去改 `accounts.json`。
   - **典型诱因**：短时间内反复「连上→搜一封→断开」。`brief --live`、`query --live`、循环逐封 `FETCH` 都算。
   - **处置**：停止重试，等待约 **150 秒**后单次重连；重连后**一个连接跑完全部批量操作**（`UID FETCH` 用逗号拼接，100 封/批），不要每封开关连接。
   - **取数建议**：历史检索一律走 §5 全库检索 里的 `gmail_deep.py`，它内置单连接批量 + 重连退避。
   - 报错原文留档：`ssl.SSLEOFError: [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1082)`。
