#!/usr/bin/env python3
"""《第七史诗》每日 07:00 日清只读流水线与增量对比离线单元测试（零真机/零 ADB）。"""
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

import daily_audit as da


class _FakeBagDriver:
    """离线模拟 E7FastDriver，按点击的子页签与格子返回右侧详情 OCR，并记录全部触控。"""

    def __init__(
        self,
        tab_cells: dict[tuple[int, int], list[str]] | None = None,
        *,
        line_map: dict[tuple[int, int, int, int], str] | None = None,
    ) -> None:
        self.tab_cells = dict(tab_cells or {})
        self.line_map = dict(line_map or {})
        self.current_tab_xy: tuple[int, int] | None = None
        self.cell_cursor: int = 0
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int]]] = []
        self.snaps: int = 0
        self.closed: bool = False

    def snap(self) -> Any:
        self.snaps += 1
        return [[(0, 0, 0)]]

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08) -> None:
        pt = (int(xy[0]), int(xy[1]))
        self.taps.append(pt)
        if pt in self.tab_cells:
            self.current_tab_xy = pt
            self.cell_cursor = 0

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
        if box == da.DAILY_BAG_COORDS["detail_panel_roi"] and self.current_tab_xy is not None:
            entries = self.tab_cells.get(self.current_tab_xy, [])
            idx = self.cell_cursor
            self.cell_cursor += 1
            if idx < len(entries):
                return entries[idx]
            return ""
        return ""

    def close(self) -> None:
        self.closed = True


def _make_item(
    item_id: str,
    *,
    set_name: str = "SpeedSet",
    gear: str = "Weapon",
    rank: str = "Epic",
    level: int = 85,
    enhance: int = 0,
    main_type: str = "Attack",
    main_val: int = 100,
    subs: list[tuple[str, int]] | None = None,
    equipped_id: str = "",
) -> dict[str, Any]:
    substats = [
        {"type": t, "value": v, "rolls": 1}
        for (t, v) in (
            subs
            or [
                ("Speed", 4),
                ("CriticalHitChancePercent", 5),
                ("CriticalHitDamagePercent", 7),
                ("AttackPercent", 8),
            ]
        )
    ]
    return {
        "id": item_id,
        "set": set_name,
        "gear": gear,
        "rank": rank,
        "level": level,
        "enhance": enhance,
        "main": {"type": main_type, "value": main_val},
        "substats": substats,
        "ingameEquippedId": equipped_id,
        "storage": False,
        "locked": False,
    }


def _make_full6_gear(prefix: str, hero_id: str, *, level: int = 85, enhance: int = 15, spd: int = 10) -> list[dict[str, Any]]:
    slots = [
        ("Weapon", "Attack", 500),
        ("Helmet", "Health", 2700),
        ("Armor", "Defense", 300),
        ("Necklace", "CriticalHitDamagePercent", 65),
        ("Ring", "AttackPercent", 60),
        ("Boots", "Speed", 40),
    ]
    out = []
    for idx, (slot, mtype, mval) in enumerate(slots):
        subs = [("AttackPercent", 16), ("HealthPercent", 12), ("CriticalHitChancePercent", 10), ("Speed", spd if slot != "Boots" else 0)]
        if slot == "Boots":
            subs = [("AttackPercent", 16), ("HealthPercent", 12), ("CriticalHitChancePercent", 10), ("DefensePercent", 10)]
        out.append(
            _make_item(
                f"{prefix}_{idx}",
                gear=slot,
                level=level,
                enhance=enhance,
                main_type=mtype,
                main_val=mval,
                subs=subs,
                equipped_id=hero_id,
            )
        )
    return out


