#!/usr/bin/env python3
"""Unit tests for weicoz-pstack-sync."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pstack_sync as ps  # noqa: E402


class TestPstackSync(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        self.tiers = self.home / ".agents" / "skill-tiers"
        self.sm = self.home / ".skills-manager"
        self.tiers.mkdir(parents=True)
        (self.sm / "skills").mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_load_config_defaults_have_no_private_presets_and_three_l2(self) -> None:
        cfg = ps.load_config(env={}, home=self.home)
        self.assertEqual(cfg.presets, [])
        self.assertEqual(sorted(cfg.l2_skills.keys()), ["blast-radius", "deslop", "statechart"])
        self.assertNotIn("make-pr-easy-to-review", cfg.l2_skills)
        self.assertEqual(cfg.skip, {"tdd"})
        self.assertEqual(cfg.rename, {"teach": "pstack-teach"})

    def test_load_config_precedence_env_over_file(self) -> None:
        cfg_file = self.tiers / "pstack-sync.config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "repo": "example/from-file",
                    "presets": ["PresetA", "PresetB"],
                }
            ),
            encoding="utf-8",
        )
        cfg = ps.load_config(
            env={
                "SKILL_TIERS_HOME": str(self.tiers),
                "PSTACK_SYNC_PRESETS": "PresetEnv1, PresetEnv2",
            },
            home=self.home,
            cli_overrides={"repo": "example/from-cli"},
        )
        self.assertEqual(cfg.repo, "example/from-cli")
        self.assertEqual(cfg.presets, ["PresetEnv1", "PresetEnv2"])

    def test_parse_tree_snapshot_blocks_truncated_and_symlink(self) -> None:
        with self.assertRaises(ps.SyncBlockedError):
            ps.parse_tree_snapshot({"truncated": True, "tree": []})

        with self.assertRaises(ps.SyncBlockedError):
            ps.parse_tree_snapshot(
                {
                    "truncated": False,
                    "tree": [
                        {
                            "path": "plugins/pstack/skills/evil",
                            "mode": "120000",
                            "type": "blob",
                            "sha": "abc",
                        }
                    ],
                }
            )

        skills, agents, other = ps.parse_tree_snapshot(
            {
                "truncated": False,
                "tree": [
                    {"path": "plugins/pstack/skills/deslop", "mode": "040000", "type": "tree", "sha": "s1"},
                    {"path": "plugins/pstack/agents/comment-sicko.md", "mode": "100644", "type": "blob", "sha": "a1"},
                    {"path": "plugins/pstack/hooks/hooks.json", "mode": "100644", "type": "blob", "sha": "o1"},
                    {"path": "README.md", "mode": "100644", "type": "blob", "sha": "r1"},
                ],
            }
        )
        self.assertEqual(skills, {"deslop": "s1"})
        self.assertEqual(agents, {"comment-sicko.md": "a1"})
        self.assertEqual(other, {"plugins/pstack/hooks/hooks.json": "o1"})

    def test_compute_sync_plan_collisions_and_demotion(self) -> None:
        cfg = ps.load_config(env={}, home=self.home)
        manifest = {
            "l1": ["tdd", "teach"],
            "l2": {
                "make-pr-easy-to-review": "old L2 pstack skill",
                "custom-non-pstack": "other L2 skill",
            },
            "hubs": {
                "weicoz-hub-agent-ops": {"skills": {"weicoz-pstack-sync": "sync tool"}},
                "weicoz-hub-pstack": {"skills": {"poteto-mode": "mode"}},
            },
        }
        installed = {
            "make-pr-easy-to-review": {
                "name": "make-pr-easy-to-review",
                "source_ref": "https://github.com/michael-denyer/pstack-claude",
            },
            "custom-non-pstack": {
                "name": "custom-non-pstack",
                "source_ref": "https://github.com/someone/else",
            },
            "poteto-mode": {
                "name": "poteto-mode",
                "source_ref": "https://github.com/michael-denyer/pstack-claude",
            },
            "old-removed": {
                "name": "old-removed",
                "source_ref": "https://github.com/michael-denyer/pstack-claude",
            },
        }
        # Valid run: make-pr-easy-to-review (pstack-owned in L2) does NOT collide; old-removed scheduled for removal
        plan = ps.compute_sync_plan(
            cfg,
            up_skills={
                "tdd": "sha-tdd",
                "teach": "sha-teach",
                "make-pr-easy-to-review": "sha-mpr",
                "poteto-mode": "sha-pm-new",
            },
            prev_skills={"poteto-mode": "sha-pm-old", "old-removed": "sha-old", "make-pr-easy-to-review": "sha-mpr"},
            installed=installed,
            manifest=manifest,
        )
        self.assertEqual(plan.collisions, [])
        self.assertEqual(plan.to_add, [("teach", "pstack-teach")])
        self.assertEqual(plan.to_update, [("poteto-mode", "poteto-mode")])
        self.assertEqual(plan.to_remove, [("old-removed", "old-removed")])

        # Collision with non-pstack L2 must be blocked
        plan_col = ps.compute_sync_plan(
            cfg,
            up_skills={"custom-non-pstack": "sha-x"},
            prev_skills={},
            installed=installed,
            manifest=manifest,
        )
        self.assertEqual(len(plan_col.collisions), 1)
        self.assertIn("custom-non-pstack", plan_col.collisions[0])

    def test_update_manifest_demotes_make_pr_to_l3_and_keeps_three_l2(self) -> None:
        cfg = ps.load_config(env={}, home=self.home)
        manifest = {
            "l1": ["tdd"],
            "l2": {
                "blast-radius": "old",
                "make-pr-easy-to-review": "old L2",
                "other-l2": "keep me",
            },
            "hubs": {
                "weicoz-hub-pstack": {
                    "skills": {"poteto-mode": "mode", "obsolete": "bye"},
                }
            },
        }
        updated = ps.update_manifest_data(
            cfg,
            manifest,
            target_up={
                "blast-radius": "s1",
                "deslop": "s2",
                "statechart": "s3",
                "make-pr-easy-to-review": "s4",
                "poteto-mode": "s5",
            },
            to_remove=[("obsolete", "obsolete")],
            desc_resolver=lambda u, l: f"desc:{l}",
        )
        self.assertNotIn("make-pr-easy-to-review", updated["l2"])
        self.assertIn("other-l2", updated["l2"])
        self.assertEqual(
            updated["hubs"]["weicoz-hub-pstack"]["see_also"],
            ["blast-radius", "deslop", "statechart"],
        )
        hub_skills = updated["hubs"]["weicoz-hub-pstack"]["skills"]
        self.assertIn("make-pr-easy-to-review", hub_skills)
        self.assertNotIn("obsolete", hub_skills)
        self.assertEqual(updated["hubs"]["weicoz-hub-pstack"]["stub_preamble"], "preambles/pstack.md")

    def test_audit_pstack_refs_handles_renamed_teach_and_flags_unknown(self) -> None:
        cfg = ps.load_config(env={}, home=self.home)
        s_dir = cfg.library_skills_dir / "poteto-mode"
        s_dir.mkdir(parents=True)
        (s_dir / "SKILL.md").write_text(
            "See ../teach/SKILL.md and ../missing-skill/SKILL.md and pstack:comment-sicko and pstack:unknown-agent",
            encoding="utf-8",
        )
        findings = ps.audit_pstack_refs(cfg, ["poteto-mode", "pstack-teach"])
        self.assertEqual(len(findings), 2)
        self.assertTrue(any("missing-skill" in f for f in findings))
        self.assertTrue(any("pstack:unknown-agent" in f for f in findings))


if __name__ == "__main__":
    unittest.main()
