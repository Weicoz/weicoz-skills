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

            good_detail = "Lv.85 速度套装 武器 攻击力 速度 4 暴击率 5% 暴击伤害 7% 攻击力 8%"
            bad_detail = "Lv.85 生命套装 铠甲 防御力 效果抗性 8% 生命值 6% 防御力 7% 效果命中 5%"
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