class TestReadOnlyGuard(unittest.TestCase):
    """日清严格只读零消耗守卫测试。"""

    def test_block_tap_on_use_button(self) -> None:
        guard = da.ReadOnlyGuard(dry_run=False)
        driver = _FakeBagDriver()
        with self.assertRaises(da.ReadOnlyViolationError) as ctx:
            guard.safe_tap(driver, "tap_bag_item_cell", (1050, 645), label_text="使用")
        self.assertEqual(ctx.exception.code, "FORBIDDEN_WRITE_KEYWORD")
        self.assertEqual(len(driver.taps), 0)
        self.assertEqual(guard.summary()["blocked_count"], 1)

    def test_block_all_core_forbidden_write_keywords(self) -> None:
        guard = da.ReadOnlyGuard(dry_run=True)
        for kw in ("使用", "购买", "兑换", "召唤", "出售", "萃取", "确认消耗"):
            with self.assertRaises(da.ReadOnlyViolationError, msg=f"应熔断禁词: {kw}"):
                guard.safe_tap(None, "tap_bag_item_cell", (100, 100), label_text=kw)

    def test_block_disallowed_action_name(self) -> None:
        guard = da.ReadOnlyGuard(dry_run=True)
        with self.assertRaises(da.ReadOnlyViolationError) as ctx:
            guard.safe_tap(None, "consume_leif", (500, 500))
        self.assertEqual(ctx.exception.code, "DISALLOWED_ACTION")

    def test_block_hazard_confirm_popup(self) -> None:
        guard = da.ReadOnlyGuard(dry_run=False)
        with self.assertRaises(da.ReadOnlyViolationError) as ctx:
            guard.assert_popup_safe(["确认消耗", "是否使用 1 个生命之叶？"], context="bag_tab:growth")
        self.assertEqual(ctx.exception.code, "HAZARD_POPUP_DETECTED")

    def test_execute_mode_checks_ocr_box_before_tap(self) -> None:
        guard = da.ReadOnlyGuard(dry_run=False)
        check_box = (960, 620, 1180, 670)
        driver = _FakeBagDriver(line_map={check_box: "立即使用"})
        with self.assertRaises(da.ReadOnlyViolationError):
            guard.safe_tap(driver, "tap_bag_item_cell", (1070, 645), check_box=check_box)
        self.assertEqual(len(driver.taps), 0)

    def test_dry_run_guarantees_zero_driver_taps(self) -> None:
        driver = _FakeBagDriver()
        res = da.inspect_bag_subtabs(driver=driver, dry_run=True)
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(len(driver.taps), 0)
        self.assertFalse(res["all_confirmed"])
        self.assertEqual(set(res["unconfirmed_tabs"]), {"currency", "growth", "enhance", "craft"})


class TestBagSubtabsParserAndInspector(unittest.TestCase):
    """背包 y=435 全 4 子页签逐格右栏 OCR 解析与 Fail-Closed 测试。"""

    def test_parse_bag_detail_ocr_standard_formats(self) -> None:
        rec1 = da.parse_bag_detail_ocr(["魔罗戈拉", "目前持有 128 个", "用于强化英雄技能"], tab_key="growth", cell_index=0)
        self.assertTrue(rec1["verified"])
        self.assertEqual(rec1["status"], "CONFIRMED")
        self.assertEqual(rec1["name"], "魔罗戈拉")
        self.assertEqual(rec1["count"], 128)

        rec2 = da.parse_bag_detail_ocr("暗影硬币\n目前持有 1,450 个", tab_key="currency", cell_index=1)
        self.assertTrue(rec2["verified"])
        self.assertEqual(rec2["name"], "暗影硬币")
        self.assertEqual(rec2["count"], 1450)

    def test_parse_bag_detail_ocr_fail_closed_missing_count_never_zero(self) -> None:
        rec = da.parse_bag_detail_ocr(["上级装备强化石", "用于强化装备"], tab_key="enhance", cell_index=2)
        self.assertFalse(rec["verified"])
        self.assertEqual(rec["status"], "UNCONFIRMED")
        self.assertIsNone(rec["count"])
        self.assertEqual(rec["reason"], "missing_owned_count")

    def test_mock_frames_4_subtabs_and_unscrolled_tab_unconfirmed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_payload = {
                "currency": {
                    "scanned": True,
                    "pages_scanned": 1,
                    "reached_end": True,
                    "items": [
                        {"raw_ocr": ["圣约书签", "目前持有 625 个"]},
                        {"raw_ocr": ["神秘奖牌", "目前持有 3,450 个"]},
                    ],
                },
                "growth": {
                    "scanned": True,
                    "pages_scanned": 1,
                    "reached_end": True,
                    "items": [{"raw_ocr": ["魔罗戈拉", "目前持有 42 个"]}],
                },
                "enhance": {
                    "scanned": True,
                    "pages_scanned": 1,
                    "reached_end": False,  # 未翻到底 -> 必须标 UNCONFIRMED
                    "items": [{"raw_ocr": ["上级武器强化石", "目前持有 19 个"]}],
                },
                # craft 刻意缺失 -> 未翻页必须标 UNCONFIRMED
            }
            with open(os.path.join(tmpdir, "bag_tabs.json"), "w", encoding="utf-8") as fh:
                json.dump(mock_payload, fh, ensure_ascii=False)

            res = da.inspect_bag_subtabs(mock_frames_dir=tmpdir)
            self.assertEqual(res["tabs"]["currency"]["status"], "CONFIRMED")
            self.assertEqual(res["tabs"]["currency"]["items"][0]["count"], 625)
            self.assertEqual(res["tabs"]["growth"]["status"], "CONFIRMED")
            self.assertEqual(res["tabs"]["enhance"]["status"], "UNCONFIRMED")
            self.assertEqual(res["tabs"]["enhance"]["reason"], "pagination_incomplete")
            self.assertEqual(res["tabs"]["craft"]["status"], "UNCONFIRMED")
            self.assertEqual(res["tabs"]["craft"]["items"], [])
            self.assertFalse(res["all_confirmed"])
            self.assertEqual(set(res["unconfirmed_tabs"]), {"enhance", "craft"})

    def test_execute_bag_subtabs_with_fake_driver(self) -> None:
        tab_cells = {
            (172, 435): ["银河书签\n目前持有 15 个", ""],
            (322, 435): ["魔罗戈拉\n目前持有 33 个", ""],
            (472, 435): ["传说饰品强化石\n目前持有 8 个", ""],
            (622, 435): ["古龙心脏\n目前持有 940 个", ""],
        }
        driver = _FakeBagDriver(tab_cells=tab_cells)
        res = da.inspect_bag_subtabs(driver=driver, dry_run=False, max_pages_per_tab=2)
        self.assertTrue(res["all_confirmed"])
        self.assertEqual(res["total_confirmed_items"], 4)
        self.assertEqual(res["tabs"]["currency"]["items"][0]["count"], 15)
        self.assertEqual(res["tabs"]["craft"]["items"][0]["count"], 940)
        # 确认每个子页签坐标 y=435 都被点到
        for spec in da.BAG_SUBTAB_SPECS:
            self.assertIn(spec["tap_xy"], driver.taps)


