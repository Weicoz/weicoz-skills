---
name: weicoz-apple-purchase-unblock
version: 1.0.0
description: >
  处理外区 Apple ID（土耳其区、美区、日区、港区等）内购或高额订阅被风控拦截
  （"Purchase Not Completed" / "Your Purchase Could Not Be Completed"）的官方
  申诉与真人客服核验流程：通过 ego-browser 直达账号所属地区英文通道
  （如 en_TR），预填 getsupport.apple.com 的 Review Transaction 自助审核表单
  （≤250 字符），按拟人慢速短句节奏接入 Live Chat 确认后台状态、Support PIN
  核验与 24–72 小时冷却纪律。凡用户提到土区/外区苹果 ID 限制消费、无法购买、
  Purchase Not Completed、联系苹果官方客服解封、提交 Apple 交易审核或
  Review Transaction 时务必使用此 skill。
whenToUse: 用户遇到土区或任意外区 Apple ID 无法内购/订阅（如 Google AI Ultra、X Premium、ChatGPT Plus、Claude Pro 等）、弹窗提示 Purchase Not Completed / Your Purchase Could Not Be Completed，或需要走苹果官方英文客服与自助审核表单解除消费风控时使用。
---

# 外区 Apple ID 购买风控申诉（weicoz-apple-purchase-unblock）v1.0.0

目标：安全、合规地完成外区 Apple ID 购买风控的官方自助审核提交（`Review Transaction`），并在必要时通过所属地区英文 `Live Chat` 完成后台状态核验与等待时长确认。

## 安全与授权边界

- **必须由用户亲自接管（调用 `await task.handOff()`）**：
  - Apple Account 登录密码、6 位双重认证（2FA）验证码。
  - 最终点击提交申诉表单（`Continue`）。
  - 浏览器原生通知权限弹窗（`notifications` 提示会自动将 TaskSpace 切为 `user_control`）。
  - 客服索要银行卡、身份证、购买凭证、礼品卡卡密或收据截图时，立即暂停交用户决定。
- **严禁落盘或回显**：密码、2FA 验证码、银行卡信息、礼品卡卡密、临时 `Support PIN` 明文不得写入记忆、文档、日志或提交到仓库。
- **诚实红线**：不得虚构居住地、当地地址、银行通话记录或交易证明。遇到客服追问不确定事实时，立即停手问用户。
- **地区隔离原则**：国区客服无权处理外区账号风控，必须切换到**账号所属国家 + `English`** 通道。

## 前置检查

- 浏览器操作前先读 `~/.agents/rules/tools.md` 与 `ego-browser` Skill 指引（运行 `ego-browser skill`）。
- 向用户确认三项信息（缺失才问）：
  1. 账号所属国家/地区（决定 `locale`，如土耳其 `en_TR`、美国 `en_US`）。
  2. 账号邮箱与账户姓名（`First Name` / `Last Name`）。
  3. 拟购买的订阅或内购名称，以及是否已在手机弹窗上提交过自助审核表单（未确认前不得假设已提交）。

## 1. 官方核心入口与路径

| 目标 | 入口 / 路径 |
| --- | --- |
| 地区英文支持直达 | `https://getsupport.apple.com/products?locale=<locale>&webReturn=true`（土耳其 `en_TR`、美国 `en_US`、日本 `en_JP`、香港 `en_HK`、英国 `en_GB`） |
| 分类路径 | `App Store` → `Subscriptions & Purchases` → `Unable to purchase` → `Continue` |
| 通道 A：自助审核表单（核心必交） | 在 `/solutions` 点 `Review Transaction` 的 `Get started`（`button[data-testid="solution-REFER.TRNSUNBL-button"]`）→ `https://getsupport.apple.com/solutions/unblock-transaction` |
| 通道 B：真人在线客服（核验状态用） | 在 `/solutions` 滑到底部点 `Get more help` → `Live Chat` → `https://getsupport.apple.com/solutions/chat` |
| 临时 `Support PIN` | 登录 `https://account.apple.com/account/manage/section/information` → 页底 `Support PIN` / `支持 PIN` → `Generate PIN` / `生成 PIN` |

> **关键机制（官方实测）**：Apple Support 一线及高级客服均**不能代提、不能加急、不能升级转接**购买审核，必须由用户端提交；`getsupport.apple.com` 的 `Review Transaction` 网页表单可替代在手机上重复点购买触发弹窗。

## 2. 执行流程

### 步骤 A：打开支持页与账户页（双标签页）

1. 用 `ego-browser` 创建单个 TaskSpace（例如 `apple-purchase-unblock`）。
2. `p1` 打开 `https://getsupport.apple.com/products?locale=<locale>&webReturn=true`。
3. `p2` 打开 `https://account.apple.com/sign-in`（若已登录可直接读姓名与备用生成 `Support PIN`）。
4. 若 `p2` 未登录，可预填账号邮箱并点「继续」，停在密码框后调用 `task.handOff()` 交用户完成密码与 2FA 登录。

### 步骤 B：接入 Live Chat 核验后台状态（按需）

> 适用场景：用户不确定是否已有待审工单、或希望由客服后台确认无遗留异常、确认等待时间与工单是否入队。若用户只需提交表单，可直接跳到步骤 C。

