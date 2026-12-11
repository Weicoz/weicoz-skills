#!/usr/bin/env python3
"""batch_enhancer.py 单元测试、工程细化验收与属性测试（纯标准库，确定性随机种子）。"""
from __future__ import annotations

import ast
import copy
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import tokenize
import unittest
from typing import Any
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import bag_finder as bf
import batch_enhancer as be
import e7_cli
import gear_eval as ge

STAT_TO_ICON = {
    "AttackPercent": "Attack",
    "Attack": "Attack",
    "HealthPercent": "Health",
    "Health": "Health",
    "DefensePercent": "Defense",
    "Defense": "Defense",
    "Speed": "Speed",
    "CriticalHitChancePercent": "CritChance",
    "CriticalHitDamagePercent": "CritDamage",
    "EffectivenessPercent": "Effectiveness",
    "EffectResistancePercent": "EffectResistance",
}
PCT_STATS = frozenset({
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
})
ROLL_RANGES = {
    "Speed": (2, 4),
    "AttackPercent": (4, 8),
    "HealthPercent": (4, 8),
    "DefensePercent": (4, 8),
    "CriticalHitChancePercent": (3, 5),
    "CriticalHitDamagePercent": (4, 7),
    "EffectivenessPercent": (4, 8),
    "EffectResistancePercent": (4, 8),
    "Attack": (33, 46),
    "Health": (157, 202),
    "Defense": (28, 35),
}


def _format_sub_text(stat_type: str, value: float, base_value: float, extra_rolls: int) -> str:
    pct = "%" if stat_type in PCT_STATS else ""
    iv = int(round(value))
    if extra_rolls <= 0:
        return f"{iv}{pct}"
    delta = max(1, int(round(value - base_value)))
    return f"{iv}{pct} (+{delta}{pct}) ({extra_rolls})"


def _make_icon_roi(templates: dict[str, Any], stat_type: str, *, pad: int = 0) -> list[list[int]]:
    icon_name = STAT_TO_ICON[stat_type]
    tpl = templates[icon_name]
    if pad <= 0:
        return [list(row) for row in tpl]
    roi = [[10] * (17 + 2 * pad) for _ in range(17 + 2 * pad)]
    for y in range(17):
        for x in range(17):
            roi[y + pad][x + pad] = tpl[y][x]
    return roi


class FakeBatchEnhanceDriver:
    """确定性批量强化模拟驱动，支持按阶段脚本演进、弹窗、粘滞勾选与故障注入。"""

    def __init__(
        self,
        card_trajectories: dict[int, dict[int, dict[str, Any]]],
        *,
        templates: dict[str, Any],
        initial_selected: dict[int, bool] | None = None,
        refund_popup_stages: set[int] | None = None,
        sticky_deselect_failures: dict[int, int] | None = None,
        settle_delay_polls: dict[int, int] | None = None,
        faults: dict[tuple[int, int], str] | None = None,
        rescan_recover_faults: set[tuple[int, int]] | None = None,
        use_real_icon_rois: bool = True,
        occlude_during_delay: bool = False,
        stage_land_override: dict[tuple[int, int], int] | None = None,
        glow_frames_before_deselect: dict[int, int] | None = None,
    ) -> None:
        self.trajectories = copy.deepcopy(card_trajectories)
        self.templates = templates
        self.selected: dict[int, bool] = {
            slot: (initial_selected[slot] if initial_selected and slot in initial_selected else True)
            for slot in card_trajectories
        }
        self.current_stage: dict[int, int] = {
            slot: min(stages.keys())
            for slot, stages in card_trajectories.items()
        }
        self.refund_popup_stages = set(refund_popup_stages or set())
        self.sticky_deselect_failures = dict(sticky_deselect_failures or {})
        self.settle_delay_polls = dict(settle_delay_polls or {})
        self.faults = dict(faults or {})
        self.rescan_recover_faults = set(rescan_recover_faults or set())
        self.use_real_icon_rois = use_real_icon_rois
        self.occlude_during_delay = occlude_during_delay
        self.stage_land_override = dict(stage_land_override or {})
        self.glow_frames_before_deselect = dict(glow_frames_before_deselect or {})

        self.taps: list[tuple[tuple[int, int], str]] = []
        self.refresh_count = 0
        self.pending_stage: int | None = None
        self.popup_active = False
        self.enhance_counts: dict[int, list[int]] = {slot: [] for slot in card_trajectories}
        self._polls_left = 0
        self._pending_target_stage: int | None = None
        self._fault_applied: set[tuple[int, int]] = set()
        self.rescan_calls: list[tuple[int, int]] = []
        self._toggle_to_slot = {
            be.get_slot_geometry(slot)["toggle_xy"]: slot
            for slot in card_trajectories
        }
        self._stage_xy_to_stage = {
            xy: stg for stg, xy in be.BATCH_COORDS["stage_buttons"].items()
        }

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        self.refresh_count += 1
        if self._pending_target_stage is not None:
            if self._polls_left > 0:
                self._polls_left -= 1
            else:
                tgt = self._pending_target_stage
                for slot, is_sel in self.selected.items():
                    if is_sel and self.current_stage[slot] < tgt:
                        landed = self.stage_land_override.get((slot, tgt), tgt)
                        self.current_stage[slot] = landed
                        self.enhance_counts[slot].append(landed)
                if tgt in self.refund_popup_stages:
                    self.popup_active = True
                    self.refund_popup_stages.discard(tgt)
                self._pending_target_stage = None
        return f"fake_frame_{self.refresh_count:04d}.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy == be.BATCH_COORDS["refund_popup_close"]:
            self.popup_active = False
            return
        if xy in self._stage_xy_to_stage:
            self.pending_stage = self._stage_xy_to_stage[xy]
            return
        if xy == be.BATCH_COORDS["enhance_btn"]:
            if self.pending_stage is None:
                raise AssertionError("未选阶段按钮直接点击了强化")
            tgt = self.pending_stage
            self._pending_target_stage = tgt
            self._polls_left = self.settle_delay_polls.get(tgt, 0)
            return
        if xy in self._toggle_to_slot:
            slot = self._toggle_to_slot[xy]
            rem = self.sticky_deselect_failures.get(slot, 0)
            if rem > 0:
                self.sticky_deselect_failures[slot] = rem - 1
                return
            self.selected[slot] = not self.selected[slot]
            return
        raise AssertionError(f"点击了未授权坐标: {xy} ({label})")

    def has_refund_popup(self) -> bool:
        return self.popup_active

    def read_card_selected(self, slot: int, *, refresh: bool = True) -> bool:
        if refresh:
            self.refresh_frame()
        return bool(self.selected[slot])

    def read_card_border_state(self, slot: int, *, refresh: bool = True) -> str:
        if refresh:
            self.refresh_frame()
        rem = self.glow_frames_before_deselect.get(slot, 0)
        if rem > 0:
            self.glow_frames_before_deselect[slot] = rem - 1
            return "great_success_glow"
        return "selected" if self.selected[slot] else "unselected"

    def read_card_enhance_text(self, slot: int) -> str:
        if self._pending_target_stage is not None and self.occlude_during_delay:
            return ""
        stg = self.current_stage[slot]
        if self.faults.get((slot, stg)) == "timeout":
            prev_stg = max(0, stg - 3)
            return "" if prev_stg == 0 else f"+{prev_stg}"
        return "" if stg == 0 else f"+{stg}"

    def _build_sub_rows(self, slot: int, stg: int) -> list[dict[str, Any]]:
        snap = self.trajectories[slot][stg]
        base_subs = {s["type"]: float(s["value"]) for s in self.trajectories[slot][min(self.trajectories[slot])]["substats"]}
        rows: list[dict[str, Any]] = []
        for idx, sub in enumerate(snap["substats"]):
            st_type = sub["type"]
            extra = max(0, int(sub.get("rolls", 1)) - 1)
            txt = _format_sub_text(st_type, float(sub["value"]), base_subs.get(st_type, float(sub["value"])), extra)
            row: dict[str, Any] = {"row_index": idx, "text": txt}
            if self.use_real_icon_rois:
                row["icon_roi"] = _make_icon_roi(self.templates, st_type)
            else:
                row["icon_base"] = STAT_TO_ICON[st_type]
            rows.append(row)
        return rows

    def read_card(self, slot: int) -> dict[str, Any]:
        if self._pending_target_stage is not None and self.occlude_during_delay:
            return {
                "slot": slot,
                "selected": self.selected[slot],
                "enhance_text": "",
                "score_text": "",
                "sub_rows": [
                    {"row_index": i, "icon_roi": [[10] * 17 for _ in range(17)], "text": ""}
                    for i in range(4)
                ],
            }
        stg = self.current_stage[slot]
        snap = self.trajectories[slot][stg]
        rows = self._build_sub_rows(slot, stg)
        fault = self.faults.get((slot, stg))
        if fault and (slot, stg) not in self._fault_applied:
            self._fault_applied.add((slot, stg))
            if fault == "unknown_icon":
                if self.use_real_icon_rois:
                    rows[0]["icon_roi"] = [[20] * 17 for _ in range(17)]
                else:
                    rows[0]["icon_base"] = "UNKNOWN"
            elif fault == "bad_text":
                rows[0]["text"] = "???%"
            elif fault == "empty_digit":
                rows[-1]["text"] = ""
            elif fault == "vanish_sub":
                rows.pop()
            elif fault == "regress_val":
                rows[0]["text"] = "1%" if "%" in rows[0]["text"] else "1"
            elif fault == "empty_badge":
                return {
                    "slot": slot,
                    "selected": self.selected[slot],
                    "enhance_text": "",
                    "score_text": str(int(snap.get("official_score", 30 + stg * 3))),
                    "sub_rows": rows,
                }
            elif fault == "plus_only_badge":
                return {
                    "slot": slot,
                    "selected": self.selected[slot],
                    "enhance_text": "+",
                    "score_text": str(int(snap.get("official_score", 30 + stg * 3))),
                    "sub_rows": rows,
                }
            elif fault == "timeout":
                prev_stg = max(0, stg - 3)
                return {
                    "slot": slot,
                    "selected": self.selected[slot],
                    "enhance_text": "" if prev_stg == 0 else f"+{prev_stg}",
                    "score_text": "30",
                    "sub_rows": rows,
                }
        return {
            "slot": slot,
            "selected": self.selected[slot],
            "enhance_text": "" if stg == 0 else f"+{stg}",
            "score_text": str(int(snap.get("official_score", 30 + stg * 3))),
            "sub_rows": rows,
        }

    def rescan_enhance_badge_2x(self, slot: int) -> str:
        self.rescan_calls.append((slot, -1))
        stg = self.current_stage[slot]
        if (slot, stg) in self.rescan_recover_faults:
            return f"t{stg}" if stg > 0 else ""
        fault = self.faults.get((slot, stg))
        if fault == "plus_only_badge":
            return "+"
        return ""

    def rescan_substat_row_2x(self, slot: int, row_index: int) -> str:
        self.rescan_calls.append((slot, row_index))
        stg = self.current_stage[slot]
        if (slot, stg) in self.rescan_recover_faults:
            true_rows = self._build_sub_rows(slot, stg)
            if 0 <= row_index < len(true_rows):
                return true_rows[row_index]["text"]
        # 未配置恢复时模拟重扫仍读出原坏值（触发 Fail-Closed）
        fault = self.faults.get((slot, stg))
        if fault == "empty_digit":
            return ""
        if fault == "bad_text":
            return "???%"
        if fault == "regress_val":
            true_rows = self._build_sub_rows(slot, stg)
            return "1%" if "%" in true_rows[row_index]["text"] else "1"
        return ""


