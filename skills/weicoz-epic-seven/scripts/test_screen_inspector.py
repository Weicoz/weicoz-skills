#!/usr/bin/env python3
"""《第七史诗》纯只读零消耗实屏巡检器离线单元测试（零真机/零 ADB 点击）。"""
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
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import regear_pipeline as rp
import regear_report as rr
import screen_inspector as si


class _FakeDriver:
    """离线模拟 E7FastDriver，记录全部只读导航动作并按 ROI 返回预设 OCR。"""

    def __init__(
        self,
        *,
        line_map: dict[tuple[int, int, int, int], str] | None = None,
        full_map: dict[tuple[int, int, int, int], str] | None = None,
        raise_on_full: Exception | None = None,
    ) -> None:
        self.line_map = dict(line_map or {})
        self.full_map = dict(full_map or {})
        self.raise_on_full = raise_on_full
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.snaps: int = 0
        self.closed: bool = False

    def snap(self) -> Any:
        self.snaps += 1
        return [[(0, 0, 0)]]

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        self.taps.append((int(xy[0]), int(xy[1])))

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
    ) -> None:
        self.swipes.append(((int(start_xy[0]), int(start_xy[1])), (int(end_xy[0]), int(end_xy[1]))))

    def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
        return self.line_map.get(box, "") if box is not None else ""

    def ocr_full(self, box: tuple[int, int, int, int] | None = None, scale: int = 1, img: Any = None) -> str:
        if self.raise_on_full is not None:
            raise self.raise_on_full
        return self.full_map.get(box, "") if box is not None else ""

    def close(self) -> None:
        self.closed = True


def _build_full_6x5_constellations() -> list[dict[str, Any]]:
    """构造标准 6 座 30 槽（5 属性 Boss + 1 通用星座）模拟帧数据。"""
    specs = [
        ("Aries", "aries", "fire", False, 1820, 3),
        ("Taurus", "taurus", "ice", False, 1740, 2),
        ("Gemini", "gemini", "wind", False, 1690, 2),
        ("Leo", "leo", "light", False, 1910, 3),
        ("Scorpio", "scorpio", "dark", False, 1650, 2),
        ("Universal", "any", "any", True, 2050, 4),
    ]
    roles = ["warrior", "knight", "assassin", "ranger", "mage"]
    elements = ["fire", "ice", "wind", "light", "dark"]
    out: list[dict[str, Any]] = []
    hero_seq = 1
    for idx, (name, zodiac, boss_el, is_univ, total_sc, tier) in enumerate(specs):
        slots = []
        for s_no in range(1, 6):
            mult = 1 if s_no <= 3 else 2
            slots.append(
                {
                    "slot_no": s_no,
                    "multiplier": mult,
                    "required_zodiac": "any" if is_univ else zodiac,
                    "required_attribute": elements[(idx + s_no) % len(elements)] if not is_univ else "any",
                    "required_role": roles[s_no - 1],
                    "hero": f"Hero_{hero_seq:02d}",
                    "score": 400 + s_no * 20,
                    "raw_ocr": [f"Hero_{hero_seq:02d}", f"分数 {400 + s_no * 20}", f"{mult}x"],
                }
            )
            hero_seq += 1
        out.append(
            {
                "name": name,
                "zodiac": zodiac,
                "is_universal": is_univ,
                "boss_element": boss_el,
                "total_score": total_sc,
                "tier": tier,
                "header_ocr": [f"{name} 档位 {tier} 总分 {total_sc}"],
                "slots": slots,
            }
        )
    return out


class TestBuffsAndFreeUnequipGate(unittest.TestCase):
    """模块 1：大厅 Buff 与免费解除装备 Fail-Closed 前置门禁测试。"""

    def test_free_unequip_active_zh_with_next_line_countdown(self) -> None:
        ocr = [
            {"text": "免费解除装备活动进行中", "confidence": 0.96},
            {"text": "剩余 1天 14小时 25分", "confidence": 0.94},
            {"text": "金币获得量增加 30% 剩余 12小时", "confidence": 0.92},
        ]
        gate = si.assert_free_unequip(None, allow_paid=False, ocr_lines=ocr)
        self.assertTrue(gate["allowed"])
        self.assertEqual(gate["code"], "FREE_UNEQUIP_ACTIVE")
        self.assertTrue(gate["free_unequip_active"])
        self.assertEqual(gate["remaining_seconds"], 86400 + 14 * 3600 + 25 * 60)
        self.assertGreaterEqual(gate["confidence"], 0.95)
        self.assertEqual(len(gate["evidence_lines"]), 2)
        buff_keys = {b["key"] for b in gate["inspection"]["active_buffs"]}
        self.assertIn("free_unequip", buff_keys)
        self.assertIn("gold_boost", buff_keys)

    def test_free_unequip_active_en_colon_countdown(self) -> None:
        gate = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=[{"text": "Free Unequip Event 05:30:10", "confidence": 0.91}],
        )
        self.assertTrue(gate["allowed"])
        self.assertEqual(gate["remaining_seconds"], 5 * 3600 + 30 * 60 + 10)

        gate_dhm = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=[{"text": "Free Unequip 1d 12h 30m left", "confidence": 0.92}],
        )
        self.assertTrue(gate_dhm["allowed"])
        self.assertEqual(gate_dhm["remaining_seconds"], 86400 + 12 * 3600 + 30 * 60)

    def test_free_unequip_inactive_fail_closed(self) -> None:
        # 仅有其他 Buff，没有免费解除装备 -> 强制阻断
        gate = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=["经验值获得量增加 30%", "剩余 6小时 10分"],
        )
        self.assertFalse(gate["allowed"])
        self.assertEqual(gate["code"], "FREE_UNEQUIP_INACTIVE")
        self.assertFalse(gate["free_unequip_active"])

    def test_free_unequip_ended_or_zero_countdown_fail_closed(self) -> None:
        gate_ended = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=["免费解除装备 已结束"],
        )
        self.assertFalse(gate_ended["allowed"])
        self.assertEqual(gate_ended["code"], "FREE_UNEQUIP_INACTIVE")

        gate_zero = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=["免费解除装备 00:00:00"],
        )
        self.assertFalse(gate_zero["allowed"])
        self.assertEqual(gate_zero["code"], "FREE_UNEQUIP_INACTIVE")

    def test_free_unequip_empty_or_low_conf_or_missing_driver_fail_closed(self) -> None:
        # 无 driver 且无 ocr -> Fail-Closed
        g_none = si.assert_free_unequip(None, allow_paid=False)
        self.assertFalse(g_none["allowed"])
        self.assertEqual(g_none["code"], "DRIVER_UNAVAILABLE")

        # 空 OCR -> Fail-Closed
        g_empty = si.assert_free_unequip(None, allow_paid=False, ocr_lines=[])
        self.assertFalse(g_empty["allowed"])
        self.assertEqual(g_empty["code"], "BUFF_INSPECT_UNVERIFIED")

        # 置信度低于阈值 -> Fail-Closed
        g_low = si.assert_free_unequip(
            None,
            allow_paid=False,
            min_confidence=0.80,
            ocr_lines=[{"text": "免费解除装备 剩余 2小时", "confidence": 0.55}],
        )
        self.assertFalse(g_low["allowed"])
        self.assertEqual(g_low["code"], "LOW_CONFIDENCE")

    def test_allow_paid_explicit_override(self) -> None:
        gate = si.assert_free_unequip(
            None,
            allow_paid=True,
            ocr_lines=["金币获得量增加 30%"],
        )
        self.assertTrue(gate["allowed"])
        self.assertEqual(gate["code"], "ALLOWED_PAID_OVERRIDE")
        self.assertFalse(gate["free_unequip_active"])

    def test_live_driver_opens_and_always_closes_popup_even_on_error(self) -> None:
        drv = _FakeDriver(raise_on_full=RuntimeError("ocr_timeout"))
        gate = si.assert_free_unequip(drv, allow_paid=False)
        self.assertFalse(gate["allowed"])
        self.assertEqual(gate["code"], "BUFF_INSPECT_ERROR")
        # 顶栏读完报错前未打开或打开后必关闭；这里顶栏就报错所以 0 次打开；测试弹窗内报错必关闭：
        drv2 = _FakeDriver(full_map={si.BUFF_ROIS["lobby_top_buff_bar"]: "BUFF"})
        orig_full = drv2.ocr_full

        def _fail_on_popup(box=None, scale=1, img=None):
            if box == si.BUFF_ROIS["buff_popup_panel"]:
                raise RuntimeError("popup_ocr_boom")
            return orig_full(box, scale=scale, img=img)

        drv2.ocr_full = _fail_on_popup  # type: ignore[method-assign]
        gate2 = si.assert_free_unequip(drv2, allow_paid=False)
        self.assertFalse(gate2["allowed"])
        self.assertEqual(gate2["code"], "BUFF_INSPECT_ERROR")
        self.assertEqual(drv2.taps, [si.INSPECT_COORDS["lobby_buff_bar_tap"], si.INSPECT_COORDS["popup_close_safe"]])

    def test_p0_4_free_unequip_fail_closed_no_fake_conf_no_buff_steal_no_missing_timer(self) -> None:
        # (a1) 实机纯 str 文本缺少真实置信度 -> 严禁伪造 0.90，必须 Fail-Closed
        drv_str_only = _FakeDriver(
            full_map={
                si.BUFF_ROIS["lobby_top_buff_bar"]: "BUFF",
                si.BUFF_ROIS["buff_popup_panel"]: "免费解除装备 剩余 1天 2小时",
            }
        )
        gate_str = si.assert_free_unequip(drv_str_only, allow_paid=False)
        self.assertFalse(gate_str["allowed"])
        self.assertIsNone(gate_str["inspection"]["confidence"])
        self.assertIn("free_unequip_confidence_unverified", gate_str["inspection"]["unconfirmed_reasons"])

        # (a2) 驱动提供真实 ocr_boxes 置信度：低分拦截，高分放行
        class _BoxDriver(_FakeDriver):
            def __init__(self, boxes_by_roi: dict[tuple[int, int, int, int], list[dict[str, Any]]]) -> None:
                super().__init__()
                self.boxes_by_roi = boxes_by_roi

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = img
                return list(self.boxes_by_roi.get(crop, [])) if crop is not None else []

        drv_low = _BoxDriver(
            {
                si.BUFF_ROIS["lobby_top_buff_bar"]: [{"text": "BUFF", "score": 0.95}],
                si.BUFF_ROIS["buff_popup_panel"]: [{"text": "免费解除装备 剩余 3小时", "score": 0.52}],
            }
        )
        gate_low = si.assert_free_unequip(drv_low, allow_paid=False, min_confidence=0.70)
        self.assertFalse(gate_low["allowed"])
        self.assertEqual(gate_low["code"], "LOW_CONFIDENCE")

        drv_high = _BoxDriver(
            {
                si.BUFF_ROIS["lobby_top_buff_bar"]: [{"text": "BUFF", "score": 0.95}],
                si.BUFF_ROIS["buff_popup_panel"]: [{"text": "免费解除装备 剩余 3小时", "score": 0.93}],
            }
        )
        gate_high = si.assert_free_unequip(drv_high, allow_paid=False, min_confidence=0.70)
        self.assertTrue(gate_high["allowed"])
        self.assertEqual(gate_high["code"], "FREE_UNEQUIP_ACTIVE")
        self.assertAlmostEqual(gate_high["confidence"], 0.93, places=2)

        # (b) 下一行是其他 Buff 行（金币加成 + 倒计时）-> 严禁窃取其他 Buff 倒计时
        gate_steal = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=[
                {"text": "免费解除装备", "confidence": 0.96},
                {"text": "金币获得量增加 30% 剩余 12小时", "confidence": 0.95},
            ],
        )
        self.assertFalse(gate_steal["allowed"])
        self.assertIsNone(gate_steal["remaining_seconds"])
        self.assertIn("free_unequip_remaining_time_missing", gate_steal["inspection"]["unconfirmed_reasons"])

        # (c) 仅见「免费解除装备」且缺少倒计时 -> 严格 Fail-Closed
        gate_no_timer = si.assert_free_unequip(
            None,
            allow_paid=False,
            ocr_lines=[{"text": "免费解除装备活动进行中", "confidence": 0.98}],
        )
        self.assertFalse(gate_no_timer["allowed"])
        self.assertFalse(gate_no_timer["free_unequip_active"])
        self.assertIn("free_unequip_remaining_time_missing", gate_no_timer["inspection"]["unconfirmed_reasons"])


