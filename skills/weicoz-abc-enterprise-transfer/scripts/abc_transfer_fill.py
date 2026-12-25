#!/usr/bin/env python3
"""Safe Pinky helper to fill ONE ABC Enterprise Banking single-transfer form to the review page.

HARD SECURITY INVARIANTS (cannot be overridden by CLI flags):
  - Accepts ONLY 4-digit payee card tail (--tail) and 4-digit payer tail (--payer-tail);
    refuses full account numbers in CLI arguments
  - Starts ONLY on a blank 「单笔转账录入」 page (aborts immediately on confirmation or Key-bao pages)
  - Contains NO code path to click 「确定」 on 「单笔转账信息确认」, or enter passwords / PIN / OTP
  - Asserts transfer timing BEFORE and AFTER selecting payee so silent resets are caught
  - Dynamically parses all 11 ABC secure keypad digit/dot coordinates and the hide-keyboard button
    from live UI output (never hardcodes keypad coordinates)
  - Verifies spaced digits AND Decimal-derived Chinese uppercase amount
  - Masks every 13-19 digit sequence before writing stdout JSON
  - Automatically hands off via phone_handoff once all 9 review-page fields pass verification
    (unless --no-handoff is passed)

Exit codes (unified JSON contract):
  0 -> filled & verified (dry-run ok, selftest ok, or review page handed off)
  1 -> safety / validation gate blocked
  2 -> runtime / CLI / Pinky error
"""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable

ALLOWED_TIMINGS = (
    "实时转账",
    "普通转账(受理2小时后转出)",
    "次日转账(受理24小时后转出)",
)
DEFAULT_BANK = "中国农业银行"

CN_DIGITS = "零壹贰叁肆伍陆柒捌玖"
CN_UNITS = ["", "拾", "佰", "仟"]
CN_SECTIONS = ["", "万", "亿", "兆"]
REQUIRED_KEYPAD_CHARS = frozenset("0123456789.")

MASK_RE = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
TAIL_RE = re.compile(r"^\d{4}$")
FORBIDDEN_START_MARKERS = ("请核对K宝", "单笔转账信息确认", "请连接K宝", "请输入交易密码", "短信验证码")
TIMING_INPUT_RE = re.compile(
    r'input "(实时转账|普通转账\(受理2小时后转出\)|次日转账\(受理24小时后转出\))" @(\d+),(\d+)'
)


def mask_digits(text: str) -> str:
    """Mask any 13-19 digit sequence to ****<last4>."""
    return MASK_RE.sub(lambda m: f"****{m.group(0)[-4:]}", text)


