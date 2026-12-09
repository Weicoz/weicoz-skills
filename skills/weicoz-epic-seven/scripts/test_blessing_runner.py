#!/usr/bin/env python3
"""《第七史诗》星座的祝福 6 座 30 槽实机塞槽器离线单元测试（零真机/零 ADB）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import blessing_runner as br


def _build_valid_30_slot_plan() -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """构造完全合规的 6 座 × 5 槽 = 30 槽祝福方案与对应 herodata。"""
    specs = [
        ("Aries", "aries", False),
        ("Taurus", "taurus", False),
        ("Gemini", "gemini", False),
        ("Leo", "leo", False),
        ("Scorpio", "scorpio", False),
        ("Universal", "any", True),
    ]
    attrs = ["fire", "ice", "wind", "light", "dark"]
    roles = ["warrior", "knight", "assassin", "ranger", "mage"]
    herodata: dict[str, dict[str, str]] = {}
    constellations: list[dict[str, Any]] = []
    seq = 1
    for c_idx, (cname, czodiac, is_univ) in enumerate(specs):
        slots: list[dict[str, Any]] = []
        for s_idx in range(5):
            attr = "any" if is_univ else attrs[(c_idx + s_idx) % 5]
            role = roles[s_idx]
            h_attr = attrs[(c_idx + s_idx) % 5]
            h_zodiac = "aries" if is_univ else czodiac
            hname = f"Hero_{seq:02d}"
            hzh = f"测试英雄{seq:02d}"
            herodata[hname] = {
                "name": hname,
                "name_zh": hzh,
                "attribute": h_attr,
                "role": role,
                "zodiac": h_zodiac,
            }
            mult = 2.0 if s_idx >= 3 else 1.0
            slots.append(
                {
                    "slot_no": s_idx + 1,
                    "hero": hname,
                    "hero_zh": hzh,
                    "required_zodiac": "any" if is_univ else czodiac,
                    "required_attribute": attr,
                    "required_role": role,
                    "multiplier": mult,
                    "expected_es": 300.0,
                }
            )
            seq += 1
        constellations.append(
            {
                "name": cname,
                "zodiac": czodiac,
                "is_universal": is_univ,
                "slots": slots,
            }
        )
    plan = {
        "check_12_passed": True,
        "check_15_passed": True,
        "constellations": constellations,
    }
    return plan, herodata


class _FakeBlessingDriver:
    """离线模拟星座的祝福实机驱动，记录双筛选点击、弹窗取消与总分回读。"""

    def __init__(
        self,
        *,
        score_by_tab: dict[tuple[int, int], str] | None = None,
        hero_row_texts: list[str] | None = None,
        popup_text: str = "",
        header_text: str = "星座的祝福",
        card_text: str = "",
    ) -> None:
        self.score_by_tab = dict(score_by_tab or {})
        self.hero_row_texts = list(hero_row_texts or [])
        self.popup_text = popup_text
        self.header_text = header_text
        self.card_text = card_text
        self.current_tab: tuple[int, int] | None = None
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.cancelled_count: int = 0
        self.closed: bool = False

    def snap(self) -> Any:
        return [[(0, 0, 0)]]

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        pt = (int(xy[0]), int(xy[1]))
        self.taps.append(pt)
        if pt in br.BLESSING_RUNNER_COORDS["constellation_tabs"]:
            self.current_tab = pt
        if pt == br.BLESSING_RUNNER_COORDS["popup_cancel_tap"]:
            self.cancelled_count += 1

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        self.swipes.append(((int(start_xy[0]), int(start_xy[1])), (int(end_xy[0]), int(end_xy[1]))))

    def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
        rows = br.BLESSING_RUNNER_COORDS["hero_list_rows"]
        if box in rows:
            idx = rows.index(box)
            return self.hero_row_texts[idx] if idx < len(self.hero_row_texts) else ""
        return ""

    def ocr_full(self, box: tuple[int, int, int, int] | None = None, scale: int = 1, img: Any = None) -> str:
        if box == br.BLESSING_RUNNER_COORDS["header_roi"]:
            return self.header_text
        if box == br.BLESSING_RUNNER_COORDS["popup_panel_roi"]:
            return self.popup_text
        if box == br.BLESSING_RUNNER_COORDS["score_and_tier_roi"]:
            if self.current_tab in self.score_by_tab:
                return self.score_by_tab[self.current_tab]
            return "祝福等级 2 总分 1,850"
        if box in br.BLESSING_RUNNER_COORDS["slot_cards"]:
            return self.card_text
        return ""

    def close(self) -> None:
        self.closed = True


class TestBlessingPrecheckGates(unittest.TestCase):
    """前置强门禁自检测试：30 槽上限/重复英雄/错属性/错职业/错星座/预审报告拦截。"""

    def test_valid_30_slot_plan_passes_validation(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        res = br.validate_blessing_plan(plan, herodata=hd, require_herodata=True)
        self.assertTrue(res["valid"])
        self.assertEqual(res["constellation_count"], 6)
        self.assertEqual(res["total_slots"], 30)

    def test_reject_over_30_slots_zero_taps(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        # 在第 6 座强塞第 6 个槽位使总槽位达 31
        plan["constellations"][5]["slots"].append(
            {
                "slot_no": 6,
                "hero": "Hero_31",
                "required_zodiac": "any",
                "required_attribute": "any",
                "required_role": "mage",
                "multiplier": 1.0,
            }
        )
        driver = _FakeBlessingDriver()
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("SLOT_COUNT_EXCEEDED", codes)
        self.assertEqual(len(driver.taps), 0)

    def test_reject_skip_universal_over_25_slots(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        plan["skip_universal"] = True
        plan["constellations"] = plan["constellations"][:5]
        # 5 座强塞第 6 槽 -> 26 槽超 25 上限
        plan["constellations"][0]["slots"].append(
            {
                "slot_no": 6,
                "hero": "ExtraHero",
                "required_zodiac": "aries",
                "required_attribute": "fire",
                "required_role": "warrior",
                "multiplier": 1.0,
            }
        )
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.validate_blessing_plan(plan, herodata=hd)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("SLOT_COUNT_EXCEEDED", codes)

    def test_reject_duplicate_hero_across_slots_zero_taps(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        # 把 Hero_01 重复塞进 Universal 第 1 槽
        plan["constellations"][5]["slots"][0]["hero"] = "Hero_01"
        driver = _FakeBlessingDriver()
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("DUPLICATE_HERO", codes)
        self.assertEqual(len(driver.taps), 0)

    def test_reject_wrong_attribute_zero_taps(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        # Hero_01 原为 fire，改成 ice 违反 fire 槽位要求
        hd["Hero_01"]["attribute"] = "ice"
        driver = _FakeBlessingDriver()
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("ATTRIBUTE_MISMATCH", codes)
        self.assertEqual(len(driver.taps), 0)

    def test_reject_wrong_role_zero_taps(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        # Hero_01 原为 warrior，改成 mage 违反 warrior 槽位要求
        hd["Hero_01"]["role"] = "mage"
        driver = _FakeBlessingDriver()
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("ROLE_MISMATCH", codes)
        self.assertEqual(len(driver.taps), 0)

    def test_reject_wrong_zodiac_zero_taps(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        # Hero_01 在 Aries 座，改成 leo 违反白羊座硬限制
        hd["Hero_01"]["zodiac"] = "leo"
        driver = _FakeBlessingDriver()
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("ZODIAC_MISMATCH", codes)
        self.assertEqual(len(driver.taps), 0)

    def test_reject_failed_check12_or_check15_audit_report(self) -> None:
        plan, hd = _build_valid_30_slot_plan()
        bad_audit = {
            "ok": False,
            "verdict": "NEEDS_FIX",
            "p0": [{"code": "USABLE_HERO_BROKEN_SET", "message": "实用角色无 4 件套"}],
            "p1": [],
        }
        with self.assertRaises(br.BlessingValidationError) as ctx:
            br.validate_blessing_plan(plan, herodata=hd, audit_report=bad_audit)
        codes = {v["code"] for v in ctx.exception.violations}
        self.assertIn("PRECHECK_AUDIT_FAILED", codes)
        self.assertIn("PRECHECK_AUDIT_FINDING", codes)


class TestBlessingExecutionAndSafety(unittest.TestCase):
    """Dry-run 计划、重置/天空石硬熔断、逐槽写入与 >=1600 分回读测试。"""

    def _small_plan(self) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
        herodata = {
            "Zio": {"name": "Zio", "name_zh": "智武", "attribute": "dark", "role": "mage", "zodiac": "aries"},
            "Belian": {"name": "Belian", "name_zh": "伯里安", "attribute": "light", "role": "knight", "zodiac": "aries"},
        }
        plan = {
            "check_12_passed": True,
            "check_15_passed": True,
            "constellations": [
                {
                    "name": "Aries",
                    "zodiac": "aries",
                    "is_universal": False,
                    "slots": [
                        {
                            "slot_no": 1,
                            "hero": "Zio",
                            "hero_zh": "智武",
                            "required_zodiac": "aries",
                            "required_attribute": "dark",
                            "required_role": "mage",
                            "multiplier": 2.0,
                            "expected_es": 550.0,
                        },
                        {
                            "slot_no": 2,
                            "hero": "Belian",
                            "hero_zh": "伯里安",
                            "required_zodiac": "aries",
                            "required_attribute": "light",
                            "required_role": "knight",
                            "multiplier": 1.0,
                            "expected_es": 560.0,
                        },
                    ],
                }
            ],
        }
        return plan, herodata

    def test_dry_run_zero_taps_and_expected_total_score(self) -> None:
        plan, hd = self._small_plan()
        driver = _FakeBlessingDriver()
        res = br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(len(driver.taps), 0)
        self.assertEqual(res["total_changes_planned"], 2)
        # 550*2 + 560*1 = 1660.0 >= 1600
        self.assertEqual(res["expected_overall_score"], 1660.0)
        self.assertTrue(res["constellations"][0]["expected_nightmare_tier2_met"])

    def test_reset_popup_hard_fuse_cancels_and_aborts(self) -> None:
        plan, hd = self._small_plan()
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_p = os.path.join(tmpdir, "blessing_abort.json")
            driver = _FakeBlessingDriver(popup_text="确认重置星座的祝福？")
            with self.assertRaises(br.BlessingSafetyError) as ctx:
                br.run_blessing_assignment(
                    plan_source=plan,
                    herodata=hd,
                    driver=driver,
                    dry_run=False,
                    audit_log_path=audit_p,
                )
            self.assertEqual(ctx.exception.code, "RESET_HAZARD_BLOCKED")
            self.assertGreaterEqual(driver.cancelled_count, 1)
            self.assertTrue(os.path.isfile(audit_p))
            with open(audit_p, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertTrue(saved["aborted"])
            self.assertEqual(saved["abort_code"], "RESET_HAZARD_BLOCKED")

    def test_skystone_7day_reset_popup_hard_fuse(self) -> None:
        plan, hd = self._small_plan()
        driver = _FakeBlessingDriver(popup_text="消耗 500 天空石重置，冷却 7天")
        with self.assertRaises(br.BlessingSafetyError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        self.assertEqual(ctx.exception.code, "RESET_HAZARD_BLOCKED")
        self.assertGreaterEqual(driver.cancelled_count, 1)

    def test_slot_card_reset_keyword_blocks_immediately(self) -> None:
        plan, hd = self._small_plan()
        driver = _FakeBlessingDriver(card_text="重置祝福")
        with self.assertRaises(br.BlessingSafetyError) as ctx:
            br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        self.assertEqual(ctx.exception.code, "RESET_HAZARD_BLOCKED")

    def test_execute_places_slots_with_dual_filter_and_verifies_score_ge_1600(self) -> None:
        plan, hd = self._small_plan()
        with tempfile.TemporaryDirectory() as tmpdir:
            ckpt_p = os.path.join(tmpdir, "blessing_ckpt.json")
            audit_p = os.path.join(tmpdir, "blessing_audit.json")
            tab0 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][0]
            driver = _FakeBlessingDriver(
                score_by_tab={tab0: "祝福等级 2 总分 1,720"},
                hero_row_texts=["智武 Lv60", "伯里安 Lv60"],
            )
            progress: list[str] = []
            res = br.run_blessing_assignment(
                plan_source=plan,
                herodata=hd,
                driver=driver,
                dry_run=False,
                checkpoint_path=ckpt_p,
                audit_log_path=audit_p,
                progress_callback=progress.append,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["all_nightmare_tier2_met"])
            self.assertEqual(res["actual_overall_score"], 1720)
            self.assertEqual(len(res["executed_slots"]), 2)
            self.assertTrue(all(s["status"] == "PLACED" for s in res["executed_slots"]))
            # 验证命中了属性(dark/light)与职业(mage/knight)双筛选坐标
            self.assertIn(br.BLESSING_RUNNER_COORDS["filter_attribute"]["dark"], driver.taps)
            self.assertIn(br.BLESSING_RUNNER_COORDS["filter_role"]["mage"], driver.taps)
            self.assertIn(br.BLESSING_RUNNER_COORDS["filter_attribute"]["light"], driver.taps)
            self.assertIn(br.BLESSING_RUNNER_COORDS["filter_role"]["knight"], driver.taps)
            self.assertEqual(len(progress), 1)
            self.assertTrue(os.path.isfile(ckpt_p))
            self.assertTrue(os.path.isfile(audit_p))

    def test_readback_score_below_1600_marks_tier2_not_met(self) -> None:
        plan, hd = self._small_plan()
        tab0 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][0]
        driver = _FakeBlessingDriver(
            score_by_tab={tab0: "祝福等级 1 总分 1,420"},
            hero_row_texts=["智武", "伯里安"],
        )
        res = br.run_blessing_assignment(plan_source=plan, herodata=hd, driver=driver, dry_run=False)
        self.assertFalse(res["all_nightmare_tier2_met"])
        self.assertEqual(res["readback_by_constellation"][0]["actual_score"], 1420)
        self.assertFalse(res["readback_by_constellation"][0]["nightmare_tier2_met"])

    def test_checkpoint_resume_skips_completed_slots(self) -> None:
        plan, hd = self._small_plan()
        with tempfile.TemporaryDirectory() as tmpdir:
            ckpt_p = os.path.join(tmpdir, "resume_ckpt.json")
            with open(ckpt_p, "w", encoding="utf-8") as fh:
                json.dump({"completed_slots": ["Aries#1"], "completed_constellations": []}, fh)
            tab0 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][0]
            driver = _FakeBlessingDriver(
                score_by_tab={tab0: "祝福等级 2 总分 1,680"},
                hero_row_texts=["伯里安"],
            )
            res = br.run_blessing_assignment(
                plan_source=plan,
                herodata=hd,
                driver=driver,
                dry_run=False,
                checkpoint_path=ckpt_p,
            )
            statuses = {s["hero"]: s["status"] for s in res["executed_slots"]}
            self.assertEqual(statuses["Zio"], "SKIPPED_ALREADY_DONE")
            self.assertEqual(statuses["Belian"], "PLACED")

    def test_cli_registration_dry_run_and_validation_failure_exit_code(self) -> None:
        plan, hd = self._small_plan()
        with tempfile.TemporaryDirectory() as tmpdir:
            plan_p = os.path.join(tmpdir, "plan.json")
            hd_p = os.path.join(tmpdir, "herodata.json")
            out_md = os.path.join(tmpdir, "blessing.md")
            with open(plan_p, "w", encoding="utf-8") as fh:
                json.dump(plan, fh, ensure_ascii=False)
            with open(hd_p, "w", encoding="utf-8") as fh:
                json.dump(hd, fh, ensure_ascii=False)

            parser = argparse.ArgumentParser()
            sub = parser.add_subparsers(dest="cmd", required=True)
            br.register_blessing_runner_subparser(sub)

            args_ok = parser.parse_args(
                ["blessing-assign", "--plan", plan_p, "--herodata", hd_p, "--out-md", out_md, "--json-out"]
            )
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                rc1 = br.run_blessing_runner_cli(args_ok)
            self.assertEqual(rc1, 0)
            p1 = json.loads(buf1.getvalue())
            self.assertTrue(p1["ok"])
            self.assertEqual(p1["mode"], "dry_run")
            self.assertTrue(os.path.isfile(out_md))

            # 注入违规属性（Zio 错写为 fire）
            hd["Zio"]["attribute"] = "fire"
            with open(hd_p, "w", encoding="utf-8") as fh:
                json.dump(hd, fh, ensure_ascii=False)
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = br.run_blessing_runner_cli(args_ok)
            self.assertEqual(rc2, 1)
            p2 = json.loads(buf2.getvalue())
            self.assertFalse(p2["ok"])
            self.assertEqual(p2["code"], "BLESSING_VALIDATION_FAILED")

    def test_p1_1_fribbels_herodata_all_12_zodiac_keys(self) -> None:
        expected_map = {
            "ram": "aries",
            "bull": "taurus",
            "twins": "gemini",
            "crab": "cancer",
            "lion": "leo",
            "maiden": "virgo",
            "scales": "libra",
            "scorpion": "scorpio",
            "archer": "sagittarius",
            "goat": "capricorn",
            "waterbearer": "aquarius",
            "fish": "pisces",
        }
        for fribbels_key, canon in expected_map.items():
            self.assertEqual(br.normalize_zodiac(fribbels_key), canon)

        plan = {
            "check_12_passed": True,
            "check_15_passed": True,
            "constellations": [
                {
                    "name": "白羊座",
                    "zodiac": "ram",
                    "slots": [
                        {
                            "slot_no": 1,
                            "hero": "HeroRam",
                            "required_attribute": "fire",
                            "required_role": "knight",
                            "multiplier": 2,
                            "expected_es": 420,
                        },
                        {
                            "slot_no": 2,
                            "hero": "HeroRam2",
                            "required_attribute": "ice",
                            "required_role": "mage",
                            "multiplier": 1,
                            "expected_es": 400,
                        },
                    ],
                },
                {
                    "name": "双鱼座",
                    "zodiac": "fish",
                    "slots": [
                        {
                            "slot_no": 1,
                            "hero": "HeroFish",
                            "required_attribute": "dark",
                            "required_role": "assassin",
                            "multiplier": 2,
                            "expected_es": 410,
                        }
                    ],
                },
            ],
        }
        hd = {
            "HeroRam": {"attribute": "fire", "role": "knight", "zodiac": "ram"},
            "HeroRam2": {"attribute": "ice", "role": "mage", "zodiac": "ram"},
            "HeroFish": {"attribute": "dark", "role": "assassin", "zodiac": "fish"},
        }
        validated = br.validate_blessing_plan(plan, herodata=hd, require_herodata=True)
        self.assertEqual(validated["constellations"][0]["zodiac"], "aries")
        self.assertEqual(validated["constellations"][1]["zodiac"], "pisces")

    def test_p2_3_preserve_tab_index_and_flat_slots_skip_universal(self) -> None:
        # 1) 跳过第 2 座（index=1）时，第 3 座（tab_index=2）必须点击第 3 个星座页签而非第 2 个
        plan_skip = {
            "check_12_passed": True,
            "check_15_passed": True,
            "constellations": [
                {
                    "name": "Aries",
                    "slots": [{"slot_no": 1, "hero": "Zio", "hero_zh": "智武", "required_attribute": "dark", "required_role": "mage", "multiplier": 2, "expected_es": 400}],
                },
                {
                    "name": "Taurus",
                    "skip": True,
                    "slots": [{"slot_no": 1, "hero": "SkippedHero", "multiplier": 1, "expected_es": 300}],
                },
                {
                    "name": "Gemini",
                    "slots": [{"slot_no": 1, "hero": "Belian", "hero_zh": "伯里安", "required_attribute": "light", "required_role": "knight", "multiplier": 2, "expected_es": 400}],
                },
            ],
        }
        hd = {
            "Zio": {"attribute": "dark", "role": "mage", "zodiac": "ram"},
            "Belian": {"attribute": "light", "role": "knight", "zodiac": "twins"},
        }
        tab0 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][0]
        tab1 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][1]
        tab2 = br.BLESSING_RUNNER_COORDS["constellation_tabs"][2]
        driver = _FakeBlessingDriver(
            score_by_tab={tab0: "祝福等级 2 总分 1,680", tab2: "祝福等级 2 总分 1,700"},
            hero_row_texts=["智武 Lv60", "伯里安 Lv60"],
        )
        res = br.run_blessing_assignment(plan_source=plan_skip, herodata=hd, driver=driver, dry_run=False)
        self.assertTrue(res["ok"])
        self.assertIn(tab0, driver.taps)
        self.assertNotIn(tab1, driver.taps)
        self.assertIn(tab2, driver.taps)

        # 2) 平铺 slots 结构支持 skip_universal=True 且保留后续星座原始 tab_index
        flat_plan = {
            "skip_universal": True,
            "check_12_passed": True,
            "check_15_passed": True,
            "slots": [
                {"constellation": "Aries", "slot_no": 1, "hero": "Zio", "required_attribute": "dark", "required_role": "mage", "multiplier": 2, "expected_es": 400},
                {"constellation": "通用星座", "slot_no": 1, "hero": "UnivHero", "multiplier": 1, "expected_es": 350},
                {"constellation": "Gemini", "slot_no": 1, "hero": "Belian", "required_attribute": "light", "required_role": "knight", "multiplier": 2, "expected_es": 400},
            ],
        }
        norm_flat = br.normalize_blessing_plan(flat_plan)
        self.assertEqual([c["name"] for c in norm_flat["constellations"]], ["Aries", "Gemini"])
        self.assertEqual([c["tab_index"] for c in norm_flat["constellations"]], [0, 2])

    def test_starmap_emblem_navigation_header_guard_and_lv0_readback(self) -> None:
        # 1) 6 座星盘纹章坐标与 screen_inspector 完全一致
        self.assertEqual(
            br.BLESSING_RUNNER_COORDS["constellation_tabs"],
            ((350, 220), (970, 220), (157, 410), (1168, 410), (422, 560), (884, 560)),
        )
        self.assertEqual(br.BLESSING_RUNNER_COORDS["constellation_emblems"]["aries"], (1168, 410))
        self.assertEqual(br.BLESSING_RUNNER_COORDS["back_top_left"], (39, 30))

        # 2) prefer_zodiac_emblem=True 直接命中真实星盘白羊座纹章 (1168, 410)，执行完返回星盘 (39, 30)
        plan, hd = self._small_plan()
        aries_emblem = br.BLESSING_RUNNER_COORDS["constellation_emblems"]["aries"]
        driver = _FakeBlessingDriver(
            score_by_tab={aries_emblem: "合计分数 | 1,753 | 激活Lv.2"},
            hero_row_texts=["智武 Lv60", "伯里安 Lv60"],
            header_text="白羊座",
        )
        res = br.run_blessing_assignment(
            plan_source=plan,
            herodata=hd,
            driver=driver,
            dry_run=False,
            prefer_zodiac_emblem=True,
        )
        self.assertTrue(res["ok"])
        self.assertIn(aries_emblem, driver.taps)
        self.assertIn((39, 30), driver.taps)
        self.assertEqual(res["readback_by_constellation"][0]["actual_score"], 1753)
        self.assertEqual(res["readback_by_constellation"][0]["actual_level"], 2)
        self.assertTrue(res["all_nightmare_tier2_met"])

        # 3) 左上星座名与目标不符时立刻报错熔断（防误塞错座）
        wrong_hdr_driver = _FakeBlessingDriver(
            hero_row_texts=["智武 Lv60", "伯里安 Lv60"],
            header_text="狮子座",
        )
        with self.assertRaises(br.BlessingRunnerError) as ctx:
            br.run_blessing_assignment(
                plan_source=plan,
                herodata=hd,
                driver=wrong_hdr_driver,
                dry_run=False,
                prefer_zodiac_emblem=True,
            )
        self.assertEqual(ctx.exception.code, "CONSTELLATION_HEADER_MISMATCH")

        # 4) 激活Lv.0 / 合计分数 0 实屏格式解析正确
        rb0 = br.parse_blessing_score_and_tier("合计分数 | 0 | 激活Lv.0")
        self.assertEqual(rb0["level"], 0)
        self.assertEqual(rb0["total_score"], 0)
        self.assertFalse(rb0["nightmare_tier2_met"])


if __name__ == "__main__":
    unittest.main()
