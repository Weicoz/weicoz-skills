---
name: weicoz-apple-id-signup
version: 1.1.0
description: >
  注册任意国家/地区 Apple ID（App Store 外区账号）的网页流程：ego-browser 打开
  Apple 创建账户页、按目标区域选国家并填表，手机号/图形验证码/邮箱码/短信码/
  条款交用户接管，凭据落盘；并按账号区域生成格式合法的账单地址与电话（TR、US、
  JP、HK、UK、DE、SG 等模板，其他国家按同一方法推导）。用户要求注册外区
  Apple ID、给外区账号生成账单地址或外区电话时使用。
whenToUse: 用户提到注册外区 Apple ID（土耳其、美国、日本、香港、英国等）、Apple ID 换区、外区账单地址、外区电话，或按既有流程再注册一个账号。
---

# 外区 Apple ID 注册与账单地址（weicoz-apple-id-signup）v1.1.0

目标：产出可登录的指定区域 Apple ID，凭据与账单信息落盘。
替代 `weicoz-apple-id-tr-signup`（仅土耳其，已退役）。
边界：只建议用于 App Store 外区下载与内购，不当主力 iCloud。Apple 条款要求
居住在该区域，跨区账号有风控与区域回退风险，动手前先向用户说明。

## 先决条件

- 目标区域与全新邮箱（从未注册过 Apple ID，含 iCloud），能正常收验证码。
- ego-browser 可用；任何浏览器操作前先读 `~/.agents/rules/tools.md`。
- 用户接管：登录手机号、图形验证码、邮箱验证码、短信验证码、条款确认。
- 凭据写 `~/.secrets/apple-id-<region>-<n>.md`（`chmod 600`），不提交、不回显。
- 每个账号独立身份（姓名/生日/地址/账单电话），不要复用。

## 0. 先定区域

区域决定商店货币、礼品卡区域、账单国家、地址与电话格式。用户没指定就先问。
常见区域速查（国家选项按界面语言取文本）：

| 区域 | 国家选项（中 / 英） | 货币 | 邮编示例 | 电话 | 地址顺序 |
| --- | --- | --- | --- | --- | --- |
| 土耳其 | 土耳其 / Türkiye（Turkey） | TRY | 34710 | +90 | Mahalle, Sokak No, Daire, İlçe/İl |
| 美国 | 美国 / United States | USD | 10001 或 10001-0001 | +1 | 街道, Apt, City, ST, ZIP |
| 日本 | 日本 / Japan | JPY | 150-0001 | +81 | 都道府県, 市区町村, 番地, 建物名 |
| 中国香港 | 中国香港 / Hong Kong | HKD | 无 | +852 | 室/楼层/大厦, 街道, 区 |
| 中国台湾 | 台灣 / Taiwan | TWD | 110 或 11061 | +886 | 縣市, 區, 路/段/巷/弄/號/樓 |
| 英国 | 英国 / United Kingdom | GBP | SW1A 1AA | +44 | 门牌街道, City, Postcode |
| 德国 | 德国 / Germany | EUR | 10117 | +49 | Straße + Hausnummer, PLZ Stadt |
| 法国 | 法国 / France | EUR | 75001 | +33 | 门牌街道, 邮编 城市 |
| 新加坡 | 新加坡 / Singapore | SGD | 079903 | +65 | Blk/Street #unit, Singapore 邮编 |
| 加拿大 | 加拿大 / Canada | CAD | M5X 1A9 | +1 | 街道, City, Province, Postal |
| 澳大利亚 | 澳大利亚 / Australia | AUD | 2000 | +61 | 街道, Suburb STATE Postcode |
| 韩国 | 韩国 / South Korea | KRW | 04524 | +82 | 道/市, 区, 路名, 门牌, 楼层 |
| 巴西 | 巴西 / Brazil | BRL | 01310-100 | +55 | 街道, 门牌, 区, 城市-州, CEP |
| 印度 | 印度 / India | INR | 400001 | +91 | 门牌, 街道, 区, 城市, 州, PIN |
| 阿联酋 | 阿联酋 / United Arab Emirates | AED | 无 | +971 | 公寓/大厦, 街道, 区, 酋长国 |

其他国家：按「英文国名 + postal code 格式 + 电话区号 + 地址顺序」各查一次再编，
不要套用土耳其模板。

## 1. 凭据与身份

生成 20 位随机密码；姓名、生日、地址按账号独立编。文件结构：

```markdown
# Apple ID <REGION> #<n>
- 区域: <Turkey / United States / ...>
- 邮箱: <email>
- 密码: <password>
- 姓名: <Name>
- 生日: <YYYY-MM-DD>
- 地址: <一行式账单地址>
- 账单电话: <+区号 ...>
```

脚本用 `await import("node:fs/promises")` 读绝对路径；密码只进 `fill()`，不打印。

## 2. 打开创建页

直达地址（2026-11 实测有效，任意区域通用）：

```
https://account.apple.com/account?page=create
```

