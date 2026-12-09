#!/usr/bin/env python3
"""lock_runner.py 高覆盖离线单测（纯 Mock Driver + 合成 BGR 像素，零触碰模拟器）。"""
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

import gear_eval as ge
import lock_runner as lr

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


def _make_bgr_crop(bgr: tuple[int, int, int], w: int = 10, h: int = 10, *, as_numpy: bool = False) -> Any:
    grid = [[bgr for _ in range(w)] for _ in range(h)]
    if as_numpy and np is not None:
        return np.array(grid, dtype=np.uint8)
    return grid


LOCKED_PIXEL: tuple[int, int, int] = (40, 180, 230)    # 暖金 BGR -> locked
UNLOCKED_PIXEL: tuple[int, int, int] = (175, 175, 175)  # 银灰 BGR -> unlocked
DARK_PIXEL: tuple[int, int, int] = (20, 20, 20)         # 暗黑 BGR -> unknown
CYAN_OVERLAY: tuple[int, int, int] = (240, 220, 40)     # 青蓝弹窗遮挡 -> unknown


def _make_epic_item(
    item_id: str,
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    rank: str = "Epic",
    level: int = 85,
    enhance: int = 0,
    locked: bool = False,
    storage: bool = False,
    main_type: str = "Attack",
    main_val: int = 100,
    subs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "ingameId": item_id,
        "gear": gear,
        "set": set_name,
        "rank": rank,
        "level": level,
        "enhance": enhance,
        "locked": locked,
        "storage": storage,
        "main": {"type": main_type, "value": main_val},
        "substats": subs
        if subs is not None
        else [
            {"type": "Speed", "value": 4},
            {"type": "CriticalHitChancePercent", "value": 5},
            {"type": "CriticalHitDamagePercent", "value": 6},
            {"type": "AttackPercent", "value": 7},
        ],
    }


def _card_text_for(it: dict[str, Any]) -> str:
    gear_zh = ge.GEAR_ZH.get(it["gear"], it["gear"])
    set_zh = ge.SET_ZH.get(it["set"], it["set"])
    enh_str = f"+{it['enhance']}" if int(it.get("enhance", 0)) > 0 else ""
    ui_map = {
        "Attack": ("攻击力", ""),
        "AttackPercent": ("攻击力", "%"),
        "Health": ("生命值", ""),
        "HealthPercent": ("生命值", "%"),
        "Defense": ("防御力", ""),
        "DefensePercent": ("防御力", "%"),
        "Speed": ("速度", ""),
        "CriticalHitChancePercent": ("暴击率", "%"),
        "CriticalHitDamagePercent": ("暴击伤害", "%"),
        "EffectivenessPercent": ("效果命中", "%"),
        "EffectResistancePercent": ("效果抗性", "%"),
    }
    mt = it["main"]["type"]
    m_lbl, m_suf = ui_map[mt]
    lines = [
        f"Lv.{it.get('level', 85)} {enh_str} {gear_zh}",
        f"{m_lbl} {it['main']['value']}{m_suf}",
    ]
    for s in it["substats"]:
        sl, ss = ui_map[s["type"]]
        lines.append(f"{sl} {s['value']}{ss}")
    lines.append(f"{set_zh}")
    return "\n".join(lines)


class FakeLockDriver:
    """可控离线 Mock 驱动，记录每次 tap/swipe 并按卡片序列与锁图标队列回放。"""

    def __init__(
        self,
        *,
        card_texts: list[str] | None = None,
        lock_crops: list[Any] | None = None,
        flip_on_lock_tap: bool = True,
        target_crop_after_tap: Any = None,
    ) -> None:
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.env_verified: bool = False
        self.refresh_count: int = 0
        self._card_texts = list(card_texts or [])
        self._card_idx = 0
        self._lock_crops = list(lock_crops or [_make_bgr_crop(UNLOCKED_PIXEL)])
        self._lock_idx = 0
        self._flip_on_lock_tap = flip_on_lock_tap
        self._target_crop_after_tap = target_crop_after_tap
        self._tapped_lock = False

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> Any:
        self.refresh_count += 1
        return None

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy == lr.LOCK_COORDS["lock_btn"] and self._flip_on_lock_tap:
            self._tapped_lock = True

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self.swipes.append((start_xy, end_xy, label))

    def read_left_card_text(self) -> str:
        if not self._card_texts:
            return ""
        idx = min(self._card_idx, len(self._card_texts) - 1)
        self._card_idx += 1
        return self._card_texts[idx]

    def read_lock_icon_crop(self) -> Any:
        if self._tapped_lock and self._target_crop_after_tap is not None:
            return self._target_crop_after_tap
        idx = min(self._lock_idx, len(self._lock_crops) - 1)
        self._lock_idx += 1
        return self._lock_crops[idx]


