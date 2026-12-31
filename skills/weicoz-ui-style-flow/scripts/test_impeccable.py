"""Opt-in isolated Impeccable low-contrast regression. Never downloads or silently passes when missing."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class ToolMissingError(RuntimeError):
    """Raised when no preinstalled local impeccable binary is available."""


def _semver_key(version_name):
    parts = []
    for chunk in version_name.split("."):
        if chunk.isdigit():
            parts.append((1, int(chunk)))
        else:
            parts.append((0, chunk))
    return tuple(parts)


def find_engine(explicit=None, home=None):
    """Locate a preinstalled local impeccable binary without network or launcher fallback."""
    if explicit is not None:
        candidate = Path(explicit)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        raise ToolMissingError(f"指定的 impeccable 引擎不存在或不可执行（未实跑）: {explicit}")

    base_home = Path(home) if home is not None else Path.home()
    bin_root = base_home / ".impeccable" / "bin"
    if bin_root.is_dir():
        candidates = []
        for entry in bin_root.iterdir():
            exe = entry / "impeccable"
            if entry.is_dir() and exe.is_file() and os.access(exe, os.X_OK):
                candidates.append((_semver_key(entry.name), exe))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            return candidates[0][1]

    which_bin = shutil.which("impeccable")
    if which_bin:
        candidate = Path(which_bin)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate

    raise ToolMissingError(
        "未检测到本机已安装的 impeccable 引擎（未实跑，禁止自动下载；请先安装或通过 --engine 指定可执行路径）"
    )


def make_low_contrast_html(sample_html):
    """Inject a deterministic low-contrast heading fault into sample.html and return (html, line_no)."""
    lines = sample_html.splitlines(keepends=True)
    target_line = None
    for idx, line in enumerate(lines, start=1):
        if "<h1" in line and "color: #142d37;" in line:
            lines[idx - 1] = line.replace("color: #142d37;", "color: #eeeeee;", 1)
            target_line = idx
            break
    if target_line is None:
        raise AssertionError("样例 HTML 缺少预期的 h1 对比度基准行（color: #142d37;）")
    return "".join(lines), target_line


def run_detect(engine, target_file, isolated_home):
    """Invoke local impeccable detect --json with isolated HOME and macOS network-deny sandbox when present."""
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        cmd = [
            "sandbox-exec",
            "-p",
            "(version 1)(allow default)(deny network*)",
            str(engine),
            "detect",
            "--json",
            str(target_file),
        ]
        sandbox = "sandbox-exec:deny-network"
    else:
        cmd = [str(engine), "detect", "--json", str(target_file)]
        sandbox = "isolated-home-only"

    env = dict(os.environ, HOME=str(isolated_home))
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
    try:
        findings = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"impeccable detect 输出非合法 JSON (rc={proc.returncode}): {proc.stdout[:300]} {proc.stderr[:300]}"
        ) from exc
    if not isinstance(findings, list):
        raise AssertionError(f"impeccable detect 输出不是 JSON 列表 (rc={proc.returncode})")
    return {"rc": proc.returncode, "findings": findings, "sandbox": sandbox}


def _sanitize_finding(finding):
    clean = dict(finding)
    if "file" in clean and isinstance(clean["file"], str):
        clean["file"] = Path(clean["file"]).name
    return clean


def assert_contrast_cycle(before_result, after_result, target_line):
    """Assert low-contrast warning is detected before fix and disappears after fix."""
    before_rc = before_result["rc"]
    after_rc = after_result["rc"]
    before_findings = before_result["findings"]
    after_findings = after_result["findings"]

    if before_rc == 0:
        raise AssertionError(f"低对比反例返回退出码 0，未触发告警: {before_findings}")

    matched = [
        item
        for item in before_findings
        if isinstance(item, dict)
        and item.get("antipattern") == "low-contrast"
        and item.get("line") == target_line
        and "#eeeeee" in str(item.get("snippet", "")).lower()
        and "#ffffff" in str(item.get("snippet", "")).lower()
    ]
    if not matched:
        raise AssertionError(
            f"低对比反例未检出第 {target_line} 行的 low-contrast 告警，实际输出: {before_findings}"
        )

    if after_rc != 0:
        raise AssertionError(f"修正后样例仍返回非零退出码 {after_rc}: {after_findings}")

    remaining_low_contrast = [
        item
        for item in after_findings
        if isinstance(item, dict) and item.get("antipattern") == "low-contrast"
    ]
    if remaining_low_contrast:
        raise AssertionError(f"修正后 low-contrast 告警未消失: {remaining_low_contrast}")
    if after_findings:
        raise AssertionError(f"修正后样例存在意外残留告警: {after_findings}")

    return {
        "status": "passed",
        "executed": True,
        "target_line": target_line,
        "before_rc": before_rc,
        "after_rc": after_rc,
        "before_findings": [_sanitize_finding(item) for item in matched],
        "after_findings": [],
        "sandbox": before_result.get("sandbox", ""),
    }


def run(engine_path=None):
    engine = find_engine(explicit=engine_path)
    base = Path(__file__).resolve().parent
    sample_html = (base / "sample.html").read_text(encoding="utf-8")
    broken_html, target_line = make_low_contrast_html(sample_html)
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        isolated_home = tmp / "home"
        isolated_home.mkdir()
        before_file = tmp / "before.html"
        after_file = tmp / "after.html"
        before_file.write_text(broken_html, encoding="utf-8")
        after_file.write_text(sample_html, encoding="utf-8")
        before_res = run_detect(engine, before_file, isolated_home)
        after_res = run_detect(engine, after_file, isolated_home)
    report = assert_contrast_cycle(before_res, after_res, target_line)
    report["engine_version"] = engine.parent.name if engine.parent.parent.name == "bin" else "external"
    return report


class TestImpeccableContract(unittest.TestCase):
    """Offline contract tests verifying missing-tool rejection and strict contrast assertions."""

    def test_missing_engine_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as empty_home:
            with patch("shutil.which", return_value=None):
                with self.assertRaises(ToolMissingError):
                    find_engine(explicit=None, home=empty_home)
            with self.assertRaises(ToolMissingError):
                find_engine(explicit=str(Path(empty_home) / "missing-impeccable"))

    def test_cli_missing_engine_exits_nonzero_with_explicit_json(self):
        with tempfile.TemporaryDirectory() as d:
            missing = Path(d) / "no-such-impeccable"
            proc = subprocess.run(
                [sys.executable, "-B", str(Path(__file__).resolve()), "--engine", str(missing)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 2)
            payload = json.loads(proc.stderr)
            self.assertEqual(payload["status"], "missing_tool")
            self.assertIs(payload["executed"], False)
            self.assertIn("未实跑", payload["error"])

    def test_assert_contrast_cycle_detects_and_clears(self):
        before = {
            "rc": 2,
            "sandbox": "isolated-home-only",
            "findings": [{
                "antipattern": "low-contrast",
                "name": "Low contrast text",
                "severity": "warning",
                "file": "/tmp/before.html",
                "line": 31,
                "snippet": "1.2:1 (need 3:1) — text #eeeeee on #ffffff",
            }],
        }
        after = {"rc": 0, "sandbox": "isolated-home-only", "findings": []}
        report = assert_contrast_cycle(before, after, 31)
        self.assertEqual(report["status"], "passed")
        self.assertIs(report["executed"], True)
        self.assertEqual(report["before_findings"][0]["file"], "before.html")
        self.assertEqual(report["after_findings"], [])

    def test_assert_contrast_cycle_rejects_missed_or_persistent_warnings(self):
        good_before = {
            "rc": 2,
            "findings": [{
                "antipattern": "low-contrast",
                "line": 31,
                "snippet": "1.2:1 (need 3:1) — text #eeeeee on #ffffff",
            }],
        }
        empty_ok = {"rc": 0, "findings": []}
        # Missed detection on broken HTML
        with self.assertRaises(AssertionError):
            assert_contrast_cycle(empty_ok, empty_ok, 31)
        # Wrong antipattern on broken HTML
        wrong_kind = {"rc": 2, "findings": [{"antipattern": "other", "line": 31, "snippet": "#eeeeee #ffffff"}]}
        with self.assertRaises(AssertionError):
            assert_contrast_cycle(wrong_kind, empty_ok, 31)
        # Warning still present after fix
        with self.assertRaises(AssertionError):
            assert_contrast_cycle(good_before, good_before, 31)
        # Warning still present even if rc were 0
        leaked = {"rc": 0, "findings": good_before["findings"]}
        with self.assertRaises(AssertionError):
            assert_contrast_cycle(good_before, leaked, 31)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", default=None, help="已安装的 impeccable 可执行文件路径（不自动下载）")
    parser.add_argument("--self-test", action="store_true", help="运行离线契约自测（含缺失引擎拒通过与断言反证）")
    args = parser.parse_args(argv)

    if args.self_test:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestImpeccableContract)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1

    try:
        report = run(engine_path=args.engine)
    except ToolMissingError as err:
        print(json.dumps({"status": "missing_tool", "executed": False, "error": str(err)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    except (AssertionError, OSError, subprocess.SubprocessError) as err:
        print(json.dumps({"status": "failed", "executed": False, "error": str(err)}, ensure_ascii=False),
              file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