def resolve_pinky_call(explicit: Path | None = None) -> Path:
    if explicit is not None:
        if explicit.is_file():
            return explicit
        raise FileNotFoundError(f"指定的 pinky_call.py 不存在: {explicit}")

    env_path = os.environ.get("PINKY_CALL_SCRIPT")
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p
        raise FileNotFoundError(f"PINKY_CALL_SCRIPT 指向的文件不存在: {p}")

    tiers_home = Path(os.environ.get("SKILL_TIERS_HOME", str(Path.home() / ".agents/skill-tiers"))).expanduser()
    candidates = [
        Path(__file__).resolve().parents[2] / "weicoz-pinky-phone" / "scripts" / "pinky_call.py",
        Path.home() / ".agents" / "skills" / "weicoz-pinky-phone" / "scripts" / "pinky_call.py",
        tiers_home / "library" / "weicoz-pinky-phone" / "scripts" / "pinky_call.py",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(
        "未找到 weicoz-pinky-phone/scripts/pinky_call.py；"
        "请通过 --pinky-call 或环境变量 PINKY_CALL_SCRIPT 指定路径"
    )


def validate_tail(raw: str | None, flag_name: str) -> tuple[bool, str]:
    if not raw or not TAIL_RE.fullmatch(raw):
        return (
            False,
            f"安全拦截：{flag_name} 必须恰好 4 位数字（严禁传入完整银行卡号）",
        )
    return True, raw


def validate_timing(raw: str | None) -> tuple[bool, str | None]:
    if raw is None:
        return True, None
    if raw not in ALLOWED_TIMINGS:
        return (
            False,
            f"安全拦截：--timing 仅支持 {' / '.join(ALLOWED_TIMINGS)}",
        )
    return True, raw


def parse_amount(raw: str) -> Decimal:
    try:
        d = Decimal(raw)
    except (InvalidOperation, TypeError):
        raise ValueError(f"金额不是有效数字: {raw!r}") from None
    if not d.is_finite() or d <= 0 or d != d.quantize(Decimal("0.01")):
        raise ValueError(f"金额必须为正数且精确到分: {raw!r}")
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _section_to_cn(n: int) -> str:
    parts: list[str] = []
    unit_idx = 0
    zero_pending = False
    while n > 0:
        digit = n % 10
        if digit == 0:
            if parts and not zero_pending:
                zero_pending = True
        else:
            if zero_pending:
                parts.append("零")
                zero_pending = False
            parts.append(CN_DIGITS[digit] + CN_UNITS[unit_idx])
        unit_idx += 1
        n //= 10
    return "".join(reversed(parts))


def amount_to_cn_upper(amt: Decimal) -> str:
    """Convert positive 2dp Decimal amount to ABC-compatible Chinese uppercase RMB string.

    Matches ABC Enterprise Banking observed format:
      - 9480.20      -> 玖仟肆佰捌拾元零贰角 (元零X角, no trailing 整 after 角)
      - 100000.00    -> 壹拾万元整
      - 25484.00     -> 贰万伍仟肆佰捌拾肆元整
      - 10005.03     -> 壹万零伍元零叁分
    """
    total_fen = int((amt * 100).to_integral_value(rounding=ROUND_HALF_UP))
    yuan = total_fen // 100
    jiao = (total_fen // 10) % 10
    fen = total_fen % 10

    if yuan == 0:
        yuan_str = ""
    else:
        chunks: list[str] = []
        sec_idx = 0
        prev_sec: int | None = None
        tmp = yuan
        while tmp > 0:
            sec = tmp % 10000
            if sec == 0:
                if chunks and prev_sec != 0:
                    chunks.append("零")
            else:
                if prev_sec is not None and 0 < prev_sec < 1000:
                    chunks.append("零")
                chunks.append(_section_to_cn(sec) + CN_SECTIONS[sec_idx])
            prev_sec = sec
            sec_idx += 1
            tmp //= 10000
        yuan_str = "".join(reversed(chunks)) + "元"

    if jiao == 0 and fen == 0:
        return yuan_str + "整"
    if jiao > 0 and fen == 0:
        return yuan_str + ("零" if yuan > 0 and yuan % 10 == 0 else "") + CN_DIGITS[jiao] + "角"
    if jiao == 0 and fen > 0:
        return yuan_str + ("零" if yuan > 0 else "") + CN_DIGITS[fen] + "分"
    return (
        yuan_str
        + ("零" if yuan > 0 and yuan % 10 == 0 else "")
        + CN_DIGITS[jiao]
        + "角"
        + CN_DIGITS[fen]
        + "分"
    )


def upper_matches(expected_upper: str, obs_text: str) -> bool:
    norm = lambda s: s.replace("整", "").replace("元零", "元")
    return norm(expected_upper) in norm(obs_text)


def check_blank_entry_page(obs: str) -> tuple[bool, str | None]:
    for marker in FORBIDDEN_START_MARKERS:
        if marker in obs:
            return False, f"安全拦截：当前停留在敏感/确认页面（命中 {marker}），禁止操作"
    if "单笔转账录入" not in obs or "请输入或选择收款方账号" not in obs:
        return False, "安全拦截：当前不是空白「单笔转账录入」页"
    return True, None


def parse_secure_keypad(obs: str) -> tuple[dict[str, tuple[int, int]], tuple[int, int] | None]:
    keys = {
        m.group(1): (int(m.group(2)), int(m.group(3)))
        for m in re.finditer(r'text "([0-9.])" @(\d+),(\d+)', obs)
    }
    hide = re.search(r'button "[^"]*收起键盘" @(\d+),(\d+)', obs)
    hide_coord = (int(hide.group(1)), int(hide.group(2))) if hide else None
    return keys, hide_coord


def verify_review_page(
    conf_obs: str,
    *,
    amount_comma: str,
    name: str,
    tail: str,
    bank: str,
    payer_tail: str,
    purpose: str,
    timing: str,
) -> dict[str, bool]:
    return {
        "page": "单笔转账信息确认" in conf_obs,
        "amount": amount_comma in conf_obs,
        "name": f'text "{name}"' in conf_obs,
        "tail": bool(re.search(rf'text "[0-9*-]*{re.escape(tail)}"', conf_obs)),
        "bank": f'text "{bank}"' in conf_obs,
        "payer": bool(re.search(rf'text "[0-9*-]*{re.escape(payer_tail)}"', conf_obs)),
        "currency": 'text "人民币"' in conf_obs,
        "purpose": f'text "{purpose}"' in conf_obs,
        "timing": f'text "{timing}"' in conf_obs,
    }


def make_pinky_runner(pinky_call_path: Path) -> Callable[[str, dict[str, Any]], str]:
    def _call(tool: str, args: dict[str, Any]) -> str:
        proc = subprocess.run(
            ["python3", str(pinky_call_path), "call", tool, json.dumps(args, ensure_ascii=False), "--wait-approval"],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"pinky {tool} 失败: {mask_digits((proc.stderr or proc.stdout)[:300])}")
        return proc.stdout

    return _call


def _select_timing(
    obs0: str,
    target_timing: str,
    pinky: Callable[[str, dict[str, Any]], str],
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[bool, str]:
    tm = TIMING_INPUT_RE.search(obs0)
    if not tm:
        return False, "未找到转账方式栏"
    current_timing = tm.group(1)
    if current_timing == target_timing:
        return True, target_timing

    pinky("phone_tap", {"x": int(tm.group(2)), "y": int(tm.group(3))})
    sleep_fn(0.8)
    picker_obs = pinky("phone_observe", {})

    direct = re.search(rf'(?:button|text) "{re.escape(target_timing)}" @(\d+),(\d+)', picker_obs)
    if direct:
        pinky("phone_tap", {"x": int(direct.group(1)), "y": int(direct.group(2))})
        sleep_fn(0.5)
    else:
        cur_idx = ALLOWED_TIMINGS.index(current_timing)
        tgt_idx = ALLOWED_TIMINGS.index(target_timing)
        steps = tgt_idx - cur_idx
        for _ in range(abs(steps)):
            if steps > 0:
                pinky("phone_swipe", {"from": {"x": 540, "y": 2150}, "to": {"x": 540, "y": 1990}})
            else:
                pinky("phone_swipe", {"from": {"x": 540, "y": 1990}, "to": {"x": 540, "y": 2150}})
            sleep_fn(0.5)
        picker_obs = pinky("phone_observe", {})

    done_btn = re.search(r'(?:button|text) "完成" @(\d+),(\d+)', picker_obs)
    if done_btn:
        pinky("phone_tap", {"x": int(done_btn.group(1)), "y": int(done_btn.group(2))})
        sleep_fn(0.5)

    tout = pinky("phone_observe", {})
    if target_timing not in tout:
        return False, f"转账方式未生效，期望: {target_timing}"
    return True, target_timing


def fill_one(
    *,
    name: str,
    tail: str,
    bank: str,
    amount: Decimal,
    purpose: str,
    timing: str | None,
    payer_tail: str,
    handoff: bool,
    pinky_call_path: Path | None = None,
    pinky_runner: Callable[[str, dict[str, Any]], str] | None = None,
    handoff_runner: Callable[[str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    resolved_pinky: Path | None = None
    if pinky_runner is None:
        resolved_pinky = resolve_pinky_call(pinky_call_path)
        pinky = make_pinky_runner(resolved_pinky)
    else:
        pinky = pinky_runner

    upper = amount_to_cn_upper(amount)
    amt_str = f"{amount:.2f}"
    amt_comma = f"{amount:,.2f}"
    spaced = " ".join(amt_str)

    # 0. Safety check: MUST start on blank 「单笔转账录入」 page.
    obs0 = pinky("phone_observe", {})
    ok_start, start_err = check_blank_entry_page(obs0)
    if not ok_start:
        return _blocked_result(start_err or "起始页校验失败")

    # 1. Resolve / set timing BEFORE selecting payee.
    tm0 = TIMING_INPUT_RE.search(obs0)
    if not tm0:
        return _blocked_result("未在录入页找到转账方式栏")
    effective_timing = timing or tm0.group(1)
    if timing is not None and timing not in obs0:
        ok_t, msg_t = _select_timing(obs0, timing, pinky, sleep_fn)
        if not ok_t:
            return _blocked_result(msg_t)

    # 2. Pick payee from 收款方维护 by exact name + 4-digit tail + bank.
    obs1 = pinky("phone_observe", {})
    if effective_timing not in obs1:
        return _blocked_result(f"选择收款方前转账方式校验失败，期望: {effective_timing}")
    pk = re.search(r'input "请输入或选择收款方账号" @(\d+),(\d+)', obs1)
    if not pk:
        return _blocked_result("未找到收款方账号入口")
    pinky("phone_tap", {"x": int(pk.group(1)), "y": int(pk.group(2))})
    sleep_fn(0.4)

    obs_p = pinky("phone_observe", {})
    si = re.search(r'\[(\d+)\] input "输入搜索内容"', obs_p)
    if not si:
        return _blocked_result("未找到收款方搜索框")
    res_s = pinky("phone_type", {"ref": int(si.group(1)), "text": name})
    btn_re = re.compile(rf'\[(\d+)\] button "{re.escape(name)}, [0-9*-]*{re.escape(tail)}, {re.escape(bank)}"')
    matches = btn_re.findall(res_s)
    if len(matches) != 1:
        return _blocked_result(f"收款方匹配不唯一 (count={len(matches)}): {name} 尾号{tail} {bank}")
    out_sel = pinky("phone_tap", {"ref": int(matches[0])})

    # Assert payee AND timing did NOT reset after picking payee.
    if name not in out_sel or tail not in out_sel or effective_timing not in out_sel:
        return _blocked_result("选择收款方后校验失败（户名/尾号/转账方式疑似复位）")

    # 3. Enter amount via dynamically parsed ABC secure keypad (NEVER hardcode keypad coords).
    am = re.search(r'button "可用余额[\d,.]+元" @(\d+),(\d+)', out_sel) or re.search(
        r'input "请输入转账金额" @(\d+),(\d+)', out_sel
    )
    if not am:
        return _blocked_result("未找到金额输入区域")
    out_kbd = pinky("phone_tap", {"x": int(am.group(1)), "y": int(am.group(2))})
    keys, hide_coord = parse_secure_keypad(out_kbd)
    if set(keys.keys()) != REQUIRED_KEYPAD_CHARS or hide_coord is None:
        return _blocked_result(f"安全键盘动态解析不完整 (keys={len(keys)}, hide={bool(hide_coord)})")
    for ch in amt_str:
        pinky("phone_tap", {"x": keys[ch][0], "y": keys[ch][1]})
    pinky("phone_tap", {"x": hide_coord[0], "y": hide_coord[1]})

    obs_a = pinky("phone_observe", {})
    if spaced not in obs_a or not upper_matches(upper, obs_a):
        return _blocked_result(f"金额/大写校验失败，期望 {amt_str} / {upper}")

    # 4. Enter purpose & submit to 「单笔转账信息确认」 ONLY (NEVER click 「确定」!).
    pm = re.search(r'\[(\d+)\] input "请输入或选择用途"', obs_a)
    if not pm:
        return _blocked_result("未找到用途输入框")
    pinky("phone_tap", {"ref": int(pm.group(1))})
    pinky("phone_type", {"text": purpose})

    obs_f = pinky("phone_observe", {})
    if f'input "{purpose}"' not in obs_f or f'input "{effective_timing}"' not in obs_f:
        return _blocked_result("提交前用途或转账方式校验失败")
    sm = re.search(r'\[(\d+)\] button "提交"', obs_f)
    if not sm:
        return _blocked_result("未找到「提交」按钮")
    conf = pinky("phone_tap", {"ref": int(sm.group(1))})

    # 5. Verify all 9 fields on 「单笔转账信息确认」 (NO click on 「确定」 anywhere in this script).
    checks = verify_review_page(
        conf,
        amount_comma=amt_comma,
        name=name,
        tail=tail,
        bank=bank,
        payer_tail=payer_tail,
        purpose=purpose,
        timing=effective_timing,
    )
    if not all(checks.values()):
        return _blocked_result("确认页 9 项校验未全过", checks=checks)

    result: dict[str, Any] = {
        "ok": True,
        "gate": "abc-transfer-fill",
        "status": "filled_at_confirm_page",
        "name": name,
        "tail": tail,
        "bank": bank,
        "payer_tail": payer_tail,
        "amount": amt_str,
        "amount_upper": upper,
        "purpose": purpose,
        "timing": effective_timing,
        "checks": checks,
        "final_confirm_clicked": False,
        "handed_off": False,
    }
    if handoff:
        reason = (
            f"「{name} {amt_comma} 元（{purpose} / {effective_timing}）」最终确认页 9 项核对无误。"
            "请机主本人连接或打开 Key宝，亲自点击最终确定；助手不得代点。"
        )
        if handoff_runner is not None:
            handoff_runner(reason)
        else:
            call_path = resolved_pinky or resolve_pinky_call(pinky_call_path)
            subprocess.run(
                [
                    "python3",
                    str(call_path),
                    "call",
                    "phone_handoff",
                    json.dumps({"reason": reason}, ensure_ascii=False),
                    "--wait-approval",
                ],
                capture_output=False,
                text=True,
                timeout=900,
                check=False,
            )
        result["handed_off"] = True
    return result


def _blocked_result(detail: str, checks: dict[str, bool] | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "ok": False,
        "gate": "abc-transfer-fill",
        "error": mask_digits(detail),
        "final_confirm_clicked": False,
    }
    if checks is not None:
        res["checks"] = checks
    return res


def selftest(compact: bool = False) -> int:
    # Generic synthetic cases (no real payroll amounts, no real account numbers).
    upper_cases = [
        ("1234.56", "壹仟贰佰叁拾肆元伍角陆分"),
        ("9480.20", "玖仟肆佰捌拾元零贰角"),
        ("10000.00", "壹万元整"),
        ("10005.03", "壹万零伍元零叁分"),
        ("10200.00", "壹万零贰佰元整"),
        ("100000.00", "壹拾万元整"),
        ("100000005.00", "壹亿零伍元整"),
        ("25484.00", "贰万伍仟肆佰捌拾肆元整"),
        ("101.20", "壹佰零壹元贰角"),
        ("100.25", "壹佰元零贰角伍分"),
        ("0.50", "伍角"),
        ("0.05", "伍分"),
    ]
    failed: list[dict[str, Any]] = []
    for raw, expect in upper_cases:
        got = amount_to_cn_upper(parse_amount(raw))
        if got != expect:
            failed.append({"check": "amount_to_cn_upper", "input": raw, "expect": expect, "got": got})

    # Safety argument rejection: full 16-19 digit card numbers and non-4-digit values must be blocked.
    bad_tails = [
        "6228480012345678",
        "6228480012345678901",
        "123",
        "12345",
        "abcd",
        "",
    ]
    for bad in bad_tails:
        ok_t, _ = validate_tail(bad, "--tail")
        if ok_t:
            failed.append({"check": "reject_bad_tail", "input": mask_digits(bad), "expect": False, "got": True})
        ok_p, _ = validate_tail(bad, "--payer-tail")
        if ok_p:
            failed.append({"check": "reject_bad_payer_tail", "input": mask_digits(bad), "expect": False, "got": True})

    ok_good_tail, _ = validate_tail("0123", "--tail")
    if not ok_good_tail:
        failed.append({"check": "accept_4digit_tail", "input": "0123", "expect": True, "got": False})

    # Timing validation.
    ok_bad_timing, _ = validate_timing("未知方式")
    if ok_bad_timing:
        failed.append({"check": "reject_bad_timing", "expect": False, "got": True})
    for allowed in ALLOWED_TIMINGS:
        ok_tm, _ = validate_timing(allowed)
        if not ok_tm:
            failed.append({"check": "accept_timing", "input": allowed, "expect": True, "got": False})

    # Masking 13-19 digit sequences.
    masked = mask_digits("收款账号 6228480012345678901 和 1234567890123456 尾号 8901")
    if "622848" in masked or "1234567890" in masked or "****8901" not in masked or "****3456" not in masked:
        failed.append({"check": "mask_digits", "got": masked})

    # Blank entry page guard.
    ok_kbao, _ = check_blank_entry_page("单笔转账信息确认 请核对K宝")
    if ok_kbao:
        failed.append({"check": "block_confirm_or_kbao_page", "expect": False, "got": True})

    # Dynamic secure keypad parser.
    sample_kbd = "\n".join(
        [f'text "{ch}" @{100 + i * 50},{1800 + (i // 3) * 100}' for i, ch in enumerate("1234567890.")]
        + ['button "中国农业银行安全键盘 收起键盘" @960,1650']
    )
    keys, hide = parse_secure_keypad(sample_kbd)
    if set(keys.keys()) != REQUIRED_KEYPAD_CHARS or hide != (960, 1650):
        failed.append({"check": "parse_secure_keypad", "keys": len(keys), "hide": hide})

    payload = {
        "ok": not failed,
        "gate": "abc-transfer-fill",
        "selftest": True,
        "upper_cases": len(upper_cases),
        "safety_checks": len(bad_tails) * 2 + 1 + len(ALLOWED_TIMINGS) + 4,
        "failed": failed,
    }
    print(mask_digits(json.dumps(payload, ensure_ascii=False, indent=None if compact else 2)))
    return 0 if not failed else 1


def _emit(payload: dict[str, Any], compact: bool) -> None:
    print(mask_digits(json.dumps(payload, ensure_ascii=False, indent=None if compact else 2)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--selftest", action="store_true", help="离线校验大写金额转换与安全门禁")
    ap.add_argument("--name", help="收款方户名（精确匹配）")
    ap.add_argument("--tail", help="收款卡号后 4 位（严禁传完整卡号）")
    ap.add_argument("--payer-tail", help="付款账户后 4 位（必填，严禁传完整卡号）")
    ap.add_argument("--bank", default=DEFAULT_BANK, help=f"收款银行（默认 {DEFAULT_BANK}）")
    ap.add_argument("--amount", help="转账金额（正数，精确到分）")
    ap.add_argument("--purpose", help="转账用途（必填，如 服务费 / 2026年11月工资）")
    ap.add_argument(
        "--timing",
        default=None,
        help="可选：转账方式（实时转账 / 普通转账(受理2小时后转出) / 次日转账(受理24小时后转出)）；不传则保持页面默认并断言未复位",
    )
    ap.add_argument("--pinky-call", type=Path, default=None, help="可选：显式指定 pinky_call.py 路径")
    ap.add_argument("--execute", action="store_true", help="真正执行手机填单（不传则为 dry-run）")
    ap.add_argument("--no-handoff", action="store_true", help="仅停在确认页核对 9 项，不阻塞发起 phone_handoff")
    ap.add_argument("--compact", action="store_true", help="输出单行紧凑 JSON")
    args = ap.parse_args(argv)

    try:
        if args.selftest:
            return selftest(compact=args.compact)

        if not all([args.name, args.tail, args.payer_tail, args.amount, args.purpose]):
            raise ValueError("必须提供 --name / --tail / --payer-tail / --amount / --purpose")

        ok_tail, tail_msg = validate_tail(args.tail, "--tail")
        if not ok_tail:
            _emit(_blocked_result(tail_msg), args.compact)
            return 1

        ok_payer, payer_msg = validate_tail(args.payer_tail, "--payer-tail")
        if not ok_payer:
            _emit(_blocked_result(payer_msg), args.compact)
            return 1

        ok_timing, timing_err_or_val = validate_timing(args.timing)
        if not ok_timing:
            _emit(_blocked_result(str(timing_err_or_val)), args.compact)
            return 1

        amt = parse_amount(args.amount)
        if not args.execute:
            _emit(
                {
                    "ok": True,
                    "gate": "abc-transfer-fill",
                    "dry_run": True,
                    "name": args.name,
                    "tail": args.tail,
                    "payer_tail": args.payer_tail,
                    "bank": args.bank,
                    "amount": f"{amt:.2f}",
                    "amount_upper": amount_to_cn_upper(amt),
                    "purpose": args.purpose,
                    "timing": args.timing or "<keep_page_default>",
                    "final_confirm_clicked": False,
                },
                args.compact,
            )
            return 0

        res = fill_one(
            name=args.name,
            tail=args.tail,
            bank=args.bank,
            amount=amt,
            purpose=args.purpose,
            timing=args.timing,
            payer_tail=args.payer_tail,
            handoff=not args.no_handoff,
            pinky_call_path=args.pinky_call,
        )
        _emit(res, args.compact)
        return 0 if res.get("ok") else 1
    except Exception as exc:
        _emit(
            {
                "ok": False,
                "gate": "abc-transfer-fill",
                "error": mask_digits(str(exc)),
                "final_confirm_clicked": False,
            },
            args.compact,
        )
        return 2


if __name__ == "__main__":
    sys.exit(main())