```js
const task = await taskSpace("注册<REGION> Apple ID <email>");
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

## 3. 填表（区域通用）

| 字段 | 定位 | 填法 |
| --- | --- | --- |
| 姓氏 | `loc=css:input[name="lastName"]` | 姓氏 |
| 名字 | `loc=css:input[name="firstName"]` | 名字 |
| 国家或地区 | `loc=css:select[name="countrySelect"]` | `selectOption(..., { label })`，见上表 |
| 出生日期 | 快照里「年 / 月 / 日」三个 combobox 的 ref | `selectOption(ref, { label: "1993" })` 等 |
| Apple 账户 | `loc=css:input[name="appleId"]` | 邮箱 |
| 密码 | `loc=css:input[name="password"]` | 20 位随机密码 |
| 确认密码 | `loc=css:input[name="confirmPassword"]` | 同上 |
| 国家/地区选项 | `loc=css:select[name="phoneCode"]` | 选国家后自动变该区号 |
| 电话号码 | `loc=css:input[name="phoneNumber"]` | 留空交用户 |
| 验证码 | `loc=css:input[name="captcha"]` | 留空交用户 |

要点：

1. **先选国家**。`label` 用上表；中文界面用中文名，英文界面用英文名
   （如 `Türkiye` / `Turkey`）。选完 `phoneCode` 自动变该区号。
2. 中国大陆专用的跨境同意 checkbox 只在选「中国大陆」时出现，其他区域没有。
3. 选国家后 DOM 重渲染，**所有 ref 失效**，必须重新快照。
4. 出生日期没有稳定 name，只有快照 ref；用「年/月/日」combobox 的 ref 调
   `selectOption(ref, { label })`。
5. 营销勾选 `appleUpdates` / `iTunesUpdates` 默认不勾，不要动。
6. 姓名、国家、生日、邮箱、密码填完即可交人；手机号与图形验证码留给用户。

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
- 在 App Store 或「设置 → 媒体与购买项目 → 查看账户」确认国家/地区与货币正确。
- 核对 `~/.secrets/apple-id-<region>-<n>.md` 与实际账号一致。
- 失败分类：邮箱已注册、手机号被静默拒（换号）、验证码超时、区域或条款未过。
- 注册阶段不需要付款方式；被要求付款时先停下确认，不要填真实卡。

## 6. 生成账单地址

地址不核验门牌，但必须格式合法、与商店区域一致，否则兑卡与购买报区域不符。

步骤：

1. 选该国真实城市与区/州（首都或大城市），城市、州、邮编自洽。
2. 编街道名 + 门牌；单元/楼层/大厦可选，放地址行2。
3. 邮编按该国格式，生成后用正则自检：
   - 美国 `^\d{5}(-\d{4})?$`；加拿大 `^[A-Z]\d[A-Z] \d[A-Z]\d$`
   - 英国 `^[A-Z]{1,2}\d[A-Z\d]? \d[A-Z]{2}$`；日本 `^\d{3}-\d{4}$`
   - 德国/法国/土耳其/韩国/新加坡/澳大利亚/巴西/印度：纯数字，位数见上表
   - 香港/阿联酋：无邮编，填 `000000` 或留空
4. 姓名沿用账号姓名；账单电话用该国格式的合成号，优先保留虚构号段
   （如美国 `555-01xx`、英国 `07700 900xxx`），不必能接通，不要与登录手机号相同。
5. 输出字段清单 + 一行式，写入凭据文件。

表单字段顺序：姓名 / 地址行1 / 地址行2 / 城市 / 省州 / 邮编 / 国家 / 电话。

一行式示例：

- TR `Mehmet Yilmaz, Caferağa Mahallesi Moda Caddesi No:42 D:7, Kadıköy, İstanbul 34710, Türkiye`
- US `John Smith, 350 5th Ave Apt 12B, New York, NY 10118, United States`
- JP `山田 太郎, 〒150-0001 東京都渋谷区神宮前1-2-3 ハイツ神宮402, Japan`
- HK `Chan Tai Man, Flat B, 12/F, 88 Hennessy Road, Wan Chai, Hong Kong`
- UK `James Brown, 221B Baker Street, London, NW1 6XE, United Kingdom`
- DE `Max Müller, Friedrichstraße 12, 10117 Berlin, Germany`
- SG `Tan Wei, 10 Anson Road #12-01, Singapore 079903`
- CA `Emily Chen, 100 King St W Unit 900, Toronto, ON M5X 1A9, Canada`

区域注意：

- 账单国家必须 = 商店区域；美国州会影响销售税，州、城市、邮编要自洽。
- 日本地址必须含番地；香港、阿联酋没有邮编。
- 巴西 CPF、印度本地信息等只有购买阶段才可能要，遇到再问用户，不编造税号。
- 电话只用于账单，不校验；不要编需要实名的字段。

## 7. 首次使用与兑卡

移动端 App Store 退出原账号 → 登录新账号 → 确认商店区域与货币 →
兑换该区礼品卡（区域必须一致）→ 再购买。不要在这个账号上开 iCloud 主力数据。

## 常见坑

- 邮箱必须从未注册过 Apple ID；用过的邮箱会直接失败。
- 同一手机号绑过多个 Apple ID 容易被静默拒绝；一个号对一个账号。
- 改国家后 ref 全部失效，必须重新快照，不要复用旧 ref。
- 图形验证码、短信码、条款一律交用户；不要自动识别或绕过。
- 界面语言可能是中文，字段 `name` 仍是英文，按 name 定位最稳。
- 不同区域条款、税费、支付方式不同，别把 A 区地址填到 B 区账号。
- 不要把密码、验证码、完整邮箱写进聊天记录或提交到仓库。

## 交付格式

结论 → 区域 → 账号邮箱（脱敏）→ 凭据文件路径 → 账单字段 + 一行式 →
未完成项（没验证的步骤写「未验证」）。