class TestLockRunner(unittest.TestCase):
    def test_01_dry_run_zero_clicks_and_full_table(self) -> None:
        it = _make_epic_item("item_dry_1")
        target = lr._normalize_target_item(it, action="lock")
        drv = FakeLockDriver()
        events: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as td:
            sm = lr.LockStateMachine(
                [target],
                driver=drv,
                action="lock",
                dry_run=True,
                out_dir=td,
                on_progress=events.append,
            )
            rep = sm.run()
            self.assertEqual(rep["mode"], "dry-run")
            self.assertEqual(rep["status"], "dry_run_ok")
            self.assertEqual(len(drv.taps), 0)
            self.assertFalse(drv.env_verified)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event"], "dry_run_plan")
            summary = lr.format_lock_summary(rep)
            self.assertIn("item_dry_1", summary)
            self.assertIn("速度套·武器", summary)
            self.assertTrue(os.path.isfile(os.path.join(td, "lock_audit.json")))
            self.assertTrue(os.path.isfile(os.path.join(td, "lock_audit.md")))
            self.assertTrue(os.path.isfile(os.path.join(td, "lock_audit.jsonl")))

    def test_02_auto_i8_screens_all_four_boundary_categories(self) -> None:
        # 1. 紫+0 绿灯 (heroic_green_overlap): mid_late/endgame 下 Heroic+0 ES=23 (<26), spd=0 -> 绿灯
        heroic_green = _make_epic_item(
            "i8_heroic_green",
            gear="Armor",
            set_name="SpeedSet",
            rank="Heroic",
            main_type="Defense",
            main_val=60,
            subs=[
                {"type": "HealthPercent", "value": 8},
                {"type": "DefensePercent", "value": 8},
                {"type": "EffectResistancePercent", "value": 4},
            ],
        )
        # 2. 大后期紫武/头 3 速 (endgame_heroic_wh_3spd): endgame heroic_spd=4, Track B 紫武 3 速
        endgame_wh3 = _make_epic_item(
            "i8_endgame_wh3",
            gear="Weapon",
            set_name="SpeedSet",
            rank="Heroic",
            main_type="Attack",
            main_val=100,
            subs=[
                {"type": "Speed", "value": 3},
                {"type": "AttackPercent", "value": 5},
                {"type": "Health", "value": 120},
            ],
        )
        # 3. 稀缺套 +0 容差边缘 (epic_scarce_tol_edge): endgame 稀缺套 PenetrationSet ES=25.0 (<26, >=26-1)
        scarce_edge = _make_epic_item(
            "i8_scarce_edge",
            gear="Ring",
            set_name="PenetrationSet",
            rank="Epic",
            main_type="AttackPercent",
            main_val=12,
            subs=[
                {"type": "CriticalHitChancePercent", "value": 4},
                {"type": "CriticalHitDamagePercent", "value": 6},
                {"type": "HealthPercent", "value": 4},
                {"type": "Speed", "value": 2},
            ],
        )
        # 4. 未知新套 (unknown_future_set)
        unknown_set = _make_epic_item(
            "i8_unknown_set",
            gear="Helmet",
            set_name="FutureQuantumSet",
            rank="Epic",
            main_type="Health",
            main_val=540,
            subs=[
                {"type": "AttackPercent", "value": 5},
                {"type": "HealthPercent", "value": 5},
                {"type": "DefensePercent", "value": 5},
                {"type": "EffectResistancePercent", "value": 4},
            ],
        )
        # 已锁定件必须被跳过（计入 already_locked_i8_count）
        already_locked = _make_epic_item(
            "i8_already_locked",
            gear="Helmet",
            set_name="FutureQuantumSet",
            rank="Epic",
            locked=True,
            main_type="Health",
            main_val=540,
            subs=[
                {"type": "AttackPercent", "value": 5},
                {"type": "HealthPercent", "value": 5},
                {"type": "DefensePercent", "value": 5},
                {"type": "EffectResistancePercent", "value": 4},
            ],
        )
        # 普通废胚（不应入选）
        normal_junk = _make_epic_item(
            "normal_junk_1",
            gear="Boots",
            set_name="SpeedSet",
            rank="Epic",
            main_type="Attack",
            main_val=45,
            subs=[
                {"type": "Attack", "value": 30},
                {"type": "Health", "value": 150},
                {"type": "Defense", "value": 25},
                {"type": "EffectivenessPercent", "value": 4},
            ],
        )

        res = lr.select_i8_boundary_items(
            [heroic_green, endgame_wh3, scarce_edge, unknown_set, already_locked, normal_junk],
            stage="endgame",
            location="bag",
        )
        cats = {t["id"]: t["i8_category"] for t in res["targets"]}
        self.assertEqual(cats.get("i8_heroic_green"), "heroic_green_overlap")
        self.assertEqual(cats.get("i8_endgame_wh3"), "endgame_heroic_wh_3spd")
        self.assertEqual(cats.get("i8_scarce_edge"), "epic_scarce_tol_edge")
        self.assertEqual(cats.get("i8_unknown_set"), "unknown_future_set")
        self.assertNotIn("i8_already_locked", cats)
        self.assertNotIn("normal_junk_1", cats)
        self.assertEqual(res["already_locked_i8_count"], 1)

    def test_03_load_targets_from_ids_and_export(self) -> None:
        it1 = _make_epic_item("id_101")
        it2 = _make_epic_item("id_102", gear="Helmet", main_type="Health", main_val=540)
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "export.json")
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [it1, it2], "heroes": []}, fh)
            loaded = lr.load_lock_targets(ids="id_102, id_101", export_path=exp)
            self.assertEqual([t["id"] for t in loaded["targets"]], ["id_102", "id_101"])

    def test_04_load_targets_from_ids_file_objects_and_plain_ids(self) -> None:
        it1 = _make_epic_item("f_obj_1")
        it2 = _make_epic_item("f_ref_2")
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "export.json")
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [it2], "heroes": []}, fh)
            ids_file = os.path.join(td, "ids.json")
            with open(ids_file, "w", encoding="utf-8") as fh:
                json.dump({"targets": [it1, "f_ref_2"]}, fh)
            loaded = lr.load_lock_targets(ids_file=ids_file, export_path=exp)
            self.assertEqual([t["id"] for t in loaded["targets"]], ["f_obj_1", "f_ref_2"])

    def test_05_missing_id_in_export_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "export.json")
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [_make_epic_item("exists_1")], "heroes": []}, fh)
            with self.assertRaises(lr.LockSafetyError) as ctx:
                lr.load_lock_targets(ids="not_exist_999", export_path=exp)
            self.assertEqual(ctx.exception.code, "IDS_NOT_FOUND_IN_EXPORT")

    def test_06_order_substats_and_filter_plan_uses_bag_finder(self) -> None:
        it = _make_epic_item(
            "filter_it_1",
            gear="Boots",
            set_name="SpeedSet",
            main_type="Speed",
            main_val=9,
            subs=[
                {"type": "AttackPercent", "value": 8},
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "CriticalHitDamagePercent", "value": 7},
            ],
        )
        ordered = lr.order_substats(it, inventory_items=[it])
        self.assertEqual(ordered[0]["type"], "Speed")
        plan = lr.build_bag_lock_filter_plan(it, inventory_items=[it])
        steps = [s["step"] for s in plan]
        self.assertIn("slot_tab:Boots", steps)
        self.assertIn("set:SpeedSet", steps)
        self.assertIn("main:Speed", steps)
        self.assertIn("sub:Speed", steps)

        # 未知套装安全跳过 set 筛选步骤而不报错
        unk = _make_epic_item("unk_1", set_name="FutureUnknownSet")
        unk_plan = lr.build_bag_lock_filter_plan(unk)
        self.assertFalse(any(s["step"].startswith("set:") for s in unk_plan))

    def test_07_quintuple_match_exact_epic_and_heroic(self) -> None:
        epic = _make_epic_item("q_epic", enhance=0)
        res_e = lr.verify_left_card_quintuple(epic, _card_text_for(epic))
        self.assertTrue(res_e["matched"], res_e["reasons"])

        heroic = _make_epic_item(
            "q_heroic",
            rank="Heroic",
            enhance=0,
            subs=[
                {"type": "Speed", "value": 3},
                {"type": "AttackPercent", "value": 7},
                {"type": "CriticalHitChancePercent", "value": 4},
            ],
        )
        res_h = lr.verify_left_card_quintuple(heroic, _card_text_for(heroic))
        self.assertTrue(res_h["matched"], res_h["reasons"])

        plus15 = _make_epic_item("q_p15", enhance=15)
        res_p15 = lr.verify_left_card_quintuple(plus15, _card_text_for(plus15))
        self.assertTrue(res_p15["matched"], res_p15["reasons"])

    def test_08_quintuple_mismatch_skips_each_dimension(self) -> None:
        target = _make_epic_item("q_base", gear="Weapon", set_name="SpeedSet", enhance=0)
        base_txt = _card_text_for(target)

        # 部位失配
        bad_gear = base_txt.replace("武器", "头盔")
        self.assertFalse(lr.verify_left_card_quintuple(target, bad_gear)["matched"])
        # 套装失配
        bad_set = base_txt.replace("速度套", "暴击套")
        self.assertFalse(lr.verify_left_card_quintuple(target, bad_set)["matched"])
        # 主属性失配
        bad_main = base_txt.replace("攻击力 100", "攻击力 120")
        self.assertFalse(lr.verify_left_card_quintuple(target, bad_main)["matched"])
        # 副属性失配（仅 3/4 命中）
        bad_sub = base_txt.replace("攻击力 7%", "攻击力 6%")
        self.assertFalse(lr.verify_left_card_quintuple(target, bad_sub)["matched"])
        # 强化等级失配（预期 +0 但卡面出现 +3）
        bad_enh = base_txt.replace("Lv.85  武器", "Lv.85 +3 武器")
        self.assertFalse(lr.verify_left_card_quintuple(target, bad_enh)["matched"])

    def test_09_quintuple_percent_vs_flat_boundary(self) -> None:
        target = _make_epic_item(
            "q_pct_flat",
            gear="Ring",
            main_type="AttackPercent",
            main_val=12,
            subs=[
                {"type": "Attack", "value": 40},
                {"type": "Speed", "value": 4},
                {"type": "HealthPercent", "value": 8},
                {"type": "DefensePercent", "value": 8},
            ],
        )
        # 若卡面把固定攻 40 误写成 40%，必须判定不匹配
        wrong_pct = _card_text_for(target).replace("攻击力 40\n", "攻击力 40%\n")
        res = lr.verify_left_card_quintuple(target, wrong_pct)
        self.assertFalse(res["matched"])
        self.assertFalse(res["ok_substats"])

    def test_10_detect_lock_icon_three_states_python_and_numpy(self) -> None:
        for use_np in (False, True):
            if use_np and np is None:
                continue
            r_locked = lr.detect_lock_icon_state(_make_bgr_crop(LOCKED_PIXEL, as_numpy=use_np))
            self.assertEqual(r_locked["state"], "locked")

            r_unlocked = lr.detect_lock_icon_state(_make_bgr_crop(UNLOCKED_PIXEL, as_numpy=use_np))
            self.assertEqual(r_unlocked["state"], "unlocked")

            r_dark = lr.detect_lock_icon_state(_make_bgr_crop(DARK_PIXEL, as_numpy=use_np))
            self.assertEqual(r_dark["state"], "unknown")

            r_occluded = lr.detect_lock_icon_state(_make_bgr_crop(CYAN_OVERLAY, as_numpy=use_np))
            self.assertEqual(r_occluded["state"], "unknown")

        self.assertEqual(lr.detect_lock_icon_state(None)["state"], "unknown")
        self.assertEqual(lr.detect_lock_icon_state([])["state"], "unknown")

    def test_11_unknown_lock_state_fails_closed_zero_lock_tap(self) -> None:
        it = _make_epic_item("unk_lock_1")
        target = lr._normalize_target_item(it, action="lock")
        drv = FakeLockDriver(
            card_texts=[_card_text_for(it)],
            lock_crops=[_make_bgr_crop(DARK_PIXEL)],
        )
        sm = lr.LockStateMachine([target], driver=drv, action="lock", dry_run=False, max_grid_pages=1)
        with self.assertRaises(lr.LockSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "LOCK_STATE_UNKNOWN")
        # 绝不点击锁按钮
        lock_taps = [t for t in drv.taps if t[0] == lr.LOCK_COORDS["lock_btn"]]
        self.assertEqual(len(lock_taps), 0)

    def test_12_lock_execute_skips_mismatch_then_locks_and_verifies_flip(self) -> None:
        wrong_item = _make_epic_item("other_99", set_name="CriticalSet")
        good_item = _make_epic_item("good_01", set_name="SpeedSet")
        target = lr._normalize_target_item(good_item, action="lock")
        drv = FakeLockDriver(
            card_texts=[_card_text_for(wrong_item), _card_text_for(good_item)],
            lock_crops=[_make_bgr_crop(UNLOCKED_PIXEL)],
            flip_on_lock_tap=True,
            target_crop_after_tap=_make_bgr_crop(LOCKED_PIXEL),
        )
        events: list[dict[str, Any]] = []
        sm = lr.LockStateMachine(
            [target],
            driver=drv,
            action="lock",
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
            on_progress=events.append,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["completed_count"], 1)
        self.assertEqual(rep["completed"][0]["state_before"], "unlocked")
        self.assertEqual(rep["completed"][0]["state_after"], "locked")
        self.assertTrue(rep["completed"][0]["tapped_lock"])
        self.assertEqual(len([t for t in drv.taps if t[0] == lr.LOCK_COORDS["lock_btn"]]), 1)
        self.assertEqual(events[-1]["event"], "toggled_confirmed")

    def test_13_already_locked_skips_lock_tap(self) -> None:
        it = _make_epic_item("already_lk_1")
        target = lr._normalize_target_item(it, action="lock")
        drv = FakeLockDriver(
            card_texts=[_card_text_for(it)],
            lock_crops=[_make_bgr_crop(LOCKED_PIXEL)],
        )
        sm = lr.LockStateMachine([target], driver=drv, action="lock", dry_run=False)
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["already_in_state_count"], 1)
        self.assertEqual(rep["completed_count"], 0)
        self.assertEqual(len([t for t in drv.taps if t[0] == lr.LOCK_COORDS["lock_btn"]]), 0)

    def test_14_lock_verify_poll_timeout_fails_closed(self) -> None:
        it = _make_epic_item("stuck_lk_1")
        target = lr._normalize_target_item(it, action="lock")
        drv = FakeLockDriver(
            card_texts=[_card_text_for(it)],
            lock_crops=[_make_bgr_crop(UNLOCKED_PIXEL)],
            flip_on_lock_tap=False,
        )
        sm = lr.LockStateMachine(
            [target],
            driver=drv,
            action="lock",
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        with self.assertRaises(lr.LockSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "LOCK_VERIFY_FAILED")

    def test_15_unlock_without_confirm_blocked_in_execute(self) -> None:
        it = _make_epic_item("unlock_guard_1", locked=True)
        target = lr._normalize_target_item(it, action="unlock")
        drv = FakeLockDriver(card_texts=[_card_text_for(it)], lock_crops=[_make_bgr_crop(LOCKED_PIXEL)])
        sm = lr.LockStateMachine(
            [target],
            driver=drv,
            action="unlock",
            confirm_unlock=False,
            dry_run=False,
        )
        with self.assertRaises(lr.LockSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "UNLOCK_CONFIRM_REQUIRED")
        self.assertEqual(len(drv.taps), 0)
        self.assertFalse(drv.env_verified)

    def test_16_unlock_with_confirm_flips_locked_to_unlocked(self) -> None:
        it = _make_epic_item("unlock_ok_1", locked=True)
        target = lr._normalize_target_item(it, action="unlock")
        drv = FakeLockDriver(
            card_texts=[_card_text_for(it)],
            lock_crops=[_make_bgr_crop(LOCKED_PIXEL)],
            flip_on_lock_tap=True,
            target_crop_after_tap=_make_bgr_crop(UNLOCKED_PIXEL),
        )
        sm = lr.LockStateMachine(
            [target],
            driver=drv,
            action="unlock",
            confirm_unlock=True,
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["completed_count"], 1)
        self.assertEqual(rep["completed"][0]["state_before"], "locked")
        self.assertEqual(rep["completed"][0]["state_after"], "unlocked")

    def test_17_checkpoint_resume_and_jsonl_audit(self) -> None:
        it1 = _make_epic_item("ckpt_1")
        it2 = _make_epic_item("ckpt_2", gear="Helmet", main_type="Health", main_val=540)
        t1 = lr._normalize_target_item(it1, action="lock")
        t2 = lr._normalize_target_item(it2, action="lock")

        with tempfile.TemporaryDirectory() as td:
            ckpt = os.path.join(td, "lock_ckpt.json")
            jsonl = os.path.join(td, "lock_audit.jsonl")

            # 第一轮仅跑 t1，写入 checkpoint
            drv1 = FakeLockDriver(
                card_texts=[_card_text_for(it1)],
                lock_crops=[_make_bgr_crop(UNLOCKED_PIXEL)],
                flip_on_lock_tap=True,
                target_crop_after_tap=_make_bgr_crop(LOCKED_PIXEL),
            )
            sm1 = lr.LockStateMachine(
                [t1],
                driver=drv1,
                action="lock",
                dry_run=False,
                checkpoint_path=ckpt,
                audit_jsonl=jsonl,
                poll_interval_s=0.0,
                max_verify_polls=3,
            )
            rep1 = sm1.run()
            self.assertEqual(rep1["completed_count"], 1)
            self.assertTrue(os.path.isfile(ckpt))

            # 第二轮传 [t1, t2]，应跳过 ckpt_1 仅处理 ckpt_2
            drv2 = FakeLockDriver(
                card_texts=[_card_text_for(it2)],
                lock_crops=[_make_bgr_crop(UNLOCKED_PIXEL)],
                flip_on_lock_tap=True,
                target_crop_after_tap=_make_bgr_crop(LOCKED_PIXEL),
            )
            sm2 = lr.LockStateMachine(
                [t1, t2],
                driver=drv2,
                action="lock",
                dry_run=False,
                checkpoint_path=ckpt,
                audit_jsonl=jsonl,
                poll_interval_s=0.0,
                max_verify_polls=3,
            )
            rep2 = sm2.run()
            self.assertEqual(rep2["skipped_checkpoint"], ["ckpt_1"])
            self.assertEqual(rep2["completed_count"], 1)
            self.assertEqual(rep2["completed"][0]["id"], "ckpt_2")
            with open(jsonl, encoding="utf-8") as fh:
                lines = [json.loads(line) for line in fh if line.strip()]
            self.assertGreaterEqual(len(lines), 3)

    def test_18_cli_subparser_and_unlock_guard_exit_code(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd", required=True)
        lr.register_lock_subparser(sub)

        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            it = _make_epic_item(
                "cli_i8_1",
                gear="Helmet",
                set_name="FutureBrandNewSet",
                main_type="Health",
                main_val=540,
                subs=[
                    {"type": "AttackPercent", "value": 5},
                    {"type": "HealthPercent", "value": 5},
                    {"type": "DefensePercent", "value": 5},
                    {"type": "EffectResistancePercent", "value": 4},
                ],
            )
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [it], "heroes": []}, fh)

            # 1) --auto-i8 --dry-run --json-out
            args_dry = parser.parse_args(["lock", "--export", exp, "--auto-i8", "--dry-run", "--json-out"])
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                rc = lr.run_lock_cli(args_dry)
            self.assertEqual(rc, 0)
            parsed = json.loads(out_buf.getvalue())
            self.assertEqual(parsed["mode"], "dry-run")
            self.assertEqual(parsed["planned_count"], 1)
            self.assertEqual(parsed["targets"][0]["i8_category"], "unknown_future_set")

            # 2) --unlock --execute 缺少 --confirm-unlock 必须返回非零退出码
            args_bad = parser.parse_args(["lock", "--export", exp, "--ids", "cli_i8_1", "--unlock", "--execute"])
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc2 = lr.run_lock_cli(args_bad)
            self.assertEqual(rc2, 2)
            self.assertIn("UNLOCK_CONFIRM_REQUIRED", err_buf.getvalue())

    def test_19_p2_1_adb_lock_driver_uses_discover_adb_and_nemu(self) -> None:
        from unittest.mock import patch

        fake_disc = {
            "adb_path": "/mock/mumu/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {"adb_path": "aes_config", "nemu_folder": "aes_config", "serial": "aes_config"},
        }
        with patch.object(lr.fd, "discover_adb_and_nemu", return_value=fake_disc) as mock_disc:
            drv = lr.AdbLockDriver(capturer=object(), shell=object(), ocr_engine=object())
        mock_disc.assert_called_once_with(adb_path="", nemu_folder="", serial="")
        self.assertEqual(drv.adb, "/mock/mumu/adb")
        self.assertEqual(drv.serial, "127.0.0.1:16384")
        self.assertEqual(drv.nemu_folder, "/mock/mumu")


if __name__ == "__main__":
    unittest.main()
