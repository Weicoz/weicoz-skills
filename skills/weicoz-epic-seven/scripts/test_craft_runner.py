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
穿透套装
"""


class FakeCraftDriver:
    """可控离线敲铁/炼金 Mock 驱动。"""

    def __init__(
        self,
        *,
        forge_header: str = "钢铁工坊 | 制作装备",
        conversion_header: str = "炼金术师之塔 | 装备炼制",
        gold_texts: list[str] | None = None,
        mat_texts: list[str] | None = None,
        forge_cards: list[str] | None = None,
        gem_texts: list[str] | None = None,
        conversion_preview: str = "穿透套装 鞋子 速度 传说 70/70 品质 100%",
        conversion_confirm_popup: str = "确认装备炼制\n确定",
        conversion_results: list[str] | None = None,
        lock_crop_before: Any = None,
        lock_crop_after: Any = None,
        flip_on_lock_tap: bool = True,
    ) -> None:
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.env_verified: bool = False
        self.refresh_count: int = 0
        self.forge_header = forge_header
        self.conversion_header = conversion_header
        self._gold_texts = list(gold_texts if gold_texts is not None else ["80,000,000"])
        self._gold_idx = 0
        self._mat_texts = list(mat_texts if mat_texts is not None else ["5,000 / 420"])
        self._mat_idx = 0
        self._forge_cards = list(forge_cards or [JUNK_EPIC_FLAT_WEAPON])
        self._forge_card_idx = 0
        self._gem_texts = list(gem_texts if gem_texts is not None else ["6 / 1"])
        self._gem_idx = 0
        self.conversion_preview = conversion_preview
        self.conversion_confirm_popup = conversion_confirm_popup
        self._conv_results = list(conversion_results or [GOOD_CONVERSION_SPEED_BOOTS])
        self._conv_res_idx = 0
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

    def read_gold_text(self, mode: str) -> str:
        idx = min(self._gold_idx, len(self._gold_texts) - 1)
        self._gold_idx += 1
        return self._gold_texts[idx]

    def read_forge_mat_text(self) -> str:
        idx = min(self._mat_idx, len(self._mat_texts) - 1)
        self._mat_idx += 1
        return self._mat_texts[idx]

    def read_forge_result_card_text(self) -> str:
        idx = min(self._forge_card_idx, len(self._forge_cards) - 1)
        self._forge_card_idx += 1
        return self._forge_cards[idx]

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
            self.assertEqual(rep["plan"]["est_total_mat_cost"], 840)
            self.assertEqual(rep["plan"]["est_total_gold_cost"], 1_400_000)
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
        # 仅有「钢铁工坊」缺少「制作装备」（例如误停在重铸装备页）
        drv = FakeCraftDriver(forge_header="钢铁工坊 重铸装备")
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
        # 金币 50,200,000，敲 10 连武器耗 700,000 后将低于 50,000,000 底线 -> 严禁点击敲铁
        drv = FakeCraftDriver(gold_texts=["50,200,000"], mat_texts=["9,000 / 420"])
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
        craft_taps = [t for t in drv.taps if t[0] in (cr.FORGE_COORDS["craft_10_btn"], cr.FORGE_COORDS["craft_1_btn"])]
        self.assertEqual(len(craft_taps), 0)

    def test_07_forge_mat_reserve_hard_stop(self) -> None:
        # 材料 2,200，敲 10 连耗 420 后仅剩 1,780 < 2,000 底线 -> 立即熔断停机
        drv = FakeCraftDriver(gold_texts=["120,000,000"], mat_texts=["2,200 / 420"])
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


if __name__ == "__main__":
    unittest.main()
