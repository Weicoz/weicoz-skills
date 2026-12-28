#!/usr/bin/env python3
"""weicoz-skill-tiers 核心行为回归测试（纯标准库，隔离临时目录）。"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "skill_tiers.py"


def load_module():
    spec = importlib.util.spec_from_file_location("skill_tiers", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SkillTiersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="skill-tiers-test-"))
        self.root = self.tmp / "tiers"
        self.root.mkdir()
        self.src = self.tmp / "sources"
        self.src.mkdir()
        self.disc1 = self.tmp / "disc1"
        self.disc2 = self.tmp / "disc2"
        self.disc1.mkdir()
        self.disc2.mkdir()
        self.mod = load_module()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_skill(self, name: str, desc: str = "demo skill") -> Path:
        d = self.src / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n",
            encoding="utf-8",
        )
        for disc in (self.disc1, self.disc2):
            (disc / name).symlink_to(d)
        return d

    def _write_manifest(self, data: dict) -> Path:
        mp = self.root / "manifest.json"
        mp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return mp

    def test_stub_preamble_relative_path_injected_in_hub_and_l3_stub(self) -> None:
        self._make_skill("alpha")
        self._make_skill("beta")
        preamble = self.root / "preambles" / "pstack.md"
        preamble.parent.mkdir(parents=True, exist_ok=True)
        preamble.write_text("# Guardrails\n", encoding="utf-8")

        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1), str(self.disc2)],
            "l1": [],
            "l2": {},
            "hubs": {
                "weicoz-hub-with-pre": {
                    "description": "with preamble",
                    "intro": "intro text",
                    "stub_preamble": "preambles/pstack.md",
                    "skills": {"alpha": "alpha note"},
                },
                "weicoz-hub-plain": {
                    "description": "plain hub",
                    "intro": "",
                    "skills": {"beta": "beta note"},
                },
            },
        })
        ctx = self.mod.Ctx(mp)
        acts, warns = self.mod.plan_actions(ctx)
        self.assertEqual(warns, [])
        self.assertGreater(len(acts), 0)

        self.mod.cmd_apply(ctx, dry=False)

        alpha_stub = (self.root / "generated" / "alpha" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"0. 执行前必须先完整读取 `{preamble}`", alpha_stub)
        self.assertIn("disable-model-invocation: true", alpha_stub)
        self.assertIn(f"若 `{self.root / 'generated'}/<skill名>/SKILL.md` 存在则先读取该桩", alpha_stub)

        hub_with_pre = (self.root / "generated" / "weicoz-hub-with-pre" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"必须先完整读取 `{preamble}`", hub_with_pre)

        beta_stub = (self.root / "generated" / "beta" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("0. 执行前必须先完整读取", beta_stub)
        self.assertIn(f"若 `{self.root / 'generated'}/<skill名>/SKILL.md` 存在则先读取该桩", beta_stub)

        hub_plain = (self.root / "generated" / "weicoz-hub-plain" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("前置约束", hub_plain)

    def test_missing_preamble_warns_without_dying(self) -> None:
        self._make_skill("alpha")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {},
            "hubs": {
                "weicoz-hub-missing": {
                    "description": "missing preamble",
                    "stub_preamble": "preambles/not-found.md",
                    "skills": {"alpha": "alpha note"},
                },
            },
        })
        ctx = self.mod.Ctx(mp)
        _, warns = self.mod.plan_actions(ctx)
        self.assertTrue(any("stub_preamble 文件不存在" in w for w in warns))

    def test_removed_skill_with_deleted_source_unlinks_and_cleans_dangling_library(self) -> None:
        src_alpha = self._make_skill("alpha")
        self._make_skill("keep")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1), str(self.disc2)],
            "l1": [],
            "l2": {},
            "hubs": {
                "weicoz-hub-demo": {
                    "description": "demo",
                    "skills": {"alpha": "a", "keep": "k"},
                },
            },
        })
        ctx1 = self.mod.Ctx(mp)
        self.mod.cmd_apply(ctx1, dry=False)
        self.assertTrue((self.root / "library" / "alpha").is_symlink())
        self.assertTrue((self.root / "generated" / "alpha").is_dir())

        # 模拟先删源目录、再从 manifest 移除（G4 场景）
        shutil.rmtree(src_alpha)
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1), str(self.disc2)],
            "l1": [],
            "l2": {},
            "hubs": {
                "weicoz-hub-demo": {
                    "description": "demo",
                    "skills": {"keep": "k"},
                },
            },
        })
        ctx2 = self.mod.Ctx(mp)
        self.mod.cmd_apply(ctx2, dry=False)

        # 发现目录不留悬空软链，library 与 generated 均已自动清理
        for disc in (self.disc1, self.disc2):
            self.assertFalse((disc / "alpha").exists())
            self.assertFalse((disc / "alpha").is_symlink())
        self.assertFalse((self.root / "library" / "alpha").is_symlink())
        self.assertFalse((self.root / "generated" / "alpha").exists())
        # 仍在使用的 keep 完好无损
        self.assertTrue((self.root / "library" / "keep").is_symlink())
        self.assertTrue((self.root / "generated" / "keep" / "SKILL.md").exists())

    def test_removed_skill_with_live_source_restores_original_link(self) -> None:
        src_alpha = self._make_skill("alpha")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {"alpha": "short desc"},
            "hubs": {},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        self.assertEqual(os.readlink(self.disc1 / "alpha"), str(self.root / "generated" / "alpha"))

        # 移出 manifest 但源目录仍存在：应恢复原始软链并清掉孤立 generated 目录
        self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {},
            "hubs": {},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        self.assertEqual(os.readlink(self.disc1 / "alpha"), str(src_alpha))
        self.assertFalse((self.root / "generated" / "alpha").exists())

    def test_unmarked_generated_dir_is_preserved(self) -> None:
        self._make_skill("keep")
        custom = self.root / "generated" / "custom-manual"
        custom.mkdir(parents=True, exist_ok=True)
        (custom / "SKILL.md").write_text("# hand written\n", encoding="utf-8")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {"keep": "k"},
            "hubs": {},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        self.assertTrue((custom / "SKILL.md").exists())

    def test_l3_manual_false_cleans_orphan_generated_stub(self) -> None:
        self._make_skill("alpha")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l3_manual": True,
            "l1": [],
            "l2": {},
            "hubs": {"weicoz-hub-demo": {"description": "d", "skills": {"alpha": "a"}}},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        self.assertTrue((self.root / "generated" / "alpha").is_dir())

        self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l3_manual": False,
            "l1": [],
            "l2": {},
            "hubs": {"weicoz-hub-demo": {"description": "d", "skills": {"alpha": "a"}}},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        self.assertFalse((self.root / "generated" / "alpha").exists())

    def test_dry_run_does_not_clean_dangling_library_or_generated(self) -> None:
        src_alpha = self._make_skill("alpha")
        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {},
            "hubs": {"weicoz-hub-demo": {"description": "d", "skills": {"alpha": "a"}}},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        shutil.rmtree(src_alpha)
        self._write_manifest({
            "discovery_dirs": [str(self.disc1)],
            "l1": [],
            "l2": {},
            "hubs": {},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=True)
        self.assertTrue((self.root / "library" / "alpha").is_symlink())
        self.assertTrue((self.root / "generated" / "alpha").is_dir())


    def test_relative_symlink_resolved_to_absolute_in_library(self) -> None:
        # 模拟发现目录 A 为真实目录、发现目录 B 为相对软链指向 A（如 Orca 内置 skill）
        real_skill = self.disc1 / "rel-skill"
        real_skill.mkdir(parents=True)
        (real_skill / "SKILL.md").write_text("---\nname: rel-skill\ndescription: demo\n---\n", encoding="utf-8")
        rel_target = os.path.relpath(real_skill, self.disc2)
        (self.disc2 / "rel-skill").symlink_to(rel_target)

        mp = self._write_manifest({
            "discovery_dirs": [str(self.disc1), str(self.disc2)],
            "l1": [],
            "l2": {"rel-skill": "short desc"},
            "hubs": {},
        })
        self.mod.cmd_apply(self.mod.Ctx(mp), dry=False)
        lp = self.root / "library" / "rel-skill"
        self.assertTrue(lp.is_symlink())
        self.assertTrue(os.path.isabs(os.readlink(lp)))
        self.assertEqual(lp.resolve(strict=True), real_skill.resolve(strict=True))
        self.assertTrue((lp / "SKILL.md").exists())


if __name__ == "__main__":
    unittest.main()
