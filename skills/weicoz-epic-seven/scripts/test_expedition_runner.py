#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/expedition_runner.py v1.0.0 完整离线单元测试。"""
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
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import expedition_runner as er


def _make_frame(w: int = 1280, h: int = 720, *, highlight_roi: tuple[int, int, int, int] | None = None) -> Any:
    """生成 1280x720 离线测试帧（可选在指定 ROI 渲染高亮像素）。"""
    if er.np is not None:
        img = er.np.zeros((h, w, 3), dtype=er.np.uint8)
        if highlight_roi is not None:
            x1, y1, x2, y2 = highlight_roi
            img[y1 + 2:y2 - 2, x1 + 2:x2 - 2] = (50, 210, 230)  # BGR 亮金
        return img
    frame = [[(0, 0, 0) for _ in range(w)] for _ in range(h)]
    if highlight_roi is not None:
        x1, y1, x2, y2 = highlight_roi
        for y in range(y1 + 2, y2 - 2):
            for x in range(x1 + 2, x2 - 2):
                frame[y][x] = (50, 210, 230)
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
    """可编程离线远征状态机驱动桩，模拟完整地图/招募/房间/备战/体力弹窗/战斗/结算/领奖页面流。"""

    def __init__(
        self,
        *,
        map_slots: dict[str, dict[str, str]] | None = None,
        recruit_script: dict[str, list[dict[str, list[dict[str, str]]]]] | None = None,
        stamina_triggers: list[dict[str, Any]] | None = None,
        lag_drops: dict[str, int] | None = None,
        room_sweep_ready: bool = False,
        auto_initially_off: bool = False,
        battle_polls_before_settle: int = 1,
        battle_damage: int = 1_250_000,
        battle_outcome: str = "胜利",
    ) -> None:
        self.map_slots = map_slots or {
            "slot_tl": {"name": "痛苦的追随者莫洛伊", "count": "3"},
            "slot_tr": {"name": "绝望的史托玛库斯", "count": "2"},
            "slot_bm": {"name": "破灭的巨灵", "count": "1"},
        }
        # recruit_script[boss_id] = list of refresh states;
        # each state = {"private_p1": [...], "private_p2": [...], "public_p1": [...], "public_p2": [...]}
        self.recruit_script = recruit_script or {}
        self.stamina_triggers = list(stamina_triggers or [])
        self.lag_drops = dict(lag_drops or {})
        self.room_sweep_ready = room_sweep_ready
        self.auto_initially_off = auto_initially_off
        self.battle_polls_before_settle = battle_polls_before_settle
        self.battle_damage = battle_damage
        self.battle_outcome = battle_outcome

        self.state: str = "map"
        self.current_boss: str = ""
        self.current_tab: str = "private"
        self.current_page: int = 0
        self.refresh_idx_by_boss: dict[str, int] = {}
        self.selected_team: int = 0
        self.auto_enabled: bool = not auto_initially_off
        self.battle_poll_count: int = 0
        self.start_battle_attempts: int = 0
        self.active_stamina_case: dict[str, Any] | None = None
        self.stamina_leif_selected: bool = False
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
        if self.state == "room" and self.room_sweep_ready:
            return _make_frame(highlight_roi=er.EXP_ROOM_COORDS["sweep_roi"])
        if self.state == "battle":
            if self.auto_enabled:
                return _make_frame(highlight_roi=er.EXP_BATTLE_COORDS["auto_battle_roi"])
            return _make_frame()
        return _make_frame()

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
                    if idx < len(rows) and rows[idx].get("race_full"):
                        self.state = "room_unavailable"
                    else:
                        self.state = "room"
                    return
            return

        if self.state == "room_unavailable":
            self.state = "recruit"
            return

        if self.state == "room":
            if _near(pt, er.EXP_ROOM_COORDS["prep_battle_btn"]):
                if self._consume_lag_drop("room_to_prep"):
                    return
                self.selected_team = 0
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
            self.state = "settle"
            return

        if self.state == "prep":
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
                if self.stamina_triggers:
                    trig = self.stamina_triggers[0]
                    if self.start_battle_attempts >= int(trig.get("on_attempt", 1)):
                        self.active_stamina_case = self.stamina_triggers.pop(0)
                        self.stamina_leif_selected = False
                        self.state = "stamina_popup"
                        return
                self.auto_enabled = not self.auto_initially_off
                self.battle_poll_count = 0
                self.state = "battle"
                return
            return

        if self.state == "stamina_popup":
            if _near(pt, (490, 355)):
                self.stamina_leif_selected = True
                return
            if _near(pt, (532, 520)):
                self.active_stamina_case = None
                self.state = "prep"
                return
            if _near(pt, (748, 520)):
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
            if _near(pt, er.EXP_SETTLE_COORDS["confirm_btn"]) or _near(pt, er.EXP_SETTLE_COORDS["leave_btn"]):
                if self._consume_lag_drop("settle_exit"):
                    return
                # 消耗当前房间的模拟行，避免重复进入同一场（若脚本还有下一刷新则推进）
                self.state = "recruit"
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
            if end_xy[1] < start_xy[1]:
                self.current_page = 1
            else:
                self.current_page = 0

    def keyevent_back(self, wait_s: float = 0.8, label: str = "") -> None:
        _ = wait_s
        self.backs.append(label)
        if self.state in ("recruit", "claim_modal"):
            self.state = "map"
        elif self.state in ("room", "prep", "stamina_popup"):
            self.state = "recruit"

    def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
        _ = img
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
            return [_box("查看全部结果", 865, 665), _box("我的通缉传单", 1115, 665)]
        if self.state == "claim_modal":
            return [_box("远征奖励", 640, 200), _box("全部领取", 640, 615)]
        if self.state == "recruit":
            return [
                _box("非公开招募", 555, 102),
                _box("公开招募", 735, 102),
                _box("进行中", 910, 102),
                _box("重新整理", 1105, 155),
            ]
        if self.state == "room_unavailable":
            return [_box("人数已满无法参与", 640, 340), _box("确认", 640, 460)]
        if self.state == "room":
            boxes = [_box("远征队参与现状", 640, 120), _box("准备战斗", 1150, 668)]
            if self.room_sweep_ready:
                boxes.extend([_box("赛季最高伤害 1,800,000", 640, 560), _box("扫荡", 965, 668)])
            else:
                boxes.append(_box("无法扫荡", 965, 668))
            return boxes
        if self.state == "sweep_confirm":
            return [_box("使用扫荡", 640, 260), _box("确认", 748, 460), _box("取消", 532, 460)]
        if self.state == "prep":
            boxes = [_box("战斗开始", 1110, 668), _box("队伍配置", 300, 80)]
            if self.selected_team > 0:
                boxes.append(_box(f"远征队{self.selected_team}", 260, 85))
            return boxes
        if self.state == "stamina_popup":
            case = self.active_stamina_case or {}
            kind = case.get("kind", "normal_leif")
            if kind == "skystone_only":
                return [
                    _box("行动力不足", 640, 180),
                    _box("消耗30天空石恢复行动力", 640, 340),
                    _box("使用天空石", 748, 520),
                    _box("取消", 532, 520),
                ]
            if kind == "forbidden_confirm":
                if not self.stamina_leif_selected:
                    return [
                        _box("恢复行动力", 640, 180),
                        _box("生命之叶", 490, 355),
                        _box("购买", 748, 520),
                        _box("取消", 532, 520),
                    ]
                return [
                    _box("恢复行动力", 640, 180),
                    _box("生命之叶", 490, 355),
                    _box("前往商城礼包", 748, 520),
                    _box("取消", 532, 520),
                ]
            if kind == "no_leif_garbled":
                return [
                    _box("行动力不足", 640, 180),
                    _box("未知道具", 490, 355),
                    _box("确认", 748, 520),
                    _box("取消", 532, 520),
                ]
            if kind == "leif_depleted":
                return [
                    _box("行动力不足", 640, 180),
                    _box("生命之叶 (0)", 490, 355),
                    _box("使用", 748, 520),
                    _box("取消", 532, 520),
                ]
            return [
                _box("恢复行动力", 640, 180),
                _box("生命之叶", 490, 355),
                _box("天空石", 810, 355),
                _box("使用", 748, 520),
                _box("取消", 532, 520),
            ]
        if self.state == "battle":
            self.battle_poll_count += 1
            if self.battle_poll_count > self.battle_polls_before_settle:
                self.state = "settle"
                return [
                    _box("战斗结果", 640, 140),
                    _box(self.battle_outcome, 640, 220),
                    _box(f"伤害量 {self.battle_damage:,}", 640, 340),
                    _box("确认", 1150, 665),
                ]
            auto_txt = "AUTO:ON" if self.auto_enabled else "AUTO:OFF"
            return [_box(auto_txt, 1105, 42), _box("回合", 200, 42)]
        if self.state == "settle":
            return [
                _box("战斗结果", 640, 140),
                _box(self.battle_outcome, 640, 220),
                _box(f"伤害量 {self.battle_damage:,}", 640, 340),
                _box("确认", 1150, 665),
            ]
        return []

    def verify_env(self) -> dict[str, Any]:
        return {"resolution": "1280x720", "capture_backend": "fake", "ok": True}

    def close(self) -> None:
        return None


