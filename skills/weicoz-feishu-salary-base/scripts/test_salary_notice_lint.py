import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

import salary_notice_lint as lint

STD_TEMPLATE = (
    "【{title}】\n"
    "{name} 你好，本月工资明细如下：\n"
    "{detail}\n"
    "本月实发 {amount} 元，请核对后回复确认。"
)


def make_doc(items, template=STD_TEMPLATE, title="2026年10月工资条"):
    return {"month": "202610", "title": title, "template": template, "items": items}


def valid_item(name="张三", amount="7700.00", detail=None):
    if detail is None:
        detail = "基本实发 8000.00 元，绩效 500.00 元，补贴 100.00 元，应发 8600.00 元；扣除社保 800.00 元、个税 100.00 元。"
    return {"name": name, "amount": amount, "span": "2026-10", "detail": detail}


class SalaryNoticeLintTests(unittest.TestCase):
    def test_valid_document_passes_with_source_amounts(self):
        doc = make_doc([
            valid_item("张三", "7700.00"),
            valid_item(
                "李四",
                "9200.50",
                "基本实发 9500.00 元，绩效 400.00 元，补贴 100.50 元，应发 10000.50 元；扣除社保 850.00 元、个税 -50.00 元。",
            ),
        ])
        code, payload = lint.lint_document(doc, source_amounts={"张三": "7700.00", "李四": "9200.50"})
        self.assertEqual(code, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["gate"], "salary-notice-lint")
        self.assertEqual(payload["metrics"]["count"], 2)
        self.assertEqual(payload["metrics"]["total_amount"], "16900.50")
        self.assertEqual(payload["errors"], [])

    def test_card_number_leak_is_blocked_and_redacted(self):
        doc = make_doc([valid_item("张三", "7700.00", "收款卡 6228480012345678901 明细")])
        code, payload = lint.lint_document(doc)
        self.assertEqual(code, 1)
        rules = [e["rule"] for e in payload["errors"]]
        self.assertIn("card_number_leak", rules)
        self.assertNotIn("6228480012345678901", json.dumps(payload, ensure_ascii=False))
        self.assertIn("****8901", json.dumps(payload, ensure_ascii=False))

    def test_builtin_format_and_sensitive_channel_rules(self):
        doc = make_doc([
            valid_item(
                "张三",
                "7700.00",
                "含 Key宝 与 {{raw}} 和 （外层（内层）） 及 (a(b)) 还有  双空格\t制表符 ",
            )
        ], template="{title}\n{name}\n{detail}\n实发 {amount} 元，请回复确认。\n")
        code, payload = lint.lint_document(doc)
        self.assertEqual(code, 1)
        rules = {e["rule"] for e in payload["errors"]}
        for expected in (
            "sensitive_channel_leak",
            "placeholder_leftover",
            "nested_cn_parens",
            "nested_en_parens",
            "double_space",
            "tab_char",
            "line_edge_space",
            "trailing_whitespace",
        ):
            self.assertIn(expected, rules)

    def test_amount_precision_and_source_mismatch(self):
        doc_bad_precision = make_doc([valid_item("张三", "7700.123")])
        code, payload = lint.lint_document(doc_bad_precision)
        self.assertEqual(code, 1)
        self.assertEqual(payload["errors"][0]["rule"], "invalid_amount")

        doc_mismatch = make_doc([valid_item("张三", "7700.00"), valid_item("李四", "7700.00")])
        code2, payload2 = lint.lint_document(doc_mismatch, source_amounts={"张三": "7600.00"})
        self.assertEqual(code2, 1)
        rules = {(e["target"], e["rule"]) for e in payload2["errors"]}
        self.assertIn(("张三", "source_mismatch"), rules)
        self.assertIn(("李四", "missing_source"), rules)

    def test_arithmetic_reconciliation_errors(self):
        # Gross mismatch: 8000 + 500 + 100 != 8700
        doc1 = make_doc([
            valid_item(
                "张三",
                "7700.00",
                "基本实发 8000.00 元，绩效 500.00 元，补贴 100.00 元，应发 8700.00 元；扣除社保 800.00 元、个税 100.00 元。",
            )
        ])
        code1, payload1 = lint.lint_document(doc1)
        self.assertEqual(code1, 1)
        rules1 = {e["rule"] for e in payload1["errors"]}
        self.assertIn("gross_math_error", rules1)
        self.assertIn("net_math_error", rules1)

        # Text net amount mismatch with item.amount
        doc2 = make_doc(
            [valid_item("张三", "7700.00", "本月实发 7600.00 元")],
            template="【{title}】\n{name}\n{detail}\n请回复确认。",
        )
        code2, payload2 = lint.lint_document(doc2)
        self.assertEqual(code2, 1)
        self.assertIn("net_text_mismatch", {e["rule"] for e in payload2["errors"]})

    def test_basic_net_does_not_false_trigger_net_text_mismatch(self):
        doc = make_doc(
            [valid_item("张三", "7700.00", "基本实发 8000.00 元，扣款 300.00 元。")],
            template="【{title}】\n{name} 你好：{detail}\n合计到账 {amount} 元，请回复确认。",
        )
        code, payload = lint.lint_document(doc)
        self.assertEqual(code, 0, payload)

    def test_cross_recipient_name_leak_and_substring_safety(self):
        doc_leak = make_doc([
            valid_item("张三", "7700.00", "绩效参考李四标准"),
            valid_item("李四", "7700.00"),
        ])
        code, payload = lint.lint_document(doc_leak)
        self.assertEqual(code, 1)
        self.assertIn("other_employee_leak", {e["rule"] for e in payload["errors"]})

        # Substring name ("张三" inside "张三丰") must not false-positive on recipient's own name.
        doc_sub = make_doc([
            valid_item("张三", "7700.00"),
            valid_item("张三丰", "7700.00"),
        ])
        code_sub, payload_sub = lint.lint_document(doc_sub)
        self.assertEqual(code_sub, 0, payload_sub)

        # Extra names passed externally are also guarded.
        doc_extra = make_doc([valid_item("张三", "7700.00", "参考王五系数")])
        code_extra, payload_extra = lint.lint_document(doc_extra, payroll_names={"王五"})
        self.assertEqual(code_extra, 1)
        self.assertIn("other_employee_leak", {e["rule"] for e in payload_extra["errors"]})

    def test_confirm_cta_toggle(self):
        doc = make_doc(
            [valid_item("张三", "7700.00")],
            template="【{title}】\n{name}：\n{detail}\n本月实发 {amount} 元。",
        )
        code_default, payload_default = lint.lint_document(doc)
        self.assertEqual(code_default, 1)
        self.assertIn("missing_confirm_cta", {e["rule"] for e in payload_default["errors"]})

        code_off, payload_off = lint.lint_document(doc, require_confirm=False)
        self.assertEqual(code_off, 0, payload_off)

    def test_team_specific_terms_not_hardcoded_and_configurable_forbid_works(self):
        # Timing wording should NOT be blocked unless configured by the user/team.
        doc = make_doc([valid_item("张三", "7700.00", "预计今日发放，如遇银行延迟请留意。")])
        code_plain, payload_plain = lint.lint_document(doc)
        self.assertEqual(code_plain, 0, payload_plain)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notice_file = root / "notice.json"
            notice_file.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

            forbid_json = root / "forbid.json"
            forbid_json.write_text(
                json.dumps([{"rule": "timing_leak", "pattern": "今日发放|延迟"}], ensure_ascii=False),
                encoding="utf-8",
            )
            config_yaml = root / "config.yaml"
            config_yaml.write_text(
                "notify:\n  forbid_patterns:\n    - 'internal_note::银行延迟'\n",
                encoding="utf-8",
            )

            # 1) --forbid-file
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                rc1 = lint.main([str(notice_file), "--no-config", "--forbid-file", str(forbid_json)])
            self.assertEqual(rc1, 1)
            out1 = json.loads(buf1.getvalue())
            self.assertIn("timing_leak", {e["rule"] for e in out1["errors"]})

            # 2) --config reading notify.forbid_patterns
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = lint.main([str(notice_file), "--config", str(config_yaml)])
            self.assertEqual(rc2, 1)
            out2 = json.loads(buf2.getvalue())
            self.assertIn("internal_note", {e["rule"] for e in out2["errors"]})

            # 3) --forbid-regex
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = lint.main([str(notice_file), "--no-config", "--forbid-regex", "custom_word::预计"])
            self.assertEqual(rc3, 1)
            out3 = json.loads(buf3.getvalue())
            self.assertIn("custom_word", {e["rule"] for e in out3["errors"]})

    def test_runtime_errors_return_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_doc = Path(tmp) / "bad.json"
            bad_doc.write_text(json.dumps({"title": "只有标题"}), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = lint.main([str(bad_doc), "--no-config", "--compact"])
            self.assertEqual(rc, 2)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])


if __name__ == "__main__":
    unittest.main()