def _make_good_epic_trajectory(slot: int, *, drop_at: int | None = None) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """构造 1 张 Lv85 红装速度套武器轨迹；若指定 drop_at (3/6/9/12)，该阶段起跳歪触发 ❌ 止损。"""
    if drop_at is None:
        base_subs = [
            {"type": "Speed", "value": 4, "rolls": 1},
            {"type": "AttackPercent", "value": 8, "rolls": 1},
            {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
            {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
        ]
    else:
        # 纯轨道 A 高分单固胚：未跳固定值前稳过绿线，一旦在 drop_at 跳入固定防立刻触发 ❌ 止损
        base_subs = [
            {"type": "AttackPercent", "value": 8, "rolls": 1},
            {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
            {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            {"type": "Defense", "value": 30, "rolls": 1},
        ]

    meta = {
        "slot": slot,
        "id": f"eq-{slot}",
        "name": f"测试武器{slot}",
        "set": "SpeedSet",
        "gear": "Weapon",
        "level": 85,
        "rank": "Epic",
        "enhance": 0,
        "main": {"type": "Attack", "value": 100},
        "substats": copy.deepcopy(base_subs),
    }

    traj: dict[int, dict[str, Any]] = {0: {"substats": copy.deepcopy(base_subs), "official_score": 32}}
    cur = copy.deepcopy(base_subs)
    for stg in be.STAGES:
        if drop_at is not None and stg >= drop_at:
            # 跳入固定防（单固定吸收跳点 rolls>=2，v2.2 必判 ❌ 止损）
            cur[3]["value"] += 30
            cur[3]["rolls"] += 1
        else:
            # 稳步高跳核心输出词条（绿灯直通）
            idx = 0 if stg in (3, 9) else (1 if stg in (6, 12) else 2)
            st_t = cur[idx]["type"]
            inc = 4 if st_t == "Speed" else (8 if st_t == "AttackPercent" else (5 if st_t == "CriticalHitChancePercent" else 7))
            cur[idx]["value"] += inc
            cur[idx]["rolls"] += 1
        traj[stg] = {"substats": copy.deepcopy(cur), "official_score": 32 + stg * 4}
    return meta, traj


def _make_blank_1280x720_rgb() -> list[list[tuple[int, int, int]]]:
    img = [[(8, 10, 16) for _ in range(1280)] for _ in range(720)]
    for slot in range(16):
        geo = be.get_slot_geometry(slot)
        xl, yt, xr, yb = geo["bbox"]
        for x in range(xl, xr + 1):
            img[yt][x] = (48, 50, 56)
            img[yb][x] = (52, 53, 59)
        for y in range(yt, yb + 1):
            img[y][xl] = (49, 51, 57)
            img[y][xr] = (26, 27, 33)
        # 绘制右上角白色锁按钮（绝不可导致误判为选中态）
        lx0, ly0, lx1, ly1 = geo["lock_btn_bbox"]
        for y in range(ly0, ly1):
            for x in range(lx0, lx1):
                img[y][x] = (245, 245, 245)
    return img


class TestBatchGeometryAndSelection(unittest.TestCase):
    def test_geometry_16_slots_and_icon_free_numeric_roi(self) -> None:
        self.assertNotIn("sell_btn", be.BATCH_COORDS)
        self.assertNotIn("extract_btn", be.BATCH_COORDS)
        for slot in range(16):
            geo = be.get_slot_geometry(slot)
            xl, yt, xr, yb = geo["bbox"]
            tx, ty = geo["toggle_xy"]
            lx0, ly0, lx1, ly1 = geo["lock_btn_bbox"]
            # toggle_xy 必须在卡片内部且远离右上锁按钮
            self.assertTrue(xl < tx < xr and yt < ty < yb)
            self.assertFalse(lx0 <= tx <= lx1 and ly0 <= ty <= ly1)
            self.assertGreaterEqual(lx0 - tx, 140)
            # 纯数字 ROI 左边界必须严格避开 17x17 图标右边界
            for iroi, troi in zip(geo["sub_icon_rois"], geo["sub_text_rois"]):
                self.assertEqual(troi[0], xl + 117)
                self.assertGreater(troi[0], iroi[0] + 17)

    def test_selection_pixel_detector(self) -> None:
        base = _make_blank_1280x720_rgb()
        for slot in range(16):
            self.assertFalse(be.is_card_selected(base, slot), f"未选中槽位 {slot} 误判为选中")

        # 实机标定四边亮青蓝外框（亮青白核 + 青蓝光晕）-> True
        img_cyan = copy.deepcopy(base)
        xl, yt, xr, yb = be.get_slot_geometry(1)["bbox"]
        for x in range(xl, xr + 1):
            img_cyan[yt - 1][x] = (5, 70, 108)
            img_cyan[yt][x] = (216, 245, 254)
            img_cyan[yt + 1][x] = (5, 72, 112)
            img_cyan[yb - 1][x] = (7, 74, 114)
            img_cyan[yb][x] = (216, 245, 254)
            img_cyan[yb + 1][x] = (8, 73, 109)
        for y in range(yt, yb + 1):
            img_cyan[y][xl] = (31, 95, 131)
            img_cyan[y][xl + 1] = (217, 246, 255)
            img_cyan[y][xl + 2] = (5, 72, 112)
            img_cyan[y][xr] = (16, 83, 123)
            img_cyan[y][xr + 1] = (217, 246, 255)
            img_cyan[y][xr + 2] = (4, 68, 104)
        self.assertTrue(be.is_card_selected(img_cyan, 1))
        self.assertFalse(be.is_card_selected(img_cyan, 0))
        self.assertFalse(be.is_card_selected(img_cyan, 2))

        # 仅单边出现青蓝噪声 -> False（必须多边一致命中）
        img_single = copy.deepcopy(base)
        xl2, yt2, xr2, _ = be.get_slot_geometry(2)["bbox"]
        for x in range(xl2, xr2 + 1):
            img_single[yt2][x] = (216, 245, 254)
        self.assertFalse(be.is_card_selected(img_single, 2))

        # 回归测试：未选中卡左侧装备缩略图区塞入亮绿/亮金/亮青蓝 24x24 色块，必须依然返回 False
        for color_name, rgb_val in (
            ("bright_green", (40, 210, 60)),
            ("bright_gold", (230, 185, 50)),
            ("bright_cyan", (20, 240, 255)),
        ):
            img_thumb = copy.deepcopy(base)
            xl3, yt3, _, _ = be.get_slot_geometry(5)["bbox"]
            for dy in range(18, 42):
                for dx in range(14, 38):
                    img_thumb[yt3 + dy][xl3 + dx] = rgb_val
            self.assertFalse(
                be.is_card_selected(img_thumb, 5),
                f"左侧缩略图塞入 {color_name} 24x24 色块被误判为选中态",
            )

    def test_parse_substat_line_and_edge_cases(self) -> None:
        r1 = be.parse_substat_line("16 (+11) (3)")
        self.assertEqual(r1, {"value": 16.0, "is_percent": False, "delta": 11.0, "extra_rolls": 3, "rolls": 4})
        r2 = be.parse_substat_line("23% (+16%) (2)")
        self.assertEqual(r2, {"value": 23.0, "is_percent": True, "delta": 16.0, "extra_rolls": 2, "rolls": 3})
        r3 = be.parse_substat_line("7%")
        self.assertEqual(r3, {"value": 7.0, "is_percent": True, "delta": 0.0, "extra_rolls": 0, "rolls": 1})
        r4 = be.parse_substat_line("15％（+7％）（1）")
        self.assertEqual(r4["rolls"], 2)
        self.assertTrue(r4["is_percent"])

        # FLT-228e8b523163: 紫装 +12 解锁第 4 条新副词条带 (new) / （NEW） 后缀
        r_new_pct = be.parse_substat_line("8% (new)")
        self.assertEqual(
            r_new_pct,
            {"value": 8.0, "is_percent": True, "delta": None, "extra_rolls": 0, "rolls": 1},
        )
        r_new_flat = be.parse_substat_line("4 (new)")
        self.assertEqual(
            r_new_flat,
            {"value": 4.0, "is_percent": False, "delta": None, "extra_rolls": 0, "rolls": 1},
        )
        r_new_fullwidth = be.parse_substat_line("8%（NEW）")
        self.assertEqual(
            r_new_fullwidth,
            {"value": 8.0, "is_percent": True, "delta": None, "extra_rolls": 0, "rolls": 1},
        )
        r_new_hp = be.parse_substat_line("170 (New)")
        self.assertEqual(r_new_hp["value"], 170.0)
        self.assertFalse(r_new_hp["is_percent"])
        self.assertIsNone(r_new_hp["delta"])
        self.assertEqual(r_new_hp["rolls"], 1)

        bad_cases = (
            "",
            "abc",
            "0%",
            "0% (new)",
            "8% (abc)",
            "8% (+4%) (0)",
            "8% (+4%) (1) (new)",
            "15% (+7) (1)",
            "10 (+12) (1)",
            "10 (+2) (9)",
            ">12 (+7) (2)",
        )
        for bad in bad_cases:
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                be.parse_substat_line(bad)
            self.assertEqual(ctx.exception.code, "PARSE_ERROR")


class TestBatchEnhanceStateMachine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.templates = bf.load_stat_icons()

    def test_normal_single_step_progression_to_15(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        m1, t1 = _make_good_epic_trajectory(1, drop_at=None)
        drv = FakeBatchEnhanceDriver({0: t0, 1: t1}, templates=self.templates)
        sm = be.BatchEnhanceStateMachine([m0, m1], drv, dry_run=False, templates=self.templates, poll_interval_s=0.0)
        report = sm.run()

        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["active_remaining"], 2)
        self.assertEqual(drv.enhance_counts[0], [3, 6, 9, 12, 15])
        self.assertEqual(drv.enhance_counts[1], [3, 6, 9, 12, 15])
        stage_taps = [lbl for _, lbl in drv.taps if lbl.startswith("select_stage:")]
        self.assertEqual(stage_taps, [
            "select_stage:+3", "select_stage:+6", "select_stage:+9",
            "select_stage:+12", "select_stage:+15",
        ])

    def test_stop_loss_at_every_checkpoint_auto_deselects_and_never_re_enhances(self) -> None:
        for drop_stage in (3, 6, 9, 12):
            m_keep, t_keep = _make_good_epic_trajectory(0, drop_at=None)
            m_drop, t_drop = _make_good_epic_trajectory(1, drop_at=drop_stage)
            drv = FakeBatchEnhanceDriver({0: t_keep, 1: t_drop}, templates=self.templates)
            sm = be.BatchEnhanceStateMachine(
                [m_keep, m_drop], drv, dry_run=False, templates=self.templates, poll_interval_s=0.0,
            )
            report = sm.run()
            self.assertEqual(report["status"], "completed")
            self.assertEqual(drv.enhance_counts[0], [3, 6, 9, 12, 15])
            expected_drop_enh = [s for s in be.STAGES if s <= drop_stage]
            self.assertEqual(drv.enhance_counts[1], expected_drop_enh, f"drop_stage=+{drop_stage} 违背止损不变量")
            self.assertFalse(drv.selected[1])
            card1 = [c for c in report["cards"] if c["slot"] == 1][0]
            self.assertEqual(card1["stopped_at_stage"], drop_stage)
            self.assertFalse(card1["active"])

    def test_deselect_retry_once_succeeds_and_double_fail_aborts_fail_closed(self) -> None:
        # 重试 1 次成功
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        m1, t1 = _make_good_epic_trajectory(1, drop_at=3)
        drv_ok = FakeBatchEnhanceDriver(
            {0: t0, 1: t1}, templates=self.templates, sticky_deselect_failures={1: 1},
        )
        sm_ok = be.BatchEnhanceStateMachine([m0, m1], drv_ok, dry_run=False, templates=self.templates, poll_interval_s=0.0)
        rep = sm_ok.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv_ok.enhance_counts[1], [3])

        # 连续 2 次仍选中 -> 必须 Fail-Closed 熔断，后续 +6 绝不点击强化
        drv_fail = FakeBatchEnhanceDriver(
            {0: t0, 1: t1}, templates=self.templates, sticky_deselect_failures={1: 5},
        )
        sm_fail = be.BatchEnhanceStateMachine(
            [m0, m1], drv_fail, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
            sm_fail.run()
        self.assertEqual(ctx.exception.code, "DESELECT_VERIFY_FAILED")
        self.assertEqual(drv_fail.enhance_counts[0], [3])
        self.assertEqual(drv_fail.enhance_counts[1], [3])

    def test_unknown_icon_fail_closed(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv = FakeBatchEnhanceDriver({0: t0}, templates=self.templates, faults={(0, 3): "unknown_icon"})
        sm = be.BatchEnhanceStateMachine([m0], drv, dry_run=False, templates=self.templates, poll_interval_s=0.0)
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "ICON_RECOGNITION_FAILED")
        self.assertEqual(drv.enhance_counts[0], [3])

    def test_vanished_substat_and_regressed_value_fail_closed(self) -> None:
        for fault_kind in ("vanish_sub", "regress_val"):
            m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
            drv = FakeBatchEnhanceDriver({0: t0}, templates=self.templates, faults={(0, 6): fault_kind})
            sm = be.BatchEnhanceStateMachine([m0], drv, dry_run=False, templates=self.templates, poll_interval_s=0.0)
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                sm.run()
            self.assertIn(ctx.exception.code, ("OCR_INVARIANT_VIOLATION", "PARSE_ERROR"))
            self.assertEqual(drv.enhance_counts[0], [3, 6])

    def test_stop_on_yellow_flag(self) -> None:
        # 构造在 +3 触发 ⚠️ 黄灯（而非 ❌ 红叉）的 Lv85 红装速度套武器
        base_subs = [
            {"type": "AttackPercent", "value": 5, "rolls": 1},
            {"type": "CriticalHitChancePercent", "value": 4, "rolls": 1},
            {"type": "CriticalHitDamagePercent", "value": 6, "rolls": 1},
            {"type": "EffectivenessPercent", "value": 6, "rolls": 1},
        ]
        meta = {
            "slot": 0, "id": "yel-0", "name": "黄灯件", "set": "SpeedSet", "gear": "Weapon",
            "level": 85, "rank": "Epic", "enhance": 0, "main": {"type": "Attack", "value": 100},
            "substats": copy.deepcopy(base_subs),
        }
        # +3 跳低 4% 效果命中 -> ES 约 36.2（处于 +3 黄灯区间 35..38）
        s3 = copy.deepcopy(base_subs)
        s3[3]["value"] = 10
        s3[3]["rolls"] = 2
        ev3 = ge.evaluate_piece({**meta, "enhance": 3, "substats": s3})
        self.assertTrue(ev3["verdict"].startswith("⚠️"), f"预期黄灯，实际: {ev3['verdict']}")
        s6 = copy.deepcopy(s3)
        s6[0]["value"] = 16
        s6[0]["rolls"] = 2
        traj = {
            0: {"substats": base_subs, "official_score": 31},
            3: {"substats": s3, "official_score": 36},
            6: {"substats": s6, "official_score": 48},
        }
        # 默认不传 stop_on_yellow -> 默认开启黄灯停手并自动取消勾选
        drv_default = FakeBatchEnhanceDriver({0: traj}, templates=self.templates)
        rep_default = be.BatchEnhanceStateMachine(
            [meta], drv_default, max_stage=6, dry_run=False,
            templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertTrue(rep_default["stop_on_yellow"])
        self.assertEqual(rep_default["status"], "completed_all_stopped")
        self.assertEqual(drv_default.enhance_counts[0], [3])
        self.assertFalse(drv_default.selected[0])
        self.assertIn("--allow-yellow", be.format_audit_summary(rep_default))

        drv_stop = FakeBatchEnhanceDriver({0: traj}, templates=self.templates)
        rep_stop = be.BatchEnhanceStateMachine(
            [meta], drv_stop, max_stage=6, stop_on_yellow=True, dry_run=False,
            templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_stop["status"], "completed_all_stopped")
        self.assertEqual(drv_stop.enhance_counts[0], [3])
        self.assertFalse(drv_stop.selected[0])

        drv_go = FakeBatchEnhanceDriver({0: traj}, templates=self.templates)
        rep_go = be.BatchEnhanceStateMachine(
            [meta], drv_go, max_stage=6, stop_on_yellow=False, dry_run=False,
            templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_go["status"], "completed")
        self.assertEqual(drv_go.enhance_counts[0], [3, 6])

    def test_refund_popup_auto_dismiss_and_timeout_fail_closed(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates, refund_popup_stages={3, 9, 15}, settle_delay_polls={6: 2},
        )
        rep = be.BatchEnhanceStateMachine(
            [m0], drv, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["refund_popups_closed"], 3)
        close_taps = [xy for xy, lbl in drv.taps if lbl == "close_refund_popup"]
        self.assertEqual(close_taps, [be.BATCH_COORDS["refund_popup_close"]] * 3)

        # 超时必须 Fail-Closed
        drv_to = FakeBatchEnhanceDriver({0: t0}, templates=self.templates, settle_delay_polls={3: 5})
        sm_to = be.BatchEnhanceStateMachine(
            [m0], drv_to, dry_run=False, templates=self.templates, max_settle_polls=2, poll_interval_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
            sm_to.run()
        self.assertEqual(ctx.exception.code, "STAGE_SETTLE_TIMEOUT")

    def test_dry_run_zero_taps_and_cli_smoke(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        m1, t1 = _make_good_epic_trajectory(1, drop_at=3)
        drv = FakeBatchEnhanceDriver({0: t0, 1: t1}, templates=self.templates)
        rep = be.BatchEnhanceStateMachine(
            [m0, m1], drv, max_stage=9, dry_run=True, templates=self.templates,
        ).run()
        self.assertEqual(rep["mode"], "dry-run")
        self.assertEqual(rep["status"], "dry_run_planned")
        self.assertEqual(drv.taps, [])
        summary = be.format_audit_summary(rep)
        self.assertIn("--dry-run", summary)

        # e7_cli.py batch-enhance --dry-run 子进程烟测
        cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
        with tempfile.TemporaryDirectory() as td:
            reg_path = os.path.join(td, "batch_reg.json")
            with open(reg_path, "w", encoding="utf-8") as f:
                json.dump({"cards": [m0, m1]}, f, ensure_ascii=False)
            proc = subprocess.run(
                [
                    sys.executable, cli_path, "batch-enhance",
                    "--registry", reg_path, "--stage", "mid_late",
                    "--max-stage", "9", "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["max_stage"], 9)
            self.assertTrue(payload["stop_on_yellow"])
            self.assertEqual(len(payload["cards"]), 2)

            # --allow-yellow 显式放行黄灯；与 --stop-on-yellow 同传时后者优先 Fail-Closed
            proc_allow = subprocess.run(
                [
                    sys.executable, cli_path, "batch-enhance",
                    "--registry", reg_path, "--allow-yellow", "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertFalse(json.loads(proc_allow.stdout)["stop_on_yellow"])

            proc_both = subprocess.run(
                [
                    sys.executable, cli_path, "batch-enhance",
                    "--registry", reg_path, "--allow-yellow", "--stop-on-yellow", "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertTrue(json.loads(proc_both.stdout)["stop_on_yellow"])

        ns = e7_cli.build_parser().parse_args([
            "batch-enhance", "--registry", "reg.json", "--max-stage", "12", "--allow-yellow", "--dry-run",
        ])
        self.assertEqual(ns.cmd, "batch-enhance")
        self.assertEqual(ns.max_stage, 12)
        self.assertTrue(ns.allow_yellow)
        self.assertFalse(ns.stop_on_yellow)

    def test_dry_run_never_taps_even_with_refund_popup_active(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv = FakeBatchEnhanceDriver({0: t0}, templates=self.templates)
        drv.popup_active = True
        sm = be.BatchEnhanceStateMachine(
            [m0], drv, max_stage=9, dry_run=True, templates=self.templates, poll_interval_s=0.0,
        )
        rep = sm.run()
        self.assertEqual(rep["mode"], "dry-run")
        self.assertEqual(drv.taps, [])
        self.assertEqual(rep["refund_popups_closed"], 0)
        self.assertTrue(drv.popup_active)
        self.assertGreaterEqual(len(rep["warnings"]), 1)
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
            sm._safe_tap((100, 100), label="illegal")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")

    def test_icon_threshold_floor_enforced(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv = FakeBatchEnhanceDriver({0: t0}, templates=self.templates)
        for bad_kwargs in (
            {"min_icon_score": 0.84, "min_icon_margin": 0.15},
            {"min_icon_score": 0.85, "min_icon_margin": 0.14},
            {"min_icon_score": 0.50, "min_icon_margin": 0.05},
            {"min_icon_score": float("nan"), "min_icon_margin": 0.15},
            {"min_icon_score": True, "min_icon_margin": 0.15},
        ):
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                be.BatchEnhanceStateMachine(
                    [m0], drv, dry_run=True, templates=self.templates, **bad_kwargs,
                )
            self.assertEqual(ctx.exception.code, "ICON_THRESHOLD_VIOLATION")

        # 构造后篡改属性也必须在匹配入口拦截
        sm = be.BatchEnhanceStateMachine(
            [m0], drv, dry_run=True, templates=self.templates, min_icon_score=0.85, min_icon_margin=0.15,
        )
        sm.min_icon_score = 0.70
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx2:
            sm._match_row_icon(0, 0, {"icon_base": "Speed", "icon_score": 0.99, "icon_margin": 0.50})
        self.assertEqual(ctx2.exception.code, "ICON_THRESHOLD_VIOLATION")

    def test_animation_occlusion_two_frames_then_settle_succeeds(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        sleeps: list[float] = []
        drv = FakeBatchEnhanceDriver(
            {0: t0},
            templates=self.templates,
            settle_delay_polls={3: 2},
            occlude_during_delay=True,
        )
        sm = be.BatchEnhanceStateMachine(
            [m0], drv, max_stage=6, dry_run=False, templates=self.templates,
            max_settle_polls=6, poll_interval_s=0.1, post_settle_wait_s=0.25,
            sleep_fn=sleeps.append,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv.enhance_counts[0], [3, 6])
        self.assertIn(0.25, sleeps)
        self.assertEqual(sleeps.count(0.1), 2)

        # 兼容无 read_card_enhance_text 方法的驱动：前 2 帧动画遮挡返回坏图标+空文本，第 3 帧落定仍成功
        class _LegacyDriverWrapper:
            def __init__(self, inner: FakeBatchEnhanceDriver) -> None:
                self._inner = inner

            def verify_environment(self) -> None:
                return self._inner.verify_environment()

            def refresh_frame(self) -> str:
                return self._inner.refresh_frame()

            def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
                self._inner.tap(xy, wait_s=wait_s, label=label)

            def has_refund_popup(self) -> bool:
                return self._inner.has_refund_popup()

            def read_card_selected(self, slot: int, *, refresh: bool = True) -> bool:
                return self._inner.read_card_selected(slot, refresh=refresh)

            def read_card(self, slot: int) -> dict[str, Any]:
                return self._inner.read_card(slot)

            def rescan_substat_row_2x(self, slot: int, row_index: int) -> str:
                return self._inner.rescan_substat_row_2x(slot, row_index)

        inner2 = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates, settle_delay_polls={3: 2}, occlude_during_delay=True,
        )
        rep2 = be.BatchEnhanceStateMachine(
            [m0], _LegacyDriverWrapper(inner2), max_stage=3, dry_run=False,
            templates=self.templates, max_settle_polls=5, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep2["status"], "completed")
        self.assertEqual(inner2.enhance_counts[0], [3])

    def test_mixed_initial_enhance_levels_0_and_6_stop_at_3_then_continue_to_9(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=3)
        m1, t1_full = _make_good_epic_trajectory(1, drop_at=None)
        m1["enhance"] = 6
        m1["substats"] = copy.deepcopy(t1_full[6]["substats"])
        t1 = {k: v for k, v in t1_full.items() if k >= 6}

        drv = FakeBatchEnhanceDriver({0: t0, 1: t1}, templates=self.templates)
        sm = be.BatchEnhanceStateMachine(
            [m0, m1], drv, max_stage=15, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv.enhance_counts[0], [3])
        self.assertEqual(drv.enhance_counts[1], [9, 12, 15])
        stage_taps = [lbl for _, lbl in drv.taps if lbl.startswith("select_stage:")]
        self.assertEqual(
            stage_taps,
            ["select_stage:+3", "select_stage:+9", "select_stage:+12", "select_stage:+15"],
        )

        # 若仍有 +3 激活卡，直接跳 +9 必须依然被守卫拦截
        m_a, t_a = _make_good_epic_trajectory(0, drop_at=None)
        m_a["enhance"] = 3
        m_a["substats"] = copy.deepcopy(t_a[3]["substats"])
        sm_guard = be.BatchEnhanceStateMachine(
            [m_a, m1], dry_run=True, templates=self.templates, poll_interval_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
            sm_guard._assert_single_step_transition(9)
        self.assertEqual(ctx.exception.code, "STAGE_TRANSITION_ERROR")

    def test_rare_blue_gear_rejected_in_registry(self) -> None:
        base_meta, _ = _make_good_epic_trajectory(0, drop_at=None)
        for rare_token in ("Rare", "rare", "蓝", "蓝装", "稀有"):
            bad = copy.deepcopy(base_meta)
            bad["rank"] = rare_token
            bad["substats"] = bad["substats"][:2]
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                be.normalize_registry_entry(bad)
            self.assertEqual(ctx.exception.code, "REGISTRY_CONFLICT")
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx2:
                be.BatchEnhanceStateMachine([bad], dry_run=True, templates=self.templates)
            self.assertEqual(ctx2.exception.code, "REGISTRY_CONFLICT")

    def test_empty_badge_plus0_stage0_sync_and_fail_closed_counterexamples(self) -> None:
        # a) 真实 +0 空徽章在阶段 0 同步通过并正常推进 +0 -> +3 -> +6
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv_ok = FakeBatchEnhanceDriver({0: t0}, templates=self.templates)
        self.assertEqual(drv_ok.read_card(0)["enhance_text"], "")
        rep = be.BatchEnhanceStateMachine(
            [m0], drv_ok, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(drv_ok.enhance_counts[0], [3, 6])

        # b) 登记 +0 空徽章但副词条带 (+4) (1) -> 与 +0 矛盾，必抛 PARSE_ERROR
        m_contradict, t_contradict = _make_good_epic_trajectory(0, drop_at=None)
        t_contradict[0]["substats"][0]["value"] = 8
        t_contradict[0]["substats"][0]["rolls"] = 2
        drv_b = FakeBatchEnhanceDriver({0: t_contradict}, templates=self.templates)
        # 手工构造 +0 阶段含 (+4) (1) 文本但徽章为空的观测帧
        obs_b = drv_b.read_card(0)
        obs_b["enhance_text"] = ""
        obs_b["sub_rows"][0]["text"] = "8 (+4) (1)"
        sm_b = be.BatchEnhanceStateMachine(
            [m_contradict], drv_b, max_stage=6, dry_run=True, templates=self.templates, poll_interval_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_b:
            sm_b._parse_observed_card(0, obs_b, allow_rescan=False, allow_empty_plus0=True)
        self.assertEqual(ctx_b.exception.code, "PARSE_ERROR")

        # c) 登记 +6 但阶段 0 徽章为空 -> 必抛 PARSE_ERROR
        m_p6, t_p6_full = _make_good_epic_trajectory(0, drop_at=None)
        m_p6["enhance"] = 6
        m_p6["substats"] = copy.deepcopy(t_p6_full[6]["substats"])
        t_p6 = {k: v for k, v in t_p6_full.items() if k >= 6}
        drv_c = FakeBatchEnhanceDriver({0: t_p6}, templates=self.templates, faults={(0, 6): "empty_badge"})
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_c:
            be.BatchEnhanceStateMachine(
                [m_p6], drv_c, max_stage=9, dry_run=True, templates=self.templates, poll_interval_s=0.0,
            ).run()
        self.assertEqual(ctx_c.exception.code, "PARSE_ERROR")

        # d) 强化至 +3 后徽章为空 -> 必抛 PARSE_ERROR（绝不复用 +0 豁免）
        m_p3, t_p3 = _make_good_epic_trajectory(0, drop_at=None)
        drv_d = FakeBatchEnhanceDriver({0: t_p3}, templates=self.templates, faults={(0, 3): "empty_badge"})
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_d:
            be.BatchEnhanceStateMachine(
                [m_p3], drv_d, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
            ).run()
        self.assertEqual(ctx_d.exception.code, "PARSE_ERROR")
        self.assertEqual(drv_d.enhance_counts[0], [3])

    def test_plus0_texture_noise_badge_strict_guard(self) -> None:
        # 1) +0 阶段 0 收到无数字且无 '+' 的装备纹理噪字（如 '刀'）且满足四重条件 -> 正常解析为 0
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv0 = FakeBatchEnhanceDriver({0: t0}, templates=self.templates)
        obs_noise = drv0.read_card(0)
        obs_noise["enhance_text"] = "刀"
        sm0 = be.BatchEnhanceStateMachine(
            [m0], drv0, max_stage=6, dry_run=True, templates=self.templates, poll_interval_s=0.0,
        )
        parsed_noise = sm0._parse_observed_card(0, obs_noise, allow_rescan=False, allow_empty_plus0=True)
        self.assertEqual(parsed_noise["enhance"], 0)

        # 2) +0 阶段 0 收到 '+'、'3'、'+3' 等含 '+' 或数字文本 -> 绝不误判为 0
        obs_plus_only = copy.deepcopy(obs_noise)
        obs_plus_only["enhance_text"] = "+"
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_plus:
            sm0._parse_observed_card(0, obs_plus_only, allow_rescan=False, allow_empty_plus0=True)
        self.assertEqual(ctx_plus.exception.code, "PARSE_ERROR")

        for badge_txt in ("3", "+3"):
            obs_num = copy.deepcopy(obs_noise)
            obs_num["enhance_text"] = badge_txt
            parsed_num = sm0._parse_observed_card(0, obs_num, allow_rescan=False, allow_empty_plus0=True)
            self.assertEqual(parsed_num["enhance"], 3)

        # 3) 登记 +9 或强化后 +3 收到 '刀' -> 必抛 PARSE_ERROR
        m_p9, t_p9_full = _make_good_epic_trajectory(0, drop_at=None)
        m_p9["enhance"] = 9
        m_p9["substats"] = copy.deepcopy(t_p9_full[9]["substats"])
        t_p9 = {k: v for k, v in t_p9_full.items() if k >= 9}
        drv_p9 = FakeBatchEnhanceDriver({0: t_p9}, templates=self.templates)
        obs_p9 = drv_p9.read_card(0)
        obs_p9["enhance_text"] = "刀"
        sm_p9 = be.BatchEnhanceStateMachine(
            [m_p9], drv_p9, max_stage=12, dry_run=True, templates=self.templates, poll_interval_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_p9:
            sm_p9._parse_observed_card(0, obs_p9, allow_rescan=False, allow_empty_plus0=True)
        self.assertEqual(ctx_p9.exception.code, "PARSE_ERROR")

        # 强化后 +3（allow_empty_plus0=False）收到 '刀' -> 必抛 PARSE_ERROR
        obs_after3 = copy.deepcopy(obs_noise)
        obs_after3["enhance_text"] = "刀"
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_after3:
            sm0._parse_observed_card(0, obs_after3, allow_rescan=False, allow_empty_plus0=False)
        self.assertEqual(ctx_after3.exception.code, "PARSE_ERROR")

    def test_enhance_badge_prefix_variants_and_2x_rescan_recovery(self) -> None:
        # 1) 常见 '+' 形近前缀（t/T/＋/十）准确解析，孤立前缀与越界严格抛 PARSE_ERROR
        self.assertEqual(be.parse_enhance_level("t6"), 6)
        self.assertEqual(be.parse_enhance_level("T12"), 12)
        self.assertEqual(be.parse_enhance_level("＋9"), 9)
        self.assertEqual(be.parse_enhance_level("十15"), 15)
        self.assertEqual(be.parse_enhance_level("+3"), 3)
        self.assertEqual(be.parse_enhance_level("MAX"), 15)
        for bad_badge in ("+", "＋", "t", "T", "十", "", "刀", "+16", "t99"):
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                be.parse_enhance_level(bad_badge)
            self.assertEqual(ctx.exception.code, "PARSE_ERROR")

        # 2) 原尺寸读出 '+' 时自动触发 2x 重扫并借 't6' 救回 +6，且记入 rescans 审计日志
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv_ok = FakeBatchEnhanceDriver(
            {0: t0},
            templates=self.templates,
            faults={(0, 6): "plus_only_badge"},
            rescan_recover_faults={(0, 6)},
        )
        rep_ok = be.BatchEnhanceStateMachine(
            [m0], drv_ok, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_ok["status"], "completed")
        self.assertEqual(drv_ok.enhance_counts[0], [3, 6])
        badge_rescans = [r for r in rep_ok["rescans"] if r.get("target") == "enhance_badge"]
        self.assertEqual(len(badge_rescans), 1)
        self.assertEqual(badge_rescans[0]["result"], "t6")

        # 3) 2x 重扫后仍为 '+' -> 严格 Fail-Closed 抛 PARSE_ERROR
        drv_fail = FakeBatchEnhanceDriver(
            {0: t0},
            templates=self.templates,
            faults={(0, 6): "plus_only_badge"},
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_fail:
            be.BatchEnhanceStateMachine(
                [m0], drv_fail, max_stage=9, dry_run=False, templates=self.templates, poll_interval_s=0.0,
            ).run()
        self.assertEqual(ctx_fail.exception.code, "PARSE_ERROR")
        self.assertEqual(drv_fail.enhance_counts[0], [3, 6])

    def test_great_success_cross_level_and_glow_border_guard(self) -> None:
        # a) +6 点 +9 触发大成功落 +10（与 +9 同里程碑 3 跳）-> 正常放行且下一阶段推 +12 -> +15
        m0, t0_full = _make_good_epic_trajectory(0, drop_at=None)
        m0["enhance"] = 6
        m0["substats"] = copy.deepcopy(t0_full[6]["substats"])
        t0 = {
            6: copy.deepcopy(t0_full[6]),
            10: copy.deepcopy(t0_full[9]),
            12: copy.deepcopy(t0_full[12]),
            15: copy.deepcopy(t0_full[15]),
        }
        drv_gs = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates, stage_land_override={(0, 9): 10},
        )
        rep_gs = be.BatchEnhanceStateMachine(
            [m0], drv_gs, max_stage=15, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_gs["status"], "completed")
        self.assertEqual(drv_gs.enhance_counts[0], [10, 12, 15])
        stage_taps = [lbl for _, lbl in drv_gs.taps if lbl.startswith("select_stage:")]
        self.assertEqual(stage_taps, ["select_stage:+9", "select_stage:+12", "select_stage:+15"])

        # b) +9 点 +12 提前触发大成功直落 +15 -> 正常评估收尾，绝不重复点 +15
        m1, t1_full = _make_good_epic_trajectory(0, drop_at=None)
        m1["enhance"] = 9
        m1["substats"] = copy.deepcopy(t1_full[9]["substats"])
        t1 = {
            9: copy.deepcopy(t1_full[9]),
            15: copy.deepcopy(t1_full[15]),
        }
        drv_early15 = FakeBatchEnhanceDriver(
            {0: t1}, templates=self.templates, stage_land_override={(0, 12): 15},
        )
        rep_early15 = be.BatchEnhanceStateMachine(
            [m1], drv_early15, max_stage=15, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_early15["status"], "completed")
        self.assertEqual(drv_early15.enhance_counts[0], [15])
        taps_early15 = [lbl for _, lbl in drv_early15.taps if lbl.startswith("select_stage:")]
        self.assertEqual(taps_early15, ["select_stage:+12"])
        self.assertEqual(rep_early15["steps"][-1]["cards"][0]["action"], "completed_15")

        # c) +0 点 +3 异常大跨级跳到 +9（超过 min(15, 3+3)=6）-> 仍必抛 STAGE_TRANSITION_ERROR
        m2, t2 = _make_good_epic_trajectory(0, drop_at=None)
        drv_jump = FakeBatchEnhanceDriver(
            {0: t2}, templates=self.templates, stage_land_override={(0, 3): 9},
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_jump:
            be.BatchEnhanceStateMachine(
                [m2], drv_jump, max_stage=15, dry_run=False, templates=self.templates, poll_interval_s=0.0,
            ).run()
        self.assertEqual(ctx_jump.exception.code, "STAGE_TRANSITION_ERROR")

        # d) 大成功亮紫白光效边框 RGB=(180,170,235) 绝不被误判为真未选中，等待消散后再取消勾选
        img_glow = _make_blank_1280x720_rgb()
        xl, yt, xr, yb = be.get_slot_geometry(2)["bbox"]
        for x in range(xl, xr + 1):
            for y in (yt - 1, yt, yt + 1, yb - 1, yb, yb + 1):
                img_glow[y][x] = (180, 170, 235)
        for y in range(yt, yb + 1):
            for x in (xl, xl + 1, xl + 2, xr, xr + 1, xr + 2):
                img_glow[y][x] = (180, 170, 235)
        self.assertEqual(be.get_card_border_state(img_glow, 2), "great_success_glow")
        self.assertFalse(be.is_card_unselected(img_glow, 2))
        self.assertTrue(be.is_card_unselected(img_glow, 0))

        # 模拟止损时前 2 帧处于大成功紫白光效，绝不可跳过取消勾选；第 3 帧恢复选中态后正常点击取消勾选
        m_stop, t_stop = _make_good_epic_trajectory(0, drop_at=3)
        drv_glow = FakeBatchEnhanceDriver(
            {0: t_stop}, templates=self.templates, glow_frames_before_deselect={0: 2},
        )
        sm_glow = be.BatchEnhanceStateMachine(
            [m_stop], drv_glow, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        )
        rep_glow = sm_glow.run()
        self.assertEqual(rep_glow["status"], "completed_all_stopped")
        self.assertFalse(drv_glow.selected[0])
        deselect_taps = [lbl for _, lbl in drv_glow.taps if lbl.startswith("deselect:")]
        self.assertEqual(len(deselect_taps), 1)
        # 默认 post_settle_wait_s >= 1.5s（非零 poll_interval_s 实机模式）
        sm_def = be.BatchEnhanceStateMachine([m_stop], drv_glow, dry_run=True, templates=self.templates)
        self.assertGreaterEqual(sm_def.post_settle_wait_s, 1.5)

    def test_audit_persistence_completed_aborted_and_cli_flags(self) -> None:
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        m1, t1 = _make_good_epic_trajectory(1, drop_at=3)
        with tempfile.TemporaryDirectory() as td:
            # 1) 正常完成：仅指定 out_dir 时自动落盘 batch_audit_<ts>.json + .md
            out_ok = os.path.join(td, "wave_ok")
            drv_ok = FakeBatchEnhanceDriver({0: t0, 1: t1}, templates=self.templates)
            sm_ok = be.BatchEnhanceStateMachine(
                [m0, m1], drv_ok, max_stage=9, dry_run=False,
                wave_label="wave2-speed-lv88", out_dir=out_ok,
                templates=self.templates, poll_interval_s=0.0,
            )
            rep_ok = sm_ok.run()
            self.assertIsNotNone(sm_ok.last_audit_files)
            assert sm_ok.last_audit_files is not None
            jpath, mpath = sm_ok.last_audit_files
            self.assertTrue(os.path.isfile(jpath))
            self.assertTrue(os.path.isfile(mpath))
            with open(jpath, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["schema_version"], "1.0")
            self.assertEqual(saved["rule_version"], ge.RULE_VERSION)
            self.assertTrue(saved["timestamp_iso"])
            self.assertIsInstance(saved["duration_s"], float)
            self.assertEqual(saved["wave_label"], "wave2-speed-lv88")
            self.assertEqual(saved["status"], "completed")
            self.assertEqual(len(saved["steps"]), len(rep_ok["steps"]))
            with open(mpath, encoding="utf-8") as f:
                md_text = f.read()
            self.assertIn("wave2-speed-lv88", md_text)

            # 2) 中途触发 BatchEnhanceSafetyError 熔断时必须保底落盘 status='aborted' + error + 已完成 steps/cards
            abort_json = os.path.join(td, "aborted_wave.json")
            drv_ab = FakeBatchEnhanceDriver(
                {0: t0}, templates=self.templates, faults={(0, 6): "unknown_icon"},
            )
            sm_ab = be.BatchEnhanceStateMachine(
                [m0], drv_ab, max_stage=12, dry_run=False,
                wave_label="wave-abort-test", audit_log=abort_json,
                templates=self.templates, poll_interval_s=0.0,
            )
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_ab:
                sm_ab.run()
            self.assertEqual(ctx_ab.exception.code, "ICON_RECOGNITION_FAILED")
            self.assertTrue(os.path.isfile(abort_json))
            self.assertTrue(os.path.isfile(os.path.join(td, "aborted_wave.md")))
            with open(abort_json, encoding="utf-8") as f:
                ab_data = json.load(f)
            self.assertEqual(ab_data["status"], "aborted")
            self.assertEqual(ab_data["wave_label"], "wave-abort-test")
            self.assertEqual(ab_data["error"]["code"], "ICON_RECOGNITION_FAILED")
            self.assertIn("message", ab_data["error"])
            self.assertIn("details", ab_data["error"])
            # 熔断发生在 +6，阶段 0 初审与 +3 阶段已完成步骤均必须完整保留
            phases = [(s["phase"], s["stage"]) for s in ab_data["steps"]]
            self.assertIn(("initial_eval", 0), phases)
            self.assertIn(("enhance_stage", 3), phases)
            self.assertEqual(ab_data["cards"][0]["final_enhance"], 3)

            # 3) CLI --audit-log 与 --wave-label 绑定验证（子进程 dry-run）
            reg_path = os.path.join(td, "reg.json")
            cli_audit = os.path.join(td, "cli_audit.json")
            with open(reg_path, "w", encoding="utf-8") as f:
                json.dump({"cards": [m0, m1]}, f, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable, cli_path, "batch-enhance",
                    "--registry", reg_path, "--audit-log", cli_audit,
                    "--wave-label", "cli-wave-9", "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            cli_payload = json.loads(proc.stdout)
            self.assertEqual(cli_payload["wave_label"], "cli-wave-9")
            self.assertEqual(cli_payload["schema_version"], "1.0")
            self.assertTrue(os.path.isfile(cli_audit))
            self.assertTrue(os.path.isfile(os.path.join(td, "cli_audit.md")))

        ns = e7_cli.build_parser().parse_args([
            "batch-enhance", "--registry", "reg.json",
            "--audit-log", "out.json", "--wave-label", "wave-x", "--dry-run",
        ])
        self.assertEqual(ns.audit_log, "out.json")
        self.assertEqual(ns.wave_label, "wave-x")

    def test_refund_popup_whitespace_split_ocr_detection(self) -> None:
        for spaced_text in ("获得 奖励", "获  得\t奖\n励", "点击 关闭", "点 击\u3000关 闭"):
            drv = be.AdbBatchEnhanceDriver(
                serial="127.0.0.1:16384",
                popup_ocr_fn=lambda _path, _roi, txt=spaced_text: txt,
            )
            drv._frame_path = "dummy.png"
            drv._gray_cache = [[0]]
            self.assertTrue(drv.has_refund_popup(), f"未能识别带空白拆字弹窗: {spaced_text!r}")
        drv_neg = be.AdbBatchEnhanceDriver(
            serial="127.0.0.1:16384",
            popup_ocr_fn=lambda _path, _roi: "批量 强化 进行中",
        )
        drv_neg._frame_path = "dummy.png"
        drv_neg._gray_cache = [[0]]
        self.assertFalse(drv_neg.has_refund_popup())


class TestEngineeringRefinements(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.templates = bf.load_stat_icons()

    def test_single_frame_batch_read_and_cpu_ocr_singleton_reuse(self) -> None:
        be.reset_shared_cpu_ocr()
        created = 0

        def _fake_factory() -> be.CpuOcrEngine:
            nonlocal created
            created += 1
            return be.CpuOcrEngine("fake-cpu", lambda _p: "8%")

        with tempfile.TemporaryDirectory() as td:
            # 写入 1280x720 灰度 PNG 模拟截屏
            shot_path = os.path.join(td, "frame.png")
            gray = [[15] * 1280 for _ in range(720)]
            be.write_gray_png(shot_path, gray)

            with mock.patch("adb_cleaner.capture_screen", return_value=(shot_path, "nemu_ipc")) as m_cap:
                drv = be.AdbBatchEnhanceDriver(
                    adb="adb", serial="127.0.0.1:16384", out_dir=td, ocr_factory=_fake_factory,
                )
                drv.refresh_frame()
                for slot in range(4):
                    card = drv.read_card(slot)
                    self.assertEqual(len(card["sub_rows"]), 4)
                    # 验证同帧读取 4 张卡只抓了 1 帧
                    self.assertEqual(m_cap.call_count, 1)
                    self.assertEqual(drv.capture_count, 1)

                # 再执行 2x 重扫：仍不重新抓帧，且全局 CPU OCR 单例只初始化过 1 次
                res = drv.rescan_substat_row_2x(0, 2)
                self.assertEqual(res, "8%")
                self.assertEqual(m_cap.call_count, 1)
                self.assertEqual(created, 1)
                self.assertEqual(be.get_shared_cpu_ocr_init_count(), 1)
        be.reset_shared_cpu_ocr()

    def test_preprocess_numeric_roi_2x_geometry_and_contrast(self) -> None:
        raw_roi = [[12] * 30 for _ in range(21)]
        for y in range(6, 15):
            for x in range(10, 16):
                raw_roi[y][x] = 160
        out = be.preprocess_numeric_roi_2x(raw_roi, scale=2, pad=12, bg_value=0)
        self.assertEqual(len(out), 21 * 2 + 24)
        self.assertEqual(len(out[0]), 30 * 2 + 24)
        # 四周留白为 0
        self.assertEqual(out[0][0], 0)
        self.assertEqual(out[-1][-1], 0)
        # 中心数字区对比度被拉伸到接近 255
        self.assertGreaterEqual(max(v for row in out for v in row), 240)

    def test_2x_rescan_recovers_empty_digit_and_regressed_value_or_fails_closed(self) -> None:
        # 场景 A：个位数初次读空 -> 2x 单行重扫救回 -> 正常完成
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        drv_a = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates,
            faults={(0, 3): "empty_digit"}, rescan_recover_faults={(0, 3)},
        )
        rep_a = be.BatchEnhanceStateMachine(
            [m0], drv_a, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_a["status"], "completed")
        self.assertEqual(len(rep_a["rescans"]), 1)
        self.assertEqual(rep_a["rescans"][0]["reason"], "empty_text")

        # 场景 B：数值倒退触发 validate_enhance_ocr_transition -> 2x 单行重扫救回 -> 正常完成
        drv_b = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates,
            faults={(0, 6): "regress_val"}, rescan_recover_faults={(0, 6)},
        )
        rep_b = be.BatchEnhanceStateMachine(
            [m0], drv_b, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_b["status"], "completed")
        self.assertGreaterEqual(len(rep_b["rescans"]), 1)
        self.assertEqual(rep_b["rescans"][0]["reason"], "transition_violation")

        # 场景 C：2x 重扫后仍然为空/失败 -> 严格 Fail-Closed 熔断停机
        drv_c = FakeBatchEnhanceDriver(
            {0: t0}, templates=self.templates, faults={(0, 3): "empty_digit"},
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_c:
            be.BatchEnhanceStateMachine(
                [m0], drv_c, max_stage=6, dry_run=False, templates=self.templates, poll_interval_s=0.0,
            ).run()
        self.assertEqual(ctx_c.exception.code, "PARSE_ERROR")
        self.assertEqual(len(drv_c.rescan_calls), 1)
        self.assertEqual(drv_c.enhance_counts[0], [3])

    def test_pponnxcr_text_parser_and_cpu_backend_adapter(self) -> None:
        self.assertEqual(
            be._extract_pponnxcr_text([{"text": "16 (+11) (3)", "score": 0.96}]),
            "16 (+11) (3)",
        )
        self.assertEqual(
            be._extract_pponnxcr_text([{"text": "low_noise", "score": 0.2}, {"text": "7%", "score": 0.99}]),
            "7%",
        )
        self.assertEqual(be._extract_pponnxcr_text(("8%", 0.92)), "8%")
        self.assertEqual(be._extract_pponnxcr_text(("8%", 0.10)), "")

        class _FakeBox:
            def __init__(self, ocr_text: str, score: float) -> None:
                self.ocr_text = ocr_text
                self.score = score

        self.assertEqual(be._extract_pponnxcr_text([_FakeBox("+15", 0.99)]), "+15")

        # 模拟 pponnxcr 模块加载与纯 CPU provider 强制锁定 + ocr_single_line 回退
        class _FakePred:
            def __init__(self) -> None:
                self._provs = ["CUDAExecutionProvider", "CPUExecutionProvider"]

            def get_providers(self) -> list[str]:
                return list(self._provs)

            def set_providers(self, provs: list[str]) -> None:
                self._provs = list(provs)

        class _FakeComp:
            def __init__(self) -> None:
                self.predictor = _FakePred()

        class _FakeTextSystem:
            def __init__(self, lang: str) -> None:
                self.lang = lang
                self.text_detector = _FakeComp()
                self.text_recognizer = _FakeComp()
                self.calls = 0

            def detect_and_ocr(self, _img: Any) -> list[dict[str, Any]]:
                self.calls += 1
                if self.calls == 1:
                    return [{"text": "23% (+16%) (2)", "score": 0.94}]
                return []

            def ocr_single_line(self, _img: Any) -> tuple[str, float]:
                return ("7%", 0.95)

        fake_mod = type(sys)("pponnxcr")
        created_sys: list[_FakeTextSystem] = []

        def _make_ts(lang: str) -> _FakeTextSystem:
            ts = _FakeTextSystem(lang)
            created_sys.append(ts)
            return ts

        fake_mod.TextSystem = _make_ts  # type: ignore[attr-defined]
        be.reset_shared_cpu_ocr()
        try:
            with mock.patch.dict(sys.modules, {"pponnxcr": fake_mod}):
                with mock.patch.object(be, "_load_bgr_array", return_value="dummy_img"):
                    eng = be.get_shared_cpu_ocr()
                    self.assertEqual(eng.backend_name, "pponnxcr-cpu")
                    self.assertEqual(created_sys[0].lang, "zhs")
                    self.assertEqual(created_sys[0].text_detector.predictor.get_providers(), ["CPUExecutionProvider"])
                    self.assertEqual(created_sys[0].text_recognizer.predictor.get_providers(), ["CPUExecutionProvider"])
                    self.assertEqual(eng.recognize_path("a.png"), "23% (+16%) (2)")
                    # detect_and_ocr 返回空时自动回退 ocr_single_line
                    self.assertEqual(eng.recognize_path("b.png"), "7%")
                    self.assertEqual(be.get_shared_cpu_ocr_init_count(), 1)
        finally:
            be.reset_shared_cpu_ocr()

    def test_verify_resolution_rotated_landscape_and_refresh_frame_bounds(self) -> None:
        import adb_cleaner as ac

        # 1) wm size 720x1280 + dumpsys display 横屏 real 1280 x 720 & rotation 1 -> 通过
        disp_land = (
            "mBaseDisplayInfo=DisplayInfo{real 720 x 1280, rotation 0}\n"
            "mOverrideDisplayInfo=DisplayInfo{real 1280 x 720, app 1280 x 720, rotation 1}\n"
        )
        with mock.patch("adb_cleaner._run_adb", side_effect=["Physical size: 720x1280", disp_land]):
            ok, msg = ac._verify_resolution_1280x720("adb", "127.0.0.1:16384")
        self.assertTrue(ok)
        self.assertEqual(msg, "1280x720 (rotated from 720x1280)")

        # 2) wm size 720x1280 + dumpsys display 竖屏 rotation 0 -> 拒绝
        disp_port = "mOverrideDisplayInfo=DisplayInfo{real 720 x 1280, app 720 x 1280, rotation 0}\n"
        with mock.patch("adb_cleaner._run_adb", side_effect=["Physical size: 720x1280", disp_port]):
            ok2, msg2 = ac._verify_resolution_1280x720("adb", "127.0.0.1:16384")
        self.assertFalse(ok2)
        self.assertEqual(msg2, "720x1280 (portrait)")

        # 3) wm size 1920x1080 -> 拒绝
        with mock.patch("adb_cleaner._run_adb", return_value="Physical size: 1920x1080"):
            ok3, msg3 = ac._verify_resolution_1280x720("adb", "127.0.0.1:16384")
        self.assertFalse(ok3)
        self.assertEqual(msg3, "1920x1080")

        # 4) refresh_frame 收到非 1280x720 帧 -> 抛 ENVIRONMENT_ERROR
        with tempfile.TemporaryDirectory() as td:
            bad_shot = os.path.join(td, "portrait.png")
            be.write_gray_png(bad_shot, [[10] * 720 for _ in range(1280)])
            with mock.patch("adb_cleaner.capture_screen", return_value=(bad_shot, "nemu_ipc")):
                drv = be.AdbBatchEnhanceDriver(adb="adb", serial="127.0.0.1:16384", out_dir=td)
                with self.assertRaises(be.BatchEnhanceSafetyError) as ctx:
                    drv.refresh_frame()
                self.assertEqual(ctx.exception.code, "ENVIRONMENT_ERROR")

    def test_poll_empty_badge_triggers_2x_rescan_recovery_and_timeout_fail_closed(self) -> None:
        # 回归 FLT-8f172c09571e：轮询期 1x 徽章读空 '' 或 '+' 均须触发 2x 重扫兜底
        m0, t0 = _make_good_epic_trajectory(0, drop_at=None)
        m1, t1 = _make_good_epic_trajectory(1, drop_at=None)
        t0_p4 = copy.deepcopy(t0)
        t1_p4 = copy.deepcopy(t1)
        t0_p4[4] = copy.deepcopy(t0[3])
        t1_p4[4] = copy.deepcopy(t1[3])

        class EmptyBadgePollDriver(FakeBatchEnhanceDriver):
            def __init__(
                self,
                trajs: dict[int, dict[int, dict[str, Any]]],
                *,
                templates: dict[str, Any],
                poll_1x_seq: dict[int, list[str]],
                rescan_2x_seq: dict[int, list[str]],
                final_stage: dict[int, int],
                card_1x_empty_slots: set[int] | None = None,
            ) -> None:
                super().__init__(trajs, templates=templates, use_real_icon_rois=False)
                self._poll_1x_seq = {k: list(v) for k, v in poll_1x_seq.items()}
                self._rescan_2x_seq = {k: list(v) for k, v in rescan_2x_seq.items()}
                self._card_1x_empty = set(card_1x_empty_slots or ())
                self.poll_reads = 0
                for sl, stg in final_stage.items():
                    self.current_stage[sl] = stg

            def read_card_enhance_text(self, slot: int) -> str:
                self.poll_reads += 1
                seq = self._poll_1x_seq.get(slot)
                if seq:
                    return seq.pop(0) if len(seq) > 1 else seq[0]
                return f"+{self.current_stage[slot]}"

            def read_card(self, slot: int) -> dict[str, Any]:
                obs = super().read_card(slot)
                if slot in self._card_1x_empty:
                    obs["enhance_text"] = ""
                return obs

            def rescan_enhance_badge_2x(self, slot: int) -> str:
                self.rescan_calls.append((slot, -1))
                seq = self._rescan_2x_seq.get(slot)
                if seq:
                    return seq.pop(0) if len(seq) > 1 else seq[0]
                return ""

        # 1) slot 0 读 ''、slot 1 读 '+'，2x 重扫均返回 '+4' -> 首轮即落定 +4，不抛超时
        drv1 = EmptyBadgePollDriver(
            {0: t0_p4, 1: t1_p4},
            templates=self.templates,
            poll_1x_seq={0: [""], 1: ["+"]},
            rescan_2x_seq={0: ["+4", "+4"], 1: ["+4", "+4"]},
            final_stage={0: 4, 1: 4},
            card_1x_empty_slots={0},
        )
        sm1 = be.BatchEnhanceStateMachine(
            [m0, m1], drv1, max_stage=6, dry_run=False,
            templates=self.templates, max_settle_polls=5,
            poll_interval_s=0.0, post_settle_wait_s=0.0,
        )
        parsed1 = sm1._wait_for_stage_settle([0, 1], target_stage=3)
        self.assertEqual(parsed1[0]["enhance"], 4)
        self.assertEqual(parsed1[1]["enhance"], 4)
        self.assertEqual(drv1.poll_reads, 2)
        reasons1 = {(r["slot"], r["reason"], r["result"]) for r in sm1.rescans}
        self.assertIn((0, "poll_badge_absent", "+4"), reasons1)
        self.assertIn((1, "poll_badge_parse_error", "+4"), reasons1)

        # 2) 前 2 轮动画期 1x/2x 均返回 ''，第 3 轮 2x 读出 '+4' -> 正常落定且不记录空重扫膨胀 rescans
        drv2 = EmptyBadgePollDriver(
            {0: t0_p4},
            templates=self.templates,
            poll_1x_seq={0: ["", "", ""]},
            rescan_2x_seq={0: ["", "", "+4", "+4"]},
            final_stage={0: 4},
            card_1x_empty_slots={0},
        )
        sm2 = be.BatchEnhanceStateMachine(
            [m0], drv2, max_stage=6, dry_run=False,
            templates=self.templates, max_settle_polls=5,
            poll_interval_s=0.0, post_settle_wait_s=0.0,
        )
        parsed2 = sm2._wait_for_stage_settle([0], target_stage=3)
        self.assertEqual(parsed2[0]["enhance"], 4)
        self.assertEqual(drv2.poll_reads, 3)
        self.assertTrue(all(r["result"] for r in sm2.rescans))
        self.assertEqual(len([r for r in sm2.rescans if r["reason"] == "poll_badge_absent"]), 1)

        # 3) 全部轮次 1x 与 2x 均返回 '' -> 依然严格 Fail-Closed 抛 STAGE_SETTLE_TIMEOUT
        drv3 = EmptyBadgePollDriver(
            {0: t0_p4},
            templates=self.templates,
            poll_1x_seq={0: [""]},
            rescan_2x_seq={0: [""]},
            final_stage={0: 4},
        )
        sm3 = be.BatchEnhanceStateMachine(
            [m0], drv3, max_stage=6, dry_run=False,
            templates=self.templates, max_settle_polls=3,
            poll_interval_s=0.0, post_settle_wait_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx3:
            sm3._wait_for_stage_settle([0], target_stage=3)
        self.assertEqual(ctx3.exception.code, "STAGE_SETTLE_TIMEOUT")
        self.assertEqual(len(drv3.rescan_calls), 3)
        self.assertEqual(sm3.rescans, [])

        # 4) 兼容无 read_card_enhance_text 方法的驱动：read_card 1x 返回 '' 同样走 2x 重扫落定
        class FallbackCardOnlyDriver:
            def __init__(self, inner: EmptyBadgePollDriver) -> None:
                self._inner = inner

            def refresh_frame(self) -> None:
                self._inner.refresh_frame()

            def read_card(self, slot: int) -> dict[str, Any]:
                return self._inner.read_card(slot)

            def rescan_enhance_badge_2x(self, slot: int) -> str:
                return self._inner.rescan_enhance_badge_2x(slot)

            def has_refund_popup(self) -> bool:
                return False

        drv4_inner = EmptyBadgePollDriver(
            {0: t0_p4},
            templates=self.templates,
            poll_1x_seq={0: [""]},
            rescan_2x_seq={0: ["+4", "+4"]},
            final_stage={0: 4},
            card_1x_empty_slots={0},
        )
        sm4 = be.BatchEnhanceStateMachine(
            [m0], FallbackCardOnlyDriver(drv4_inner), max_stage=6, dry_run=False,
            templates=self.templates, max_settle_polls=3,
            poll_interval_s=0.0, post_settle_wait_s=0.0,
        )
        parsed4 = sm4._wait_for_stage_settle([0], target_stage=3)
        self.assertEqual(parsed4[0]["enhance"], 4)

    def test_adb_driver_badge_uses_colored_ocr_full_scale2_and_scale3_fallback(self) -> None:
        # 1) 存在 fast_ocr + bgr 帧时，read_card_enhance_text / read_card 走 ocr_full(scale=2)，
        #    rescan_enhance_badge_2x 升级 ocr_full(scale=3)，绝不把徽章退回易误识的 ocr_line
        fake_ocr = mock.MagicMock()
        fake_ocr.ocr_full.side_effect = ["+6", "+7", "+6", ""]
        fake_ocr.ocr_line.return_value = "8%"

        with tempfile.TemporaryDirectory() as td:
            shot_path = os.path.join(td, "frame.png")
            be.write_gray_png(shot_path, [[12] * 1280 for _ in range(720)])
            dummy_bgr = object()
            with mock.patch("adb_cleaner.capture_screen", return_value=(shot_path, "nemu_ipc")):
                with mock.patch.object(be.fd, "load_bgr_from_file", return_value=dummy_bgr) as m_load:
                    drv = be.AdbBatchEnhanceDriver(
                        adb="adb", serial="127.0.0.1:16384", out_dir=td,
                    )
                    drv._fast_ocr = fake_ocr
                    drv.refresh_frame()
                    m_load.assert_called_once_with(shot_path)
                    self.assertIs(drv._bgr_cache, dummy_bgr)

                    badge_roi_0 = be.get_slot_geometry(0)["enhance_badge_roi"]
                    badge_roi_13 = be.get_slot_geometry(13)["enhance_badge_roi"]
                    # a) read_card_enhance_text -> ocr_full(..., scale=2)
                    self.assertEqual(drv.read_card_enhance_text(0), "+6")
                    # b) read_card -> enhance_badge_roi 走 ocr_full(..., scale=2)
                    card13 = drv.read_card(13)
                    self.assertEqual(card13["enhance_text"], "+7")
                    # c) rescan_enhance_badge_2x -> ocr_full(..., scale=3)
                    self.assertEqual(drv.rescan_enhance_badge_2x(0), "+6")
                    # d) +0 纯空背景：ocr_full 返回 '' 时直接返回 '' 且绝不回退 ocr_line 误报数字
                    line_calls_before = fake_ocr.ocr_line.call_count
                    self.assertEqual(drv.read_card_enhance_text(0), "")
                    self.assertEqual(fake_ocr.ocr_line.call_count, line_calls_before)

                    self.assertEqual(fake_ocr.ocr_full.call_args_list[0].args, (dummy_bgr, badge_roi_0))
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[0].kwargs, {"scale": 2})
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[1].args, (dummy_bgr, badge_roi_13))
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[1].kwargs, {"scale": 2})
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[2].args, (dummy_bgr, badge_roi_0))
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[2].kwargs, {"scale": 3})
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[3].args, (dummy_bgr, badge_roi_0))
                    self.assertEqual(fake_ocr.ocr_full.call_args_list[3].kwargs, {"scale": 2})

        # 2) 注入自定义 ocr_fn 时仍走原有路径，不调用 fast_ocr.ocr_full
        custom_calls: list[tuple[str, tuple[int, int, int, int]]] = []

        def _custom_ocr(path: str, roi: tuple[int, int, int, int]) -> str:
            custom_calls.append((path, roi))
            return "+6"

        fake_ocr_unused = mock.MagicMock()
        with tempfile.TemporaryDirectory() as td2:
            drv_custom = be.AdbBatchEnhanceDriver(
                adb="adb", serial="127.0.0.1:16384", out_dir=td2, ocr_fn=_custom_ocr,
            )
            drv_custom._fast_ocr = fake_ocr_unused
            drv_custom._bgr_cache = object()
            drv_custom._frame_path = "mock_frame.png"
            drv_custom._gray_cache = [[10] * 1280 for _ in range(720)]
            self.assertEqual(drv_custom.read_card_enhance_text(0), "+6")
            self.assertEqual(drv_custom.rescan_enhance_badge_2x(0), "+6")
            self.assertEqual(fake_ocr_unused.ocr_full.call_count, 0)
            self.assertEqual(len(custom_calls), 2)

        # 3) 对误读 '由'/'田' 与假倒退 '0'（原 +3 -> 实读 +0）保持严格 Fail-Closed
        for bad_cjk in ("由", "田"):
            with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_bad:
                be.parse_enhance_level(bad_cjk)
            self.assertEqual(ctx_bad.exception.code, "PARSE_ERROR")

        m10, t10 = _make_good_epic_trajectory(10, drop_at=None)
        m10["enhance"] = 3
        m10["substats"] = copy.deepcopy(t10[3]["substats"])
        drv_reg = FakeBatchEnhanceDriver({10: t10}, templates=self.templates, use_real_icon_rois=False)
        drv_reg.read_card_enhance_text = lambda _slot: "0"  # type: ignore[method-assign]
        sm_reg = be.BatchEnhanceStateMachine(
            [m10], drv_reg, max_stage=6, dry_run=False,
            templates=self.templates, max_settle_polls=2,
            poll_interval_s=0.0, post_settle_wait_s=0.0,
        )
        with self.assertRaises(be.BatchEnhanceSafetyError) as ctx_reg:
            sm_reg._wait_for_stage_settle([10], target_stage=6)
        self.assertEqual(ctx_reg.exception.code, "STAGE_TRANSITION_ERROR")

    def test_fast_ocr_runtime_unavailable_falls_back_to_cpu_ocr(self) -> None:
        # 回归 P1-1：fast_ocr 惰性加载在 ocr_full / ocr_line 时抛 RuntimeError("OCR_UNAVAILABLE")，
        # read_card_enhance_text / rescan_enhance_badge_2x / _ocr_roi / _ocr_gray_2d 须平滑回退 get_shared_cpu_ocr
        broken_fast_ocr = mock.MagicMock()
        broken_fast_ocr.ocr_full.side_effect = RuntimeError("OCR_UNAVAILABLE: pponnxcr missing")
        broken_fast_ocr.ocr_line.side_effect = RuntimeError("OCR_UNAVAILABLE: pponnxcr missing")

        cpu_calls = 0

        def _cpu_rec(_path: str) -> str:
            nonlocal cpu_calls
            cpu_calls += 1
            return "+6"

        fake_cpu_engine = be.CpuOcrEngine("fallback-cpu", _cpu_rec)
        with tempfile.TemporaryDirectory() as td:
            drv = be.AdbBatchEnhanceDriver(
                adb="adb", serial="127.0.0.1:16384", out_dir=td, ocr_engine=broken_fast_ocr,
            )
            drv._bgr_cache = object()
            drv._frame_path = "mock_frame.png"
            drv._gray_cache = [[15] * 1280 for _ in range(720)]
            badge_roi = be.get_slot_geometry(0)["enhance_badge_roi"]

            with mock.patch.object(be, "get_shared_cpu_ocr", return_value=fake_cpu_engine):
                self.assertEqual(drv.read_card_enhance_text(0), "+6")
                self.assertEqual(drv.rescan_enhance_badge_2x(0), "+6")
                self.assertEqual(drv._ocr_roi(badge_roi), "+6")
                self.assertEqual(drv._ocr_gray_2d([[10, 20], [30, 40]]), "+6")

        self.assertEqual(cpu_calls, 4)
        self.assertGreaterEqual(broken_fast_ocr.ocr_full.call_count, 2)
        self.assertGreaterEqual(broken_fast_ocr.ocr_line.call_count, 2)

    def test_heroic_plus9_to_plus12_new_substat_and_plus15_progression(self) -> None:
        # 回归 FLT-228e8b523163：紫装 +9 (3条) -> +12 解锁第 4 条 '8% (new)' -> +15（覆盖第 4 条跳与不跳两种场景）
        def _run_heroic_case(fourth_jumps_at_15: bool) -> dict[str, Any]:
            meta = {
                "slot": 13,
                "id": f"rage-wep-{'jump' if fourth_jumps_at_15 else 'hold'}",
                "name": "愤怒紫武",
                "set": "RageSet",
                "gear": "Weapon",
                "level": 85,
                "rank": "Heroic",
                "enhance": 9,
                "main": {"type": "Attack", "value": 500},
                "substats": [
                    {"type": "CriticalHitChancePercent", "value": 14, "rolls": 3},
                    {"type": "CriticalHitDamagePercent", "value": 8, "rolls": 1},
                    {"type": "Speed", "value": 8, "rolls": 2},
                ],
            }
            sub_rows_by_stage = {
                9: [
                    {"row_index": 0, "icon_base": "CritChance", "text": "14% (+9%) (2)"},
                    {"row_index": 1, "icon_base": "CritDamage", "text": "8%"},
                    {"row_index": 2, "icon_base": "Speed", "text": "8 (+4) (1)"},
                ],
                12: [
                    {"row_index": 0, "icon_base": "CritChance", "text": "14% (+9%) (2)"},
                    {"row_index": 1, "icon_base": "CritDamage", "text": "8%"},
                    {"row_index": 2, "icon_base": "Speed", "text": "8 (+4) (1)"},
                    {"row_index": 3, "icon_base": "Attack", "text": "8% (new)"},
                ],
                15: (
                    [
                        {"row_index": 0, "icon_base": "CritChance", "text": "14% (+9%) (2)"},
                        {"row_index": 1, "icon_base": "CritDamage", "text": "8%"},
                        {"row_index": 2, "icon_base": "Speed", "text": "8 (+4) (1)"},
                        {"row_index": 3, "icon_base": "Attack", "text": "15% (+7%) (1)"},
                    ]
                    if fourth_jumps_at_15
                    else [
                        {"row_index": 0, "icon_base": "CritChance", "text": "14% (+9%) (2)"},
                        {"row_index": 1, "icon_base": "CritDamage", "text": "15% (+7%) (1)"},
                        {"row_index": 2, "icon_base": "Speed", "text": "8 (+4) (1)"},
                        {"row_index": 3, "icon_base": "Attack", "text": "8% (new)"},
                    ]
                ),
            }
            dummy_traj = {
                9: {"substats": copy.deepcopy(meta["substats"]), "official_score": 52},
                12: {"substats": copy.deepcopy(meta["substats"]), "official_score": 60},
                15: {"substats": copy.deepcopy(meta["substats"]), "official_score": 68},
            }

            class HeroicNewSubDriver(FakeBatchEnhanceDriver):
                def read_card(self, slot: int) -> dict[str, Any]:
                    stg = self.current_stage[slot]
                    return {
                        "slot": slot,
                        "selected": self.selected[slot],
                        "enhance_text": f"+{stg}",
                        "score_text": str(dummy_traj[stg]["official_score"]),
                        "sub_rows": copy.deepcopy(sub_rows_by_stage[stg]),
                    }

            drv = HeroicNewSubDriver({13: dummy_traj}, templates=self.templates, use_real_icon_rois=False)
            drv.current_stage[13] = 9
            sm = be.BatchEnhanceStateMachine(
                [meta], drv, stage="mid_late", max_stage=15, dry_run=False,
                templates=self.templates, poll_interval_s=0.0, post_settle_wait_s=0.0,
            )
            return sm.run()

        rep_jump = _run_heroic_case(fourth_jumps_at_15=True)
        self.assertEqual(rep_jump["status"], "completed")
        c_jump = rep_jump["cards"][0]
        self.assertEqual(c_jump["final_enhance"], 15)
        self.assertEqual(len(c_jump["substats"]), 4)
        self.assertEqual(c_jump["substats"][3]["type"], "AttackPercent")
        self.assertEqual(c_jump["substats"][3]["value"], 15.0)
        self.assertEqual(c_jump["substats"][3]["rolls"], 2)

        rep_hold = _run_heroic_case(fourth_jumps_at_15=False)
        self.assertEqual(rep_hold["status"], "completed")
        c_hold = rep_hold["cards"][0]
        self.assertEqual(c_hold["final_enhance"], 15)
        self.assertEqual(len(c_hold["substats"]), 4)
        self.assertEqual(c_hold["substats"][3]["type"], "AttackPercent")
        self.assertEqual(c_hold["substats"][3]["value"], 8.0)
        self.assertEqual(c_hold["substats"][3]["rolls"], 1)


class TestBatchEnhancerProperties(unittest.TestCase):
    """确定性属性测试：250 组随机正常批次 + 120 组随机故障注入。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.templates = bf.load_stat_icons()
        cls.rules = ge.load_gear_rules()

    def _random_batch(
        self,
        rng: random.Random,
        n_cards: int,
    ) -> tuple[list[dict[str, Any]], dict[int, dict[int, dict[str, Any]]]]:
        sets = ("SpeedSet", "CriticalSet", "DestructionSet", "HealthSet", "CounterSet", "ImmunitySet")
        gears_mains = [
            ("Weapon", "Attack"),
            ("Helmet", "Health"),
            ("Armor", "Defense"),
            ("Necklace", "CriticalHitDamagePercent"),
            ("Ring", "AttackPercent"),
            ("Boots", "Speed"),
        ]
        all_subs = list(ROLL_RANGES.keys())
        slots = sorted(rng.sample(range(16), n_cards))
        registry: list[dict[str, Any]] = []
        trajectories: dict[int, dict[int, dict[str, Any]]] = {}
        for slot in slots:
            gear, main_t = rng.choice(gears_mains)
            rank = rng.choice(["Epic", "Epic", "Heroic"])
            level = rng.choice([85, 85, 88])
            pool = [s for s in all_subs if s != main_t]
            if gear == "Weapon":
                pool = [s for s in pool if s not in ("Defense", "DefensePercent")]
            elif gear == "Armor":
                pool = [s for s in pool if s not in ("Attack", "AttackPercent")]
            init_n = 4 if rank == "Epic" else 3
            chosen = rng.sample(pool, init_n)
            subs = [
                {"type": st, "value": rng.randint(*ROLL_RANGES[st]), "rolls": 1}
                for st in chosen
            ]
            meta = {
                "slot": slot,
                "id": f"rnd-{slot}",
                "name": f"随机装{slot}",
                "set": rng.choice(sets),
                "gear": gear,
                "level": level,
                "rank": rank,
                "enhance": 0,
                "main": {"type": main_t, "value": 50},
                "substats": copy.deepcopy(subs),
            }
            registry.append(meta)

            traj: dict[int, dict[str, Any]] = {0: {"substats": copy.deepcopy(subs), "official_score": 28}}
            cur = copy.deepcopy(subs)
            used = {s["type"] for s in cur}
            for stg in be.STAGES:
                if rank == "Heroic" and stg == 12 and len(cur) == 3:
                    rem = [s for s in pool if s not in used]
                    new_st = rng.choice(rem)
                    cur.append({"type": new_st, "value": rng.randint(*ROLL_RANGES[new_st]), "rolls": 1})
                    used.add(new_st)
                else:
                    pick = rng.randrange(len(cur))
                    st_t = cur[pick]["type"]
                    cur[pick]["value"] += rng.randint(*ROLL_RANGES[st_t])
                    cur[pick]["rolls"] += 1
                traj[stg] = {"substats": copy.deepcopy(cur), "official_score": 28 + stg * 4}
            trajectories[slot] = traj
        return registry, trajectories

    def test_property_250_random_batches_zero_post_stop_enhancements(self) -> None:
        rng = random.Random(20261208)
        allowed_static_xy = set(be.BATCH_COORDS["stage_buttons"].values()) | {
            be.BATCH_COORDS["enhance_btn"],
            be.BATCH_COORDS["refund_popup_close"],
        }
        for trial in range(250):
            n_cards = rng.randint(1, 8)
            registry, trajectories = self._random_batch(rng, n_cards)
            max_stage = rng.choice(be.STAGES)
            stop_on_yellow = rng.choice([False, True])
            acct_stage = rng.choice(["early", "mid_late", "endgame"])
            refund_stages = {s for s in be.STAGES if rng.random() < 0.25}
            sticky_ok = {c["slot"]: (1 if rng.random() < 0.15 else 0) for c in registry}

            drv = FakeBatchEnhanceDriver(
                trajectories,
                templates=self.templates,
                refund_popup_stages=refund_stages,
                sticky_deselect_failures=sticky_ok,
                use_real_icon_rois=False,
            )
            sm = be.BatchEnhanceStateMachine(
                registry, drv, stage=acct_stage, max_stage=max_stage,
                stop_on_yellow=stop_on_yellow, dry_run=False,
                templates=self.templates, rules=self.rules, poll_interval_s=0.0,
            )
            rep = sm.run()

            # 不变量 P1：任一卡在阶段 S 判止损，其在阶段 >S 的强化次数恒为 0
            for card in rep["cards"]:
                slot = card["slot"]
                stopped = card["stopped_at_stage"]
                if stopped is not None:
                    post_enh = [s for s in drv.enhance_counts[slot] if s > stopped]
                    self.assertEqual(
                        post_enh, [],
                        f"trial={trial} slot={slot} 在 +{stopped} 止损后仍被强化: {post_enh}",
                    )
                    self.assertLessEqual(card["final_enhance"], stopped)
                    if stopped < 15:
                        self.assertFalse(drv.selected[slot])
                self.assertLessEqual(card["final_enhance"], max_stage)

            # 不变量 P2：阶段按钮点击序列必须严格单步递增，绝无跳段或超 max_stage
            executed_stages = [
                int(lbl.split("+")[1]) for _, lbl in drv.taps if lbl.startswith("select_stage:+")
            ]
            self.assertEqual(executed_stages, list(be.STAGES[:len(executed_stages)]))
            if executed_stages:
                self.assertLessEqual(executed_stages[-1], max_stage)

            # 不变量 P3：绝不触碰任何锁按钮或未授权/删装坐标
            toggle_xys = {be.get_slot_geometry(c["slot"])["toggle_xy"] for c in registry}
            lock_boxes = [be.get_slot_geometry(s)["lock_btn_bbox"] for s in range(16)]
            for xy, _ in drv.taps:
                self.assertIn(xy, allowed_static_xy | toggle_xys)
                for lx0, ly0, lx1, ly1 in lock_boxes:
                    self.assertFalse(lx0 <= xy[0] <= lx1 and ly0 <= xy[1] <= ly1)

    def test_property_120_random_fault_injections_always_fail_closed(self) -> None:
        rng = random.Random(20261209)
        fault_kinds = ("unknown_icon", "bad_text", "empty_digit", "vanish_sub", "regress_val", "timeout")
        for trial in range(120):
            n_cards = rng.randint(1, 6)
            # 用稳通轨迹确保目标槽位一定会走到故障注入阶段
            slots = sorted(rng.sample(range(16), n_cards))
            registry = []
            trajectories = {}
            for slot in slots:
                m, t = _make_good_epic_trajectory(slot, drop_at=None)
                registry.append(m)
                trajectories[slot] = t
            victim = rng.choice(slots)
            fault_stage = rng.choice((3, 6, 9, 12))
            fault_kind = rng.choice(fault_kinds)

            drv = FakeBatchEnhanceDriver(
                trajectories,
                templates=self.templates,
                faults={(victim, fault_stage): fault_kind},
                settle_delay_polls=({fault_stage: 5} if fault_kind == "timeout" else None),
                use_real_icon_rois=(fault_kind == "unknown_icon"),
            )
            sm = be.BatchEnhanceStateMachine(
                registry, drv, max_stage=15, dry_run=False,
                templates=self.templates, rules=self.rules,
                max_settle_polls=2, poll_interval_s=0.0,
            )
            with self.assertRaises(be.BatchEnhanceSafetyError, msg=f"trial={trial} fault={fault_kind} 未熔断"):
                sm.run()
            # 熔断后绝不允许继续点下一阶段的强化按钮
            for slot in slots:
                beyond = [s for s in drv.enhance_counts[slot] if s > fault_stage]
                self.assertEqual(beyond, [], f"trial={trial} 故障 @{fault_stage} 后仍强化至 {beyond}")


class TestBatchEnhancerCodeQuality(unittest.TestCase):
    def test_zero_semicolons_no_oneline_def_and_line_length(self) -> None:
        files = ("batch_enhancer.py", "e7_cli.py", "test_batch_enhancer.py")
        for fname in files:
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号拼句: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    if node.body[0].lineno == node.lineno:
                        self.fail(f"{fname}:{node.lineno} 存在单行 def: {node.name}")
            for lineno, line in enumerate(src.splitlines(), 1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符 ({len(line)})")


if __name__ == "__main__":
    unittest.main()
