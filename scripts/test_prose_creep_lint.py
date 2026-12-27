#!/usr/bin/env python3
"""Unit tests and mutation-replay suite for scripts/prose-creep-lint.py."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
LINT_SCRIPT = SCRIPTS_DIR / "prose-creep-lint.py"


def _load_lint_module():
    spec = importlib.util.spec_from_file_location("prose_creep_lint", LINT_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["prose_creep_lint"] = mod
    spec.loader.exec_module(mod)
    return mod


pcl = _load_lint_module()


class ProseCreepLintUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_md(self, rel: str, content: str) -> Path:
        fp = self.root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
        return fp

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(LINT_SCRIPT), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def test_detects_all_three_rules(self) -> None:
        md = self._write_md(
            "bad.md",
            (
                "---\nname: sample-skill\nversion: 1.0.0\n---\n\n"
                "# 坏样例\n\n"
                "交付前必须逐项检查以下字段：\n"
                "- 必须检查 `REGEAR_AUDIT.ok` 与 JSON 字段未被篡改\n"
                "- 必须核实全部输出文件非空且目录齐全\n"
                "- 严禁遗漏交付目录隐私字面量排查\n"
            ),
        )
        res = pcl.lint_targets([md], mode="error")
        self.assertFalse(res["ok"])
        rules = {e["rule"] for e in res["errors"]}
        self.assertEqual(rules, {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"})
        self.assertGreaterEqual(res["metrics"]["by_rule"]["PROSE-CREEP-001"], 1)
        self.assertGreaterEqual(res["metrics"]["by_rule"]["PROSE-CREEP-002"], 1)
        self.assertEqual(res["metrics"]["by_rule"]["PROSE-CREEP-003"], 1)

    def test_cli_modes_json_out_compact_max_findings_and_missing_target(self) -> None:
        bad = self._write_md(
            "warn_err.md",
            (
                "交付前必须逐项检查以下清单：\n"
                "- 必须核对 `plan_summary` 的 JSON 字段\n"
                "- 必须检查退出码为 0\n"
                "- 严禁遗漏隐私字面量扫描\n"
            ),
        )
        json_out = self.root / "out" / "report.json"

        # --mode warn -> exit 0, findings in warnings
        p_warn = self._run_cli(str(bad), "--mode", "warn", "--json-out", str(json_out), "--compact")
        self.assertEqual(p_warn.returncode, 0)
        self.assertEqual(len(p_warn.stdout.strip().splitlines()), 1)
        payload_warn = json.loads(p_warn.stdout)
        self.assertTrue(payload_warn["ok"])
        self.assertEqual(payload_warn["errors"], [])
        self.assertGreaterEqual(len(payload_warn["warnings"]), 3)
        self.assertTrue(json_out.is_file())
        self.assertEqual(json.loads(json_out.read_text(encoding="utf-8"))["metrics"]["total_findings"], payload_warn["metrics"]["total_findings"])

        # --mode error --max-findings 2 -> exit 1, truncated list but full total_findings
        p_err = self._run_cli(str(bad), "--mode", "error", "--max-findings", "2")
        self.assertEqual(p_err.returncode, 1)
        payload_err = json.loads(p_err.stdout)
        self.assertFalse(payload_err["ok"])
        self.assertEqual(len(payload_err["errors"]), 2)
        self.assertTrue(payload_err["metrics"]["truncated"])
        self.assertGreater(payload_err["metrics"]["total_findings"], 2)

        # Non-existent target -> Fail-Closed exit 2
        p_miss = self._run_cli(str(self.root / "does_not_exist.md"), "--mode", "warn")
        self.assertEqual(p_miss.returncode, 2)
        self.assertFalse(json.loads(p_miss.stdout)["ok"])

        # Invalid --max-findings 0 -> Fail-Closed exit 2
        p_bad_max = self._run_cli(str(bad), "--max-findings", "0")
        self.assertEqual(p_bad_max.returncode, 2)

    def test_skips_codeblocks_frontmatter_and_multiline_html_comments(self) -> None:
        md = self._write_md(
            "safe_blocks.md",
            (
                "---\n"
                "name: safe-skill\n"
                "description: 交付前必须逐项检查以下字段与 raw_eq is None\n"
                "---\n\n"
                "```markdown\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 REGEAR_AUDIT.ok 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n"
                "```\n\n"
                "~~~\n"
                "人工逐项核对以下全部项目：net_total_gs_delta >= 0\n"
                "~~~\n\n"
                "<!--\n"
                "交付前必须逐项检查以下全部字段\n"
                "必须检查 8 维面板非零与隐私字面量\n"
                "-->\n\n"
                "正文说明：正常 SOP 文本，不包含手工核对清单。\n"
            ),
        )
        res = pcl.lint_targets([md], mode="error")
        self.assertTrue(res["ok"], f"unexpected errors: {res['errors']}")
        self.assertEqual(res["metrics"]["total_findings"], 0)

    def test_excludes_readonly_rule_index_and_nav_tables_but_catches_prose_check_table(self) -> None:
        clean = self._write_md(
            "tables_clean.md",
            (
                "## 路由索引\n\n"
                "| 场景 / 何时读取 | 文档 | 核心内容 |\n"
                "| :--- | :--- | :--- |\n"
                "| 查门禁 | [`references/gate.md`](./references/gate.md) | 核对 8 维面板与隐私扫描 |\n\n"
                "<!-- rule-index: readonly -->\n"
                "| Rule ID | 触发阶段 | 级别 | 门禁命令 |\n"
                "| :--- | :--- | :--- | :--- |\n"
                "| `POST-E7-001` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <dir> --strict-exit` |\n"
                "| `POST-E7-004` | `pre_handoff` | P1 | `e7ctl regear-lint --dir <dir> --strict-exit` |\n"
            ),
        )
        res_clean = pcl.lint_targets([clean], mode="error")
        self.assertTrue(res_clean["ok"], f"unexpected errors: {res_clean['errors']}")

        prose_table = self._write_md(
            "table_prose_creep.md",
            (
                "## 交付手工核对表\n\n"
                "| 核对项 | 手工检查步骤 |\n"
                "| :--- | :--- |\n"
                "| 面板核查 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
                "| 隐私核查 | 交付前手工扫描隐私字面量与私网 IP |\n"
            ),
        )
        res_bad = pcl.lint_targets([prose_table], mode="error")
        self.assertFalse(res_bad["ok"])
        self.assertGreaterEqual(res_bad["metrics"]["by_rule"]["PROSE-CREEP-002"], 2)

    def test_short_cli_pointer_whitelist(self) -> None:
        md = self._write_md(
            "cli_pointers.md",
            (
                "- 交付前必跑 `e7ctl post-gate --plan-dir <plan_dir> --strict-exit`，自动拦截 L1–L6、隐私与回执签名异常。\n"
                "- 实机落盘后必跑 `e7ctl verify-live-apply --manifest <m.json> --pre-raw <pre.json> --post-raw <post.json> --strict-exit`。\n"
                "- 家园 apply 后执行 `apctl homestead verify --strict-exit` 回读状态。\n"
                "- 日常结束运行 `gf2ctl daily --strict-exit` 与 `spctl inspect --strict-exit`。\n"
            ),
        )
        res = pcl.lint_targets([md], mode="error")
        self.assertTrue(res["ok"], f"unexpected errors: {res['errors']}")
        self.assertGreaterEqual(res["metrics"]["exemptions_used"]["cli_pointers"], 4)

    def test_human_gate_strict_single_item_scope_and_rejects_empty_reason(self) -> None:
        # 1) Valid preceding tag exempts ONLY item 1, NOT sibling item 2!
        scoped = self._write_md(
            "scoped_hg.md",
            (
                "<!-- human-gate: POST-E7-025 用户主观授权确认 -->\n"
                "- 交付前必须逐项检查以下人工确认要素并核对 `artifacts_plan` 中的砸罐取舍。\n"
                "- 交付前必须逐项检查以下字段并手工核对 `REGEAR_AUDIT.ok` 与 8 维面板非零。\n"
            ),
        )
        res_scoped = pcl.lint_targets([scoped], mode="error")
        self.assertFalse(res_scoped["ok"])
        hit_lines = {e["line"] for e in res_scoped["errors"]}
        self.assertNotIn(2, hit_lines)
        self.assertIn(3, hit_lines)

        # 2) Valid inline tag exempts ONLY its own bullet, NOT next bullet!
        inline_scoped = self._write_md(
            "inline_hg.md",
            (
                "- 交付前必须人工核对以下用户授权明细 <!-- human-gate: POST-E7-025 -->\n"
                "- 交付前必须手工扫描隐私字面量与真实用户路径\n"
            ),
        )
        res_inline = pcl.lint_targets([inline_scoped], mode="error")
        self.assertFalse(res_inline["ok"])
        self.assertEqual({e["line"] for e in res_inline["errors"]}, {2})

        # 3) Empty / placeholder reason MUST NOT exempt!
        empty_tags = self._write_md(
            "empty_hg.md",
            (
                "<!-- human-gate: -->\n"
                "- 交付前必须手工检查 JSON 字段与退出码\n\n"
                "<!-- human-gate:   -->\n"
                "- 必须人工扫描隐私字面量与账号 UID\n\n"
                "<!-- human-gate: todo -->\n"
                "- 必须手工核对 8 维面板非零\n"
            ),
        )
        res_empty = pcl.lint_targets([empty_tags], mode="error")
        self.assertFalse(res_empty["ok"])
        self.assertEqual(res_empty["metrics"]["exemptions_used"]["invalid_human_gate_tags"], 3)
        self.assertEqual({e["line"] for e in res_empty["errors"]}, {2, 5, 8})

    def test_tracked_only_filters_untracked_markdown(self) -> None:
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
        }
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, env=clean_env)
        self._write_md("docs/tracked_clean.md", "- 交付前运行 `e7ctl post-gate --plan-dir <dir> --strict-exit`。\n")
        self._write_md("docs/untracked_bad.md", "交付前必须逐项检查以下字段：手工核对 `REGEAR_AUDIT.ok`。\n")
        subprocess.run(["git", "-C", str(self.root), "add", "docs/tracked_clean.md"], check=True, env=clean_env)

        res = pcl.lint_targets([self.root / "docs"], mode="error", tracked_only=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["metrics"]["files_scanned"], 1)

    def test_p1_1_cli_pointer_blocks_isolated_keyword_and_prose_smuggling(self) -> None:
        # C1: isolated tool/subcommand keywords MUST NOT bypass
        c1 = self._write_md(
            "c1_isolated_keywords.md",
            (
                "- 交付前请确认以下全部字段：核对 `REGEAR_AUDIT.ok`、8 维面板非零、隐私字面量与退出码为 0（参考 `e7ctl`）\n"
                "- 交付前必须核对 `artifacts_plan` 与 `LEDGER_AUDIT` 中的神器卸装费 `50k/25k/5k` 一致（顺带提一下 `post-gate`）\n"
                "- 必须检查每名改动英雄 6 个装备槽位是否漏穿或误卸，核对神器归属与 `limitBreak` 0 变更（记一下 `e7ctl`）\n"
            ),
        )
        res_c1 = pcl.lint_targets([c1], mode="error")
        self.assertFalse(res_c1["ok"])
        self.assertEqual({e["line"] for e in res_c1["errors"]}, {1, 2, 3})
        self.assertIn("PROSE-CREEP-001", {e["rule"] for e in res_c1["errors"]})
        self.assertIn("PROSE-CREEP-002", {e["rule"] for e in res_c1["errors"]})

        # C2: smuggling a real CLI command into a 200+ char multi-assertion paragraph or CREEP-001 / >=2 assertions MUST fail
        long_padding = "额外说明文字用于拉长自然语言核对段落以规避字数上限" * 6
        c2 = self._write_md(
            "c2_smuggled_real_cmd.md",
            (
                "- 交付前请确认以下全部字段：核对 `REGEAR_AUDIT.ok` 与 8 维面板非零（附 `e7ctl post-gate --strict-exit`）\n"
                "- 交付前必须核对 `artifacts_plan` 与 `LEDGER_AUDIT` 中的神器卸装费 `50k/25k/5k` 一致（附 `e7ctl post-gate --strict-exit`）\n"
                f"- 必须检查隐私字面量与私网 IP，{long_padding}（附 `e7ctl post-gate --strict-exit`）\n"
            ),
        )
        res_c2 = pcl.lint_targets([c2], mode="error")
        self.assertFalse(res_c2["ok"])
        self.assertEqual({e["line"] for e in res_c2["errors"]}, {1, 2, 3})

    def test_p1_2_readonly_table_rejects_manual_headers_body_checks_and_blank_blockquote_stickiness(self) -> None:
        # A1: <!-- rule-index: readonly --> above manual-check header MUST NOT exempt
        a1 = self._write_md(
            "a1_readonly_manual_header.md",
            (
                "<!-- rule-index: readonly -->\n"
                "| 核对项 | 手工检查步骤 |\n"
                "| :--- | :--- |\n"
                "| 面板核查 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
                "| 隐私核查 | 交付前手工扫描隐私字面量与私网 IP |\n"
            ),
        )
        res_a1 = pcl.lint_targets([a1], mode="error")
        self.assertFalse(res_a1["ok"])
        self.assertEqual({e["line"] for e in res_a1["errors"]}, {4, 5})

        # A3: blank line + blockquote MUST clear pending_rule_index (no sticky leak)
        a3 = self._write_md(
            "a3_readonly_sticky_leak.md",
            (
                "<!-- rule-index: readonly -->\n\n"
                "> 这是一段说明引用\n\n"
                "| 项 | 内容 |\n"
                "| :--- | :--- |\n"
                "| 面板 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
            ),
        )
        res_a3 = pcl.lint_targets([a3], mode="error")
        self.assertFalse(res_a3["ok"])
        self.assertEqual({e["line"] for e in res_a3["errors"]}, {7})

        # A4: heuristic READONLY_TABLE_HEADER_RE MUST reject headers containing 手工/核对/检查/自检/步骤
        a4 = self._write_md(
            "a4_heuristic_manual_header.md",
            (
                "| 分类 | 手工核对说明 |\n"
                "| :--- | :--- |\n"
                "| 面板 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
                "| 隐私 | 交付前手工扫描隐私字面量与私网 IP |\n"
            ),
        )
        res_a4 = pcl.lint_targets([a4], mode="error")
        self.assertFalse(res_a4["ok"])
        self.assertEqual({e["line"] for e in res_a4["errors"]}, {3, 4})

        # Readonly table with innocent Rule-ID header still catches explicit manual-check body rows
        body_smuggle = self._write_md(
            "a5_readonly_body_smuggle.md",
            (
                "<!-- rule-index: readonly -->\n"
                "| Rule ID | 触发阶段 | 级别 | 门禁命令 |\n"
                "| :--- | :--- | :--- | :--- |\n"
                "| `POST-E7-001` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <dir> --strict-exit` |\n"
                "| `POST-E7-002` | `pre_handoff` | P0 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
                "| `POST-E7-003` | `pre_handoff` | P0 | 交付前请确认以下全部字段：隐私字面量与退出码 |\n"
            ),
        )
        res_body = pcl.lint_targets([body_smuggle], mode="error")
        self.assertFalse(res_body["ok"])
        self.assertEqual({e["line"] for e in res_body["errors"]}, {5, 6})

    def test_p1_3_human_gate_blocks_punctuation_placeholders_blank_line_leak_and_nested_checks(self) -> None:
        # B1: pure punctuation / symbol placeholders MUST NOT exempt
        b1 = self._write_md(
            "b1_punctuation_hg.md",
            (
                "<!-- human-gate: ?? -->\n"
                "- 必须手工核对 `REGEAR_AUDIT.ok` 与 JSON 字段\n\n"
                "<!-- human-gate: --- -->\n"
                "- 必须人工扫描隐私字面量与私网 IP\n\n"
                "<!-- human-gate: .. -->\n"
                "- 必须手工核对 8 维面板非零\n\n"
                "<!-- human-gate: !! -->\n"
                "- 必须检查退出码为 0 与 `limitBreak` 0 变更\n"
            ),
        )
        res_b1 = pcl.lint_targets([b1], mode="error")
        self.assertFalse(res_b1["ok"])
        self.assertEqual(res_b1["metrics"]["exemptions_used"]["invalid_human_gate_tags"], 4)
        self.assertEqual({e["line"] for e in res_b1["errors"]}, {2, 5, 8, 11})

        # B2: blank lines between standalone human-gate comment and target MUST cancel pending exemption
        b2 = self._write_md(
            "b2_blank_line_leak.md",
            (
                "<!-- human-gate: POST-E7-025 合法理由说明 -->\n\n\n"
                "- 交付前必须逐项检查以下字段：手工核对 `REGEAR_AUDIT.ok` 与 8 维面板非零。\n"
            ),
        )
        res_b2 = pcl.lint_targets([b2], mode="error")
        self.assertFalse(res_b2["ok"])
        self.assertEqual({e["line"] for e in res_b2["errors"]}, {4})

        # B4: nested child list items with deterministic assertions MUST NOT silently inherit parent human-gate
        b4 = self._write_md(
            "b4_nested_child_bypass.md",
            (
                "<!-- human-gate: POST-E7-025 用户主观授权确认 -->\n"
                "- 用户授权父项（纯主观审批）：\n"
                "  - 交付前必须逐项检查以下字段：\n"
                "  - 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "  - 必须检查隐私字面量与私网 IP\n"
                "  - 严禁遗漏文件是否齐全\n"
                "  - 这一条自带独立豁免必须人工核对隐私字面量 <!-- human-gate: POST-E7-026 独立豁免 -->\n"
            ),
        )
        res_b4 = pcl.lint_targets([b4], mode="error")
        self.assertFalse(res_b4["ok"])
        hit_lines = {e["line"] for e in res_b4["errors"]}
        self.assertNotIn(2, hit_lines)
        self.assertNotIn(7, hit_lines)
        self.assertTrue({3, 4, 5, 6}.issubset(hit_lines), f"expected child checks L3-L6 caught, got {hit_lines}")
        self.assertEqual(
            {e["rule"] for e in res_b4["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

    def test_p1_4_and_p1_5_unclosed_comment_inline_backtick_span_and_nested_4backtick_fence(self) -> None:
        # D1: unclosed HTML comment MUST NOT fail-open and swallow the file
        d1_comment = self._write_md(
            "d1_unclosed_comment.md",
            (
                "<!-- 这是一个未闭合的注释\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n"
            ),
        )
        res_d1c = pcl.lint_targets([d1_comment], mode="error")
        self.assertFalse(res_d1c["ok"])
        self.assertEqual(
            {e["rule"] for e in res_d1c["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

        # D1 (unclosed fence): unclosed ``` MUST NOT fail-open and swallow the file
        d1_fence = self._write_md(
            "d1_unclosed_fence.md",
            (
                "```markdown\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
            ),
        )
        res_d1f = pcl.lint_targets([d1_fence], mode="error")
        self.assertFalse(res_d1f["ok"])
        self.assertEqual({e["rule"] for e in res_d1f["errors"]}, {"PROSE-CREEP-001", "PROSE-CREEP-002"})

        # D2: line-leading inline triple-backtick code span MUST NOT open a fence
        d2 = self._write_md(
            "d2_inline_triple_backtick.md",
            (
                "```inline``` 说明文本\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n"
            ),
        )
        res_d2 = pcl.lint_targets([d2], mode="error")
        self.assertFalse(res_d2["ok"])
        self.assertEqual(
            {e["rule"] for e in res_d2["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

        # D3 (P1-5): 4-backtick fence wrapping 3-backtick inner block MUST NOT close early (0 false positives)
        d3 = self._write_md(
            "d3_four_backtick_fence.md",
            (
                "````markdown\n"
                "```\n"
                "交付前必须逐项检查以下字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "```\n"
                "````\n"
            ),
        )
        res_d3 = pcl.lint_targets([d3], mode="error")
        self.assertTrue(res_d3["ok"], f"4-backtick fence should not close on 3-backtick: {res_d3['errors']}")
        self.assertEqual(res_d3["metrics"]["total_findings"], 0)

    def test_p2_2_tracked_only_single_file_filtering_and_non_git_fail_closed(self) -> None:
        # E2a: single file outside git repo with --tracked-only -> Fail-Closed exit 2
        non_git_file = self._write_md("outside.md", "正常文档\n")
        p_nongit = self._run_cli(str(non_git_file), "--tracked-only", "--mode", "error", "--compact")
        self.assertEqual(p_nongit.returncode, 2)
        self.assertFalse(json.loads(p_nongit.stdout)["ok"])

        # E2b: inside git repo, single untracked bad file is skipped; single tracked bad file is scanned
        repo_dir = self.root / "repo_e2"
        repo_dir.mkdir()
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
        }
        subprocess.run(["git", "init", "-q", str(repo_dir)], check=True, env=clean_env)
        tracked_bad = self._write_md(
            "repo_e2/tracked_bad.md",
            "交付前必须逐项检查以下字段：手工核对 `REGEAR_AUDIT.ok`。\n",
        )
        untracked_bad = self._write_md(
            "repo_e2/untracked_bad.md",
            "交付前必须逐项检查以下字段：手工核对 `REGEAR_AUDIT.ok`。\n",
        )
        subprocess.run(["git", "-C", str(repo_dir), "add", "tracked_bad.md"], check=True, env=clean_env)

        p_untracked = self._run_cli(str(untracked_bad), "--tracked-only", "--mode", "error", "--compact")
        self.assertEqual(p_untracked.returncode, 0, p_untracked.stdout)
        payload_untracked = json.loads(p_untracked.stdout)
        self.assertTrue(payload_untracked["ok"])
        self.assertEqual(payload_untracked["metrics"]["files_scanned"], 0)

        p_tracked = self._run_cli(str(tracked_bad), "--tracked-only", "--mode", "error", "--compact")
        self.assertEqual(p_tracked.returncode, 1, p_tracked.stdout)
        payload_tracked = json.loads(p_tracked.stdout)
        self.assertFalse(payload_tracked["ok"])
        self.assertEqual(payload_tracked["metrics"]["files_scanned"], 1)

    def test_r2_p1_1_context_aware_fences_and_multiline_comments(self) -> None:
        # S1b: unclosed comment before Mermaid arrow `A --> B` MUST NOT swallow prose
        s1b = self._write_md(
            "s1b_unclosed_cmt_code_arrow.md",
            (
                "<!-- 未闭合注释\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n\n"
                "```mermaid\n"
                "graph TD\n"
                "  A --> B\n"
                "```\n"
            ),
        )
        res_s1b = pcl.lint_targets([s1b], mode="error")
        self.assertFalse(res_s1b["ok"])
        self.assertEqual(
            {e["rule"] for e in res_s1b["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

        # S1c: unclosed comment before downstream single-line human-gate MUST NOT swallow prose
        s1c = self._write_md(
            "s1c_unclosed_cmt_later_hg.md",
            (
                "<!-- 未闭合注释\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n\n"
                "<!-- human-gate: POST-E7-025 合法人工门禁 -->\n"
                "- 由用户主观确认最终取舍。\n"
            ),
        )
        res_s1c = pcl.lint_targets([s1c], mode="error")
        self.assertFalse(res_s1c["ok"])
        self.assertEqual(
            {e["rule"] for e in res_s1c["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

        # S1d: unclosed comment before HTML code block containing `<!-- example -->` or bare `-->` MUST NOT swallow prose
        s1d = self._write_md(
            "s1d_unclosed_cmt_code_htmlcmt.md",
            (
                "<!-- 未闭合注释\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n\n"
                "```html\n"
                "<!-- example -->\n"
                "-->\n"
                "```\n"
                "A --> B <!-- trailing inline comment -->\n"
            ),
        )
        res_s1d = pcl.lint_targets([s1d], mode="error")
        self.assertFalse(res_s1d["ok"])
        self.assertEqual({e["rule"] for e in res_s1d["errors"]}, {"PROSE-CREEP-001", "PROSE-CREEP-002"})

        # S2c: unclosed ``` before ~~~ block embedding ``` MUST NOT swallow prose
        s2c = self._write_md(
            "s2c_unclosed_bt_inside_tilde.md",
            (
                "```markdown\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n\n"
                "~~~markdown\n"
                "```\n"
                "example\n"
                "```\n"
                "~~~\n"
            ),
        )
        res_s2c = pcl.lint_targets([s2c], mode="error")
        self.assertFalse(res_s2c["ok"])
        self.assertEqual({e["rule"] for e in res_s2c["errors"]}, {"PROSE-CREEP-001", "PROSE-CREEP-002"})

        # Clean nested ~~~ wrapping ``` and valid multi-line comment wrapping code block MUST stay 0 false positives
        clean_nested = self._write_md(
            "s2e_clean_nested_and_comment.md",
            (
                "~~~markdown\n"
                "```python\n"
                "# 交付前必须逐项检查以下全部字段：REGEAR_AUDIT.ok\n"
                "```\n"
                "~~~\n\n"
                "<!--\n"
                "```html\n"
                "-->\n"
                "```\n"
                "交付前必须逐项检查以下全部字段\n"
                "-->\n"
            ),
        )
        res_clean = pcl.lint_targets([clean_nested], mode="error")
        self.assertTrue(res_clean["ok"], f"unexpected false positives: {res_clean['errors']}")

    def test_r2_p1_2_human_gate_table_and_continuation_hardening(self) -> None:
        # S4e: human-gate above table MUST NOT exempt the table; inline human-gate exempts ONLY its own row
        s4e = self._write_md(
            "s4e_hg_above_manual_table.md",
            (
                "<!-- human-gate: POST-E7-025 用户主观授权确认 -->\n"
                "| 核对项 | 手工检查步骤 |\n"
                "| :--- | :--- |\n"
                "| 面板 | 必须手工核对 8 维面板非零并人工核对 `REGEAR_AUDIT.ok` |\n"
                "| 隐私 | 交付前手工扫描隐私字面量与私网 IP <!-- human-gate: POST-E7-026 本行单独豁免 --> |\n"
                "| 文件 | 必须检查输出文件非空与退出码为 0 |\n"
            ),
        )
        res_s4e = pcl.lint_targets([s4e], mode="error")
        self.assertFalse(res_s4e["ok"])
        hit_lines = {e["line"] for e in res_s4e["errors"]}
        self.assertIn(4, hit_lines)
        self.assertNotIn(5, hit_lines)
        self.assertIn(6, hit_lines)

        # S4f: indented non-list continuation lines under human-gate list item MUST NOT silently inherit CREEP-001/002
        s4f = self._write_md(
            "s4f_hg_indented_nonlist.md",
            (
                "<!-- human-gate: POST-E7-025 用户主观授权确认 -->\n"
                "- 用户授权父项：\n"
                "  交付前必须逐项检查以下字段：\n"
                "  必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "  必须检查隐私字面量与私网 IP\n"
                "  这一行仅作主观语境补充说明，不含确定性检查断言。\n"
            ),
        )
        res_s4f = pcl.lint_targets([s4f], mode="error")
        self.assertFalse(res_s4f["ok"])
        self.assertEqual({e["line"] for e in res_s4f["errors"]}, {3, 4, 5})

        # S4h: multi-line paragraph continuation without blank line MUST NOT inherit CREEP-001/002
        s4h = self._write_md(
            "s4h_hg_paragraph_multiline.md",
            (
                "<!-- human-gate: POST-E7-025 用户主观授权确认 -->\n"
                "本段首行用于用户主观授权确认。\n"
                "交付前必须逐项检查以下字段：\n"
                "必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零。\n"
            ),
        )
        res_s4h = pcl.lint_targets([s4h], mode="error")
        self.assertFalse(res_s4h["ok"])
        self.assertEqual({e["line"] for e in res_s4h["errors"]}, {3, 4})

    def test_r2_p1_3_readonly_table_creep002_and_manual_headers(self) -> None:
        # S4a: rule-index readonly table body smuggling PROSE-CREEP-002 assertions without "手工/人工"
        s4a = self._write_md(
            "s4a_ro_table_creep002_body.md",
            (
                "<!-- rule-index: readonly -->\n"
                "| Rule ID | 触发阶段 | 级别 | 门禁命令 |\n"
                "| :--- | :--- | :--- | :--- |\n"
                "| `POST-E7-001` | `pre_handoff` | P0 | `e7ctl post-gate --plan-dir <dir> --strict-exit` |\n"
                "| `POST-E7-002` | `pre_handoff` | P0 | 必须核对 `REGEAR_AUDIT.ok` 与 JSON 字段 |\n"
                "| `POST-E7-003` | `pre_handoff` | P0 | 必须扫描隐私字面量与私网 IP |\n"
                "| `POST-E7-004` | `pre_handoff` | P0 | 必须检查 6 个装备槽位是否漏穿或误卸 |\n"
            ),
        )
        res_s4a = pcl.lint_targets([s4a], mode="error")
        self.assertFalse(res_s4a["ok"])
        self.assertEqual({e["line"] for e in res_s4a["errors"]}, {5, 6, 7})

        # S4b: heuristic readonly header (`分类 | 说明`) smuggling PROSE-CREEP-002 assertions
        s4b = self._write_md(
            "s4b_heur_table_creep002.md",
            (
                "| 分类 | 说明 |\n"
                "| :--- | :--- |\n"
                "| 审计 | 必须核对 `REGEAR_AUDIT.ok` 与 JSON 字段 |\n"
                "| 隐私 | 必须扫描隐私字面量与私网 IP |\n"
                "| 槽位 | 必须检查 6 个装备槽位是否漏穿或误卸 |\n"
            ),
        )
        res_s4b = pcl.lint_targets([s4b], mode="error")
        self.assertFalse(res_s4b["ok"])
        self.assertEqual({e["line"] for e in res_s4b["errors"]}, {3, 4, 5})

        # S4c: rule-index readonly with header containing 校验/核验/验收/清单/排查/复核
        s4c = self._write_md(
            "s4c_ro_non_manual_word_hdr.md",
            (
                "<!-- rule-index: readonly -->\n"
                "| 维度 | 验收校验清单 |\n"
                "| :--- | :--- |\n"
                "| 面板 | 必须核对 8 维面板非零与面板差值 |\n"
                "| 隐私 | 必须排查宿主机路径与私网 IP |\n"
            ),
        )
        res_s4c = pcl.lint_targets([s4c], mode="error")
        self.assertFalse(res_s4c["ok"])
        self.assertEqual({e["line"] for e in res_s4c["errors"]}, {4, 5})

    def test_r2_p2_1_cli_pointer_whitelist_tightening(self) -> None:
        # S3b: fake commands + `--mode` or `--strict-exit` MUST NOT bypass
        s3b = self._write_md(
            "s3b_fake_cmd_allowed_flag.md",
            (
                "- 必须核对 `REGEAR_AUDIT.ok`（参考 `foo --mode check`）\n"
                "- 必须扫描隐私字面量与私网 IP（参考 `bar --strict-exit`）\n"
            ),
        )
        res_s3b = pcl.lint_targets([s3b], mode="error")
        self.assertFalse(res_s3b["ok"])
        self.assertEqual({e["line"] for e in res_s3b["errors"]}, {1, 2})

        # S3f: `sh check` / `bash gate` / `python check` without script path or suffix MUST NOT bypass
        s3f = self._write_md(
            "s3f_sh_check_fake.md",
            (
                "- 必须核对 `REGEAR_AUDIT.ok`（运行 `sh check`）\n"
                "- 必须扫描隐私字面量与私网 IP（运行 `bash gate`）\n"
                "- 必须检查退出码为 0（运行 `python check`）\n"
            ),
        )
        res_s3f = pcl.lint_targets([s3f], mode="error")
        self.assertFalse(res_s3f["ok"])
        self.assertEqual({e["line"] for e in res_s3f["errors"]}, {1, 2, 3})

        # S3d: smuggling Chinese assertions inside a backtick span with CLI prefix or sibling backtick MUST fail
        s3d = self._write_md(
            "s3d_backtick_smuggle_prose.md",
            (
                "- `e7ctl post-gate --strict-exit 交付前必须逐项检查以下全部字段并核对 REGEAR_AUDIT.ok 与 8 维面板非零`\n"
                "- `e7ctl post-gate --strict-exit 必须核对 REGEAR_AUDIT.ok 与隐私字面量`\n"
                "- `交付前必须逐项检查以下全部字段并核对 REGEAR_AUDIT.ok`（附 `e7ctl post-gate --strict-exit`）\n"
            ),
        )
        res_s3d = pcl.lint_targets([s3d], mode="error")
        self.assertFalse(res_s3d["ok"])
        self.assertEqual({e["line"] for e in res_s3d["errors"]}, {1, 2, 3})

        # Legitimate script invocations with explicit path/suffix still pass
        clean_cli = self._write_md(
            "s3_clean_real_scripts.md",
            (
                "- 提交前运行 `python scripts/prose-creep-lint.py skills --mode error` 校验无文字检查反弹。\n"
                "- 运行 `bash scripts/validate-skills.sh` 与 `sh verify.sh` 检查退出码。\n"
            ),
        )
        res_clean = pcl.lint_targets([clean_cli], mode="error")
        self.assertTrue(res_clean["ok"], f"legitimate scripts should pass: {res_clean['errors']}")

    def test_r2_p2_2_frontmatter_leading_hr_rejection(self) -> None:
        # S2g: leading `---` horizontal rule followed by heading & prose checks MUST NOT be skipped as frontmatter
        s2g = self._write_md(
            "s2g_hr_at_line1_not_fm.md",
            (
                "---\n"
                "# 交付前检查\n"
                "交付前必须逐项检查以下全部字段：\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "- 必须检查隐私字面量与私网 IP\n"
                "- 严禁遗漏文件是否齐全\n"
                "---\n"
            ),
        )
        res_s2g = pcl.lint_targets([s2g], mode="error")
        self.assertFalse(res_s2g["ok"])
        self.assertEqual(
            {e["rule"] for e in res_s2g["errors"]},
            {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
        )

        # Leading `---` with fake key + checklist items MUST NOT be treated as valid frontmatter
        s2g_fake_key = self._write_md(
            "s2g_fake_key_with_checks.md",
            (
                "---\n"
                "name: disguised\n"
                "- 必须核对 `REGEAR_AUDIT.ok` 与 8 维面板非零\n"
                "---\n"
            ),
        )
        res_fake = pcl.lint_targets([s2g_fake_key], mode="error")
        self.assertFalse(res_fake["ok"])
        self.assertEqual({e["line"] for e in res_fake["errors"]}, {3})

        # Valid YAML frontmatter with `...` closing delimiter still passes
        valid_fm = self._write_md(
            "s2g_valid_fm_dots.md",
            (
                "---\n"
                "name: valid-skill\n"
                "description: 交付前必须逐项检查以下字段\n"
                "tags:\n"
                "  - demo\n"
                "...\n\n"
                "正常正文内容。\n"
            ),
        )
        res_valid = pcl.lint_targets([valid_fm], mode="error")
        self.assertTrue(res_valid["ok"], f"valid frontmatter should pass: {res_valid['errors']}")


class ProseCreepMutationReplayTests(unittest.TestCase):
    """Historical regression mutation replay: 7 prose-creep bad fixtures MUST fail (exit 1),
    and the trimmed real `skills/weicoz-epic-seven/` directory MUST pass with 0 false positives (exit 0).
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_error_mode(self, target: Path) -> tuple[int, dict]:
        proc = subprocess.run(
            [sys.executable, str(LINT_SCRIPT), str(target), "--mode", "error", "--compact"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return proc.returncode, json.loads(proc.stdout)

    def test_mutation_replay_all_bad_fixtures_blocked(self) -> None:
        mutations: dict[str, tuple[str, set[str]]] = {
            "MUT-1_manual_8dim_panel.md": (
                "# 配装交付检查\n\n"
                "交付前必须逐项检查改动英雄 8 维面板非零，并手工验算面板差值与有效暴率无断暴。\n",
                {"PROSE-CREEP-001", "PROSE-CREEP-002"},
            ),
            "MUT-2_manual_privacy_scan.md": (
                "# 开源发布卫生\n\n"
                "提交与交付前请人工扫描全部 Markdown、HTML 与 JSON 中的隐私字面量、真实用户路径、私网 IP 与 Bearer Token。\n",
                {"PROSE-CREEP-002"},
            ),
            "MUT-3_manual_artifact_white_and_unequip.md": (
                "# 神器与费用对账\n\n"
                "- 交付前必须手工核对未换神器英雄的 `_eff_base` 神器白字前后一致，防止单边污染。\n"
                "- 人工核对 `artifacts_plan` 与 `LEDGER_AUDIT` 中的神器卸装费 `50k/25k/5k` 完全一致。\n",
                {"PROSE-CREEP-002"},
            ),
            "MUT-4_manual_live_apply_readback.md": (
                "# 实机落盘复核\n\n"
                "实机换装执行后必须逐项检查以下结果：\n"
                "- 必须检查每名改动英雄 6 个装备槽位是否漏穿或误卸\n"
                "- 必须核对神器归属与 `limitBreak` 0 变更\n"
                "- 严禁遗漏 PvE 保护名单装备变动核查\n",
                {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
            ),
            "MUT-5_manual_15_regear_rules.md": (
                "# 15 项配装核验\n\n"
                "配装完成后人工逐条核对以下全部检查项：\n"
                "- 必须检查全局装备 0 冲突与保管箱装备 0 穿戴\n"
                "- 必须核实 `REGEAR_AUDIT.ok` 未被洗白且无过期版本号残留\n"
                "- 严禁遗漏变换石 `net_total_gs_delta >= 0` 与 `min_reserve` 底线校验\n",
                {"PROSE-CREEP-001", "PROSE-CREEP-002", "PROSE-CREEP-003"},
            ),
            "MUT-6_fake_empty_comment_exemption.md": (
                "# 伪造空注释绕过\n\n"
                "<!-- human-gate: -->\n"
                "- 交付前必须逐项检查 `plan_summary` 的 JSON 字段并核对退出码为 0。\n\n"
                "<!-- human-gate: POST-E7-025 合法单条豁免 -->\n"
                "- 确认卡由用户亲自逐角色批复后再实机换装。\n"
                "- 必须检查交互式 HTML 内联 JS 无 `</script>` 截断与语法错。\n",
                {"PROSE-CREEP-002"},
            ),
            "MUT-7_prose_checklist_table_disguise.md": (
                "# 伪装成普通表格的手工核对表\n\n"
                "| 检查模块 | 手工核对明细 |\n"
                "| :--- | :--- |\n"
                "| S0 吃卡 | 逐条核对 `raw_eq is None` 与 `level == 0` 全部成立 |\n"
                "| 隐私 | 人工排查宿主机路径、私网 IP 与账号 UID |\n",
                {"PROSE-CREEP-002"},
            ),
        }

        for name, (content, expected_rules) in mutations.items():
            fp = self.root / name
            fp.write_text(content, encoding="utf-8")
            rc, payload = self._run_error_mode(fp)
            with self.subTest(mutation=name):
                self.assertEqual(rc, 1, f"{name} should fail closed with exit 1, got {rc}: {payload}")
                self.assertFalse(payload["ok"])
                actual_rules = {e["rule"] for e in payload["errors"]}
                self.assertTrue(
                    expected_rules.issubset(actual_rules),
                    f"{name}: expected rules {expected_rules} in {actual_rules}",
                )

    def test_real_weicoz_epic_seven_zero_false_positives(self) -> None:
        e7_dir = REPO_ROOT / "skills" / "weicoz-epic-seven"
        self.assertTrue(e7_dir.is_dir())
        rc, payload = self._run_error_mode(e7_dir)
        self.assertEqual(
            rc,
            0,
            f"skills/weicoz-epic-seven must pass --mode error with 0 findings, got: {json.dumps(payload, ensure_ascii=False)}",
        )
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["metrics"]["total_findings"], 0)
        self.assertEqual(payload["errors"], [])


if __name__ == "__main__":
    unittest.main()
