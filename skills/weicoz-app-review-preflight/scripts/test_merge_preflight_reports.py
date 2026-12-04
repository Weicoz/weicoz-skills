#!/usr/bin/env python3
"""merge-preflight-reports.py 单元测试（按 RevylAI/greenlight 真实 schema、Skeptic 抑制与 6 轨补全）。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent / "merge-preflight-reports.py"


class MergePreflightReportsTests(unittest.TestCase):
    def test_greenlight_real_schema_skeptic_suppression_and_six_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gl_ios = root / "greenlight-ios.json"
            gl_apk = root / "greenlight-apk.json"
            skeptic = root / "skeptic.json"
            out_dir = root / "out"

            # RevylAI/greenlight 真实上游字段：source/severity/guideline/title/detail/fix/file/line/code
            gl_ios.write_text(
                json.dumps(
                    {
                        "is_android": False,
                        "summary": {"incomplete": False},
                        "findings": [
                            {
                                "source": "privacy",
                                "severity": "CRITICAL",
                                "guideline": "5.1.2",
                                "title": "Tracking SDK without ATT",
                                "detail": "Matched google ads regex on loadSdk()",
                                "fix": "Add ATT prompt",
                                "file": "utils/sdk.js",
                                "line": 18,
                                "code": "export function loadSdk() {}",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            gl_apk.write_text(
                json.dumps(
                    {
                        "is_android": True,
                        "android_artifact": "app.apk",
                        "summary": {"incomplete": True},
                        "findings": [
                            {
                                "source": "playscan",
                                "severity": "HIGH",
                                "guideline": "64-bit",
                                "title": "Missing arm64-v8a",
                                "detail": "APK contains only armeabi-v7a libraries",
                                "fix": "Build arm64-v8a native libs",
                                "file": "app.apk",
                                "line": 0,
                                "code": "lib/armeabi-v7a/libfoo.so",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # Skeptic 裁决：抑制 iOS 误报（#30 loadSdk），确认 APK 真问题
            skeptic.write_text(
                json.dumps(
                    [
                        {
                            "match": {"location": "utils/sdk.js:18"},
                            "verdict": "false_positive",
                            "reason": "源码为业务函数 loadSdk()，包内无广告/IDFA 框架（greenlight #30 误报）。",
                        },
                        {
                            "match": {"finding_id": "GL-apk2-001"},
                            "verdict": "confirmed",
                            "reason": "已复核 APK 目录仅含 32 位库。",
                        },
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--greenlight",
                    str(gl_ios),
                    "--greenlight",
                    str(gl_apk),
                    "--skeptic",
                    str(skeptic),
                    "--out-dir",
                    str(out_dir),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("MERGED VERDICT=NEEDS_REVIEW", res.stdout)

            merged = json.loads((out_dir / "preflight-report.json").read_text(encoding="utf-8"))
            # 误报已移除，不再为 BLOCKED
            self.assertEqual(merged["summary"]["verdict"], "NEEDS_REVIEW")
            self.assertEqual(merged["summary"]["blocker_count"], 0)
            self.assertEqual(merged["summary"]["likely_count"], 1)
            self.assertEqual(merged["summary"]["suppressed_false_positives"], 1)

            # APK 项保留真实 detail/code 且平台归口 yingyongbao、已被 Skeptic 置 verified=True
            apk_item = merged["findings"][0]
            self.assertEqual(apk_item["platform"], "yingyongbao")
            self.assertEqual(apk_item["reason"], "APK contains only armeabi-v7a libraries")
            self.assertEqual(apk_item["evidence"]["snippet_or_field"], "lib/armeabi-v7a/libfoo.so")
            self.assertTrue(apk_item["skeptic_verified"])

            # 轨道矩阵自动补全 6 条轨道，且 greenlight summary.incomplete=true 时 verify_status=未验证
            self.assertEqual(len(merged["tracks"]), 6)
            t2 = [t for t in merged["tracks"] if t["track_id"] == "track2_binary_preflight"][0]
            self.assertEqual(t2["verify_status"], "未验证")
            t5 = [t for t in merged["tracks"] if t["track_id"] == "track5_privacy_dynamic"][0]
            self.assertEqual(t5["work_status"], "跳过")

    def test_extra_findings_missing_required_fields_fails_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "bad.json"
            bad.write_text(json.dumps([{"title": "缺字段"}]), encoding="utf-8")
            res = subprocess.run(
                [sys.executable, str(SCRIPT), "--extra-findings", str(bad), "--out-dir", str(root / "out")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 2)
            self.assertIn("bad.json", res.stderr)
            self.assertIn("缺少必填字段", res.stderr)

    def test_skeptic_rejects_unknown_verdict_and_uses_exact_title_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gl = root / "gl.json"
            gl.write_text(
                json.dumps(
                    {
                        "findings": [
                            {"severity": "CRITICAL", "title": "Tracking SDK without ATT", "detail": "d", "file": "a.js", "line": 1}
                        ]
                    }
                ),
                encoding="utf-8",
            )
            bad_sk = root / "bad_sk.json"
            bad_sk.write_text(json.dumps([{"finding_id": "GL-ipa-001", "verdict": "fp"}]), encoding="utf-8")
            res_bad = subprocess.run(
                [sys.executable, str(SCRIPT), "--greenlight", str(gl), "--skeptic", str(bad_sk), "--out-dir", str(root / "o1")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_bad.returncode, 2)
            self.assertIn("verdict 非法", res_bad.stderr)

            # 子串 "a" 不得误匹配 "Tracking SDK without ATT"
            sub_sk = root / "sub_sk.json"
            sub_sk.write_text(json.dumps([{"title": "a", "verdict": "false_positive"}]), encoding="utf-8")
            subprocess.run(
                [sys.executable, str(SCRIPT), "--greenlight", str(gl), "--skeptic", str(sub_sk), "--out-dir", str(root / "o2")],
                capture_output=True,
                text=True,
                check=True,
            )
            merged = json.loads((root / "o2" / "preflight-report.json").read_text(encoding="utf-8"))
            self.assertEqual(merged["summary"]["blocker_count"], 1)
            self.assertEqual(merged["summary"]["suppressed_false_positives"], 0)

    def test_extra_findings_rejects_invalid_status_or_severity_enum(self) -> None:
        for bad_item in (
            {"finding_id": "E-1", "platform": "app_store", "status": "confirmed", "severity": "high", "title": "Bad sev"},
            {"finding_id": "E-2", "platform": "app_store", "status": "Confirmed", "severity": "blocker", "title": "Bad status"},
        ):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                ef = root / "extra.json"
                ef.write_text(json.dumps([bad_item]), encoding="utf-8")
                res = subprocess.run(
                    [sys.executable, str(SCRIPT), "--extra-findings", str(ef), "--out-dir", str(root / "out")],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 2)
                self.assertIn("非法", res.stderr)

    def test_no_inputs_not_ready_and_multi_hit_false_positive_refused_and_bad_path_clean_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 无任何轨道输入时，6 轨全跳过不得判 READY
            subprocess.run(
                [sys.executable, str(SCRIPT), "--out-dir", str(root / "empty")],
                capture_output=True,
                text=True,
                check=True,
            )
            empty_rep = json.loads((root / "empty" / "preflight-report.json").read_text(encoding="utf-8"))
            self.assertEqual(empty_rep["summary"]["verdict"], "NEEDS_REVIEW")

            # 一条 false_positive 规则命中多条 finding 必须拒绝批量抑制（退出码 2）
            gl = root / "gl.json"
            gl.write_text(
                json.dumps(
                    {
                        "findings": [
                            {"severity": "CRITICAL", "title": "Dup Title", "detail": "d1", "file": "a.js", "line": 1},
                            {"severity": "HIGH", "title": "Dup Title", "detail": "d2", "file": "b.js", "line": 2},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            multi_sk = root / "multi_sk.json"
            multi_sk.write_text(json.dumps([{"title": "Dup Title", "verdict": "false_positive"}]), encoding="utf-8")
            res_multi = subprocess.run(
                [sys.executable, str(SCRIPT), "--greenlight", str(gl), "--skeptic", str(multi_sk), "--out-dir", str(root / "o_multi")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_multi.returncode, 2)
            self.assertIn("拒绝批量抑制", res_multi.stderr)

            # 不存在的输入文件应返回退出码 2 并给出可读错误（不抛 raw traceback）
            res_missing = subprocess.run(
                [sys.executable, str(SCRIPT), "--track1", str(root / "nope.json"), "--out-dir", str(root / "o_miss")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_missing.returncode, 2)
            self.assertNotIn("Traceback", res_missing.stderr)
            self.assertIn("错误：", res_missing.stderr)

    def test_track1_malformed_findings_type_and_greenlight_non_dict_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_t1 = root / "bad_t1.json"
            bad_t1.write_text(json.dumps({"findings": {"not": "a list"}}), encoding="utf-8")
            res_t1 = subprocess.run(
                [sys.executable, str(SCRIPT), "--track1", str(bad_t1), "--out-dir", str(root / "o_t1")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_t1.returncode, 2)
            self.assertNotIn("Traceback", res_t1.stderr)
            self.assertIn("必须是 JSON 数组", res_t1.stderr)

            noisy_gl = root / "noisy_gl.json"
            noisy_gl.write_text(
                json.dumps(
                    {
                        "findings": [
                            "unexpected_string_entry",
                            {"severity": "HIGH", "title": "Real Hit", "detail": "d", "file": "a.js", "line": 2},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            res_gl = subprocess.run(
                [sys.executable, str(SCRIPT), "--greenlight", str(noisy_gl), "--out-dir", str(root / "o_gl")],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("警告：", res_gl.stderr)
            self.assertIn("非 JSON 对象", res_gl.stderr)
            rep = json.loads((root / "o_gl" / "preflight-report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep["summary"]["likely_count"], 1)

            # P2-11: track1 数组内含非 dict 元素必须退出码 2 且无 Traceback、不写半成品
            bad_elem_t1 = root / "bad_elem_t1.json"
            bad_elem_t1.write_text(json.dumps({"findings": [1, "x"], "suppressed_fp_log": [1]}), encoding="utf-8")
            out_bad_elem = root / "o_bad_elem"
            res_elem = subprocess.run(
                [sys.executable, str(SCRIPT), "--track1", str(bad_elem_t1), "--out-dir", str(out_bad_elem)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_elem.returncode, 2)
            self.assertNotIn("Traceback", res_elem.stderr)
            self.assertIn("必须是 JSON 对象", res_elem.stderr)
            self.assertFalse((out_bad_elem / "preflight-report.json").exists())

            # P2-12: greenlight 根节点为字符串或缺少 findings 键时，必须告警且将轨道 2 标为未验证
            for name, payload in (("str_gl.json", '"not-an-object"'), ("empty_obj_gl.json", '{"meta": 1}')):
                gl_p = root / name
                gl_p.write_text(payload, encoding="utf-8")
                out_p = root / f"o_{name}"
                res_p = subprocess.run(
                    [sys.executable, str(SCRIPT), "--greenlight", str(gl_p), "--out-dir", str(out_p)],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertIn("警告：", res_p.stderr)
                rep_p = json.loads((out_p / "preflight-report.json").read_text(encoding="utf-8"))
                t2 = [t for t in rep_p["tracks"] if t["track_id"] == "track2_binary_preflight"][0]
                self.assertEqual(t2["verify_status"], "未验证")
                self.assertEqual(rep_p["summary"]["verdict"], "NEEDS_REVIEW")


if __name__ == "__main__":
    unittest.main()
