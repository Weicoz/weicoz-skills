#!/usr/bin/env python3
"""Unit tests for scripts/agents-md-lint.py and scripts/skill-budget-lint.py."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent


def _load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


agents_lint = _load_module("agents_md_lint", "agents-md-lint.py")
skill_lint = _load_module("skill_budget_lint", "skill-budget-lint.py")


class AgentsMdLintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_source(self, content: str) -> Path:
        src = self.root / "AGENTS.md"
        src.write_text(content, encoding="utf-8")
        return src

    def test_valid_source_and_links_pass(self) -> None:
        src = self._write_source("# Rules\n\nline 3\n@~/RTK.md\n")
        sym = self.root / "codex_AGENTS.md"
        sym.symlink_to(src)
        imp = self.root / "CLAUDE.md"
        imp.write_text(f"@{src.resolve()}\n# Local note\n", encoding="utf-8")
        opt = self.root / "opencode_AGENTS.md"

        res = agents_lint.lint_agents(
            src,
            symlinks=[str(sym)],
            imports=[(str(imp), f"@{src.resolve()}")],
            optional_symlinks=[str(opt)],
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["gate"], "agents-md-lint")
        self.assertEqual(res["mode"], "strict")
        self.assertEqual(res["errors"], [])
        self.assertEqual([w["rule"] for w in res["warnings"]], ["optional_entry_missing"])

    def test_66_lines_exceeds_default_limit(self) -> None:
        src = self._write_source("\n".join(f"line {i}" for i in range(1, 67)) + "\n")
        res = agents_lint.lint_agents(src, check_links=False)
        self.assertFalse(res["ok"])
        rules = [e["rule"] for e in res["errors"]]
        self.assertIn("max_lines_exceeded", rules)
        self.assertEqual(res["metrics"]["lines"], 66)

    def test_over_10kb_exceeds_byte_limit(self) -> None:
        src = self._write_source("a" * 10241 + "\n")
        res = agents_lint.lint_agents(src, check_links=False)
        self.assertFalse(res["ok"])
        self.assertIn("max_bytes_exceeded", [e["rule"] for e in res["errors"]])
        self.assertGreater(res["metrics"]["bytes"], 10240)

    def test_hardcoded_secret_detected_and_redacted(self) -> None:
        fake_token = "sk-" + "A1b2C3d4E5f6G7h8I9j0"
        src = self._write_source(f"# Rules\ntoken = {fake_token}\n")
        res = agents_lint.lint_agents(src, check_links=False)
        self.assertFalse(res["ok"])
        secret_errs = [e for e in res["errors"] if e["rule"] == "hardcoded_secret"]
        self.assertEqual(len(secret_errs), 1)
        self.assertEqual(secret_errs[0]["line"], 2)
        self.assertEqual(secret_errs[0]["detail"], "redacted")
        self.assertNotIn(fake_token, json.dumps(res))

    def test_fake_symlink_and_wrong_target_detected(self) -> None:
        src = self._write_source("# Rules\n")
        other = self.root / "OTHER.md"
        other.write_text("# Other\n", encoding="utf-8")

        copied_file = self.root / "copied_AGENTS.md"
        copied_file.write_text("# Copied\n", encoding="utf-8")
        wrong_sym = self.root / "wrong_AGENTS.md"
        wrong_sym.symlink_to(other)
        missing_sym = self.root / "missing_AGENTS.md"

        res = agents_lint.lint_agents(
            src,
            symlinks=[str(copied_file), str(wrong_sym), str(missing_sym)],
            imports=[],
            optional_symlinks=[],
        )
        self.assertFalse(res["ok"])
        rules = {e["rule"] for e in res["errors"]}
        self.assertEqual(rules, {"entry_not_symlink", "entry_wrong_target", "entry_missing"})

    def test_duplicate_rtk_import_in_source_and_entry(self) -> None:
        src = self._write_source("# Rules\n@~/RTK.md\n@~/RTK.md\n")
        imp = self.root / "CLAUDE.md"
        imp.write_text(f"@{src.resolve()}\n@~/RTK.md\n", encoding="utf-8")

        res = agents_lint.lint_agents(
            src,
            symlinks=[],
            imports=[(str(imp), f"@{src.resolve()}")],
            optional_symlinks=[],
        )
        self.assertTrue(res["ok"])
        warn_rules = [w["rule"] for w in res["warnings"]]
        self.assertIn("duplicate_import", warn_rules)
        self.assertIn("duplicate_rtk_import", warn_rules)

    def test_cli_exit_codes_and_compact_json(self) -> None:
        src = self._write_source("# Clean\n")
        ok_proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "agents-md-lint.py"), "--source", str(src), "--no-links", "--compact"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(ok_proc.returncode, 0)
        self.assertEqual(len(ok_proc.stdout.strip().splitlines()), 1)
        payload = json.loads(ok_proc.stdout)
        self.assertTrue(payload["ok"])

        bad_proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "agents-md-lint.py"), "--source", str(src), "--import", "malformed_no_sep"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(bad_proc.returncode, 2)
        self.assertFalse(json.loads(bad_proc.stdout)["ok"])


class SkillBudgetLintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_skill(self, name: str, content: str, extra_files: dict[str, str] | None = None) -> Path:
        sd = self.root / name
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "SKILL.md").write_text(content, encoding="utf-8")
        for rel, data in (extra_files or {}).items():
            fp = sd / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(data, encoding="utf-8")
        return sd

    def test_over_budget_warn_vs_strict(self) -> None:
        long_desc = "x" * 450
        long_body = "body\n" * 4000
        self._make_skill(
            "weicoz-heavy",
            f"---\nname: weicoz-heavy\nversion: 1.0.0\ndescription: {long_desc}\n---\n\n{long_body}",
        )

        warn_res = skill_lint.lint_skills(self.root, mode="warn", max_desc_chars=400, max_body_bytes=16384)
        self.assertTrue(warn_res["ok"])
        self.assertEqual(warn_res["errors"], [])
        warn_rules = {w["rule"] for w in warn_res["warnings"]}
        self.assertIn("desc_over_budget", warn_rules)
        self.assertIn("skill_md_over_budget", warn_rules)
        self.assertIn("extract_references_candidate", warn_rules)

        strict_res = skill_lint.lint_skills(self.root, mode="strict", max_desc_chars=400, max_body_bytes=16384)
        self.assertFalse(strict_res["ok"])
        err_rules = {e["rule"] for e in strict_res["errors"]}
        self.assertIn("desc_over_budget", err_rules)
        self.assertIn("skill_md_over_budget", err_rules)

    def test_hard_frontmatter_errors_always_fail(self) -> None:
        self._make_skill("weicoz-nofm", "# Missing frontmatter\n")
        self._make_skill("weicoz-mismatch", "---\nname: other-name\ndescription: ok\n---\nBody\n")
        self._make_skill("weicoz-nodesc", "---\nname: weicoz-nodesc\n---\nBody\n")

        res = skill_lint.lint_skills(self.root, mode="warn")
        self.assertFalse(res["ok"])
        err_rules = {e["rule"] for e in res["errors"]}
        self.assertTrue({"missing_frontmatter", "name_mismatch", "missing_description"}.issubset(err_rules))

    def test_frontmatter_line_offset_and_true_dangling_ref(self) -> None:
        # Lines:
        # 1: ---
        # 2: name: weicoz-refcheck
        # 3: version: 1.0.0
        # 4: description: >
        # 5:   line one
        # 6:   line two
        # 7: ---
        # 8:
        # 9: # Heading
        # 10: See `references/real-missing.md` for details.
        content = (
            "---\n"
            "name: weicoz-refcheck\n"
            "version: 1.0.0\n"
            "description: >\n"
            "  line one\n"
            "  line two\n"
            "---\n"
            "\n"
            "# Heading\n"
            "See `references/real-missing.md` for details.\n"
        )
        self._make_skill("weicoz-refcheck", content)

        # Even in strict mode, dangling_relative_ref stays a warning (never hard-blocks).
        res = skill_lint.lint_skills(self.root, mode="strict")
        self.assertTrue(res["ok"])
        self.assertEqual(res["errors"], [])
        self.assertEqual(len(res["warnings"]), 1)
        w = res["warnings"][0]
        self.assertEqual(w["rule"], "dangling_relative_ref")
        self.assertEqual(w["line"], 10)
        self.assertIn("references/real-missing.md", w["detail"])

    def test_sibling_external_and_template_exemptions(self) -> None:
        self._make_skill(
            "weicoz-provider",
            "---\nname: weicoz-provider\ndescription: provider\n---\nBody\n",
            extra_files={"references/shared-guide.md": "# Shared\n"},
        )
        self._make_skill(
            "weicoz-consumer",
            (
                "---\n"
                "name: weicoz-consumer\n"
                "description: consumer\n"
                "---\n"
                "1. 兄弟引用：`weicoz-provider` 的 `references/shared-guide.md`\n"
                "2. 外部 Skill：按 `orchestration`「`references/placement-and-remote.md`」派单\n"
                "3. 外部命令：先查 `orca orchestration worker-show`，按 `references/recovery-and-cleanup.md` 处置\n"
                "4. 环境变量路径：加载 `$TOOLS_DIR/app-store-preflight-skills` 里的 `references/rules/china.md`\n"
                "5. 外部 wx-cli：先读取 `wx-cli` Skill，查找 `scripts/wx.sh`\n"
                "6. 模板目标路径：复制到 `scripts/arch-guard.sh` 与 `assets/scripts/game/TestHook.ts`\n"
                "7. 真实断链：请查阅 `references/truly-missing.md`\n"
            ),
            extra_files={
                "assets/templates/scripts/arch-guard.sh": "#!/bin/sh\n",
                "references/TestHook.ts": "export {};\n",
            },
        )

        res = skill_lint.lint_skills(self.root, mode="warn")
        self.assertTrue(res["ok"])
        dangling = [w for w in res["warnings"] if w["rule"] == "dangling_relative_ref"]
        self.assertEqual(len(dangling), 1)
        self.assertIn("references/truly-missing.md", dangling[0]["detail"])
        self.assertEqual(dangling[0]["line"], 11)

    def test_tracked_only_filters_untracked_dirs(self) -> None:
        import os

        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
        }
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, env=clean_env)
        skills_dir = self.root / "skills"
        tracked = skills_dir / "weicoz-tracked"
        tracked.mkdir(parents=True)
        (tracked / "SKILL.md").write_text("---\nname: weicoz-tracked\ndescription: ok\n---\nBody\n", encoding="utf-8")
        untracked = skills_dir / "weicoz-wip"
        untracked.mkdir(parents=True)
        (untracked / "SKILL.md").write_text("# Broken WIP without frontmatter\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "skills/weicoz-tracked/SKILL.md"], check=True, env=clean_env)

        res = skill_lint.lint_skills(skills_dir, mode="strict", tracked_only=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["metrics"]["scanned"], 1)


if __name__ == "__main__":
    unittest.main()
