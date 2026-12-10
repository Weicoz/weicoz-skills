#!/usr/bin/env python3
"""craft_runner.py 高覆盖离线单测（纯 Mock Driver + 合成像素，零触碰模拟器）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import craft_runner as cr


def _make_bgr_crop(bgr: tuple[int, int, int], w: int = 10, h: int = 10) -> list[list[tuple[int, int, int]]]:
    return [[bgr for _ in range(w)] for _ in range(h)]


LOCKED_PX = (40, 180, 230)
UNLOCKED_PX = (175, 175, 175)
DARK_PX = (15, 15, 15)

GOOD_EPIC_SPEED_WEAPON = """
传说 武器 Lv.85
攻击力 100
速度 4
暴击率 5%
暴击伤害 7%
攻击力 8%
速度套装
"""

GOOD_HEROIC_3SPD_WEAPON = """
英雄 武器 Lv.85
攻击力 100
速度 3
暴击率 4%
攻击力 6%
速度套装
"""

JUNK_EPIC_FLAT_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 35
生命值 150
防御力 25
效果命中 4%
命中套装
"""

GOOD_CONVERSION_SPEED_BOOTS = """
传说 鞋子 Lv.85
速度 9
暴击率 5%
暴击伤害 7%
攻击力 8%
生命值 8%
穿透套装
"""

JUNK_CONVERSION_BOOTS = """
传说 鞋子 Lv.85
速度 9
攻击力 35
生命值 150
防御力 28
效果抗性 4%
速度套装
"""

SCARCE_LOW_SCORE_BOOTS = """
传说 鞋子 Lv.85
速度 9
攻击力 35
生命值 150
防御力 28
效果抗性 4%
穿透套装
"""

YELLOW_WATCHLIST_EPIC_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 5%
暴击率 4%
暴击伤害 5%
效果命中 4%
穿透套装
"""

HEROIC_I8_GREEN_WEAPON = """
英雄 武器 Lv.85
攻击力 100
暴击率 4%
暴击伤害 6%
攻击力 7%
速度套装
"""

ENDGAME_HEROIC_3SPD_ARMOR = """
英雄 铠甲 Lv.85
防御力 60
速度 3
生命值 150
防御力 25
命中套装
"""

EPIC_FLAT_MAIN_3SPD_RING = """
传说 戒指 Lv.85
攻击力 100
速度 3
生命值 150
防御力 25
效果命中 4%
命中套装
"""

JUNK_WITH_2SPD_WEAPON = """
传说 武器 Lv.85
攻击力 100
速度 2
攻击力 35
生命值 150
防御力 25
命中套装
"""

INSUFFICIENT_STATS_EPIC_WEAPON = """
传说 武器 Lv.85
攻击力 100
速度 4
暴击率 5%
攻击力 8%
速度套装
"""

DUPLICATE_SUBSTAT_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 8%
攻击力 6%
生命值 150
防御力 25
命中套装
"""

OUT_OF_RANGE_SUBSTAT_WEAPON = """
传说 武器 Lv.85
攻击力 100
速度 44
攻击力 35
生命值 150
防御力 25
命中套装
"""

UNKNOWN_SET_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 35
生命值 150
防御力 25
效果命中 4%
星辰套装
"""

MISSING_SET_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 35
生命值 150
防御力 25
效果命中 4%
"""


