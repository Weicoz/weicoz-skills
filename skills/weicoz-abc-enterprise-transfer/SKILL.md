---
name: weicoz-abc-enterprise-transfer
version: 1.0.0
description: >
  用 Pinky 操作农行企业掌银填写单笔转账，核对收款人、账号、开户行、金额和用途，
  停到最终确认页。适用于“农行企业掌银转账填单”“填到最终确认我来点确定”等场景。
  最终确认、密码、验证码、指纹和 Key宝由机主完成，助手不得代点最终“确定”。
---

# 农行企业掌银转账填单

通用的手机连接、审批、接管和读屏兜底见 `weicoz-pinky-phone`。本 Skill 只定义农行企业掌银单笔转账的流程和硬边界。

## 硬边界

- 始终在手机主屏操作，不使用后台副屏。
- 目标页面是“单笔转账信息确认”。到这里立即交接。
- 严禁点击最终确认页的“确定”，也不要把该按钮加入 ref 或坐标操作。
- 密码、短信验证码、2FA、指纹和 Key宝 PIN 一律不代输。
- 机主接管后立即停止所有手机动作和读屏；不自行查询交易记录。
- 不把收款人、账号、金额、手机序列号、私有 IP、邮箱或凭据写入 Skill。

## 开工前确认

先复述并确认：

1. 收款户名
2. 收款账号
3. 开户行
4. 金额
5. 用途

每次转账都要确认一次用途。用户未指定时先问“用途按服务费，需要修改吗？”，没有修改就按“服务费”。付款账户使用 App 当前默认的注册账户；出现多个账户时让机主选择。

## 执行

在 `weicoz-pinky-phone` 的 Skill 目录下运行它的 `scripts/pinky_call.py`。

1. 预检并连接：

   ```bash
   python3 scripts/pinky_call.py doctor
   python3 scripts/pinky_call.py pick
   python3 scripts/pinky_call.py doctor
   python3 scripts/pinky_call.py connect "农行企业掌银转账填单，停在最终确认" --wait-approval
   ```

   如果银行 App 落在后台副屏或无法读屏，重连时要求使用主屏，不要继续在副屏填单。

2. 启动农行企业掌银：

   ```bash
   python3 scripts/pinky_call.py call phone_launch '{"app":"com.android.corpormbank"}' --wait-approval
   ```

3. 如出现登录、指纹或设备验证，立即 `phone_handoff`，让机主完成。返回 `user_took_over` 或 `paused` 时不要重试原动作。
4. 进入“转账” -> “单笔转账”。
5. 如果 App 提示粘贴刚复制的收款方信息，逐项核对户名、账号和开户行。三项完全一致才“确认粘贴”；任何不一致都先取消，再按用户输入手工填写。
6. 核对付款账户和余额，然后填写收款信息。金额区使用农行安全键盘：
   - 先观察或截图确认键位。
   - 不要用 `phone_type` 输入金额。
   - 小数点通常不在数字区中央；确认输入后的页面金额和大写金额。
   - 输错时用金额框清除按钮重来，不要猜测盲点。
7. 点击用途输入框，用 `phone_type` 输入确认后的用途；例如：

   ```bash
   python3 scripts/pinky_call.py call phone_type '{"text":"服务费"}' --wait-approval
   ```

8. 收起键盘，核对整张录入页，点击“提交”。这一步只进入最终确认页，不等于完成转账。
9. 在最终确认页逐项核对：
   - 金额和大写金额
   - 收款户名
   - 收款账号
   - 收款银行
   - 付款账号
   - 币种
   - 用途
   - 转账方式
   - 参考手续费

10. 核对无误后立即交接，不点击“确定”：

    ```bash
    python3 scripts/pinky_call.py call phone_handoff '{"reason":"最终确认页已核对无误。请机主本人连接或打开 Key宝，并亲自点击最终确定；助手不得代点。"}' --wait-approval
    ```

11. 交接后不再操作手机。机主结束操作或明确要求释放时，再调用 `phone_release`。

## 读屏与异常

- 页面持续变化、没有 ref 或返回 `stale` 时，先截图再决定动作；不得复用旧 ref 盲点。
- 返回 `user_took_over` 时先交接，不要继续点击或尝试查询。
- 截图兜底：

  ```bash
  "${PINKY_ADB:-adb}" -s <serial> exec-out screencap -p > /tmp/pinky-transfer.png
  ```

- 坐标会随屏幕和页面滚动变化，必须以当前截图为准。

## 完成判据

- 助手完成的最后一步是“最终确认页已核对无误并交接”。
- 最终“确定”由机主亲自点击。
- 未获得回执或可读交易记录时，只能报告“已填单并交接”，不能报告“转账成功”。
- 机主未明确要求时，不在交接后自行查询记录。
