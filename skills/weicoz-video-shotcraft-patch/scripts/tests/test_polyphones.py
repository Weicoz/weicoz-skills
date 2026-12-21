"""check-polyphones.py 的离线回归测试（覆盖「去重」等高风险多音词）。"""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("check_polyphones", SCRIPTS / "check-polyphones.py")
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


class Polyphones(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        (self.root / "vo/script").mkdir(parents=True)
        (self.root / "vo/script-display").mkdir(parents=True)

    def tearDown(self):
        self._td.cleanup()

    def run_check(self, text, src="vo/script", pron=None):
        (self.root / src / "seg01.txt").write_text(text, encoding="utf-8")
        if pron is not None:
            (self.root / "vo/pronounce.json").write_text(
                json.dumps(pron, ensure_ascii=False), encoding="utf-8"
            )
        old_argv = sys.argv
        buf = io.StringIO()
        try:
            sys.argv = ["check-polyphones.py", str(self.root), "--src", src]
            with contextlib.redirect_stdout(buf):
                code = cp.main()
        finally:
            sys.argv = old_argv
        return code, buf.getvalue()

    def test_quchong_triggers_risky(self):
        code, out = self.run_check("人数当天去重，不可跨天相加。")
        self.assertEqual(code, 1, out)
        self.assertIn("[待处理]", out)
        self.assertIn("「去重」读 chóng", out)

    def test_chong_ops_compounds_trigger_risky(self):
        code, out = self.run_check("失败后可重发，或查重后重置再重审。")
        self.assertEqual(code, 1, out)
        for word in ("重发", "查重", "重置", "重审"):
            self.assertIn(f"「{word}」读 chóng", out)

    def test_fangchongfu_only_hits_chongfu(self):
        code, out = self.run_check("补发先回查防重复打款。")
        self.assertEqual(code, 1, out)
        self.assertNotIn("「防重」", out)
        self.assertIn("「重复」读 chóng", out)

    def test_zhong_words_do_not_trigger_risky(self):
        code, out = self.run_check("重点核对权重和比重，这是重要规则。")
        self.assertEqual(code, 0, out)
        self.assertIn("高风险 0（待处理 0）", out)
        self.assertIn("需核对 0", out)

    def test_pronounce_json_marks_handled(self):
        code, out = self.run_check(
            "人数当天去重，不可跨天相加。",
            src="vo/script-display",
            pron={"去重": "去虫"},
        )
        self.assertEqual(code, 0, out)
        self.assertIn("[已处理]", out)
        self.assertIn("待处理 0", out)


if __name__ == "__main__":
    unittest.main()
