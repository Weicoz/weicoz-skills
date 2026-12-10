#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/expedition_runner.py v1.16.0 完整离线单元测试（镜像实机 1280x720 UI）。"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest
from contextlib import redirect_stdout
from typing import Any
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_cli
import e7_recovery as rec
import expedition_runner as er
import fault_tracker as ft

_MODULE_FAULT_TMP: tempfile.TemporaryDirectory[str] | None = None
_PREV_FAULT_DIR_ENV: str | None = None


def setUpModule() -> None:
    global _MODULE_FAULT_TMP, _PREV_FAULT_DIR_ENV
    _PREV_FAULT_DIR_ENV = os.environ.get(ft.ENV_FAULT_DIR)
    _MODULE_FAULT_TMP = tempfile.TemporaryDirectory(prefix="e7_exp_test_faults_")
    os.environ[ft.ENV_FAULT_DIR] = _MODULE_FAULT_TMP.name


def tearDownModule() -> None:
    global _MODULE_FAULT_TMP, _PREV_FAULT_DIR_ENV
    if _PREV_FAULT_DIR_ENV is None:
        os.environ.pop(ft.ENV_FAULT_DIR, None)
    else:
        os.environ[ft.ENV_FAULT_DIR] = _PREV_FAULT_DIR_ENV
    if _MODULE_FAULT_TMP is not None:
        _MODULE_FAULT_TMP.cleanup()
        _MODULE_FAULT_TMP = None


def _blank_frame(w: int = 1280, h: int = 720, fill: tuple[int, int, int] = (20, 20, 20)) -> Any:
    """生成 1280x720 BGR 像素帧。"""
    if er.np is not None:
        img = er.np.zeros((h, w, 3), dtype=er.np.uint8)
        img[:, :] = fill
        return img
    return [[fill for _ in range(w)] for _ in range(h)]


def _paint_rect(frame: Any, roi: tuple[int, int, int, int], bgr: tuple[int, int, int]) -> None:
    x1, y1, x2, y2 = int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3])
    if er.np is not None and isinstance(frame, er.np.ndarray):
        frame[y1:y2, x1:x2] = bgr
    else:
        for y in range(y1, y2):
            row = frame[y]
            for x in range(x1, x2):
                row[x] = bgr


def _make_stamina_modal_frame(
    *,
    selected_side: str = "left",
    draw_leaf_icon: bool = True,
) -> Any:
    """渲染实机 1280x720 行动力不足弹窗真实像素缓冲（左卡黄框/右卡黄框/绿叶图标）。"""
    frame = _blank_frame(fill=(25, 25, 25))
    sc = er.EXP_STAMINA_COORDS
    yellow_bgr = (35, 195, 245)  # 暖金亮黄选中边框
    green_leaf_bgr = (55, 195, 65)  # 绿叶图标 (g > r+15 & g > b+15)
    blue_skystone_bgr = (220, 140, 80)  # 天空石蓝紫色

    if selected_side == "left":
        _paint_rect(frame, sc["leif_border_roi"], yellow_bgr)
    elif selected_side == "right":
        _paint_rect(frame, sc["skystone_border_roi"], yellow_bgr)
    elif selected_side == "both":
        _paint_rect(frame, sc["leif_border_roi"], yellow_bgr)
        _paint_rect(frame, sc["skystone_border_roi"], yellow_bgr)

    if draw_leaf_icon:
        _paint_rect(frame, (410, 340, 445, 385), green_leaf_bgr)
    else:
        _paint_rect(frame, (410, 340, 445, 385), blue_skystone_bgr)
    return frame


def _make_prep_frame(*, selected_team: int = 1) -> Any:
    """渲染实机 1280x720 准备战斗页：5 个侧边栏全有白字像素，仅选中槽位有暖金高亮框。"""
    frame = _blank_frame(fill=(22, 24, 30))
    slots = er.EXP_PREP_COORDS["team_slots"]
    white_text_bgr = (225, 225, 225)
    gold_sel_bgr = (35, 190, 240)
    for tid, (cx, cy) in slots.items():
        # 所有 5 个未选中/选中标签都有白色文字像素（严防把白字误判为选中）
        _paint_rect(frame, (cx - 20, cy - 8, cx + 60, cy + 8), white_text_bgr)
        if tid == selected_team:
            _paint_rect(frame, (cx - 45, cy - 18, cx + 95, cy - 12), gold_sel_bgr)
            _paint_rect(frame, (cx - 45, cy + 12, cx + 95, cy + 18), gold_sel_bgr)
    return frame


def _make_battle_frame(*, auto_on: bool = False, loading_black: bool = False) -> Any:
    """渲染战斗画面（loading_black=True 为纯黑加载屏；auto_on=False 绘制银白色 OFF 图标）。"""
    if loading_black:
        return _blank_frame(fill=(0, 0, 0))
    frame = _blank_frame(fill=(45, 55, 65))
    roi = er.EXP_BATTLE_COORDS["auto_battle_roi"]
    cx1, cy1, cx2, cy2 = roi[0] + 15, roi[1] + 15, roi[2] - 15, roi[3] - 15
    if auto_on:
        _paint_rect(frame, (cx1, cy1, cx2, cy2), (40, 195, 240))  # 暖金高亮 ON
    else:
        _paint_rect(frame, (cx1, cy1, cx2, cy2), (210, 215, 220))  # 银白未激活 OFF（严禁误判为 ON）
    return frame


def _box(text: str, cx: int, cy: int, score: float = 0.99) -> dict[str, Any]:
    return {
        "text": text,
        "score": score,
        "cx": cx,
        "cy": cy,
        "box": [cx - 30, cy - 12, cx + 30, cy + 12],
    }


def _near(pt: tuple[int, int], target: tuple[int, int], tol: int = 24) -> bool:
    return abs(int(pt[0]) - int(target[0])) <= tol and abs(int(pt[1]) - int(target[1])) <= tol


class FakeExpeditionSimulator:
    """镜像实机 1280x720 远征页面的离线状态机驱动桩（含真实像素缓冲与无中文字体力弹窗）。"""

    def __init__(
        self,
        *,
        map_slots: dict[str, dict[str, str]] | None = None,
        recruit_script: dict[str, list[dict[str, list[dict[str, str]]]]] | None = None,
        stamina_triggers: list[dict[str, Any]] | None = None,
        lag_drops: dict[str, int] | None = None,
        room_sweep_ready: bool = False,
        auto_initially_off: bool = False,
        loading_black_polls: int = 0,
        battle_polls_before_settle: int = 1,
        settle_steps: int = 1,
        settle_lands_on: str = "recruit",
        battle_damage: int = 1_250_000,
        battle_outcome: str = "胜利",
        prep_unavailable_on_attempt: int = 0,
        initial_team_selected: int = 1,
        custom_sidebar_names: dict[int, str] | None = None,
        skystones: int = 21547,
        leifs: int = 1416,
        semi_transparent_claim_modal: bool = True,
        disconnect_before_settle: bool = False,
        abort_after_runs: int = 0,
    ) -> None:
        self.map_slots = map_slots or {
            "slot_tl": {"name": "痛苦的追随者莫洛伊", "count": "3"},
            "slot_tr": {"name": "绝望的史托玛库斯", "count": "2"},
            "slot_bm": {"name": "破灭的巨灵", "count": "1"},
        }
        self.recruit_script = recruit_script or {}
        self.stamina_triggers = list(stamina_triggers or [])
        self.lag_drops = dict(lag_drops or {})
        self.room_sweep_ready = room_sweep_ready
        self.auto_initially_off = auto_initially_off
        self.loading_black_polls = loading_black_polls
        self.battle_polls_before_settle = battle_polls_before_settle
        self.settle_steps = max(1, int(settle_steps))
        self.settle_lands_on = settle_lands_on
        self.battle_damage = battle_damage
        self.battle_outcome = battle_outcome
        self.prep_unavailable_on_attempt = prep_unavailable_on_attempt
        self.initial_team_selected = initial_team_selected
        self.custom_sidebar_names = custom_sidebar_names or {
            1: "队伍1",
            2: "队伍2",
            3: "队伍3",
            4: "队伍4",
            5: "光远征",
        }
        self.skystones = skystones
        self.leifs = leifs
        self.semi_transparent_claim_modal = semi_transparent_claim_modal
        self.disconnect_before_settle = disconnect_before_settle
        self.abort_after_runs = abort_after_runs
        self.refresh_cooldown_text: str = ""
        self.recruit_leaks_claim_all: bool = True

        self.state: str = "map"
        self.current_boss: str = ""
        self.current_tab: str = "private"
        self.current_page: int = 0
        self.refresh_idx_by_boss: dict[str, int] = {}
        self.selected_team: int = initial_team_selected
        self.auto_enabled: bool = not auto_initially_off
        self.loading_poll_count: int = 0
        self.battle_poll_count: int = 0
        self.settle_step_idx: int = 0
        self.start_battle_attempts: int = 0
        self.completed_battles: int = 0
        self.active_stamina_case: dict[str, Any] | None = None
        self.stamina_selected_side: str = "left"
        self.unavailable_overlay_on_room: bool = False
        self.unavailable_from_prep: bool = False
        self.claim_step: int = 0

        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.backs: list[str] = []

    def _consume_lag_drop(self, action_key: str) -> bool:
        rem = int(self.lag_drops.get(action_key, 0))
        if rem > 0:
            self.lag_drops[action_key] = rem - 1
            return True
        return False

    def _get_current_rows(self) -> list[dict[str, str]]:
        states = self.recruit_script.get(self.current_boss) or []
        if not states:
            return []
        ridx = min(self.refresh_idx_by_boss.get(self.current_boss, 0), len(states) - 1)
        st = states[ridx]
        key = f"{self.current_tab}_p{self.current_page + 1}"
        return list(st.get(key) or [])

    def snap(self) -> Any:
        if self.state == "prep":
            return _make_prep_frame(selected_team=self.selected_team)
        if self.state == "stamina_popup":
            case = self.active_stamina_case or {}
            draw_leaf = bool(case.get("draw_leaf_icon", True))
            return _make_stamina_modal_frame(selected_side=self.stamina_selected_side, draw_leaf_icon=draw_leaf)
        if self.state == "room" and self.room_sweep_ready:
            fr = _blank_frame(fill=(30, 30, 35))
            _paint_rect(fr, er.EXP_ROOM_COORDS["sweep_roi"], (50, 210, 230))
            return fr
        if self.state == "loading":
            return _make_battle_frame(auto_on=False, loading_black=True)
        if self.state == "battle":
            return _make_battle_frame(auto_on=self.auto_enabled, loading_black=False)
        return _blank_frame(fill=(30, 35, 45))

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        _ = wait_s
        pt = (int(xy[0]), int(xy[1]))
        self.taps.append((pt, label))

        if self.state == "map":
            if _near(pt, er.EXP_MAP_COORDS["claim_all_btn"]):
                self.state = "claim_modal"
                self.claim_step = 0
                return
            for slot_name, sc in er.EXP_MAP_COORDS["slots"].items():
                if _near(pt, sc["tap"]):
                    if self._consume_lag_drop("map_to_recruit"):
                        return
                    raw_name = self.map_slots.get(slot_name, {}).get("name", "")
                    self.current_boss = er.normalize_boss_id(raw_name)
                    self.current_tab = "private"
                    self.current_page = 0
                    self.state = "recruit"
                    return
            return

        if self.state == "claim_modal":
            if _near(pt, (640, 560), tol=80):
                self.claim_step += 1
                if self.claim_step >= 1:
                    self.state = "map"
            return

        if self.state == "recruit":
            if _near(pt, er.EXP_RECRUIT_COORDS["back_btn"]):
                if self._consume_lag_drop("recruit_to_map"):
                    return
                self.state = "map"
                return
            if _near(pt, er.EXP_RECRUIT_COORDS["tab_private"]):
                self.current_tab = "private"
                self.current_page = 0
                return
            if _near(pt, er.EXP_RECRUIT_COORDS["tab_public"]):
                self.current_tab = "public"
                self.current_page = 0
                return
            if _near(pt, er.EXP_RECRUIT_COORDS["refresh_btn"]):
                self.refresh_idx_by_boss[self.current_boss] = self.refresh_idx_by_boss.get(self.current_boss, 0) + 1
                self.current_page = 0
                return
            for idx, ry in enumerate(er.EXP_RECRUIT_COORDS["row_ys"]):
                if _near(pt, (er.EXP_RECRUIT_COORDS["enter_btn_x"], ry)):
                    if self._consume_lag_drop("recruit_to_room"):
                        return
                    rows = self._get_current_rows()
                    if idx < len(rows) and (rows[idx].get("race_full") or rows[idx].get("already_joined")):
                        self.unavailable_overlay_on_room = bool(rows[idx].get("overlay_on_room", False))
                        self.unavailable_from_prep = False
                        self.state = "room_unavailable"
                    else:
                        self.state = "room"
                    return
            return

        if self.state == "room_unavailable":
            self.state = "prep" if self.unavailable_from_prep else (
                "room" if self.unavailable_overlay_on_room else "recruit"
            )
            self.unavailable_from_prep = False
            self.unavailable_overlay_on_room = False
            return

        if self.state == "room":
            if _near(pt, er.EXP_ROOM_COORDS["prep_battle_btn"]):
                if self._consume_lag_drop("room_to_prep"):
                    return
                self.selected_team = self.initial_team_selected
                self.state = "prep"
                return
            if _near(pt, er.EXP_ROOM_COORDS["sweep_btn"]):
                self.state = "sweep_confirm"
                return
            if _near(pt, er.EXP_ROOM_COORDS["back_btn"]):
                self.state = "recruit"
                return
            return

        if self.state == "sweep_confirm":
            if _near(pt, (748, 460), tol=60):
                self.settle_step_idx = 0
                self.state = "settle"
            return

        if self.state == "prep":
            if _near(pt, er.EXP_PREP_COORDS["back_btn"]):
                self.state = "room"
                return
            for tid, slot_xy in er.EXP_PREP_COORDS["team_slots"].items():
                if _near(pt, slot_xy):
                    if self._consume_lag_drop("select_team"):
                        return
                    self.selected_team = tid
                    return
            if _near(pt, er.EXP_PREP_COORDS["start_battle_btn"]):
                if self._consume_lag_drop("prep_to_battle"):
                    return
                self.start_battle_attempts += 1
                if self.abort_after_runs > 0 and self.completed_battles >= self.abort_after_runs:
                    raise er.ExpeditionSafetyError("SIMULATED_MIDRUN_ABORT", "模拟中途安全中止")
                if self.prep_unavailable_on_attempt and self.start_battle_attempts == self.prep_unavailable_on_attempt:
                    self.unavailable_from_prep = True
                    self.state = "room_unavailable"
                    return
                if self.stamina_triggers:
                    trig = self.stamina_triggers[0]
                    if self.start_battle_attempts >= int(trig.get("on_attempt", 1)):
                        self.active_stamina_case = self.stamina_triggers.pop(0)
                        self.stamina_selected_side = str(self.active_stamina_case.get("initial_side", "left"))
                        self.state = "stamina_popup"
                        return
                self.auto_enabled = not self.auto_initially_off
                self.loading_poll_count = 0
                self.battle_poll_count = 0
                self.settle_step_idx = 0
                self.state = "loading" if self.loading_black_polls > 0 else "battle"
                return
            return

        if self.state == "stamina_popup":
            case = self.active_stamina_case or {}
            if _near(pt, er.EXP_STAMINA_COORDS["leif_card_tap"]):
                if not case.get("stuck_on_right", False):
                    self.stamina_selected_side = str(case.get("after_left_tap_side", "left"))
                return
            if _near(pt, er.EXP_STAMINA_COORDS["cancel_btn"]):
                if self._consume_lag_drop("stamina_cancel"):
                    return
                self.active_stamina_case = None
                self.state = "prep"
                return
            if _near(pt, er.EXP_STAMINA_COORDS["buy_btn"]):
                if case.get("steal_skystones", False):
                    self.skystones -= 30
                else:
                    self.leifs = max(0, self.leifs - 1)
                if not case.get("refuse_close_after_buy", False):
                    self.active_stamina_case = None
                    self.state = "prep"
                return
            return

        if self.state == "battle":
            if _near(pt, er.EXP_BATTLE_COORDS["auto_battle_btn"]):
                self.auto_enabled = True
                return
            return

        if self.state == "settle":
            self.settle_step_idx += 1
            if self.settle_step_idx >= self.settle_steps:
                if self._consume_lag_drop("settle_exit"):
                    self.settle_step_idx -= 1
                    return
                self.completed_battles += 1
                self.state = self.settle_lands_on
            return

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.0,
        label: str = "",
    ) -> None:
        _ = (duration_ms, wait_s)
        self.swipes.append(((int(start_xy[0]), int(start_xy[1])), (int(end_xy[0]), int(end_xy[1])), label))
        if self.state == "recruit":
            self.current_page = 1 if end_xy[1] < start_xy[1] else 0

    def keyevent_back(self, wait_s: float = 0.8, label: str = "") -> None:
        _ = wait_s
        self.backs.append(label)
        if self.state in ("recruit", "claim_modal"):
            self.state = "map"
        elif self.state in ("room", "prep", "stamina_popup"):
            self.state = "recruit"

    def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
        _ = img
        if tuple(box) == tuple(er.EXP_PREP_COORDS["top_skystone_roi"]):
            return f"{self.skystones:,}"
        if tuple(box) == tuple(er.EXP_RECRUIT_COORDS["refresh_cooldown_roi"]):
            return self.refresh_cooldown_text
        if self.state == "map":
            for slot_name, sc in er.EXP_MAP_COORDS["slots"].items():
                if tuple(box) == tuple(sc["name_roi"]):
                    return self.map_slots.get(slot_name, {}).get("name", "")
                if tuple(box) == tuple(sc["count_roi"]):
                    return self.map_slots.get(slot_name, {}).get("count", "")
            return ""
        if self.state == "recruit":
            rows = self._get_current_rows()
            for idx, ry in enumerate(er.EXP_RECRUIT_COORDS["row_ys"]):
                if idx >= len(rows):
                    continue
                row = rows[idx]
                if tuple(box) == er.build_recruit_row_level_roi(ry):
                    return row.get("level", "")
                if tuple(box) == er.build_recruit_row_members_roi(ry):
                    return row.get("members", "")
                if tuple(box) == er.build_recruit_row_enter_roi(ry):
                    return row.get("enter", "入场")
            return ""
        return ""

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        _ = (img, crop)
        if self.state == "map":
            return [_box("查看全部结果", 861, 665), _box("我的通缉传单", 1115, 665)]
        if self.state == "claim_modal":
            boxes = [_box("远征奖励", 640, 220), _box("全部领取", 640, 560)]
            if self.semi_transparent_claim_modal:
                boxes.extend([_box("查看全部结果", 861, 665), _box("我的通缉传单", 1115, 665)])
            return boxes
        if self.state == "recruit":
            boxes = [
                _box("非公开招募", 712, 102),
                _box("公开招募", 936, 102),
                _box("进行中", 1162, 102),
                _box("重新整理", 1177, 156),
            ]
            if self.recruit_leaks_claim_all:
                boxes.append(_box("查看全部结果", 861, 665))
            if not self._get_current_rows():
                boxes.append(_box("没有招募中的远征队", 900, 380))
            return boxes
        if self.state == "room_unavailable":
            boxes = [_box("已参加该远征队，无法再次参与", 640, 340), _box("确认", 640, 460)]
            if self.unavailable_overlay_on_room:
                boxes.extend([_box("远征队参与现状", 640, 120), _box("准备战斗", 1148, 659)])
            return boxes
        if self.state == "room":
            boxes = [_box("远征队参与现状", 640, 120), _box("准备战斗", 1148, 659)]
            if self.room_sweep_ready:
                boxes.extend([_box("赛季最高伤害 1,800,000", 640, 560), _box("扫荡", 1000, 660)])
            else:
                boxes.append(_box("无法扫荡", 1000, 660))
            return boxes
        if self.state == "sweep_confirm":
            return [
                _box("是否消耗行动力进行扫荡", 640, 320),
                _box("确认", 748, 460),
                _box("取消", 532, 460),
            ]
        if self.state == "prep":
            # 真实镜像：左侧 5 个槽位标签同时在屏（含自定义改名「光远征」）
            boxes = [_box("战斗开始", 1110, 668)]
            for tid, (sx, sy) in er.EXP_PREP_COORDS["team_slots"].items():
                boxes.append(_box(self.custom_sidebar_names.get(tid, f"队伍{tid}"), sx, sy))
            title_name = self.custom_sidebar_names.get(self.selected_team, f"队伍{self.selected_team}")
            boxes.append(_box(title_name, 310, 85))
            return boxes
        if self.state == "stamina_popup":
            # 完全镜像实机 exp_stamina_modal.png：无「生命之叶」/「天空石」中文文字！
            case = self.active_stamina_case or {}
            kind = case.get("kind", "live_dual_card")
            if kind == "skystone_only":
                return [
                    _box("行动力不足", 640, 160),
                    _box("消耗30天空石购买", 640, 360),
                    _box("取消", 533, 550),
                    _box("购买", 748, 550),
                ]
            if kind == "forbidden_confirm":
                return [
                    _box("行动力不足", 640, 160),
                    _box("1", 495, 340),
                    _box("80", 545, 370),
                    _box(f"持有：{self.leifs}", 495, 415),
                    _box("30", 785, 340),
                    _box("60", 835, 370),
                    _box(f"持有：{self.skystones}", 785, 415),
                    _box("取消", 533, 550),
                    _box("前往商城礼包", 748, 550),
                ]
            if kind == "left_card_60_mismatch":
                return [
                    _box("行动力不足", 640, 160),
                    _box("30", 495, 340),
                    _box("60", 545, 370),
                    _box(f"持有：{self.leifs}", 495, 415),
                    _box("取消", 533, 550),
                    _box("购买", 748, 550),
                ]
            if kind == "missing_left_holding":
                return [
                    _box("行动力不足", 640, 160),
                    _box("1", 495, 340),
                    _box("80", 545, 370),
                    _box("30", 785, 340),
                    _box("60", 835, 370),
                    _box(f"持有：{self.skystones}", 785, 415),
                    _box("取消", 533, 550),
                    _box("购买", 748, 550),
                ]
            leif_count = int(case.get("leif_held", self.leifs))
            return [
                _box("行动力不足", 640, 160),
                _box("1", 495, 340),
                _box("80", 545, 370),
                _box(f"持有：{leif_count}", 495, 415),
                _box("30", 785, 340),
                _box("60", 835, 370),
                _box(f"持有：{self.skystones}", 785, 415),
                _box("此商品与商店中出售的商品相同。", 638, 486),
                _box("取消", 533, 550),
                _box("购买", 748, 550),
            ]
        if self.state == "loading":
            self.loading_poll_count += 1
            if self.loading_poll_count >= self.loading_black_polls:
                self.state = "battle"
            return []
        if self.state == "battle":
            self.battle_poll_count += 1
            if self.disconnect_before_settle and self.battle_poll_count == 1:
                return [_box("网络连接不稳定，请重新连接", 640, 320), _box("确认", 640, 560)]
            if self.battle_poll_count > self.battle_polls_before_settle:
                self.state = "settle"
                return self._build_settle_boxes()
            return [_box("AUTO", 1105, 42), _box("回合", 200, 42)]
        if self.state == "settle":
            return self._build_settle_boxes()
        return []

    def _build_settle_boxes(self) -> list[dict[str, Any]]:
        if self.settle_step_idx < self.settle_steps - 1:
            return [
                _box("战斗结果", 640, 140),
                _box(self.battle_outcome, 640, 220),
                _box(f"伤害量 {self.battle_damage:,}", 640, 340),
            ]
        return [
            _box("战斗结果", 640, 140),
            _box(self.battle_outcome, 640, 220),
            _box(f"伤害量 {self.battle_damage:,}", 640, 340),
            _box("离开", 126, 665),
        ]

    def verify_env(self) -> dict[str, Any]:
        return {"resolution": "1280x720", "capture_backend": "fake", "ok": True}

    def close(self) -> None:
        return None


