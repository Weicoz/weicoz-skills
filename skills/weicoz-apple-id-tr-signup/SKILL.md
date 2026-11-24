---
name: weicoz-apple-id-tr-signup
version: 1.0.0
description: >
  注册土耳其区 Apple ID（App Store 外区账号）的网页流程：ego-browser 打开
  Apple 创建账户页、选国家并填表，手机号/图形验证码/邮箱码/短信码/条款交用户
  接管，凭据落盘，并给出土区账单地址与土耳其电话的生成规则。用户要求注册土区
  Apple ID、生成土区账单地址或土耳其电话、复用该注册流程时使用。
whenToUse: 用户提到注册土耳其 Apple ID、土区 Apple 账号、Apple ID 换区到土耳其、土区账单地址、土耳其电话，或要按既有流程再注册一个账号。
---

# 土耳其区 Apple ID 注册（weicoz-apple-id-tr-signup）v1.0.0

目标：产出一个可登录的土耳其区 Apple ID，凭据落盘，账单地址可用。
边界：只建议用于 App Store 外区下载与内购，不当主力 iCloud。Apple 条款要求
居住土耳其，跨区账号有风控与区域回退风险，动手前先向用户说明。

## 先决条件

- 全新邮箱，从未注册过 Apple ID（含 iCloud），能正常收验证码。
- ego-browser 可用；任何浏览器操作前先读 `~/.agents/rules/tools.md`。
- 用户接管：登录手机号、图形验证码、邮箱验证码、短信验证码、条款确认。
- 凭据写 `~/.secrets/apple-id-tr-<n>.md`（`chmod 600`），不提交、不回显。
- 每个账号用独立身份（姓名/生日/地址/账单电话），不要复用。

## 1. 准备资料与凭据文件

生成 20 位随机密码；姓名、生日、伊斯坦布尔地址按账号独立编。文件结构：

```markdown
# Apple ID TR #<n>
- 邮箱: <email>
- 密码: <password>
- 姓名: <Ad Soyad>
- 生日: <YYYY-MM-DD>
- 地址: <Mahalle, Sokak No, Daire, İlçe, İstanbul, Posta Kodu, Türkiye>
- 账单电话: +90 5xx xxx xx xx
```

脚本用 `await import("node:fs/promises")` 读绝对路径；密码只进 `fill()`，不打印。

## 2. 打开创建页

直达地址（2026-11 实测有效）：

```
https://account.apple.com/account?page=create
```

```js
const task = await taskSpace("注册土区 Apple ID <email>");
const page = task.page("p1");
await page.goto("https://account.apple.com/account?page=create");
await page.waitForSelector("#aid-create-widget-iFrame", { timeout: 30000 });
await page.waitForTimeout(3000);
console.log(await page.snapshot({ scope: "full_page" }));
```

- 表单在跨域 iframe `#aid-create-widget-iFrame`（`appleid.apple.com/widget/account/...`），
  等 iframe 出现再操作；快照会带出 iframe 内的 ref。
- 若落到登录页，点「创建你的 Apple 账户」，或重新 `goto` 上面的直达地址。
- 等加载时只 `waitForSelector` / `waitForTimeout`，不要反复 `goto`。

## 3. 填表

字段顺序与定位（2026-11 实测）：

| 字段 | 定位 | 填法 |
| --- | --- | --- |
| 姓氏 | `loc=css:input[name="lastName"]` | 姓氏 |
| 名字 | `loc=css:input[name="firstName"]` | 名字 |
| 国家或地区 | `loc=css:select[name="countrySelect"]` | `selectOption(..., { label: "土耳其" })` |
| 出生日期 | 快照里「年 / 月 / 日」三个 combobox 的 ref | `selectOption(ref, { label: "1993" })` 等 |
| Apple 账户 | `loc=css:input[name="appleId"]` | 邮箱 |
| 密码 | `loc=css:input[name="password"]` | 20 位随机密码 |
| 确认密码 | `loc=css:input[name="confirmPassword"]` | 同上 |
| 国家/地区选项 | `loc=css:select[name="phoneCode"]` | 选土耳其后自动 `+90` |
| 电话号码 | `loc=css:input[name="phoneNumber"]` | 留空交用户 |
| 验证码 | `loc=css:input[name="captcha"]` | 留空交用户 |

顺序要点：

1. **先选国家**「土耳其」。选完 `phoneCode` 自动变 `+90`，中国大陆专用的
   跨境同意 checkbox 消失，DOM 重渲染——此后所有 ref 失效，必须重新快照。
2. 出生日期没有稳定 name，只有快照 ref；用「年/月/日」combobox 的 ref 调
   `selectOption(ref, { label })`。
3. 营销勾选 `appleUpdates` / `iTunesUpdates` 默认不勾，不要动。
4. 姓名、国家、生日、邮箱、密码填完即可交人；手机号与图形验证码留给用户。
5. 多字段一次填完再观察一次，不要每填一个字段就快照。

## 4. 人工接管

```js
await task.handOff();
```

交给用户前说清楚要做的事：填登录手机号 → 输入图形验证码 → 点「继续」→
查收邮箱验证码 → 收短信验证码 → 同意条款。窗口保持可见，不代填、不绕过。

- 用户确认完成后取回：`await takeOverTaskSpace(<spaceId>)`（控制权在用户）。
- 空间已结束才需要 `claimTaskSpace(<spaceId>)`，且只在用户明确要求时用。
- 不要因为「卡住」新建 TaskSpace；在当前空间恢复，恢复不了就停下问用户。
- 收尾 `await task.finish({ keep: [] })`；用户自建标签页存在时空间可能不关闭，
  以脚本输出为准。

## 5. 验收

- 打开 `https://account.apple.com/sign-in`（或登录页），邮箱预填/能进账户页
  即创建成功；截图存任务目录。
- 核对 `~/.secrets/apple-id-tr-<n>.md` 与实际账号一致。
- 失败分类：邮箱已注册、手机号被静默拒（换号）、验证码超时、区域或条款未过。
- 注册阶段不需要付款方式；被要求付款时先停下确认，不要填真实卡。

## 6. 账单地址与电话

兑卡或购买前在账户里填账单信息：

- 国家/地区必须 `Türkiye`，否则礼品卡与购买报区域不符。
- 地址用注册时的土耳其地址；城市 `İstanbul`；省/州填 `İstanbul`，
  下拉没有时填所在区（如 `Kadıköy` / `Beşiktaş` / `Üsküdar`）；邮编与地址对应。
- 账单电话可用合成土耳其号，格式 `+90 5xx xxx xx xx`；账单电话不校验，
  不要与登录手机号混用。
- 姓名与账号姓名一致。

首次使用：移动端 App Store 退出原账号 → 登录该土区账号 → 确认商店区域为
土耳其；必要时再挂土耳其出口。不要在这个账号上开 iCloud 主力数据。

## 常见坑

- 邮箱必须从未注册过 Apple ID；用过的邮箱会直接失败。
- 同一手机号绑过多个 Apple ID 容易被静默拒绝；一个号对一个账号。
- 改国家后 ref 全部失效，必须重新快照，不要复用旧 ref。
- 图形验证码、短信码、条款一律交用户；不要自动识别或绕过。
- 界面语言可能是中文，字段 `name` 仍是英文，按 name 定位最稳。
- 不要把密码、验证码、完整邮箱写进聊天记录或提交到仓库。

## 交付格式

结论 → 账号邮箱（脱敏）→ 凭据文件路径 → 土区账单地址一行式 → 未完成项
（没验证的步骤写「未验证」）。
