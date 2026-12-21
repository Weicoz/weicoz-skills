# weicoz-apple-purchase-unblock

面向 AI Agent（支持 DSH、Codex、Claude Code、Antigravity、Kimi Code）的外区 Apple ID 购买风控申诉标准流程。

当土耳其区、美区、日区、港区等外区 Apple ID 在高额订阅或内购时弹出 `Purchase Not Completed` / `Your Purchase Could Not Be Completed`，本 Skill 指导 Agent 通过 `ego-browser` 直达账号所属地区英文官方通道，协助预填 `Review Transaction` 自助审核表单，并按拟人、慢速、短句与 5 项自检规则配合真人 `Live Chat` 完成后台核验。

## 配套关系

- 注册外区 Apple ID 与生成账单地址：[`weicoz-apple-id-signup`](../weicoz-apple-id-signup/)
- 本 Skill 负责购买阶段被风控拦截后的官方申诉、客服核验与 72 小时等待纪律。

## 常用 `locale` 速查

| 账号地区 | 直达入口参数 |
| --- | --- |
| 土耳其（Türkiye） | `locale=en_TR&webReturn=true` |
| 美国（United States） | `locale=en_US&webReturn=true` |
| 日本（Japan） | `locale=en_JP&webReturn=true` |
| 中国香港（Hong Kong） | `locale=en_HK&webReturn=true` |
| 英国（United Kingdom） | `locale=en_GB&webReturn=true` |

完整地址格式：`https://getsupport.apple.com/products?locale=<locale>&webReturn=true`

## 实测官方机制边界

以下结论来自实测官方支持对话与 `Review Transaction` 提交确认页（通用规则，不含个人数据）：

1. 拦截属于安全风控触发的临时账单限制（`temporary block of the billing actions due to security purposes`）。
2. Apple Support 无法代用户提交、加急或升级转接审核（`We cannot escalate the case for review`），必须由用户端自行提交。
3. 网页端 `getsupport.apple.com` 的 `Review Transaction` 可替代在手机端反复点击购买触发弹窗。
4. 审核周期最长 **72 小时**（`up to 72 hours`），完成状态以绑定邮箱收到的通知邮件为准。
5. **72 小时内不得重试购买**，官方明确提示会打断审核流程；同时避免重复催单或反复提单，防止风控升级。

## 环境变量与开源合规

- 本 Skill 仅依赖官方公开域名（`getsupport.apple.com`、`account.apple.com`、`chatsupport.apple.com`）与 `ego-browser`，无额外环境变量依赖。
- 仓库文件不含任何真实账号邮箱、姓名、生日、密码、2FA 验证码、银行卡信息、礼品卡卡密、临时 `Support PIN`、Case ID 或宿主机绝对路径。

## 验收检查

在仓库根目录执行：

```bash
./scripts/validate-skills.sh
```