class FakeCraftDriver:
    """可控离线敲铁/炼金 Mock 驱动（支持 Origin 8.8 双区标题、跨日弹窗、实屏成本与 OCR 置信度）。"""

    def __init__(
        self,
        *,
        forge_header: str = "钢铁工坊",
        forge_right_title: str | None = "制作装备 【双足飞龙】",
        conversion_header: str = "炼金术师之塔",
        conversion_right_title: str | None = "装备炼制",
        popup_guard_text: str = "",
        gold_texts: list[str] | None = None,
        mat_texts: list[str] | None = None,
        forge_gold_cost_texts: list[str] | None = None,
        forge_cards: list[str] | None = None,
        forge_card_confidences: list[float | None] | None = None,
        gem_texts: list[str] | None = None,
        conversion_preview: str = "穿透套装 鞋子 速度 传说 70/70 品质 100%",
        conversion_confirm_popup: str = "确认装备炼制\n确定",
        conversion_results: list[str] | None = None,
        conversion_result_confidences: list[float | None] | None = None,
        lock_crop_before: Any = None,
        lock_crop_after: Any = None,
        flip_on_lock_tap: bool = True,
    ) -> None:
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.env_verified: bool = False
        self.refresh_count: int = 0
        self.forge_header = forge_header
        self.forge_right_title = forge_right_title
        self.conversion_header = conversion_header
        self.conversion_right_title = conversion_right_title
        self.popup_guard_text = popup_guard_text
        self._gold_texts = list(gold_texts if gold_texts is not None else ["80,000,000"])
        self._gold_idx = 0
        self._mat_texts = list(mat_texts if mat_texts is not None else ["143,390 / 400"])
        self._mat_idx = 0
        self._forge_gold_cost_texts = list(forge_gold_cost_texts) if forge_gold_cost_texts is not None else []
        self._forge_gold_cost_idx = 0
        self._forge_cards = list(forge_cards) if forge_cards is not None else [JUNK_EPIC_FLAT_WEAPON]
        self._forge_card_idx = 0
        self._forge_card_confs = list(forge_card_confidences) if forge_card_confidences is not None else []
        self._gem_texts = list(gem_texts if gem_texts is not None else ["6 / 1"])
        self._gem_idx = 0
        self.conversion_preview = conversion_preview
        self.conversion_confirm_popup = conversion_confirm_popup
        self._conv_results = list(conversion_results) if conversion_results is not None else [GOOD_CONVERSION_SPEED_BOOTS]
        self._conv_res_idx = 0
        self._conv_res_confs = list(conversion_result_confidences) if conversion_result_confidences is not None else []
        self._lock_before = lock_crop_before if lock_crop_before is not None else _make_bgr_crop(UNLOCKED_PX)
        self._lock_after = lock_crop_after if lock_crop_after is not None else _make_bgr_crop(LOCKED_PX)
        self._flip_on_lock_tap = flip_on_lock_tap
        self._locked_current = False

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> Any:
        self.refresh_count += 1
        return None

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in (cr.FORGE_COORDS["result_lock_btn"], cr.CONVERSION_COORDS["result_lock_btn"]):
            if self._flip_on_lock_tap:
                self._locked_current = True
        elif label.startswith(("forge_res_", "forge_craft_", "conversion_confirm:")):
            self._locked_current = False

    def read_header_text(self, mode: str) -> str:
        return self.forge_header if mode == "forge" else self.conversion_header

    def read_right_title_text(self, mode: str) -> str:
        val = self.forge_right_title if mode == "forge" else self.conversion_right_title
        return "" if val is None else val

    def read_popup_guard_text(self, mode: str) -> str:
        return self.popup_guard_text

    def read_gold_text(self, mode: str) -> str:
        idx = min(self._gold_idx, len(self._gold_texts) - 1)
        self._gold_idx += 1
        return self._gold_texts[idx]

    def read_forge_mat_text(self) -> str:
        idx = min(self._mat_idx, len(self._mat_texts) - 1)
        self._mat_idx += 1
        return self._mat_texts[idx]

    def read_forge_gold_cost_text(self) -> str:
        if not self._forge_gold_cost_texts:
            return ""
        idx = min(self._forge_gold_cost_idx, len(self._forge_gold_cost_texts) - 1)
        self._forge_gold_cost_idx += 1
        return self._forge_gold_cost_texts[idx]

    def read_forge_result_card_text(self) -> str:
        idx = min(self._forge_card_idx, len(self._forge_cards) - 1)
        self._forge_card_idx += 1
        return self._forge_cards[idx]

    def read_forge_result_card_with_confidence(self) -> tuple[str, float | None]:
        raw_idx = self._forge_card_idx
        txt = self.read_forge_result_card_text()
        conf = self._forge_card_confs[min(raw_idx, len(self._forge_card_confs) - 1)] if self._forge_card_confs else None
        return txt, conf

    def read_lock_icon_crop(self, mode: str) -> Any:
        return self._lock_after if self._locked_current else self._lock_before

    def read_conversion_gem_text(self) -> str:
        idx = min(self._gem_idx, len(self._gem_texts) - 1)
        self._gem_idx += 1
        return self._gem_texts[idx]

    def read_conversion_preview_text(self) -> str:
        return self.conversion_preview

    def read_conversion_confirm_popup_text(self) -> str:
        return self.conversion_confirm_popup

    def read_conversion_result_text(self) -> str:
        idx = min(self._conv_res_idx, len(self._conv_results) - 1)
        self._conv_res_idx += 1
        return self._conv_results[idx]

    def read_conversion_result_with_confidence(self) -> tuple[str, float | None]:
        raw_idx = self._conv_res_idx
        txt = self.read_conversion_result_text()
        conf = self._conv_res_confs[min(raw_idx, len(self._conv_res_confs) - 1)] if self._conv_res_confs else None
        return txt, conf