1. 在 `p1` 走完 `App Store` → `Subscriptions & Purchases` → `Unable to purchase` → `Continue` → 页底 `Get more help` → `Live Chat`。
2. 在 `/solutions/chat` 核对并填入 `First Name`、`Last Name`、`Email`；未获用户明确要求代点时停在 `Continue` 前交用户点。
3. 点击 `Continue` 后若弹出浏览器通知权限提示（`notifications`），提醒用户选择允许或屏蔽，待用户回复后再 `takeOverTaskSpace` 接管聊天窗（`chatsupport.apple.com`）。
4. **真人对话节奏与拟人规范**：
   - 读完对方消息先停顿 3–5 秒再开始输入；逐字输入加随机延迟（约 `50–120ms/字`），禁止瞬时粘贴。
   - **每条消息保持极简（≤12 词）**，随性口语、可省大写（例：`can i use the web form instead?`、`just submitted it, says up to 72h. can u see it?`）。
   - 若对方显示 `is typing ...`，等其发完连发气泡再回复。
   - 态度冷静、坚定、适度表达不便与不满（不粗鲁、不威胁），直指三件事：① 后台是否已有历史/待审申诉；② 明确等待时长（24–72h）；③ 提交后后台是否确认入队。
5. **发送前 5 项自检清单**（每次发送前必须逐条核对）：
   1. 精准回应对方上一句且足够短（≤12 词，像真人随手打字）。
   2. 无敏感词：`gift card` / `cross-region` / `proxy` / `reseller` / `China` / 代购 / 黑卡。
   3. 无虚构事实（不编地址、不编既往提交记录、不编银行通话）。
   4. 无越界凭据泄露（仅白名单内的姓名、邮箱与临时 4 位 `Support PIN`）。
   5. 有任何不确定内容时立即停手问用户，不得擅自发送。
6. 若客服要求提供临时 4 位 `Support PIN`：在 `p2` 点 `Support PIN` → `Generate PIN`，轮询 `[role="dialog"]` 等「正在更新…」变成 4 位数字后，慢速发给官方客服聊天窗。

### 步骤 C：预填并提交 `Review Transaction` 自助表单

1. 在 `p1` 回到 `https://getsupport.apple.com/solutions`（确保是对应账号地区 + `English`）。
2. 点击 `Review Transaction` 卡片内的 `Get started`（`button[data-testid="solution-REFER.TRNSUNBL-button"]`），进入 `/solutions/unblock-transaction`。
3. 核对页面右上角登录姓名是否为目标账号。
4. 在 `Additional Details`（`textarea#Q277024`，`maxlength="250"`）填入英文说明（将 `<PLAN_NAME>` 替换为实际订阅/内购名，检查总长度 ≤250 字符）：

```text
I am trying to subscribe to the <PLAN_NAME> plan, but the transaction was blocked by a "Purchase Not Completed" error telling me to contact support. This is my own authorized purchase. Please review and lift the restriction. Thanks.
```

5. 用 `page.evaluate()` 回读文本框内容确认长度 ≤250 且文本一致，调用 `task.handOff()` 交由用户亲手点击 **`Continue`** 提交。
6. 用户提交后读取 `/solutions/unblock-transaction/confirmation` 确认文案与最长等待时间（通常 `up to 72 hours`）。
7. 若 Live Chat 仍在线，发一条短句请客服后台复核入队（如 `just submitted it, says up to 72h. can u see it?`），完成后礼貌收尾（如 `nope thats all, thanks!`）。

### 步骤 D：收尾与等待纪律

- 关闭不需要的账户标签页；按用户需要通过 `task.finish({ keep: [...] })` 保留确认页与聊天记录，勿误关用户自开标签页。
- 向用户明确写出提交时间与满 72 小时节点，并强调等待纪律：
  - **72 小时内（或收到 `Apple Account Review is Complete` 邮件前）**：
    - 不得在手机/网页重试购买或升级（官方明确提示会打断审核流程）。
    - 不得换设备登录硬点、不得继续充值礼品卡。
    - 不得短期反复联系客服催单或重提表单（社区存在重复申诉触发永封案例）。
- **解封后下单建议**：收到审核完成邮件后，在 iOS `设置 → Apple Account → 订阅 → 查看所有方案（See All Plans）` 中切换目标套餐；充完大额礼品卡先静置数小时再买，优先先做小额消费降低二次风控概率。

## 常见坑与 `ego-browser` 排查

- **闲置超时弹窗**：在 `getsupport.apple.com` 停留约 30 分钟以上会出现 `.modal-overlay-container`（`It looks like you’ve been inactive for a while.`）拦截点击；直接刷新重走 `locale` 入口即可恢复。
- **两个同名 `Get started` 按钮**：`/solutions` 页同时有 `Add or Edit Payment Method` 与 `Review Transaction`；务必用 `button[data-testid="solution-REFER.TRNSUNBL-button"]` 或 `aria-label="Get started (Review Transaction) "` 精准定位。
- **`Support PIN` 异步加载**：点击「生成 PIN」后弹窗先显示 `正在更新…`，需轮询 `[role="dialog"]` 直到匹配 `/\b(\d{4})\b/`。
- **不要假定已提交**：手机弹窗的 `Continue` 与网页 `Review Transaction` 是同一审核队列；未向用户确认前不得对客服谎称已提交。
- **用户手动接管浏览器**：遇 `Control of this task space is with the user` 硬停报错时立即停手，等用户明确回复「继续」后再 `takeOverTaskSpace`。

## 交付格式

```text
<受控状态词>：<结果摘要>
- Case ID / 客服：<若有，如无则省略>
- 提交结果：<确认页原文要点与目标邮箱脱敏/说明>
- 预计节点：<提交时间 + 72 小时节点>
- 等待纪律：<提醒 72h 内禁重试>
- 验证状态：已验证 <项>；未验证 <最终邮件与解封结果>
- 页面状态：<保留或关闭的标签页>
```