class TestExpeditionPolicyAndParsers(unittest.TestCase):
    def test_coordinate_invariants_and_live_stamina_calibration(self) -> None:
        inv = er.verify_expedition_coordinate_invariants()
        self.assertTrue(inv["ok"], f"坐标不变量校验失败: {inv['errors']}")
        self.assertFalse(er.ALLOW_SKYSTONE_HARD_LOCK)
        # 实机 1280x720 体力弹窗标定坐标核验
        self.assertEqual(er.EXP_STAMINA_COORDS["title_roi"], (500, 130, 780, 190))
        self.assertEqual(er.EXP_STAMINA_COORDS["leif_card_tap"], (495, 372))
        self.assertEqual(er.EXP_STAMINA_COORDS["leif_card_roi"], (380, 305, 610, 440))
        self.assertEqual(er.EXP_STAMINA_COORDS["leif_border_roi"], (420, 285, 570, 320))
        self.assertEqual(er.EXP_STAMINA_COORDS["leif_border_bottom_roi"], (420, 430, 570, 460))
        self.assertEqual(er.EXP_STAMINA_COORDS["leif_icon_roi"], (395, 325, 465, 405))
        self.assertEqual(er.EXP_STAMINA_COORDS["skystone_card_tap"], (785, 372))
        self.assertEqual(er.EXP_STAMINA_COORDS["skystone_card_roi"], (665, 305, 895, 440))
        self.assertEqual(er.EXP_STAMINA_COORDS["skystone_border_roi"], (705, 285, 855, 320))
        self.assertEqual(er.EXP_STAMINA_COORDS["skystone_border_bottom_roi"], (705, 430, 855, 460))
        self.assertEqual(er.EXP_STAMINA_COORDS["cancel_btn"], (533, 550))
        self.assertEqual(er.EXP_STAMINA_COORDS["cancel_btn_roi"], (445, 520, 625, 585))
        self.assertEqual(er.EXP_STAMINA_COORDS["buy_btn"], (748, 550))
        self.assertEqual(er.EXP_STAMINA_COORDS["buy_btn_roi"], (660, 520, 840, 585))
        # 实机招募页与房间页精确坐标核验
        self.assertEqual(er.EXP_MAP_COORDS["claim_all_btn"], (861, 665))
        self.assertEqual(er.EXP_RECRUIT_COORDS["tab_private"], (712, 102))
        self.assertEqual(er.EXP_RECRUIT_COORDS["tab_public"], (936, 102))
        self.assertEqual(er.EXP_RECRUIT_COORDS["tab_ongoing"], (1162, 102))
        self.assertEqual(er.EXP_RECRUIT_COORDS["refresh_btn"], (1177, 156))
        self.assertEqual(er.EXP_RECRUIT_COORDS["refresh_cooldown_roi"], (1050, 140, 1240, 175))
        self.assertEqual(er.EXP_RECRUIT_COORDS["enter_btn_x"], 1185)
        self.assertEqual(er.EXP_RECRUIT_COORDS["row_ys"], (250, 365, 480, 595))
        self.assertEqual(er.EXP_ROOM_COORDS["sweep_btn"], (1000, 660))
        self.assertEqual(er.EXP_ROOM_COORDS["prep_battle_btn"], (1148, 659))
        self.assertEqual(er.EXP_ROOM_COORDS["friend_sweep_count_roi"], (948, 569, 1260, 599))
        self.assertEqual(er.EXP_SETTLE_COORDS["list_btn"], (129, 660))
        self.assertEqual(er.EXP_SETTLE_COORDS["confirm_btn"], (1168, 660))
        self.assertEqual(er.EXP_BATTLE_COORDS["auto_battle_btn"], (1126, 36))
        self.assertEqual(er.EXP_BATTLE_COORDS["auto_battle_roi"], (1100, 14, 1154, 60))
        self.assertEqual(er.EXP_BATTLE_COORDS["pause_btn"], (1240, 36))
        self.assertEqual(er.EXP_PREP_COORDS["top_skystone_roi"], (875, 16, 962, 52))

        ov = er.resolve_expedition_coords({"map": {"claim_all_btn": [860, 660]}})
        self.assertEqual(ov["map"]["claim_all_btn"], (860, 660))
        with self.assertRaises(ValueError):
            er.resolve_expedition_coords({"stamina": {"buy_btn": [1999, 550]}})

    def test_boss_aliases_single_char_exact_only_and_team_map(self) -> None:
        self.assertEqual(er.DEFAULT_BOSS_TEAM_MAP, {"moroi": 5, "symaqus": 3, "gigantes": 4, "pherus": 2, "lich": 1})
        self.assertEqual(er.normalize_boss_id("痛苦的追随者莫洛伊"), "moroi")
        self.assertEqual(er.normalize_boss_id("莫落伊"), "moroi")
        self.assertEqual(er.normalize_boss_id("绝望的史托玛库斯"), "symaqus")
        self.assertEqual(er.normalize_boss_id("绝望的斯托玛库斯"), "symaqus")
        self.assertEqual(er.normalize_boss_id("破灭的巨灵"), "gigantes")
        self.assertEqual(er.normalize_boss_id("破灭的互灵"), "gigantes")
        self.assertEqual(er.normalize_boss_id("破灭的"), "gigantes")
        self.assertEqual(er.normalize_boss_id("毁灭的吉甘特斯"), "gigantes")
        self.assertEqual(er.normalize_boss_id("凶恶的佩鲁斯"), "pherus")
        self.assertEqual(er.normalize_boss_id("破灭的里奇"), "lich")
        self.assertEqual(er.parse_refresh_cooldown_seconds("剩余时间：4秒"), 4.0)
        self.assertIsNone(er.parse_refresh_cooldown_seconds("重新整理"))
        # P2-10: 单字属性别名仅精确匹配，严禁子串误匹配噪点 OCR
        self.assertEqual(er.normalize_boss_id("光"), "moroi")
        self.assertEqual(er.normalize_boss_id("水"), "symaqus")
        self.assertEqual(er.normalize_boss_id("暗"), "gigantes")
        self.assertEqual(er.normalize_boss_id("闪光碎片"), "")
        self.assertEqual(er.normalize_boss_id("暗黑森林"), "")
        self.assertEqual(er.normalize_boss_id("水晶商店"), "")

        tmap = er.parse_team_map("moroi=1,绝望的史托玛库斯=2")
        self.assertEqual(tmap["moroi"], 1)
        self.assertEqual(tmap["symaqus"], 2)
        with self.assertRaises(ValueError):
            er.parse_team_map("moroi=9")

    def test_row_whitelist_and_blacklist(self) -> None:
        # P1-4: 白名单优先，enter_raw 必须含「入场」且不命中黑名单
        self.assertFalse(er.is_row_unavailable("阶段:3", "(5/8)", "入场"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(8/8)", "入场"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", "已参加"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", "战斗中"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", "查看结果"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", "已讨伐"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", "不可入场"))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(5/8)", ""))

    def test_skystone_hard_lock_and_bool_rejection(self) -> None:
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            er.assert_expedition_safety_policy(allow_skystone=True)
        self.assertEqual(ctx.exception.code, "SKYSTONE_FORBIDDEN")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_bool1:
            er.assert_expedition_safety_policy(max_leifs=True, confirm_max_leifs=True)
        self.assertEqual(ctx_bool1.exception.code, "INVALID_LEIF_LIMIT")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_bool2:
            er.assert_expedition_safety_policy(max_leifs=False)
        self.assertEqual(ctx_bool2.exception.code, "INVALID_LEIF_LIMIT")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_miss:
            er.assert_expedition_safety_policy(max_leifs=3)
        self.assertEqual(ctx_miss.exception.code, "LEIF_SECOND_CHECK_REQUIRED")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_mis:
            er.assert_expedition_safety_policy(max_leifs=3, confirm_max_leifs=2)
        self.assertEqual(ctx_mis.exception.code, "LEIF_CONFIRM_MISMATCH")

        ok = er.assert_expedition_safety_policy(max_leifs=2, confirm_max_leifs=2)
        self.assertEqual(ok["max_leifs"], 2)
        self.assertEqual(ok["leif_guard"], "EXPLICIT_DUAL_CONFIRMED")

    def test_team_slot_relative_highlight_with_custom_name_no_false_positive(self) -> None:
        slots = er.EXP_PREP_COORDS["team_slots"]
        # 5 个标签全在屏（含自定义改名「光远征」），当前仅 1 队高亮
        frame_t1 = _make_prep_frame(selected_team=1)
        all_sidebar_boxes = [
            _box("战斗开始", 1110, 668),
            _box("队伍1", 68, 102),
            _box("队伍2", 68, 162),
            _box("队伍3", 68, 222),
            _box("队伍4", 68, 282),
            _box("光远征", 68, 342),
            _box("队伍1", 310, 85),
        ]
        # 绝不能因为左侧有「队伍3」或「光远征」白字就误判 3/5 队已选中！
        self.assertTrue(er.is_team_slot_highlighted(frame_t1, all_sidebar_boxes, 1, slots, custom_team_names={5: "光远征"}))
        self.assertFalse(er.is_team_slot_highlighted(frame_t1, all_sidebar_boxes, 3, slots, custom_team_names={5: "光远征"}))
        self.assertFalse(er.is_team_slot_highlighted(frame_t1, all_sidebar_boxes, 5, slots, custom_team_names={5: "光远征"}))

        # 切换到 5 队「光远征」后，5 队暖金像素唯一显著高于其他 4 队 -> 放行！
        frame_t5 = _make_prep_frame(selected_team=5)
        boxes_t5 = list(all_sidebar_boxes[:-1]) + [_box("光远征", 310, 85)]
        self.assertTrue(er.is_team_slot_highlighted(frame_t5, boxes_t5, 5, slots, custom_team_names={5: "光远征"}))
        self.assertFalse(er.is_team_slot_highlighted(frame_t5, boxes_t5, 1, slots, custom_team_names={5: "光远征"}))

    def test_auto_battle_rejects_silver_white_off_icon(self) -> None:
        roi = er.EXP_BATTLE_COORDS["auto_battle_roi"]
        off_frame = _make_battle_frame(auto_on=False)
        on_frame = _make_battle_frame(auto_on=True)
        boxes = [_box("AUTO", 1105, 42)]
        self.assertFalse(er.is_auto_battle_enabled(off_frame, boxes, roi))
        self.assertTrue(er.is_auto_battle_enabled(on_frame, boxes, roi))

    def test_disconnect_modal_not_misclassified_as_settlement(self) -> None:
        disc_boxes = [_box("网络连接不稳定，请重新连接", 640, 320), _box("确认", 640, 560)]
        st = er.detect_settlement_state(disc_boxes)
        self.assertFalse(st["settled"])
        self.assertTrue(st["network_error"])

        bare_confirm = [_box("提示", 640, 300), _box("确认", 640, 560)]
        st2 = er.detect_settlement_state(bare_confirm)
        self.assertFalse(st2["settled"])

        real_settle = [_box("战斗结果", 640, 140), _box("伤害量 1,234,567", 640, 340), _box("离开", 126, 665)]
        st3 = er.detect_settlement_state(real_settle)
        self.assertTrue(st3["settled"])
        self.assertEqual(st3["damage"], 1_234_567)

    def test_dry_run_strict_zero_clicks(self) -> None:
        sim = FakeExpeditionSimulator()
        runner = er.ExpeditionRunner(sim, dry_run=True, bosses="moroi,symaqus,gigantes", max_runs=5)
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(sim.taps, [])
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner._safe_tap((100, 100), "illegal")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")


