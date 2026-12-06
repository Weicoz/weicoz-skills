"""Unit tests for coords.py and optimize.py using realistic Lv.22 homestead data."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from coords import cabin_slot_target, scale_point  # noqa: E402
from optimize import optimize, render_markdown  # noqa: E402


def sample_roster() -> dict:
    return {
        "cabin_rows": {"1": 7, "2": 7, "3": 7, "4": 7, "5": 5},
        "qibos": [
            {"cabin": 1, "row": 1, "col": 1, "name": "战斗白球", "species": "白球", "crown": "gold", "stage": "adult", "status": "战斗小队", "stats": {"care": 99}},
            {"cabin": 1, "row": 1, "col": 2, "name": "金冠绿龙", "species": "绿龙", "crown": "gold", "stage": "adult", "status": "空闲", "stats": {"farming": 15}},
            {"cabin": 1, "row": 1, "col": 4, "name": "银冠加杜A", "species": "加杜", "crown": "silver", "stage": "adult", "status": "空闲", "stats": {"lumber": 20, "mining": 20}},
            {"cabin": 1, "row": 2, "col": 1, "name": "银冠加杜B", "species": "加杜", "crown": "silver", "stage": "adult", "status": "空闲", "stats": {"lumber": 20, "mining": 20}},
            {"cabin": 1, "row": 2, "col": 2, "name": "银冠加杜C", "species": "加杜", "crown": "silver", "stage": "adult", "status": "已派驻", "stats": {"lumber": 20, "mining": 20}, "pos_traits": ["lumber"]},
            {"cabin": 1, "row": 2, "col": 4, "name": "银冠大黄鸡", "species": "大黄鸡", "crown": "silver", "stage": "adult", "status": "已派驻", "stats": {"element": 35, "watering": 31, "handcraft": 27}},
            {"cabin": 1, "row": 4, "col": 1, "name": "铜冠狼", "species": "狼", "crown": "bronze", "stage": "adult", "status": "空闲", "stats": {"lumber": 27}},
            {"cabin": 1, "row": 5, "col": 4, "name": "铜冠穿山甲", "species": "穿山甲", "crown": "bronze", "stage": "adult", "status": "已派驻", "stats": {"mining": 49}, "pos_traits": ["mining"]},
            {"cabin": 2, "row": 1, "col": 2, "name": "穿甲蜥44", "species": "穿甲蜥", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"mining": 44}, "pos_traits": ["mining"]},
            {"cabin": 2, "row": 6, "col": 1, "name": "手工31", "species": "水灵", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"watering": 34, "handcraft": 31, "element": 30}, "pos_traits": ["handcraft"]},
            {"cabin": 2, "row": 7, "col": 3, "name": "旧耕作31", "species": "草木灵", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"farming": 31}, "pos_traits": ["farming"]},
            {"cabin": 3, "row": 1, "col": 2, "name": "旧燃火36", "species": "火灵", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"element": 40, "fire": 36}, "pos_traits": ["fire"]},
            {"cabin": 3, "row": 4, "col": 4, "name": "无冠狼", "species": "狼", "crown": "none", "stage": "adult", "status": "放牧中", "stats": {"handcraft": 24}},
            {"cabin": 3, "row": 5, "col": 1, "name": "伐木狼31", "species": "狼犬", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"lumber": 31}, "pos_traits": ["lumber"]},
            {"cabin": 4, "row": 4, "col": 2, "name": "火灵43", "species": "火灵", "crown": "none", "stage": "adult", "status": "空闲", "stats": {"fire": 43, "element": 35}, "pos_traits": ["element"]},
            {"cabin": 4, "row": 6, "col": 2, "name": "树枝鹿A", "species": "树枝鹿", "crown": "none", "stage": "adult", "status": "放牧中", "stats": {"lumber": 22}},
            {"cabin": 4, "row": 7, "col": 4, "name": "树枝鹿29", "species": "树枝鹿", "crown": "none", "stage": "adult", "status": "放牧中", "stats": {"lumber": 29}, "pos_traits": ["lumber"]},
            {"cabin": 4, "row": 5, "col": 4, "name": "幼年加多利A", "species": "加杜", "crown": "none", "stage": "baby", "status": "放牧中", "stats": {"mining": 15}},
            {"cabin": 4, "row": 6, "col": 1, "name": "幼年加多利B", "species": "加杜", "crown": "none", "stage": "baby", "status": "放牧中", "stats": {"mining": 15}},
            {"cabin": 5, "row": 1, "col": 4, "name": "照料鸟40A", "species": "圆鸟", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"care": 40}, "pos_traits": ["care"]},
            {"cabin": 5, "row": 2, "col": 1, "name": "铜冠穿甲蜥49", "species": "穿甲蜥", "crown": "bronze", "stage": "adult", "status": "已派驻", "stats": {"mining": 49}, "pos_traits": ["mining"]},
            {"cabin": 5, "row": 2, "col": 4, "name": "铜冠翼鸟37", "species": "翼鸟", "crown": "bronze", "stage": "adult", "status": "空闲", "stats": {"care": 37}, "pos_traits": ["care"]},
            {"cabin": 5, "row": 3, "col": 2, "name": "照料鸟40B", "species": "圆鸟", "crown": "none", "stage": "adult", "status": "空闲", "stats": {"care": 40}, "pos_traits": ["care"]},
            {"cabin": 5, "row": 3, "col": 3, "name": "白蒜头36", "species": "蒜头", "crown": "none", "stage": "adult", "status": "空闲", "stats": {"farming": 36}, "pos_traits": ["farming"]},
            {"cabin": 5, "row": 4, "col": 2, "name": "草木灵37", "species": "草木灵", "crown": "none", "stage": "adult", "status": "空闲", "stats": {"farming": 37}, "pos_traits": ["farming"]},
            {"cabin": 5, "row": 4, "col": 4, "name": "黑球49", "species": "黑球", "crown": "bronze", "stage": "adult", "status": "已派驻", "stats": {"watering": 49, "element": 41}, "pos_traits": ["element"]},
            {"cabin": 5, "row": 5, "col": 1, "name": "黑球50", "species": "黑球", "crown": "none", "stage": "adult", "status": "已派驻", "stats": {"element": 50, "watering": 46}, "pos_traits": ["watering"]},
        ],
    }


class TestHomesteadScripts(unittest.TestCase):
    def test_coords_scaling_and_slots(self) -> None:
        self.assertEqual(scale_point((960, 540), 1920, 1080), (960, 540))
        self.assertEqual(scale_point((960, 540), 1280, 720), (640, 360))
        self.assertEqual(cabin_slot_target(2, 4, action="add"), ("top", (534, 367)))
        self.assertEqual(cabin_slot_target(2, 4, action="remove"), ("top", (484, 302)))
        self.assertEqual(cabin_slot_target(7, 4, action="remove", cabin_total_rows=7), ("bot", (484, 795)))
        self.assertEqual(cabin_slot_target(6, 1, action="add", cabin_total_rows=6), ("bot", (108, 860)))

    def test_optimize_selects_exact_13_elites_and_upgrades_ranch(self) -> None:
        cfg = json.loads((SCRIPTS_DIR / "config.default.json").read_text(encoding="utf-8"))
        cfg["ranch_slots"] = 6
        plan = optimize(sample_roster(), cfg)

        self.assertEqual(plan["meta"]["labor_after"], 13)
        self.assertEqual(plan["meta"]["ranch_after"], 6)
        self.assertEqual(plan["meta"]["unfilled_slots"], [])

        all_assigned = {q["name"] for q in plan["final_labor"]} | {q["name"] for q in plan["final_ranch"]}
        self.assertNotIn("战斗白球", all_assigned)

        by_role: dict[str, list[str]] = {}
        for q in plan["final_labor"]:
            by_role.setdefault(q["assigned_role"], []).append(q["name"])

        self.assertEqual(set(by_role["mining"]), {"铜冠穿山甲", "铜冠穿甲蜥49", "穿甲蜥44"})
        self.assertEqual(by_role["lumber"], ["伐木狼31"])
        self.assertEqual(by_role["element"], ["黑球50"])
        self.assertEqual(by_role["watering"], ["黑球49"])
        self.assertEqual(set(by_role["farming"]), {"草木灵37", "白蒜头36"})
        self.assertEqual(set(by_role["care"]), {"照料鸟40A", "照料鸟40B", "铜冠翼鸟37"})
        self.assertEqual(by_role["fire"], ["火灵43"])
        self.assertEqual(by_role["handcraft"], ["手工31"])

        ranch_names = {q["name"] for q in plan["final_ranch"]}
        self.assertNotIn("幼年加多利A", ranch_names)
        self.assertNotIn("幼年加多利B", ranch_names)
        self.assertIn("金冠绿龙", ranch_names)
        self.assertIn("银冠大黄鸡", ranch_names)
        self.assertIn("铜冠狼", ranch_names)
        self.assertTrue({"银冠加杜A", "银冠加杜B", "银冠加杜C"} & ranch_names)

        md = render_markdown(plan)
        self.assertIn("劳作管理", md)
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "homestead.py"), "apply", "--plan", str(plan_path), "--offline"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertIn("[DRY-RUN]", proc.stdout)
            self.assertIn('"dry_run": true', proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