class TestDiffExportsAndReport(unittest.TestCase):
    """抓包增量对比、神胚识别、告警置顶与 Markdown / STATUS 草案测试。"""

    def test_diff_exports_heroes_six_star_full6_and_lv90_spd15(self) -> None:
        prev = {
            "heroes": [
                {"id": "h1", "name": "Arbiter Vildred", "stars": 6},
                {"id": "h2", "name": "Briar Witch Iseria", "stars": 5},
            ],
            "items": [
                *_make_full6_gear("p1", "h1", level=85, enhance=15, spd=12),
                _make_item("old_trash", level=85, enhance=0, subs=[("Health", 200), ("Defense", 30), ("EffectivenessPercent", 4), ("EffectResistancePercent", 4)]),
            ],
        }
        curr = {
            "heroes": [
                {"id": "h1", "name": "Arbiter Vildred", "stars": 6},
                {"id": "h2", "name": "Briar Witch Iseria", "stars": 6},  # 新升 6★
                {"id": "h3", "name": "Zio", "stars": 6},  # 新增 6★
            ],
            "items": [
                *_make_full6_gear("p1", "h1", level=90, enhance=15, spd=16),  # 重铸 Lv90 + 15+速
                *_make_full6_gear("p2", "h2", level=85, enhance=15, spd=10),  # 新增满 6/6
                # 新增 Lv85 绿灯神胚
                _make_item(
                    "new_godroll_85",
                    set_name="SpeedSet",
                    gear="Weapon",
                    rank="Epic",
                    level=85,
                    enhance=0,
                    subs=[
                        ("Speed", 4),
                        ("CriticalHitChancePercent", 5),
                        ("CriticalHitDamagePercent", 7),
                        ("AttackPercent", 8),
                    ],
                ),
                # 新增 Lv88 赌速胚
                _make_item(
                    "new_spd_88",
                    set_name="SpeedSet",
                    gear="Armor",
                    rank="Epic",
                    level=88,
                    enhance=0,
                    main_type="Defense",
                    main_val=60,
                    subs=[
                        ("Speed", 5),
                        ("HealthPercent", 8),
                        ("DefensePercent", 8),
                        ("EffectResistancePercent", 8),
                    ],
                ),
            ],
        }

        diff = da.diff_exports(prev, curr)
        self.assertEqual(diff["heroes"]["total"]["delta"], 1)
        self.assertEqual(diff["heroes"]["six_star"]["delta"], 2)
        self.assertEqual(diff["heroes"]["full_6_equipped"]["delta"], 1)
        self.assertEqual([h["name"] for h in diff["heroes"]["new_heroes"]], ["Zio"])
        newly6_names = {h["name"] for h in diff["heroes"]["newly_6star_heroes"]}
        self.assertEqual(newly6_names, {"Briar Witch Iseria", "Zio"})

        self.assertEqual(diff["items"]["plus15"]["delta"], 6)
        self.assertEqual(diff["items"]["lv90"]["delta"], 6)
        self.assertEqual(diff["items"]["spd15_plus"]["delta"], 5)
        self.assertEqual(diff["items"]["removed_count"], 1)
        self.assertEqual(diff["items"]["removed_items"][0]["id"], "old_trash")

        hp_ids = {item["id"] for item in diff["items"]["new_high_potential_items"]}
        self.assertIn("new_godroll_85", hp_ids)
        self.assertIn("new_spd_88", hp_ids)

    def test_alerts_urgent_event_pinned_and_energy_overflow(self) -> None:
        resources = {
            "metrics": {
                "energy": {"verified": True, "value": 420, "max_value": 160},
            }
        }
        events = {
            "alerts": [
                {
                    "title": "暗影降临交易所",
                    "alert_level": "critical",
                    "reason": "剩余 1.5 天且存在未领取奖励",
                    "pending_rewards": ["魔罗戈拉×1"],
                }
            ]
        }
        alerts = da.build_daily_alerts(resources=resources, events=events, energy_overflow_threshold=160)
        self.assertEqual(len(alerts), 2)
        # 临期活动必须置顶（priority 100 > 85）
        self.assertEqual(alerts[0]["category"], "urgent_event")
        self.assertEqual(alerts[1]["category"], "energy_overflow")

    def test_markdown_report_and_status_draft_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "resources.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "gold": "12,345,678",
                        "skystone": "9,800",
                        "leif": "120",
                        "energy": "320/160",
                        "equipment_bag": "410/500",
                    },
                    fh,
                    ensure_ascii=False,
                )
            with open(os.path.join(tmpdir, "bag_tabs.json"), "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "currency": {
                            "scanned": True,
                            "pages_scanned": 1,
                            "reached_end": True,
                            "items": [{"raw_ocr": ["圣约书签", "目前持有 300 个"]}],
                        }
                    },
                    fh,
                    ensure_ascii=False,
                )
            snap = da.run_daily_audit(mock_frames_dir=tmpdir)
            md = da.format_daily_markdown(snap)
            draft = da.format_status_draft(snap)

            self.assertIn("每日 07:00 日清简报", md)
            self.assertIn("行动力溢出告警", md)
            self.assertIn("圣约书签", md)
            self.assertIn("UNCONFIRMED", md)
            self.assertIn("STATUS.md 日清变更草案", draft)
            self.assertIn("圣约书签×300", draft)

    def test_cli_registration_and_offline_diff_only_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            prev_p = os.path.join(tmpdir, "prev.json")
            curr_p = os.path.join(tmpdir, "curr.json")
            out_json = os.path.join(tmpdir, "daily_snapshot.json")
            out_md = os.path.join(tmpdir, "daily_report.md")
            out_draft = os.path.join(tmpdir, "status_draft.md")

            with open(prev_p, "w", encoding="utf-8") as fh:
                json.dump({"heroes": [{"id": "h1", "name": "Zio", "stars": 5}], "items": []}, fh)
            with open(curr_p, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "heroes": [{"id": "h1", "name": "Zio", "stars": 6}],
                        "items": [_make_item("i1", level=85, enhance=0, subs=[("Speed", 5), ("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7)])],
                    },
                    fh,
                )

            parser = argparse.ArgumentParser()
            sub = parser.add_subparsers(dest="cmd", required=True)
            da.register_daily_audit_subparser(sub)
            args = parser.parse_args(
                [
                    "daily-audit",
                    "--prev-export",
                    prev_p,
                    "--curr-export",
                    curr_p,
                    "--out-json",
                    out_json,
                    "--out-md",
                    out_md,
                    "--out-status-draft",
                    out_draft,
                    "--json-out",
                ]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = da.run_daily_audit_cli(args)
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["mode"], "diff_only")
            self.assertEqual(payload["export_diff"]["heroes"]["six_star"]["delta"], 1)
            self.assertTrue(os.path.isfile(out_json))
            self.assertTrue(os.path.isfile(out_md))
            self.assertTrue(os.path.isfile(out_draft))

    def test_cli_rejects_unpaired_export_diff_args(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd", required=True)
        da.register_daily_audit_subparser(sub)
        args = parser.parse_args(["daily-audit", "--prev-export", "only_prev.json", "--json-out"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = da.run_daily_audit_cli(args)
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["code"], "INCOMPLETE_DIFF_ARGS")


if __name__ == "__main__":
    unittest.main()
