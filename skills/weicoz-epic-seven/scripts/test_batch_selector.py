#!/usr/bin/env python3
"""batch_selector.py 单元测试：离线选装规划、五元组核验、误触自动反选与 CLI 绑定。"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import batch_enhancer as be
import batch_selector as bs
import e7_cli


class FakeBatchSelectorDriver:
    """确定性实机选装模拟驱动：记录每格点击次数以校验不匹配自动反选。"""

    def __init__(self, cell_details: dict[tuple[int, int], str]) -> None:
        self.cell_details = dict(cell_details)
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.selected_cells: set[tuple[int, int]] = set()
        self._last_xy: tuple[int, int] | None = None

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_select.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in self.cell_details:
            self._last_xy = xy
            if xy in self.selected_cells:
                self.selected_cells.remove(xy)
            else:
                self.selected_cells.add(xy)

    def read_detail_card_text(self) -> str:
        if self._last_xy is None:
            return ""
        return self.cell_details.get(self._last_xy, "")


class TestBatchSelector(unittest.TestCase):
    def _build_export(self, path: str) -> None:
        items = [
            # 1) Lv88 +0 5速神胚（最高优）
            {
                "id": "lv88-5spd",
                "set": "DestructionSet",
                "gear": "Boots",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Speed", "value": 9},
                "substats": [
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "HealthPercent", "value": 8, "rolls": 1},
                ],
            },
            # 2) Lv85 +0 4速赌速胚（背包）
            {
                "id": "lv85-4spd",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 4, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 3) Rare 蓝装（必须排除）
            {
                "id": "rare-skip",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Rare",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 4, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 4) 已穿戴装备（必须排除）
            {
                "id": "equipped-skip",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": 6,
                "storage": False,
                "ingameEquippedId": "hero-1",
                "main": {"type": "Attack", "value": 200},
                "substats": [
                    {"type": "Speed", "value": 12, "rolls": 3},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 5) 保管箱内高优件（location=bag 排除，location=vault/all 包含）
            {
                "id": "vault-gem",
                "set": "PenetrationSet",
                "gear": "Helmet",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": True,
                "main": {"type": "Health", "value": 540},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
        ]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heroes": [{"id": "hero-1", "name": "TestHero"}], "items": items}, f, ensure_ascii=False)

    def test_offline_selection_priority_and_registry_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            bag_plan = bs.select_batch_candidates(exp, location="bag", limit=16)
            ids = [c["id"] for c in bag_plan["cards"]]
            self.assertEqual(ids, ["lv88-5spd", "lv85-4spd"])
            for card in bag_plan["cards"]:
                be.normalize_registry_entry(card)

            all_plan = bs.select_batch_candidates(exp, location="all", limit=16)
            all_ids = [c["id"] for c in all_plan["cards"]]
            self.assertEqual(all_ids[0], "vault-gem")
            self.assertNotIn("rare-skip", all_ids)
            self.assertNotIn("equipped-skip", all_ids)

            spd_only = bs.select_batch_candidates(exp, location="bag", sets="速度套")
            self.assertEqual([c["id"] for c in spd_only["cards"]], ["lv85-4spd"])

    def test_quintuple_match_and_execute_deselect_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            plan = bs.select_batch_candidates(exp, location="bag", sets="速度套")
            target = plan["cards"][0]

            good_detail = "Lv.85 速度套装 武器 攻击力 100 速度 4 暴击率 5% 暴击伤害 7% 攻击力 8%"
            bad_detail = "Lv.85 生命套装 铠甲 防御力 180 效果抗性 8% 生命值 6% 防御力 7% 效果命中 5%"
            ok, reasons = bs.verify_quintuple_match(target, good_detail)
            self.assertTrue(ok, reasons)
            bad_ok, bad_reasons = bs.verify_quintuple_match(target, bad_detail)
            self.assertFalse(bad_ok)
            self.assertGreaterEqual(len(bad_reasons), 3)

            c0, c1 = (189, 196), (360, 196)
            drv = FakeBatchSelectorDriver({c0: bad_detail, c1: good_detail})
            out_reg = os.path.join(td, "selected_reg.json")
            audit_json = os.path.join(td, "sel_audit.json")
            sm = bs.BatchSelectorStateMachine(
                plan,
                drv,
                dry_run=False,
                enter_batch=True,
                out_registry=out_reg,
                wave_label="sel-w1",
                audit_log=audit_json,
                grid_cells=[c0, c1],
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["selected_count"], 1)
            self.assertEqual(rep["rejected_count"], 1)
            # 错装 c0 被立刻点第二次取消勾选，最终只有 c1 处于选中态
            self.assertEqual(drv.selected_cells, {c1})
            self.assertIn(bs.BATCH_SELECT_COORDS["enter_batch_btn"], [xy for xy, _ in drv.taps])
            loaded = be.load_registry(out_reg)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["slot"], 0)
            self.assertTrue(os.path.isfile(audit_json))

    def test_dry_run_zero_taps_and_cli_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            out_reg = os.path.join(td, "dry_reg.json")
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable, cli_path, "select-batch",
                    "--export", exp, "--location", "bag",
                    "--out-registry", out_reg, "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["selected_count"], 2)
            self.assertTrue(os.path.isfile(out_reg))
            self.assertEqual(len(be.load_registry(out_reg)), 2)

        ns = e7_cli.build_parser().parse_args([
            "select-batch", "--export", "x.json", "--mode", "godroll", "--limit", "8", "--dry-run",
        ])
        self.assertEqual(ns.cmd, "select-batch")
        self.assertEqual(ns.mode, "godroll")
        self.assertEqual(ns.limit, 8)

    def test_audit_regressions_p0_2_p1_3_p1_4_p2_1(self) -> None:
        # P0-2: 审查复现假阳性用例（+0 目标遇 +12/14/15%/17%/跨行攻击力+8% 错装）必须拒绝
        target_p0 = {
            "set": "SpeedSet",
            "gear": "Weapon",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 100},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        }
        wrong_ocr = "Lv.85 +12 速度套装 武器 攻击力 500 速度 14 生命值 8% 暴击率 15% 暴击伤害 17%"
        ok_bad, reasons_bad = bs.verify_quintuple_match(target_p0, wrong_ocr)
        self.assertFalse(ok_bad)
        self.assertTrue(any("强化等级冲突" in r for r in reasons_bad), reasons_bad)
        self.assertTrue(any("副词条不完全匹配" in r for r in reasons_bad), reasons_bad)

        # 多行真实 OCR 正反用例
        good_multiline = "Lv.85\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        ok_good, reasons_good = bs.verify_quintuple_match(target_p0, good_multiline)
        self.assertTrue(ok_good, reasons_good)
        lv850_ocr = "Lv.850\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        self.assertFalse(bs.verify_quintuple_match(target_p0, lv850_ocr)[0])
        max_ocr = "Lv.85 最大强化\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        self.assertFalse(bs.verify_quintuple_match(target_p0, max_ocr)[0])

        # P1-3: heroes 为空时仍须独立校验 ingameEquippedId 与 equippedByName 排除已穿戴装
        with tempfile.TemporaryDirectory() as td:
            exp_p = os.path.join(td, "no_heroes.json")
            item_eq = {
                "id": "eq-1",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": False,
                "ingameEquippedId": "hero-999",
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                ],
            }
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [item_eq]}, f)
            plan_empty = bs.select_batch_candidates(exp_p, location="bag")
            self.assertEqual(plan_empty["selected_count"], 0)

            # P2-1: 连续两格返回完全相同残留详情卡（空槽位）-> 第二格直接跳过不误选不双击
            c0, c1 = (189, 196), (360, 196)
            drv_stale = FakeBatchSelectorDriver({c0: good_multiline, c1: good_multiline})
            plan_two = {"account_stage": "mid_late", "location": "bag", "mode": "all", "cards": [
                {**target_p0, "slot": 0, "id": "a", "rank": "Epic"},
                {**target_p0, "slot": 1, "id": "b", "rank": "Epic"},
            ]}
            rep_stale = bs.BatchSelectorStateMachine(
                plan_two, drv_stale, dry_run=False, grid_cells=[c0, c1],
            ).run()
            self.assertEqual(rep_stale["selected_count"], 1)
            self.assertEqual(rep_stale["rejected_count"], 1)
            self.assertEqual(drv_stale.selected_cells, {c0, c1})
            c1_taps = [lbl for xy, lbl in drv_stale.taps if xy == c1]
            self.assertEqual(len(c1_taps), 1)

            # P1-4: CLI 前置熔断保底落盘 aborted 审计报告
            ab_log = os.path.join(td, "sel_pre_abort.json")
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "select-batch", "--export", exp_p, "--limit", "99", "--audit-log", ab_log, "--dry-run"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(os.path.isfile(ab_log))
            with open(ab_log, encoding="utf-8") as f:
                ab_data = json.load(f)
            self.assertEqual(ab_data["status"], "aborted")
            self.assertEqual(ab_data["error"]["code"], "CONFIG_ERROR")

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("batch_selector.py", "test_batch_selector.py"):
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    self.assertNotEqual(node.body[0].lineno, node.lineno, f"{fname}:{node.lineno} 单行 def")
            for lineno, line in enumerate(src.splitlines(), 1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符")
            if not fname.startswith("test_"):
                self.assertIsNone(re.search(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/", src))


if __name__ == "__main__":
    unittest.main()
