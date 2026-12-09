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


if __name__ == "__main__":
    unittest.main()
