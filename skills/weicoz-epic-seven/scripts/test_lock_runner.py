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


LOCKED_PIXEL: tuple[int, int, int] = (40, 180, 230)     # 暖金 BGR -> locked（兼容）
UNIFORM_GRAY_PIXEL: tuple[int, int, int] = (175, 175, 175)  # 纯灰异常屏 -> unknown（Fail-Closed）
DARK_PIXEL: tuple[int, int, int] = (20, 20, 20)         # 暗黑 BGR -> unknown
CYAN_OVERLAY: tuple[int, int, int] = (240, 220, 40)     # 青蓝弹窗遮挡 -> unknown


def _make_origin88_lock_crop(
    *,
    locked: bool,
    w: int = 45,
    h: int = 35,
    as_numpy: bool = False,
) -> Any:
    """合成 Origin 8.8 实屏 45x35 锁图标样本：
    - locked: ~71% 亮白填充 (235,235,238) + ~29% 深色锁轮廓/底边 (36,36,42)，mean_bgr≈[177,177,181]
    - unlocked: ~10% 细灰开锁图标 (160,160,165) + ~90% 深暗底 (15,15,28)，mean_bgr≈[30,30,42]
    """
    total = w * h
    if locked:
        bright_target = int(round(total * 0.711))
        fg, bg = (235, 235, 238), (36, 36, 42)
    else:
        bright_target = int(round(total * 0.0984))
        fg, bg = (160, 160, 165), (15, 15, 28)
    flat = [fg if idx < bright_target else bg for idx in range(total)]
    grid = [flat[r * w : (r + 1) * w] for r in range(h)]
    if as_numpy and np is not None:
        return np.array(grid, dtype=np.uint8)
    return grid