class TestCraftRunner(unittest.TestCase):
    def test_01_forge_dry_run_zero_clicks_and_audit_files(self) -> None:
        drv = FakeCraftDriver()
        with tempfile.TemporaryDirectory() as td:
            sm = cr.CraftStateMachine(
                mode="forge",
                driver=drv,
                dry_run=True,
                hunt="wyvern",
                slot="weapon",
                batch_10=True,
                max_crafts=20,
                min_gold_reserve=50_000_000,
                min_mat_reserve=2000,
                out_dir=td,
            )
            rep = sm.run()
            self.assertEqual(rep["execution_mode"], "dry-run")
            self.assertEqual(rep["status"], "dry_run_ok")
            self.assertEqual(len(drv.taps), 0)
            self.assertFalse(drv.env_verified)
            self.assertEqual(rep["plan"]["est_total_mat_cost"], 800)
            self.assertEqual(rep["plan"]["est_total_gold_cost"], 420_000)
            self.assertEqual(len(rep["plan"]["batches"]), 2)
            self.assertFalse(rep["auto_delete_junk"])
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_audit.json")))
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_audit.md")))
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_progress.jsonl")))

    def test_02_conversion_dry_run_and_slot_main_validation(self) -> None:
        drv = FakeCraftDriver()
        sm = cr.CraftStateMachine(
            mode="conversion",
            driver=drv,
            dry_run=True,
            set_name="穿透套",
            slot="boots",
            main_stat="速度",
            max_count=2,
            min_gem_reserve=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "dry_run_ok")
        self.assertEqual(len(drv.taps), 0)
        self.assertEqual(rep["plan"]["set"], "PenetrationSet")
        self.assertEqual(rep["plan"]["slot"], "Boots")
        self.assertEqual(rep["plan"]["main"], "Speed")
        self.assertEqual(rep["plan"]["required_min_gem_for_full_run"], 5)

        # 非法部位-主属性组合（武器不能速度主属性）
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            cr.estimate_conversion_plan(set_name="SpeedSet", slot="weapon", main_stat="Speed")
        self.assertEqual(ctx.exception.code, "CONFIG_ERROR")

    def test_03_forge_page_guard_blocks_cross_day_lobby(self) -> None:
        drv = FakeCraftDriver(forge_header="大厅 每日签到奖励")
        sm = cr.CraftStateMachine(mode="forge", driver=drv, dry_run=False, hunt="wyvern", slot="weapon")
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(len(drv.taps), 0)

    def test_04_forge_page_guard_requires_both_keywords(self) -> None:
        # 仅有顶栏「钢铁工坊」缺少右侧「制作装备」（例如误停在重铸装备页）
        drv = FakeCraftDriver(forge_header="钢铁工坊", forge_right_title="重铸装备")
        sm = cr.CraftStateMachine(mode="forge", driver=drv, dry_run=False, hunt="wyvern", slot="weapon")
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(len(drv.taps), 0)

    def test_05_conversion_page_guard_blocks_wrong_page(self) -> None:
        drv = FakeCraftDriver(conversion_header="大厅 圣域")
        sm = cr.CraftStateMachine(
            mode="conversion",
            driver=drv,
            dry_run=False,
            set_name="PenetrationSet",
            slot="boots",
            main_stat="Speed",
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(len(drv.taps), 0)

    def test_06_forge_gold_reserve_hard_stop(self) -> None:
        # 金币 50,200,000，敲 10 连武器默认耗 210,000 后为 49,990,000 < 50,000,000 底线 -> 严禁点击制作
        drv = FakeCraftDriver(gold_texts=["50,200,000"], mat_texts=["9,000 / 400"])
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            max_crafts=10,
            min_gold_reserve=50_000_000,
            min_mat_reserve=2000,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve")
        self.assertEqual(rep["stop_reason"], "GOLD_RESERVE_REACHED")
        self.assertEqual(rep["batches_executed"], 0)
        craft_taps = [
            t for t in drv.taps
            if t[0] in (cr.FORGE_COORDS["craft_btn"], cr.FORGE_COORDS["craft_10_btn"], cr.FORGE_COORDS["craft_1_btn"])
        ]
        self.assertEqual(len(craft_taps), 0)

    def test_07_forge_mat_reserve_hard_stop(self) -> None:
        # 材料 2,200，敲 10 连耗 400 后仅剩 1,800 < 2,000 底线 -> 立即熔断停机
        drv = FakeCraftDriver(gold_texts=["120,000,000"], mat_texts=["2,200 / 400"])
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            max_crafts=10,
            min_gold_reserve=50_000_000,
            min_mat_reserve=2000,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve")
        self.assertEqual(rep["stop_reason"], "MAT_RESERVE_REACHED")
        self.assertEqual(rep["batches_executed"], 0)

    def test_08_forge_unparseable_resource_fails_closed(self) -> None:
        drv = FakeCraftDriver(gold_texts=["---"], mat_texts=["5,000"])
        sm = cr.CraftStateMachine(mode="forge", driver=drv, dry_run=False, hunt="wyvern", slot="weapon")
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "RESOURCE_READ_FAILED")

    def test_09_forge_batch_10_locks_good_and_never_deletes_junk(self) -> None:
        cards = [
            GOOD_EPIC_SPEED_WEAPON,   # 绿灯+赌速 -> 自动锁
            GOOD_HEROIC_3SPD_WEAPON,  # 紫武 3 速赌速 -> 自动锁
            *[JUNK_EPIC_FLAT_WEAPON for _ in range(8)],  # 8 件废胚 -> 严禁删装仅记审计
        ]
        drv = FakeCraftDriver(
            gold_texts=["90,000,000"],
            mat_texts=["8,000 / 420"],
            forge_cards=cards,
        )
        progress: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as td:
            sm = cr.CraftStateMachine(
                mode="forge",
                driver=drv,
                dry_run=False,
                hunt="wyvern",
                slot="weapon",
                batch_10=True,
                max_crafts=10,
                auto_lock_good=True,
                out_dir=td,
                poll_interval_s=0.0,
                max_verify_polls=3,
                on_progress=progress.append,
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["batches_executed"], 1)
            self.assertEqual(rep["crafted_count"], 10)
            self.assertEqual(rep["locked_good_count"], 2)
            self.assertEqual(rep["junk_audit_count"], 8)
            self.assertFalse(rep["auto_delete_junk"])
            for g in rep["locked_good_items"]:
                self.assertTrue(g["locked_confirmed"])
                self.assertEqual(g["disposition"], "auto_locked")
            for j in rep["junk_audit_items"]:
                self.assertFalse(j["locked_confirmed"])
                self.assertEqual(j["disposition"], "audit_only_no_delete")
            # 恰好只点了 2 次上锁按钮
            lock_taps = [t for t in drv.taps if t[0] == cr.FORGE_COORDS["result_lock_btn"]]
            self.assertEqual(len(lock_taps), 2)
            # 确认审计 JSON 完整落盘
            with open(os.path.join(td, "craft_audit.json"), encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["junk_audit_count"], 8)
            self.assertEqual(len(progress), 1)
            self.assertEqual(progress[0]["event"], "batch_completed")

    def test_10_coords_contain_no_sell_or_extract_buttons(self) -> None:
        for table in (cr.FORGE_COORDS, cr.CONVERSION_COORDS):
            for key in table:
                low = key.lower()
                self.assertNotIn("sell", low)
                self.assertNotIn("extract", low)
                self.assertNotIn("delete", low)

    def test_11_forge_auto_lock_unknown_pixel_fails_closed(self) -> None:
        drv = FakeCraftDriver(
            gold_texts=["90,000,000"],
            mat_texts=["8,000 / 420"],
            forge_cards=[GOOD_EPIC_SPEED_WEAPON],
            lock_crop_before=_make_bgr_crop(DARK_PX),
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=False,
            max_crafts=1,
            auto_lock_good=True,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "LOCK_STATE_UNKNOWN")
        self.assertEqual(len([t for t in drv.taps if t[0] == cr.FORGE_COORDS["result_lock_btn"]]), 0)

    def test_12_forge_auto_lock_poll_failure_fails_closed(self) -> None:
        drv = FakeCraftDriver(
            gold_texts=["90,000,000"],
            mat_texts=["8,000 / 420"],
            forge_cards=[GOOD_EPIC_SPEED_WEAPON],
            flip_on_lock_tap=False,
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=False,
            max_crafts=1,
            auto_lock_good=True,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "LOCK_VERIFY_FAILED")

    def test_13_forge_max_crafts_mixed_batch_cap(self) -> None:
        # max_crafts=12, batch_10=True -> 1 次 10 连 + 2 次单敲 = 精确 12 件
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["10,000 / 420"],
            forge_cards=[JUNK_EPIC_FLAT_WEAPON],
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=12,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["batches_executed"], 3)
        self.assertEqual(rep["crafted_count"], 12)

    def test_14_forge_auto_lock_disabled(self) -> None:
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["10,000 / 420"],
            forge_cards=[GOOD_EPIC_SPEED_WEAPON],
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=False,
            max_crafts=1,
            auto_lock_good=False,
        )
        rep = sm.run()
        self.assertEqual(rep["locked_good_count"], 1)
        self.assertFalse(rep["locked_good_items"][0]["locked_confirmed"])
        self.assertEqual(rep["locked_good_items"][0]["disposition"], "good_lock_disabled")
        self.assertEqual(len([t for t in drv.taps if t[0] == cr.FORGE_COORDS["result_lock_btn"]]), 0)

    def test_15_conversion_gem_reserve_hard_stop(self) -> None:
        # 转换石余额=2，min_gem_reserve=2 -> 炼制 1 次后会低于预留底线，立即停机 0 点击
        drv = FakeCraftDriver(gem_texts=["2 / 1"], gold_texts=["80,000,000"])
        sm = cr.CraftStateMachine(
            mode="conversion",
            driver=drv,
            dry_run=False,
            set_name="PenetrationSet",
            slot="boots",
            main_stat="Speed",
            max_count=1,
            min_gem_reserve=2,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve")
        self.assertEqual(rep["stop_reason"], "GEM_RESERVE_REACHED")
        self.assertEqual(len(drv.taps), 0)

    def test_16_conversion_guard_blocks_set_mismatch_and_cancels(self) -> None:
        drv = FakeCraftDriver(conversion_preview="速度套装 鞋子 速度 传说 70/70")
        sm = cr.CraftStateMachine(
            mode="conversion",
            driver=drv,
            dry_run=False,
            set_name="PenetrationSet",
            slot="boots",
            main_stat="Speed",
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "CONVERSION_GUARD_FAILED")
        self.assertIn((cr.CONVERSION_COORDS["cancel_btn"], "conversion_guard_cancel"), drv.taps)
        self.assertEqual(len([t for t in drv.taps if t[0] == cr.CONVERSION_COORDS["craft_btn"]]), 0)

    def test_17_conversion_guard_blocks_slot_and_main_mismatch(self) -> None:
        # 部位不符
        drv_slot = FakeCraftDriver(conversion_preview="穿透套装 戒指 速度 传说 70/70")
        sm1 = cr.CraftStateMachine(
            mode="conversion",
            driver=drv_slot,
            dry_run=False,
            set_name="PenetrationSet",
            slot="boots",
            main_stat="Speed",
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx1:
            sm1.run()
        self.assertEqual(ctx1.exception.code, "CONVERSION_GUARD_FAILED")

        # 主属性不符（预期生命%，屏幕实为固定生命值）
        v_main = cr.verify_conversion_preview(
            "穿透套装 戒指 生命值 500 传说 70/70",
            expected_set="PenetrationSet",
            expected_slot="Ring",
            expected_main="HealthPercent",
        )
        self.assertFalse(v_main["ok"])
        self.assertFalse(v_main["ok_main"])

    def test_18_conversion_guard_blocks_non_epic_or_unfilled_grade(self) -> None:
        # 品质为英雄（非传说）
        v_heroic = cr.verify_conversion_preview(
            "穿透套装 鞋子 速度 英雄 50/70",
            expected_set="PenetrationSet",
            expected_slot="Boots",
            expected_main="Speed",
        )
        self.assertFalse(v_heroic["ok"])
        self.assertFalse(v_heroic["ok_epic_grade"])

        # 虽含「传说」字样但进度条未满 60/70
        v_unfilled = cr.verify_conversion_preview(
            "穿透套装 鞋子 速度 传说 60/70",
            expected_set="PenetrationSet",
            expected_slot="Boots",
            expected_main="Speed",
        )
        self.assertFalse(v_unfilled["ok"])
        self.assertFalse(v_unfilled["ok_epic_grade"])

    def test_19_conversion_guard_blocks_forbidden_keywords(self) -> None:
        for bad_kw in ("出售", "萃取", "删除", "天空石"):
            drv = FakeCraftDriver(conversion_preview=f"穿透套装 鞋子 速度 传说 70/70 {bad_kw}")
            sm = cr.CraftStateMachine(
                mode="conversion",
                driver=drv,
                dry_run=False,
                set_name="PenetrationSet",
                slot="boots",
                main_stat="Speed",
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "CONVERSION_GUARD_FAILED")
            self.assertEqual(len([t for t in drv.taps if t[0] == cr.CONVERSION_COORDS["craft_btn"]]), 0)

    def test_20_conversion_execute_full_flow_eval_v22_and_audit(self) -> None:
        drv = FakeCraftDriver(
            gem_texts=["5 / 1", "4 / 1"],
            gold_texts=["90,000,000", "89,900,000"],
            conversion_preview="穿透套装 鞋子 速度 传说 70/70 品质 100%",
            conversion_results=[GOOD_CONVERSION_SPEED_BOOTS, JUNK_CONVERSION_BOOTS],
        )
        with tempfile.TemporaryDirectory() as td:
            sm = cr.CraftStateMachine(
                mode="conversion",
                driver=drv,
                dry_run=False,
                set_name="PenetrationSet",
                slot="boots",
                main_stat="Speed",
                max_count=2,
                min_gem_reserve=2,
                auto_lock_good=True,
                out_dir=td,
                poll_interval_s=0.0,
                max_verify_polls=3,
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["rule_version"], "2.2")
            self.assertEqual(rep["crafted_count"], 2)
            self.assertEqual(rep["locked_good_count"], 1)
            self.assertEqual(rep["junk_audit_count"], 1)
            self.assertTrue(rep["locked_good_items"][0]["locked_confirmed"])
            self.assertEqual(rep["junk_audit_items"][0]["disposition"], "audit_only_no_delete")
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_audit.json")))
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_audit.md")))
            self.assertTrue(os.path.isfile(os.path.join(td, "craft_progress.jsonl")))

    def test_21_cli_subparser_registration_forge_and_conversion(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd", required=True)
        cr.register_craft_subparser(sub)

        with tempfile.TemporaryDirectory() as td:
            # Forge dry-run CLI
            args_f = parser.parse_args([
                "craft", "--mode", "forge", "--hunt", "wyvern", "--slot", "boots",
                "--max-crafts", "10", "--out-dir", td, "--dry-run", "--json-out",
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc1 = cr.run_craft_cli(args_f)
            self.assertEqual(rc1, 0)
            rep1 = json.loads(buf.getvalue())
            self.assertEqual(rep1["craft_mode"], "forge")
            self.assertEqual(rep1["plan"]["est_total_mat_cost"], 550)

            # Conversion dry-run CLI
            args_c = parser.parse_args([
                "craft", "--mode", "conversion", "--set", "速度套", "--slot", "necklace",
                "--main", "暴击伤害%", "--max-count", "1", "--min-gem-reserve", "3",
                "--dry-run", "--json-out",
            ])
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cr.run_craft_cli(args_c)
            self.assertEqual(rc2, 0)
            rep2 = json.loads(buf2.getvalue())
            self.assertEqual(rep2["craft_mode"], "conversion")
            self.assertEqual(rep2["plan"]["main"], "CriticalHitDamagePercent")

            # 非法参数返回非零退出码
            args_bad = parser.parse_args([
                "craft", "--mode", "conversion", "--set", "速度套", "--slot", "weapon",
                "--main", "速度", "--dry-run",
            ])
            err = io.StringIO()
            with redirect_stderr(err):
                rc3 = cr.run_craft_cli(args_bad)
            self.assertEqual(rc3, 2)

    def test_22_p0_1_conversion_gold_ocr_none_fails_closed(self) -> None:
        drv = FakeCraftDriver(
            gem_texts=["6 / 1"],
            gold_texts=["无法识别"],
            conversion_preview="穿透套装 鞋子 速度 传说 70/70 品质 100%",
        )
        sm = cr.CraftStateMachine(
            mode="conversion",
            driver=drv,
            dry_run=False,
            set_name="PenetrationSet",
            slot="boots",
            main_stat="Speed",
            min_gold_reserve=50_000_000,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "RESOURCE_READ_FAILED")
        self.assertEqual(len(drv.taps), 0)

    def test_23_p0_1_conversion_confirm_popup_forbidden_and_missing_keyword_aborts(self) -> None:
        for bad_popup in (
            "确认 出售 装备 100,000",
            "消耗 200 天空石 确认",
            "萃取 选中装备",
            "删除 确认",
            "",
            "未知异常弹窗内容",
        ):
            drv = FakeCraftDriver(
                gem_texts=["6 / 1"],
                gold_texts=["90,000,000"],
                conversion_preview="穿透套装 鞋子 速度 传说 70/70 品质 100%",
                conversion_confirm_popup=bad_popup,
            )
            sm = cr.CraftStateMachine(
                mode="conversion",
                driver=drv,
                dry_run=False,
                set_name="PenetrationSet",
                slot="boots",
                main_stat="Speed",
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "CONVERSION_CONFIRM_POPUP_FAILED")
            self.assertIn((cr.CONVERSION_COORDS["cancel_btn"], "conversion_popup_cancel:1"), drv.taps)
            self.assertEqual(
                len([t for t in drv.taps if t[0] == cr.CONVERSION_COORDS["confirm_btn"]]),
                0,
            )

    def test_24_p2_1_adb_craft_driver_uses_discover_adb_and_nemu(self) -> None:
        from unittest.mock import patch

        fake_disc = {
            "adb_path": "/mock/mumu/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {"adb_path": "aes_config", "nemu_folder": "aes_config", "serial": "aes_config"},
        }
        with patch.object(cr.fd, "discover_adb_and_nemu", return_value=fake_disc) as mock_disc:
            drv = cr.AdbCraftDriver(capturer=object(), shell=object(), ocr_engine=object())
        mock_disc.assert_called_once_with(adb_path="", nemu_folder="", serial="")
        self.assertEqual(drv.adb, "/mock/mumu/adb")
        self.assertEqual(drv.serial, "127.0.0.1:16384")
        self.assertEqual(drv.nemu_folder, "/mock/mumu")

    def test_25_origin_88_dual_roi_forge_page_guard_and_hunt_matching(self) -> None:
        # Origin 8.8 实屏双区守卫：顶栏(y<=80)「钢铁工坊」+ 右侧标题区(x>=880,y=75..140)「制作装备 【双足飞龙】」
        ok, missing = cr.verify_forge_page_header("钢铁工坊", "制作装备 【双足飞龙】", expected_hunt="wyvern")
        self.assertTrue(ok)
        self.assertEqual(missing, [])

        # 卡戴斯兼容「卡戴斯」与「凯戴斯」两种译名
        ok_c1, _ = cr.verify_forge_page_header("钢铁工坊", "制作装备 【卡戴斯】", expected_hunt="caides")
        ok_c2, _ = cr.verify_forge_page_header("钢铁工坊", "制作装备 【凯戴斯】", expected_hunt="caides")
        self.assertTrue(ok_c1)
        self.assertTrue(ok_c2)
        self.assertEqual(cr.normalize_hunt("卡戴斯"), "caides")
        self.assertEqual(cr.normalize_hunt("凯戴斯"), "caides")

        # 复现金丝雀实测根因：右侧标题缺「制作装备」或切到重铸装备 -> 拦截
        ok_bad, miss_bad = cr.verify_forge_page_header("钢铁工坊", "重铸装备")
        self.assertFalse(ok_bad)
        self.assertIn("制作装备", miss_bad)

        # 右侧标题有「制作装备」但讨伐名不匹配预期讨伐 -> 拦截
        ok_wrong_hunt, miss_hunt = cr.verify_forge_page_header("钢铁工坊", "制作装备 【魔像】", expected_hunt="wyvern")
        self.assertFalse(ok_wrong_hunt)
        self.assertIn("讨伐名:双足飞龙", miss_hunt)

        # 右侧标题仅有「制作装备」缺少当前讨伐名 -> 拦截
        ok_no_hunt, miss_no_hunt = cr.verify_forge_page_header("钢铁工坊", "制作装备")
        self.assertFalse(ok_no_hunt)
        self.assertIn("当前讨伐名", miss_no_hunt)

        # 炼金术师之塔实屏（强化石 / 炼制转换石页签）不得误判为装备炼制页
        ok_alch1, miss_alch1 = cr.verify_conversion_page_header("炼金术师之塔", "强化石")
        ok_alch2, miss_alch2 = cr.verify_conversion_page_header("炼金术师之塔", "炼制转换石")
        ok_alch_ok, miss_alch_ok = cr.verify_conversion_page_header("炼金术师之塔", "装备炼制")
        self.assertFalse(ok_alch1)
        self.assertIn("装备炼制", miss_alch1)
        self.assertFalse(ok_alch2)
        self.assertIn("装备炼制", miss_alch2)
        self.assertTrue(ok_alch_ok)
        self.assertEqual(miss_alch_ok, [])

    def test_26_cross_day_popup_overlay_interception(self) -> None:
        # 顶栏与右侧标题看似仍在钢铁工坊，但居中出现 18:00 跨日签到/断线重连遮罩 -> 立即熔断 0 点击
        for popup_txt in ("每日签到 领取奖励", "今日不再显示 活动公告", "连接已断开 请重新连接"):
            drv = FakeCraftDriver(
                forge_header="钢铁工坊",
                forge_right_title="制作装备 【双足飞龙】",
                popup_guard_text=popup_txt,
            )
            sm = cr.CraftStateMachine(mode="forge", driver=drv, dry_run=False, hunt="wyvern", slot="weapon")
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "PAGE_GUARD_FAILED")
            self.assertEqual(len(drv.taps), 0)

    def test_27_origin_88_calibrated_coordinates_and_toggle_sequence(self) -> None:
        # 校验实屏校准 ROI 与坐标常量
        hx1, hy1, hx2, hy2 = cr.FORGE_COORDS["header_roi"]
        self.assertLessEqual(hy2, 80)
        rx1, ry1, rx2, ry2 = cr.FORGE_COORDS["right_title_roi"]
        self.assertGreaterEqual(rx1, 880)
        self.assertGreaterEqual(ry1, 75)
        self.assertLessEqual(ry2, 140)

        # 上方 5 讨伐图标栏 y=105
        for h_key in ("wyvern", "golem", "banshee", "azimanak", "caides"):
            self.assertEqual(cr.FORGE_COORDS["hunt_tabs"][h_key][1], 105)

        # 正六边形 6 部位坐标
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Weapon"], (506, 215))
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Helmet"], (354, 305))
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Armor"], (354, 478))
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Boots"], (506, 565))
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Ring"], (660, 478))
        self.assertEqual(cr.FORGE_COORDS["slot_tabs"]["Necklace"], (660, 305))

        # 制作次数切换区、材料余额中心与底部绿色制作按钮
        self.assertEqual(cr.FORGE_COORDS["craft_count_toggle"], (962, 496))
        self.assertEqual(cr.FORGE_COORDS["mat_anchor"], (1093, 602))
        mx1, my1, mx2, my2 = cr.FORGE_COORDS["mat_roi"]
        self.assertTrue(mx1 <= 1093 <= mx2 and my1 <= 602 <= my2)
        self.assertEqual(cr.FORGE_COORDS["craft_btn"], (1167, 670))

        # Lv85 左三单次默认成本参考（40 材料 / 21,000 金币）
        for left_slot in ("Weapon", "Helmet", "Armor"):
            self.assertEqual(cr.FORGE_UNIT_COST[left_slot], {"mat": 40, "gold": 21_000})

        # 验证执行时先切讨伐 -> 选部位 -> 选制作次数(10) -> 点绿色制作按钮(1167,670)
        drv = FakeCraftDriver(
            gold_texts=["632,429,481"],
            mat_texts=["143,390/400"],
            forge_gold_cost_texts=["210,000"],
            forge_cards=[JUNK_EPIC_FLAT_WEAPON],
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv.taps[0], (cr.FORGE_COORDS["hunt_tabs"]["wyvern"], "hunt:wyvern"))
        self.assertEqual(drv.taps[1], (cr.FORGE_COORDS["slot_tabs"]["Weapon"], "slot:Weapon"))
        self.assertEqual(drv.taps[2], (cr.FORGE_COORDS["craft_count_10_btn"], "forge_count_10:b1"))
        self.assertEqual(drv.taps[3], ((1167, 670), "forge_craft_10:b1"))

    def test_28_mat_ratio_parse_and_live_ocr_cost_override(self) -> None:
        # 材料比值解析（含千分位逗号、半角/全角斜杠）
        self.assertEqual(cr.parse_resource_ratio("143,390/40"), (143390, 40))
        self.assertEqual(cr.parse_resource_ratio("143,390 / 400"), (143390, 400))
        self.assertEqual(cr.parse_resource_ratio("143,390／40"), (143390, 40))
        self.assertEqual(cr.parse_resource_ratio("5,000"), (5000, None))
        self.assertEqual(cr.parse_resource_ratio("---"), (None, None))

        # 实屏 OCR 成本覆盖：10 连时读到单次分母 143,390/40 须自动按 10x 放缩防低估
        eff_m1, eff_g1 = cr.resolve_live_batch_cost(
            batch_count=10,
            default_unit_mat=40,
            default_unit_gold=21_000,
            ocr_mat_cost=40,
            ocr_gold_cost=21_000,
        )
        self.assertEqual((eff_m1, eff_g1), (400, 210_000))

        # 实屏 OCR 成本覆盖：若实屏金币高于默认（如无工坊折扣 700,000），按实屏值触发金币预留硬停
        drv = FakeCraftDriver(
            gold_texts=["50,500,000"],
            mat_texts=["143,390/420"],
            forge_gold_cost_texts=["700,000"],
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            min_gold_reserve=50_000_000,
            min_mat_reserve=2000,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve")
        self.assertEqual(rep["stop_reason"], "GOLD_RESERVE_REACHED")
        self.assertEqual(rep["resource_snapshots"][0]["effective_gold_cost"], 700_000)
        self.assertEqual(rep["resource_snapshots"][0]["effective_mat_cost"], 420)
        self.assertEqual(rep["batches_executed"], 0)

    def test_29_fail_closed_batch_10_ocr_errors_always_lock_never_junk(self) -> None:
        # 10 连结果中混入 8 种 OCR 异常件 + 2 件 100% 明确低分无速非稀缺废胚：
        # 8 件异常件全部 Fail-Closed 强锁保留且不中断扫描，仅 2 件废胚进入 junk_audit_items
        cards = [
            "",                              # 0: OCR 空串 -> ocr_parse_failed
            "乱码 ??? 无法识别",               # 1: 乱码 + 缺品质 -> ocr_parse_failed + low_ocr_confidence
            INSUFFICIENT_STATS_EPIC_WEAPON,  # 2: 红装仅 3 条副词条 -> insufficient_stats
            JUNK_EPIC_FLAT_WEAPON,           # 3: 文本正常但 OCR 置信度 0.62 < 0.85 -> low_ocr_confidence
            DUPLICATE_SUBSTAT_WEAPON,        # 4: 重复副词条类型 -> low_ocr_confidence
            OUT_OF_RANGE_SUBSTAT_WEAPON,     # 5: 副词条速度=44 超物理值域 -> low_ocr_confidence
            UNKNOWN_SET_WEAPON,              # 6: 未知中文套装 -> unknown_set
            MISSING_SET_WEAPON,              # 7: 缺失套装名 -> unknown_set
            JUNK_EPIC_FLAT_WEAPON,           # 8: 100% 明确低分无速非稀缺废胚 -> junk_audit_items
            JUNK_EPIC_FLAT_WEAPON,           # 9: 100% 明确低分无速非稀缺废胚 -> junk_audit_items
        ]
        confs: list[float | None] = [0.99, 0.99, 0.99, 0.62, 0.99, 0.99, 0.99, 0.99, 0.98, 0.97]
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["143,390/400"],
            forge_cards=cards,
            forge_card_confidences=confs,
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            auto_lock_good=True,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["crafted_count"], 10)
        self.assertEqual(rep["fail_closed_locked_count"], 8)
        self.assertEqual(rep["total_locked_count"], 8)
        self.assertEqual(rep["junk_audit_count"], 2)
        self.assertFalse(rep["auto_delete_junk"])
        for fc in rep["fail_closed_locked_items"]:
            self.assertTrue(fc["locked_confirmed"])
            self.assertEqual(fc["disposition"], "auto_locked_fail_closed")
            self.assertTrue(len(fc["lock_reasons"]) >= 1)
        self.assertIn("ocr_parse_failed", rep["crafted_items"][0]["lock_reasons"])
        self.assertIn("insufficient_stats", rep["crafted_items"][2]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][3]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][4]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][5]["lock_reasons"])
        self.assertIn("unknown_set", rep["crafted_items"][6]["lock_reasons"])
        self.assertIn("unknown_set", rep["crafted_items"][7]["lock_reasons"])
        # 仅锁定 8 件，严禁任何出售/萃取
        lock_taps = [t for t in drv.taps if t[0] == cr.FORGE_COORDS["result_lock_btn"]]
        self.assertEqual(len(lock_taps), 8)

    def test_30_fail_closed_locks_yellow_3spd_i8_scarce_and_any_speed_sub(self) -> None:
        # 语义强锁覆盖：黄灯 / 紫红>=3速（即便 gear_eval 判红灯）/ I8 边界件 / 稀缺套 / 2速含速件
        # 仅 100% 明确低分无速非稀缺废胚进入 junk_audit_items
        cards = [
            GOOD_EPIC_SPEED_WEAPON,          # 0: 绿灯/赌速 -> good + lock
            YELLOW_WATCHLIST_EPIC_WEAPON,    # 1: 黄灯观望 -> watchlist + lock
            HEROIC_I8_GREEN_WEAPON,          # 2: 紫+0 I8 边界件 -> good + lock (i8_boundary)
            ENDGAME_HEROIC_3SPD_ARMOR,       # 3: 大后期紫甲 3 速（gear_eval=❌ 但紫>=3速）-> good + lock
            EPIC_FLAT_MAIN_3SPD_RING,        # 4: 红固值主属戒 3 速（gear_eval=❌ 但红>=3速）-> good + lock
            SCARCE_LOW_SCORE_BOOTS,          # 5: 穿透套稀缺低分 -> watchlist + lock (scarce_set_protect)
            JUNK_WITH_2SPD_WEAPON,           # 6: 2 速低分（含速非无速）-> watchlist + lock (has_speed_substat)
            JUNK_EPIC_FLAT_WEAPON,           # 7: 100% 低分无速非稀缺 -> junk_audit_items
            JUNK_EPIC_FLAT_WEAPON,           # 8: 100% 低分无速非稀缺 -> junk_audit_items
            JUNK_EPIC_FLAT_WEAPON,           # 9: 100% 低分无速非稀缺 -> junk_audit_items
        ]
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["143,390/400"],
            forge_cards=cards,
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            stage="endgame",
            batch_10=True,
            max_crafts=10,
            auto_lock_good=True,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["crafted_count"], 10)
        self.assertEqual(rep["total_locked_count"], 7)
        self.assertEqual(rep["junk_audit_count"], 3)
        # 逐项验证强锁归因
        for idx in range(7):
            self.assertTrue(rep["crafted_items"][idx]["locked_confirmed"], f"slot {idx} 必须强锁")
        self.assertIn("yellow_watchlist", rep["crafted_items"][1]["lock_reasons"])
        self.assertTrue(any(r.startswith("i8_boundary:") for r in rep["crafted_items"][2]["lock_reasons"]))
        self.assertIn("epic_or_heroic_speed_ge_3", rep["crafted_items"][3]["lock_reasons"])
        self.assertIn("epic_or_heroic_speed_ge_3", rep["crafted_items"][4]["lock_reasons"])
        self.assertIn("scarce_set_protect", rep["crafted_items"][5]["lock_reasons"])
        self.assertIn("has_speed_substat", rep["crafted_items"][6]["lock_reasons"])
        # 额外验证纯普通套 ⚠️黄灯观望 同样强制锁定（绝不落入 junk）
        tier_y, lock_y = cr.classify_crafted_verdict({
            "verdict": "⚠️黄灯观望(估ES=25.5)",
            "scarcity": "normal",
            "spd": 0,
        })
        self.assertEqual(tier_y, "watchlist")
        self.assertTrue(lock_y)
        # junk_audit_items 中绝不含任何速度/稀缺/黄绿灯/OCR异常件
        for j in rep["junk_audit_items"]:
            self.assertEqual(j["spd"], 0)
            self.assertNotIn(j["scarcity"], ("scarce", "unknown"))
            self.assertTrue(str(j["verdict"]).startswith("❌"))
            self.assertEqual(j["disposition"], "audit_only_no_delete")

    def test_31_adb_craft_driver_dual_roi_and_confidence_extraction(self) -> None:
        from unittest.mock import patch

        class _FakeOcrBox:
            def __init__(self, text: str, score: float, y: float) -> None:
                self.ocr_text = text
                self.score = score
                self.box = [[10.0, y], [100.0, y], [100.0, y + 10.0], [10.0, y + 10.0]]

        class _FakeTs:
            def detect_and_ocr(self, crop: Any) -> list[Any]:
                return [
                    _FakeOcrBox("传说 武器 Lv.85", 0.96, 10.0),
                    _FakeOcrBox("攻击力 100", 0.72, 40.0),
                ]

        class _FakeOcrEngine:
            def __init__(self) -> None:
                self.calls: list[tuple[str, Any]] = []
                self._ts = _FakeTs()

            def _get_ts(self) -> Any:
                return self._ts

            def _unwrap_text(self, item: Any) -> str:
                return str(getattr(item, "ocr_text", item))

            def ocr_full(self, img: Any, roi: Any) -> str:
                self.calls.append(("full", roi))
                if roi == cr.FORGE_COORDS["header_roi"]:
                    return "钢铁工坊"
                if roi == cr.FORGE_COORDS["right_title_roi"]:
                    return "制作装备 【双足飞龙】"
                return ""

            def ocr_line(self, img: Any, roi: Any) -> str:
                self.calls.append(("line", roi))
                if roi == cr.FORGE_COORDS["craft_gold_cost_roi"]:
                    return "21,000"
                return "143,390/40"

        class _FakeCapturer:
            def snap(self) -> Any:
                return None

        fake_disc = {
            "adb_path": "/mock/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {},
        }
        ocr = _FakeOcrEngine()
        with patch.object(cr.fd, "discover_adb_and_nemu", return_value=fake_disc):
            drv = cr.AdbCraftDriver(capturer=_FakeCapturer(), shell=object(), ocr_engine=ocr)
        self.assertEqual(drv.read_header_text("forge"), "钢铁工坊")
        self.assertEqual(drv.read_right_title_text("forge"), "制作装备 【双足飞龙】")
        self.assertEqual(drv.read_forge_gold_cost_text(), "21,000")
        txt, conf = drv.read_forge_result_card_with_confidence()
        self.assertIn("传说 武器 Lv.85", txt)
        self.assertAlmostEqual(conf or 0.0, 0.72, places=3)


if __name__ == "__main__":
    unittest.main()