class TestBlessingSlotsAndCheck12Compatibility(unittest.TestCase):
    """模块 2：当季星座的祝福 6×5=30 槽解析、null 保护及 Check #12 兼容性测试。"""

    def test_full_6x5_30_slots_and_multipliers(self) -> None:
        frames = _build_full_6x5_constellations()
        res = si.inspect_blessing_slots(constellation_frames=frames)
        self.assertTrue(res["complete"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["constellation_count"], 6)
        self.assertEqual(res["scanned_constellations"], 6)
        self.assertEqual(res["total_slots"], 30)
        self.assertEqual(res["filled_slots"], 30)
        self.assertEqual(res["unverified_slots"], 0)
        self.assertIsNotNone(res["expected_total_es"])

        # 每座前 3 槽 1x，后 2 槽 2x
        for c in res["constellations"]:
            mults = [s["multiplier"] for s in c["slots"]]
            self.assertEqual(mults, [1, 1, 1, 2, 2])
            self.assertIn(c["tier"], (1, 2, 3, 4, 5))

        # 通用星座跳过模式 -> 25 槽
        res25 = si.inspect_blessing_slots(constellation_frames=frames, skip_universal=True)
        self.assertEqual(res25["expected_slots"], 25)
        self.assertEqual(res25["total_slots"], 25)
        self.assertEqual(res25["constellation_count"], 5)

    def test_unrecognized_constraints_are_null_never_guessed(self) -> None:
        frames = [
            {
                "name": "射手座",
                "header_ocr": ["射手座 2级 总分 1620"],
                "slots": [
                    # 槽 1：属性与职业图标均未清晰识别 -> 必须为 None，且「射手座」不可误判为职业「射手」
                    {"hero": "HeroA", "score": 410, "raw_ocr": ["射手座 HeroA 410"]},
                    # 槽 2：明确空槽但属性已知、职业未知
                    {"required_attribute": "火", "raw_ocr": ["空槽"]},
                    # 槽 3：OCR 完全空白 -> 全 null + unverified
                    {"raw_ocr": []},
                    # 槽 4：明确属性/职业/英雄/2x
                    {"required_attribute": "水", "required_role": "骑士", "hero": "HeroD", "score": 500},
                    # 槽 5：缺失（只给 4 槽）
                ],
            }
        ]
        res = si.inspect_blessing_slots(constellation_frames=frames)
        self.assertFalse(res["complete"])
        self.assertEqual(res["total_slots"], 30)
        c1_slots = res["constellations"][0]["slots"]

        # 槽 1：射手座不会误标为 ranger 职业，属性与职业严格为 None
        self.assertEqual(c1_slots[0]["required_zodiac"], "sagittarius")
        self.assertIsNone(c1_slots[0]["required_attribute"])
        self.assertIsNone(c1_slots[0]["required_role"])
        self.assertFalse(c1_slots[0]["verified"])
        self.assertIn("required_attribute_unrecognized", c1_slots[0]["unconfirmed_reasons"])
        self.assertIn("required_role_unrecognized", c1_slots[0]["unconfirmed_reasons"])

        # 槽 2：明确空槽 hero=None，slot_state="empty"，职业仍为 None
        self.assertEqual(c1_slots[1]["slot_state"], "empty")
        self.assertIsNone(c1_slots[1]["hero"])
        self.assertEqual(c1_slots[1]["required_attribute"], "fire")
        self.assertIsNone(c1_slots[1]["required_role"])

        # 槽 3：OCR 全空 -> hero=None, score=None, attribute=None, role=None
        self.assertEqual(c1_slots[2]["slot_state"], "unverified")
        self.assertIsNone(c1_slots[2]["hero"])
        self.assertIsNone(c1_slots[2]["score"])
        self.assertIsNone(c1_slots[2]["required_attribute"])

        # 槽 4：后 2 槽默认 2x
        self.assertEqual(c1_slots[3]["multiplier"], 2)
        self.assertTrue(c1_slots[3]["verified"])
        self.assertEqual(c1_slots[3]["weighted_score"], 1000)

        # 槽 5 缺失自动补占位且标 unverified
        self.assertEqual(c1_slots[4]["multiplier"], 2)
        self.assertIn("slot_ocr_missing", c1_slots[4]["unconfirmed_reasons"])

        # 第 2..6 座未扫描全部标 constellation_not_scanned
        self.assertIn("constellation_not_scanned", res["constellations"][1]["unconfirmed_reasons"])

    def test_exported_blessing_json_compatible_with_regear_pipeline_and_check12(self) -> None:
        frames = _build_full_6x5_constellations()
        # 故意把第 1 槽的属性置空，验证 Check #12 能准确检出 WARN
        frames[0]["slots"][0]["required_attribute"] = None
        frames[0]["slots"][0]["raw_ocr"] = ["Hero_01", "分数 420"]
        res = si.inspect_blessing_slots(constellation_frames=frames)

        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "blessing_slots.json")
            si.export_blessing_slots_json(res, out_path)
            with open(out_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)

        # 1. 喂给 regear_pipeline._collect_blessing_slot_specs
        specs, expected_slots, errors = rp._collect_blessing_slot_specs(loaded)
        self.assertEqual(errors, [])
        self.assertEqual(expected_slots, 30)
        self.assertEqual(len(specs), 30)
        self.assertEqual(specs[0]["required_attribute"], "")
        self.assertEqual(specs[3]["multiplier"], 2)

        # 2. 喂给 regear_report._extract_blessing_slots + audit_regear_plan Check #12
        extracted, rr_expected, rr_total = rr._extract_blessing_slots(loaded)
        self.assertEqual(rr_expected, 30)
        self.assertEqual(len(extracted), 30)
        self.assertEqual(rr_total, res["expected_total_es"])

        # 构造最小 plan/base 触发 Check #12
        heroes = []
        items = []
        eq_slots = ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
        for idx, slot in enumerate(loaded["slots"]):
            hid = f"h_{idx + 1}"
            hname = slot["hero"]
            eq_map = {}
            for s_i, part in enumerate(eq_slots):
                iid = f"item_{idx}_{s_i}"
                eq_map[part] = iid
                items.append(
                    {
                        "id": iid,
                        "gear": part,
                        "set": "SpeedSet" if s_i < 4 else "HealthSet",
                        "rank": "Epic",
                        "level": 85,
                        "enhance": 15,
                        "main": {"type": "Speed" if part == "Boots" else "HealthPercent", "value": 40},
                        "substats": [
                            {"type": "HealthPercent", "value": 20},
                            {"type": "DefensePercent", "value": 15},
                            {"type": "Speed", "value": 10},
                            {"type": "EffectResistancePercent", "value": 12},
                        ],
                        "equippedById": hid,
                        "equippedByName": hname,
                        "ingameEquippedId": hid,
                    }
                )
            heroes.append({"id": hid, "name": hname, "equipment": eq_map})
        data = {"heroes": heroes, "items": items}
        audit = rr.audit_regear_plan(data, data, blessing_data=loaded)
        p2_codes = [f["code"] for f in audit["p2"]]
        self.assertIn("BLESSING_SLOT_CONSTRAINT_UNDECLARED", p2_codes)
        self.assertEqual(audit["stats"]["blessing_audit"]["slot_count"], 30)
        self.assertEqual(audit["stats"]["blessing_audit"]["unverified_constraint_count"], 1)

    def test_p0_3_exported_2x_blessing_slots_zero_es_drift_in_check12(self) -> None:
        # 联调验证：screen_inspector 导出含 1x 与 2x 槽的 JSON -> 送入 regear_report Check #12 零漂移 PASS
        import gear_eval as ge

        eq_slots = ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
        sample_items = [
            {
                "id": f"sample_{s_i}",
                "gear": part,
                "set": "SpeedSet" if s_i < 4 else "HealthSet",
                "rank": "Epic",
                "level": 85,
                "enhance": 15,
                "main": {"type": "Speed" if part == "Boots" else "HealthPercent", "value": 40},
                "substats": [
                    {"type": "HealthPercent", "value": 20},
                    {"type": "DefensePercent", "value": 15},
                    {"type": "Speed", "value": 10},
                    {"type": "EffectResistancePercent", "value": 12},
                ],
            }
            for s_i, part in enumerate(eq_slots)
        ]
        exact_raw_es = int(round(sum(ge.est_ingame_es(it) for it in sample_items)))

        frames = _build_full_6x5_constellations()
        for c in frames:
            for s in c["slots"]:
                s["score"] = exact_raw_es
                s["raw_ocr"] = [s["hero"], f"分数 {exact_raw_es}", f"{s['multiplier']}x"]

        exported = si.inspect_blessing_slots(constellation_frames=frames)
        # 校验 1x/2x 槽位同时导出 raw_es 与乘倍率后的 expected_es
        slot_1x = exported["slots"][0]
        slot_2x = exported["slots"][3]
        self.assertEqual(slot_1x["multiplier"], 1)
        self.assertEqual(slot_1x["raw_es"], exact_raw_es)
        self.assertEqual(slot_1x["expected_es"], exact_raw_es)
        self.assertEqual(slot_2x["multiplier"], 2)
        self.assertEqual(slot_2x["raw_es"], exact_raw_es)
        self.assertEqual(slot_2x["expected_es"], exact_raw_es * 2)

        heroes = []
        items = []
        for idx, slot in enumerate(exported["slots"]):
            hid = f"h_{idx + 1}"
            hname = slot["hero"]
            eq_map = {}
            for s_i, tpl in enumerate(sample_items):
                iid = f"item_{idx}_{s_i}"
                eq_map[tpl["gear"]] = iid
                item = dict(tpl)
                item["id"] = iid
                item["equippedById"] = hid
                item["equippedByName"] = hname
                item["ingameEquippedId"] = hid
                items.append(item)
            heroes.append({"id": hid, "name": hname, "equipment": eq_map})

        data = {"heroes": heroes, "items": items}
        audit = rr.audit_regear_plan(data, data, blessing_data=exported)
        drift_findings = [f for f in audit["p1"] if f["code"] == "BLESSING_ES_DRIFT"]
        self.assertEqual(drift_findings, [], f"2x 祝福槽不应误报 BLESSING_ES_DRIFT: {drift_findings}")

    def test_p1_6_live_execute_blessing_extracts_hero_from_raw_ocr(self) -> None:
        slot_boxes = si.BLESSING_ROIS["slot_cards"]
        full_map = {
            si.BLESSING_ROIS["header"]: "白羊座",
            si.BLESSING_ROIS["score_and_tier"]: "档位 3 总分 2200",
            slot_boxes[0]: "火属性 | 战士 | 暗影罗季 | 分数 450 | 1x",
            slot_boxes[1]: "寒气 | 骑士 | 雅洛薇 | 分数 430 | 1x",
            slot_boxes[2]: "自然 | 射手 | 岚 | 分数 410 | 1x",
            slot_boxes[3]: "光属性 | 魔导士 | 狮心王洁若米亚 | 分数 460 | 2x",
            slot_boxes[4]: "暗属性 | 精灵师 | 戴丝蒂娜 | 分数 440 | 2x",
        }
        drv = _FakeDriver(full_map=full_map)
        res = si.inspect_blessing_slots(driver=drv, dry_run=False, skip_universal=True)
        c0_slots = res["constellations"][0]["slots"]
        self.assertEqual(c0_slots[0]["hero"], "暗影罗季")
        self.assertEqual(c0_slots[0]["expected_es"], 450)
        self.assertEqual(c0_slots[3]["hero"], "狮心王洁若米亚")
        self.assertEqual(c0_slots[3]["multiplier"], 2)
        self.assertEqual(c0_slots[3]["raw_es"], 460)
        self.assertEqual(c0_slots[3]["expected_es"], 920)
        self.assertTrue(c0_slots[3]["verified"])