def _make_checkbox_crop(kind: str, *, w: int = 16, h: int = 16, as_numpy: bool = False) -> Any:
    """合成 Origin 8.8 16x16 复选框样本（unchecked 深蓝黑 / checked_white / checked_green / 异常态）。"""
    total = w * h
    bg = (41, 26, 10)  # 实测 mean_bgr ≈ [40.7, 26.2, 9.7]
    if kind == "unchecked":
        flat = [bg for _ in range(total)]
    elif kind == "checked_white":
        fg_n = int(round(total * 0.25))
        flat = [(235, 235, 238) if i < fg_n else bg for i in range(total)]
    elif kind == "checked_green":
        fg_n = int(round(total * 0.25))
        flat = [(60, 215, 95) if i < fg_n else bg for i in range(total)]
    elif kind == "black":
        flat = [(0, 0, 0) for _ in range(total)]
    elif kind == "white":
        flat = [(255, 255, 255) for _ in range(total)]
    elif kind == "occluded":
        flat = [CYAN_OVERLAY for _ in range(total)]
    else:
        raise ValueError(kind)
    grid = [flat[r * w : (r + 1) * w] for r in range(h)]
    if as_numpy and np is not None:
        return np.array(grid, dtype=np.uint8)
    return grid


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
        self._lock_crops = list(lock_crops or [_make_origin88_lock_crop(locked=False)])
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
            r_o88_locked = lr.detect_lock_icon_state(_make_origin88_lock_crop(locked=True, as_numpy=use_np))
            self.assertEqual(r_o88_locked["state"], "locked")
            self.assertEqual(r_o88_locked["detector_branch"], "origin88_white_locked")

            r_o88_unlocked = lr.detect_lock_icon_state(_make_origin88_lock_crop(locked=False, as_numpy=use_np))
            self.assertEqual(r_o88_unlocked["state"], "unlocked")
            self.assertEqual(r_o88_unlocked["detector_branch"], "origin88_dark_unlocked")

            r_gold_locked = lr.detect_lock_icon_state(_make_bgr_crop(LOCKED_PIXEL, as_numpy=use_np))
            self.assertEqual(r_gold_locked["state"], "locked")
            self.assertEqual(r_gold_locked["detector_branch"], "gold_locked")

            r_dark = lr.detect_lock_icon_state(_make_bgr_crop(DARK_PIXEL, as_numpy=use_np))
            self.assertEqual(r_dark["state"], "unknown")

            r_gray = lr.detect_lock_icon_state(_make_bgr_crop(UNIFORM_GRAY_PIXEL, as_numpy=use_np))
            self.assertEqual(r_gray["state"], "unknown")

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
            lock_crops=[_make_origin88_lock_crop(locked=False)],
            flip_on_lock_tap=True,
            target_crop_after_tap=_make_origin88_lock_crop(locked=True),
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
            lock_crops=[_make_origin88_lock_crop(locked=True)],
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
            lock_crops=[_make_origin88_lock_crop(locked=False)],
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
            lock_crops=[_make_origin88_lock_crop(locked=True)],
            flip_on_lock_tap=True,
            target_crop_after_tap=_make_origin88_lock_crop(locked=False),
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
                lock_crops=[_make_origin88_lock_crop(locked=False)],
                flip_on_lock_tap=True,
                target_crop_after_tap=_make_origin88_lock_crop(locked=True),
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
                lock_crops=[_make_origin88_lock_crop(locked=False)],
                flip_on_lock_tap=True,
                target_crop_after_tap=_make_origin88_lock_crop(locked=True),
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

    def test_20_origin88_right_card_roi_lock_coords_and_real_ocr_sample(self) -> None:
        from unittest.mock import MagicMock, patch

        # 1. 核验 Origin 8.8 右侧详情卡、锁按钮与复选框实屏坐标
        self.assertEqual(lr.LOCK_COORDS["card_roi"], (840, 120, 1270, 680))
        self.assertEqual(lr.LOCK_COORDS["left_card_roi"], (840, 120, 1270, 680))
        self.assertEqual(lr.LOCK_COORDS["lock_btn"], (1192, 182))
        self.assertEqual(lr.LOCK_COORDS["lock_icon_roi"], (1170, 165, 1215, 200))
        self.assertEqual(lr.LOCK_COORDS["hide_equipped_box"], (308, 624))
        self.assertEqual(lr.LOCK_COORDS["hide_equipped_box_roi"], (300, 616, 316, 632))
        self.assertEqual(lr.LOCK_COORDS["hide_max_box"], (308, 670))
        self.assertEqual(lr.LOCK_COORDS["hide_max_box_roi"], (300, 662, 316, 678))

        # 2. AdbLockDriver 默认读取右侧详情卡 ROI (840, 120, 1270, 680)
        fake_disc = {
            "adb_path": "/mock/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {},
        }
        fake_ocr = MagicMock()
        fake_ocr.ocr_full.return_value = "mock_card"
        with patch.object(lr.fd, "discover_adb_and_nemu", return_value=fake_disc):
            drv = lr.AdbLockDriver(capturer=object(), shell=object(), ocr_engine=fake_ocr)
        drv.last_frame = "dummy_frame"
        self.assertEqual(drv.read_card_text(), "mock_card")
        fake_ocr.ocr_full.assert_called_with("dummy_frame", (840, 120, 1270, 680), scale=2)
        self.assertEqual(drv.read_left_card_text(), "mock_card")
        fake_ocr.ocr_full.assert_called_with("dummy_frame", (840, 120, 1270, 680), scale=2)

        # 3. 2026-12-11 Origin 8.8 实屏右侧详情卡 OCR 样本精确核验
        real_ocr = (
            "+15 | 88 | 传说武器 | 耀眼承诺宝剑 | 攻击力 | 515 | 攻击力 | 34% | "
            "速度 | 4 | 暴击率 | 5% | 效果命中 | 16% | 装备分数 | 91 | 速度套装(0/4)"
        )
        real_target = _make_epic_item(
            "o88_real_1",
            gear="Weapon",
            set_name="SpeedSet",
            rank="Epic",
            level=88,
            enhance=15,
            main_type="Attack",
            main_val=515,
            subs=[
                {"type": "AttackPercent", "value": 34},
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "EffectivenessPercent", "value": 16},
            ],
        )
        chk = lr.verify_card_quintuple(real_target, real_ocr)
        self.assertTrue(chk["matched"], chk["reasons"])

        # 4. +0 装备面对含「+12%」的套装描述文本不得误判为已强化
        p0_item = _make_epic_item("o88_p0_set_pct", enhance=0)
        p0_ocr = _card_text_for(p0_item) + "\n暴击率 +12%"
        chk_p0 = lr.verify_card_quintuple(p0_item, p0_ocr)
        self.assertTrue(chk_p0["matched"], chk_p0["reasons"])

    def test_21_origin88_lock_icon_edge_cases_and_fail_closed(self) -> None:
        # 1. Origin 8.8 真机样本比例边界验证（白底锁态 / 暗底开锁态）
        locked_probe = lr.detect_lock_icon_state(_make_origin88_lock_crop(locked=True))
        self.assertEqual(locked_probe["state"], "locked")
        self.assertGreater(locked_probe["bright_ratio"], 0.55)
        self.assertGreater(locked_probe["mean_bgr"][0], 160.0)

        unlocked_probe = lr.detect_lock_icon_state(_make_origin88_lock_crop(locked=False))
        self.assertEqual(unlocked_probe["state"], "unlocked")
        self.assertGreater(unlocked_probe["bright_ratio"], 0.05)
        self.assertLess(unlocked_probe["bright_ratio"], 0.25)
        self.assertLess(unlocked_probe["mean_bgr"][0], 50.0)

        # 2. 纯黑 / 纯灰 / 纯白 / 过渡歧义(40%亮白) / 青蓝遮挡 -> 一律 Fail-Closed unknown
        for bad_bgr in ((0, 0, 0), (20, 20, 20), (128, 128, 128), (175, 175, 175), (255, 255, 255), CYAN_OVERLAY):
            res = lr.detect_lock_icon_state(_make_bgr_crop(bad_bgr, w=45, h=35))
            self.assertEqual(res["state"], "unknown", f"像素 {bad_bgr} 必须 Fail-Closed 返回 unknown")

        # 40% 亮白 + 60% 深暗处于歧义区间 (0.30 < 0.40 < 0.50) -> unknown
        ambiguous = [[(235, 235, 235) if (r * 10 + c) < 40 else (20, 20, 30) for c in range(10)] for r in range(10)]
        self.assertEqual(lr.detect_lock_icon_state(ambiguous)["state"], "unknown")

        # 3. 兼容模式：allow_uniform_silver_unlocked=True 允许炼金塔旧均一银灰样本
        res_legacy = lr.detect_lock_icon_state(
            _make_bgr_crop(UNIFORM_GRAY_PIXEL),
            allow_uniform_silver_unlocked=True,
        )
        self.assertEqual(res_legacy["state"], "unlocked")

    def test_22_checkbox_idempotency_and_hide_max_for_plus0_targets(self) -> None:
        # 1. 复选框 16x16 像素三态分类（Python + NumPy）
        for use_np in (False, True):
            if use_np and np is None:
                continue
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("unchecked", as_numpy=use_np))["state"], "unchecked")
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("checked_white", as_numpy=use_np))["state"], "checked")
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("checked_green", as_numpy=use_np))["state"], "checked")
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("black", as_numpy=use_np))["state"], "unknown")
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("white", as_numpy=use_np))["state"], "unknown")
            self.assertEqual(lr.detect_checkbox_state(_make_checkbox_crop("occluded", as_numpy=use_np))["state"], "unknown")

        # 2. +0 目标自动启用 hide_max=True，+15 目标禁用 hide_max
        p0_a = _make_epic_item("idem_p0_1", gear="Weapon", enhance=0)
        p0_b = _make_epic_item("idem_p0_2", gear="Helmet", enhance=0, main_type="Health", main_val=540)
        p0_c = _make_epic_item("idem_p0_3", gear="Armor", enhance=0, main_type="Defense", main_val=60)
        p15_d = _make_epic_item("idem_p15_4", gear="Weapon", enhance=15, main_type="Attack", main_val=515)
        self.assertTrue(lr.should_hide_max_for_target(p0_a))
        self.assertFalse(lr.should_hide_max_for_target(p15_d))

        class LiveCheckboxLockDriver(FakeLockDriver):
            def __init__(self, **kwargs: Any) -> None:
                super().__init__(**kwargs)
                self.cb_state: dict[str, bool] = {"hide_equipped": False, "hide_max": False}
                self.force_unknown_cb: bool = False
                self._current_item_idx = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if xy == lr.LOCK_COORDS["hide_equipped_box"]:
                    self.cb_state["hide_equipped"] = not self.cb_state["hide_equipped"]
                elif xy == lr.LOCK_COORDS["hide_max_box"]:
                    self.cb_state["hide_max"] = not self.cb_state["hide_max"]
                elif xy == lr.LOCK_COORDS["lock_btn"]:
                    self._tapped_lock = True

            def read_checkbox_crop(self, name: str) -> Any:
                if self.force_unknown_cb:
                    return _make_checkbox_crop("occluded")
                return _make_checkbox_crop("checked_green" if self.cb_state[name] else "unchecked")

            def read_lock_icon_crop(self) -> Any:
                if self._tapped_lock:
                    return _make_origin88_lock_crop(locked=True)
                return _make_origin88_lock_crop(locked=False)

            def read_card_text(self) -> str:
                self._tapped_lock = False
                return self.read_left_card_text()

        targets = [lr._normalize_target_item(x, action="lock") for x in (p0_a, p0_b, p0_c, p15_d)]
        drv = LiveCheckboxLockDriver(card_texts=[_card_text_for(x) for x in (p0_a, p0_b, p0_c, p15_d)])
        sm = lr.LockStateMachine(
            targets,
            driver=drv,
            action="lock",
            dry_run=False,
            group_by_gear_set=False,
            reuse_filter_state=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["completed_count"], 4)

        # 4 件目标中：hide_equipped 仅第 1 件勾选 1 次（第 2/3/4 件保持勾选 0 次重复点击）
        eq_taps = [t for t in drv.taps if t[0] == lr.LOCK_COORDS["hide_equipped_box"]]
        self.assertEqual(len(eq_taps), 1)
        self.assertTrue(drv.cb_state["hide_equipped"])

        # hide_max：第 1 件(+0)勾选 1 次，第 2/3 件(+0)跳过，第 4 件(+15)自动取消勾选 1 次 -> 共 2 次
        max_taps = [t for t in drv.taps if t[0] == lr.LOCK_COORDS["hide_max_box"]]
        self.assertEqual(len(max_taps), 2)
        self.assertEqual(max_taps[0][1], "check_hide_max")
        self.assertEqual(max_taps[1][1], "uncheck_hide_max")
        self.assertFalse(drv.cb_state["hide_max"])

        # 每次筛选后必先点击 close_filter (911, 108) 关闭弹窗再点 4x4 网格
        close_indices = [i for i, t in enumerate(drv.taps) if t[1] == "close_filter"]
        cell_indices = [i for i, t in enumerate(drv.taps) if t[1].startswith("bag_cell_")]
        self.assertEqual(len(close_indices), 4)
        self.assertEqual(len(cell_indices), 4)
        for ci, gi in zip(close_indices, cell_indices):
            self.assertLess(ci, gi)
            self.assertEqual(drv.taps[ci][0], lr.LOCK_COORDS["filter_btn"])

        # 3. 复选框像素 unknown 时跳过点击不盲点并记入 warnings
        drv_unk = LiveCheckboxLockDriver(card_texts=[_card_text_for(p0_a)])
        drv_unk.force_unknown_cb = True
        sm_unk = lr.LockStateMachine(
            [lr._normalize_target_item(p0_a, action="lock")],
            driver=drv_unk,
            action="lock",
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep_unk = sm_unk.run()
        self.assertEqual(len([t for t in drv_unk.taps if t[0] in (lr.LOCK_COORDS["hide_equipped_box"], lr.LOCK_COORDS["hide_max_box"])]), 0)
        self.assertGreaterEqual(len(rep_unk["warnings"]), 2)

        # 4. 纯 Mock 驱动（无 read_checkbox_crop）多件降级幂等：连续 3 件 +0 仅勾选各 1 次不反选
        drv_mock = FakeLockDriver(
            card_texts=[_card_text_for(p0_a), _card_text_for(p0_b), _card_text_for(p0_c)],
            lock_crops=[_make_origin88_lock_crop(locked=True)],
        )
        sm_mock = lr.LockStateMachine(
            [lr._normalize_target_item(x, action="lock") for x in (p0_a, p0_b, p0_c)],
            driver=drv_mock,
            action="lock",
            dry_run=False,
        )
        rep_mock = sm_mock.run()
        self.assertEqual(rep_mock["already_in_state_count"], 3)
        self.assertEqual(len([t for t in drv_mock.taps if t[0] == lr.LOCK_COORDS["hide_equipped_box"]]), 1)
        self.assertEqual(len([t for t in drv_mock.taps if t[0] == lr.LOCK_COORDS["hide_max_box"]]), 1)

    def test_23_p0_multi_target_filter_all_reset_and_batch_cleanup(self) -> None:
        # 模拟带真实筛选残留/反选语义 + 左三主能力值灰态禁用的驱动
        class StatefulFilterDriver(FakeLockDriver):
            def __init__(self, **kwargs: Any) -> None:
                super().__init__(**kwargs)
                self.current_slot: str = "All"
                self.active_panel: str = ""
                self.filter_open: bool = False
                self.selected_set: str | None = None
                self.selected_main: str | None = None
                self.selected_sub: str | None = None
                self.sort_corrupted: bool = False
                self.modal_collision: bool = False
                self.snapshots_at_close: list[dict[str, Any]] = []

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                for sk, sxy in lr.LOCK_COORDS["slot_tabs"].items():
                    if xy == sxy:
                        self.current_slot = sk
                        return
                if xy == lr.LOCK_COORDS["filter_btn"]:
                    if self.filter_open:
                        self.snapshots_at_close.append({
                            "label": label,
                            "slot": self.current_slot,
                            "set": self.selected_set,
                            "main": None if self.current_slot in lr._LEFT_SIDE_SLOTS else self.selected_main,
                            "sub": self.selected_sub,
                        })
                    self.filter_open = not self.filter_open
                    self.active_panel = ""
                elif xy == lr.LOCK_COORDS["set_btn"]:
                    if self.active_panel == "set":
                        self.active_panel = ""
                    elif self.active_panel:
                        self.modal_collision = True
                        self.active_panel = ""
                    else:
                        self.active_panel = "set"
                elif xy == lr.LOCK_COORDS["main_stat_btn"]:
                    if self.current_slot in lr._LEFT_SIDE_SLOTS:
                        # 实机左三页签主能力值按钮灰态禁用，不会弹出右侧子面板
                        self.active_panel = ""
                    elif self.active_panel == "main":
                        self.active_panel = ""
                    elif self.active_panel:
                        self.modal_collision = True
                        self.active_panel = ""
                    else:
                        self.active_panel = "main"
                elif xy == lr.LOCK_COORDS["substat_btn"]:
                    if self.active_panel == "sub":
                        self.active_panel = ""
                    elif self.active_panel:
                        self.modal_collision = True
                        self.active_panel = ""
                    else:
                        self.active_panel = "sub"
                elif self.active_panel == "set":
                    if xy == lr.bf.SET_FILTER_COORDS["All"]:
                        self.selected_set = None
                    else:
                        for k, v in lr.bf.SET_FILTER_COORDS.items():
                            if k != "All" and v == xy:
                                self.selected_set = None if self.selected_set == k else k
                                break
                elif self.active_panel == "main":
                    if xy == lr.bf.STAT_FILTER_COORDS["All"]:
                        self.selected_main = None
                    else:
                        for k, v in lr.bf.STAT_FILTER_COORDS.items():
                            if k != "All" and v == xy:
                                self.selected_main = None if self.selected_main == k else k
                                break
                elif self.active_panel == "sub":
                    if xy == lr.bf.STAT_FILTER_COORDS["All"]:
                        self.selected_sub = None
                    else:
                        for k, v in lr.bf.STAT_FILTER_COORDS.items():
                            if k != "All" and v == xy:
                                self.selected_sub = None if self.selected_sub == k else k
                                break
                elif self.filter_open and xy == lr.bf.STAT_FILTER_COORDS["All"]:
                    # 无子面板展开时点击 (720, 384) 会误触右侧排序栏「套装 (747, 399)」！
                    self.sort_corrupted = True

            def read_card_text(self) -> str:
                self._tapped_lock = False
                return self.read_left_card_text()

            def read_lock_icon_crop(self) -> Any:
                return _make_origin88_lock_crop(locked=self._tapped_lock)

        t_boots = _make_epic_item("p0_1_boots", gear="Boots", set_name="SpeedSet", main_type="Speed", main_val=9)
        t_imm = _make_epic_item("p0_2_imm", gear="Armor", set_name="ImmunitySet", main_type="Defense", main_val=60)
        t_hit1 = _make_epic_item("p0_3_hit1", gear="Weapon", set_name="HitSet", main_type="Attack", main_val=100)
        t_hit2 = _make_epic_item("p0_4_hit2", gear="Weapon", set_name="HitSet", main_type="Attack", main_val=100)
        t_unk = _make_epic_item("p0_5_unk", gear="Helmet", set_name="FutureUnknownSet", main_type="Health", main_val=540)
        raw_items = [t_boots, t_imm, t_hit1, t_hit2, t_unk]
        targets = [lr._normalize_target_item(x, action="lock") for x in raw_items]

        drv = StatefulFilterDriver(card_texts=[_card_text_for(x) for x in raw_items])
        sm = lr.LockStateMachine(
            targets,
            driver=drv,
            action="lock",
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["completed_count"], 5)

        # t_hit1 与 t_hit2 同为 (Weapon, HitSet, sub=Speed, hide_max=True) 复用筛选态，
        # 因此仅开关 4 次定位筛选 + 1 次批次结束收尾重置 = 5 次（0 次重复开关 15 步筛选面板）
        self.assertEqual(rep["filter_reused_count"], 1)
        self.assertEqual(len(drv.snapshots_at_close), 5)
        self.assertEqual(drv.snapshots_at_close[0]["set"], "SpeedSet")
        self.assertEqual(drv.snapshots_at_close[0]["main"], "Speed")
        self.assertEqual(drv.snapshots_at_close[0]["sub"], "Speed")

        # 右三速度鞋 -> 左三免疫衣服：main 必须被清空为 None，set 切为 ImmunitySet
        self.assertEqual(drv.snapshots_at_close[1]["set"], "ImmunitySet")
        self.assertIsNone(drv.snapshots_at_close[1]["main"])
        self.assertEqual(drv.snapshots_at_close[1]["sub"], "Speed")

        # 同组 HitSet 武器（t_hit1 与 t_hit2）共用第 3 次筛选快照，不重复开关
        self.assertEqual(drv.snapshots_at_close[2]["set"], "HitSet")
        self.assertIsNone(drv.snapshots_at_close[2]["main"])
        self.assertEqual(drv.snapshots_at_close[2]["sub"], "Speed")

        # 切到未知套装头盔：set 必须重置为 None（无 HitSet 残留）
        self.assertIsNone(drv.snapshots_at_close[3]["set"])
        self.assertIsNone(drv.snapshots_at_close[3]["main"])
        self.assertEqual(drv.snapshots_at_close[3]["sub"], "Speed")

        # 全批次结束收尾：筛选器全部回到 All（set=None, main=None, sub=None）且点回 All 部位页签
        self.assertEqual(drv.snapshots_at_close[4]["label"], "reset_close_filter")
        self.assertIsNone(drv.snapshots_at_close[4]["set"])
        self.assertIsNone(drv.snapshots_at_close[4]["main"])
        self.assertIsNone(drv.snapshots_at_close[4]["sub"])
        self.assertIn((lr.LOCK_COORDS["slot_tabs"]["All"], "reset_slot_all"), drv.taps)
        self.assertFalse(drv.sort_corrupted, "左三禁用主能力值下不得误触右侧排序栏")
        self.assertFalse(drv.modal_collision, "切下一个子面板前必须先收起上一个子面板")

    def test_24_p1_1_rank_check_and_set_description_truncation(self) -> None:
        # 1. 红装 +0 (Epic) 严禁误命中 英雄(Heroic) 卡面
        epic_target = _make_epic_item("rank_epic_1", rank="Epic", enhance=0)
        heroic_ocr = (
            "Lv.85 英雄 武器\n攻击力 100\n速度 4\n暴击率 5%\n暴击伤害 6%\n攻击力 7%\n"
            "装备分数 30\n速度套装(0/4)"
        )
        res_mismatch_rank = lr.verify_card_quintuple(epic_target, heroic_ocr)
        self.assertFalse(res_mismatch_rank["matched"])
        self.assertFalse(res_mismatch_rank["ok_rank"])

        # 同品质「传说」正常命中
        epic_ocr = heroic_ocr.replace("英雄", "传说")
        res_ok_rank = lr.verify_card_quintuple(epic_target, epic_ocr)
        self.assertTrue(res_ok_rank["matched"], res_ok_rank["reasons"])
        self.assertTrue(res_ok_rank["ok_rank"])

        # 2. 紫装 +0 (Heroic) 严禁误命中 传说(Epic) 卡面
        heroic_target = _make_epic_item(
            "rank_heroic_1",
            rank="Heroic",
            enhance=0,
            subs=[
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "AttackPercent", "value": 7},
            ],
        )
        res_h_vs_e = lr.verify_card_quintuple(heroic_target, epic_ocr)
        self.assertFalse(res_h_vs_e["matched"])
        self.assertFalse(res_h_vs_e["ok_rank"])

        # 3. 套装效果说明截断：目标要求副词条「暴击率 12%」，卡面副词条无暴击率，但下方套装描述写「暴击率 +12%」-> 必须拒绝！
        crit_target = _make_epic_item(
            "set_desc_leak_1",
            set_name="CriticalSet",
            rank="Epic",
            enhance=0,
            subs=[
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 12},
                {"type": "CriticalHitDamagePercent", "value": 6},
                {"type": "AttackPercent", "value": 7},
            ],
        )
        leaky_ocr = (
            "Lv.85 传说 武器\n攻击力 100\n速度 4\n防御力 8%\n暴击伤害 6%\n攻击力 7%\n"
            "装备分数 28\n暴击套装(0/2)\n暴击率 +12%"
        )
        res_leak = lr.verify_card_quintuple(crit_target, leaky_ocr)
        self.assertFalse(res_leak["matched"])
        self.assertFalse(res_leak["ok_substats"])

    def test_25_p1_2_heroic_and_rare_substat_min_required_by_enhance(self) -> None:
        # 紫装 +3/+6/+9/+11 仅 3 条副词条必须可正常命中；+12/+15 需 4 条
        subs3 = [
            {"type": "Speed", "value": 6},
            {"type": "CriticalHitChancePercent", "value": 8},
            {"type": "AttackPercent", "value": 12},
        ]
        for enh in (0, 3, 6, 9, 11):
            h_item = _make_epic_item(f"heroic_p{enh}", rank="Heroic", enhance=enh, subs=subs3)
            res = lr.verify_card_quintuple(h_item, _card_text_for(h_item))
            self.assertTrue(res["matched"], f"紫+{enh} 3 词条应通过: {res['reasons']}")

        h12_bad = _make_epic_item("heroic_p12_3sub", rank="Heroic", enhance=12, subs=subs3)
        self.assertFalse(lr.verify_card_quintuple(h12_bad, _card_text_for(h12_bad))["matched"])

        # 稀有装 Rare：<6 为 2 词条，<12 为 3 词条，>=12 为 4 词条
        subs2 = [
            {"type": "Speed", "value": 4},
            {"type": "AttackPercent", "value": 8},
        ]
        r3_ok = _make_epic_item("rare_p3", rank="Rare", enhance=3, subs=subs2)
        self.assertTrue(lr.verify_card_quintuple(r3_ok, _card_text_for(r3_ok))["matched"])
        r6_bad = _make_epic_item("rare_p6_2sub", rank="Rare", enhance=6, subs=subs2)
        self.assertFalse(lr.verify_card_quintuple(r6_bad, _card_text_for(r6_bad))["matched"])
        r9_ok = _make_epic_item("rare_p9_3sub", rank="Rare", enhance=9, subs=subs3)
        self.assertTrue(lr.verify_card_quintuple(r9_ok, _card_text_for(r9_ok))["matched"])

    def test_26_p2_1_lock_icon_edge_tint_tolerance_and_fail_closed(self) -> None:
        # 45x35=1575px ROI 边角轻微露色 50px (~3.17% < 8%) 不得脆性误熔断
        for locked_flag, expected in ((True, "locked"), (False, "unlocked")):
            crop = _make_origin88_lock_crop(locked=locked_flag, w=45, h=35, as_numpy=False)
            # 在前两行左上角写入 50px 紫/红卡顶部露色（max_c>=160 且非暖金非亮白）
            edge_tint = (190, 55, 195)
            injected = 0
            for r in range(2):
                for c in range(25):
                    crop[r][c] = edge_tint
                    injected += 1
            self.assertEqual(injected, 50)
            res_py = lr.detect_lock_icon_state(crop)
            self.assertEqual(res_py["state"], expected, f"50px 边角露色不应误熔断: {res_py}")
            if np is not None:
                res_np = lr.detect_lock_icon_state(np.array(crop, dtype=np.uint8))
                self.assertEqual(res_np["state"], expected)

        # 若异常遮挡色块达到 160px (~10.16% >= 8%) -> 必须严格 Fail-Closed 返回 unknown
        crop_occ = _make_origin88_lock_crop(locked=True, w=45, h=35, as_numpy=False)
        for r in range(4):
            for c in range(40):
                crop_occ[r][c] = CYAN_OVERLAY
        self.assertEqual(lr.detect_lock_icon_state(crop_occ)["state"], "unknown")

    def test_27_p2_2_checkbox_tap_readback_verification(self) -> None:
        class ReadbackCheckboxDriver(FakeLockDriver):
            def __init__(self, *, flip_ok: bool) -> None:
                super().__init__(card_texts=[], lock_crops=[_make_origin88_lock_crop(locked=True)])
                self.flip_ok = flip_ok
                self.cb_state = {"hide_equipped": False, "hide_max": False}
                self.read_cb_calls: list[str] = []

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if self.flip_ok:
                    if xy == lr.LOCK_COORDS["hide_equipped_box"]:
                        self.cb_state["hide_equipped"] = not self.cb_state["hide_equipped"]
                    elif xy == lr.LOCK_COORDS["hide_max_box"]:
                        self.cb_state["hide_max"] = not self.cb_state["hide_max"]

            def read_checkbox_crop(self, name: str) -> Any:
                self.read_cb_calls.append(name)
                return _make_checkbox_crop("checked_green" if self.cb_state[name] else "unchecked")

        # 1. 点击后翻转成功 -> 二次回读确认，无告警
        drv_ok = ReadbackCheckboxDriver(flip_ok=True)
        sm_ok = lr.LockStateMachine([], driver=drv_ok, dry_run=False)
        res_ok = sm_ok._apply_filter_checkboxes_idempotent(want_hide_equipped=True, want_hide_max=True)
        self.assertEqual(res_ok["hide_equipped"], "checked_by_tap_confirmed")
        self.assertEqual(res_ok["hide_max"], "checked_by_tap_confirmed")
        self.assertEqual(drv_ok.read_cb_calls.count("hide_equipped"), 2)
        self.assertEqual(drv_ok.read_cb_calls.count("hide_max"), 2)
        self.assertEqual(sm_ok.warnings, [])

        # 2. 点击后未翻转 -> 回读捕获并记录告警，不假阳性标记为已勾选
        drv_stuck = ReadbackCheckboxDriver(flip_ok=False)
        sm_stuck = lr.LockStateMachine([], driver=drv_stuck, dry_run=False)
        res_stuck = sm_stuck._apply_filter_checkboxes_idempotent(want_hide_equipped=True, want_hide_max=False)
        self.assertEqual(res_stuck["hide_equipped"], "check_unconfirmed")
        self.assertEqual(res_stuck["hide_max"], "already_unchecked_skipped")
        self.assertFalse(sm_stuck._filter_checkbox_state["hide_equipped"])
        self.assertEqual(len(sm_stuck.warnings), 1)
        self.assertIn("未确认翻转", sm_stuck.warnings[0])

    def test_28_p0_1_fribbels_plus15_main_projection_vs_live_plus0_card(self) -> None:
        # 1. 实屏铁证：Lv.85 +0 英雄武器实屏显示「攻击力 100」，Fribbels JSON 存 +15 投影值 500
        heroic_wep = _make_epic_item(
            "fribbels_p0_wep",
            gear="Weapon",
            set_name="SpeedSet",
            rank="Heroic",
            enhance=0,
            main_type="Attack",
            main_val=500,
            subs=[
                {"type": "AttackPercent", "value": 4},
                {"type": "Speed", "value": 3},
                {"type": "CriticalHitChancePercent", "value": 4},
            ],
        )
        live_wep_ocr = (
            "85 | 英雄武器 | 暗影短剑 | 攻击力 | 100 | 攻击力 | 4% | 速度 | 3 | 暴击率 | 4% | "
            "装备分数 | 21 | 速度套装(0/4)"
        )
        res_wep = lr.verify_card_quintuple(heroic_wep, live_wep_ocr)
        self.assertTrue(res_wep["matched"], res_wep["reasons"])

        # 2. Lv.85 +0 铠甲 (JSON 300 vs 实屏 60)、头盔 (JSON 2700 vs 实屏 540)、速度鞋 (JSON 40 vs 实屏 8)
        armor_p0 = _make_epic_item("fribbels_p0_arm", gear="Armor", enhance=0, main_type="Defense", main_val=300)
        armor_ocr = "85 | 传说铠甲 | 防御力 | 60 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        self.assertTrue(lr.verify_card_quintuple(armor_p0, armor_ocr)["matched"])

        helm_p0 = _make_epic_item("fribbels_p0_hlm", gear="Helmet", enhance=0, main_type="Health", main_val=2700)
        helm_ocr = "85 | 传说头盔 | 生命值 | 540 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        self.assertTrue(lr.verify_card_quintuple(helm_p0, helm_ocr)["matched"])

        boots_p0 = _make_epic_item("fribbels_p0_bts", gear="Boots", enhance=0, main_type="Speed", main_val=40)
        boots_ocr = "85 | 传说鞋子 | 速度 | 8 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        self.assertTrue(lr.verify_card_quintuple(boots_p0, boots_ocr)["matched"])

        # 3. 右三百分比 +0 (JSON 60% vs 实屏 12%) 必须严格区分 % vs 固定值，且仅核对首行防副属性顶替主属性
        ring_p0 = _make_epic_item("fribbels_p0_rng", gear="Ring", enhance=0, main_type="AttackPercent", main_val=60)
        ring_ok_ocr = "85 | 传说戒指 | 攻击力 | 12% | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        self.assertTrue(lr.verify_card_quintuple(ring_p0, ring_ok_ocr)["matched"])

        ring_flat_ocr = "85 | 传说戒指 | 攻击力 | 100 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        self.assertFalse(lr.verify_card_quintuple(ring_p0, ring_flat_ocr)["matched"])

        ring_wrong_first_row = (
            "85 | 传说戒指 | 生命值 | 12% | 攻击力 | 12% | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 速度套装(0/4)"
        )
        res_wrong_row = lr.verify_card_quintuple(ring_p0, ring_wrong_first_row)
        self.assertFalse(res_wrong_row["matched"])
        self.assertFalse(res_wrong_row["ok_main"])

        # 4. +6 过渡强化 (JSON 500 vs 实屏 260) 允许区间匹配；+15 满级仍严格精确校验数值
        wep_p6 = _make_epic_item("fribbels_p6_wep", gear="Weapon", enhance=6, main_type="Attack", main_val=500)
        wep_p6_ocr = "+6 | 85 | 传说武器 | 攻击力 | 260 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 速度套装(0/4)"
        self.assertTrue(lr.verify_card_quintuple(wep_p6, wep_p6_ocr)["matched"])

        wep_p15 = _make_epic_item("fribbels_p15_wep", gear="Weapon", enhance=15, main_type="Attack", main_val=515)
        wep_p15_wrong = "+15 | 88 | 传说武器 | 攻击力 | 500 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 速度套装(0/4)"
        self.assertFalse(lr.verify_card_quintuple(wep_p15, wep_p15_wrong)["matched"])

    def test_29_p0_2_origin88_slot_tabs_calibrated_coords(self) -> None:
        self.assertEqual(
            lr.LOCK_COORDS["slot_tabs"],
            {
                "All": (181, 118),
                "Weapon": (260, 116),
                "Helmet": (339, 118),
                "Armor": (421, 116),
                "Necklace": (499, 116),
                "Ring": (577, 120),
                "Boots": (655, 117),
            },
        )

    def test_30_p0_3_left_side_slots_never_tap_main_filter_or_sort_bar(self) -> None:
        # 1. 左三 (Weapon / Helmet / Armor) 严禁发出 open_main_panel / reset_main_all / main:* / (371,421)
        for left_gear, main_t in (("Weapon", "Attack"), ("Helmet", "Health"), ("Armor", "Defense")):
            it = _make_epic_item(f"left_{left_gear}", gear=left_gear, main_type=main_t, main_val=500)
            plan = lr.build_bag_lock_filter_plan(it)
            steps = [s["step"] for s in plan]
            xys = [s["xy"] for s in plan]
            self.assertNotIn("open_main_panel", steps, f"{left_gear} 不得点击禁用主能力值按钮")
            self.assertNotIn("reset_main_all", steps, f"{left_gear} 不得在未展开主属面板时点 (720,384)")
            self.assertFalse(any(st.startswith("main:") for st in steps))
            self.assertNotIn(lr.LOCK_COORDS["main_stat_btn"], xys)
            # set 与 sub 重置步骤均保留且各自紧跟 open_set_panel / open_sub_panel
            self.assertEqual(steps[steps.index("open_set_panel") + 1], "reset_set_all")
            self.assertEqual(steps[steps.index("open_sub_panel") + 1], "reset_sub_all")

        # 2. 右三 (Necklace / Ring / Boots) 正常执行 open_main_panel -> reset_main_all -> main:*
        for right_gear, main_t in (("Necklace", "CriticalHitDamagePercent"), ("Ring", "AttackPercent"), ("Boots", "Speed")):
            it = _make_epic_item(f"right_{right_gear}", gear=right_gear, main_type=main_t, main_val=60)
            plan = lr.build_bag_lock_filter_plan(it)
            steps = [s["step"] for s in plan]
            idx_m = steps.index("open_main_panel")
            self.assertEqual(steps[idx_m + 1], "reset_main_all")
            self.assertEqual(steps[idx_m + 2], f"main:{main_t}")

        # 3. 收尾重置计划先切 All (181,118) 再重置 set / main / sub
        reset_plan = lr.build_bag_filter_reset_plan()
        self.assertEqual(reset_plan[0]["step"], "reset_slot_all")
        self.assertEqual(reset_plan[0]["xy"], (181, 118))
        reset_steps = [s["step"] for s in reset_plan]
        self.assertIn("reset_open_main_panel", reset_steps)
        self.assertIn("reset_main_all", reset_steps)

    def test_31_checkboxes_strictly_before_subpanels_and_real_green_bgr(self) -> None:
        # 1. 真机实测绿色勾选 BGR 识别校验（Python + NumPy 双路径）：
        #    实测 16x16=256px：mean_bgr=[21.1, 103.0, 48.6], max G=202, G>110 & G>R+20 & G>B+20 约 112px
        real_green_flat = [(21, 178, 49) if i < 112 else (21, 45, 48) for i in range(256)]
        real_green_grid = [real_green_flat[r * 16 : (r + 1) * 16] for r in range(16)]
        mean_green_grid = _make_bgr_crop((21, 103, 49), w=16, h=16, as_numpy=False)
        for use_np in (False, True):
            if use_np and np is None:
                continue
            g1 = np.array(real_green_grid, dtype=np.uint8) if (use_np and np is not None) else real_green_grid
            g2 = np.array(mean_green_grid, dtype=np.uint8) if (use_np and np is not None) else mean_green_grid
            r1 = lr.detect_checkbox_state(g1)
            r2 = lr.detect_checkbox_state(g2)
            self.assertEqual(r1["state"], "checked", f"实屏分布绿勾须识别 checked: {r1}")
            self.assertEqual(r1["checked_pixels"], 112)
            self.assertEqual(r2["state"], "checked", f"实屏均值绿勾 BGR [21.1,103.0,48.6] 须识别 checked: {r2}")

        # 2. build_bag_lock_filter_plan 顺序校验：复选框在 view:detail 后、所有 open_*_panel 前且 wait_s>=0.75
        boots = _make_epic_item("ord_boots", gear="Boots", main_type="Speed", main_val=40, enhance=0)
        plan = lr.build_bag_lock_filter_plan(boots)
        steps = [s["step"] for s in plan]
        idx_view = steps.index("view:detail")
        idx_eq = steps.index("toggle_hide_equipped")
        idx_max = steps.index("toggle_hide_max")
        first_panel = min(steps.index("open_set_panel"), steps.index("open_main_panel"), steps.index("open_sub_panel"))
        self.assertLess(idx_view, idx_eq)
        self.assertLess(idx_eq, idx_max)
        self.assertLess(idx_max, first_panel)
        self.assertGreaterEqual(plan[idx_eq]["wait_s"], 0.75)
        self.assertGreaterEqual(plan[idx_max]["wait_s"], 0.75)

        # 3. 端到端状态机校验（带子面板模态层吞点击仿真）：复选框必须在任何子面板展开前完成勾选与回读
        class ModalSubpanelDriver(FakeLockDriver):
            def __init__(self, **kwargs: Any) -> None:
                super().__init__(**kwargs)
                self.tap_records: list[tuple[tuple[int, int], float, str]] = []
                self.subpanel_open: bool = False
                self.cb_state: dict[str, bool] = {"hide_equipped": False, "hide_max": False}

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                self.tap_records.append((xy, wait_s, label))
                if label in ("open_set_panel", "open_main_panel", "open_sub_panel"):
                    self.subpanel_open = True
                elif label in ("close_filter", "reset_close_filter"):
                    self.subpanel_open = False
                elif xy == lr.LOCK_COORDS["hide_equipped_box"] and not self.subpanel_open:
                    self.cb_state["hide_equipped"] = not self.cb_state["hide_equipped"]
                elif xy == lr.LOCK_COORDS["hide_max_box"] and not self.subpanel_open:
                    self.cb_state["hide_max"] = not self.cb_state["hide_max"]

            def read_checkbox_crop(self, name: str) -> Any:
                return real_green_grid if self.cb_state[name] else _make_checkbox_crop("unchecked")

            def read_card_text(self) -> str:
                self._tapped_lock = False
                return self.read_left_card_text()

            def read_lock_icon_crop(self) -> Any:
                return _make_origin88_lock_crop(locked=self._tapped_lock)

        wep = _make_epic_item("ord_wep", gear="Weapon", main_type="Attack", main_val=500, enhance=0)
        boots_ocr = "85 | 传说鞋子 | 速度 | 8 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        wep_ocr = "85 | 传说武器 | 攻击力 | 100 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | 装备分数 | 30 | 速度套装(0/4)"
        drv = ModalSubpanelDriver(card_texts=[boots_ocr, wep_ocr])
        sm = lr.LockStateMachine(
            [lr._normalize_target_item(boots, action="lock"), lr._normalize_target_item(wep, action="lock")],
            driver=drv,
            action="lock",
            dry_run=False,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["completed_count"], 2)
        self.assertEqual(rep["warnings"], [])
        self.assertTrue(drv.cb_state["hide_equipped"])
        self.assertTrue(drv.cb_state["hide_max"])

        labels = [rec[2] for rec in drv.tap_records]
        i_view = labels.index("view:detail")
        i_chk_eq = labels.index("check_hide_equipped")
        i_chk_max = labels.index("check_hide_max")
        i_first_panel = min(labels.index("open_set_panel"), labels.index("open_main_panel"), labels.index("open_sub_panel"))
        self.assertLess(i_view, i_chk_eq)
        self.assertLess(i_chk_eq, i_chk_max)
        self.assertLess(i_chk_max, i_first_panel)
        self.assertGreaterEqual(drv.tap_records[i_chk_eq][1], 0.75)
        self.assertGreaterEqual(drv.tap_records[i_chk_max][1], 0.75)

    def test_32_azimanak_rank_scale2_ocr_and_panel_popup_idempotency(self) -> None:
        from unittest.mock import MagicMock, patch

        # 1. Azimanak 传说头盔名称含「不屈的蜘蛛英雄」不得误判为同时含 Heroic
        azi_epic_helm = _make_epic_item(
            "azi_epic_1",
            gear="Helmet",
            set_name="ImmunitySet",
            rank="Epic",
            enhance=0,
            main_type="Health",
            main_val=2700,
            subs=[
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "CriticalHitDamagePercent", "value": 6},
                {"type": "HealthPercent", "value": 7},
            ],
        )
        azi_epic_ocr = (
            "85 | 传说头盔 | 不屈的蜘蛛英雄 | 生命值 | 540 | 速度 | 4 | 暴击率 | 5% | "
            "暴击伤害 | 6% | 生命值 | 7% | 装备分数 | 31 | 免疫套装(0/2)"
        )
        self.assertEqual(lr._detect_card_ranks(azi_epic_ocr), ["Epic"])
        res_azi_epic = lr.verify_card_quintuple(azi_epic_helm, azi_epic_ocr)
        self.assertTrue(res_azi_epic["matched"], res_azi_epic["reasons"])
        self.assertTrue(res_azi_epic["ok_rank"])

        # 异界传说头盔 + 不屈的蜘蛛英雄 -> 同样仅识别 Epic
        self.assertEqual(lr._detect_card_ranks("85 | 异界传说头盔 | 不屈的蜘蛛英雄 | 生命值 | 540"), ["Epic"])

        # 真机 12962997826 免疫套紫衣样本（scale=2 保留单数字 速度 2）精准识别 Heroic 并 5/5 命中
        live_12962997826 = _make_epic_item(
            "12962997826",
            gear="Armor",
            set_name="ImmunitySet",
            rank="Heroic",
            enhance=0,
            main_type="Defense",
            main_val=300,
            subs=[
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "Speed", "value": 2},
                {"type": "DefensePercent", "value": 7},
            ],
        )
        live_12962997826_ocr = (
            "85 | 英雄铠甲 | 不屈的蜘蛛英雄 | 胸甲 | 防御力 | 60 | 暴击率 | 5% | 速度 | 2 | "
            "防御力 | 7% | 装备分数 | 24 | 免疫套装(0/2)"
        )
        self.assertEqual(lr._detect_card_ranks(live_12962997826_ocr), ["Heroic"])
        res_1296 = lr.verify_card_quintuple(live_12962997826, live_12962997826_ocr)
        self.assertTrue(res_1296["matched"], res_1296["reasons"])

        # 2. AdbLockDriver.read_left_card_text 强制传 scale=2，且 read_filter_popup_text 读 (250,140,680,260)
        fake_disc = {
            "adb_path": "/mock/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {},
        }
        fake_ocr = MagicMock()
        fake_ocr.ocr_full.side_effect = ["card_2x", "显示内容 详细"]
        with patch.object(lr.fd, "discover_adb_and_nemu", return_value=fake_disc):
            adb_drv = lr.AdbLockDriver(capturer=object(), shell=object(), ocr_engine=fake_ocr)
        adb_drv.last_frame = "frame_x"
        self.assertEqual(adb_drv.read_left_card_text(), "card_2x")
        self.assertEqual(adb_drv.read_filter_popup_text(), "显示内容 详细")
        self.assertEqual(fake_ocr.ocr_full.call_args_list[0].args, ("frame_x", (840, 120, 1270, 680)))
        self.assertEqual(fake_ocr.ocr_full.call_args_list[0].kwargs, {"scale": 2})
        self.assertEqual(fake_ocr.ocr_full.call_args_list[1].args, ("frame_x", (250, 140, 680, 260)))

        # 3. 子面板配对收起（open_* -> ... -> close_*）校验
        boots = _make_epic_item("pair_boots", gear="Boots", main_type="Speed", main_val=40)
        plan = lr.build_bag_lock_filter_plan(boots)
        psteps = [s["step"] for s in plan]
        self.assertLess(psteps.index("open_set_panel"), psteps.index("close_set_panel"))
        self.assertLess(psteps.index("close_set_panel"), psteps.index("open_main_panel"))
        self.assertLess(psteps.index("open_main_panel"), psteps.index("close_main_panel"))
        self.assertLess(psteps.index("close_main_panel"), psteps.index("open_sub_panel"))
        self.assertLess(psteps.index("open_sub_panel"), psteps.index("close_sub_panel"))
        self.assertEqual(plan[psteps.index("close_set_panel")]["xy"], lr.LOCK_COORDS["set_btn"])
        self.assertEqual(plan[psteps.index("close_main_panel")]["xy"], lr.LOCK_COORDS["main_stat_btn"])
        self.assertEqual(plan[psteps.index("close_sub_panel")]["xy"], lr.LOCK_COORDS["substat_btn"])

        rsteps = [s["step"] for s in lr.build_bag_filter_reset_plan()]
        self.assertLess(rsteps.index("reset_close_set_panel"), rsteps.index("reset_open_main_panel"))
        self.assertLess(rsteps.index("reset_close_main_panel"), rsteps.index("reset_open_sub_panel"))
        self.assertLess(rsteps.index("reset_close_sub_panel"), rsteps.index("reset_close_filter"))

        # 4. 主筛选弹窗 open_filter / close_filter 幂等 OCR 守卫（防反关 / 防反开）
        class PopupGuardDriver(FakeLockDriver):
            def __init__(self, *, initially_open: bool, auto_close_on_sub: bool = False) -> None:
                super().__init__(
                    card_texts=[live_12962997826_ocr],
                    lock_crops=[_make_origin88_lock_crop(locked=True)],
                )
                self.popup_open = initially_open
                self.auto_close_on_sub = auto_close_on_sub

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if xy == lr.LOCK_COORDS["filter_btn"]:
                    self.popup_open = not self.popup_open
                elif self.auto_close_on_sub and label == "close_sub_panel":
                    # 模拟真机异常场景：在 close_filter 之前筛选弹窗已提前关闭
                    self.popup_open = False

            def read_filter_popup_text(self) -> str:
                return "显示内容 基本 分数 详细" if self.popup_open else "装备 背包 全部"

        # 场景 A：弹窗本就开着，且在 close_filter 前已意外关闭 -> open_filter 跳过不反关、close_filter 跳过绝不反开！
        drv_guard = PopupGuardDriver(initially_open=True, auto_close_on_sub=True)
        sm_guard = lr.LockStateMachine(
            [lr._normalize_target_item(live_12962997826, action="lock")],
            driver=drv_guard,
            action="lock",
            dry_run=False,
        )
        rep_g = sm_guard.run()
        self.assertEqual(rep_g["already_in_state_count"], 1)
        # 首件目标的 open_filter 与 close_filter 均被幂等守卫拦截，绝不误点 (911, 108)！
        self.assertFalse(any(t[1] == "open_filter" for t in drv_guard.taps))
        self.assertFalse(any(t[1] == "close_filter" for t in drv_guard.taps))
        self.assertFalse(drv_guard.popup_open)

    def test_33_group_by_gear_set_filter_reuse_and_scroll_back_to_top(self) -> None:
        w1 = _make_epic_item("g_w1", gear="Weapon", set_name="SpeedSet", enhance=0)
        h1 = _make_epic_item("g_h1", gear="Helmet", set_name="HitSet", enhance=0, main_type="Health", main_val=540)
        w2 = _make_epic_item(
            "g_w2",
            gear="Weapon",
            set_name="SpeedSet",
            enhance=0,
            subs=[
                {"type": "Speed", "value": 4},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "CriticalHitDamagePercent", "value": 6},
                {"type": "AttackPercent", "value": 8},
            ],
        )
        targets = [lr._normalize_target_item(x, action="lock") for x in (w1, h1, w2)]
        grouped = lr.group_lock_targets(targets)
        self.assertEqual([t["id"] for t in grouped], ["g_w1", "g_w2", "g_h1"])

        # 模拟 g_w1 在第 2 页才命中（触发翻页），随后同组 g_w2 仅点一次 slot_tab_top:Weapon 回顶，绝不重开筛选面板
        class ScrollReuseDriver(FakeLockDriver):
            def __init__(self) -> None:
                super().__init__(lock_crops=[_make_origin88_lock_crop(locked=False)])
                self.page = 0
                self.item_stage = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if label.startswith("slot_tab"):
                    self.page = 0
                elif xy == lr.LOCK_COORDS["lock_btn"]:
                    self._tapped_lock = True

            def swipe(self, s_xy, e_xy, duration_ms=300, wait_s=0.25, label="") -> None:
                super().swipe(s_xy, e_xy, duration_ms=duration_ms, wait_s=wait_s, label=label)
                self.page += 1

            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                return [{"cell_index": 0, "empty": False, "rank_color": "Epic", "score": None}]

            def read_card_text(self) -> str:
                self._tapped_lock = False
                if self.item_stage == 0:
                    if self.page == 1:
                        self.item_stage = 1
                        return _card_text_for(w1)
                    return _card_text_for(h1)
                if self.item_stage == 1:
                    self.item_stage = 2
                    return _card_text_for(w2)
                return _card_text_for(h1)

            def read_lock_icon_crop(self) -> Any:
                return _make_origin88_lock_crop(locked=self._tapped_lock)

        drv = ScrollReuseDriver()
        sm = lr.LockStateMachine(
            targets,
            driver=drv,
            action="lock",
            dry_run=False,
            max_grid_pages=2,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep = sm.run()
        self.assertEqual(rep["completed_count"], 3)
        self.assertEqual(rep["filter_reused_count"], 1)
        labels = [lbl for _, lbl in drv.taps]
        self.assertIn("slot_tab_top:Weapon", labels)
        # 仅 2 次 open_filter（g_w1 初始 + g_h1 切组）+ 1 次 reset_open_filter，同组 g_w2 为 0 次 open_filter
        self.assertEqual(labels.count("open_filter"), 2)

    def test_34_prescan_score_prefilter_and_all_empty_fallback_and_two_stage_quick_reject(self) -> None:
        target_it = _make_epic_item("fast_hit_1", gear="Weapon", set_name="SpeedSet", rank="Epic", enhance=0)
        target = lr._normalize_target_item(target_it, action="lock")
        wrong_it = _make_epic_item("wrong_65", gear="Weapon", set_name="SpeedSet", rank="Epic", enhance=15)

        # 1) 单帧预筛跳过 14 个空格/紫装/异分格，直达精确候选格；两段式快拒 65 分装(0 次重 OCR)，±4 容差内放行完整核验
        class FastPipelineDriver(FakeLockDriver):
            def __init__(self, *, all_empty: bool = False) -> None:
                super().__init__(lock_crops=[_make_origin88_lock_crop(locked=False)])
                self.all_empty = all_empty
                self.last_cell = -1
                self.tight_calls = 0
                self.full_calls = 0

            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                if self.all_empty:
                    return [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
                out = [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
                out[0] = {"cell_index": 0, "empty": False, "rank_color": "Heroic", "score": float(target["es"])}
                out[1] = {"cell_index": 1, "empty": False, "rank_color": "Epic", "score": 65.0}
                out[2] = {"cell_index": 2, "empty": False, "rank_color": "Epic", "score": float(target["es"]) - 0.5}
                out[3] = {"cell_index": 3, "empty": False, "rank_color": "Epic", "score": float(target["es"]) - 1.5}
                return out

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if label.startswith("bag_cell_p0_i"):
                    self.last_cell = int(label.split("_i")[-1])
                elif xy == lr.LOCK_COORDS["lock_btn"]:
                    self._tapped_lock = True

            def read_card_quick_probe(self) -> dict[str, str]:
                if self.all_empty:
                    return {"header": "", "score": ""}
                if self.last_cell == 2:
                    # 模拟官分实读 65 与目标偏差 >4 -> 第一段 14ms 直接快拒
                    return {"header": "+15 85 传说武器", "score": "65"}
                return {"header": "85 传说武器", "score": str(int(round(target["es"])) - 2)}

            def read_card_tight_text(self) -> str:
                self.tight_calls += 1
                self._tapped_lock = False
                if self.last_cell == 3 or (self.all_empty and self.last_cell == 0):
                    # 模拟收紧区未含套装名 -> 验证自动回退 full card 不漏检
                    return _card_text_for(target_it).replace("速度套", "")
                return _card_text_for(wrong_it)

            def read_card_text(self) -> str:
                self.full_calls += 1
                self._tapped_lock = False
                if self.last_cell == 3 or (self.all_empty and self.last_cell == 0):
                    return _card_text_for(target_it)
                return _card_text_for(wrong_it)

            def read_lock_icon_crop(self) -> Any:
                return _make_origin88_lock_crop(locked=self._tapped_lock)

        drv_fast = FastPipelineDriver(all_empty=False)
        sm_fast = lr.LockStateMachine(
            [target],
            driver=drv_fast,
            action="lock",
            dry_run=False,
            max_grid_pages=1,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep_fast = sm_fast.run()
        self.assertEqual(rep_fast["completed_count"], 1)
        self.assertEqual(rep_fast["prescan_skipped_cells"], 14)
        self.assertEqual(rep_fast["quick_rejected_cells"], 1)
        # 格 2 被 Stage-1 快拒，仅格 3 触发了 tight OCR + 缺套装兜底 full OCR
        self.assertEqual(drv_fast.tight_calls, 1)
        self.assertEqual(drv_fast.full_calls, 1)
        cell_taps = [lbl for _, lbl in drv_fast.taps if lbl.startswith("bag_cell_")]
        self.assertEqual(cell_taps, ["bag_cell_p0_i2", "bag_cell_p0_i3"])

        # 2) 全 16 格均判空时必须安全回退全页扫描，绝不漏检
        drv_empty = FastPipelineDriver(all_empty=True)
        sm_empty = lr.LockStateMachine(
            [target],
            driver=drv_empty,
            action="lock",
            dry_run=False,
            max_grid_pages=1,
            poll_interval_s=0.0,
            max_verify_polls=3,
        )
        rep_empty = sm_empty.run()
        self.assertEqual(rep_empty["completed_count"], 1)
        self.assertEqual(rep_empty["prescan_skipped_cells"], 0)

    def test_35_redteam_p0_4_level_p1_1_zero_miss_p1_2_tight_fallback_p1_3_filter_drift(self) -> None:
        # 1) P0-4: Stage-2 五元组校验强制核验装备等级 Lv{level}，杜绝 Lv85 误匹配 Lv88/Lv90
        it85 = _make_epic_item("lv85_only", level=85, enhance=0)
        ocr_lv88 = _card_text_for(it85).replace("Lv.85", "Lv.88")
        chk_lv = lr.verify_card_quintuple(it85, ocr_lv88)
        self.assertFalse(chk_lv["matched"])
        self.assertFalse(chk_lv["ok_level"])

        # 2) P1-1 & P1-2: 官分预筛漏判进入 fallback_non_empty 不丢弃；tight ROI 副词条裁切也统一回退全卡复核
        target = lr._normalize_target_item(it85, action="lock")

        class FallbackAndTightDriver(FakeLockDriver):
            def __init__(self) -> None:
                super().__init__(lock_crops=[_make_origin88_lock_crop(locked=False)])
                self.last_cell = -1
                self.full_calls = 0

            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                out = [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
                # 格 0 在 priority(±4内)但不是目标；格 1 官分 OCR 误读为 65(落入 fallback_non_empty)却是真目标！
                out[0] = {"cell_index": 0, "empty": False, "rank_color": "Epic", "score": float(target["es"])}
                out[1] = {"cell_index": 1, "empty": False, "rank_color": "Epic", "score": 65.0}
                return out

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if label.startswith("bag_cell_p0_i"):
                    self.last_cell = int(label.split("_i")[-1])
                elif xy == lr.LOCK_COORDS["lock_btn"]:
                    self._tapped_lock = True

            def read_card_tight_text(self) -> str:
                self._tapped_lock = False
                if self.last_cell == 1:
                    # 模拟收紧区裁掉最后一条副词条（套装仍在）-> 必须回退 full card 而非直接拒掉！
                    return _card_text_for(it85).replace("攻击力 7%", "")
                return "Lv.85 武器 攻击力 100 速度 2 速度套"

            def read_card_text(self) -> str:
                self.full_calls += 1
                self._tapped_lock = False
                return _card_text_for(it85) if self.last_cell == 1 else "Lv.85 武器 攻击力 100 速度 2 速度套"

            def read_lock_icon_crop(self) -> Any:
                return _make_origin88_lock_crop(locked=self._tapped_lock)

        drv_fb = FallbackAndTightDriver()
        rep_fb = lr.LockStateMachine(
            [target],
            driver=drv_fb,
            action="lock",
            dry_run=False,
            max_grid_pages=1,
            poll_interval_s=0.0,
            max_verify_polls=3,
        ).run()
        self.assertEqual(rep_fb["completed_count"], 1)
        self.assertGreaterEqual(drv_fb.full_calls, 2)

        # 3) P1-3: _last_right_main _UNSET 哨兵：左三 Weapon -> 右三 Ring(main 不在筛选表/None) 必复位主属面板；
        #    且复选框未确认翻转时 hide_max 记为 None，下件必重新核验不漂移
        w_left = lr._normalize_target_item(_make_epic_item("p13_wep", gear="Weapon", enhance=0), action="lock")
        r_right = lr._normalize_target_item(
            _make_epic_item("p13_ring", gear="Ring", enhance=0, main_type="UnknownMain", main_val=10),
            action="lock",
        )
        drv_p13 = FakeLockDriver(
            card_texts=[
                _card_text_for(w_left),
                "Lv.85 戒指 UnknownMain 10 速度 4 暴击率 5% 暴击伤害 6% 攻击力 7% 速度套",
            ],
            lock_crops=[_make_origin88_lock_crop(locked=True)],
        )
        sm_p13 = lr.LockStateMachine([w_left, r_right], driver=drv_p13, action="lock", dry_run=False)
        sm_p13.run()
        labels_p13 = [lbl for _, lbl in drv_p13.taps]
        self.assertIn("open_main_panel", labels_p13)
        self.assertIn("reset_main_all", labels_p13)

    def test_36_stage2_header_only_level_check_prevents_stat_collision(self) -> None:
        # P1-3: Lv88 装备固定属性/装备分数为 85 时，绝不可绕过 Lv85 校验
        it85 = _make_epic_item("p13_lv85", gear="Weapon", set_name="SpeedSet", rank="Epic", enhance=0)
        it85["level"] = 85
        it85["main"] = {"type": "Attack", "value": 425}
        target = lr._normalize_target_item(it85, action="lock")

        lv88_with_85_stat = (
            "88 | 传说武器 | 攻击力 | 85 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | "
            "装备分数 | 85 | 速度套(0/4)"
        )
        res_bad = lr.verify_left_card_quintuple(target, lv88_with_85_stat)
        self.assertFalse(res_bad["matched"])
        self.assertFalse(res_bad["ok_level"])

        # 卡头同时出现 88 与 85 冲突标准等级 -> 必须拒绝
        conflict_hdr = (
            "88 | 85 | 传说武器 | 攻击力 | 85 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | "
            "速度套(0/4)"
        )
        res_conf = lr.verify_left_card_quintuple(target, conflict_hdr)
        self.assertFalse(res_conf["matched"])
        self.assertFalse(res_conf["ok_level"])
        self.assertTrue(any("等级冲突" in r for r in res_conf["reasons"]))

        # 正常 +15 Lv85（含 +15 强化数字紧邻或管道分隔）必须通过
        it85_p15 = _make_epic_item("p13_lv85_15", gear="Weapon", set_name="SpeedSet", rank="Epic", enhance=15)
        it85_p15["level"] = 85
        it85_p15["main"] = {"type": "Attack", "value": 500}
        target_p15 = lr._normalize_target_item(it85_p15, action="lock")
        good_p15 = (
            "+15 | 85 | 传说武器 | 攻击力 | 500 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 6% | 攻击力 | 7% | "
            "速度套(0/4)"
        )
        res_ok = lr.verify_left_card_quintuple(target_p15, good_p15)
        self.assertTrue(res_ok["matched"], res_ok)
        self.assertTrue(res_ok["ok_level"])

    def test_37_end_of_list_swipe_stop_in_lock_runner(self) -> None:
        # 触底翻页停滑：翻页前后网格区 (105,135,785,660) diff < 2.0 立即停止翻页，不重扫 3 遍
        it = _make_epic_item("eol_lock_1", gear="Weapon", set_name="SpeedSet", rank="Epic", enhance=0)
        target = lr._normalize_target_item(it, action="lock")

        class _StaticLockDriver(FakeLockDriver):
            def __init__(self) -> None:
                super().__init__(card_texts=["Lv.85 武器 攻击力 100 速度 2 速度套"])
                self.last_frame = (
                    lr.fd.np.full((720, 1280, 3), 30, dtype=lr.fd.np.uint8)
                    if lr.fd.np is not None
                    else [[(30, 30, 30)] * 1280 for _ in range(720)]
                )

            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                return [{"cell_index": 0, "empty": False, "rank_color": "Epic", "score": None}]

            def refresh_frame(self) -> Any:
                return self.last_frame

        drv = _StaticLockDriver()
        rep = lr.LockStateMachine(
            [target],
            driver=drv,
            action="lock",
            dry_run=False,
            max_grid_pages=3,
            poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep["completed_count"], 0)
        self.assertEqual(len(drv.swipes), 1)


if __name__ == "__main__":
    unittest.main()
