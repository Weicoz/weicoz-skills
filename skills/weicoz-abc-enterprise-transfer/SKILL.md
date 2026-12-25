---
name: weicoz-abc-enterprise-transfer
version: 1.1.0
description: >
  用 Pinky 操作农行企业掌银填写单笔转账，核对收款人、账号、开户行、金额和用途，
  停到最终确认页；提供安全填单脚本 `scripts/abc_transfer_fill.py`（仅接 4 位尾号、动态解析安全键盘、
  确认页 9 项全过自动交接）。适用于“农行企业掌银转账填单”“填到最终确认我来点确定”等场景。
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

## 脚本化单笔填单（推荐）

进入空白「单笔转账录入」页后，可用 `scripts/abc_transfer_fill.py` 执行单笔转账填单（统一 JSON 输出；退出码 `0`=通过/已交接、`1`=安全或校验拦截、`2`=运行错误）：

```bash
# 离线自检（Decimal 大写金额转换 + 拒收 16–19 位完整卡号 + 动态键盘与起始页门禁）
python3 scripts/abc_transfer_fill.py --selftest

# Dry-run 校验参数与大写金额（不操作手机）
python3 scripts/abc_transfer_fill.py \
  --name "<收款户名>" --tail "<收款4位尾号>" --payer-tail "<付款4位尾号>" \
  --bank "中国农业银行" --amount "1000.00" --purpose "<用途>" \
  --timing "普通转账(受理2小时后转出)"

# 实际填单：填至「单笔转账信息确认」，9 项全过后自动 phone_handoff（可加 --no-handoff 仅停在确认页）
python3 scripts/abc_transfer_fill.py \
  --name "<收款户名>" --tail "<收款4位尾号>" --payer-tail "<付款4位尾号>" \
  --amount "1000.00" --purpose "<用途>" --execute
```

脚本内置硬安全红线（不可用参数绕过）：

- `--tail` 与 `--payer-tail` 仅接收 4 位数字，拒收完整银行卡号；无任何硬编码公司尾号。
- `--bank` 默认 `中国农业银行`（支持自定义）；`--purpose` 必填；`--timing` 可省略（保持页面默认）或选 `实时转账` / `普通转账(受理2小时后转出)` / `次日转账(受理24小时后转出)`，并在选收款方前后双重断言未复位。
- 仅在空白「单笔转账录入」页起步；遇确认页、Key宝或密码页立刻拦截退出。
- 动态解析农行安全键盘 11 个按键与「收起键盘」坐标，绝不硬编码键盘坐标；纯 `Decimal` 计算并核验农行格式大写金额（如 `9480.20` -> `玖仟肆佰捌拾元零贰角`、`100000.00` -> `壹拾万元整`）。
- 绝无点击最终确认页「确定」的代码路径；stdout 全量脱敏 13–19 位数字；确认页 9 项全过自动发起 `phone_handoff`（可用 `--pinky-call` 或环境变量 `PINKY_CALL_SCRIPT` 指定 `pinky_call.py`）。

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