class TestExpeditionLiveStaminaTripleLock(unittest.TestCase):
    """完全还原实机 exp_stamina_modal.png（无中文生命之叶/天空石字样 + 真实像素缓冲）的 3 重硬锁测试。"""

    def _single_room(self) -> dict[str, Any]:
        return {
            "moroi": [
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}
            ]
        }

    def test_live_modal_triple_lock_allows_leif_then_stops_at_limit(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "live_dual_card", "initial_side": "right", "after_left_tap_side": "left"},
                {"on_attempt": 3, "kind": "live_dual_card", "initial_side": "left", "after_left_tap_side": "left"},
            ],
            skystones=21547,
            leifs=1416,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=3,
            max_leifs=1,
            confirm_max_leifs=1,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "LEIF_LIMIT_REACHED")
        self.assertEqual(res["leifs_used"], 1)
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["skystones_before"], 21547)
        self.assertEqual(res["skystones_after"], 21547)
        # 校验显式点击了左卡 (495,372) 与购买 (748,550)，且第 2 次触顶点击了取消 (533,550)
        tap_dict = {lbl: pt for pt, lbl in sim.taps}
        self.assertEqual(tap_dict["stamina_select_leif_card"], (495, 372))
        self.assertEqual(tap_dict["stamina_buy_leif_1"], (748, 550))
        self.assertEqual(tap_dict["stamina_cancel_leif_limit"], (533, 550))
        self.assertIn("tap_log", res)
        self.assertGreater(len(res["tap_log"]), 0)

    def test_right_card_default_selected_when_leif_zero_refuses_buy_and_cancels(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "live_dual_card", "leif_held": 0, "initial_side": "right"},
            ],
            leifs=0,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_leifs=3,
            confirm_max_leifs=3,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "LEIFS_DEPLETED")
        self.assertEqual(res["leifs_used"], 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_leifs_depleted", labels)
        self.assertFalse(any("stamina_buy_leif" in lbl for lbl in labels))

    def test_border_stuck_on_right_skystone_card_triggers_visual_lock_abort(self) -> None:
        # 即使左卡持有>0，如果点击左卡后黄框仍停留在右卡天空石 -> 像素硬锁拦截！
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "live_dual_card", "initial_side": "right", "stuck_on_right": True},
            ],
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner.run()
        self.assertEqual(ctx.exception.code, "SKYSTONE_SELECTION_DETECTED")
        self.assertEqual(runner.leifs_used, 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_border_lock_failed", labels)
        self.assertFalse(any("stamina_buy_leif" in lbl for lbl in labels))

    def test_missing_green_leaf_icon_and_60_mismatch_blocked(self) -> None:
        sim_icon = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "live_dual_card", "draw_leaf_icon": False},
            ],
        )
        r_icon = er.ExpeditionRunner(
            sim_icon,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx1:
            r_icon.run()
        self.assertEqual(ctx1.exception.code, "STAMINA_LEAF_ICON_MISMATCH")
        self.assertEqual(r_icon.leifs_used, 0)

        sim_60 = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "left_card_60_mismatch"},
            ],
        )
        r_60 = er.ExpeditionRunner(
            sim_60,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx2:
            r_60.run()
        self.assertEqual(ctx2.exception.code, "STAMINA_LEFT_CARD_MISMATCH")
        self.assertEqual(r_60.leifs_used, 0)

    def test_post_buy_skystone_decrease_aborts_immediately(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "live_dual_card", "steal_skystones": True},
            ],
            skystones=21547,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner.run()
        self.assertEqual(ctx.exception.code, "SKYSTONE_DECREASED_ABORT")
        self.assertEqual(runner.skystones_before, 21547)
        self.assertEqual(runner.skystones_after, 21517)
        self.assertEqual(runner.leifs_used, 0)

    def test_zero_leifs_default_and_cancel_close_retry(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room(),
            stamina_triggers=[{"on_attempt": 1, "kind": "live_dual_card"}],
            lag_drops={"stamina_cancel": 1},
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_leifs=0,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "OUT_OF_STAMINA")
        self.assertEqual(res["leifs_used"], 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_zero_leifs", labels)
        self.assertIn("stamina_cancel_zero_leifs_retry1", labels)


class TestExpeditionFlowRecoveryBattleAndAudit(unittest.TestCase):
    def test_room_unavailable_from_recruit_overlay_skips_dead_row_and_refreshes_no_loop(self) -> None:
        # Row 0 抢满/已参加且半透明覆盖在房间页上方 -> 跳到 Row 1 成功进战，绝不死循环点 Row 0
        recruit_script = {
            "moroi": [
                {
                    "private_p1": [
                        {
                            "level": "阶段:3",
                            "members": "(3/8)",
                            "enter": "入场",
                            "already_joined": True,
                            "overlay_on_room": True,
                        },
                        {"level": "阶段:2", "members": "(2/8)", "enter": "入场"},
                    ],
                    "public_p1": [],
                }
            ]
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_unavailable_retries=3,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["level"], 2)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("recruit_enter_lv3", labels)
        self.assertIn("room_unavailable_confirm", labels)
        self.assertIn("recruit_enter_lv2", labels)

    def test_room_unavailable_from_prep_recovers_back_to_recruit_without_desync(self) -> None:
        # 准备页点「战斗开始」后触发 ROOM_UNAVAILABLE -> 关闭弹窗 -> 从准备页安全退回招募页再刷新重进
        recruit_script = {
            "moroi": [
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []},
                {"private_p1": [{"level": "阶段:3", "members": "(1/8)", "enter": "入场"}], "public_p1": []},
            ]
        }
        sim = FakeExpeditionSimulator(
            recruit_script=recruit_script,
            prep_unavailable_on_attempt=1,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_refreshes=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("prep_recover_back", labels)
        self.assertIn("room_recover_back", labels)
        self.assertIn("recruit_refresh_after_unavailable", labels)

    def test_no_double_tap_on_battle_start_during_black_loading_and_multistep_settle(self) -> None:
        recruit_script = {
            "gigantes": [
                {"private_p1": [{"level": "阶段:3", "members": "(3/8)", "enter": "入场"}], "public_p1": []}
            ]
        }
        sim = FakeExpeditionSimulator(
            recruit_script=recruit_script,
            loading_black_polls=4,
            auto_initially_off=True,
            disconnect_before_settle=True,
            battle_polls_before_settle=3,
            settle_steps=2,
            settle_lands_on="room",
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            battle_load_timeout_s=15.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["team_id"], 4)
        # 严格校验离开准备页后绝未重按 (1110, 668)
        start_taps = [lbl for _, lbl in sim.taps if lbl.startswith("prep_start_battle")]
        self.assertEqual(len(start_taps), 1)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("battle_enable_auto", labels)
        self.assertIn("settle_advance_center_1", labels)
        self.assertIn("settle_exit_step_2", labels)
        self.assertIn("settle_room_back_to_recruit", labels)

    def test_semi_transparent_claim_modal_and_boss_rotation(self) -> None:
        recruit_script = {
            "moroi": [{"private_p1": [], "public_p1": []}],
            "symaqus": [
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []},
            ],
        }
        sim = FakeExpeditionSimulator(
            recruit_script=recruit_script,
            semi_transparent_claim_modal=True,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi,symaqus",
            max_runs=2,
            max_refreshes=1,
            claim_interval=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 2)
        self.assertEqual(res["claim_all_count"], 1)
        labels = [lbl for _, lbl in sim.taps]
        # 半透明弹窗透出底层地图字样时仍必须点击弹窗内「全部领取」而非提前退出
        self.assertIn("claim_all_step_1", labels)

    def test_recruit_drawer_leaking_claim_all_not_misread_as_map_and_cooldown_waits(self) -> None:
        recruit_script = {
            "moroi": [
                {"private_p1": [], "public_p1": []},
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []},
            ]
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        sim.refresh_cooldown_text = "剩余时间：4秒"
        sim.recruit_leaks_claim_all = True
        sleeps: list[float] = []
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_refreshes=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=sleeps.append,
        )
        # 校验招募抽屉页透出暗态「查看全部结果」时，绝不误判为地图页
        runner._last_boxes = [
            _box("非公开招募", 712, 102),
            _box("查看全部结果", 861, 665),
            _box("没有招募中的远征队", 900, 380),
        ]
        self.assertFalse(runner._is_on_map_page())
        self.assertTrue(runner._is_on_recruit_page())

        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        # 冷却 4 秒被等待（4.3s），且点击了实机校准刷新坐标 (1177, 156)
        self.assertTrue(any(s >= 4.0 for s in sleeps), f"未等待刷新冷却: {sleeps}")
        refresh_taps = [pt for pt, lbl in sim.taps if lbl == "recruit_refresh_1"]
        self.assertEqual(refresh_taps, [(1177, 156)])

    def test_midrun_exception_preserves_consumed_leifs_in_audit_and_rejects_json_bool(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "audit_out")
            audit_json = os.path.join(out_dir, "audit.json")
            root = argparse.ArgumentParser()
            sub = root.add_subparsers(dest="cmd", required=True)
            er.register_subparser(sub)

            # 1) 中途异常：Run 1 消耗了 1 片叶子并完成 1 场，Run 2 触发异常 -> 审计报告必须保留真实 leifs_used=1, runs_completed=1
            args = root.parse_args([
                "expedition",
                "--bosses",
                "moroi",
                "--max-runs",
                "2",
                "--max-leifs",
                "2",
                "--confirm-max-leifs",
                "2",
                "--refresh-wait",
                "0",
                "--battle-poll-interval",
                "0",
                "--out-dir",
                out_dir,
                "--audit-log",
                audit_json,
                "--execute",
                "--json-out",
            ])
            sim = FakeExpeditionSimulator(
                recruit_script={
                    "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
                },
                stamina_triggers=[{"on_attempt": 1, "kind": "live_dual_card"}],
                abort_after_runs=1,
                skystones=21547,
            )
            buf = io.StringIO()
            old_stdout = sys.stdout
            try:
                sys.stdout = buf
                rc = er.run_cli(args, driver=sim)
            finally:
                sys.stdout = old_stdout

            self.assertEqual(rc, 1)
            with open(audit_json, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertFalse(saved["ok"])
            self.assertEqual(saved["code"], "SIMULATED_MIDRUN_ABORT")
            self.assertEqual(saved["runs_completed"], 1)
            self.assertEqual(saved["leifs_used"], 1)
            self.assertGreater(saved["actions_executed"], 0)
            self.assertEqual(saved["skystones_before"], 21547)
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "audit.md")))

            # 2) JSON 配置传入 bool max_leifs=true 必须被严格拦截（不得被 int(True)==1 绕过）
            bool_cfg = os.path.join(tmp, "bool_cfg.json")
            with open(bool_cfg, "w", encoding="utf-8") as fh:
                json.dump({"max_leifs": True, "confirm_max_leifs": True}, fh)
            script_path = os.path.join(SCRIPT_DIR, "expedition_runner.py")
            proc_bool = subprocess.run(
                [sys.executable, script_path, "--config", bool_cfg, "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_bool.returncode, 1)
            err_bool = json.loads(proc_bool.stdout)
            self.assertFalse(err_bool["ok"])
            self.assertEqual(err_bool["code"], "INVALID_LEIF_LIMIT")

    def test_allow_sweep_confirm_roi_ignores_body_text(self) -> None:
        recruit_script = {
            "gigantes": [
                {"private_p1": [{"level": "阶段:3", "members": "(3/8)", "enter": "入场"}], "public_p1": []}
            ]
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script, room_sweep_ready=True)
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            allow_sweep=True,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertTrue(res["runs"][0]["sweep_used"])
        confirm_pts = [pt for pt, lbl in sim.taps if lbl == "room_sweep_confirm"]
        self.assertEqual(confirm_pts, [(748, 460)])

    def test_slow_ocr_exceeding_timeout_still_runs_min_two_polls(self) -> None:
        self.assertEqual(er.DEFAULT_TAP_WAIT_S, 0.9)
        self.assertEqual(er.DEFAULT_TRANSITION_TIMEOUT_S, 12.0)
        self.assertGreaterEqual(er.DEFAULT_BATTLE_LOAD_TIMEOUT_S, 15.0)

        now = [0.0]
        calls = [0]

        class SlowOcrDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                calls[0] += 1
                now[0] += 4.2  # 模拟单次全屏 CPU OCR 耗时 4.2s > timeout_s=3.5s
                if calls[0] == 1:
                    return [_box("我的通缉传单", 1115, 665)]  # 第 0 次抓到旧画面
                return [_box("非公开招募", 712, 102), _box("重新整理", 1177, 156)]

        drv = SlowOcrDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_timeout_s=3.5,
            transition_poll_s=0.08,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
            clock_fn=lambda: now[0],
        )
        ok = runner._tap_and_wait_arrival(
            (450, 225),
            "map_open_moroi",
            runner._is_on_recruit_page,
            timeout_s=3.5,
        )
        self.assertTrue(ok)
        self.assertEqual(calls[0], 2)
        self.assertEqual(runner.lag_retries, 0)
        self.assertEqual(len(drv.taps), 1)

    def test_tap_and_wait_arrival_rechecks_pred_before_retry_no_double_tap(self) -> None:
        calls = [0]

        class DelayedOpenDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                calls[0] += 1
                # max_polls=2 前 2 次仍是旧图；进入 retry1 前复检刷新时抽屉已完全打开
                if calls[0] <= 2:
                    return [_box("我的通缉传单", 1115, 665)]
                return [_box("非公开招募", 712, 102), _box("重新整理", 1177, 156)]

        drv = DelayedOpenDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        ok = runner._tap_and_wait_arrival(
            (450, 225),
            "map_open_moroi",
            runner._is_on_recruit_page,
            max_polls=2,
            max_retries=2,
        )
        self.assertTrue(ok)
        # 严禁发第 2 次点击把已打开的抽屉点关
        self.assertEqual([lbl for _, lbl in drv.taps], ["map_open_moroi"])
        self.assertEqual(runner.lag_retries, 0)

    def test_scan_map_aggregates_multiline_last_boxes_with_zero_ocr_line(self) -> None:
        ocr_line_calls = [0]

        class GuardedMapDriver(FakeExpeditionSimulator):
            def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
                _ = (box, img)
                ocr_line_calls[0] += 1
                return "乱码"

        drv = GuardedMapDriver()
        runner = er.ExpeditionRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        runner._last_frame = _blank_frame()
        runner._last_boxes = [
            _box("我的通缉传单", 1115, 665),
            _box("痛苦的追随者", 485, 180),
            _box("莫落伊", 485, 208),
            _box("完成:1", 485, 265),
            _box("绝望的", 980, 180),
            _box("史托玛库斯", 980, 208),
            _box("完成：0", 980, 265),
            _box("破灭的互灵", 830, 495),
            _box("完成：0", 830, 565),
        ]
        detected = runner.scan_expedition_map()
        self.assertEqual(ocr_line_calls[0], 0)
        self.assertEqual(set(detected.keys()), {"moroi", "symaqus", "gigantes"})
        self.assertEqual(detected["moroi"]["slot"], "slot_tl")
        self.assertFalse(detected["moroi"]["is_maxed"])
        self.assertEqual(detected["moroi"]["count_info"]["poster_count"], 1)
        self.assertEqual(detected["symaqus"]["slot"], "slot_tr")
        self.assertFalse(detected["symaqus"]["is_maxed"])
        self.assertEqual(detected["gigantes"]["slot"], "slot_bm")
        self.assertFalse(detected["gigantes"]["is_maxed"])

    def test_scan_recruit_rows_from_last_boxes_live_coords(self) -> None:
        ocr_line_calls = [0]

        class GuardedRecruitDriver(FakeExpeditionSimulator):
            def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
                _ = (box, img)
                ocr_line_calls[0] += 1
                return ""

        drv = GuardedRecruitDriver()
        runner = er.ExpeditionRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        runner._last_frame = _blank_frame()
        runner._last_boxes = [
            _box("非公开招募", 712, 102),
            _box("重新整理", 1177, 156),
            # Row 0（真实实机金丝雀 OCR 坐标与文本）
            _box("发现者", 696, 232),
            _box("epic7#mhc6xe", 738, 254),
            _box("阶段：3", 892, 223),
            _box("剩余时间：9小时27分", 932, 246),
            _box("i (1/8)", 1187, 230),
            _box("入场", 1186, 258),
            # Row 1（满房 8/8 -> 跳过）
            _box("阶段：2", 892, 340),
            _box("(8/8)", 1187, 345),
            _box("入场", 1186, 373),
            # Row 2（已参加 -> 跳过）
            _box("阶段：1", 892, 455),
            _box("(2/8)", 1187, 460),
            _box("已参加", 1186, 488),
        ]
        rows = runner.scan_recruit_rows(page_index=0)
        self.assertEqual(ocr_line_calls[0], 0)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["level"], 3)
        self.assertEqual(rows[0]["members_current"], 1)
        self.assertEqual(rows[0]["members_max"], 8)
        self.assertEqual(rows[0]["discoverer"], "epic7#mhc6xe")
        self.assertFalse(rows[0]["unavailable"])
        self.assertEqual(rows[0]["enter_xy"], (1186, 258))
        self.assertTrue(rows[1]["unavailable"])
        self.assertTrue(rows[2]["unavailable"])

    def test_holding_exactly_60_leifs_not_misclassified_as_skystone_60(self) -> None:
        frame = _make_stamina_modal_frame(selected_side="left", draw_leaf_icon=True)
        boxes = [
            _box("行动力不足", 640, 160),
            _box("1", 495, 340),
            _box("80", 545, 370),
            _box("持有：60", 495, 415),
            _box("30", 785, 340),
            _box("60", 835, 370),
            _box("持有：21547", 785, 415),
            _box("取消", 530, 550),
            _box("购买", 745, 550),
        ]
        info = er.classify_stamina_popup(boxes, frame=frame)
        self.assertEqual(info["leif_held"], 60)
        self.assertTrue(info["left_has_80"])
        self.assertFalse(info["left_has_60_mismatch"])
        self.assertTrue(info["visual"]["ok"])

    def test_exit_settlement_waits_for_screen_change_before_next_step(self) -> None:
        polls = [0]

        class StickySettleDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                polls[0] += 1
                # 点击「离开」后前 2 次 poll 仍停留在原结算页，第 3 次切回招募页
                if polls[0] <= 2:
                    return [
                        _box("战斗结果", 640, 140),
                        _box("伤害量 1,250,000", 640, 340),
                        _box("离开", 126, 665),
                    ]
                return [_box("非公开招募", 712, 102), _box("重新整理", 1177, 156)]

        drv = StickySettleDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_boxes = [
            _box("战斗结果", 640, 140),
            _box("伤害量 1,250,000", 640, 340),
            _box("离开", 126, 665),
        ]
        runner._exit_settlement()
        # 仅点击 1 次「离开」即等到画面切离，绝不在原画面空耗 max_steps
        self.assertEqual(len(drv.taps), 1)
        self.assertEqual(drv.taps[0][1], "settle_exit_step_1")

    def test_page_mutual_exclusion_room_vs_map_and_prep_static_notice(self) -> None:
        sim = FakeExpeditionSimulator()
        runner = er.ExpeditionRunner(sim, dry_run=False, sleep_fn=lambda _: None)

        # 1) 实机房间页同时有「同伴传单扫荡 20次」与底部「准备战斗」：绝不误判为地图页
        runner._last_boxes = [
            _box("同伴传单扫荡 20次", 1100, 584),
            _box("准备战斗", 1148, 659),
            _box("扫荡", 1000, 660),
        ]
        self.assertTrue(runner._is_on_room_page())
        self.assertFalse(runner._is_on_map_page())
        self.assertFalse(runner._is_on_prep_page())

        # 2) 实机准备战斗页左上角标题「准备战斗」(y=34) + 右侧静态提示「辅助英雄无法参与」(804,418) + 「战斗开始」
        runner._last_boxes = [
            _box("准备战斗", 110, 34),
            _box("辅助英雄无法参与", 804, 418),
            _box("战斗开始", 1110, 668),
            _box("光远征", 68, 342),
        ]
        self.assertTrue(runner._is_on_prep_page())
        self.assertFalse(runner._is_on_room_page())
        self.assertFalse(runner._is_on_map_page())
        self.assertFalse(runner._has_room_unavailable_notice())

        # 3) 真正的房间不可用弹窗仍须精准命中
        runner._last_boxes.append(_box("已参加该远征队，无法再次参与", 640, 340))
        self.assertTrue(runner._has_room_unavailable_notice())

    def test_prep_team_slot_live_bright_blue_highlight_1358_vs_0(self) -> None:
        # 精确还原实机 diag_03_prep.png：slots 1-4 深灰底+白字，slot 5(光远征) 亮蓝高亮且 gold=0
        frame = _blank_frame(fill=(32, 33, 30))
        slots = er.EXP_PREP_COORDS["team_slots"]
        for tid, (cx, cy) in slots.items():
            # 未选中深灰底 (RGB=[34,35,40] -> BGR=[40,35,34]) + 白字 (225,225,225)
            _paint_rect(frame, (max(0, cx - 60), cy - 22, cx + 75, cy + 22), (40, 35, 34))
            _paint_rect(frame, (cx - 18, cy - 6, cx + 52, cy + 6), (225, 225, 225))
            if tid == 5:
                # 实机选中态背景 RGB=[47,75,105] + 亮蓝高亮带 RGB=[80,135,195] (BGR=[195,135,80], b>140 & b-r>20)
                _paint_rect(frame, (max(0, cx - 60), cy - 22, cx + 75, cy + 22), (105, 75, 47))
                _paint_rect(frame, (max(0, cx - 58), cy - 20, cx + 72, cy - 8), (195, 135, 80))
                _paint_rect(frame, (max(0, cx - 58), cy + 8, cx + 72, cy + 20), (195, 135, 80))
                _paint_rect(frame, (cx - 18, cy - 6, cx + 52, cy + 6), (225, 225, 225))

        boxes = [
            _box("准备战斗", 110, 34),
            _box("战斗开始", 1110, 668),
            _box("队伍1", 68, 102),
            _box("队伍2", 68, 162),
            _box("队伍3", 68, 222),
            _box("队伍4", 68, 282),
            _box("光远征", 68, 342),
        ]
        scores = er.measure_team_slot_highlight_scores(frame, slots)
        self.assertEqual(scores[1], 0)
        self.assertEqual(scores[2], 0)
        self.assertEqual(scores[3], 0)
        self.assertEqual(scores[4], 0)
        self.assertGreater(scores[5], 1000)
        self.assertTrue(er.is_team_slot_highlighted(frame, boxes, 5, slots, custom_team_names={5: "光远征"}))
        for other in (1, 2, 3, 4):
            self.assertFalse(er.is_team_slot_highlighted(frame, boxes, other, slots, custom_team_names={5: "光远征"}))

    def test_stamina_modal_live_cream_yellow_border_and_shop_disclaimer_isolation(self) -> None:
        # 还原实机 diag_stamina_after.png：左卡上下边奶油黄 RGB=[240,238,209] (BGR=[209,238,240])，
        # 右卡未选中深蓝灰 RGB=[57,79,127] (BGR=[127,79,57])，y=486 含「商店」免责声明，购买在 (748,550)
        cream_bgr = (209, 238, 240)
        dark_blue_grey_bgr = (127, 79, 57)
        green_leaf_bgr = (55, 195, 65)

        frame_left = _blank_frame(fill=(28, 30, 38))
        _paint_rect(frame_left, (420, 305, 570, 310), cream_bgr)  # y=307 上边
        _paint_rect(frame_left, (420, 435, 570, 440), cream_bgr)  # y=437 下边
        _paint_rect(frame_left, (705, 305, 855, 312), dark_blue_grey_bgr)
        _paint_rect(frame_left, (705, 435, 855, 442), dark_blue_grey_bgr)
        _paint_rect(frame_left, (410, 340, 450, 385), green_leaf_bgr)

        boxes = [
            _box("行动力不足", 640, 160),
            _box("1", 495, 340),
            _box("80", 545, 370),
            _box("持有：1416", 495, 415),
            _box("30", 785, 340),
            _box("60", 835, 370),
            _box("持有：21547", 785, 415),
            _box("此商品与商店中出售的商品相同。", 638, 486),
            _box("取消", 533, 550),
            _box("购买", 748, 550),
        ]
        info_left = er.classify_stamina_popup(boxes, frame=frame_left)
        self.assertTrue(info_left["visual"]["ok"])
        self.assertGreaterEqual(info_left["visual"]["left_yellow"], 80)
        self.assertEqual(info_left["visual"]["right_yellow"], 0)
        self.assertEqual(info_left["confirm_forbidden_hits"], [])
        self.assertIsNotNone(info_left["buy_box"])
        self.assertEqual((info_left["buy_box"]["cx"], info_left["buy_box"]["cy"]), (748, 550))

        # 右卡选中（左卡暗蓝灰，右卡奶油黄边框）-> 必须 100% 拦截！
        frame_right = _blank_frame(fill=(28, 30, 38))
        _paint_rect(frame_right, (420, 305, 570, 312), dark_blue_grey_bgr)
        _paint_rect(frame_right, (420, 435, 570, 442), dark_blue_grey_bgr)
        _paint_rect(frame_right, (705, 305, 855, 310), cream_bgr)
        _paint_rect(frame_right, (705, 435, 855, 440), cream_bgr)
        _paint_rect(frame_right, (410, 340, 450, 385), green_leaf_bgr)

        info_right = er.classify_stamina_popup(boxes, frame=frame_right)
        self.assertFalse(info_right["visual"]["border_ok"])
        self.assertFalse(info_right["visual"]["ok"])
        self.assertEqual(info_right["visual"]["left_yellow"], 0)
        self.assertGreaterEqual(info_right["visual"]["right_yellow"], 80)

    def test_audit_report_includes_recent_tap_log_capped_at_60(self) -> None:
        sim = FakeExpeditionSimulator()
        runner = er.ExpeditionRunner(sim, dry_run=False, sleep_fn=lambda _: None)
        for idx in range(75):
            runner.tap_log.append({"type": "tap", "xy": [100, 100], "label": f"step_{idx}"})
        rep = runner._build_final_report(ok=True, stop_reason="TEST")
        self.assertEqual(len(rep["tap_log"]), 60)
        self.assertEqual(rep["tap_log"][0]["label"], "step_15")
        self.assertEqual(rep["tap_log"][-1]["label"], "step_74")
        err_rep = runner.build_error_report(er.ExpeditionSafetyError("ERR", "boom"))
        self.assertEqual(len(err_rep["tap_log"]), 60)
        self.assertTrue(rep["strategy"]["once_per_room"])
        self.assertTrue(runner.build_dry_run_summary()["strategy"]["once_per_room"])

    def test_battle_hud_damage_and_lv90_never_trigger_settlement_and_s3_empty_frame(self) -> None:
        # 实机 canary3_battle.png：右上角 (1070,91)「伤害量」与顶部 (780,19)「Lv.90」
        hud_boxes = [
            _box("Lv.90", 780, 19),
            _box("伤害量", 1070, 91),
            _box("AUTO", 1105, 42),
        ]
        self.assertTrue(er.is_in_battle_hud(hud_boxes))
        st_hud = er.detect_settlement_state(hud_boxes)
        self.assertFalse(st_hud["settled"])
        self.assertTrue(st_hud["in_battle_hud"])

        # 大招无字帧 boxes == [] 绝不误判结算
        self.assertFalse(er.detect_settlement_state([])["settled"])

        # 战斗监控器遇到大招空帧 + HUD「伤害量」继续轮询，直到真正结算页才返回
        seq = [
            [],
            hud_boxes,
            [
                _box("狂暴化", 642, 188),
                _box("伤害量", 638, 333),
                _box("306.687", 639, 385),
                _box("我的排名", 526, 462),
                _box("远征队列表", 129, 660),
                _box("战斗结果", 1006, 660),
                _box("确认", 1168, 660),
            ],
        ]
        idx = [0]

        class CutsceneBattleDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                cur = seq[min(idx[0], len(seq) - 1)]
                idx[0] += 1
                return list(cur)

        drv = CutsceneBattleDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_frame = _make_battle_frame(auto_on=True)
        runner._last_boxes = []
        settle = runner._monitor_battle_until_settled()
        self.assertTrue(settle["settled"])
        self.assertEqual(settle["damage"], 306687)
        self.assertEqual(settle["action_box"]["text"], "远征队列表")
        self.assertEqual((settle["action_box"]["cx"], settle["action_box"]["cy"]), (129, 660))

    def test_live_settle_01_parses_dot_damage_and_picks_list_btn_not_battle_result(self) -> None:
        live_settle = [
            _box("狂暴化", 642, 188),
            _box("伤害量", 638, 333),
            _box("306.687", 639, 385),
            _box("我的排名", 526, 462),
            _box("远征队列表", 129, 660),
            _box("战斗结果", 1006, 660),
            _box("确认", 1168, 660),
        ]
        st = er.detect_settlement_state(live_settle)
        self.assertTrue(st["settled"])
        self.assertEqual(st["outcome"], "ENRAGED")
        self.assertEqual(st["damage"], 306687)
        self.assertIsNotNone(st["action_box"])
        self.assertEqual(st["action_box"]["text"], "远征队列表")
        self.assertEqual((st["action_box"]["cx"], st["action_box"]["cy"]), (129, 660))

    def test_once_per_room_skips_room_with_my_rank_and_prep_with_2_of_3(self) -> None:
        # 房间页其他玩家在左侧 y<=620 的排名不影响判定；「无排名」允许进战
        room_not_joined = [
            _box("远征队参与现状", 640, 120),
            _box("第1名", 140, 280),
            _box("2/3", 220, 280),
            _box("我的排名", 120, 635),
            _box("无排名", 120, 670),
            _box("准备战斗", 1148, 659),
        ]
        self.assertFalse(er.has_already_participated_on_room(room_not_joined))

        room_joined = [
            _box("远征队参与现状", 640, 120),
            _box("我的排名", 120, 635),
            _box("第2名", 120, 670),
            _box("准备战斗", 1148, 659),
        ]
        self.assertTrue(er.has_already_participated_on_room(room_joined))

        # 准备页右下角剩余次数 3/3 允许，2/3 或 可进行2次战斗 拦停
        prep_ok = [_box("战斗开始", 1110, 668), _box("可进行3次战斗", 1080, 610), _box("3/3", 1180, 610)]
        prep_used_text = [_box("战斗开始", 1110, 668), _box("可进行2次战斗", 1080, 610)]
        prep_used_ratio = [_box("战斗开始", 1110, 668), _box("2/3", 1160, 610)]
        self.assertFalse(er.has_already_participated_on_prep(prep_ok))
        self.assertTrue(er.has_already_participated_on_prep(prep_used_text))
        self.assertTrue(er.has_already_participated_on_prep(prep_used_ratio))

        # 端到端：房间页显示已有名次 -> 立刻退出回招募列表，0 进战
        class AlreadyRankedRoomDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                boxes = super().ocr_boxes(img, crop)
                if self.state == "room":
                    boxes.extend([_box("我的排名", 120, 635), _box("第3名", 120, 670)])
                return boxes

        drv_room = AlreadyRankedRoomDriver(
            recruit_script={
                "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
            }
        )
        r_room = er.ExpeditionRunner(
            drv_room,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_refreshes=0,
            max_unavailable_retries=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res_room = r_room.run()
        self.assertTrue(res_room["ok"])
        self.assertEqual(res_room["runs_completed"], 0)
        self.assertFalse(any(lbl.startswith("prep_start_battle") for _, lbl in drv_room.taps))

        # 端到端：准备页显示「可进行2次战斗」-> 立刻退出回招募列表，0 进战
        class AlreadyUsedPrepDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                boxes = super().ocr_boxes(img, crop)
                if self.state == "prep":
                    boxes.append(_box("可进行2次战斗", 1080, 610))
                return boxes

        drv_prep = AlreadyUsedPrepDriver(
            recruit_script={
                "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
            }
        )
        r_prep = er.ExpeditionRunner(
            drv_prep,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_refreshes=0,
            max_unavailable_retries=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res_prep = r_prep.run()
        self.assertTrue(res_prep["ok"])
        self.assertEqual(res_prep["runs_completed"], 0)
        self.assertFalse(any(lbl.startswith("prep_start_battle") for _, lbl in drv_prep.taps))

    def test_session_completed_room_keys_dedup_prevents_reentering_same_room(self) -> None:
        # 同一 (moroi, 3, epic7#mhc6xe) 打完 1 场后自动加入 completed_room_keys，绝不再重复入场
        class DiscovererListDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                boxes = super().ocr_boxes(img, crop)
                if self.state == "recruit" and self.current_tab == "private":
                    boxes = [b for b in boxes if "没有招募中的远征队" not in b["text"]]
                    boxes.extend([
                        _box("发现者", 696, 232),
                        _box("epic7#mhc6xe", 738, 254),
                        _box("阶段：3", 892, 223),
                        _box("i (1/8)", 1187, 230),
                        _box("入场", 1186, 258),
                    ])
                return boxes

        drv = DiscovererListDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            bosses="moroi",
            max_runs=3,
            max_refreshes=0,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        # 虽然列表仍持续展示 epic7#mhc6xe 的 3 阶段莫洛伊房间，但去重键严格拦截第 2 次入场！
        self.assertEqual(res["runs_completed"], 1)
        self.assertIn(("moroi", 3, "epic7#mhc6xe"), runner.completed_room_keys)

    def test_auto_spinning_white_arrow_detected_as_on_zero_taps(self) -> None:
        # 实机 auto_before_tap + auto_spin_1：旋转白/青白箭头无纯绿/暖金块，双帧差 > 3.0 -> 0 点击不误关
        roi = er.EXP_BATTLE_COORDS["auto_battle_roi"]
        f_a = _blank_frame(fill=(45, 55, 60))
        _paint_rect(f_a, (1106, 18, 1126, 52), (220, 235, 225))  # 旋转位置 A（青白色）
        f_b = _blank_frame(fill=(45, 55, 60))
        _paint_rect(f_b, (1126, 22, 1148, 56), (220, 235, 225))  # 旋转位置 B（青白色）

        hud_boxes = [_box("Lv.90", 780, 19), _box("伤害量", 1070, 91), _box("50,000", 1070, 125)]
        self.assertTrue(er.is_auto_icon_spinning(f_a, f_b, roi))
        self.assertFalse(er.is_auto_icon_spinning(f_a, f_a, roi))
        self.assertTrue(er.is_auto_battle_enabled(f_a, hud_boxes, roi, frame2=f_b))

        snap_idx = [0]
        poll_idx = [0]

        class SpinningAutoDriver(FakeExpeditionSimulator):
            def snap(self) -> Any:
                snap_idx[0] += 1
                return f_a if snap_idx[0] % 2 == 1 else f_b

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                poll_idx[0] += 1
                if poll_idx[0] <= 3:
                    return list(hud_boxes)
                return [
                    _box("狂暴化", 642, 188),
                    _box("伤害量", 638, 333),
                    _box("306.687", 639, 385),
                    _box("远征队列表", 129, 660),
                ]

        drv = SpinningAutoDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_frame = f_a
        runner._last_boxes = list(hud_boxes)
        settle = runner._monitor_battle_until_settled()
        self.assertTrue(settle["settled"])
        # 旋转中绝不误点 AUTO 按钮！
        self.assertEqual([t for t in drv.taps if t[1] == "battle_enable_auto"], [])

    def test_auto_static_white_icon_and_stalled_damage_taps_once_after_two_polls(self) -> None:
        # 1) 静止银白图标 + 伤害停滞：首帧不盲点，连续 2 次 HUD 轮询确认后才点 1 次 (1126,36)，单场最多点 1 次
        static_frame = _make_battle_frame(auto_on=False)
        stalled_hud = [_box("Lv.90", 780, 19), _box("伤害量", 1070, 91), _box("50,000", 1070, 125)]
        poll_idx = [0]
        taps_after_poll: list[int] = []

        class StalledAutoDriver(FakeExpeditionSimulator):
            def snap(self) -> Any:
                return static_frame

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                taps_after_poll.append(len(self.taps))
                poll_idx[0] += 1
                if poll_idx[0] <= 4:
                    return list(stalled_hud)
                return [_box("狂暴化", 642, 188), _box("远征队列表", 129, 660)]

        drv = StalledAutoDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_frame = static_frame
        runner._last_boxes = list(stalled_hud)
        settle = runner._monitor_battle_until_settled()
        self.assertTrue(settle["settled"])
        # 第 1 次 poll 结束后仍 0 点击；第 2 次后恰好点击 1 次 (1126,36)，后续绝不重复点击
        self.assertEqual(taps_after_poll[0], 0)
        auto_taps = [pt for pt, lbl in drv.taps if lbl == "battle_enable_auto"]
        self.assertEqual(auto_taps, [(1126, 36)])

        # 2) 伤害持续增长时即使静止帧也不误点 AUTO
        dmg_seq = ["50,000", "120,000", "210,000"]
        d_idx = [0]

        class GrowingDamageDriver(FakeExpeditionSimulator):
            def snap(self) -> Any:
                return static_frame

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                if d_idx[0] < len(dmg_seq):
                    dmg = dmg_seq[d_idx[0]]
                    d_idx[0] += 1
                    return [_box("Lv.90", 780, 19), _box("伤害量", 1070, 91), _box(dmg, 1070, 125)]
                return [_box("狂暴化", 642, 188), _box("远征队列表", 129, 660)]

        drv_grow = GrowingDamageDriver()
        r_grow = er.ExpeditionRunner(
            drv_grow,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        r_grow._last_frame = static_frame
        r_grow._last_boxes = [_box("Lv.90", 780, 19), _box("伤害量", 1070, 91), _box("10,000", 1070, 125)]
        r_grow._monitor_battle_until_settled()
        self.assertEqual([t for t in drv_grow.taps if t[1] == "battle_enable_auto"], [])

    def test_grey_sweep_button_no_confirm_falls_back_to_real_battle(self) -> None:
        # 灰态扫荡点击无确认弹窗仍停房间页：严禁假报 SWEEP_DONE，主流程自动回退走准备战斗进战
        class GreySweepDriver(FakeExpeditionSimulator):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                if self.state == "room" and _near(xy, er.EXP_ROOM_COORDS["sweep_btn"]):
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    return  # 灰态按钮点击无效，仍停留在 room
                super().tap(xy, wait_s=wait_s, label=label)

        sim = GreySweepDriver(
            recruit_script={
                "gigantes": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
            },
            room_sweep_ready=True,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            allow_sweep=True,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertFalse(res["runs"][0]["sweep_used"])
        self.assertEqual(res["runs"][0]["outcome"], "VICTORY")
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("room_sweep_gigantes", labels)
        self.assertIn("room_prep_battle_gigantes", labels)
        self.assertIn("prep_start_battle_gigantes", labels)

    def test_claim_all_modal_click_to_close_hint_and_top_title(self) -> None:
        # 实机 Wave 1 汇总弹窗仅底部显示 (603,694): ×点击关闭 + 顶标题 查看全部结果，无全部领取/确认按钮
        class ClickCloseClaimDriver(FakeExpeditionSimulator):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                if self.state == "claim_modal" and _near(xy, (603, 694), tol=50):
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    self.state = "map"
                    return
                super().tap(xy, wait_s=wait_s, label=label)

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "claim_modal":
                    return [
                        _box("查看全部结果", 640, 145),
                        _box("×点击关闭", 603, 694),
                        _box("我的通缉传单", 1115, 665),
                    ]
                return super().ocr_boxes(img, crop)

        drv = ClickCloseClaimDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        ok = runner.claim_all_results_on_map()
        self.assertTrue(ok)
        self.assertEqual(drv.state, "map")
        close_taps = [pt for pt, lbl in drv.taps if lbl.startswith("claim_all_click_close")]
        self.assertEqual(close_taps, [(603, 694)])

    def test_boss_defeated_click_close_popup_recovers_to_next_room(self) -> None:
        # 实机 Wave 2：公开房点准备战斗瞬间被同伴击杀，弹「远征队结束 / 已击退首领 / 无法再入场 / 点击关闭」
        killed_once = [False]

        class BossKilledPopupDriver(FakeExpeditionSimulator):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                if self.state == "room" and _near(xy, er.EXP_ROOM_COORDS["prep_battle_btn"]) and not killed_once[0]:
                    killed_once[0] = True
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    self.state = "boss_killed_modal"
                    return
                if self.state == "boss_killed_modal" and _near(xy, (642, 479), tol=40):
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    self.state = "recruit"
                    return
                super().tap(xy, wait_s=wait_s, label=label)

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "boss_killed_modal":
                    return [
                        _box("远征队结束", 640, 218),
                        _box("已击退首领。", 640, 348),
                        _box("无法再入场。", 640, 369),
                        _box("点击关闭", 642, 479),
                    ]
                return super().ocr_boxes(img, crop)

        sim = BossKilledPopupDriver(
            recruit_script={
                "gigantes": [
                    {
                        "private_p1": [],
                        "public_p1": [
                            {"level": "阶段:3", "members": "(5/8)", "enter": "入场"},
                            {"level": "阶段:3", "members": "(2/8)", "enter": "入场"},
                        ],
                    },
                    {
                        "private_p1": [],
                        "public_p1": [
                            {"level": "阶段:3", "members": "(1/8)", "enter": "入场"},
                        ],
                    },
                ]
            }
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            max_refreshes=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        dismiss_pts = [pt for pt, lbl in sim.taps if lbl == "room_unavailable_confirm"]
        self.assertEqual(dismiss_pts, [(642, 479)])

    def test_read_top_skystones_ignores_gold_and_reads_exact_21612(self) -> None:
        sim = FakeExpeditionSimulator(skystones=21612)
        runner = er.ExpeditionRunner(sim, dry_run=False, sleep_fn=lambda _: None)
        runner._last_frame = _blank_frame()
        runner._last_boxes = [
            _box("620,414,270", 781, 34),
            _box("21,612", 915, 34),
            _box("战斗开始", 1110, 668),
        ]
        self.assertEqual(runner._read_top_skystones(), 21612)
        # 无天空石 box 时回退窄 ROI (875,16,962,52) 同样不串读左侧金币
        runner._last_boxes = [_box("620,414,270", 781, 34)]
        self.assertEqual(runner._read_top_skystones(), 21612)

    def test_code_quality_hygiene_and_no_dead_constants(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        private_ip_re = re.compile(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|43\.\d+\.\d+\.\d+)\b")
        secret_re = re.compile(
            r"-----BEGIN "
            r".*PRIVATE KEY-----"
            r"|\b(?:sk-|ghp_|github_pat_|AKIA)[A-Za-z0-9_-]{16,}"
        )
        for fname in ("expedition_runner.py", "test_expedition_runner.py"):
            fpath = os.path.join(SCRIPT_DIR, fname)
            with open(fpath, "r", encoding="utf-8") as fh:
                src = fh.read()
            for lineno, line in enumerate(src.splitlines(), start=1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符 ({len(line)})")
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
            if not fname.startswith("test_"):
                self.assertIsNone(forbidden_path_re.search(src), f"{fname} 含硬编码个人路径")
                self.assertIsNone(private_ip_re.search(src), f"{fname} 含私有 IP")
                self.assertIsNone(secret_re.search(src), f"{fname} 含疑似凭据")


class TestExpeditionPixelFastEngineV114(unittest.TestCase):
    @staticmethod
    def _make_pixel_frame(
        *,
        bg: tuple[int, int, int] | None = None,
        map_green: bool = False,
        slot_blue_id: int | None = None,
        leaf_green: bool = False,
        hp_green: bool = False,
        active_tab: str | None = None,
        lit_rows: tuple[int, ...] = (),
        dark_rows: bool = False,
    ) -> Any:
        eff_bg = bg if bg is not None else ((115, 120, 125) if map_green else (30, 32, 38))
        frame = _blank_frame(fill=eff_bg)
        if dark_rows:
            for y in er.EXP_RECRUIT_COORDS["row_ys"]:
                _paint_rect(frame, er.build_recruit_row_lit_roi(int(y)), (0, 0, 0))
        for idx in lit_rows:
            y = int(er.EXP_RECRUIT_COORDS["row_ys"][idx])
            _paint_rect(frame, er.build_recruit_row_lit_roi(y), (58, 60, 62))
        if map_green:
            _paint_rect(frame, (1035, 648, 1235, 688), (30, 175, 45))
        if slot_blue_id is not None:
            cx, cy = er.EXP_PREP_COORDS["team_slots"][slot_blue_id]
            _paint_rect(frame, (cx - 50, cy - 18, cx + 60, cy + 18), (220, 145, 55))
        if leaf_green:
            _paint_rect(frame, (405, 335, 455, 395), (45, 195, 55))
        if hp_green:
            _paint_rect(frame, (285, 36, 745, 51), (40, 210, 45))
        if active_tab is not None:
            tab_roi = er.EXP_PIXEL_ROIS["recruit_tab_gold_rois"][active_tab]
            _paint_rect(frame, (tab_roi[0] + 10, tab_roi[1] + 6, tab_roi[2] - 10, tab_roi[3] - 6), (80, 195, 235))
        return frame

    def test_classify_screen_pixels_distinguishes_8_screen_classes_and_python_list(self) -> None:
        # 1) 主地图：map_green > 7000
        f_map = self._make_pixel_frame(map_green=True)
        px_map = er.classify_screen_pixels(f_map)
        self.assertTrue(px_map["available"])
        self.assertGreater(px_map["map_green"], 7000)
        self.assertEqual(px_map["state_hint"], "MAP")

        # 2) 空招募页：r0_mean < 1 且 active_tab == private
        f_empty = self._make_pixel_frame(active_tab="private", dark_rows=True)
        px_empty = er.classify_screen_pixels(f_empty)
        self.assertLess(px_empty["r0_mean"], 1.0)
        self.assertEqual(px_empty["lit_rows"], [])
        self.assertEqual(px_empty["active_tab"], "private")
        self.assertEqual(px_empty["state_hint"], "RECRUIT_EMPTY")

        # 3) 有房间招募页：r0_mean > 50 且仅亮起行命中
        f_rows = self._make_pixel_frame(active_tab="public", dark_rows=True, lit_rows=(0, 2))
        px_rows = er.classify_screen_pixels(f_rows)
        self.assertGreater(px_rows["r0_mean"], 50.0)
        self.assertEqual(px_rows["lit_rows"], [0, 2])
        self.assertEqual(px_rows["active_tab"], "public")
        self.assertEqual(px_rows["state_hint"], "RECRUIT_HAS_ROWS")

        # 4) 准备战斗页：slot_blue > 1000
        f_prep = self._make_pixel_frame(slot_blue_id=5)
        px_prep = er.classify_screen_pixels(f_prep)
        self.assertGreater(px_prep["slot_blue"], 1000)
        self.assertEqual(px_prep["state_hint"], "PREP")

        # 5) 行动力不足弹窗：leaf_green > 800
        f_stam = self._make_pixel_frame(leaf_green=True)
        px_stam = er.classify_screen_pixels(f_stam)
        self.assertGreater(px_stam["leaf_green"], 800)
        self.assertEqual(px_stam["map_green"], 0)
        self.assertEqual(px_stam["state_hint"], "STAMINA_POPUP")

        # 6) 战斗中：hp_green > 5000
        f_battle = self._make_pixel_frame(hp_green=True)
        px_battle = er.classify_screen_pixels(f_battle)
        self.assertGreater(px_battle["hp_green"], 5000)
        self.assertEqual(px_battle["state_hint"], "BATTLE")

        # 7) 结算/房间页：hp_green == 0 且无其他强特征
        f_settle = self._make_pixel_frame(bg=(30, 32, 38))
        px_settle = er.classify_screen_pixels(f_settle)
        self.assertEqual(px_settle["hp_green"], 0)
        self.assertEqual(px_settle["state_hint"], "SETTLE_OR_ROOM")

        # 8) 黑屏加载帧
        f_black = self._make_pixel_frame(bg=(0, 0, 0))
        px_black = er.classify_screen_pixels(f_black)
        self.assertEqual(px_black["state_hint"], "BLACK_LOADING")

        # frame=None 优雅降级
        px_none = er.classify_screen_pixels(None)
        self.assertFalse(px_none["available"])
        self.assertEqual(px_none["state_hint"], "UNKNOWN")

        # 纯 Python 2D list 兼容验证（不依赖 NumPy）
        py_battle = f_battle.tolist() if hasattr(f_battle, "tolist") else f_battle
        px_py = er.classify_screen_pixels(py_battle)
        self.assertEqual(px_py["hp_green"], px_battle["hp_green"])
        self.assertEqual(px_py["state_hint"], "BATTLE")

    def test_wait_recruit_list_ready_anti_lag_waits_through_loading_until_rows_render(self) -> None:
        loading_frame = self._make_pixel_frame(active_tab="public", dark_rows=True)
        loaded_frame = self._make_pixel_frame(active_tab="public", dark_rows=True, lit_rows=(0, 1))
        frames = [loading_frame, loading_frame, loading_frame, loaded_frame]

        class LagLoadingDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.snap_calls = 0
                self.ocr_box_calls = 0
                self.empty_roi_checks = 0

            def snap(self) -> Any:
                f = frames[min(self.snap_calls, len(frames) - 1)]
                self.snap_calls += 1
                return f

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_empty_roi"]):
                    self.empty_roi_checks += 1
                return ""

        drv = LagLoadingDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            sleep_fn=lambda _: None,
        )
        state = runner._wait_recruit_list_ready("public", timeout_s=6.0)
        self.assertEqual(state, "HAS_ROWS")
        self.assertEqual(drv.snap_calls, 4)
        self.assertEqual(drv.empty_roi_checks, 3)
        self.assertEqual(drv.ocr_box_calls, 0)

    def test_wait_recruit_list_ready_confirms_empty_only_with_empty_micro_ocr_zero_full_ocr(self) -> None:
        stale_tab_frame = self._make_pixel_frame(active_tab="private", dark_rows=True, lit_rows=(0,))
        empty_public_frame = self._make_pixel_frame(active_tab="public", dark_rows=True)
        frames = [stale_tab_frame, empty_public_frame]

        class EmptyTabDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.snap_calls = 0
                self.ocr_box_calls = 0
                self.queried_rois: list[tuple[int, int, int, int]] = []

            def snap(self) -> Any:
                f = frames[min(self.snap_calls, len(frames) - 1)]
                self.snap_calls += 1
                return f

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                self.queried_rois.append(roi)
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_empty_roi"]):
                    return "没有招募中的远征队"
                return ""

        drv = EmptyTabDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            sleep_fn=lambda _: None,
        )
        state = runner._wait_recruit_list_ready("public", timeout_s=6.0)
        self.assertEqual(state, "CONFIRMED_EMPTY")
        self.assertEqual(drv.snap_calls, 2)
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual(drv.queried_rois, [tuple(er.EXP_PIXEL_ROIS["recruit_empty_roi"])])

    def test_scan_recruit_rows_fast_parses_all_3_levels_high_priority_and_skips_dark_rows(self) -> None:
        # 仅 row 0/1/2 亮起（分别放 Lv1/Lv3/Lv2），row 3 暗态 -> row 3 必须 0 OCR
        frame = self._make_pixel_frame(active_tab="public", dark_rows=True, lit_rows=(0, 1, 2))
        row_ys = [int(y) for y in er.EXP_RECRUIT_COORDS["row_ys"]]
        roi_map = {
            er.build_fast_recruit_level_roi(row_ys[0]): "阶段：1",
            er.build_fast_recruit_members_roi(row_ys[0]): "(1/8)",
            er.build_fast_recruit_enter_roi(row_ys[0]): "入场",
            er.build_fast_recruit_discoverer_roi(row_ys[0]): "发现者A",
            er.build_fast_recruit_level_roi(row_ys[1]): "阶段：3",
            er.build_fast_recruit_members_roi(row_ys[1]): "(4/8)",
            er.build_fast_recruit_enter_roi(row_ys[1]): "入场",
            er.build_fast_recruit_discoverer_roi(row_ys[1]): "发现者B",
            er.build_fast_recruit_level_roi(row_ys[2]): "阶段：2",
            er.build_fast_recruit_members_roi(row_ys[2]): "(2/8)",
            er.build_fast_recruit_enter_roi(row_ys[2]): "入场",
            er.build_fast_recruit_discoverer_roi(row_ys[2]): "发现者C",
        }
        dark_row_rois = {
            er.build_fast_recruit_level_roi(row_ys[3]),
            er.build_fast_recruit_members_roi(row_ys[3]),
            er.build_fast_recruit_enter_roi(row_ys[3]),
            er.build_fast_recruit_discoverer_roi(row_ys[3]),
        }

        class MicroCropDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.ocr_box_calls = 0
                self.ocr_line_rois: list[tuple[int, int, int, int]] = []

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                self.ocr_line_rois.append(roi)
                return roi_map.get(roi, "")

        drv = MicroCropDriver()
        runner = er.ExpeditionRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        rows = runner.scan_recruit_rows_fast(page_index=0, frame=frame)
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual([r["level"] for r in rows], [1, 3, 2])
        self.assertEqual([r["discoverer"] for r in rows], ["发现者A", "发现者B", "发现者C"])
        self.assertTrue(all(not r["unavailable"] for r in rows))
        self.assertEqual(len(drv.ocr_line_rois), 12)
        self.assertTrue(dark_row_rois.isdisjoint(set(drv.ocr_line_rois)))

        # 验证高阶优先 3 > 2 > 1，同时 Lv2 与 Lv1 均全收绝不跳过
        pick1 = er.select_best_recruit_candidate(
            rows, allowed_levels=(1, 2, 3), prefer_high_level=True, boss_id="moroi"
        )
        assert pick1 is not None
        self.assertEqual(pick1["level"], 3)

        done_keys = {er.make_room_dedup_key("moroi", 3, "发现者B")}
        pick2 = er.select_best_recruit_candidate(
            rows,
            allowed_levels=(1, 2, 3),
            prefer_high_level=True,
            boss_id="moroi",
            completed_room_keys={k for k in done_keys if k is not None},
        )
        assert pick2 is not None
        self.assertEqual(pick2["level"], 2)

        done_keys.add(er.make_room_dedup_key("moroi", 2, "发现者C"))
        pick3 = er.select_best_recruit_candidate(
            rows,
            allowed_levels=(1, 2, 3),
            prefer_high_level=True,
            boss_id="moroi",
            completed_room_keys={k for k in done_keys if k is not None},
        )
        assert pick3 is not None
        self.assertEqual(pick3["level"], 1)

    def test_fast_rotate_skips_refresh_cooldown_zero_wait_and_switches_to_next_boss(self) -> None:
        recruit_script = {
            "moroi": [{"private_p1": [], "public_p1": []}],
            "symaqus": [
                {
                    "private_p1": [],
                    "public_p1": [{"level": "阶段:1", "members": "(2/8)", "enter": "入场"}],
                }
            ],
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        sim.refresh_cooldown_text = "剩余时间：5秒"
        sleeps: list[float] = []
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi,symaqus",
            levels="1,2,3",
            fast_rotate=True,
            max_runs=1,
            max_refreshes=1,
            refresh_wait_s=3.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=sleeps.append,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["boss_id"], "symaqus")
        self.assertEqual(res["runs"][0]["level"], 1)
        refresh_taps = [lbl for _, lbl in sim.taps if lbl.startswith("recruit_refresh")]
        self.assertEqual(refresh_taps, [])
        self.assertFalse(any(s >= 1.0 for s in sleeps), f"极速轮转遇冷却应 0 等待跳过，实际 sleeps={sleeps}")

    def test_fast_rotate_prioritizes_private_invite_boss_and_multi_cycle_empty_stop(self) -> None:
        # 地图私邀排序：poster_count > 0 排最前并按数量降序
        sim = FakeExpeditionSimulator(
            map_slots={
                "slot_tl": {"name": "痛苦的追随者莫洛伊", "count": "0/3"},
                "slot_tr": {"name": "绝望的史托玛库斯", "count": "1/3"},
                "slot_bm": {"name": "破灭的巨灵", "count": "2/3"},
            },
            recruit_script={
                "moroi": [{"private_p1": [], "public_p1": []}],
                "symaqus": [{"private_p1": [], "public_p1": []}],
                "gigantes": [{"private_p1": [], "public_p1": []}],
            },
        )
        sleeps: list[float] = []
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="all",
            fast_rotate=True,
            max_runs=3,
            max_refreshes=0,
            max_empty_cycles=2,
            empty_cycle_wait_s=0.5,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=sleeps.append,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "NO_CANDIDATES_ACROSS_ALL_BOSSES")
        self.assertEqual(res["runs_completed"], 0)
        opened = [lbl for _, lbl in sim.taps if lbl.startswith("map_open_")]
        self.assertEqual(
            opened,
            [
                "map_open_gigantes",
                "map_open_symaqus",
                "map_open_moroi",
                "map_open_gigantes",
                "map_open_symaqus",
                "map_open_moroi",
            ],
        )
        self.assertEqual(sleeps.count(0.5), 1)

    def test_battle_pixel_monitor_zero_full_ocr_while_hp_green_and_instant_micro_settle(self) -> None:
        # 3 帧战斗中（hp_green > 5000 + AUTO 旋转中）-> 1 帧过场（hp_green=0 无字）-> 1 帧结算（微裁秒退）
        f_b1 = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_b1, (1108, 22, 1144, 50), (235, 235, 235))
        f_b2 = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_b2, (1108, 22, 1144, 50), (140, 140, 140))
        f_cutscene = self._make_pixel_frame(bg=(25, 25, 30), hp_green=False)
        f_settle = self._make_pixel_frame(bg=(28, 30, 36), hp_green=False)
        seq_frames = [f_b1, f_b2, f_b1, f_b2, f_cutscene, f_settle]

        class PixelBattleDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.snap_idx = 0
                self.ocr_box_calls = 0
                self.settle_frame_reached = False

            def snap(self) -> Any:
                idx = min(self.snap_idx, len(seq_frames) - 1)
                self.snap_idx += 1
                if idx == len(seq_frames) - 1:
                    self.settle_frame_reached = True
                return seq_frames[idx]

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if not self.settle_frame_reached:
                    return ""
                if roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                    return "远征队列表"
                if roi == tuple(er.EXP_PIXEL_ROIS["settle_title_roi"]):
                    return "讨伐成功"
                if roi == tuple(er.EXP_PIXEL_ROIS["settle_damage_roi"]):
                    return "1,234,567"
                return ""

        drv = PixelBattleDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        settle = runner._monitor_battle_until_settled()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertTrue(settle["settled"])
        self.assertEqual(settle["outcome"], "VICTORY")
        self.assertEqual(settle["damage"], 1234567)
        self.assertIsNotNone(settle["action_box"])
        self.assertEqual((settle["action_box"]["cx"], settle["action_box"]["cy"]), (129, 660))
        auto_taps = [lbl for _, lbl in drv.taps if lbl == "battle_enable_auto"]
        self.assertEqual(auto_taps, [])

    def test_battle_pixel_monitor_stalled_auto_taps_once_with_zero_full_ocr(self) -> None:
        # 静态银白 AUTO 图标（双帧 0.35s 差值为 0）连续 2 次后仅点 1 次 (1126,36)，全程 0 次全屏 ocr_boxes()
        f_static = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_static, (1108, 22, 1144, 50), (220, 220, 220))
        f_settle = self._make_pixel_frame(bg=(28, 30, 36), hp_green=False)
        frames = [f_static, f_static, f_static, f_static, f_static, f_settle]

        class PixelStaticAutoDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.snap_idx = 0
                self.ocr_box_calls = 0
                self.settled_now = False

            def snap(self) -> Any:
                idx = min(self.snap_idx, len(frames) - 1)
                self.snap_idx += 1
                if idx == len(frames) - 1:
                    self.settled_now = True
                return frames[idx]

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if not self.settled_now:
                    return ""
                if roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                    return "远征队列表"
                if roi == tuple(er.EXP_PIXEL_ROIS["settle_title_roi"]):
                    return "狂暴化"
                return ""

        drv = PixelStaticAutoDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        settle = runner._monitor_battle_until_settled()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertTrue(settle["settled"])
        self.assertEqual(settle["outcome"], "ENRAGED")
        auto_taps = [pt for pt, lbl in drv.taps if lbl == "battle_enable_auto"]
        self.assertEqual(auto_taps, [(1126, 36)])

    def test_cli_v114_fast_rotate_defaults_and_overrides_dry_run_zero_clicks(self) -> None:
        parser = er.build_parser()

        # 默认极速轮转模式：fast_rotate=True, prefer_high_level=True, max_refreshes=1, max_empty_cycles=6
        args_default = parser.parse_args(["expedition", "--dry-run", "--json-out"])
        buf_default = io.StringIO()
        with redirect_stdout(buf_default):
            rc_def = er.run_cli(args_default)
        self.assertEqual(rc_def, 0)
        out_def = json.loads(buf_default.getvalue())
        self.assertEqual(out_def["schema_version"], "1.16.0")
        self.assertEqual(out_def["actions_executed"], 0)
        self.assertTrue(out_def["strategy"]["fast_rotate"])
        self.assertTrue(out_def["strategy"]["prefer_high_level"])
        self.assertEqual(out_def["strategy"]["max_refreshes"], 1)
        self.assertEqual(out_def["strategy"]["max_empty_cycles"], 6)
        self.assertEqual(out_def["strategy"]["allowed_levels"], [1, 2, 3])
        self.assertTrue(out_def["strategy"]["record_faults"])
        self.assertFalse(out_def["strategy"]["auto_recover"])
        self.assertEqual(out_def["strategy"]["max_net_recoveries"], 0)
        self.assertFalse(out_def["strategy"]["wait_reconnect"])
        self.assertFalse(out_def["safety"]["allow_skystone"])
        self.assertEqual(out_def["safety"]["max_leifs"], 0)

        # --no-fast-rotate 回退传统单首领深刷
        args_legacy = parser.parse_args(
            ["expedition", "--no-fast-rotate", "--no-prefer-high-level", "--dry-run", "--json-out"]
        )
        buf_legacy = io.StringIO()
        with redirect_stdout(buf_legacy):
            rc_leg = er.run_cli(args_legacy)
        self.assertEqual(rc_leg, 0)
        out_leg = json.loads(buf_legacy.getvalue())
        self.assertEqual(out_leg["actions_executed"], 0)
        self.assertFalse(out_leg["strategy"]["fast_rotate"])
        self.assertFalse(out_leg["strategy"]["prefer_high_level"])
        self.assertEqual(out_leg["strategy"]["max_refreshes"], 8)
        self.assertEqual(out_leg["strategy"]["max_empty_cycles"], 1)
        self.assertEqual(out_leg["strategy"]["tap_wait_s"], 0.9)

        # 显式 --max-empty-cycles 覆写
        args_cyc = parser.parse_args(["expedition", "--max-empty-cycles", "4", "--dry-run", "--json-out"])
        buf_cyc = io.StringIO()
        with redirect_stdout(buf_cyc):
            rc_cyc = er.run_cli(args_cyc)
        self.assertEqual(rc_cyc, 0)
        out_cyc = json.loads(buf_cyc.getvalue())
        self.assertEqual(out_cyc["strategy"]["max_empty_cycles"], 4)

    def test_pixel_fast_rotate_clears_stale_boxes_and_switches_bosses_with_zero_extra_ocr_boxes(self) -> None:
        # 构造真实像素帧：主地图 map_green > 7000，招募抽屉 active_tab 暖金且 map_green == 0
        # 初始扫图 1 次 ocr_boxes() 后，3 首领空列表轮转全流程 0 次额外 ocr_boxes()，
        # 且每次切换首领真实执行 recruit_back_to_map，绝不被陈旧 _last_boxes 污染
        frame_map = self._make_pixel_frame(map_green=True)
        frame_priv = self._make_pixel_frame(active_tab="private", dark_rows=True)
        frame_pub = self._make_pixel_frame(active_tab="public", dark_rows=True)

        class PurePixelRotateDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__(
                    recruit_script={
                        "moroi": [{"private_p1": [], "public_p1": []}],
                        "symaqus": [{"private_p1": [], "public_p1": []}],
                        "gigantes": [{"private_p1": [], "public_p1": []}],
                    }
                )
                self.ocr_box_calls = 0

            def snap(self) -> Any:
                if self.state == "map":
                    return frame_map
                if self.state == "recruit":
                    return frame_priv if self.current_tab == "private" else frame_pub
                return super().snap()

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                self.ocr_box_calls += 1
                return super().ocr_boxes(img, crop)

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_header_roi"]) and (
                    img is frame_priv or img is frame_pub
                ):
                    return "非公开招募 公开招募"
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_empty_roi"]):
                    return "没有招募中的远征队"
                if roi == tuple(er.EXP_RECRUIT_COORDS["refresh_cooldown_roi"]):
                    return "重新整理"
                return super().ocr_line(roi, img=img)

        drv = PurePixelRotateDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            bosses="all",
            fast_rotate=True,
            max_runs=3,
            max_refreshes=1,
            max_empty_cycles=1,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "NO_CANDIDATES_ACROSS_ALL_BOSSES")
        self.assertEqual(drv.ocr_box_calls, 1)

        nav_labels = [
            lbl
            for _, lbl in drv.taps
            if lbl.startswith("map_open_") or lbl == "recruit_back_to_map"
        ]
        self.assertEqual(
            nav_labels,
            [
                "map_open_moroi",
                "recruit_back_to_map",
                "map_open_symaqus",
                "recruit_back_to_map",
                "map_open_gigantes",
                "recruit_back_to_map",
            ],
        )

        # 验证像素排他与 _refresh_frame_only() 清空陈旧 _last_boxes + 显式「重新整理」不被陈旧冷却误拦
        runner._last_frame = frame_priv
        runner._last_boxes = [_box("我的通缉传单", 1115, 665), _box("剩余时间：9秒", 1177, 156)]
        self.assertFalse(runner._is_on_map_page_fast())
        self.assertTrue(runner._is_on_recruit_page_fast())
        self.assertTrue(
            runner._tap_recruit_refresh_respecting_cooldown("test_explicit_ready_refresh", skip_on_cooldown=True)
        )
        runner._last_frame = frame_map
        runner._last_boxes = [_box("非公开招募", 712, 102)]
        self.assertTrue(runner._is_on_map_page_fast())
        self.assertFalse(runner._is_on_recruit_page_fast())
        runner._refresh_frame_only()
        self.assertEqual(runner._last_boxes, [])

    def test_battle_pixel_monitor_low_hp_streak_3_triggers_fullscreen_ocr_fallback(self) -> None:
        # 子例 A：战斗中 hp_green 连续 3 轮归零且微裁 ROI 未命中 -> 第 3 轮自动触发全屏 ocr_boxes() 兜底识别非标结算
        f_battle = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_battle, (1108, 22, 1144, 50), (235, 235, 235))
        f_battle_spin = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_battle_spin, (1108, 22, 1144, 50), (140, 140, 140))
        f_low = self._make_pixel_frame(bg=(25, 25, 30), hp_green=False)

        class NonStandardSettleFallbackDriver(FakeExpeditionSimulator):
            def __init__(self, fallback_boxes: list[dict[str, Any]]) -> None:
                super().__init__()
                self.frames = [f_battle, f_battle_spin, f_low, f_low, f_low, f_low]
                self.snap_idx = 0
                self.ocr_box_calls = 0
                self.fallback_boxes = fallback_boxes

            def snap(self) -> Any:
                idx = min(self.snap_idx, len(self.frames) - 1)
                self.snap_idx += 1
                return self.frames[idx]

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return list(self.fallback_boxes)

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = (roi, img)
                return ""

        drv_settle = NonStandardSettleFallbackDriver(
            [_box("战斗结束", 640, 260), _box("点击画面继续", 640, 520)]
        )
        runner_settle = er.ExpeditionRunner(
            drv_settle,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        settle = runner_settle._monitor_battle_until_settled()
        self.assertTrue(settle["settled"])
        self.assertEqual(drv_settle.ocr_box_calls, 1)

        # 子例 B：hp_green 连续 3 轮归零且微裁未命中，全屏兜底检出断线弹窗 -> 立即 Fail-Closed 抛出 NETWORK_ERROR_POPUP
        drv_net = NonStandardSettleFallbackDriver(
            [_box("网络连接不稳定", 640, 320), _box("重新连接", 640, 460)]
        )
        runner_net = er.ExpeditionRunner(
            drv_net,
            dry_run=False,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner_net._monitor_battle_until_settled()
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR_POPUP")
        self.assertEqual(drv_net.ocr_box_calls, 1)

    def test_classify_screen_pixels_prep_earth_hero_green_not_misclassified_as_stamina(self) -> None:
        # 准备页有亮蓝队槽且木属性英雄绿衣重叠 (395,325,465,405) -> 仍须判定为 PREP 而非 STAMINA_POPUP
        f_prep_earth = self._make_pixel_frame(slot_blue_id=3, leaf_green=True)
        px = er.classify_screen_pixels(f_prep_earth)
        self.assertGreater(px["slot_blue"], 1000)
        self.assertGreater(px["leaf_green"], 800)
        self.assertEqual(px["state_hint"], "PREP")

    def test_exit_settlement_dark_green_confirm_not_misread_as_map_clicks_list_btn(self) -> None:
        # 还原实机结算页像素碰撞：暗遮罩背景 frame_mean ≈ 49.4，右下绿「确认」按钮 (1168,660) 落入 map_green_roi
        # 产生 map_green > 5000，左下 (65,642,195,678) 含「远征队列表」；绝不得误判为主地图跳过点击 (129,660)
        f_dark_settle = self._make_pixel_frame(bg=(48, 49, 51), map_green=True)
        f_recruit_after = self._make_pixel_frame(active_tab="public", dark_rows=True)
        px_settle = er.classify_screen_pixels(f_dark_settle)
        self.assertGreater(px_settle["map_green"], 5000)
        self.assertLess(px_settle["frame_mean"], 75.0)
        self.assertNotEqual(px_settle["state_hint"], "MAP")

        class DarkSettleExitDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.in_settle = True
                self.ocr_box_calls = 0

            def snap(self) -> Any:
                return f_dark_settle if self.in_settle else f_recruit_after

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                _ = wait_s
                self.taps.append((xy, label))
                if abs(xy[0] - 129) <= 20 and abs(xy[1] - 660) <= 20:
                    self.in_settle = False

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if self.in_settle and roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                    return "远征队列表"
                if (not self.in_settle) and roi == tuple(er.EXP_PIXEL_ROIS["recruit_header_roi"]):
                    return "非公开招募 公开招募"
                return ""

        drv = DarkSettleExitDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_frame = f_dark_settle
        runner._last_pixel_info = px_settle
        runner._last_boxes = [
            _box("Result", 640, 188),
            _box("410,769", 640, 385),
            _box("远征队列表", 129, 660),
            _box("战斗结果", 1006, 660),
            _box("确认", 1168, 660),
        ]
        self.assertFalse(runner._is_on_map_page_fast())

        runner._exit_settlement()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual([pt for pt, _ in drv.taps], [(129, 660)])
        self.assertTrue(runner._is_on_recruit_page_fast())
        self.assertEqual(runner._last_pixel_info["active_tab"], "public")

    def test_real_map_with_forest_leaf_green_and_warm_hill_gold_recognized_and_exit_settle_ok(self) -> None:
        # 还原实机 NOW_PX 主地图背景干扰：森林绿 leaf_green > 1000、暖色山丘 active_tab == 'private'、
        # map_green > 5000、frame_mean >= 85，右下角 (1065,648,1215,682) 微裁「我的通缉传单」
        f_real_map = self._make_pixel_frame(
            bg=(88, 89, 89),
            map_green=True,
            leaf_green=True,
            active_tab="private",
        )
        f_dark_settle = self._make_pixel_frame(bg=(48, 49, 51), map_green=True)

        px_map = er.classify_screen_pixels(f_real_map)
        self.assertGreater(px_map["map_green"], 5000)
        self.assertGreater(px_map["leaf_green"], 1000)
        self.assertEqual(px_map["active_tab"], "private")
        self.assertGreaterEqual(px_map["frame_mean"], 85.0)
        self.assertEqual(px_map["state_hint"], "MAP")

        class RealMapAfterSettleDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.in_settle = True
                self.ocr_box_calls = 0
                self.map_btn_text = "我的通缉传单"

            def snap(self) -> Any:
                return f_dark_settle if self.in_settle else f_real_map

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                _ = wait_s
                self.taps.append((xy, label))
                if abs(xy[0] - 129) <= 20 and abs(xy[1] - 660) <= 20:
                    self.in_settle = False

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if self.in_settle:
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                        return "远征队列表"
                    if roi == tuple(er.EXP_PIXEL_ROIS["map_btn_roi"]):
                        return "确认"
                    return ""
                if roi == tuple(er.EXP_PIXEL_ROIS["map_btn_roi"]):
                    return self.map_btn_text
                return ""

        drv = RealMapAfterSettleDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )

        # 直接在真实带森林绿/暖山丘的主地图帧校验：主地图 True，招募抽屉 False
        drv.in_settle = False
        runner._last_frame = f_real_map
        runner._last_boxes = []
        self.assertTrue(runner._is_on_map_page_fast())
        self.assertFalse(runner._is_on_recruit_page_fast())

        # 右下角微裁命中「准备战斗/战斗开始/确认」一律拒判主地图
        for non_map_txt in ("准备战斗", "战斗开始", "确认"):
            drv.map_btn_text = non_map_txt
            self.assertFalse(runner._is_on_map_page_fast())
        drv.map_btn_text = "我的通缉传单"

        # 从结算页点击 (129, 660) 回到带森林绿/暖山丘的真实主地图后，_exit_settlement() 立即正常返回（0 全屏 OCR）
        drv.in_settle = True
        runner._last_frame = f_dark_settle
        runner._last_pixel_info = er.classify_screen_pixels(f_dark_settle)
        runner._last_boxes = [
            _box("Result", 640, 188),
            _box("395,114", 640, 385),
            _box("远征队列表", 129, 660),
            _box("确认", 1168, 660),
        ]
        runner._exit_settlement()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual([pt for pt, _ in drv.taps], [(129, 660)])
        self.assertTrue(runner._is_on_map_page_fast())
        self.assertFalse(runner._is_on_recruit_page_fast())

    def test_moroi_recruit_with_green_glow_and_header_micro_ocr(self) -> None:
        # 还原莫洛伊真实招募列表页：map_green=0, slot_blue=0, 左半侧立绘绿光 leaf_green=775,
        # active_tab="ongoing", 有亮起行 + 顶栏 (630,80,1020,124) 微裁读出「非公开招募(2)公开招募」
        f_moroi_recruit = self._make_pixel_frame(
            active_tab="ongoing",
            dark_rows=True,
            lit_rows=(0,),
        )
        _paint_rect(f_moroi_recruit, (405, 335, 430, 366), (45, 195, 55))
        px = er.classify_screen_pixels(f_moroi_recruit)
        self.assertEqual(px["map_green"], 0)
        self.assertEqual(px["slot_blue"], 0)
        self.assertEqual(px["leaf_green"], 775)
        self.assertEqual(px["active_tab"], "ongoing")
        self.assertEqual(px["state_hint"], "RECRUIT_HAS_ROWS")

        class MoroiHeaderDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.header_text = "非公开招募(2)公开招募"

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_header_roi"]):
                    return self.header_text
                return ""

        drv = MoroiHeaderDriver()
        runner = er.ExpeditionRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        runner._last_frame = f_moroi_recruit
        runner._last_boxes = []
        self.assertTrue(runner._is_on_recruit_page_fast())

        # 顶栏微裁为结算禁词或空串时，严禁放行（即使有陈旧 _last_boxes 也不得回退误判）
        runner._last_boxes = [_box("非公开招募", 712, 102)]
        for bad_header in ("", "Result", "最佳记录", "狂暴化", "战斗结果"):
            drv.header_text = bad_header
            self.assertFalse(runner._is_on_recruit_page_fast())

    def test_settle_fadein_golden_vfx_rejected_by_recruit_header_and_exits_via_list_btn(self) -> None:
        # 结算淡入帧：map_green=0 + 金色特效命中 active_tab="private" + recruit_header_roi=""
        # 严禁 _is_on_recruit_page_fast() 误判提前返回；须点中屏等出「远征队列表」再点 (129,660) 回到真实招募页
        f_fadein = self._make_pixel_frame(bg=(45, 45, 48), active_tab="private", dark_rows=True)
        f_settle_ready = self._make_pixel_frame(bg=(47, 48, 50), map_green=True)
        f_real_recruit = self._make_pixel_frame(active_tab="private", dark_rows=True)

        class FadeinSettleDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.stage = "fadein"
                self.ocr_box_calls = 0

            def snap(self) -> Any:
                if self.stage == "fadein":
                    return f_fadein
                if self.stage == "settle_ready":
                    return f_settle_ready
                return f_real_recruit

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                _ = wait_s
                self.taps.append((xy, label))
                if self.stage == "fadein" and abs(xy[0] - 640) <= 50 and abs(xy[1] - 360) <= 50:
                    self.stage = "settle_ready"
                elif self.stage == "settle_ready" and abs(xy[0] - 129) <= 20 and abs(xy[1] - 660) <= 20:
                    self.stage = "recruit"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = img
                if self.stage == "fadein":
                    return ""
                if self.stage == "settle_ready":
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                        return "远征队列表"
                    if roi == tuple(er.EXP_PIXEL_ROIS["map_btn_roi"]):
                        return "确认"
                    return ""
                if roi == tuple(er.EXP_PIXEL_ROIS["recruit_header_roi"]):
                    return "非公开招募(2)公开招募"
                return ""

        drv = FadeinSettleDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner._last_frame = f_fadein
        runner._last_pixel_info = er.classify_screen_pixels(f_fadein)
        runner._last_boxes = [_box("狂暴化", 640, 188)]

        self.assertEqual(runner._last_pixel_info["active_tab"], "private")
        self.assertFalse(runner._is_on_recruit_page_fast())

        runner._exit_settlement()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual([pt for pt, _ in drv.taps], [(640, 360), (129, 660)])
        self.assertTrue(runner._is_on_recruit_page_fast())

    def test_enraged_first_frame_no_list_no_damage_waits_then_captures_597572_and_list_btn(self) -> None:
        # 狂暴化首帧：仅 settle_title_roi 读出「狂暴化」，无「远征队列表」且无伤害 -> 不提前返回 damage=None；
        # 第 2 帧完整结算：settle_title_roi="Result" + settle_damage_roi="597.572" + settle_list_roi="远征队列表"
        # -> 准确捕获 damage=597572 与 action_box=(129,660)，随后 _exit_settlement() 直点 (129,660) 到真实招募页
        f_battle = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_battle, (1108, 22, 1144, 50), (235, 235, 235))
        f_battle_spin = self._make_pixel_frame(hp_green=True)
        _paint_rect(f_battle_spin, (1108, 22, 1144, 50), (140, 140, 140))
        f_enraged_flash = self._make_pixel_frame(bg=(45, 46, 48), hp_green=False)
        f_settle_full = self._make_pixel_frame(bg=(47, 48, 50), map_green=True)
        f_real_recruit = self._make_pixel_frame(active_tab="private", dark_rows=True)

        class EnragedTwoFrameDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.seq = [f_battle, f_battle_spin, f_enraged_flash, f_settle_full]
                self.snap_idx = 0
                self.exited_to_recruit = False
                self.ocr_box_calls = 0

            def snap(self) -> Any:
                if self.exited_to_recruit:
                    return f_real_recruit
                idx = min(self.snap_idx, len(self.seq) - 1)
                self.snap_idx += 1
                return self.seq[idx]

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                _ = wait_s
                self.taps.append((xy, label))
                if abs(xy[0] - 129) <= 20 and abs(xy[1] - 660) <= 20:
                    self.exited_to_recruit = True

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                self.ocr_box_calls += 1
                return []

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                if img is f_enraged_flash:
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_title_roi"]):
                        return "狂暴化"
                    return ""
                if img is f_settle_full:
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_title_roi"]):
                        return "Result"
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_damage_roi"]):
                        return "597.572"
                    if roi == tuple(er.EXP_PIXEL_ROIS["settle_list_roi"]):
                        return "远征队列表"
                    if roi == tuple(er.EXP_PIXEL_ROIS["map_btn_roi"]):
                        return "确认"
                    return ""
                if img is f_real_recruit:
                    if roi == tuple(er.EXP_PIXEL_ROIS["recruit_header_roi"]):
                        return "非公开招募(2)公开招募"
                return ""

        drv = EnragedTwoFrameDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        settle = runner._monitor_battle_until_settled()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertTrue(settle["settled"])
        self.assertEqual(settle["damage"], 597572)
        self.assertIsNotNone(settle["action_box"])
        self.assertEqual((settle["action_box"]["cx"], settle["action_box"]["cy"]), (129, 660))
        self.assertEqual(tuple(er.EXP_PIXEL_ROIS["settle_title_roi"]), (535, 160, 745, 220))

        runner._exit_settlement()
        self.assertEqual(drv.ocr_box_calls, 0)
        self.assertEqual([pt for pt, _ in drv.taps], [(129, 660)])
        self.assertTrue(runner._is_on_recruit_page_fast())

    def test_stamina_popup_with_background_truncated_cannot_join_prioritizes_leif_triple_lock(self) -> None:
        # 还原 Wave 5d 史托玛库斯 Lv3（体力 5/360）：半透明「行动力不足」弹窗遮挡准备页「辅助英雄无法参与」成残片「无法参与」
        # 1) _start_battle_with_stamina_guard() 必须先判 _is_stamina_popup_open() 走生命之叶 3 重硬锁，严禁误点 room_unavailable_confirm
        class StaminaWithOccludedBgDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                boxes = super().ocr_boxes(img, crop)
                if self.state == "stamina_popup":
                    boxes = list(boxes) + [_box("无法参与", 1030, 560)]
                return boxes

        sim = StaminaWithOccludedBgDriver(
            recruit_script={
                "symaqus": [
                    {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}
                ]
            },
            stamina_triggers=[{"on_attempt": 1, "kind": "live_dual_card"}],
            skystones=21547,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="symaqus",
            max_runs=1,
            max_leifs=1,
            confirm_max_leifs=1,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["leifs_used"], 1)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_select_leif_card", labels)
        self.assertIn("stamina_buy_leif_1", labels)
        self.assertNotIn("room_unavailable_confirm", labels)

        # 2) _ensure_on_recruit_page_for_boss() 若遇体力不足弹窗仍悬停在准备页上方，先安全取消 (533,550) 再逐级退回招募页
        sim_rec = StaminaWithOccludedBgDriver(skystones=21547)
        sim_rec.state = "stamina_popup"
        sim_rec.current_boss = "symaqus"
        sim_rec.active_stamina_case = {"kind": "live_dual_card"}
        runner_rec = er.ExpeditionRunner(
            sim_rec,
            dry_run=False,
            bosses="symaqus",
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        runner_rec._ensure_on_recruit_page_for_boss({"boss_id": "symaqus", "boss_zh": "绝望的史托玛库斯", "tap": (950, 225)})
        rec_labels = [lbl for _, lbl in sim_rec.taps]
        self.assertEqual(rec_labels[0], "stamina_recover_cancel")
        self.assertIn("prep_recover_back", rec_labels)
        self.assertIn("room_recover_back", rec_labels)
        self.assertEqual(sim_rec.state, "recruit")


class TestExpeditionV115FaultsAndAutoRecovery(unittest.TestCase):
    """v1.15.0 集成单测：自动故障单、进战网络异常弹窗快检、可选 auto-recover 与 e7_cli 路由。"""

    def test_execute_safety_error_records_fault_ticket_and_deduplicates(self) -> None:
        class WrongPageDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                return [_box("圣域", 400, 300), _box("大厅公告", 640, 200)]

        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            parser = er.build_parser()

            # 第 1 次执行期触发 NOT_ON_EXPEDITION_MAP -> 自动写单并在 error report 返回 fault_ticket
            args1 = parser.parse_args(
                ["expedition", "--execute", "--fault-dir", fault_dir, "--json-out"]
            )
            buf1 = io.StringIO()
            with redirect_stdout(buf1):
                rc1 = er.run_cli(args1, driver=WrongPageDriver())
            self.assertEqual(rc1, 1)
            rep1 = json.loads(buf1.getvalue())
            self.assertFalse(rep1["ok"])
            self.assertEqual(rep1["code"], "NOT_ON_EXPEDITION_MAP")
            self.assertIn("fault_ticket", rep1)
            t1 = rep1["fault_ticket"]
            self.assertTrue(t1["fault_id"].startswith("FLT-"))
            self.assertEqual(len(t1["fingerprint"]), 12)
            self.assertEqual(t1["count"], 1)

            rec_full = ft.get_fault(t1["fault_id"], fault_dir=fault_dir)
            self.assertIsNotNone(rec_full)
            assert rec_full is not None
            self.assertEqual(rec_full["script"], "expedition_runner")
            self.assertEqual(rec_full["error_code"], "NOT_ON_EXPEDITION_MAP")
            self.assertIn("圣域", rec_full["ocr_snippet"])
            self.assertIn("e7_cli.py expedition", rec_full["repro_cmd"])
            self.assertTrue(os.path.isfile(os.path.join(fault_dir, "OPEN_FAULTS.md")))

            # 第 2 次相同故障复现 -> 去重合并 count=2
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = er.run_cli(args1, driver=WrongPageDriver())
            self.assertEqual(rc2, 1)
            rep2 = json.loads(buf2.getvalue())
            self.assertEqual(rep2["fault_ticket"]["fault_id"], t1["fault_id"])
            self.assertEqual(rep2["fault_ticket"]["count"], 2)

    def test_dry_run_and_no_record_faults_never_write_fault_files(self) -> None:
        class WrongPageDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                return [_box("其他页面", 640, 360)]

        with tempfile.TemporaryDirectory() as tmp:
            fault_dir_dry = os.path.join(tmp, "faults_dry")
            parser = er.build_parser()

            # 1) --dry-run 正常预览不写故障单
            args_dry = parser.parse_args(["expedition", "--dry-run", "--fault-dir", fault_dir_dry, "--json-out"])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = er.run_cli(args_dry)
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.exists(fault_dir_dry))

            # 2) --dry-run 配置报错（缺 confirm-max-leifs）同样严禁写故障单
            args_dry_err = parser.parse_args(
                ["expedition", "--dry-run", "--max-leifs", "2", "--fault-dir", fault_dir_dry, "--json-out"]
            )
            buf_err = io.StringIO()
            with redirect_stdout(buf_err):
                rc_err = er.run_cli(args_dry_err)
            self.assertEqual(rc_err, 1)
            err_rep = json.loads(buf_err.getvalue())
            self.assertNotIn("fault_ticket", err_rep)
            self.assertFalse(os.path.exists(fault_dir_dry))

            # 3) --execute --no-record-faults 捕获异常不写故障单
            fault_dir_off = os.path.join(tmp, "faults_off")
            args_off = parser.parse_args(
                ["expedition", "--execute", "--no-record-faults", "--fault-dir", fault_dir_off, "--json-out"]
            )
            buf_off = io.StringIO()
            with redirect_stdout(buf_off):
                rc_off = er.run_cli(args_off, driver=WrongPageDriver())
            self.assertEqual(rc_off, 1)
            rep_off = json.loads(buf_off.getvalue())
            self.assertNotIn("fault_ticket", rep_off)
            self.assertFalse(os.path.exists(fault_dir_off))

    def test_battle_load_network_popup_returns_network_error_immediately(self) -> None:
        for popup_text in (
            "网络连接异常 请稍后重试",
            "无法连接服务器 点击重试",
            "与服务器的连接已中断",
        ):
            with self.subTest(popup_text=popup_text):
                class LoadingNetErrDriver(FakeExpeditionSimulator):
                    def __init__(self, msg: str) -> None:
                        super().__init__()
                        self._msg = msg
                        self.state = "prep"
                        self.ocr_polls = 0

                    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                        self.taps.append((xy, label))
                        if "start_battle" in label:
                            self.state = "loading_net_err"

                    def snap(self) -> Any:
                        return _blank_frame(fill=(10, 10, 10))

                    def ocr_boxes(
                        self, img: Any = None, crop: tuple[int, int, int, int] | None = None
                    ) -> list[dict[str, Any]]:
                        self.ocr_polls += 1
                        if self.state == "loading_net_err":
                            return [_box(self._msg, 640, 360), _box("点击重试", 640, 480)]
                        return super().ocr_boxes(img, crop)

                drv = LoadingNetErrDriver(popup_text)
                runner = er.ExpeditionRunner(
                    drv,
                    dry_run=False,
                    record_faults=False,
                    battle_load_timeout_s=15.0,
                    transition_poll_s=0.0,
                    tap_wait_s=0.0,
                    sleep_fn=lambda _: None,
                )
                with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                    runner._start_battle_with_stamina_guard({"boss_id": "moroi", "boss_zh": "绝望的莫洛伊"})
                self.assertEqual(ctx.exception.code, "NETWORK_ERROR_POPUP")
                self.assertLessEqual(drv.ocr_polls, 4)

    def test_default_fail_closed_does_not_auto_recover_on_network_error(self) -> None:
        class NetErrOnLoadSim(FakeExpeditionSimulator):
            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if "start_battle" in label:
                    self.state = "net_err_popup"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "net_err_popup":
                    return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
                return super().ocr_boxes(img, crop)

        sim = NetErrOnLoadSim(
            recruit_script={
                "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
            }
        )
        factory_calls: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                sim,
                dry_run=False,
                bosses="moroi",
                max_runs=1,
                fault_dir=fault_dir,
                refresh_wait_s=0.0,
                battle_poll_interval_s=0.0,
                transition_poll_s=0.0,
                tap_wait_s=0.0,
                sleep_fn=lambda _: None,
                recovery_runner_factory=lambda **kw: factory_calls.append(kw) or None,
            )
            with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                runner.run()
            self.assertEqual(ctx.exception.code, "NETWORK_ERROR_POPUP")
            self.assertEqual(factory_calls, [])
            self.assertEqual(runner.net_recoveries_used, 0)
            faults = ft.list_faults(status="OPEN", fault_dir=fault_dir)
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0]["error_code"], "NETWORK_ERROR_POPUP")

    def test_auto_recover_handles_network_error_and_resumes_on_map(self) -> None:
        class OnceNetErrRecoverableSim(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__(
                    recruit_script={
                        "moroi": [
                            {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []},
                            {"private_p1": [{"level": "阶段:3", "members": "(3/8)", "enter": "入场"}], "public_p1": []},
                        ]
                    }
                )
                self.net_fault_injected = False
                self.force_stops: list[str] = []
                self.launches: list[str] = []

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                if self.state == "net_err_popup" and "retry" in label:
                    # 模拟 e7_recovery 点击重试后回到远征主地图
                    self.taps.append((xy, label))
                    self.state = "map"
                    return
                super().tap(xy, wait_s=wait_s, label=label)
                if "start_battle" in label and not self.net_fault_injected:
                    self.net_fault_injected = True
                    self.state = "net_err_popup"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "net_err_popup":
                    return [_box("与服务器的连接已中断", 640, 320), _box("点击重试", 640, 480)]
                return super().ocr_boxes(img, crop)

            def force_stop(self, package: str) -> str:
                self.force_stops.append(package)
                return "ok"

            def launch_app(self, package: str) -> str:
                self.launches.append(package)
                self.state = "map"
                return "ok"

        sim = OnceNetErrRecoverableSim()
        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                sim,
                dry_run=False,
                bosses="moroi",
                max_runs=1,
                auto_recover=True,
                max_net_recoveries=2,
                fault_dir=fault_dir,
                refresh_wait_s=0.0,
                battle_poll_interval_s=0.0,
                transition_poll_s=0.0,
                tap_wait_s=0.0,
                sleep_fn=lambda _: None,
            )
            res = runner.run()
            self.assertTrue(res["ok"])
            self.assertEqual(res["runs_completed"], 1)
            self.assertEqual(res["net_recoveries_used"], 1)
            self.assertEqual(len(res["net_recovery_log"]), 1)
            self.assertTrue(res["net_recovery_log"][0]["ok"])
            self.assertFalse(res["safety"]["allow_skystone"])
            self.assertTrue(res["strategy"]["once_per_room"])
            self.assertFalse(os.path.exists(fault_dir))

    def test_auto_recover_never_triggers_for_non_network_safety_errors(self) -> None:
        class WrongPageDriver(FakeExpeditionSimulator):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                return [_box("圣域", 640, 360)]

        rec_calls: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                WrongPageDriver(),
                dry_run=False,
                auto_recover=True,
                max_net_recoveries=2,
                fault_dir=fault_dir,
                sleep_fn=lambda _: None,
                recovery_runner_factory=lambda **kw: rec_calls.append(kw) or None,
            )
            with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                runner.run()
            self.assertEqual(ctx.exception.code, "NOT_ON_EXPEDITION_MAP")
            self.assertEqual(rec_calls, [])
            self.assertEqual(runner.net_recoveries_used, 0)
            faults = ft.list_faults(status="OPEN", fault_dir=fault_dir)
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0]["error_code"], "NOT_ON_EXPEDITION_MAP")

    def test_auto_recover_respects_max_net_recoveries_budget_and_records_fault(self) -> None:
        class AlwaysNetErrDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.state = "net_err_popup"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "map":
                    return super().ocr_boxes(img, crop)
                return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]

        drv = AlwaysNetErrDriver()

        class FakeRecoverRunner:
            calls = 0

            def __init__(self, **_kw: Any) -> None:
                pass

            def recover(self, *, target: str = "lobby") -> dict[str, Any]:
                FakeRecoverRunner.calls += 1
                self.assert_target = target
                # 第 1 次假装回到主地图，随后扫卡前再回到断线态触发第 2 次网络异常
                drv.state = "map"
                return {
                    "ok": True,
                    "status": "RECOVERED",
                    "final_state": "EXPEDITION_MAP",
                    "actions_executed": 1,
                    "cold_restarts_used": 0,
                }

        # 让第 1 次恢复后 _is_on_map_page 通过，但下轮进入主循环再遇网络异常
        orig_scan = er.ExpeditionRunner.scan_expedition_map

        def _scan_raises_net(self_runner: er.ExpeditionRunner) -> dict[str, dict[str, Any]]:
            drv.state = "net_err_popup"
            raise er.ExpeditionSafetyError("NETWORK_ERROR_POPUP", "扫图后再次断线", {"ocr_text": "网络连接异常"})

        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                drv,
                dry_run=False,
                auto_recover=True,
                max_net_recoveries=1,
                fault_dir=fault_dir,
                sleep_fn=lambda _: None,
                recovery_runner_factory=lambda **kw: FakeRecoverRunner(**kw),
            )
            er.ExpeditionRunner.scan_expedition_map = _scan_raises_net  # type: ignore[method-assign]
            try:
                with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                    runner.run()
            finally:
                er.ExpeditionRunner.scan_expedition_map = orig_scan  # type: ignore[method-assign]

            self.assertEqual(ctx.exception.code, "NETWORK_ERROR_POPUP")
            self.assertEqual(FakeRecoverRunner.calls, 1)
            self.assertEqual(runner.net_recoveries_used, 1)
            faults = ft.list_faults(status="OPEN", fault_dir=fault_dir)
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0]["error_code"], "NETWORK_ERROR_POPUP")

    def test_e7_cli_registers_faults_and_recover_and_routes_dry_run(self) -> None:
        parser = e7_cli.build_parser()

        # 1) recover --dry-run --json-out
        args_rec = parser.parse_args(["recover", "--target", "expedition_map", "--dry-run", "--json-out"])
        buf_rec = io.StringIO()
        with redirect_stdout(buf_rec):
            rc_rec = rec.run_cli(args_rec)
        self.assertEqual(rc_rec, 0)
        out_rec = json.loads(buf_rec.getvalue())
        self.assertTrue(out_rec["ok"])
        self.assertEqual(out_rec["mode"], "dry_run")
        self.assertEqual(out_rec["target"], "expedition_map")
        self.assertEqual(out_rec["actions_executed"], 0)

        # 2) faults list --json-out（隔离临时目录）
        with tempfile.TemporaryDirectory() as tmp:
            args_flt = parser.parse_args(["faults", "list", "--fault-dir", tmp, "--json-out"])
            buf_flt = io.StringIO()
            with redirect_stdout(buf_flt):
                rc_flt = ft.run_cli(args_flt)
            self.assertEqual(rc_flt, 0)
            out_flt = json.loads(buf_flt.getvalue())
            self.assertTrue(out_flt["ok"])
            self.assertEqual(out_flt["count"], 0)

        # 3) expedition --auto-recover --max-net-recoveries 2 --dry-run --json-out
        args_exp = parser.parse_args(
            ["expedition", "--auto-recover", "--max-net-recoveries", "2", "--dry-run", "--json-out"]
        )
        buf_exp = io.StringIO()
        with redirect_stdout(buf_exp):
            rc_exp = er.run_cli(args_exp)
        self.assertEqual(rc_exp, 0)
        out_exp = json.loads(buf_exp.getvalue())
        self.assertTrue(out_exp["ok"])
        self.assertEqual(out_exp["actions_executed"], 0)
        self.assertTrue(out_exp["strategy"]["auto_recover"])
        self.assertEqual(out_exp["strategy"]["max_net_recoveries"], 2)

    def test_attempt_network_recovery_wraps_recovery_safety_error_and_records_fault(self) -> None:
        class RecoverySafetyErrorDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__(
                    recruit_script={
                        "moroi": [
                            {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}
                        ]
                    },
                    skystones=12345,
                )
                self.state = "net_err_popup"

            def ocr_boxes(
                self, img: Any = None, crop: tuple[int, int, int, int] | None = None
            ) -> list[dict[str, Any]]:
                if self.state == "net_err_popup":
                    return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
                return super().ocr_boxes(img, crop)

            def force_stop(self, package: str) -> str:
                raise rec.RecoverySafetyError(
                    "RESOLUTION_MISMATCH",
                    "当前截屏分辨率为 1920x1080，必须为 1280x720",
                    {"width": 1920, "height": 1080},
                )

            def launch_app(self, package: str) -> str:
                return "ok"

        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            out_dir = os.path.join(tmp, "audit")
            os.makedirs(out_dir, exist_ok=True)
            ckpt_path = os.path.join(out_dir, "expedition_checkpoint.json")
            er.save_checkpoint(
                ckpt_path,
                {
                    "schema_version": er.EXPEDITION_SCHEMA_VERSION,
                    "runs_completed": 1,
                    "leifs_used": 2,
                    "skystones_before": 12345,
                    "skystones_after": 12345,
                    "claim_all_count": 1,
                    "runs": [{"run_index": 1, "boss_id": "moroi", "boss_zh": "绝望的莫洛伊", "level": 3}],
                },
            )

            # 1) runner.run() 直接验证：RecoverySafetyError 被包装为 ExpeditionSafetyError 并记单
            class RaisingRecoverRunner:
                def __init__(self, **_kw: Any) -> None:
                    pass

                def recover(self, *, target: str = "lobby") -> dict[str, Any]:
                    _ = target
                    raise rec.RecoverySafetyError(
                        "RESOLUTION_MISMATCH",
                        "当前截屏分辨率为 1920x1080，必须为 1280x720",
                        {"width": 1920, "height": 1080},
                    )

            runner = er.ExpeditionRunner(
                RecoverySafetyErrorDriver(),
                dry_run=False,
                auto_recover=True,
                max_net_recoveries=2,
                max_leifs=2,
                confirm_max_leifs=2,
                fault_dir=fault_dir,
                checkpoint_path=ckpt_path,
                sleep_fn=lambda _: None,
                recovery_runner_factory=lambda **kw: RaisingRecoverRunner(**kw),
            )
            with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                runner.run()
            self.assertEqual(ctx.exception.code, "RECOVERY_RESOLUTION_MISMATCH")
            self.assertEqual(runner.net_recoveries_used, 1)
            self.assertEqual(len(runner.net_recovery_log), 1)
            self.assertFalse(runner.net_recovery_log[0]["ok"])
            self.assertEqual(runner.net_recovery_log[0]["error_code"], "RECOVERY_RESOLUTION_MISMATCH")
            rep = runner.build_error_report(ctx.exception)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["code"], "RECOVERY_RESOLUTION_MISMATCH")
            self.assertEqual(rep["leifs_used"], 2)
            self.assertEqual(rep["runs_completed"], 1)
            self.assertEqual(rep["skystones_before"], 12345)
            self.assertIn("fault_ticket", rep)
            self.assertEqual(rep["fault_ticket"]["count"], 1)

            # 2) run_cli 完整链路验证：经真实 E7RecoveryRunner 抛出 RecoverySafetyError -> 写审计 JSON/checkpoint/故障单
            class RaisingOcrDriver(RecoverySafetyErrorDriver):
                def __init__(self) -> None:
                    super().__init__()
                    self._calls = 0

                def ocr_boxes(
                    self, img: Any = None, crop: tuple[int, int, int, int] | None = None
                ) -> list[dict[str, Any]]:
                    self._calls += 1
                    if self._calls == 1:
                        return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
                    raise rec.RecoverySafetyError(
                        "RESOLUTION_MISMATCH",
                        "当前截屏分辨率为 1920x1080，必须为 1280x720",
                        {"width": 1920, "height": 1080},
                    )

            audit_json = os.path.join(out_dir, "err_audit.json")
            parser = er.build_parser()
            args = parser.parse_args(
                [
                    "expedition",
                    "--execute",
                    "--auto-recover",
                    "--max-net-recoveries",
                    "2",
                    "--max-leifs",
                    "2",
                    "--confirm-max-leifs",
                    "2",
                    "--resume",
                    ckpt_path,
                    "--fault-dir",
                    fault_dir,
                    "--audit-log",
                    audit_json,
                    "--json-out",
                ]
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = er.run_cli(args, driver=RaisingOcrDriver())
            self.assertEqual(rc, 1)
            cli_rep = json.loads(buf.getvalue())
            self.assertEqual(cli_rep["code"], "RECOVERY_RESOLUTION_MISMATCH")
            self.assertEqual(cli_rep["leifs_used"], 2)
            self.assertEqual(cli_rep["runs_completed"], 1)
            self.assertEqual(cli_rep["skystones_before"], 12345)
            self.assertEqual(cli_rep["net_recoveries_used"], 1)
            self.assertIn("fault_ticket", cli_rep)
            self.assertTrue(os.path.isfile(audit_json))
            saved_ckpt = er.load_checkpoint(ckpt_path)
            self.assertEqual(saved_ckpt["stop_reason"], "RECOVERY_RESOLUTION_MISMATCH")
            self.assertEqual(saved_ckpt["leifs_used"], 2)
            faults = ft.list_faults(status="OPEN", fault_dir=fault_dir)
            self.assertTrue(any(f["error_code"] == "RECOVERY_RESOLUTION_MISMATCH" for f in faults))

    def test_build_recovery_driver_prefers_live_recovery_driver_when_fast_present(self) -> None:
        dummy_fast = object()

        class DualCapDriver:
            def __init__(self) -> None:
                self.fast = dummy_fast

            def force_stop(self, package: str) -> str:
                return package

            def launch_app(self, package: str) -> str:
                return package

        runner_live = er.ExpeditionRunner(DualCapDriver(), dry_run=True, sleep_fn=lambda _: None)
        wrapped = runner_live._build_recovery_driver()
        self.assertIsInstance(wrapped, rec.LiveRecoveryDriver)
        assert isinstance(wrapped, rec.LiveRecoveryDriver)
        self.assertIs(wrapped.fast, dummy_fast)

        class StubOnlyDriver:
            def force_stop(self, package: str) -> str:
                return package

            def launch_app(self, package: str) -> str:
                return package

        stub = StubOnlyDriver()
        runner_stub = er.ExpeditionRunner(stub, dry_run=True, sleep_fn=lambda _: None)
        self.assertIs(runner_stub._build_recovery_driver(), stub)

    def test_battle_load_phase_single_frame_glitch_passes_and_two_frame_popup_aborts(self) -> None:
        # 子例 A：离开准备页 -> 黑屏加载 -> 单帧网络抖动 -> 下帧进战，必须平滑通过不误中断
        class LoadPhaseGlitchDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.state = "prep"
                self.load_polls = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                self.taps.append((xy, label))
                if "start_battle" in label:
                    self.state = "loading_phase"

            def snap(self) -> Any:
                if self.state == "battle_entered":
                    return _blank_frame(fill=(80, 90, 100))
                return _blank_frame(fill=(5, 5, 5))

            def ocr_boxes(
                self, img: Any = None, crop: tuple[int, int, int, int] | None = None
            ) -> list[dict[str, Any]]:
                if self.state == "loading_phase":
                    self.load_polls += 1
                    if self.load_polls == 1:
                        # 第 1 帧离开准备页进入黑屏加载（完成 changed 阶段，进入 _battle_load_ready_or_net_err）
                        return []
                    if self.load_polls == 2:
                        # 加载阶段第 1 帧网络抖动
                        return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
                    # 下 1 帧自动恢复进入战斗
                    self.state = "battle_entered"
                    return [_box("AUTO", 1105, 42), _box("回合", 200, 42)]
                if self.state == "battle_entered":
                    return [_box("AUTO", 1105, 42), _box("回合", 200, 42)]
                return super().ocr_boxes(img, crop)

        drv_glitch = LoadPhaseGlitchDriver()
        runner_glitch = er.ExpeditionRunner(
            drv_glitch,
            dry_run=False,
            record_faults=False,
            battle_load_timeout_s=15.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        started, reason = runner_glitch._start_battle_with_stamina_guard(
            {"boss_id": "moroi", "boss_zh": "绝望的莫洛伊"}
        )
        self.assertTrue(started)
        self.assertEqual(reason, "")
        self.assertGreaterEqual(drv_glitch.load_polls, 3)

        # 子例 B：离开准备页 -> 黑屏加载 -> 连续 2 帧网络弹窗，必须立即抛 NETWORK_ERROR_POPUP
        class LoadPhasePersistentNetErrDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.state = "prep"
                self.load_polls = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                self.taps.append((xy, label))
                if "start_battle" in label:
                    self.state = "loading_phase"

            def snap(self) -> Any:
                return _blank_frame(fill=(5, 5, 5))

            def ocr_boxes(
                self, img: Any = None, crop: tuple[int, int, int, int] | None = None
            ) -> list[dict[str, Any]]:
                if self.state == "loading_phase":
                    self.load_polls += 1
                    if self.load_polls == 1:
                        # 第 1 帧纯黑屏离开准备页，确保后续进入 _battle_load_ready_or_net_err()
                        return []
                    return [_box("与服务器的连接已中断", 640, 320), _box("点击重试", 640, 480)]
                return super().ocr_boxes(img, crop)

        drv_err = LoadPhasePersistentNetErrDriver()
        runner_err = er.ExpeditionRunner(
            drv_err,
            dry_run=False,
            record_faults=False,
            battle_load_timeout_s=15.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner_err._start_battle_with_stamina_guard(
                {"boss_id": "moroi", "boss_zh": "绝望的莫洛伊"}
            )
        self.assertEqual(ctx.exception.code, "NETWORK_ERROR_POPUP")
        # 1 帧黑屏 + 连续 2 帧弹窗 = 3 帧立即熔断（远低于 max_polls=30）
        self.assertEqual(drv_err.load_polls, 3)

    def test_claim_all_delayed_modal_under_fast_tap_wait_closes_cleanly_and_respects_zero_interval(self) -> None:
        # 还原 FLT-53ae0c0d33dd / FLT-9e7a0518015d：--fast-rotate 下 tap_wait_s=0.15s，
        # 点击「查看全部结果 (861,665)」后第 1 次轮询仍为主地图，第 2 次轮询才弹出奖励弹窗（顶标题 + 底部点击关闭）；
        # claim_all_results_on_map() 必须轮询等到弹窗并点 (640,690) 关净回主地图后才返回，后续 map_open 不超时
        now = [0.0]

        def _fake_sleep(dt: float) -> None:
            now[0] += float(dt)

        class DelayedClaimModalDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.claim_tapped = False
                self.polls_after_claim = 0
                self.modal_open = False

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                now[0] += float(wait_s)
                if self.modal_open:
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    if _near(xy, (640, 690), tol=40):
                        self.modal_open = False
                        self.state = "map"
                    return
                if self.state == "map" and _near(xy, er.EXP_MAP_COORDS["claim_all_btn"]):
                    self.taps.append(((int(xy[0]), int(xy[1])), label))
                    self.claim_tapped = True
                    self.polls_after_claim = 0
                    return
                super().tap(xy, wait_s=wait_s, label=label)

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.claim_tapped and not self.modal_open and self.state == "map":
                    self.polls_after_claim += 1
                    if self.polls_after_claim == 2:
                        self.modal_open = True
                        self.claim_tapped = False
                if self.modal_open:
                    return [
                        _box("查看全部结果", 640, 145),
                        _box("点击关闭", 640, 690),
                        _box("我的通缉传单", 1115, 665),
                    ]
                return super().ocr_boxes(img, crop)

        drv = DelayedClaimModalDriver()
        runner = er.ExpeditionRunner(
            drv,
            dry_run=False,
            record_faults=False,
            fast_rotate=True,
            tap_wait_s=0.15,
            transition_poll_s=0.08,
            sleep_fn=_fake_sleep,
            clock_fn=lambda: now[0],
        )
        ok = runner.claim_all_results_on_map()
        self.assertTrue(ok)
        self.assertFalse(drv.modal_open)
        close_taps = [pt for pt, lbl in drv.taps if lbl.startswith("claim_all_click_close")]
        self.assertEqual(close_taps, [(640, 690)])

        # 弹窗已关净，紧随其后的 map_open 正常进入招募页绝不报 ENTER_RECRUIT_TIMEOUT
        runner._enter_boss_recruit_from_map(
            {"boss_id": "moroi", "boss_zh": "痛苦的追随者莫洛伊", "tap": (450, 225)}
        )
        self.assertEqual(drv.state, "recruit")

        # 子例 B：--claim-interval 0 时，循环换首领与收尾均不得主动触发 claim_all
        sim_zero = FakeExpeditionSimulator(
            recruit_script={
                "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}],
                "symaqus": [{"private_p1": [], "public_p1": []}],
            }
        )
        runner_zero = er.ExpeditionRunner(
            sim_zero,
            dry_run=False,
            record_faults=False,
            bosses="moroi,symaqus",
            max_runs=1,
            max_refreshes=0,
            claim_interval=0,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res_zero = runner_zero.run()
        self.assertTrue(res_zero["ok"])
        self.assertEqual(res_zero["runs_completed"], 1)
        self.assertEqual(res_zero["claim_all_count"], 0)
        self.assertNotIn("map_claim_all_results", [lbl for _, lbl in sim_zero.taps])

    # ------------------------------------------------------------------
    # v1.16.0: 任务中断线每 3 分钟自动连线检测 + 连通秒冷重启重登续跑单测
    # ------------------------------------------------------------------

    def test_wait_reconnect_passthrough_to_recovery_runner_and_auto_promotes_budget(self) -> None:
        """开启 --wait-reconnect 自动提升默认网络恢复预算并完整透传全部探针参数给 E7RecoveryRunner。"""

        class NetErrOnceDriver(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__(
                    recruit_script={
                        "moroi": [{"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}]
                    }
                )
                self.injected = False

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if "start_battle" in label and not self.injected:
                    self.injected = True
                    self.state = "net_err_popup"

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.state == "net_err_popup":
                    return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
                return super().ocr_boxes(img, crop)

        sim = NetErrOnceDriver()
        captured_kwargs: list[dict[str, Any]] = []
        custom_probe = lambda: {"online": True, "status_code": 200, "error": ""}

        class CaptureRecoverRunner:
            def __init__(self, **kw: Any) -> None:
                captured_kwargs.append(dict(kw))

            def recover(self, *, target: str = "lobby") -> dict[str, Any]:
                assert target == "expedition_map"
                sim.state = "map"
                return {
                    "ok": True,
                    "status": "RECOVERED",
                    "final_state": "EXPEDITION_MAP",
                    "actions_executed": 3,
                    "cold_restarts_used": 2,
                    "reconnect_probes_total": 2,
                    "reconnect_wait_elapsed_s": 360.0,
                    "online_relogin_cycles_used": 1,
                    "reconnect_probe_log": [
                        {"attempt": 1, "online": False, "status_code": None, "error": "TimeoutError", "timestamp": "t1"},
                        {"attempt": 2, "online": True, "status_code": 200, "error": "", "timestamp": "t2"},
                    ],
                }

        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            record_faults=False,
            bosses="moroi",
            max_runs=1,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=1800.0,
            max_reconnect_probes=10,
            probe_url="https://example.test/check",
            proxy_url="http://proxy.example.test:8080",
            probe_fn=custom_probe,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
            recovery_runner_factory=lambda **kw: CaptureRecoverRunner(**kw),
        )
        # 未显式传 --auto-recover / --max-net-recoveries 时，--wait-reconnect 自动安全提升为 2（不绕过 4 大红线）
        self.assertTrue(runner.auto_recover)
        self.assertEqual(runner.max_net_recoveries, 2)
        self.assertFalse(runner.safety["allow_skystone"])
        self.assertTrue(runner.once_per_room)

        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(len(captured_kwargs), 1)
        kw = captured_kwargs[0]
        self.assertTrue(kw["wait_reconnect"])
        self.assertEqual(kw["reconnect_interval_s"], 180.0)
        self.assertEqual(kw["max_reconnect_wait_s"], 1800.0)
        self.assertEqual(kw["max_reconnect_probes"], 10)
        self.assertEqual(kw["probe_url"], "https://example.test/check")
        self.assertEqual(kw["proxy_url"], "http://proxy.example.test:8080")
        self.assertIs(kw["probe_fn"], custom_probe)
        self.assertEqual(res["reconnect_probes_total"], 2)
        self.assertEqual(res["reconnect_wait_elapsed_s"], 360.0)
        self.assertEqual(res["net_recovery_log"][0]["reconnect_probes_total"], 2)

    def test_battle_disconnect_recovers_after_3min_probes_and_preserves_state_for_remaining_runs(self) -> None:
        """战斗中断线 -> 真实 E7RecoveryRunner 每 180s 探测 3 次报通即冷重启回地图 -> 保留已跑/用叶/天空石/房间去重跑完剩余场次。"""
        now = [0.0]
        sleeps: list[float] = []

        def _fake_sleep(dt: float) -> None:
            sleeps.append(float(dt))
            now[0] += float(dt)

        class MidBattleDisconnectSim(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__(
                    recruit_script={
                        "moroi": [
                            {
                                "private_p1": [
                                    {"level": "阶段:3", "members": "(2/8)", "enter": "入场", "discoverer": "玩家甲"},
                                    {"level": "阶段:3", "members": "(3/8)", "enter": "入场", "discoverer": "玩家乙"},
                                ],
                                "public_p1": [],
                            },
                            {
                                "private_p1": [
                                    {"level": "阶段:3", "members": "(2/8)", "enter": "入场", "discoverer": "玩家甲"},
                                    {"level": "阶段:3", "members": "(3/8)", "enter": "入场", "discoverer": "玩家乙"},
                                ],
                                "public_p1": [],
                            },
                        ]
                    },
                    stamina_triggers=[
                        {
                            "on_attempt": 1,
                            "kind": "live_dual_card",
                            "initial_side": "left",
                            "after_left_tap_side": "left",
                        }
                    ],
                    leifs=5,
                    skystones=4321,
                    battle_polls_before_settle=3,
                )
                self.disconnect_triggered = False
                self.recovery_phase = ""
                self.force_stops: list[str] = []
                self.launches: list[str] = []

            def snap(self) -> Any:
                if self.recovery_phase:
                    return _blank_frame(fill=(40, 40, 40))
                return super().snap()

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                if self.recovery_phase == "title" and "title" in label:
                    self.taps.append((xy, label))
                    self.recovery_phase = "lobby"
                    return
                if self.recovery_phase == "lobby" and "battle" in label:
                    self.taps.append((xy, label))
                    self.recovery_phase = "battle_menu"
                    return
                if self.recovery_phase == "battle_menu" and "season" in label:
                    self.taps.append((xy, label))
                    self.recovery_phase = "season_lobby"
                    return
                if self.recovery_phase == "season_lobby" and "expedition" in label:
                    self.taps.append((xy, label))
                    self.recovery_phase = ""
                    self.state = "map"
                    return
                if self.recovery_phase == "battle_disconnect":
                    self.taps.append((xy, label))
                    return
                super().tap(xy, wait_s=wait_s, label=label)

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                if self.state == "recruit" and not self.recovery_phase:
                    box = tuple(int(v) for v in roi)
                    rows = self._get_current_rows()
                    for idx, ry in enumerate(er.EXP_RECRUIT_COORDS["row_ys"]):
                        if idx < len(rows) and box == er.build_fast_recruit_discoverer_roi(ry):
                            return rows[idx].get("discoverer", "")
                return super().ocr_line(roi, img=img)

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if self.recovery_phase == "battle_disconnect":
                    return [_box("无法连接至版本服务器", 640, 320), _box("与服务器的连接已中断", 640, 400)]
                if self.recovery_phase == "title":
                    return [_box("轻触屏幕开始", 640, 620)]
                if self.recovery_phase == "lobby":
                    return [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
                if self.recovery_phase == "battle_menu":
                    return [_box("赛季", 308, 120), _box("一般", 126, 120)]
                if self.recovery_phase == "season_lobby":
                    return [_box("暗影商会", 1120, 620), _box("远征队", 708, 201)]
                # 第 2 场战斗中注入持续断线弹窗（前 1 场已正常消耗 1 叶子结算）
                if self.state == "battle" and self.completed_battles >= 1 and not self.disconnect_triggered:
                    self.disconnect_triggered = True
                    self.recovery_phase = "battle_disconnect"
                    return [_box("无法连接至版本服务器", 640, 320), _box("与服务器的连接已中断", 640, 400)]
                boxes = super().ocr_boxes(img, crop)
                if self.state == "recruit":
                    rows = self._get_current_rows()
                    for idx, ry in enumerate(er.EXP_RECRUIT_COORDS["row_ys"]):
                        if idx < len(rows):
                            r_item = rows[idx]
                            if r_item.get("discoverer"):
                                boxes.append(_box(r_item["discoverer"], 740, ry))
                            if r_item.get("level"):
                                boxes.append(_box(r_item["level"], 960, ry))
                            if r_item.get("members"):
                                boxes.append(_box(r_item["members"], 1150, ry - 18))
                            if r_item.get("enter"):
                                boxes.append(_box(r_item["enter"], int(er.EXP_RECRUIT_COORDS["enter_btn_x"]), ry))
                return boxes

            def force_stop(self, package: str) -> str:
                self.force_stops.append(package)
                return "ok"

            def launch_app(self, package: str) -> str:
                self.launches.append(package)
                # 第 1 次冷重启后仍无法连版本服；第 2 次（3 次探针报通后）正常进入标题页
                if len(self.launches) == 1:
                    self.recovery_phase = "battle_disconnect"
                else:
                    self.recovery_phase = "title"
                return "ok"

        probe_seq = [
            {"online": False, "status_code": None, "error": "SSLError: handshake failed"},
            {"online": False, "status_code": 503, "error": "HTTP 503"},
            {"online": True, "status_code": 200, "error": ""},
        ]
        probe_idx = [0]

        def _probe() -> dict[str, Any]:
            i = probe_idx[0]
            probe_idx[0] += 1
            return probe_seq[min(i, len(probe_seq) - 1)]

        sim = MidBattleDisconnectSim()
        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                sim,
                dry_run=False,
                bosses="moroi",
                max_runs=2,
                max_leifs=2,
                confirm_max_leifs=2,
                claim_interval=0,
                wait_reconnect=True,
                reconnect_interval_s=180.0,
                max_reconnect_wait_s=3600.0,
                max_reconnect_probes=10,
                probe_fn=_probe,
                fault_dir=fault_dir,
                refresh_wait_s=0.0,
                battle_poll_interval_s=0.0,
                transition_poll_s=0.0,
                tap_wait_s=0.0,
                sleep_fn=_fake_sleep,
                clock_fn=lambda: now[0],
            )
            res = runner.run()
            self.assertTrue(res["ok"], f"expected ok, got {res}")
            self.assertEqual(res["runs_completed"], 2)
            self.assertEqual(res["leifs_used"], 1)
            self.assertEqual(res["skystones_before"], 4321)
            self.assertEqual(res["skystones_after"], 4321)
            # 第 1 场「玩家甲」保留在 completed_room_keys，恢复后自动跳过改打「玩家乙」
            self.assertEqual([r["discoverer"] for r in res["runs"]], ["玩家甲", "玩家乙"])
            self.assertEqual(len(runner.completed_room_keys), 2)
            self.assertEqual(res["net_recoveries_used"], 1)
            self.assertEqual(res["reconnect_probes_total"], 3)
            self.assertEqual(res["reconnect_wait_elapsed_s"], 540.0)
            self.assertEqual(sleeps.count(180.0), 3)
            self.assertEqual(len(sim.force_stops), 2)
            self.assertEqual(len(sim.launches), 2)
            self.assertFalse(os.path.exists(fault_dir))
            md = er.render_expedition_markdown_report(res)
            self.assertIn("断线连线探针次数", md)
            self.assertIn("网络自愈与连线检测记录", md)

    def test_dry_run_wait_reconnect_zero_probes_zero_clicks_and_redlines_intact(self) -> None:
        """dry-run 开启 --wait-reconnect 严格 0 探测、0 点击、0 写单，且绝不绕过天空石/叶子双确认/单房红线。"""
        probe_calls: list[int] = []
        sleep_calls: list[float] = []
        sim = FakeExpeditionSimulator()

        runner = er.ExpeditionRunner(
            sim,
            dry_run=True,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=20,
            probe_fn=lambda: probe_calls.append(1) or {"online": True},
            sleep_fn=lambda dt: sleep_calls.append(dt),
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(res["reconnect_probes_total"], 0)
        self.assertEqual(probe_calls, [])
        self.assertEqual(sleep_calls, [])
        self.assertEqual(sim.taps, [])
        self.assertTrue(res["strategy"]["wait_reconnect"])
        self.assertTrue(res["strategy"]["auto_recover"])
        self.assertEqual(res["strategy"]["max_net_recoveries"], 2)
        self.assertTrue(res["strategy"]["once_per_room"])
        self.assertFalse(res["safety"]["allow_skystone"])

        # CLI dry-run + 四大红线仍严格拦截
        parser = er.build_parser()
        args_ok = parser.parse_args(["expedition", "--dry-run", "--wait-reconnect", "--json-out"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = er.run_cli(args_ok)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertTrue(out["strategy"]["wait_reconnect"])
        self.assertFalse(out["safety"]["allow_skystone"])

        # 缺 --confirm-max-leifs 仍拒
        with self.assertRaises(er.ExpeditionSafetyError) as ctx_leif:
            er.ExpeditionRunner(dry_run=True, wait_reconnect=True, max_leifs=2)
        self.assertEqual(ctx_leif.exception.code, "LEIF_SECOND_CHECK_REQUIRED")

        # allow_skystone=True 仍拒
        with self.assertRaises(er.ExpeditionSafetyError) as ctx_sky:
            er.ExpeditionRunner(dry_run=True, wait_reconnect=True, allow_skystone=True)
        self.assertEqual(ctx_sky.exception.code, "SKYSTONE_FORBIDDEN")

        # bool / 负数连线参数仍拒
        with self.assertRaises(ValueError):
            er.ExpeditionRunner(dry_run=True, wait_reconnect=True, reconnect_interval_s=True)
        with self.assertRaises(ValueError):
            er.ExpeditionRunner(dry_run=True, wait_reconnect=True, max_reconnect_probes=0)

    def test_wait_reconnect_probe_timeout_records_fault_and_preserves_audit_history(self) -> None:
        """连线探针全部超时后 Fail-Closed 写 RECONNECT_WATCH_TIMEOUT 故障单，并完整保留已完成场次/用叶/天空石历史审计。"""
        now = [0.0]

        def _fake_sleep(dt: float) -> None:
            now[0] += float(dt)

        class AlwaysOfflineSim(FakeExpeditionSimulator):
            def __init__(self) -> None:
                super().__init__()
                self.state = "ver_err"
                self.force_stops: list[str] = []
                self.launches: list[str] = []

            def snap(self) -> Any:
                return _blank_frame(fill=(30, 30, 30))

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                return [_box("无法连接至版本服务器", 640, 320), _box("网络连接失败", 640, 400)]

            def force_stop(self, package: str) -> str:
                self.force_stops.append(package)
                return "ok"

            def launch_app(self, package: str) -> str:
                self.launches.append(package)
                return "ok"

        with tempfile.TemporaryDirectory() as tmp:
            fault_dir = os.path.join(tmp, "faults")
            ckpt_path = os.path.join(tmp, "ckpt.json")
            er.save_checkpoint(
                ckpt_path,
                {
                    "schema_version": er.EXPEDITION_SCHEMA_VERSION,
                    "runs_completed": 1,
                    "leifs_used": 1,
                    "skystones_before": 9876,
                    "skystones_after": 9876,
                    "claim_all_count": 1,
                    "runs": [{"run_index": 1, "boss_id": "moroi", "boss_zh": "痛苦的追随者莫洛伊", "level": 3}],
                },
            )
            sim = AlwaysOfflineSim()
            runner = er.ExpeditionRunner(
                sim,
                dry_run=False,
                bosses="moroi",
                max_runs=3,
                max_leifs=2,
                confirm_max_leifs=2,
                wait_reconnect=True,
                reconnect_interval_s=180.0,
                max_reconnect_wait_s=3600.0,
                max_reconnect_probes=2,
                probe_fn=lambda: {"online": False, "status_code": 502, "error": "HTTP 502 Bad Gateway"},
                checkpoint_path=ckpt_path,
                fault_dir=fault_dir,
                sleep_fn=_fake_sleep,
                clock_fn=lambda: now[0],
            )
            with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                runner.run()
            self.assertEqual(ctx.exception.code, "RECONNECT_WATCH_TIMEOUT")

            rep = runner.build_error_report(ctx.exception)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["code"], "RECONNECT_WATCH_TIMEOUT")
            self.assertEqual(rep["runs_completed"], 1)
            self.assertEqual(rep["leifs_used"], 1)
            self.assertEqual(rep["skystones_before"], 9876)
            self.assertEqual(rep["skystones_after"], 9876)
            self.assertEqual(rep["net_recoveries_used"], 1)
            self.assertEqual(rep["reconnect_probes_total"], 2)
            self.assertEqual(rep["reconnect_wait_elapsed_s"], 360.0)
            self.assertEqual(len(rep["net_recovery_log"]), 1)
            self.assertEqual(rep["net_recovery_log"][0]["error_code"], "RECONNECT_WATCH_TIMEOUT")
            self.assertIn("fault_ticket", rep)

            faults = ft.list_faults(status="OPEN", fault_dir=fault_dir)
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0]["error_code"], "RECONNECT_WATCH_TIMEOUT")
            tail_txt = json.dumps(faults[0]["tap_log_tail"], ensure_ascii=False)
            self.assertIn("reconnect_probe_log", tail_txt)

    # ------------------------------------------------------------------
    # v1.16.0 红队清零回归单测（P0 凭据脱敏 / P1 切页&退结算&中段血条断线补检 / P2 代理对齐&checkpoint&显式0）
    # ------------------------------------------------------------------

    def test_redteam_p0_expedition_cli_and_error_report_redact_proxy_credentials(self) -> None:
        """P0 回归：expedition CLI 非法代理含 @ 密码/socks5/无 scheme 在 JSON/MD/stderr 中零泄漏。"""
        parser = er.build_parser()
        for bad_proxy, secret in (
            ("socks5://alice:p@ss@word@proxy.example.test:1080", "p@ss@word"),
            ("bob:mysecret77@proxy.example.test:8080", "mysecret77"),
        ):
            with self.subTest(bad_proxy=bad_proxy):
                with tempfile.TemporaryDirectory() as tmp:
                    audit_json = os.path.join(tmp, "exp_err.json")
                    args_j = parser.parse_args(
                        [
                            "expedition",
                            "--dry-run",
                            "--wait-reconnect",
                            "--proxy-url",
                            bad_proxy,
                            "--audit-log",
                            audit_json,
                            "--json-out",
                        ]
                    )
                    buf = io.StringIO()
                    with redirect_stdout(buf):
                        rc = er.run_cli(args_j)
                    self.assertEqual(rc, 1)
                    self.assertNotIn(secret, buf.getvalue())
                    self.assertIn("[REDACTED]@", buf.getvalue())
                    with open(audit_json, "r", encoding="utf-8") as fh:
                        self.assertNotIn(secret, fh.read())
                    md_path = os.path.splitext(audit_json)[0] + ".md"
                    with open(md_path, "r", encoding="utf-8") as fh:
                        self.assertNotIn(secret, fh.read())

                    args_s = parser.parse_args(
                        ["expedition", "--dry-run", "--wait-reconnect", "--proxy-url", bad_proxy]
                    )
                    err_buf = io.StringIO()
                    with mock.patch("sys.stderr", err_buf):
                        rc_s = er.run_cli(args_s)
                    self.assertEqual(rc_s, 1)
                    self.assertNotIn(secret, err_buf.getvalue())

        # build_error_report 同样对异常文本脱敏
        runner = er.ExpeditionRunner(dry_run=True)
        rep = runner.build_error_report(
            er.ExpeditionSafetyError(
                "NETWORK_ERROR_POPUP",
                "connect via http://alice:p@ss@proxy.example.test:8080 failed",
            )
        )
        self.assertNotIn("p@ss", rep["error"])
        self.assertIn("http://[REDACTED]@proxy.example.test:8080", rep["error"])

    def test_redteam_p1_transition_settle_and_mid_hp_disconnect_raise_network_error_popup(self) -> None:
        """P1-3 回归：切页超时前、退结算超时前、战斗中段血条(400<=hp<800)连续3帧与战斗超时前命中网络弹窗均改抛 NETWORK_ERROR_POPUP。"""

        class NetPopupStaticDriver(FakeExpeditionSimulator):
            def __init__(self, frame_factory: Any = None) -> None:
                super().__init__()
                self._frame_factory = frame_factory
                self.snap_calls = 0

            def snap(self) -> Any:
                self.snap_calls += 1
                if self._frame_factory is not None:
                    return self._frame_factory(self.snap_calls)
                return _blank_frame(fill=(30, 30, 30))

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                return [_box("与服务器的连接已中断", 640, 320), _box("点击重试", 640, 480)]

            def ocr_line(self, roi: tuple[int, int, int, int], img: Any = None) -> str:
                _ = (roi, img)
                return ""

        # 1) _tap_and_wait_arrival 超时前补检 -> NETWORK_ERROR_POPUP
        r1 = er.ExpeditionRunner(
            NetPopupStaticDriver(),
            dry_run=False,
            record_faults=False,
            max_lag_retries=0,
            transition_timeout_s=0.1,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx1:
            r1._tap_and_wait_arrival(
                (100, 100),
                "enter_boss",
                lambda: False,
                max_polls=2,
                fail_code="ENTER_RECRUIT_TIMEOUT",
                use_ocr=False,
            )
        self.assertEqual(ctx1.exception.code, "NETWORK_ERROR_POPUP")

        # 2) _exit_settlement 超时前补检 -> NETWORK_ERROR_POPUP（即使像素驱动未触发 ocr_boxes）
        class SettlePixelNetDriver(NetPopupStaticDriver):
            def __init__(self) -> None:
                super().__init__()
                self.ocr_calls = 0

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                self.ocr_calls += 1
                # 首次 _settle_advanced 轮询返回普通结算文字，退出超时前的最终复查返回网络断线弹窗
                if self.ocr_calls <= 1:
                    return [_box("战斗结果", 640, 140)]
                return [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]

        r2 = er.ExpeditionRunner(
            SettlePixelNetDriver(),
            dry_run=False,
            record_faults=False,
            transition_timeout_s=0.1,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx2:
            r2._exit_settlement(max_steps=1)
        self.assertEqual(ctx2.exception.code, "NETWORK_ERROR_POPUP")

        # 3) 战斗中段血条 (400 <= hp_green < 800) 连续 3 帧触发全屏复查 -> 立即抛 NETWORK_ERROR_POPUP
        hp_roi = er.EXP_PIXEL_ROIS["battle_hp_green_roi"]

        def _make_hp_frame(hp_width: int) -> Any:
            f = _blank_frame(fill=(20, 20, 20))
            _paint_rect(
                f,
                (hp_roi[0], hp_roi[1], min(hp_roi[2], hp_roi[0] + hp_width), hp_roi[3]),
                (40, 200, 40),
            )
            return f

        # 第 1 帧 hp_green >= 800 (进入 pixel_battle_seen)；第 2..4 帧 hp_green ≈ 595 (400..799) -> 第 3 帧立即检出断线
        def _mid_hp_seq(call_no: int) -> Any:
            if call_no == 1:
                return _make_hp_frame(100)  # 100*17 = 1700 px >= 800
            return _make_hp_frame(35)  # 35*17 = 595 px in [400, 800)

        drv3 = NetPopupStaticDriver(frame_factory=_mid_hp_seq)
        r3 = er.ExpeditionRunner(
            drv3,
            dry_run=False,
            record_faults=False,
            battle_timeout_s=60.0,
            battle_poll_interval_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx3:
            r3._monitor_battle_until_settled()
        self.assertEqual(ctx3.exception.code, "NETWORK_ERROR_POPUP")
        self.assertLessEqual(drv3.snap_calls, 8)

        # 4) 战斗监控到期抛 BATTLE_MONITOR_TIMEOUT 前补检 -> 命中网络弹窗改抛 NETWORK_ERROR_POPUP
        drv4 = NetPopupStaticDriver(frame_factory=lambda _n: _make_hp_frame(100))
        r4 = er.ExpeditionRunner(
            drv4,
            dry_run=False,
            record_faults=False,
            battle_timeout_s=0.0,
            battle_poll_interval_s=1.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
            clock_fn=lambda: 100.0,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx4:
            r4._monitor_battle_until_settled()
        self.assertEqual(ctx4.exception.code, "NETWORK_ERROR_POPUP")

    def test_redteam_p2_proxy_target_scheme_checkpoint_and_explicit_zero_recoveries(self) -> None:
        """P2-5/6/7 回归：http 探针优先读 HTTP_PROXY；runner.run() 异常自动落盘 checkpoint(含 completed_room_keys/wait)；显式 --max-net-recoveries 0 被尊重。"""
        # P2-5: http probe_url 优先读 HTTP_PROXY（与 e7_recovery 对齐）
        with mock.patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "http://http-only.example.test:8080",
                "HTTPS_PROXY": "http://https-only.example.test:8443",
            },
            clear=True,
        ):
            r_http = er.ExpeditionRunner(
                dry_run=True,
                wait_reconnect=True,
                probe_url="http://example.test/health",
            )
            self.assertEqual(r_http.resolved_proxy_url, "http://http-only.example.test:8080")

        # P2-7: CLI 区分未传(自动补 2) 与 显式 --max-net-recoveries 0 (尊重 0)
        parser = er.build_parser()
        args_auto = parser.parse_args(["expedition", "--dry-run", "--wait-reconnect", "--json-out"])
        buf_auto = io.StringIO()
        with redirect_stdout(buf_auto):
            self.assertEqual(er.run_cli(args_auto), 0)
        out_auto = json.loads(buf_auto.getvalue())
        self.assertEqual(out_auto["strategy"]["max_net_recoveries"], 2)
        self.assertTrue(out_auto["strategy"]["wait_reconnect_auto_promoted_net_recoveries"])

        args_zero = parser.parse_args(
            ["expedition", "--dry-run", "--wait-reconnect", "--max-net-recoveries", "0", "--json-out"]
        )
        buf_zero = io.StringIO()
        with redirect_stdout(buf_zero):
            self.assertEqual(er.run_cli(args_zero), 0)
        out_zero = json.loads(buf_zero.getvalue())
        self.assertEqual(out_zero["strategy"]["max_net_recoveries"], 0)
        self.assertFalse(out_zero["strategy"]["wait_reconnect_auto_promoted_net_recoveries"])

        # P2-6: runner.run() 直接抛 ExpeditionSafetyError 时持久化 checkpoint（含 reconnect_wait_elapsed_s 与 completed_room_keys）且可恢复
        class AlwaysOfflineSim(FakeExpeditionSimulator):
            def snap(self) -> Any:
                return _blank_frame(fill=(25, 25, 25))

            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                _ = (img, crop)
                return [_box("无法连接至版本服务器", 640, 320), _box("网络连接失败", 640, 400)]

            def force_stop(self, package: str) -> str:
                return "ok"

            def launch_app(self, package: str) -> str:
                return "ok"

        now = [0.0]

        def _sleep(dt: float) -> None:
            now[0] += float(dt)

        with tempfile.TemporaryDirectory() as tmp:
            ckpt_path = os.path.join(tmp, "ckpt.json")
            fault_dir = os.path.join(tmp, "faults")
            runner = er.ExpeditionRunner(
                AlwaysOfflineSim(),
                dry_run=False,
                wait_reconnect=True,
                reconnect_interval_s=180.0,
                max_reconnect_wait_s=3600.0,
                max_reconnect_probes=2,
                probe_fn=lambda: {"online": False, "status_code": 503, "error": "HTTP 503"},
                checkpoint_path=ckpt_path,
                fault_dir=fault_dir,
                sleep_fn=_sleep,
                clock_fn=lambda: now[0],
            )
            runner.completed_room_keys.add(("moroi", 3, "玩家甲"))
            runner.completed_room_keys.add(("symaqus", 2, "玩家乙"))
            with self.assertRaises(er.ExpeditionSafetyError) as ctx:
                runner.run()
            self.assertEqual(ctx.exception.code, "RECONNECT_WATCH_TIMEOUT")
            self.assertTrue(os.path.isfile(ckpt_path))
            saved = er.load_checkpoint(ckpt_path)
            self.assertEqual(saved["stop_reason"], "RECONNECT_WATCH_TIMEOUT")
            self.assertEqual(saved["reconnect_probes_total"], 2)
            self.assertEqual(saved["reconnect_wait_elapsed_s"], 360.0)
            self.assertEqual(
                saved["completed_room_keys"],
                [["moroi", 3, "玩家甲"], ["symaqus", 2, "玩家乙"]],
            )

            # 新实例加载同一 checkpoint 完整还原 completed_room_keys 与探针统计
            restored = er.ExpeditionRunner(dry_run=True, checkpoint_path=ckpt_path)
            self.assertEqual(
                restored.completed_room_keys,
                {("moroi", 3, "玩家甲"), ("symaqus", 2, "玩家乙")},
            )
            self.assertEqual(restored.reconnect_probes_total, 2)
            self.assertEqual(restored.reconnect_wait_elapsed_s, 360.0)


if __name__ == "__main__":
    unittest.main()
