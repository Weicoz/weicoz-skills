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


TOGGLE_WHITE_PX = (240, 240, 240)
TOGGLE_DARK_PX = (18, 22, 28)

DROPPED_PERCENT_GOD_EPIC_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 8
生命值 8
防御力 8
暴击伤害 7
速度套装
"""

EXTRA_STAT_EPIC_WEAPON = """
传说 武器 Lv.85
攻击力 100
攻击力 35
生命值 150
防御力 25
效果命中 4%
速度 5
命中套装
"""


class FakeCraftDriver:
    """可控离线敲铁/炼金 Mock 驱动（完整仿真 Origin 8.8 双区标题、1/10白底像素切换、二次确认弹窗、4+4+2结果页与关闭白名单）。"""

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
        forge_grid_cards: list[dict[str, Any]] | None = None,
        initial_toggle_state: str = "1",
        flip_on_count_tap: bool = True,
        slot_deselected_before_batches: set[int] | None = None,
        forge_confirm_popup: str | None = None,
        forge_result_title: str = "制作完毕",
        forge_result_confirm_btn: str = "确认",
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
        self._forge_grid_cards = list(forge_grid_cards) if forge_grid_cards is not None else None
        self._toggle_state = initial_toggle_state
        self._flip_on_count_tap = flip_on_count_tap
        self._slot_deselected_batches = set(slot_deselected_before_batches or ())
        self._forge_batch_seen = 0
        self._forge_confirm_popup_override = forge_confirm_popup
        self._forge_confirm_popup_active = ""
        self._forge_result_title = forge_result_title
        self._forge_result_active = False
        self._forge_result_confirm_btn = forge_result_confirm_btn
        self._last_mat_cost_read: int | None = None
        self._last_gold_cost_read: int | None = None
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
        if xy == cr.CONVERSION_COORDS["result_lock_btn"]:
            if self._flip_on_lock_tap:
                self._locked_current = True
        elif label.startswith("conversion_confirm:"):
            self._locked_current = False
        elif xy == cr.FORGE_COORDS["craft_count_10_btn"]:
            if self._flip_on_count_tap:
                self._toggle_state = "10"
        elif xy == cr.FORGE_COORDS["craft_count_1_btn"]:
            if self._flip_on_count_tap:
                self._toggle_state = "1"
        elif label.startswith("slot_reselect:"):
            if self._toggle_state == "unknown":
                self._toggle_state = "1"
        elif label.startswith("forge_craft_"):
            if self._forge_confirm_popup_override is not None:
                self._forge_confirm_popup_active = self._forge_confirm_popup_override
            else:
                cnt_s = "10" if label.startswith("forge_craft_10:") else "1"
                mc = self._last_mat_cost_read or (400 if cnt_s == "10" else 40)
                gc = self._last_gold_cost_read or (210_000 if cnt_s == "10" else 21_000)
                if cnt_s == "10":
                    self._forge_confirm_popup_active = (
                        f"制作装备10次\n要消耗下列制作材料，制作装备10次吗？\n{mc} 制作10次\n取消 {gc:,} 制作"
                    )
                else:
                    self._forge_confirm_popup_active = (
                        f"制作装备\n要消耗下列制作材料，制作装备吗？\n{mc}\n取消 {gc:,} 制作"
                    )
            self._forge_result_active = False
        elif label.startswith("forge_confirm_"):
            self._forge_confirm_popup_active = ""
            self._forge_result_active = True
        elif label.startswith("forge_close_"):
            self._forge_result_active = False
            self._forge_batch_seen += 1
            if (self._forge_batch_seen + 1) in self._slot_deselected_batches:
                self._toggle_state = "unknown"

    def read_header_text(self, mode: str) -> str:
        return self.forge_header if mode == "forge" else self.conversion_header

    def read_right_title_text(self, mode: str) -> str:
        val = self.forge_right_title if mode == "forge" else self.conversion_right_title
        return "" if val is None else val

    def read_popup_guard_text(self, mode: str) -> str:
        return self.popup_guard_text

    def read_forge_count_toggle_crops(self) -> tuple[Any, Any]:
        if self._toggle_state == "1":
            return _make_bgr_crop(TOGGLE_WHITE_PX), _make_bgr_crop(TOGGLE_DARK_PX)
        if self._toggle_state == "10":
            return _make_bgr_crop(TOGGLE_DARK_PX), _make_bgr_crop(TOGGLE_WHITE_PX)
        return _make_bgr_crop(TOGGLE_DARK_PX), _make_bgr_crop(TOGGLE_DARK_PX)

    def read_gold_text(self, mode: str) -> str:
        idx = min(self._gold_idx, len(self._gold_texts) - 1)
        self._gold_idx += 1
        return self._gold_texts[idx]

    def read_forge_mat_text(self) -> str:
        idx = min(self._mat_idx, len(self._mat_texts) - 1)
        self._mat_idx += 1
        txt = self._mat_texts[idx]
        _, cost = cr.parse_resource_ratio(txt)
        self._last_mat_cost_read = cost
        return txt

    def read_forge_gold_cost_text(self) -> str:
        if not self._forge_gold_cost_texts:
            self._last_gold_cost_read = None
            return ""
        idx = min(self._forge_gold_cost_idx, len(self._forge_gold_cost_texts) - 1)
        self._forge_gold_cost_idx += 1
        txt = self._forge_gold_cost_texts[idx]
        self._last_gold_cost_read = cr.parse_resource_amount(txt)
        return txt

    def read_forge_confirm_popup_text(self) -> str:
        return self._forge_confirm_popup_active

    def read_forge_result_title_text(self) -> str:
        return self._forge_result_title if self._forge_result_active else ""

    def read_forge_result_confirm_btn_text(self) -> str:
        return self._forge_result_confirm_btn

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


class FakeGridForgeDriver(FakeCraftDriver):
    """提供 8.8 4+4+2 网格结构化卡片读取接口的 Mock 驱动。"""

    def read_forge_grid_cards(self, count: int) -> list[dict[str, Any]]:
        assert self._forge_grid_cards is not None
        return list(self._forge_grid_cards[:count])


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

    def test_09_forge_batch_10_records_needs_lock_and_never_deletes_or_blind_locks(self) -> None:
        cards = [
            GOOD_EPIC_SPEED_WEAPON,   # 绿灯+赌速 -> needs_lock_followup
            GOOD_HEROIC_3SPD_WEAPON,  # 紫武 3 速赌速 -> needs_lock_followup
            *[JUNK_EPIC_FLAT_WEAPON for _ in range(8)],  # 8 件废胚 -> 严禁删装仅记审计
        ]
        drv = FakeCraftDriver(
            gold_texts=["90,000,000"],
            mat_texts=["8,000 / 400"],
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
            self.assertEqual(rep["needs_lock_count"], 2)
            self.assertEqual(rep["junk_audit_count"], 8)
            self.assertEqual(rep["followup_workflow"], "capture -> lock --auto-i8 -> clean-bag")
            self.assertFalse(rep["auto_delete_junk"])
            for g in rep["needs_lock_items"]:
                self.assertFalse(g["locked_confirmed"])
                self.assertTrue(g["needs_lock"])
                self.assertEqual(g["disposition"], "needs_lock_followup")
            for j in rep["junk_audit_items"]:
                self.assertFalse(j["locked_confirmed"])
                self.assertEqual(j["disposition"], "audit_only_no_delete")
            # 8.8 10 连结果页不支持单格上锁 -> 绝不点击旧猜测锁坐标 (356,168) / 整理 (1101,572) / 重新制作 (750,654) / 旧关闭 (1140,660)
            forbidden_xy = {(356, 168), (1101, 572), (750, 654), (1140, 660)}
            for xy, _ in drv.taps:
                self.assertNotIn(xy, forbidden_xy)
            self.assertIn(((484, 654), "forge_close_b1"), drv.taps)
            # 确认审计 JSON + MD 完整落盘且含后续锁定指引
            with open(os.path.join(td, "craft_audit.json"), encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["junk_audit_count"], 8)
            self.assertEqual(saved["needs_lock_count"], 2)
            with open(os.path.join(td, "craft_audit.md"), encoding="utf-8") as fh:
                md_txt = fh.read()
            self.assertIn("capture -> lock --auto-i8 -> clean-bag", md_txt)
            self.assertEqual(len(progress), 1)
            self.assertEqual(progress[0]["event"], "batch_completed")

    def test_10_coords_contain_no_sell_extract_organize_recraft_or_forge_lock_buttons(self) -> None:
        for table in (cr.FORGE_COORDS, cr.CONVERSION_COORDS):
            for key in table:
                low = key.lower()
                self.assertNotIn("sell", low)
                self.assertNotIn("extract", low)
                self.assertNotIn("delete", low)
                self.assertNotIn("organize", low)
                self.assertNotIn("recraft", low)
        # 8.8 敲铁结果页不再保留任何猜测锁按钮坐标
        self.assertNotIn("result_lock_btn", cr.FORGE_COORDS)
        self.assertNotIn("result_lock_icon_roi", cr.FORGE_COORDS)

    def test_11_conversion_auto_lock_unknown_pixel_fails_closed_and_persists_audit(self) -> None:
        drv = FakeCraftDriver(
            gem_texts=["6 / 1"],
            gold_texts=["90,000,000"],
            conversion_results=[GOOD_CONVERSION_SPEED_BOOTS],
            lock_crop_before=_make_bgr_crop(DARK_PX),
        )
        with tempfile.TemporaryDirectory() as td:
            sm = cr.CraftStateMachine(
                mode="conversion",
                driver=drv,
                dry_run=False,
                set_name="PenetrationSet",
                slot="boots",
                main_stat="Speed",
                max_count=1,
                auto_lock_good=True,
                out_dir=td,
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "LOCK_STATE_UNKNOWN")
            self.assertEqual(len([t for t in drv.taps if t[0] == cr.CONVERSION_COORDS["result_lock_btn"]]), 0)
            # P1-4：上锁异常前当格审计记录已写入并落盘
            with open(os.path.join(td, "craft_audit.json"), encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["crafted_count"], 1)
            self.assertEqual(saved["needs_lock_count"], 1)
            self.assertEqual(saved["crafted_items"][0]["disposition"], "lock_failed_needs_manual_lock")

    def test_12_conversion_auto_lock_poll_failure_fails_closed_and_persists_audit(self) -> None:
        drv = FakeCraftDriver(
            gem_texts=["6 / 1"],
            gold_texts=["90,000,000"],
            conversion_results=[GOOD_CONVERSION_SPEED_BOOTS],
            flip_on_lock_tap=False,
        )
        with tempfile.TemporaryDirectory() as td:
            sm = cr.CraftStateMachine(
                mode="conversion",
                driver=drv,
                dry_run=False,
                set_name="PenetrationSet",
                slot="boots",
                main_stat="Speed",
                max_count=1,
                auto_lock_good=True,
                out_dir=td,
                poll_interval_s=0.0,
                max_verify_polls=3,
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "LOCK_VERIFY_FAILED")
            with open(os.path.join(td, "craft_audit.json"), encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["crafted_count"], 1)
            self.assertEqual(saved["needs_lock_count"], 1)

    def test_13_forge_max_crafts_mixed_batch_cap(self) -> None:
        # max_crafts=12, batch_10=True -> 1 次 10 连(分母 400) + 2 次单敲(分母 40) = 精确 12 件
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["10,000 / 400", "9,600 / 40", "9,560 / 40"],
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
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["batches_executed"], 3)
        self.assertEqual(rep["crafted_count"], 12)

    def test_14_forge_auto_lock_disabled(self) -> None:
        drv = FakeCraftDriver(
            gold_texts=["100,000,000"],
            mat_texts=["10,000 / 40"],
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
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["locked_good_count"], 1)
        self.assertEqual(rep["needs_lock_count"], 1)
        self.assertFalse(rep["locked_good_items"][0]["locked_confirmed"])
        self.assertEqual(rep["locked_good_items"][0]["disposition"], "good_lock_disabled")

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
            self.assertEqual(rep1["plan"]["est_total_mat_cost"], 400)
            self.assertEqual(rep1["plan"]["est_total_gold_cost"], 210_000)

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

        # Lv85 Origin 8.8 单次默认成本参考（左三与鞋子 40 材料 / 21,000 金币；项链/戒指 55 材料 / 27,000 金币）
        for same_cost_slot in ("Weapon", "Helmet", "Armor", "Boots"):
            self.assertEqual(cr.FORGE_UNIT_COST[same_cost_slot], {"mat": 40, "gold": 21_000})
        for accessory_slot in ("Necklace", "Ring"):
            self.assertEqual(cr.FORGE_UNIT_COST[accessory_slot], {"mat": 55, "gold": 27_000})

        # 验证执行时先切讨伐 -> 选部位 -> 选制作次数(10) -> 点绿色制作(1167,670) -> 点二次确认制作(780,532) -> 点结果页确认(484,654)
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
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv.taps[0], (cr.FORGE_COORDS["hunt_tabs"]["wyvern"], "hunt:wyvern"))
        self.assertEqual(drv.taps[1], (cr.FORGE_COORDS["slot_tabs"]["Weapon"], "slot:Weapon"))
        self.assertEqual(drv.taps[2], (cr.FORGE_COORDS["craft_count_10_btn"], "forge_count_10:b1"))
        self.assertEqual(drv.taps[3], ((1167, 670), "forge_craft_10:b1"))
        self.assertEqual(drv.taps[4], ((780, 532), "forge_confirm_10:b1"))
        self.assertEqual(drv.taps[5], ((484, 654), "forge_close_b1"))

    def test_28_mat_ratio_parse_and_live_ocr_cost_override(self) -> None:
        # 材料比值解析（含千分位逗号、半角/全角斜杠）
        self.assertEqual(cr.parse_resource_ratio("143,390/40"), (143390, 40))
        self.assertEqual(cr.parse_resource_ratio("143,390 / 400"), (143390, 400))
        self.assertEqual(cr.parse_resource_ratio("143,390／40"), (143390, 40))
        self.assertEqual(cr.parse_resource_ratio("5,000"), (5000, None))
        self.assertEqual(cr.parse_resource_ratio("---"), (None, None))

        # 实屏 OCR 成本覆盖：10 连读到合理 10x 分母与金币（如 400 / 210,000）直接使用
        eff_m1, eff_g1 = cr.validate_and_resolve_batch_cost(
            batch_count=10,
            default_unit_mat=40,
            default_unit_gold=21_000,
            ocr_mat_cost=400,
            ocr_gold_cost=210_000,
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
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve")
        self.assertEqual(rep["stop_reason"], "GOLD_RESERVE_REACHED")
        self.assertEqual(rep["resource_snapshots"][0]["effective_gold_cost"], 700_000)
        self.assertEqual(rep["resource_snapshots"][0]["effective_mat_cost"], 420)
        self.assertEqual(rep["batches_executed"], 0)

    def test_29_fail_closed_batch_10_ocr_errors_always_keep_never_junk(self) -> None:
        # 10 连结果中混入 8 种 OCR 异常件 + 2 件 100% 明确低分无速非稀缺废胚：
        # 8 件异常件全部 Fail-Closed 写入 needs_lock_items 强保留且不中断扫描，仅 2 件废胚进入 junk_audit_items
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
        self.assertEqual(rep["needs_lock_count"], 8)
        self.assertEqual(rep["junk_audit_count"], 2)
        self.assertFalse(rep["auto_delete_junk"])
        for fc in rep["fail_closed_locked_items"]:
            self.assertTrue(fc["needs_lock"])
            self.assertEqual(fc["disposition"], "needs_lock_followup")
            self.assertTrue(len(fc["lock_reasons"]) >= 1)
        self.assertIn("ocr_parse_failed", rep["crafted_items"][0]["lock_reasons"])
        self.assertIn("insufficient_stats", rep["crafted_items"][2]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][3]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][4]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][5]["lock_reasons"])
        self.assertIn("unknown_set", rep["crafted_items"][6]["lock_reasons"])
        self.assertIn("unknown_set", rep["crafted_items"][7]["lock_reasons"])

    def test_30_fail_closed_keeps_yellow_3spd_i8_scarce_and_any_speed_sub(self) -> None:
        # 语义强保留覆盖：黄灯 / 紫红>=3速（即便 gear_eval 判红灯）/ I8 边界件 / 稀缺套 / 2速含速件
        # 仅 100% 明确低分无速非稀缺废胚进入 junk_audit_items
        cards = [
            GOOD_EPIC_SPEED_WEAPON,          # 0: 绿灯/赌速 -> needs_lock
            YELLOW_WATCHLIST_EPIC_WEAPON,    # 1: 黄灯观望 -> needs_lock
            HEROIC_I8_GREEN_WEAPON,          # 2: 紫+0 I8 边界件 -> needs_lock (i8_boundary)
            ENDGAME_HEROIC_3SPD_ARMOR,       # 3: 大后期紫甲 3 速（gear_eval=❌ 但紫>=3速）-> needs_lock
            EPIC_FLAT_MAIN_3SPD_RING,        # 4: 红固值主属戒 3 速（gear_eval=❌ 但红>=3速）-> needs_lock
            SCARCE_LOW_SCORE_BOOTS,          # 5: 穿透套稀缺低分 -> needs_lock (scarce_set_protect)
            JUNK_WITH_2SPD_WEAPON,           # 6: 2 速低分（含速非无速）-> needs_lock (has_speed_substat)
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
        self.assertEqual(rep["needs_lock_count"], 7)
        self.assertEqual(rep["junk_audit_count"], 3)
        # 逐项验证强保留归因
        for idx in range(7):
            self.assertTrue(rep["crafted_items"][idx]["needs_lock"], f"slot {idx} 必须强保留")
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

    def test_32_p0_1_toggle_idempotency_and_failure_fails_closed(self) -> None:
        # 1. 白底亮像素幂等检测单元验证（对齐 02_weapon_x1 与 03_weapon_x10 实屏均值）
        st_1 = cr.detect_craft_count_toggle_state(
            _make_bgr_crop((245, 245, 245)),
            _make_bgr_crop((28, 21, 17)),
        )
        st_10 = cr.detect_craft_count_toggle_state(
            _make_bgr_crop((21, 14, 10)),
            _make_bgr_crop((228, 228, 228)),
        )
        st_unk = cr.detect_craft_count_toggle_state(
            _make_bgr_crop((20, 20, 20)),
            _make_bgr_crop((20, 20, 20)),
        )
        self.assertEqual(st_1["state"], "1")
        self.assertEqual(st_10["state"], "10")
        self.assertEqual(st_unk["state"], "unknown")

        # 2. 已处于 10 连白底高亮态时（如 09_after_confirm_close.png）幂等跳过切换，0 次重复点击 [10]
        drv_idem = FakeCraftDriver(
            initial_toggle_state="10",
            gold_texts=["100,000,000"],
            mat_texts=["142,990/400"],
            forge_gold_cost_texts=["210,000"],
            forge_cards=[JUNK_EPIC_FLAT_WEAPON],
        )
        sm_idem = cr.CraftStateMachine(
            mode="forge",
            driver=drv_idem,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep_idem = sm_idem.run()
        self.assertEqual(rep_idem["status"], "completed")
        self.assertTrue(rep_idem["resource_snapshots"][0]["toggle_idempotent_skip"])
        count_taps = [
            t for t in drv_idem.taps
            if t[0] in (cr.FORGE_COORDS["craft_count_1_btn"], cr.FORGE_COORDS["craft_count_10_btn"])
        ]
        self.assertEqual(len(count_taps), 0)

        # 3. 切换 [10] 后像素未翻转 -> 立即抛 COUNT_TOGGLE_FAILED，0 次点击制作按钮
        drv_fail = FakeCraftDriver(
            initial_toggle_state="1",
            flip_on_count_tap=False,
            gold_texts=["100,000,000"],
            mat_texts=["143,390/40"],
        )
        sm_fail = cr.CraftStateMachine(
            mode="forge",
            driver=drv_fail,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx:
            sm_fail.run()
        self.assertEqual(ctx.exception.code, "COUNT_TOGGLE_FAILED")
        self.assertEqual(len([t for t in drv_fail.taps if t[0] == cr.FORGE_COORDS["craft_btn"]]), 0)

    def test_33_p0_1_p1_1_no_silent_x10_scaling_and_right3_cost_validation(self) -> None:
        # 彻底废除静默 x10 放缩：10 连时读到 1x 分母 40 必须立即熔断 COST_SCALE_MISMATCH
        with self.assertRaises(cr.CraftSafetyError) as ctx1:
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=40,
                default_unit_gold=21_000,
                ocr_mat_cost=40,
                ocr_gold_cost=210_000,
            )
        self.assertEqual(ctx1.exception.code, "COST_SCALE_MISMATCH")

        # 单敲时读到 10x 分母 400 必须立即熔断 COST_SCALE_MISMATCH
        with self.assertRaises(cr.CraftSafetyError) as ctx2:
            cr.validate_and_resolve_batch_cost(
                batch_count=1,
                default_unit_mat=40,
                default_unit_gold=21_000,
                ocr_mat_cost=400,
                ocr_gold_cost=21_000,
            )
        self.assertEqual(ctx2.exception.code, "COST_SCALE_MISMATCH")

        # 缺少 /分母 必须立即熔断
        with self.assertRaises(cr.CraftSafetyError) as ctx3:
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=40,
                default_unit_gold=21_000,
                ocr_mat_cost=None,
                ocr_gold_cost=210_000,
                require_mat_denominator=True,
            )
        self.assertEqual(ctx3.exception.code, "COST_SCALE_MISMATCH")

        # 10 连时读到 1x 金币 21,000 必须立即熔断
        with self.assertRaises(cr.CraftSafetyError) as ctx4:
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=40,
                default_unit_gold=21_000,
                ocr_mat_cost=400,
                ocr_gold_cost=21_000,
            )
        self.assertEqual(ctx4.exception.code, "COST_SCALE_MISMATCH")

        # P1-1：项链/戒指 10 连（Origin 8.8 默认 55材料/27,000金币）带工坊折扣实屏 380 材料 / 270,000 金币 -> 直接采用不误 x10 膨胀
        eff_m, eff_g = cr.validate_and_resolve_batch_cost(
            batch_count=10,
            default_unit_mat=55,
            default_unit_gold=27_000,
            ocr_mat_cost=380,
            ocr_gold_cost=270_000,
        )
        self.assertEqual((eff_m, eff_g), (380, 270_000))

        # 端到端状态机：10 连实屏材料分母仍停在 143,390/40 -> 立即熔断 COST_SCALE_MISMATCH，0 次点击制作
        drv = FakeCraftDriver(
            initial_toggle_state="10",
            gold_texts=["100,000,000"],
            mat_texts=["143,390/40"],
            forge_gold_cost_texts=["210,000"],
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=2,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx5:
            sm.run()
        self.assertEqual(ctx5.exception.code, "COST_SCALE_MISMATCH")
        self.assertEqual(len([t for t in drv.taps if t[0] == cr.FORGE_COORDS["craft_btn"]]), 0)

    def test_34_p0_2_confirm_popup_result_poll_and_close_whitelist_guards(self) -> None:
        # 1. 二次确认弹窗异常（禁词 / 材料数不符 / 缺10次）-> 必点取消(484,532)且绝不点确认制作(780,532)
        for bad_popup in (
            "制作装备10次 400 210,000 整理 出售",
            "制作装备10次 400 210,000 消耗 天空石",
            "制作装备10次 800 210,000 制作",
            "制作装备 400 210,000 制作",
            "",
        ):
            drv = FakeCraftDriver(
                initial_toggle_state="10",
                gold_texts=["100,000,000"],
                mat_texts=["143,390/400"],
                forge_gold_cost_texts=["210,000"],
                forge_confirm_popup=bad_popup,
            )
            sm = cr.CraftStateMachine(
                mode="forge",
                driver=drv,
                dry_run=False,
                hunt="wyvern",
                slot="weapon",
                batch_10=True,
                max_crafts=10,
                poll_interval_s=0.0,
                max_verify_polls=2,
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "FORGE_CONFIRM_POPUP_FAILED")
            self.assertIn(((484, 532), "forge_popup_cancel:b1"), drv.taps)
            self.assertEqual(
                len([t for t in drv.taps if t[0] == cr.FORGE_COORDS["confirm_popup_craft_btn"]]),
                0,
            )

        # 2. 轮询等待「制作完毕 (640,114)」超时 -> 抛 RESULT_PAGE_TIMEOUT，严禁盲点关闭
        drv_to = FakeCraftDriver(
            initial_toggle_state="10",
            gold_texts=["100,000,000"],
            mat_texts=["143,390/400"],
            forge_gold_cost_texts=["210,000"],
            forge_result_title="加载中...",
        )
        sm_to = cr.CraftStateMachine(
            mode="forge",
            driver=drv_to,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=2,
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx_to:
            sm_to.run()
        self.assertEqual(ctx_to.exception.code, "RESULT_PAGE_TIMEOUT")
        self.assertEqual(len([t for t in drv_to.taps if t[0] == cr.FORGE_COORDS["result_confirm_btn"]]), 0)

        # 3. 关闭按钮白名单校验：含「重新制作/整理/出售/萃取」或缺「确认」-> 抛 RESULT_CONFIRM_GUARD_FAILED，0 次点击关闭
        for bad_btn in ("重新制作", "整理", "确认 整理", "确认 出售", "萃取", ""):
            drv_btn = FakeCraftDriver(
                initial_toggle_state="10",
                gold_texts=["100,000,000"],
                mat_texts=["143,390/400"],
                forge_gold_cost_texts=["210,000"],
                forge_cards=[JUNK_EPIC_FLAT_WEAPON],
                forge_result_confirm_btn=bad_btn,
            )
            sm_btn = cr.CraftStateMachine(
                mode="forge",
                driver=drv_btn,
                dry_run=False,
                hunt="wyvern",
                slot="weapon",
                batch_10=True,
                max_crafts=10,
                poll_interval_s=0.0,
                max_verify_polls=2,
            )
            with self.assertRaises(cr.CraftSafetyError) as ctx_btn:
                sm_btn.run()
            self.assertEqual(ctx_btn.exception.code, "RESULT_CONFIRM_GUARD_FAILED")
            self.assertEqual(len([t for t in drv_btn.taps if t[0] == cr.FORGE_COORDS["result_confirm_btn"]]), 0)

    def test_35_p0_2_grid_4x4x2_border_rank_and_union_safety_eval(self) -> None:
        # 1. 复现 06_actual_10x_result.png 全部 10 格实测 BGR 左边框颜色识别（OpenCV BGR 顺序）
        real_borders = [
            ((97, 81, 64), "Rare"),
            ((86, 54, 118), "Heroic"),
            ((101, 69, 42), "Rare"),
            ((40, 50, 88), "Epic"),
            ((83, 57, 118), "Heroic"),
            ((90, 57, 29), "Rare"),
            ((46, 59, 101), "Epic"),
            ((77, 38, 99), "Heroic"),
            ((77, 38, 99), "Heroic"),
            ((100, 67, 39), "Rare"),
            ((20, 20, 20), "Unknown"),
        ]
        for bgr, expected_rank in real_borders:
            self.assertEqual(cr.detect_card_rank_from_border_crop(_make_bgr_crop(bgr)), expected_rank)

        # 2. 8.8 4+4+2 网格解析（模拟 06_actual_10x_result.png 10 件龙武产出，未知具体套装图标按双足飞龙3套并集最保守评估）
        grid_cards: list[dict[str, Any]] = [
            # 0: 蓝武 ES=15 无速 -> junk
            {"source": "grid_88", "rank": "Rare", "official_es": 15, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "CriticalHitChancePercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.95},
            # 1: 紫武 ES=19 固血无速 -> junk
            {"source": "grid_88", "rank": "Heroic", "official_es": 19, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 7}, {"type": "Health", "value": 189}],
             "set": "", "ocr_confidence": 0.95},
            # 2: 蓝武 ES=16 无速 -> junk
            {"source": "grid_88", "rank": "Rare", "official_es": 16, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "AttackPercent", "value": 5}, {"type": "CriticalHitChancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.95},
            # 3: 红武 ES=28 -> needs_lock
            {"source": "grid_88", "rank": "Epic", "official_es": 28, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "CriticalHitDamagePercent", "value": 6}, {"type": "HealthPercent", "value": 8},
                          {"type": "Health", "value": 196}, {"type": "CriticalHitChancePercent", "value": 3}],
             "set": "", "ocr_confidence": 0.95},
            # 4: 紫武 ES=24 + 3速 -> needs_lock
            {"source": "grid_88", "rank": "Heroic", "official_es": 24, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "EffectResistancePercent", "value": 7}, {"type": "Speed", "value": 3}, {"type": "EffectivenessPercent", "value": 7}],
             "set": "", "ocr_confidence": 0.95},
            # 5: 蓝武 ES=18 无速 -> junk
            {"source": "grid_88", "rank": "Rare", "official_es": 18, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "HealthPercent", "value": 7}, {"type": "EffectivenessPercent", "value": 7}],
             "set": "", "ocr_confidence": 0.95},
            # 6: 红武 ES=25 -> needs_lock
            {"source": "grid_88", "rank": "Epic", "official_es": 25, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "EffectResistancePercent", "value": 8}, {"type": "CriticalHitChancePercent", "value": 3},
                          {"type": "Health", "value": 161}, {"type": "CriticalHitDamagePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.95},
            # 7: 紫武 ES=18 + 2速 -> needs_lock (has_speed_substat)
            {"source": "grid_88", "rank": "Heroic", "official_es": 18, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "Health", "value": 165}, {"type": "CriticalHitChancePercent", "value": 4}, {"type": "Speed", "value": 2}],
             "set": "", "ocr_confidence": 0.95},
            # 8: 紫武 ES=21 -> needs_lock (official_es_ge_21_protect)
            {"source": "grid_88", "rank": "Heroic", "official_es": 21, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "Health", "value": 173}, {"type": "EffectivenessPercent", "value": 7}, {"type": "EffectResistancePercent", "value": 6}],
             "set": "", "ocr_confidence": 0.95},
            # 9: 低置信度网格卡 -> needs_lock (low_ocr_confidence)
            {"source": "grid_88", "rank": "Rare", "official_es": 18, "main": {"type": "Attack", "value": 100},
             "substats": [{"type": "CriticalHitChancePercent", "value": 5}, {"type": "EffectResistancePercent", "value": 6}],
             "set": "", "ocr_confidence": 0.50},
        ]
        drv = FakeGridForgeDriver(
            initial_toggle_state="10",
            gold_texts=["637,289,481"],
            mat_texts=["143,390/400"],
            forge_gold_cost_texts=["210,000"],
            forge_grid_cards=grid_cards,
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["crafted_count"], 10)
        self.assertEqual(rep["needs_lock_count"], 6)
        self.assertEqual(rep["junk_audit_count"], 4)
        self.assertEqual(rep["followup_workflow"], "capture -> lock --auto-i8 -> clean-bag")
        # 4+4+2 网格直接单帧解析，绝不点网格单格或猜测锁坐标
        for idx in (3, 4, 6, 7, 8, 9):
            self.assertTrue(rep["crafted_items"][idx]["needs_lock"], f"grid slot {idx} 必须强保留")
        self.assertEqual([t[0] for t in drv.taps], [
            cr.FORGE_COORDS["hunt_tabs"]["wyvern"],
            cr.FORGE_COORDS["slot_tabs"]["Weapon"],
            cr.FORGE_COORDS["craft_btn"],
            cr.FORGE_COORDS["confirm_popup_craft_btn"],
            cr.FORGE_COORDS["result_confirm_btn"],
        ])

    def test_36_p0_3_dropped_percent_and_extra_stat_never_junk(self) -> None:
        # 1. OCR 漏 `%` 的 8%/8%/8% 极品红装 -> 命中固定攻/血/防下限(25/120/20) -> low_ocr_confidence 强保留，绝不落入 junk
        p_drop = cr.parse_crafted_gear_card_safe(DROPPED_PERCENT_GOD_EPIC_WEAPON, default_slot="Weapon")
        self.assertFalse(p_drop["ok"])
        self.assertIn("low_ocr_confidence", p_drop["fail_reasons"])

        # 2. 多余词条（1 主 + 5 副 = 6 条）-> 严禁静默截断末尾速度 5，标 low_ocr_confidence 且完整保留全部 5 条副词条
        p_extra = cr.parse_crafted_gear_card_safe(EXTRA_STAT_EPIC_WEAPON, default_slot="Weapon")
        self.assertFalse(p_extra["ok"])
        self.assertIn("low_ocr_confidence", p_extra["fail_reasons"])
        self.assertEqual(len(p_extra["piece"]["substats"]), 5)
        self.assertEqual(p_extra["piece"]["substats"][-1], {"type": "Speed", "value": 5})

        # 3. 百分比下限收紧：攻击力 1% / 暴击率 1% -> low_ocr_confidence
        low_pct_card = "传说 武器 Lv.85\n攻击力 100\n攻击力 1%\n生命值 6%\n防御力 6%\n暴击率 1%\n速度套装"
        p_low_pct = cr.parse_crafted_gear_card_safe(low_pct_card, default_slot="Weapon")
        self.assertFalse(p_low_pct["ok"])
        self.assertIn("low_ocr_confidence", p_low_pct["fail_reasons"])

        # 4. 端到端 10 连确认：漏 `%` 与多余词条均进入 needs_lock_items，绝不进入 junk_audit_items
        cards = [
            DROPPED_PERCENT_GOD_EPIC_WEAPON,
            EXTRA_STAT_EPIC_WEAPON,
            *[JUNK_EPIC_FLAT_WEAPON for _ in range(8)],
        ]
        drv = FakeCraftDriver(
            initial_toggle_state="10",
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
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=2,
        )
        rep = sm.run()
        self.assertEqual(rep["fail_closed_locked_count"], 2)
        self.assertEqual(rep["needs_lock_count"], 2)
        self.assertEqual(rep["junk_audit_count"], 8)

    def test_37_p1_2_p1_3_p1_4_keywords_rois_slot_reselect_and_ocr_exception_zero_conf(self) -> None:
        from unittest.mock import patch

        # P1-2：扩展跨日/背包满/网络异常关键词与 popup_guard_roi 右界 <= 900
        self.assertLessEqual(cr.FORGE_COORDS["popup_guard_roi"][2], 900)
        self.assertLessEqual(cr.CONVERSION_COORDS["popup_guard_roi"][2], 900)
        for kw in ("日期已变更", "已重置", "出席", "签到", "装备背包已满", "背包已满", "持有上限", "空间不足", "网络不稳定", "超时"):
            ok, missing = cr.verify_forge_page_header("钢铁工坊", "制作装备 【双足飞龙】", popup_text=f"提示：{kw}")
            self.assertFalse(ok, f"关键词 {kw} 必须触发拦截")
            self.assertTrue(any("跨日/异常弹窗" in m for m in missing))

        # P1-3：craft_gold_cost_roi 左界 >= 990 且 gold_roi 纯数字区 x=722..850
        self.assertGreaterEqual(cr.FORGE_COORDS["craft_gold_cost_roi"][0], 990)
        self.assertGreaterEqual(cr.FORGE_COORDS["gold_roi"][0], 722)
        self.assertLessEqual(cr.FORGE_COORDS["gold_roi"][2], 850)

        # P1-3：多批循环中第 2 批部位意外失焦（toggle=unknown）-> 自动幂等重选部位并成功完成 20 连
        drv_re = FakeCraftDriver(
            initial_toggle_state="10",
            slot_deselected_before_batches={2},
            gold_texts=["100,000,000", "99,790,000"],
            mat_texts=["143,390/400", "142,990/400"],
            forge_gold_cost_texts=["210,000", "210,000"],
            forge_cards=[JUNK_EPIC_FLAT_WEAPON],
        )
        sm_re = cr.CraftStateMachine(
            mode="forge",
            driver=drv_re,
            dry_run=False,
            hunt="wyvern",
            slot="weapon",
            batch_10=True,
            max_crafts=20,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep_re = sm_re.run()
        self.assertEqual(rep_re["status"], "completed")
        self.assertEqual(rep_re["batches_executed"], 2)
        self.assertTrue(rep_re["resource_snapshots"][1]["slot_reselected"])
        self.assertIn((cr.FORGE_COORDS["slot_tabs"]["Weapon"], "slot_reselect:Weapon:b2"), drv_re.taps)

        # P1-4：_ocr_full_with_confidence 捕异常时显式返回 0.0（严禁返回 None 绕过 MIN_CARD_OCR_CONFIDENCE）
        class _BoomTs:
            def detect_and_ocr(self, crop: Any) -> list[Any]:
                raise RuntimeError("onnx runtime boom")

        class _BoomOcrEngine:
            def _get_ts(self) -> Any:
                return _BoomTs()

            def ocr_full(self, img: Any, roi: Any) -> str:
                return JUNK_EPIC_FLAT_WEAPON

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
        with patch.object(cr.fd, "discover_adb_and_nemu", return_value=fake_disc):
            adb_drv = cr.AdbCraftDriver(capturer=_FakeCapturer(), shell=object(), ocr_engine=_BoomOcrEngine())
        txt, conf = adb_drv.read_forge_result_card_with_confidence()
        self.assertIn("命中套装", txt)
        self.assertEqual(conf, 0.0)
        parsed = cr.parse_crafted_gear_card_safe(txt, default_slot="Weapon", ocr_confidence=conf)
        self.assertFalse(parsed["ok"])
        self.assertIn("low_ocr_confidence", parsed["fail_reasons"])

    def test_38_p0_new_1_real_adb_read_forge_grid_cards_3tuple_and_unknown_guard(self) -> None:
        from unittest.mock import patch

        # 构造真实 1280x720 合成帧：写入 06_actual_10x_result.png 同款 10 格品质左边框与官方 17x17 图标模板
        icons = cr.bf.load_stat_icons()
        self.assertTrue(len(icons) >= 8, "必须加载官方 8 张属性图标模板")

        bg_px = (12, 16, 22)
        frame = [[bg_px for _ in range(1280)] for _ in range(720)]

        def _paint_rect(x1: int, y1: int, x2: int, y2: int, bgr: tuple[int, int, int]) -> None:
            for y in range(y1, y2):
                row = frame[y]
                for x in range(x1, x2):
                    row[x] = bgr

        def _paste_icon(x0: int, y0: int, icon_name: str) -> None:
            tpl = icons[icon_name]
            rows = tpl.tolist() if hasattr(tpl, "tolist") else tpl
            for dy, r in enumerate(rows):
                row = frame[y0 + dy]
                for dx, v in enumerate(r):
                    iv = int(v)
                    row[x0 + dx] = (iv, iv, iv)

        # 10 张卡边框：0 Rare(蓝), 1 Heroic(紫), 2 Rare(蓝), 3 Epic(红), 其余 Rare(蓝)
        border_bgs = [
            (97, 81, 64), (86, 54, 118), (101, 69, 42), (40, 50, 88), (83, 57, 118),
            (90, 57, 29), (46, 59, 101), (77, 38, 99), (77, 38, 99), (100, 67, 39),
        ]
        rects = cr.FORGE_COORDS["result_grid_10_rects"]
        for idx, (cx, cy, _cx2, _cy2) in enumerate(rects):
            _paint_rect(cx + 2, cy + 6, cx + 10, cy + 76, border_bgs[idx])
            # 槽位 0..8 贴真实主属性 Attack + 副属性图标；槽位 9 故意留空主/副图标测 UNKNOWN 拦截
            if idx < 9:
                _paste_icon(cx + 98, cy + 6, "Attack")
                _paste_icon(cx + 98, cy + 33, "Health")
                _paste_icon(cx + 172, cy + 33, "EffectResistance")
                _paste_icon(cx + 98, cy + 58, "Speed")
                _paste_icon(cx + 172, cy + 58, "CritChance")

        class _FakeGridOcr:
            def ocr_line(self, img: Any, roi: tuple[int, int, int, int]) -> str:
                x1, y1, x2, y2 = roi
                for cx, cy, cx2, cy2 in rects:
                    if cx <= x1 <= cx2 and cy <= y1 <= cy2:
                        if x1 >= cx + 190 and y1 <= cy + 10:
                            return "18"
                        if x1 >= cx + 110 and y1 <= cy + 10:
                            return "100"
                        if y1 < cy + 50:
                            return "6%" if x1 < cx + 180 else "7%"
                        return "3" if x1 < cx + 180 else "4%"
                return ""

        class _FakeCapturer:
            def snap(self) -> Any:
                return frame

        fake_disc = {
            "adb_path": "/mock/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {},
        }
        # 直接调用真实 AdbCraftDriver.read_forge_grid_cards(10) 与真实 bf.match_stat_icon（不 monkey-patch）
        with patch.object(cr.fd, "discover_adb_and_nemu", return_value=fake_disc):
            adb_drv = cr.AdbCraftDriver(capturer=_FakeCapturer(), shell=object(), ocr_engine=_FakeGridOcr())
        adb_drv.refresh_frame()
        cards = adb_drv.read_forge_grid_cards(10, slot="Weapon")
        self.assertEqual(len(cards), 10)
        self.assertEqual(cards[0]["rank"], "Rare")
        self.assertEqual(cards[1]["rank"], "Heroic")
        self.assertEqual(cards[3]["rank"], "Epic")
        self.assertEqual(cards[0]["official_es"], 18)
        self.assertEqual(cards[0]["main"], {"type": "Attack", "value": 100})
        self.assertEqual(
            cards[0]["substats"],
            [{"type": "HealthPercent", "value": 6}, {"type": "EffectResistancePercent", "value": 7}],
        )
        self.assertGreaterEqual(cards[0]["ocr_confidence"], 0.90)
        self.assertEqual(cards[0]["icon_anomalies"], [])

        # 槽位 9 无图标 -> UNKNOWN 必须拦截为 0.0 置信度且严禁把 "UNKNOWN" 写入 substats
        self.assertEqual(cards[9]["ocr_confidence"], 0.0)
        self.assertEqual(cards[9]["substats"], [])
        self.assertTrue(len(cards[9]["icon_anomalies"]) >= 1)

        # 右三部位（Boots）：槽位 9 主属性未匹配必须纳入 icon_scores 记 0.0 并写 main_icon_unmatched
        cards_boots = adb_drv.read_forge_grid_cards(10, slot="Boots")
        self.assertEqual(cards_boots[9]["ocr_confidence"], 0.0)
        self.assertTrue(any(a.startswith("main_icon_unmatched:") for a in cards_boots[9]["icon_anomalies"]))

        # 显式验证 bf.match_stat_icon 返回高 top_score 但低 margin 的 ("UNKNOWN", 0.91, 0.02) 时绝不放行
        with patch.object(cr.bf, "match_stat_icon", return_value=("UNKNOWN", 0.91, 0.02)):
            low_margin_cards = adb_drv.read_forge_grid_cards(1, slot="Boots")
        self.assertEqual(low_margin_cards[0]["ocr_confidence"], 0.0)
        self.assertEqual(low_margin_cards[0]["substats"], [])
        self.assertEqual(low_margin_cards[0]["main"]["type"], "Unknown")
        self.assertTrue(any("main_icon_unmatched:UNKNOWN" in a for a in low_margin_cards[0]["icon_anomalies"]))
        self.assertTrue(any("sub_0_icon_unmatched:UNKNOWN" in a for a in low_margin_cards[0]["icon_anomalies"]))

    def test_39_p0_new_2_p1_new_1_grid_fail_closed_edge_cases_and_short_grid_padding(self) -> None:
        # 覆盖 5 类边界用例：1) official_es=None; 2) UNKNOWN 副词条; 3) 右三未知/非法主属性; 4) conf=None; 5) 网格卡片数不足补占位
        edge_cards_boots: list[dict[str, Any]] = [
            # 0: official_es=None（缺失官分）-> ocr_parse_failed -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": None, "main": {"type": "Speed", "value": 9},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.96},
            # 1: official_es=0（非法官分）-> ocr_parse_failed -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": 0, "main": {"type": "Speed", "value": 9},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.96},
            # 2: UNKNOWN 副词条 -> ocr_parse_failed -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": 15, "main": {"type": "Speed", "value": 9},
             "substats": [{"type": "UNKNOWN", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.96},
            # 3: 右三未知主属性 UNKNOWN -> ocr_parse_failed -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": 15, "main": {"type": "UNKNOWN", "value": 9},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.96},
            # 4: 右三非法主属性（鞋子不合法 CriticalHitDamagePercent）-> ocr_parse_failed -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": 15, "main": {"type": "CriticalHitDamagePercent", "value": 12},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": 0.96},
            # 5: conf=None（缺失置信度）-> low_ocr_confidence -> needs_lock
            {"source": "grid_88", "rank": "Rare", "official_es": 15, "main": {"type": "Speed", "value": 9},
             "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
             "set": "", "ocr_confidence": None},
            # 故意只返回 6 张卡（少于 10 连预期 10 张）-> P1-NEW-1 须对槽位 6..9 补写 fail_closed_locked 占位
        ]
        drv = FakeGridForgeDriver(
            initial_toggle_state="10",
            gold_texts=["200,000,000"],
            mat_texts=["143,390/400"],
            forge_gold_cost_texts=["210,000"],
            forge_grid_cards=edge_cards_boots,
        )
        sm = cr.CraftStateMachine(
            mode="forge",
            driver=drv,
            dry_run=False,
            hunt="wyvern",
            slot="boots",
            batch_10=True,
            max_crafts=10,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["crafted_count"], 10)
        self.assertEqual(rep["junk_audit_count"], 0)
        self.assertEqual(rep["fail_closed_locked_count"], 10)
        self.assertEqual(rep["needs_lock_count"], 10)
        for idx, rec in enumerate(rep["crafted_items"]):
            self.assertTrue(rec["needs_lock"], f"slot {idx} 必须强保留且不得落入 junk")
            self.assertEqual(rec["tier"], "fail_closed_locked")
        self.assertIn("ocr_parse_failed", rep["crafted_items"][0]["lock_reasons"])
        self.assertIn("ocr_parse_failed", rep["crafted_items"][1]["lock_reasons"])
        self.assertIn("ocr_parse_failed", rep["crafted_items"][2]["lock_reasons"])
        self.assertIn("ocr_parse_failed", rep["crafted_items"][3]["lock_reasons"])
        self.assertIn("ocr_parse_failed", rep["crafted_items"][4]["lock_reasons"])
        self.assertIn("low_ocr_confidence", rep["crafted_items"][5]["lock_reasons"])
        self.assertTrue(any("返回数量不足" in w for w in rep["warnings"]))

        # P2 备忘回归：非数字 official_es 字符串不得在 fail_reasons 分支触发 float() 崩溃，且复用 parsed_es -> 0.0
        rec_bad_es = sm._evaluate_and_record_grid_card(
            {
                "source": "grid_88",
                "rank": "Rare",
                "official_es": "N/A",
                "main": {"type": "Speed", "value": 9},
                "substats": [{"type": "HealthPercent", "value": 4}, {"type": "EffectResistancePercent", "value": 4}],
                "set": "",
                "ocr_confidence": 0.96,
            },
            batch_index=99,
            slot_index=0,
            default_slot="Boots",
            hunt="wyvern",
        )
        self.assertEqual(rec_bad_es["es"], 0.0)
        self.assertTrue(rec_bad_es["needs_lock"])
        self.assertIn("ocr_parse_failed", rec_bad_es["lock_reasons"])

        # 实机动画超时放宽验证：max_verify_polls=None 时 _wait_for_forge_result_page 传 timeout >= 12.0
        from unittest.mock import patch

        seen_timeouts: list[float] = []

        def _fake_wait(pred: Any, *, timeout: float, **kwargs: Any) -> bool:
            seen_timeouts.append(timeout)
            return True

        sm_live = cr.CraftStateMachine(mode="forge", driver=drv, dry_run=False, hunt="wyvern", slot="weapon")
        with patch.object(cr.fd, "wait_until", side_effect=_fake_wait):
            sm_live._wait_for_forge_result_page(batch_index=1)
        self.assertEqual(seen_timeouts, [12.0])

    def test_40_origin88_right_side_forge_unit_costs_and_estimates(self) -> None:
        # 2026-12-11 Origin 8.8 实屏校准单价：Boots 40/21,000；Necklace & Ring 55/27,000
        self.assertEqual(cr.FORGE_UNIT_COST["Boots"], {"mat": 40, "gold": 21_000})
        self.assertEqual(cr.FORGE_UNIT_COST["Necklace"], {"mat": 55, "gold": 27_000})
        self.assertEqual(cr.FORGE_UNIT_COST["Ring"], {"mat": 55, "gold": 27_000})

        plan_boots = cr.estimate_forge_plan(hunt="wyvern", slot="boots", max_crafts=10, batch_10=True)
        self.assertEqual(plan_boots["est_total_mat_cost"], 400)
        self.assertEqual(plan_boots["est_total_gold_cost"], 210_000)

        for acc_slot in ("necklace", "ring"):
            plan_acc = cr.estimate_forge_plan(hunt="wyvern", slot=acc_slot, max_crafts=10, batch_10=True)
            self.assertEqual(plan_acc["est_total_mat_cost"], 550)
            self.assertEqual(plan_acc["est_total_gold_cost"], 270_000)

        # 实屏 10 连成本校验通过，1x 错位成本继续 Fail-Closed 拦截
        self.assertEqual(
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=cr.FORGE_UNIT_COST["Boots"]["mat"],
                default_unit_gold=cr.FORGE_UNIT_COST["Boots"]["gold"],
                ocr_mat_cost=400,
                ocr_gold_cost=210_000,
            ),
            (400, 210_000),
        )
        self.assertEqual(
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=cr.FORGE_UNIT_COST["Ring"]["mat"],
                default_unit_gold=cr.FORGE_UNIT_COST["Ring"]["gold"],
                ocr_mat_cost=550,
                ocr_gold_cost=270_000,
            ),
            (550, 270_000),
        )
        with self.assertRaises(cr.CraftSafetyError) as ctx_bad:
            cr.validate_and_resolve_batch_cost(
                batch_count=10,
                default_unit_mat=cr.FORGE_UNIT_COST["Ring"]["mat"],
                default_unit_gold=cr.FORGE_UNIT_COST["Ring"]["gold"],
                ocr_mat_cost=55,
                ocr_gold_cost=27_000,
            )
        self.assertEqual(ctx_bad.exception.code, "COST_SCALE_MISMATCH")


if __name__ == "__main__":
    unittest.main()
