#!/usr/bin/env python3
"""bag_finder.py、e7_cli find-bag、verify_invariants 退出码与生产脚本可读性单元测试（纯标准库）。"""
from __future__ import annotations

import io
import json
import os
import random
import subprocess
import sys
import tempfile
import tokenize
import unittest
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import bag_finder as bf
import e7_cli
import verify_invariants as vi


class TestStatIconMatching(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.templates = bf.load_stat_icons()

    def test_all_8_templates_loaded_17x17(self) -> None:
        self.assertEqual(set(self.templates.keys()), set(bf.STAT_ICON_NAMES))
        for name, img in self.templates.items():
            self.assertEqual(len(img), 17, f"{name} height != 17")
            self.assertEqual(len(img[0]), 17, f"{name} width != 17")

    def test_self_match_and_separation(self) -> None:
        for name, img in self.templates.items():
            got, score, margin = bf.match_stat_icon(img, self.templates)
            self.assertEqual(got, name)
            self.assertGreaterEqual(score, 0.999)
            self.assertGreaterEqual(margin, 0.35)

    def test_sliding_window_padded_roi(self) -> None:
        tpl = self.templates["Speed"]
        padded = [[12] * 23 for _ in range(23)]
        for y in range(17):
            for x in range(17):
                padded[y + 3][x + 4] = tpl[y][x]
        got, score, margin = bf.match_stat_icon(padded, self.templates)
        self.assertEqual(got, "Speed")
        self.assertGreaterEqual(score, 0.999)
        self.assertGreaterEqual(margin, 0.15)

    def test_fail_closed_on_flat_noise_small_and_ambiguous(self) -> None:
        # 1) 全黑/纯色 ROI -> 必须 Fail-Closed
        flat = [[20] * 17 for _ in range(17)]
        got, score, _ = bf.match_stat_icon(flat, self.templates)
        self.assertEqual(got, "UNKNOWN")
        self.assertEqual(score, 0.0)

        # 2) 重度随机噪声 ROI -> 低分拒判
        rng = random.Random(20261208)
        noisy = [[rng.randint(0, 255) for _ in range(17)] for _ in range(17)]
        got_n, score_n, _ = bf.match_stat_icon(noisy, self.templates)
        self.assertEqual(got_n, "UNKNOWN")
        self.assertLess(score_n, 0.85)

        # 3) 小于模板尺寸 ROI -> 必须 Fail-Closed
        tiny = [[100] * 12 for _ in range(12)]
        got_s, score_s, _ = bf.match_stat_icon(tiny, self.templates)
        self.assertEqual(got_s, "UNKNOWN")
        self.assertEqual(score_s, 0.0)

        # 4) 两个不同图标 50/50 混合（低 margin 歧义）-> 必须 Fail-Closed
        a, b = self.templates["Defense"], self.templates["EffectResistance"]
        blended = [[(a[y][x] + b[y][x]) // 2 for x in range(17)] for y in range(17)]
        got_b, _, margin_b = bf.match_stat_icon(blended, self.templates)
        self.assertEqual(got_b, "UNKNOWN")
        self.assertLess(margin_b, 0.15)

        # 5) 严格高阈值拒判轻微扰动
        mild = [[min(255, max(0, v + (35 if (x + y) % 2 == 0 else -35))) for x, v in enumerate(row)] for y, row in enumerate(a)]
        got_m, _, _ = bf.match_stat_icon(mild, self.templates, min_score=0.98)
        self.assertEqual(got_m, "UNKNOWN")


class TestResolveStatType(unittest.TestCase):
    def test_percent_vs_flat_and_fixed_stats(self) -> None:
        self.assertEqual(bf.resolve_stat_type("Attack", "12%"), "AttackPercent")
        self.assertEqual(bf.resolve_stat_type("Attack", "12％"), "AttackPercent")
        self.assertEqual(bf.resolve_stat_type("Attack", "45"), "Attack")
        self.assertEqual(bf.resolve_stat_type("Health", "8%"), "HealthPercent")
        self.assertEqual(bf.resolve_stat_type("Health", "205"), "Health")
        self.assertEqual(bf.resolve_stat_type("Defense", "7%"), "DefensePercent")
        self.assertEqual(bf.resolve_stat_type("Defense", "33"), "Defense")
        self.assertEqual(bf.resolve_stat_type("Speed", "4"), "Speed")
        self.assertEqual(bf.resolve_stat_type("CritChance", "5%"), "CriticalHitChancePercent")
        self.assertEqual(bf.resolve_stat_type("CritDamage", "7%"), "CriticalHitDamagePercent")
        self.assertEqual(bf.resolve_stat_type("Effectiveness", "8%"), "EffectivenessPercent")
        self.assertEqual(bf.resolve_stat_type("EffectResistance", "6%"), "EffectResistancePercent")
        self.assertEqual(bf.resolve_stat_type("UNKNOWN", "10%"), "UNKNOWN")


class TestBagFilterPlanAndCli(unittest.TestCase):
    def test_build_filter_tap_plan_chinese_and_english(self) -> None:
        plan = bf.build_filter_tap_plan(
            set_name="速度套",
            main_stat="暴击伤害%",
            substat="Speed",
            view="detail",
            hide_equipped=True,
            hide_max=True,
        )
        steps = [(p["step"], p["xy"]) for p in plan]
        self.assertEqual(steps, [
            ("open_filter", (911, 108)),
            ("view:detail", (609, 218)),
            ("open_set_panel", (371, 328)),
            ("set:SpeedSet", (1067, 270)),
            ("open_main_panel", (371, 421)),
            ("main:CriticalHitDamagePercent", (1068, 535)),
            ("open_sub_panel", (373, 561)),
            ("sub:Speed", (1059, 436)),
            ("toggle_hide_equipped", (384, 624)),
            ("toggle_hide_max", (392, 670)),
            ("close_filter", (911, 108)),
        ])

    def test_invalid_filter_inputs_raise(self) -> None:
        with self.assertRaises(ValueError):
            bf.build_filter_tap_plan(view="grid99")
        with self.assertRaises(ValueError):
            bf.build_filter_tap_plan(set_name="不存在套装")
        with self.assertRaises(ValueError):
            bf.build_filter_tap_plan(main_stat="未知属性")

    def test_apply_bag_filter_dry_run_and_mocked_execute(self) -> None:
        dry = bf.apply_bag_filter(set_name="暴击套", substat="速度", view="score", dry_run=True)
        self.assertEqual(dry["mode"], "dry-run")
        self.assertEqual(dry["screenshot"], "")
        self.assertEqual(dry["plan"][1]["xy"], (479, 219))

        taps: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as td:
            shot_target = os.path.join(td, "shot.png")
            with (
                mock.patch("adb_cleaner._run_adb", return_value="mCurrentFocus=Window{com.stove.epic7.google}"),
                mock.patch("adb_cleaner._verify_resolution_1280x720", return_value=(True, "1280x720")),
                mock.patch("adb_cleaner._tap", side_effect=lambda _a, _s, xy, _w: taps.append(xy)),
                mock.patch("adb_cleaner.capture_screen", return_value=(shot_target, "nemu_ipc")),
            ):
                exe = bf.apply_bag_filter(
                    set_name="SpeedSet", main_stat="Speed", view="detail",
                    adb="adb", serial="127.0.0.1:16384", out_dir=td, dry_run=False,
                )
        self.assertEqual(exe["mode"], "execute")
        self.assertEqual(exe["capture_backend"], "nemu_ipc")
        self.assertEqual(taps, [(911, 108), (609, 218), (371, 328), (1067, 270), (371, 421), (1059, 436), (911, 108)])

    def test_cli_find_bag_dry_run(self) -> None:
        cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
        proc = subprocess.run(
            [
                sys.executable, cli_path, "find-bag",
                "--set", "速度套", "--main", "攻击%", "--sub", "速度",
                "--view", "detail", "--dry-run", "--json-out",
            ],
            capture_output=True, text=True, encoding="utf-8", check=True,
        )
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["mode"], "dry-run")
        self.assertEqual(payload["view"], "detail")
        self.assertEqual(payload["plan"][0]["xy"], [911, 108])
        self.assertEqual(payload["plan"][-1]["xy"], [911, 108])

        ns = e7_cli.build_parser().parse_args(["find-bag", "--set", "All", "--view", "basic", "--dry-run"])
        self.assertEqual(ns.cmd, "find-bag")
        self.assertEqual(ns.set_name, "All")
        self.assertEqual(ns.view, "basic")


class TestVerifyInvariantsExitCodeAndStyle(unittest.TestCase):
    def test_i8_unfixable_only_returns_0_by_default_and_1_in_strict_ui(self) -> None:
        results = [
            {"id": "I1", "status": "PROVED"},
            {
                "id": "I8",
                "status": "COUNTEREXAMPLE FOUND",
                "fixable_conflict_categories": [],
                "counterexample": [{"category": "heroic_plus0_green", "fixable": False}],
            },
            {"id": "I14", "status": "PROVED"},
        ]
        self.assertEqual(vi.compute_exit_code(results, strict_ui=False), 0)
        self.assertEqual(vi.compute_exit_code(results, strict_ui=True), 1)

    def test_i8_fixable_or_other_invariant_returns_1(self) -> None:
        i8_fixable = [{
            "id": "I8",
            "status": "COUNTEREXAMPLE FOUND",
            "fixable_conflict_categories": ["epic_known_normal_abundant"],
            "counterexample": [{"category": "epic_known_normal_abundant", "fixable": True}],
        }]
        self.assertEqual(vi.compute_exit_code(i8_fixable, strict_ui=False), 1)
        other_ce = [{"id": "I11", "status": "COUNTEREXAMPLE FOUND", "counterexample": {"x": 1}}]
        self.assertEqual(vi.compute_exit_code(other_ce, strict_ui=False), 1)

    def test_zero_semicolons_in_production_scripts(self) -> None:
        prod_files = (
            "adb_cleaner.py", "bag_finder.py", "batch_enhancer.py",
            "batch_selector.py", "capture_pktmon.py", "e7_cli.py",
            "gear_eval.py", "reforge_runner.py", "unified_driver.py",
            "vault_mover.py",
        )
        for fname in prod_files:
            with open(os.path.join(SCRIPT_DIR, fname), encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号多语句拼行: {semis}")


if __name__ == "__main__":
    unittest.main()