class TestExpeditionPolicyAndParsers(unittest.TestCase):
    def test_coordinate_invariants_and_overrides(self) -> None:
        inv = er.verify_expedition_coordinate_invariants()
        self.assertTrue(inv["ok"], f"坐标不变量校验失败: {inv['errors']}")
        self.assertFalse(er.ALLOW_SKYSTONE_HARD_LOCK)
        # 核验关键实机标定坐标
        self.assertEqual(er.EXP_MAP_COORDS["slots"]["slot_tl"]["tap"], (450, 225))
        self.assertEqual(er.EXP_MAP_COORDS["slots"]["slot_tr"]["tap"], (950, 225))
        self.assertEqual(er.EXP_MAP_COORDS["slots"]["slot_bm"]["tap"], (785, 535))
        self.assertEqual(er.EXP_MAP_COORDS["claim_all_btn"], (865, 665))
        self.assertEqual(er.EXP_RECRUIT_COORDS["tab_private"], (555, 102))
        self.assertEqual(er.EXP_RECRUIT_COORDS["tab_public"], (735, 102))
        self.assertEqual(er.EXP_RECRUIT_COORDS["refresh_btn"], (1105, 155))
        self.assertEqual(er.EXP_RECRUIT_COORDS["row_ys"], (240, 355, 470, 585))
        self.assertEqual(er.EXP_ROOM_COORDS["sweep_btn"], (965, 668))
        self.assertEqual(er.EXP_ROOM_COORDS["prep_battle_btn"], (1150, 668))
        self.assertEqual(er.EXP_PREP_COORDS["team_slots"][5], (68, 342))
        self.assertEqual(er.EXP_PREP_COORDS["start_battle_btn"], (1110, 668))

        ov = er.resolve_expedition_coords({"map": {"claim_all_btn": [860, 660]}})
        self.assertEqual(ov["map"]["claim_all_btn"], (860, 660))

        with self.assertRaises(ValueError):
            er.resolve_expedition_coords({"map": {"claim_all_btn": [1999, 100]}})

    def test_boss_aliases_and_team_map(self) -> None:
        self.assertEqual(er.DEFAULT_BOSS_TEAM_MAP, {"moroi": 5, "symaqus": 3, "gigantes": 4, "pherus": 2, "lich": 1})
        self.assertEqual(er.normalize_boss_id("痛苦的追随者莫洛伊"), "moroi")
        self.assertEqual(er.normalize_boss_id("绝望的史托玛库斯"), "symaqus")
        self.assertEqual(er.normalize_boss_id("绝望的斯托玛库斯"), "symaqus")
        self.assertEqual(er.normalize_boss_id("破灭的巨灵"), "gigantes")
        self.assertEqual(er.normalize_boss_id("毁灭的吉甘特斯"), "gigantes")
        self.assertEqual(er.normalize_boss_id("凶恶的佩鲁斯"), "pherus")
        self.assertEqual(er.normalize_boss_id("布鲁塔尔佩鲁斯"), "pherus")
        self.assertEqual(er.normalize_boss_id("破灭的里奇"), "lich")
        self.assertEqual(er.normalize_boss_id("蓝色古木里奇"), "lich")

        tmap = er.parse_team_map("moroi=1,绝望的史托玛库斯=2")
        self.assertEqual(tmap["moroi"], 1)
        self.assertEqual(tmap["symaqus"], 2)
        self.assertEqual(tmap["gigantes"], 4)

        tmap_json = er.parse_team_map('{"gigantes": 5}')
        self.assertEqual(tmap_json["gigantes"], 5)

        with self.assertRaises(ValueError):
            er.parse_team_map("moroi=9")
        with self.assertRaises(ValueError):
            er.parse_team_map("unknown_boss=1")

    def test_levels_and_recruit_selection_filters(self) -> None:
        self.assertEqual(er.parse_levels("1,2,3"), (1, 2, 3))
        self.assertEqual(er.parse_levels("3, 2"), (2, 3))
        with self.assertRaises(ValueError):
            er.parse_levels("1,4")

        self.assertEqual(er.parse_recruit_level("阶段:3"), 3)
        self.assertEqual(er.parse_recruit_level("阶段 2"), 2)
        self.assertEqual(er.parse_recruit_level("1阶段"), 1)
        self.assertEqual(er.parse_recruit_members("(5/8)"), (5, 8))
        self.assertTrue(er.is_row_unavailable("阶段:3", "(8/8)", "入场"))
        self.assertTrue(er.is_row_unavailable("阶段:2", "(3/8)", "不可入场"))
        self.assertFalse(er.is_row_unavailable("阶段:2", "(3/8)", "入场"))

        rows = [
            {"page": 0, "row_index": 0, "level": 3, "members_current": 8, "members_max": 8, "unavailable": True},
            {"page": 0, "row_index": 1, "level": 1, "members_current": 2, "members_max": 8, "unavailable": False},
            {"page": 0, "row_index": 2, "level": 3, "members_current": 5, "members_max": 8, "unavailable": False},
            {"page": 0, "row_index": 3, "level": 2, "members_current": 1, "members_max": 8, "unavailable": False},
        ]
        # 默认按列表顺序挑首个未满有效房（row 1, level 1）
        first_pick = er.select_best_recruit_candidate(rows, allowed_levels=(1, 2, 3), prefer_high_level=False)
        self.assertIsNotNone(first_pick)
        self.assertEqual(first_pick["row_index"], 1)

        # 开启 --prefer-high-level 时优先挑高阶段（row 2, level 3）
        high_pick = er.select_best_recruit_candidate(rows, allowed_levels=(1, 2, 3), prefer_high_level=True)
        self.assertIsNotNone(high_pick)
        self.assertEqual(high_pick["row_index"], 2)
        self.assertEqual(high_pick["level"], 3)

        # 仅允许阶段 2 时精准过滤（row 3, level 2）
        lv2_pick = er.select_best_recruit_candidate(rows, allowed_levels=(2,), prefer_high_level=True)
        self.assertIsNotNone(lv2_pick)
        self.assertEqual(lv2_pick["row_index"], 3)

    def test_skystone_hard_lock_and_leif_dual_confirmation(self) -> None:
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            er.assert_expedition_safety_policy(allow_skystone=True)
        self.assertEqual(ctx.exception.code, "SKYSTONE_FORBIDDEN")

        for bad_key in ("use_skystone", "buy_skystone", "allow_skystone", "refill_with_skystone"):
            with self.assertRaises(er.ExpeditionSafetyError) as ctx_cfg:
                er.assert_expedition_safety_policy(raw_config={bad_key: True})
            self.assertEqual(ctx_cfg.exception.code, "SKYSTONE_FORBIDDEN")

        # 默认 0 叶子
        zero = er.assert_expedition_safety_policy()
        self.assertEqual(zero["max_leifs"], 0)
        self.assertEqual(zero["leif_guard"], "HARD_LOCKED_ZERO")
        self.assertFalse(zero["allow_skystone"])

        # >0 缺少双标或不一致强拦截
        with self.assertRaises(er.ExpeditionSafetyError) as ctx_miss:
            er.assert_expedition_safety_policy(max_leifs=3)
        self.assertEqual(ctx_miss.exception.code, "LEIF_SECOND_CHECK_REQUIRED")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_mis:
            er.assert_expedition_safety_policy(max_leifs=3, confirm_max_leifs=2)
        self.assertEqual(ctx_mis.exception.code, "LEIF_CONFIRM_MISMATCH")

        with self.assertRaises(er.ExpeditionSafetyError) as ctx_neg:
            er.assert_expedition_safety_policy(max_leifs=-1)
        self.assertEqual(ctx_neg.exception.code, "INVALID_LEIF_LIMIT")

        ok = er.assert_expedition_safety_policy(max_leifs=3, confirm_max_leifs=3)
        self.assertEqual(ok["max_leifs"], 3)
        self.assertEqual(ok["leif_guard"], "EXPLICIT_DUAL_CONFIRMED")

    def test_dry_run_strict_zero_clicks(self) -> None:
        sim = FakeExpeditionSimulator()
        runner = er.ExpeditionRunner(
            sim,
            dry_run=True,
            bosses="moroi,symaqus,gigantes",
            levels="1,2,3",
            prefer_high_level=True,
            max_runs=10,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(sim.taps, [])
        self.assertEqual(sim.swipes, [])
        self.assertEqual(res["team_map"]["moroi"], 5)
        self.assertEqual(res["team_map"]["symaqus"], 3)
        self.assertEqual(res["team_map"]["gigantes"], 4)
        self.assertFalse(res["safety"]["allow_skystone"])
        self.assertEqual(res["safety"]["max_leifs"], 0)

        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner._safe_tap((100, 100), "forbidden_in_dry_run")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")
        with self.assertRaises(er.ExpeditionSafetyError) as ctx2:
            runner._safe_swipe((100, 500), (100, 200), "forbidden_swipe")
        self.assertEqual(ctx2.exception.code, "DRY_RUN_VIOLATION")
        with self.assertRaises(er.ExpeditionSafetyError) as ctx3:
            runner._safe_back("forbidden_back")
        self.assertEqual(ctx3.exception.code, "DRY_RUN_VIOLATION")


class TestExpeditionMapAndRecruitFlow(unittest.TestCase):
    def test_dynamic_3_boss_map_parsing_shuffled_slots_and_skip_maxed(self) -> None:
        sim = FakeExpeditionSimulator(
            map_slots={
                "slot_tl": {"name": "破灭的巨灵", "count": "2"},
                "slot_tr": {"name": "痛苦的追随者莫洛伊", "count": "2000/2000"},
                "slot_bm": {"name": "绝望的斯托玛库斯", "count": "1"},
            }
        )
        runner = er.ExpeditionRunner(sim, dry_run=False, skip_maxed=True, sleep_fn=lambda _: None)
        detected = runner.scan_expedition_map()
        self.assertEqual(set(detected.keys()), {"gigantes", "moroi", "symaqus"})
        self.assertEqual(detected["gigantes"]["slot"], "slot_tl")
        self.assertEqual(detected["gigantes"]["tap"], (450, 225))
        self.assertEqual(detected["gigantes"]["team_id"], 4)
        self.assertEqual(detected["moroi"]["slot"], "slot_tr")
        self.assertEqual(detected["moroi"]["team_id"], 5)
        self.assertTrue(detected["moroi"]["is_maxed"])
        self.assertEqual(detected["symaqus"]["slot"], "slot_bm")
        self.assertEqual(detected["symaqus"]["team_id"], 3)

        queue = runner._resolve_target_boss_queue(detected)
        self.assertEqual([b["boss_id"] for b in queue], ["gigantes", "symaqus"])

    def test_private_priority_public_fallback_refresh_skip_full_and_high_level(self) -> None:
        recruit_script = {
            "moroi": [
                # Refresh 0: 非公开全满/不可入场，公开为空 -> 触发刷新
                {
                    "private_p1": [
                        {"level": "阶段:3", "members": "(8/8)", "enter": "入场"},
                        {"level": "阶段:2", "members": "(4/8)", "enter": "不可入场"},
                    ],
                    "public_p1": [],
                },
                # Refresh 1: 非公开为空，公开含 8/8、阶段1、阶段3 -> prefer_high_level 应挑阶段 3
                {
                    "private_p1": [],
                    "public_p1": [
                        {"level": "阶段:3", "members": "(8/8)", "enter": "入场"},
                        {"level": "阶段:1", "members": "(2/8)", "enter": "入场"},
                        {"level": "阶段:3", "members": "(4/8)", "enter": "入场"},
                    ],
                },
            ]
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        logs: list[str] = []
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            levels="1,2,3",
            prefer_high_level=True,
            max_runs=1,
            max_refreshes=3,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            progress_cb=logs.append,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["boss_id"], "moroi")
        self.assertEqual(res["runs"][0]["team_id"], 5)
        self.assertEqual(res["runs"][0]["level"], 3)
        self.assertEqual(res["runs"][0]["source_tab"], "public")
        # 校验先点非公开，再点公开，再点刷新
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("recruit_tab_private", labels)
        self.assertIn("recruit_tab_public", labels)
        self.assertIn("recruit_refresh_1", labels)
        self.assertIn("prep_select_team_5", labels)
        self.assertTrue(any("[远征战报 #1/1]" in line for line in logs))

    def test_page2_scroll_scan_when_page1_all_full(self) -> None:
        recruit_script = {
            "symaqus": [
                {
                    "private_p1": [
                        {"level": "阶段:3", "members": "(8/8)", "enter": "入场"},
                        {"level": "阶段:3", "members": "(8/8)", "enter": "入场"},
                        {"level": "阶段:2", "members": "(8/8)", "enter": "入场"},
                        {"level": "阶段:1", "members": "(8/8)", "enter": "入场"},
                    ],
                    "private_p2": [
                        {"level": "阶段:2", "members": "(3/8)", "enter": "入场"},
                    ],
                }
            ]
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="symaqus",
            max_runs=1,
            max_refreshes=1,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["boss_id"], "symaqus")
        self.assertEqual(res["runs"][0]["team_id"], 3)
        self.assertEqual(res["runs"][0]["source_tab"], "private")
        self.assertEqual(res["runs"][0]["level"], 2)
        self.assertGreaterEqual(len(sim.swipes), 1)

    def test_boss_rotation_and_periodic_claim_all(self) -> None:
        # moroi 首领无房（耗尽刷新），自动轮转到 symaqus（队 3）与 gigantes（队 4）
        recruit_script = {
            "moroi": [{"private_p1": [], "public_p1": []}],
            "symaqus": [
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []},
            ],
            "gigantes": [
                {"private_p1": [{"level": "阶段:2", "members": "(1/8)", "enter": "入场"}], "public_p1": []},
            ],
        }
        sim = FakeExpeditionSimulator(recruit_script=recruit_script)
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi,symaqus,gigantes",
            max_runs=4,
            max_refreshes=1,
            refresh_wait_s=0.0,
            claim_interval=2,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "MAX_RUNS_REACHED")
        self.assertEqual(res["runs_completed"], 4)
        self.assertEqual(res["claim_all_count"], 2)
        claim_taps = [pt for pt, lbl in sim.taps if lbl == "map_claim_all_results"]
        self.assertEqual(claim_taps, [(865, 665), (865, 665)])
        self.assertTrue(all(r["team_id"] == 3 for r in res["runs"]))