def _make_distinct_icon_pattern(kind_id: int, size: int = 20) -> list[list[int]]:
    """生成 11 种互不相关的高对比合成灰度图标模板（20x20，对齐实屏标定尺寸），用于离线 ZNCC 确定性测试。"""
    grid = [[30 for _ in range(size)] for _ in range(size)]
    mid = size // 2
    for y in range(2, size - 2):
        for x in range(2, size - 2):
            v = 30
            if kind_id == 0:
                if abs(x - mid) + abs(y - mid) <= 6:
                    v = 235
            elif kind_id == 1:
                if abs(x - mid) <= 2 or abs(y - mid) <= 2:
                    v = 230
            elif kind_id == 2:
                if y >= x - 2 and y <= x + 2:
                    v = 240
            elif kind_id == 3:
                if (x + y) >= size - 3 and (x + y) <= size + 1:
                    v = 240
            elif kind_id == 4:
                if (x - mid) ** 2 + (y - mid) ** 2 <= 49 and (x - mid) ** 2 + (y - mid) ** 2 >= 14:
                    v = 235
            elif kind_id == 5:
                if y < mid and abs(x - mid) <= (y - 1):
                    v = 235
                elif y >= mid and abs(x - mid) <= 2:
                    v = 190
            elif kind_id == 6:
                if (x // 3 + y // 3) % 2 == 0:
                    v = 225
            elif kind_id == 7:
                if x in (3, 4, size - 5, size - 4) or y in (3, 4, size - 5, size - 4):
                    v = 230
            elif kind_id == 8:
                if y % 4 in (0, 1):
                    v = 220
            elif kind_id == 9:
                if x % 4 in (0, 1):
                    v = 220
            else:
                if (x < mid and y < mid) or (x >= mid and y >= mid):
                    v = 235
            grid[y][x] = v
    return grid


def _paint_icon_into_bgr_frame(
    frame: Any,
    box: tuple[int, int, int, int],
    gray_icon: list[list[int]],
    *,
    dx: int = 8,
    dy: int = 8,
) -> None:
    x1, y1, _x2, _y2 = box
    h = len(gray_icon)
    w = len(gray_icon[0])
    if hasattr(frame, "shape"):
        for iy in range(h):
            for ix in range(w):
                val = gray_icon[iy][ix]
                frame[y1 + dy + iy, x1 + dx + ix] = (val, val, val)
    else:
        for iy in range(h):
            row = frame[y1 + dy + iy]
            for ix in range(w):
                val = gray_icon[iy][ix]
                row[x1 + dx + ix] = (val, val, val)


def _make_blank_1280x720_bgr() -> Any:
    if si.fd.np is not None:
        return si.fd.np.full((720, 1280, 3), 24, dtype=si.fd.np.uint8)
    return [[(24, 24, 24) for _ in range(1280)] for _ in range(720)]


def _populate_synthetic_blessing_icons(icons_dir: str) -> tuple[dict[str, list[list[int]]], dict[str, list[list[int]]]]:
    os.makedirs(icons_dir, exist_ok=True)
    attrs: dict[str, list[list[int]]] = {}
    roles: dict[str, list[list[int]]] = {}
    for idx, key in enumerate(si.BLESSING_ATTR_ICON_KEYS):
        pat = _make_distinct_icon_pattern(idx)
        attrs[key] = pat
        si._write_crop_png(os.path.join(icons_dir, f"attr_{key}.png"), pat)
    for idx, key in enumerate(si.BLESSING_ROLE_ICON_KEYS):
        pat = _make_distinct_icon_pattern(len(si.BLESSING_ATTR_ICON_KEYS) + idx)
        roles[key] = pat
        si._write_crop_png(os.path.join(icons_dir, f"role_{key}.png"), pat)
    return attrs, roles


class TestBlessingIconMatcherAndExport(unittest.TestCase):
    """模块 2.1：星座祝福 6 座 30 槽纯图标 ZNCC 模板匹配、Fail-Closed 门禁与裁剪导出测试。"""

    def test_blessing_icon_matcher_exact_match_and_stdlib_parity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            attrs, roles = _populate_synthetic_blessing_icons(td)
            # 通过环境变量 E7_BLESSING_ICONS_DIR 动态覆盖加载全部 11 张模板
            with mock.patch.dict(os.environ, {"E7_BLESSING_ICONS_DIR": td}, clear=False):
                matcher = si.BlessingIconMatcher()
            summary = matcher.summary()
            self.assertTrue(summary["ready"])
            self.assertEqual(summary["loaded_attr_keys"], list(si.BLESSING_ATTR_ICON_KEYS))
            self.assertEqual(summary["loaded_role_keys"], list(si.BLESSING_ROLE_ICON_KEYS))
            self.assertEqual(summary["load_errors"], [])

            frame = _make_blank_1280x720_bgr()
            expected_pairs = [
                ("fire", "fire", "warrior", "warrior"),
                ("ice", "ice", "knight", "knight"),
                ("earth", "wind", "thief", "assassin"),
                ("light", "light", "ranger", "ranger"),
                ("dark", "dark", "soul_weaver", "manauser"),
            ]
            for s_idx, (ak, _ac, rk, _rc) in enumerate(expected_pairs):
                rois = matcher.get_slot_icon_rois(s_idx)
                _paint_icon_into_bgr_frame(frame, rois["attribute"], attrs[ak], dx=6, dy=6)
                _paint_icon_into_bgr_frame(frame, rois["role"], roles[rk], dx=5, dy=6)

            for s_idx, (ak, exp_attr, rk, exp_role) in enumerate(expected_pairs):
                res_fast = matcher.match_slot(frame, s_idx)
                self.assertEqual(res_fast["icon_match_status"], si.BLESSING_ICON_STATUS_MATCHED)
                self.assertEqual(res_fast["required_attribute"], exp_attr)
                self.assertEqual(res_fast["required_role"], exp_role)
                self.assertEqual(res_fast["attribute"]["icon_key"], ak)
                self.assertEqual(res_fast["role"]["icon_key"], rk)
                self.assertGreaterEqual(res_fast["attribute"]["score"], 0.95)
                self.assertGreaterEqual(res_fast["role"]["score"], 0.95)

            # 同步验证纯标准库 ZNCC 兜底与加速路径结果完全一致
            res_stdlib = matcher.match_slot(frame, 2, force_stdlib=True)
            self.assertEqual(res_stdlib["icon_match_status"], si.BLESSING_ICON_STATUS_MATCHED)
            self.assertEqual(res_stdlib["required_attribute"], "wind")
            self.assertEqual(res_stdlib["required_role"], "assassin")

    def test_blessing_icon_matcher_low_confidence_and_missing_template_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # 1) 缺模板 Fail-Closed：空目录 -> MISSING_TEMPLATE + 返回 None，绝不猜测
            empty_dir = os.path.join(td, "empty_icons")
            os.makedirs(empty_dir, exist_ok=True)
            missing_matcher = si.BlessingIconMatcher(icons_dir=empty_dir)
            self.assertFalse(missing_matcher.summary()["ready"])
            frame = _make_blank_1280x720_bgr()
            res_missing = missing_matcher.match_slot(frame, 0)
            self.assertEqual(res_missing["icon_match_status"], si.BLESSING_ICON_STATUS_MISSING_TEMPLATE)
            self.assertIsNone(res_missing["required_attribute"])
            self.assertIsNone(res_missing["required_role"])

            # 2) 低置信度 Fail-Closed：全模板已加载但输入纯背景/噪声 -> LOW_CONFIDENCE + 返回 None
            icons_dir = os.path.join(td, "full_icons")
            _populate_synthetic_blessing_icons(icons_dir)
            matcher = si.BlessingIconMatcher(icons_dir=icons_dir)
            res_blank = matcher.match_slot(frame, 0)
            self.assertEqual(res_blank["icon_match_status"], si.BLESSING_ICON_STATUS_LOW_CONFIDENCE)
            self.assertIsNone(res_blank["required_attribute"])
            self.assertIsNone(res_blank["required_role"])

            # 3) 次佳差距不足（margin < min_margin）-> LOW_CONFIDENCE + 返回 None
            dup_pat = _make_distinct_icon_pattern(0)
            ambiguous_matcher = si.BlessingIconMatcher(
                attr_templates={"fire": dup_pat, "ice": dup_pat},
                role_templates={"knight": _make_distinct_icon_pattern(5)},
                min_score=0.78,
                min_margin=0.06,
            )
            amb_res = ambiguous_matcher.match_attribute(dup_pat, is_bgr=False)
            self.assertEqual(amb_res["status"], si.BLESSING_ICON_STATUS_LOW_CONFIDENCE)
            self.assertIsNone(amb_res["value"])
            self.assertLess(amb_res["margin"], 0.06)

            # 4) 仅属性模板缺失而职业已匹配 -> 合并状态 MISSING_TEMPLATE，且属性严格 None
            partial_matcher = si.BlessingIconMatcher(
                attr_templates={},
                role_templates={"knight": _make_distinct_icon_pattern(5)},
            )
            p_res = partial_matcher.match_slot_crops(dup_pat, _make_distinct_icon_pattern(5), is_bgr=False)
            self.assertEqual(p_res["icon_match_status"], si.BLESSING_ICON_STATUS_MISSING_TEMPLATE)
            self.assertIsNone(p_res["required_attribute"])
            self.assertEqual(p_res["required_role"], "knight")

    def test_export_blessing_icon_crops_and_end_to_end_check12_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            icons_dir = os.path.join(td, "icons")
            crops_dir = os.path.join(td, "exported_crops")
            attrs, roles = _populate_synthetic_blessing_icons(icons_dir)
            matcher = si.BlessingIconMatcher(icons_dir=icons_dir)

            frame = _make_blank_1280x720_bgr()
            slot_specs = [
                ("fire", "warrior", "HeroIcon_1", 420),
                ("ice", "knight", "HeroIcon_2", 430),
                ("earth", "thief", "HeroIcon_3", 440),
                ("light", "ranger", "HeroIcon_4", 450),
                ("dark", "soul_weaver", "HeroIcon_5", 460),
            ]
            for s_idx, (ak, rk, _h, _s) in enumerate(slot_specs):
                rois = matcher.get_slot_icon_rois(s_idx)
                _paint_icon_into_bgr_frame(frame, rois["attribute"], attrs[ak], dx=6, dy=6)
                _paint_icon_into_bgr_frame(frame, rois["role"], roles[rk], dx=6, dy=6)

            # 1) export_blessing_icon_crops 纯函数切出全部 10 张 PNG 且可回读匹配（校准 32x32 ROI）
            exp = si.export_blessing_icon_crops(frame, crops_dir, prefix="c1_")
            self.assertEqual(exp["count"], 10)
            self.assertEqual(exp["frame_size"], [1280, 720])
            for item in exp["crops"]:
                self.assertTrue(os.path.isfile(item["path"]))
                self.assertEqual(item["size"], [32, 32])
                gray = si._decode_png_gray_stdlib(item["path"])
                self.assertEqual((len(gray), len(gray[0])), (32, 32))

            # 空帧输入抛 ValueError
            with self.assertRaises(ValueError):
                si.export_blessing_icon_crops([], crops_dir)

            # 2) 纯图标（OCR 不含任何属性/职业文字）驱动 6 座 30 槽采录 -> 导出 JSON 与 Check #12 100% 兼容
            constellation_names = ["Aries", "Taurus", "Gemini", "Leo", "Scorpio", "Universal"]
            frames_payload: list[dict[str, Any]] = []
            for c_idx, cname in enumerate(constellation_names):
                is_uni = cname == "Universal"
                c_slots = []
                for s_idx, (_ak, _rk, hbase, sc) in enumerate(slot_specs):
                    c_slots.append(
                        {
                            "hero": f"{hbase}_C{c_idx + 1}",
                            "score": sc,
                            "universal_any_confirmed": is_uni,
                            "raw_ocr": [f"{hbase}_C{c_idx + 1}", f"分数 {sc}"],
                        }
                    )
                frames_payload.append(
                    {
                        "name": cname,
                        "is_universal": is_uni,
                        "total_score": 2500,
                        "tier": 3,
                        "frame": frame,
                        "slots": c_slots,
                    }
                )

            out_json = os.path.join(td, "blessing_icon_slots.json")
            res = si.inspect_blessing_slots(
                constellation_frames=frames_payload,
                out_blessing_json=out_json,
                icon_matcher=matcher,
            )
            self.assertTrue(res["complete"])
            self.assertTrue(res["verified"])
            self.assertEqual(res["total_slots"], 30)
            for slot in res["slots"]:
                self.assertEqual(slot["icon_match_status"], si.BLESSING_ICON_STATUS_MATCHED)
                self.assertIsNotNone(slot["required_attribute"])
                self.assertIsNotNone(slot["required_role"])

            with open(out_json, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            specs, exp_cnt, errs = rp._collect_blessing_slot_specs(loaded)
            self.assertEqual(errs, [])
            self.assertEqual(exp_cnt, 30)
            self.assertEqual(len(specs), 30)
            self.assertEqual(specs[2]["required_attribute"], "wind")
            self.assertEqual(specs[2]["required_role"], "assassin")
            self.assertEqual(specs[4]["required_role"], "manauser")

            extracted, rr_exp, _rr_tot = rr._extract_blessing_slots(loaded)
            self.assertEqual(rr_exp, 30)
            self.assertEqual(len(extracted), 30)

            # 3) 实机 --execute 路径在缺模板时严禁脑补属性/职业（Fail-Closed）
            empty_dir = os.path.join(td, "empty_for_live")
            os.makedirs(empty_dir, exist_ok=True)
            slot_boxes = si.BLESSING_ROIS["slot_cards"]
            live_drv = _FakeDriver(
                full_map={
                    si.BLESSING_ROIS["header"]: "白羊座",
                    si.BLESSING_ROIS["score_and_tier"]: "档位 3 总分 2200",
                    slot_boxes[0]: "暗影罗季 | 分数 450 | 1x",
                    slot_boxes[1]: "雅洛薇 | 分数 430 | 1x",
                    slot_boxes[2]: "岚 | 分数 410 | 1x",
                    slot_boxes[3]: "狮心王洁若米亚 | 分数 460 | 2x",
                    slot_boxes[4]: "戴丝蒂娜 | 分数 440 | 2x",
                }
            )
            live_res = si.inspect_blessing_slots(
                driver=live_drv,
                dry_run=False,
                skip_universal=True,
                icon_matcher=si.BlessingIconMatcher(icons_dir=empty_dir),
            )
            first_slot = live_res["constellations"][0]["slots"][0]
            self.assertEqual(first_slot["icon_match_status"], si.BLESSING_ICON_STATUS_MISSING_TEMPLATE)
            self.assertIsNone(first_slot["required_attribute"])
            self.assertIsNone(first_slot["required_role"])
            self.assertFalse(first_slot["verified"])
            self.assertIn("required_attribute_unrecognized", first_slot["unconfirmed_reasons"])
            self.assertIn("required_role_unrecognized", first_slot["unconfirmed_reasons"])

    def test_bundled_real_11_blessing_icon_templates_and_single_side_unrestricted(self) -> None:
        # 1) 仓库内置 11 张实拍模板全部就绪（5 属性 + 6 职业，0 缺失、0 加载错）
        matcher = si.BlessingIconMatcher()
        summary = matcher.summary()
        self.assertTrue(summary["ready"])
        self.assertEqual(summary["loaded_attr_keys"], list(si.BLESSING_ATTR_ICON_KEYS))
        self.assertEqual(summary["loaded_role_keys"], list(si.BLESSING_ROLE_ICON_KEYS))
        self.assertEqual(summary["missing_attr_keys"], [])
        self.assertEqual(summary["missing_role_keys"], [])
        self.assertEqual(summary["load_errors"], [])

        # 2) 单侧限制槽（前3槽仅含属性或仅含职业图标）：另一侧空白自动识别为 any（UNRESTRICTED）
        frame = _make_blank_1280x720_bgr()
        s0_rois = matcher.get_slot_icon_rois(0)
        earth_tpl = si._decode_png_gray_stdlib(os.path.join(si.DEFAULT_BLESSING_ICONS_DIR, "attr_earth.png"))
        _paint_icon_into_bgr_frame(frame, s0_rois["attribute"], earth_tpl, dx=6, dy=6)
        res_single = matcher.match_slot(frame, 0)
        self.assertEqual(res_single["icon_match_status"], si.BLESSING_ICON_STATUS_MATCHED)
        self.assertEqual(res_single["required_attribute"], "wind")
        self.assertEqual(res_single["required_role"], "any")
        self.assertEqual(res_single["role"]["status"], si.BLESSING_ICON_STATUS_UNRESTRICTED)

        # 3) 若缺失部分模板（例如缺 role_knight.png），未命中侧必须 Fail-Closed 标 MISSING_TEMPLATE，绝不误判为 any
        partial_roles = {k: v for k, v in matcher.role_templates.items() if k != "knight"}
        partial_matcher = si.BlessingIconMatcher(
            attr_templates=matcher.attr_templates,
            role_templates=partial_roles,
        )
        res_partial = partial_matcher.match_slot(frame, 0)
        self.assertEqual(res_partial["icon_match_status"], si.BLESSING_ICON_STATUS_MISSING_TEMPLATE)
        self.assertEqual(res_partial["required_attribute"], "wind")
        self.assertIsNone(res_partial["required_role"])

    def test_live_calibrated_lobby_guard_resources_buffs_scroll_and_lv0_score(self) -> None:
        # 1) 校准坐标核验
        self.assertEqual(si.INSPECT_COORDS["lobby_buff_bar_tap"], (189, 101))
        self.assertEqual(si.INSPECT_COORDS["popup_close_safe"], (640, 694))
        self.assertEqual(si.INSPECT_COORDS["blessing_constellation_tabs"], (
            (350, 220), (970, 220), (157, 410), (1168, 410), (422, 560), (884, 560),
        ))
        self.assertEqual(si.RESOURCE_ROIS["energy"]["roi"], (681, 14, 793, 50))
        self.assertEqual(si.RESOURCE_ROIS["skystone"]["roi"], (825, 18, 905, 50))
        self.assertEqual(si.RESOURCE_ROIS["gold"]["roi"], (660, 18, 795, 50))

        # 2) 大厅锚点守卫：命中「秘密商店」+「史诗通行券」时严禁点击 (39,30) 头像
        lobby_drv = _FakeDriver(
            full_map={si.LOBBY_ANCHOR_ROI: "光辉里程碑 | 秘密商店 | 史诗通行券 | 活动"},
            line_map={
                si.RESOURCE_ROIS["energy"]["roi"]: "94/360",
                si.RESOURCE_ROIS["skystone"]["roi"]: "21,097",
                si.RESOURCE_ROIS["gold"]["roi"]: "999,999",  # 大厅绝不应读取此区
            },
        )
        self.assertTrue(si.is_lobby_screen(lobby_drv))
        guard = si.ReadOnlyGuard(dry_run=False)
        nav = si.safe_navigate_back_to_lobby(lobby_drv, guard, max_steps=3)
        self.assertTrue(nav["reached_lobby"])
        self.assertEqual(nav["taps_done"], 0)
        self.assertEqual(lobby_drv.taps, [])

        # 3) 大厅资产采数：仅读行动力与天空石，金币 Fail-Closed 标 UNCONFIRMED 绝不错读
        res_lobby = si.inspect_resources(driver=lobby_drv, dry_run=False, include_bag_vault=False)
        self.assertEqual(res_lobby["page_context"], "lobby")
        self.assertEqual(res_lobby["metrics"]["energy"]["value"], 94)
        self.assertEqual(res_lobby["metrics"]["energy"]["max_value"], 360)
        self.assertEqual(res_lobby["metrics"]["skystone"]["value"], 21097)
        self.assertIsNone(res_lobby["metrics"]["gold"]["value"])
        self.assertFalse(res_lobby["metrics"]["gold"]["verified"])
        self.assertEqual(res_lobby["metrics"]["gold"]["status"], "UNCONFIRMED")

        # 战斗/英雄页上下文才从 (660,18,795,50) 读取金币
        battle_drv = _FakeDriver(
            line_map={
                si.RESOURCE_ROIS["gold"]["roi"]: "619,695,945",
                si.RESOURCE_ROIS["energy"]["roi"]: "94/360",
                si.RESOURCE_ROIS["skystone"]["roi"]: "21,097",
            }
        )
        res_battle = si.inspect_resources(
            driver=battle_drv, dry_run=False, page_context="battle_or_hero", include_bag_vault=False
        )
        self.assertEqual(res_battle["metrics"]["gold"]["value"], 619695945)
        self.assertTrue(res_battle["metrics"]["gold"]["verified"])

        # 4) 增益效果弹窗滚动 1 次读取首屏以下「免费解除装备」
        class _ScrollBuffDriver(_FakeDriver):
            def __init__(self) -> None:
                super().__init__()
                self.scrolled = False

            def swipe(self, s: tuple[int, int], e: tuple[int, int], duration_ms: int = 300, wait_s: float = 0.25) -> None:
                super().swipe(s, e, duration_ms=duration_ms, wait_s=wait_s)
                self.scrolled = True

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if crop == si.BUFF_ROIS["buff_popup_panel"]:
                    if not self.scrolled:
                        return [{"text": "【回归】富豪的祝福", "confidence": 0.96}]
                    return [
                        {"text": "免费解除装备", "confidence": 0.95},
                        {"text": "剩余时间：12小时 30分", "confidence": 0.94},
                    ]
                return []

        s_drv = _ScrollBuffDriver()
        b_res = si.inspect_buffs(driver=s_drv, dry_run=False)
        self.assertTrue(b_res["free_unequip_active"])
        self.assertEqual(len(s_drv.swipes), 1)
        self.assertEqual(s_drv.taps, [(189, 101), (640, 694)])

        # 5) 实拍 OCR 文本解析：合计分数 | 804 / 0 / 1,753 与 激活Lv.0 / Lv.1 / Lv.2
        for hdr_text, exp_z, exp_score, exp_tier in [
            (["双子座", "合计分数", "804", "激活Lv.1"], "gemini", 804, 1),
            (["狮子座", "合计分数", "0", "激活Lv.0"], "leo", 0, 0),
            (["白羊座", "合计分数", "1,753", "激活Lv.2"], "aries", 1753, 2),
        ]:
            parsed_c = si.parse_blessing_constellation_frame(
                {"header_ocr": hdr_text, "slots": []},
                constellation_index=1,
                slot_index_offset=0,
            )
            self.assertEqual(parsed_c["zodiac"], exp_z)
            self.assertEqual(parsed_c["total_score"], exp_score)
            self.assertEqual(parsed_c["tier"], exp_tier)


class TestEventCenterVerification(unittest.TestCase):
    """模块 3：活动中心逐页逐档核验防误判已完成测试。"""

    def test_partial_claimed_never_marked_claimed(self) -> None:
        events = [
            {
                "title": "签到领好礼",
                "remaining_text": "剩余 1天 12小时",
                "detail_inspected": True,
                "tiers": [
                    {"name": "第1天", "raw_text": "已领取", "reward": "金币 200,000"},
                    {"name": "第2天", "raw_text": "已领取", "reward": "生命之叶 x2"},
                    {"name": "第3天", "raw_text": "领取奖励", "reward": "誓约书签 x10"},
                ],
            }
        ]
        res = si.inspect_events(raw_events=events, urgent_days=3.0)
        ev = res["events"][0]
        self.assertEqual(ev["status"], si.EVENT_STATUS_CLAIMABLE)
        self.assertFalse(ev["all_claimed"])
        self.assertFalse(res["all_events_fully_claimed"])
        self.assertEqual(ev["alert_level"], "critical")
        self.assertEqual(res["alert_count"], 1)
        self.assertTrue(any("誓约书签 x10" in r for r in ev["pending_rewards"]))

    def test_completed_text_without_claimed_proof_is_completed_unverified(self) -> None:
        events = [
            {
                "title": "网页签到活动",
                "summary_text": "全部完成",
                "detail_inspected": False,
                "tiers": [],
            },
            {
                "title": "累积消耗行动力",
                "detail_inspected": True,
                "tiers": [
                    {"name": "100行动力", "raw_text": "已领取"},
                    {"name": "300行动力", "raw_text": "300/300 已完成"},
                ],
            },
        ]
        res = si.inspect_events(raw_events=events)
        self.assertFalse(res["all_events_fully_claimed"])
        for ev in res["events"]:
            self.assertEqual(ev["status"], si.EVENT_STATUS_COMPLETED_UNVERIFIED)
            self.assertFalse(ev["all_claimed"])
            self.assertEqual(ev["alert_level"], "warn")

    def test_all_six_statuses_and_urgent_sorting(self) -> None:
        events = [
            {
                "title": "A_已全领活动",
                "remaining_text": "剩余 10天",
                "detail_inspected": True,
                "tiers": [
                    {"name": "档位1", "raw_text": "已领取"},
                    {"name": "档位2", "raw_text": "Claimed"},
                ],
            },
            {
                "title": "B_临期进行中活动",
                "remaining_text": "D-2",
                "detail_inspected": True,
                "tiers": [{"name": "挑战次数", "raw_text": "3/10 进行中", "reward": "神秘奖牌 x50"}],
            },
            {
                "title": "C_临期红点待领活动",
                "remaining_text": "剩余 18小时",
                "has_red_dot": True,
                "detail_inspected": True,
                "tiers": [{"name": "终极大奖", "raw_text": "完成", "has_red_dot": True, "reward": "5★召唤券"}],
            },
            {
                "title": "D_已过期活动",
                "detail_inspected": True,
                "tiers": [{"name": "奖励", "raw_text": "已结束"}],
            },
            {
                "title": "E_无法识别活动",
                "detail_inspected": True,
                "tiers": [{"name": "奖励", "raw_text": "###"}],
            },
        ]
        res = si.inspect_events(raw_events=events, urgent_days=3.0)
        # 临期红点可领排第一，临期进行中排第二
        self.assertEqual(res["events"][0]["title"], "C_临期红点待领活动")
        self.assertEqual(res["events"][0]["alert_level"], "critical")
        self.assertEqual(res["events"][1]["title"], "B_临期进行中活动")
        self.assertEqual(res["events"][1]["alert_level"], "urgent")

        by_title = {e["title"]: e for e in res["events"]}
        self.assertEqual(by_title["A_已全领活动"]["status"], si.EVENT_STATUS_CLAIMED)
        self.assertTrue(by_title["A_已全领活动"]["all_claimed"])
        self.assertEqual(by_title["D_已过期活动"]["status"], si.EVENT_STATUS_EXPIRED)
        self.assertEqual(by_title["E_无法识别活动"]["status"], si.EVENT_STATUS_UNKNOWN)

    def test_p2_15_all_claimed_phrase_not_marked_claimable_and_p1_6_live_event_clicks(self) -> None:
        # P2-15: "已全部领取" 绝不能误标为 claimable
        st, reason = si.classify_event_tier("已全部领取")
        self.assertEqual(st, si.EVENT_STATUS_CLAIMED, f"reason={reason}")
        st2, _ = si.classify_event_tier("奖励已全部领取完毕")
        self.assertEqual(st2, si.EVENT_STATUS_CLAIMED)

        # P1-6: 实机 inspect_events 逐项点击左侧 event_list_panel 条目并翻读右侧详情
        class _EventClickDriver(_FakeDriver):
            def __init__(self) -> None:
                super().__init__()
                self.selected: str = ""

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
                super().tap(xy, wait_s=wait_s)
                if 40 <= xy[0] <= 410 and 100 <= xy[1] <= 300:
                    self.selected = "ev1"
                elif 40 <= xy[0] <= 410 and 300 < xy[1] <= 660:
                    self.selected = "ev2"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = img
                if crop == si.EVENT_ROIS["event_list_panel"]:
                    return [
                        {"text": "春季签到活动", "score": 0.96, "cx": 210, "cy": 180},
                        {"text": "讨伐加成活动", "score": 0.95, "cx": 210, "cy": 360},
                    ]
                if crop == si.EVENT_ROIS["event_detail_header"]:
                    if self.selected == "ev1":
                        return [{"text": "春季签到活动 剩余 2天", "score": 0.96}]
                    if self.selected == "ev2":
                        return [{"text": "讨伐加成活动 剩余 5天", "score": 0.96}]
                if crop == si.EVENT_ROIS["event_detail_body"]:
                    if self.selected == "ev1":
                        return [{"text": "第1天 领取奖励", "score": 0.94}]
                    if self.selected == "ev2":
                        return [{"text": "已全部领取", "score": 0.95}]
                return []

        drv = _EventClickDriver()
        res = si.inspect_events(driver=drv, dry_run=False, max_pages=1)
        self.assertIn((210, 180), drv.taps)
        self.assertIn((210, 360), drv.taps)
        titles = {e["title"] for e in res["events"]}
        self.assertIn("春季签到活动 剩余 2天", titles)
        self.assertIn("讨伐加成活动 剩余 5天", titles)
        by_t = {e["title"]: e for e in res["events"]}
        self.assertEqual(by_t["春季签到活动 剩余 2天"]["status"], si.EVENT_STATUS_CLAIMABLE)
        self.assertEqual(by_t["讨伐加成活动 剩余 5天"]["status"], si.EVENT_STATUS_CLAIMED)


class TestResourcesAndCapacityFailClosed(unittest.TestCase):
    """模块 4：大厅核心资产与背包容量采数（失败返回 null 而非 0）测试。"""

    def test_valid_values_and_true_zero_vs_parse_failure_null(self) -> None:
        raw_map = {
            "gold": {"text": "619,695,945", "confidence": 0.98},
            "skystone": {"text": "12,450", "confidence": 0.97},
            "leif": {"text": "0", "confidence": 0.95},  # 真实 0
            "energy": {"text": "142/154", "confidence": 0.96},
            "covenant_bookmarks": {"text": "???", "confidence": 0.20},  # 乱码 -> None
            "mystic_medals": {"text": "", "confidence": 0.0},  # 空读 -> None
            "equipment_bag": {"text": "485/500", "confidence": 0.97},
            "equipment_vault": {"text": "450", "confidence": 0.80},  # 缺少斜杠 -> None
        }
        res = si.inspect_resources(raw_ocr_map=raw_map)
        m = res["metrics"]

        self.assertEqual(m["gold"]["value"], 619695945)
        self.assertTrue(m["gold"]["verified"])
        self.assertEqual(m["skystone"]["value"], 12450)
        # 真实 0 必须保留为 0 且 verified=True
        self.assertEqual(m["leif"]["value"], 0)
        self.assertTrue(m["leif"]["verified"])
        # 行动力 curr/max
        self.assertEqual(m["energy"]["value"], 142)
        self.assertEqual(m["energy"]["max_value"], 154)
        # 解析失败严格 None 而非 0
        self.assertIsNone(m["covenant_bookmarks"]["value"])
        self.assertFalse(m["covenant_bookmarks"]["verified"])
        self.assertIsNone(m["mystic_medals"]["value"])
        self.assertFalse(m["mystic_medals"]["verified"])
        # 背包容量
        self.assertEqual(m["equipment_bag"]["used"], 485)
        self.assertEqual(m["equipment_bag"]["max"], 500)
        self.assertEqual(m["equipment_bag"]["free"], 15)
        # 保管箱缺斜杠严格 None 而非 0
        self.assertIsNone(m["equipment_vault"]["value"])
        self.assertIsNone(m["equipment_vault"]["used"])
        self.assertFalse(m["equipment_vault"]["verified"])
        self.assertFalse(res["all_verified"])

        md = si.format_resources_markdown(res)
        self.assertIn("619,695,945", md)
        self.assertIn("485/500", md)
        self.assertIn("待确认（OCR未验证）", md)

    def test_implausible_capacity_rejected_as_null(self) -> None:
        bad_zero = si.parse_capacity_pair("10/0")
        self.assertIsNone(bad_zero["value"])
        self.assertFalse(bad_zero["verified"])

        bad_ratio = si.parse_capacity_pair("9999/300")
        self.assertIsNone(bad_ratio["value"])
        self.assertFalse(bad_ratio["verified"])

    def test_p2_15_live_bag_and_vault_use_fallback_roi(self) -> None:
        # 主 ROI 为空时，equipment_bag 与 equipment_vault 必须回退读取 fallback_roi
        class _TabCapDriver(_FakeDriver):
            def __init__(self) -> None:
                super().__init__(
                    line_map={
                        si.RESOURCE_ROIS["gold"]["roi"]: "10,000,000",
                        si.RESOURCE_ROIS["skystone"]["roi"]: "5,000",
                        si.RESOURCE_ROIS["leif"]["roi"]: "80",
                        si.RESOURCE_ROIS["energy"]["roi"]: "120/154",
                        si.RESOURCE_ROIS["covenant_bookmarks"]["roi"]: "300",
                        si.RESOURCE_ROIS["mystic_medals"]["roi"]: "1,200",
                    }
                )
                self.in_vault = False

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
                super().tap(xy, wait_s=wait_s)
                if xy == si.INSPECT_COORDS["bag_vault_tab_tap"]:
                    self.in_vault = True

            def ocr_line(self, box: tuple[int, int, int, int] | None = None, img: Any = None) -> str:
                if box == si.RESOURCE_ROIS["equipment_bag"]["roi"]:
                    return ""
                if box == si.RESOURCE_ROIS["equipment_bag"]["fallback_roi"]:
                    return "520/700" if self.in_vault else "410/500"
                return super().ocr_line(box, img=img)

        drv = _TabCapDriver()
        res = si.inspect_resources(driver=drv, dry_run=False)
        self.assertTrue(res["all_verified"])
        self.assertEqual(res["metrics"]["equipment_bag"]["used"], 410)
        self.assertEqual(res["metrics"]["equipment_bag"]["max"], 500)
        self.assertEqual(res["metrics"]["equipment_vault"]["used"], 520)
        self.assertEqual(res["metrics"]["equipment_vault"]["max"], 700)


class TestReadOnlyGuardAndOfflineMockCli(unittest.TestCase):
    """模块 5：只读护栏禁词熔断、--dry-run 零点击与 --mock-frames-dir 离线全流程 CLI 测试。"""

    def test_disallowed_action_raises_readonly_violation(self) -> None:
        guard = si.ReadOnlyGuard(dry_run=False)
        drv = _FakeDriver()
        with self.assertRaises(si.ReadOnlyViolationError) as ctx:
            guard.safe_tap(drv, "claim_reward", (640, 500))
        self.assertEqual(ctx.exception.code, "DISALLOWED_ACTION")
        self.assertEqual(drv.taps, [])

    def test_forbidden_write_keyword_blocks_tap(self) -> None:
        guard = si.ReadOnlyGuard(dry_run=False)
        drv = _FakeDriver(line_map={(500, 480, 780, 540): "确认购买 行动力"})
        # 1. 显式 label_text 命中写操作禁词
        with self.assertRaises(si.ReadOnlyViolationError) as ctx1:
            guard.safe_tap(drv, "open_events", (640, 510), label_text="全部领取")
        self.assertEqual(ctx1.exception.code, "FORBIDDEN_WRITE_KEYWORD")
        # 2. check_box OCR 命中写操作禁词
        with self.assertRaises(si.ReadOnlyViolationError) as ctx2:
            guard.safe_tap(drv, "open_events", (640, 510), check_box=(500, 480, 780, 540))
        self.assertEqual(ctx2.exception.code, "FORBIDDEN_WRITE_KEYWORD")
        # 3. 英文禁词同样拦截
        with self.assertRaises(si.ReadOnlyViolationError):
            guard.safe_tap(drv, "open_events", (640, 510), label_text="Claim All Rewards")
        self.assertEqual(drv.taps, [])

    def test_hazard_popup_triggers_circuit_breaker(self) -> None:
        guard = si.ReadOnlyGuard(dry_run=False)
        with self.assertRaises(si.ReadOnlyViolationError) as ctx:
            guard.assert_popup_safe(["行动力不足", "是否使用生命之叶恢复行动力？"], context="events")
        self.assertEqual(ctx.exception.code, "HAZARD_POPUP_DETECTED")

    def test_dry_run_never_touches_driver(self) -> None:
        drv = _FakeDriver()
        rep = si.run_inspection(
            driver=drv,
            do_buffs=True,
            do_blessing=True,
            do_events=True,
            do_resources=True,
            dry_run=True,
        )
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["mode"], "dry_run")
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.swipes, [])
        self.assertEqual(rep["guard"]["executed_count"], 0)
        self.assertGreater(rep["guard"]["planned_count"], 0)

    def test_cli_register_subparser_and_mock_frames_dir_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mock_dir = os.path.join(tmp, "mock_frames")
            os.makedirs(mock_dir, exist_ok=True)
            with open(os.path.join(mock_dir, "buffs.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "popup_lines": [
                            {"text": "免费解除装备", "confidence": 0.95},
                            {"text": "剩余 2天 04小时", "confidence": 0.93},
                        ]
                    },
                    fh,
                    ensure_ascii=False,
                )
            with open(os.path.join(mock_dir, "blessing_slots.json"), "w", encoding="utf-8") as fh:
                json.dump({"constellations": _build_full_6x5_constellations()}, fh, ensure_ascii=False)
            with open(os.path.join(mock_dir, "events.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "events": [
                            {
                                "title": "限时签到活动",
                                "remaining_text": "剩余 1天",
                                "detail_inspected": True,
                                "tiers": [
                                    {"name": "Day 1", "raw_text": "已领取"},
                                    {"name": "Day 2", "raw_text": "领取奖励", "reward": "神秘奖牌 x50"},
                                ],
                            }
                        ]
                    },
                    fh,
                    ensure_ascii=False,
                )
            with open(os.path.join(mock_dir, "resources.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "roi_ocr": {
                            "gold": "100,000,000",
                            "skystone": "8,888",
                            "leif": "120",
                            "energy": "154/154",
                            "covenant_bookmarks": "605",
                            "mystic_medals": "bad_ocr",
                            "equipment_bag": "420/500",
                            "equipment_vault": "310/700",
                        }
                    },
                    fh,
                    ensure_ascii=False,
                )

            out_json = os.path.join(tmp, "out", "inspect_report.json")
            out_blessing = os.path.join(tmp, "out", "blessing_slots.json")
            out_md = os.path.join(tmp, "out", "inspect_report.md")

            # 1. 验证标准 register_subparser + run_cli 集成方式
            parser = argparse.ArgumentParser()
            sub = parser.add_subparsers(dest="cmd", required=True)
            si.register_subparser(sub)
            args = parser.parse_args(
                [
                    "inspect",
                    "--all",
                    "--mock-frames-dir",
                    mock_dir,
                    "--out-json",
                    out_json,
                    "--out-blessing-json",
                    out_blessing,
                    "--out-md",
                    out_md,
                    "--json-out",
                ]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = si.run_cli(args)
            self.assertEqual(rc, 0)
            stdout_payload = json.loads(buf.getvalue())
            self.assertEqual(stdout_payload["mode"], "mock_offline")
            self.assertTrue(stdout_payload["buffs"]["free_unequip_active"])
            self.assertEqual(stdout_payload["blessing_slots"]["total_slots"], 30)
            self.assertEqual(stdout_payload["events"]["events"][0]["status"], si.EVENT_STATUS_CLAIMABLE)
            self.assertIsNone(stdout_payload["resources"]["metrics"]["mystic_medals"]["value"])
            self.assertEqual(stdout_payload["guard"]["executed_count"], 0)

            self.assertTrue(os.path.isfile(out_json))
            self.assertTrue(os.path.isfile(out_blessing))
            self.assertTrue(os.path.isfile(out_md))
            with open(out_md, "r", encoding="utf-8") as fh:
                md_content = fh.read()
            self.assertIn("免费解除装备", md_content)
            self.assertIn("限时签到活动", md_content)
            self.assertIn("待确认（OCR未验证）", md_content)

            # 2. 验证独立 main() 同时支持不带 inspect 前缀的快捷调用
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = si.main(["--buffs", "--mock-frames-dir", mock_dir, "--json-out"])
            self.assertEqual(rc2, 0)
            p2 = json.loads(buf2.getvalue())
            self.assertIn("buffs", p2)
            self.assertNotIn("resources", p2)

    def test_plain_string_buffs_confidence_none_markdown_and_cli_no_crash(self) -> None:
        # 回归：纯字符串 OCR（confidence=None）走 format_inspection_markdown() 与 run_cli 绝不抛 TypeError
        parsed = si.parse_buffs_from_ocr(["免费解除装备 剩余 1天 2小时"])
        self.assertIsNone(parsed["confidence"])
        md = si.format_inspection_markdown({"mode": "mock_offline", "buffs": parsed})
        self.assertIn("未验证(null)", md)

        # 资源指标 confidence=None 走 format_resources_markdown() 同样不抛 TypeError
        res_md = si.format_resources_markdown(
            {
                "metrics": {
                    "gold": {"value": 1000, "raw_text": "1,000", "confidence": None, "verified": True},
                    "energy": {"value": 100, "max_value": 154, "raw_text": "100/154", "confidence": None, "verified": True},
                    "equipment_bag": {"used": 200, "max": 500, "usage_ratio": 0.4, "raw_text": "200/500", "confidence": None, "verified": True},
                }
            }
        )
        self.assertIn("未验证(null)", res_md)

        # run_cli 端到端：mock_frames/buffs.json 仅含纯字符串列表 -> --out-md 与 stdout 均 0 崩溃
        with tempfile.TemporaryDirectory() as tmp:
            mock_dir = os.path.join(tmp, "mock_plain_str")
            os.makedirs(mock_dir, exist_ok=True)
            with open(os.path.join(mock_dir, "buffs.json"), "w", encoding="utf-8") as fh:
                json.dump({"popup_lines": ["免费解除装备 剩余 5小时", "金币获得量增加 30%"]}, fh, ensure_ascii=False)
            out_md = os.path.join(tmp, "plain_buffs.md")
            parser = argparse.ArgumentParser()
            sub = parser.add_subparsers(dest="cmd", required=True)
            si.register_subparser(sub)
            args = parser.parse_args(
                ["inspect", "--buffs", "--mock-frames-dir", mock_dir, "--out-md", out_md, "--json-out"]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = si.run_cli(args)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertIsNone(payload["buffs"]["confidence"])
            self.assertTrue(os.path.isfile(out_md))
            with open(out_md, "r", encoding="utf-8") as fh:
                md_text = fh.read()
            self.assertIn("未验证(null)", md_text)


if __name__ == "__main__":
    unittest.main()
