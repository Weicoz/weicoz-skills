import io
import json
from contextlib import redirect_stdout
from decimal import Decimal
import unittest

import abc_transfer_fill as fill


class AbcTransferFillTests(unittest.TestCase):
    def test_selftest_passes(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fill.main(["--selftest"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["ok"])
        self.assertEqual(data["failed"], [])

    def test_cli_blocks_full_card_number_in_tail_and_payer_tail(self):
        for bad_args in (
            [
                "--name", "张三",
                "--tail", "6228480012345678901",
                "--payer-tail", "0123",
                "--amount", "100.00",
                "--purpose", "服务费",
            ],
            [
                "--name", "张三",
                "--tail", "4567",
                "--payer-tail", "6228480012345678",
                "--amount", "100.00",
                "--purpose", "服务费",
            ],
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = fill.main(bad_args)
            self.assertEqual(rc, 1)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertFalse(out["final_confirm_clicked"])

    def test_cli_dry_run_and_missing_required_args(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fill.main([
                "--name", "张三",
                "--tail", "4567",
                "--payer-tail", "0123",
                "--amount", "9480.20",
                "--purpose", "服务费",
                "--timing", "普通转账(受理2小时后转出)",
            ])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertTrue(out["dry_run"])
        self.assertEqual(out["amount_upper"], "玖仟肆佰捌拾元零贰角")
        self.assertFalse(out["final_confirm_clicked"])

        buf_err = io.StringIO()
        with redirect_stdout(buf_err):
            rc_err = fill.main(["--name", "张三", "--tail", "4567", "--amount", "100.00"])
        self.assertEqual(rc_err, 2)

    def test_fill_one_stops_at_review_page_and_never_clicks_confirm(self):
        calls = []
        handoff_reasons = []
        kbd_obs = "\n".join(
            [f'text "{ch}" @{100 + i * 40},{1900 + (i // 4) * 80}' for i, ch in enumerate("1234567890.")]
            + ['button "中国农业银行安全键盘 收起键盘" @960,1650']
        )

        blank_page = (
            'text "单笔转账录入"\n'
            'input "请输入或选择收款方账号" @500,360\n'
            'input "普通转账(受理2小时后转出)" @500,1200\n'
        )
        payee_search = '[12] input "输入搜索内容"'
        payee_list = '[25] button "张三, 6228****4567, 中国农业银行"'
        after_payee = (
            'text "单笔转账录入"\n'
            'text "张三"\n'
            'text "6228****4567"\n'
            'input "普通转账(受理2小时后转出)" @500,1200\n'
            'button "可用余额50,000.00元" @580,996\n'
        )
        after_amount = (
            'text "9 4 8 0 . 2 0"\n'
            'text "玖仟肆佰捌拾元零贰角"\n'
            '[30] input "请输入或选择用途"\n'
            'input "普通转账(受理2小时后转出)" @500,1200\n'
        )
        before_submit = (
            'input "服务费"\n'
            'input "普通转账(受理2小时后转出)" @500,1200\n'
            '[40] button "提交"\n'
        )
        confirm_page = (
            'text "单笔转账信息确认"\n'
            'text "9,480.20"\n'
            'text "张三"\n'
            'text "6228-4567"\n'
            'text "中国农业银行"\n'
            'text "1200-0123"\n'
            'text "人民币"\n'
            'text "服务费"\n'
            'text "普通转账(受理2小时后转出)"\n'
            '[99] button "确定"\n'
        )

        observe_seq = iter([blank_page, blank_page, payee_search, after_amount, before_submit])

        def fake_pinky(tool, args):
            calls.append((tool, args))
            if tool == "phone_observe":
                return next(observe_seq)
            if tool == "phone_type":
                if args.get("ref") == 12:
                    return payee_list
                return "ok"
            if tool == "phone_tap":
                if args.get("ref") == 25:
                    return after_payee
                if args == {"x": 580, "y": 996}:
                    return kbd_obs
                if args.get("ref") == 40:
                    return confirm_page
                return "ok"
            raise AssertionError(f"unexpected tool: {tool} {args}")

        res = fill.fill_one(
            name="张三",
            tail="4567",
            bank="中国农业银行",
            amount=Decimal("9480.20"),
            purpose="服务费",
            timing="普通转账(受理2小时后转出)",
            payer_tail="0123",
            handoff=True,
            pinky_runner=fake_pinky,
            handoff_runner=handoff_reasons.append,
            sleep_fn=lambda _: None,
        )
        self.assertTrue(res["ok"], res)
        self.assertFalse(res["final_confirm_clicked"])
        self.assertTrue(res["handed_off"])
        self.assertEqual(len(handoff_reasons), 1)
        # Ensure ref 99 (「确定」) was NEVER clicked.
        tapped_refs = [a.get("ref") for t, a in calls if t == "phone_tap"]
        self.assertNotIn(99, tapped_refs)

    def test_fill_one_aborts_if_started_on_confirm_or_kbao_page(self):
        res = fill.fill_one(
            name="张三",
            tail="4567",
            bank="中国农业银行",
            amount=Decimal("100.00"),
            purpose="服务费",
            timing=None,
            payer_tail="0123",
            handoff=False,
            pinky_runner=lambda tool, args: "单笔转账信息确认 请核对K宝",
            sleep_fn=lambda _: None,
        )
        self.assertFalse(res["ok"])
        self.assertFalse(res["final_confirm_clicked"])


if __name__ == "__main__":
    unittest.main()