class TestExpeditionStaminaAndSafetyGates(unittest.TestCase):
    def _single_room_script(self) -> dict[str, Any]:
        return {
            "moroi": [
                {"private_p1": [{"level": "阶段:3", "members": "(2/8)", "enter": "入场"}], "public_p1": []}
            ]
        }

    def test_zero_leifs_default_cancels_and_stops_out_of_stamina(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[{"on_attempt": 1, "kind": "normal_leif"}],
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=3,
            max_leifs=0,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["stop_reason"], "OUT_OF_STAMINA")
        self.assertTrue(res["out_of_stamina"])
        self.assertEqual(res["leifs_used"], 0)
        self.assertEqual(res["runs_completed"], 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_zero_leifs", labels)
        self.assertFalse(any("stamina_confirm_leif" in lbl for lbl in labels))

    def test_leif_refill_allowed_then_stops_at_max_leifs_limit(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[
                {"on_attempt": 1, "kind": "normal_leif"},
                {"on_attempt": 3, "kind": "normal_leif"},
            ],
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
        self.assertTrue(res["out_of_stamina"])
        self.assertEqual(res["leifs_used"], 1)
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["runs"][0]["leifs_used_this_run"], 1)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_select_leif", labels)
        self.assertIn("stamina_confirm_leif_1", labels)
        self.assertIn("stamina_cancel_leif_limit", labels)

    def test_skystone_only_popup_blocked_even_with_leif_budget(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[{"on_attempt": 1, "kind": "skystone_only"}],
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="moroi",
            max_runs=2,
            max_leifs=5,
            confirm_max_leifs=5,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner.run()
        self.assertEqual(ctx.exception.code, "SKYSTONE_POPUP_BLOCKED")
        self.assertEqual(runner.leifs_used, 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_skystone_blocked", labels)
        self.assertFalse(any("stamina_confirm" in lbl for lbl in labels))

    def test_forbidden_confirm_button_blocked(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[{"on_attempt": 1, "kind": "forbidden_confirm"}],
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
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner.run()
        self.assertEqual(ctx.exception.code, "SKYSTONE_CONFIRM_BLOCKED")
        self.assertEqual(runner.leifs_used, 0)
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("stamina_cancel_forbidden_confirm", labels)

    def test_missing_leif_card_fail_closed_and_leif_depleted_graceful_stop(self) -> None:
        sim_miss = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[{"on_attempt": 1, "kind": "no_leif_garbled"}],
        )
        runner_miss = er.ExpeditionRunner(
            sim_miss,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner_miss.run()
        self.assertEqual(ctx.exception.code, "STAMINA_LEIF_NOT_FOUND")
        self.assertEqual(runner_miss.leifs_used, 0)

        sim_dep = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            stamina_triggers=[{"on_attempt": 1, "kind": "leif_depleted"}],
        )
        runner_dep = er.ExpeditionRunner(
            sim_dep,
            dry_run=False,
            bosses="moroi",
            max_runs=1,
            max_leifs=2,
            confirm_max_leifs=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res_dep = runner_dep.run()
        self.assertTrue(res_dep["ok"])
        self.assertEqual(res_dep["stop_reason"], "LEIFS_DEPLETED")
        self.assertEqual(res_dep["leifs_used"], 0)


class TestExpeditionLagBattleSweepReportsAndCLI(unittest.TestCase):
    def _single_room_script(self) -> dict[str, Any]:
        return {
            "gigantes": [
                {"private_p1": [{"level": "阶段:3", "members": "(3/8)", "enter": "入场"}], "public_p1": []}
            ]
        }

    def test_lag_retry_succeeds_and_auto_battle_enabled(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            lag_drops={"map_to_recruit": 1, "room_to_prep": 2, "select_team": 1},
            auto_initially_off=True,
            battle_polls_before_settle=2,
            battle_damage=1_480_000,
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            max_lag_retries=2,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res = runner.run()
        self.assertTrue(res["ok"])
        self.assertEqual(res["runs_completed"], 1)
        self.assertEqual(res["lag_retries"], 4)
        self.assertEqual(res["runs"][0]["team_id"], 4)
        self.assertEqual(res["runs"][0]["damage"], 1_480_000)
        self.assertEqual(res["runs"][0]["outcome"], "VICTORY")
        labels = [lbl for _, lbl in sim.taps]
        self.assertIn("battle_enable_auto", labels)
        self.assertIn("room_prep_battle_gigantes_retry2", labels)

    def test_lag_timeout_fail_closed_without_blind_clicks(self) -> None:
        sim = FakeExpeditionSimulator(
            recruit_script=self._single_room_script(),
            lag_drops={"map_to_recruit": 10},
        )
        runner = er.ExpeditionRunner(
            sim,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            max_lag_retries=2,
            refresh_wait_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(er.ExpeditionSafetyError) as ctx:
            runner.run()
        self.assertEqual(ctx.exception.code, "ENTER_RECRUIT_TIMEOUT")
        self.assertEqual(runner.lag_retries, 2)
        labels = [lbl for _, lbl in sim.taps]
        # 严格 3 次点击（首点 + 2 次重试），绝不盲点后续招募页或房间页
        self.assertEqual(labels, ["map_open_gigantes", "map_open_gigantes_retry1", "map_open_gigantes_retry2"])

    def test_allow_sweep_disabled_by_default_and_enabled_when_ready(self) -> None:
        # 默认关闭扫荡：即使扫荡亮起也走准备战斗
        sim_off = FakeExpeditionSimulator(recruit_script=self._single_room_script(), room_sweep_ready=True)
        r_off = er.ExpeditionRunner(
            sim_off,
            dry_run=False,
            bosses="gigantes",
            max_runs=1,
            allow_sweep=False,
            refresh_wait_s=0.0,
            battle_poll_interval_s=0.0,
            transition_poll_s=0.0,
            tap_wait_s=0.0,
            sleep_fn=lambda _: None,
        )
        res_off = r_off.run()
        self.assertFalse(res_off["runs"][0]["sweep_used"])
        self.assertFalse(any("room_sweep" in lbl for _, lbl in sim_off.taps))

        # 显式开启 --allow-sweep 且扫荡亮起+有赛季最高伤害 -> 走扫荡 (965, 668)
        sim_on = FakeExpeditionSimulator(recruit_script=self._single_room_script(), room_sweep_ready=True)
        r_on = er.ExpeditionRunner(
            sim_on,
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
        res_on = r_on.run()
        self.assertTrue(res_on["ok"])
        self.assertTrue(res_on["runs"][0]["sweep_used"])
        self.assertEqual(res_on["runs"][0]["outcome"], "SWEEP_DONE")
        sweep_taps = [pt for pt, lbl in sim_on.taps if lbl == "room_sweep_gigantes"]
        self.assertEqual(sweep_taps, [(965, 668)])

    def test_reports_checkpoint_resume_and_cli_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "exp_out")
            audit_json = os.path.join(out_dir, "audit.json")
            ckpt_path = os.path.join(out_dir, "expedition_checkpoint.json")

            # 通过标准 register_subparser + run_cli 注入桩执行
            root_parser = argparse.ArgumentParser()
            sub = root_parser.add_subparsers(dest="cmd", required=True)
            er.register_subparser(sub)
            args = root_parser.parse_args([
                "expedition",
                "--bosses",
                "gigantes",
                "--max-runs",
                "1",
                "--max-leifs",
                "1",
                "--confirm-max-leifs",
                "1",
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
                recruit_script=self._single_room_script(),
                stamina_triggers=[{"on_attempt": 1, "kind": "normal_leif"}],
            )
            buf = io.StringIO()
            old_stdout = sys.stdout
            try:
                sys.stdout = buf
                rc = er.run_cli(args, driver=sim)
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc, 0, f"run_cli failed: {buf.getvalue()}")
            self.assertTrue(os.path.isfile(audit_json))
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "audit.md")))
            self.assertTrue(os.path.isfile(ckpt_path))

            with open(audit_json, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual(saved["runs_completed"], 1)
            self.assertEqual(saved["leifs_used"], 1)

            with open(os.path.join(out_dir, "audit.md"), "r", encoding="utf-8") as fh:
                md_text = fh.read()
            self.assertIn("远征队自动化审计报告", md_text)
            self.assertIn("破灭的巨灵", md_text)

            # 断点续跑校验：checkpoint 已有 leifs_used=1 且上限 max_leifs=1 -> 再遇体力不足立即熔断，不可绕过上限
            sim_resume = FakeExpeditionSimulator(
                recruit_script=self._single_room_script(),
                stamina_triggers=[{"on_attempt": 1, "kind": "normal_leif"}],
            )
            r_resume = er.ExpeditionRunner(
                sim_resume,
                dry_run=False,
                bosses="gigantes",
                max_runs=2,
                max_leifs=1,
                confirm_max_leifs=1,
                refresh_wait_s=0.0,
                battle_poll_interval_s=0.0,
                transition_poll_s=0.0,
                tap_wait_s=0.0,
                checkpoint_path=ckpt_path,
                sleep_fn=lambda _: None,
            )
            res_resume = r_resume.run()
            self.assertEqual(res_resume["stop_reason"], "LEIF_LIMIT_REACHED")
            self.assertEqual(res_resume["leifs_used"], 1)
            self.assertEqual(res_resume["runs_completed"], 1)

    def test_subprocess_cli_dry_run_and_error_json(self) -> None:
        script_path = os.path.join(SCRIPT_DIR, "expedition_runner.py")
        proc = subprocess.run(
            [
                sys.executable,
                script_path,
                "--bosses",
                "moroi,symaqus,gigantes",
                "--levels",
                "1,2,3",
                "--prefer-high-level",
                "--dry-run",
                "--json-out",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "dry_run")
        self.assertEqual(payload["actions_executed"], 0)
        self.assertEqual(payload["team_map"]["moroi"], 5)

        # 缺少 --confirm-max-leifs 返回规范错误 JSON 与退出码 1
        proc_err = subprocess.run(
            [sys.executable, script_path, "--max-leifs", "2", "--dry-run", "--json-out"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
        self.assertEqual(proc_err.returncode, 1)
        err_payload = json.loads(proc_err.stdout)
        self.assertFalse(err_payload["ok"])
        self.assertEqual(err_payload["code"], "LEIF_SECOND_CHECK_REQUIRED")

    def test_code_quality_and_hygiene(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        private_ip_re = re.compile(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|43\.\d+\.\d+\.\d+)\b")
        secret_re = re.compile(r"-----BEGIN .*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_|AKIA)[A-Za-z0-9_-]{16,}")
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


if __name__ == "__main__":
    unittest.main()
