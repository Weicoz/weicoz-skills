#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/advent_runner.py v1.9.0 完整离线单元测试。"""
from __future__ import annotations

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

import advent_runner as ar
import e7_cli


def _make_blank_frame(w: int = 1280, h: int = 720, yellow_plus_xy: tuple[int, int] | None = None) -> Any:
    """生成 1280x720 离线测试帧（优先使用 numpy；无 numpy 时使用轻量 2D 列表）。"""
    if ar.np is not None:
        img = ar.np.zeros((h, w, 3), dtype=ar.np.uint8)
        if yellow_plus_xy is not None:
            px, py = yellow_plus_xy
            y1, y2 = max(0, py - 8), min(h, py + 8)
            x1, x2 = max(0, px - 8), min(w, px + 8)
            img[y1:y2, x1:x2] = (30, 220, 250)  # BGR: R=250, G=220, B=30
        return img
    # 纯标准库兜底：用小尺寸坐标或完整帧（单测按需传小 ROI）
    frame = [[(0, 0, 0) for _ in range(w)] for _ in range(h)]
    if yellow_plus_xy is not None:
        px, py = yellow_plus_xy
        for y in range(max(0, py - 8), min(h, py + 8)):
            for x in range(max(0, px - 8), min(w, px + 8)):
                frame[y][x] = (30, 220, 250)
    return frame


def _box(text: str, cx: int, cy: int, score: float = 0.99) -> dict[str, Any]:
    return {
        "text": text,
        "score": score,
        "cx": cx,
        "cy": cy,
        "box": [cx - 20, cy - 10, cx + 20, cy + 10],
    }


class FakeAdventDriver:
    """离线可编程降临驱动桩，精确记录 tap / swipe / keyevent_back 与按序帧返回。"""

    def __init__(
        self,
        *,
        frames: list[Any] | None = None,
        boxes_seq: list[list[dict[str, Any]]] | None = None,
        line_map: dict[tuple[int, int, int, int], list[str]] | None = None,
    ) -> None:
        self.frames = list(frames or [_make_blank_frame()])
        self.boxes_seq = list(boxes_seq or [[]])
        self.line_map: dict[tuple[int, int, int, int], list[str]] = {
            k: list(v) for k, v in (line_map or {}).items()
        }
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.backs: list[str] = []
        self._frame_idx = 0
        self._box_idx = 0

    def snap(self) -> Any:
        if not self.frames:
            return _make_blank_frame()
        idx = min(self._frame_idx, len(self.frames) - 1)
        self._frame_idx += 1
        return self.frames[idx]

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        _ = wait_s
        self.taps.append(((int(xy[0]), int(xy[1])), label))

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

    def keyevent_back(self, wait_s: float = 1.0, label: str = "") -> None:
        _ = wait_s
        self.backs.append(label)

    def ocr_line(self, box: tuple[int, int, int, int], img: Any = None) -> str:
        _ = img
        seq = self.line_map.get(box)
        if not seq:
            return ""
        if len(seq) == 1:
            return seq[0]
        return seq.pop(0)

    def ocr_boxes(
        self,
        img: Any = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> list[dict[str, Any]]:
        _ = (img, crop)
        if not self.boxes_seq:
            return []
        idx = min(self._box_idx, len(self.boxes_seq) - 1)
        self._box_idx += 1
        return list(self.boxes_seq[idx])

    def verify_env(self) -> dict[str, Any]:
        return {"resolution": "1280x720", "capture_backend": "fake", "ok": True}

    def close(self) -> None:
        return None


class TestAdventInvariantsAndPlan(unittest.TestCase):
    def test_coordinate_invariants_and_calibrated_constants(self) -> None:
        inv = ar.verify_coordinate_invariants()
        self.assertTrue(inv["ok"], f"坐标不变量校验失败: {inv['errors']}")
        self.assertEqual(len(ar.ADVENT_SLOTS), 12)
        self.assertEqual(ar.ADVENT_PREP_COORDS["pet_config"], (88, 639))
        self.assertEqual(ar.ADVENT_PREP_COORDS["pet_accompany"], (482, 616))
        self.assertEqual(ar.ADVENT_BATTLE_COORDS["pause_btn"], (1240, 40))
        self.assertEqual(ar.ADVENT_BATTLE_COORDS["battle_help_icon"], (1004, 40))
        self.assertEqual(ar.ADVENT_SETTLE_COORDS["leave_btn"], (126, 660))
        self.assertEqual(ar.ADVENT_SETTLE_COORDS["next_diff_btn"], (1180, 593))
        self.assertFalse(ar.ALLOW_AUTO_STAMINA_REFILL)

    def test_dry_run_plan_and_zero_clicks_guard(self) -> None:
        plan_cfg = {
            "scenario": "generic_fire_advent",
            "diff": "hell",
            "teams": {
                "1": {
                    "front": {"name": "英雄A", "attribute": "ice", "role": "knight"},
                    "back": {"name": "英雄B", "attribute": "ice", "role": "manauser"},
                    "top": {"name": "英雄C", "attribute": "ice", "role": "ranger"},
                },
                "2": [
                    {"pos": "front", "name": "英雄D", "attribute": "ice", "role": "warrior"},
                    {"pos": "back", "name": "英雄E", "attribute": "ice", "role": "manauser"},
                    {"pos": "top", "name": "英雄F", "attribute": "dark", "role": "ranger"},
                ],
                "3": [
                    {"pos": "front", "name": "英雄G", "attribute": "ice", "role": "manauser"},
                    {"pos": "top", "name": "英雄H", "attribute": "ice", "role": "ranger"},
                    {"pos": "bot", "name": "英雄I", "attribute": "ice", "role": "warrior"},
                ],
            },
        }
        fake_drv = FakeAdventDriver()
        runner = ar.AdventRunner(fake_drv, dry_run=True)
        res = runner.execute_plan(
            plan_cfg,
            navigate=True,
            pet=True,
            team_setup=True,
            boss_guide=True,
            battle=True,
            retreat=True,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(fake_drv.taps, [])
        self.assertEqual(fake_drv.swipes, [])
        self.assertEqual(fake_drv.backs, [])
        self.assertEqual(res["plan"]["total_heroes"], 9)
        self.assertEqual(res["plan"]["team_counts"], {1: 3, 2: 3, 3: 3})
        self.assertEqual(res["stamina_guard"], "HARD_BLOCKED_NO_LEIF_OR_SKYSTONE")
        # 在 dry_run 下直接调实机点击原语必须抛 DRY_RUN_VIOLATION
        with self.assertRaises(ar.AdventSafetyError) as ctx:
            runner._safe_tap((100, 100), label="illegal")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")

    def test_validate_plan_enforces_4_choose_3_and_cross_team_release_order(self) -> None:
        # 每队超过 3 人拒绝
        too_many = {
            "diff": "hard",
            "teams": {
                "1": {
                    "front": "H1",
                    "top": "H2",
                    "bot": "H3",
                    "back": "H4",
                }
            },
        }
        with self.assertRaises(ValueError):
            ar.validate_advent_plan(too_many)

        # 跨队重复同一英雄拒绝
        dup_hero = {
            "diff": "hard",
            "teams": {
                "1": {"front": "HeroX"},
                "2": {"front": "HeroX"},
            },
        }
        with self.assertRaises(ValueError):
            ar.validate_advent_plan(dup_hero)

        # current_teams 检测到跨队迁移：自动排程先覆盖原位再迁入目标队
        move_plan = {
            "diff": "hell",
            "current_teams": {"1": {"front": "HeroMove"}},
            "teams": {
                "2": {"front": "HeroMove"},
                "1": {"front": "HeroReplacement"},
            },
        }
        validated = ar.validate_advent_plan(move_plan)
        self.assertEqual(len(validated["cross_team_release_hints"]), 1)
        self.assertIn("覆盖替换", validated["cross_team_release_hints"][0]["hint"])
        self.assertEqual(validated["slots"][0]["name"], "HeroReplacement")
        self.assertEqual(validated["slots"][1]["name"], "HeroMove")


class TestAdventGuardsAndStateMachine(unittest.TestCase):
    def test_yellow_plus_anti_reselect_skips_card_tap(self) -> None:
        # 构造黄色 + 已位于 y=320 的帧，目标英雄在 y=328（差 8px <= 45px）
        frame_with_plus = _make_blank_frame(yellow_plus_xy=(958, 320))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t2 = ar.ADVENT_TEAM_CP_BOXES[2]
        drv = FakeAdventDriver(
            frames=[frame_with_plus, frame_with_plus, frame_with_plus],
            boxes_seq=[[]],
            line_map={
                detail_roi: [""],
                cp_t2: ["100,000", "215,000"],
            },
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.place_hero_from_row(328, "英雄T", 2, "front")
        self.assertTrue(res["ok"])
        self.assertTrue(res["reselect_skipped"])
        self.assertEqual(res["delta"], 115000)
        labels = [lb for _, lb in drv.taps]
        # 绝不能出现 select_英雄T（防二次点卡跳转英雄详情页）
        self.assertNotIn("select_英雄T", labels)
        self.assertEqual(labels, ["plus_英雄T", "place_英雄T_t2_front"])
        self.assertEqual(drv.taps[0][0], (953, 320))  # plus_x - 5
        self.assertEqual(drv.taps[1][0], ar.ADVENT_SLOTS[(2, "front")])

    def test_yellow_plus_detection_pure_python_2d_list(self) -> None:
        # 强制验证纯 Python 2D 列表分支（无需 numpy 也可检测）
        small = [[(0, 0, 0) for _ in range(40)] for _ in range(40)]
        for y in range(10, 20):
            for x in range(12, 22):
                small[y][x] = (20, 210, 240)
        pt = ar.find_yellow_plus(small, roi=(0, 0, 40, 40), min_pixels=40)
        self.assertIsNotNone(pt)
        self.assertTrue(14 <= pt[0] <= 19 and 12 <= pt[1] <= 17)
        empty = [[(10, 10, 10) for _ in range(20)] for _ in range(20)]
        self.assertIsNone(ar.find_yellow_plus(empty, roi=(0, 0, 20, 20), min_pixels=40))

    def test_detail_page_auto_heal_with_keyevent_4(self) -> None:
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        drv = FakeAdventDriver(
            line_map={detail_roi: ["传送英雄", ""]},
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.ensure_in_team_manage(max_retries=3)
        self.assertTrue(res["ok"])
        self.assertEqual(res["healed_count"], 1)
        self.assertEqual(drv.backs, ["heal_hero_detail_1"])

        # 连续 3 次卡在详情页应返回 DETAIL_PAGE_STUCK
        drv_stuck = FakeAdventDriver(
            line_map={detail_roi: ["传送英雄", "传送英雄", "传送英雄"]},
        )
        runner_stuck = ar.AdventRunner(drv_stuck, dry_run=False, sleep_fn=lambda _: None)
        res_stuck = runner_stuck.ensure_in_team_manage(max_retries=3)
        self.assertFalse(res_stuck["ok"])
        self.assertEqual(res_stuck["status"], "DETAIL_PAGE_STUCK")
        self.assertEqual(len(drv_stuck.backs), 3)

    def test_cross_team_occupied_zero_delta_emits_release_hint(self) -> None:
        frame_plus = _make_blank_frame(yellow_plus_xy=(956, 280))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t2 = ar.ADVENT_TEAM_CP_BOXES[2]
        drv = FakeAdventDriver(
            frames=[frame_plus, frame_plus, frame_plus],
            boxes_seq=[[_box("该英雄已在其他队伍配置", 640, 360)]],
            line_map={
                detail_roi: [""],
                cp_t2: ["220,000", "220,000"],
            },
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.place_hero_from_row(282, "跨队英雄", 2, "front")
        self.assertFalse(res["ok"])
        self.assertTrue(res["cross_team_occupied"])
        self.assertEqual(res["delta"], 0)
        self.assertIn("原队伍", res["hint"])

    def test_dual_filter_zero_scroll_and_pet_and_retreat_primitives(self) -> None:
        frame_blank = _make_blank_frame()
        frame_plus = _make_blank_frame(yellow_plus_xy=(955, 260))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t1 = ar.ADVENT_TEAM_CP_BOXES[1]
        drv = FakeAdventDriver(
            frames=[frame_blank, frame_blank, frame_blank, frame_plus, frame_plus, frame_plus],
            boxes_seq=[
                [],  # apply_hero_filter: panel closed
                [_box("英雄甲", 1120, 260)],  # right list page 0 hit (0 scroll!)
                [],  # after place scan
            ],
            line_map={
                detail_roi: ["", "", ""],
                cp_t1: ["0", "112,396"],
            },
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.place_hero_spec({
            "team": 1,
            "pos": "front",
            "name": "英雄甲",
            "attribute": "ice",
            "role": "knight",
        })
        self.assertTrue(res["ok"])
        self.assertEqual(res["pages_scrolled"], 0)
        self.assertEqual(drv.swipes, [])

        # 宠物同行 + 托管战斗
        drv_pet = FakeAdventDriver(boxes_seq=[[_box("同行", 482, 616)]])
        r_pet = ar.AdventRunner(drv_pet, dry_run=False, sleep_fn=lambda _: None)
        p_res = r_pet.configure_pet(open_delegated=True)
        self.assertTrue(p_res["ok"])
        self.assertEqual([xy for xy, _ in drv_pet.taps], [(88, 639), (482, 616), (224, 679)])

        # 战斗中 ? 攻掠首领读取
        drv_g = FakeAdventDriver(boxes_seq=[[_box("第1阶段机制", 640, 300)], [_box("点击关闭", 640, 694)]])
        r_g = ar.AdventRunner(drv_g, dry_run=False, sleep_fn=lambda _: None)
        g_res = r_g.read_boss_guide(in_battle=True, scroll_pages=0)
        self.assertTrue(g_res["ok"])
        self.assertEqual(drv_g.taps[0][0], (1004, 40))

        # 安全撤退（暂停 1240,40 -> 放弃战斗 -> 结束）
        drv_ret = FakeAdventDriver(
            boxes_seq=[
                [_box("战斗进行中", 640, 360)],
                [_box("放弃战斗", 639, 274)],
                [_box("结束", 748, 460)],
            ]
        )
        r_ret = ar.AdventRunner(drv_ret, dry_run=False, sleep_fn=lambda _: None)
        ret_res = r_ret.safe_retreat()
        self.assertTrue(ret_res["ok"])
        self.assertEqual(ret_res["status"], "RETREATED")
        self.assertEqual([xy for xy, _ in drv_ret.taps], [(1240, 40), (639, 274), (748, 460)])

    def test_battle_state_machine_clear_failed_skip_and_phases(self) -> None:
        roster = {1: ["一队主C"], 2: ["二队主C"], 3: ["三队主C"]}

        # 纯状态机判定覆盖
        v_skip = ar.classify_battle_screen("跳过", [_box("跳过", 1180, 60)], phase_roster=roster)
        self.assertEqual(v_skip["state"], "SKIP")

        v_p2 = ar.classify_battle_screen(
            "二队主C | 12000/30000",
            [_box("二队主C", 300, 500), _box("12000/30000", 640, 80)],
            phase_roster=roster,
        )
        self.assertEqual(v_p2["state"], "IN_BATTLE")
        self.assertEqual(v_p2["phase"], "P2")
        self.assertEqual(v_p2["hp_tokens"], ["12000/30000"])

        v_win = ar.classify_battle_screen(
            "CLEAR | 下一个难度 | 离开",
            [_box("CLEAR", 645, 446), _box("下一个难度", 1180, 593), _box("离开", 126, 660)],
            phase_roster=roster,
        )
        self.assertEqual(v_win["state"], "VICTORY")
        self.assertEqual(v_win["next_diff_xy"], (1180, 593))
        self.assertEqual(v_win["leave_xy"], (126, 660))

        v_fail = ar.classify_battle_screen(
            "FAILED | 可配戴装备 | 离开",
            [_box("FAILED", 640, 200), _box("离开", 126, 660)],
            phase_roster=roster,
        )
        self.assertEqual(v_fail["state"], "DEFEAT")
        self.assertEqual(v_fail["leave_xy"], (126, 660))

        # 端到端胜利监控 -> 结算点击「下一个难度 (1180,593)」
        now = [0.0]

        def _fake_sleep(dt: float) -> None:
            now[0] += dt

        drv_win = FakeAdventDriver(
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("跳过", 1180, 60)],
                [_box("一队主C", 250, 520), _box("50000/50000", 640, 70)],
                [_box("二队主C", 250, 520)],
                [_box("CLEAR", 645, 446), _box("下一个难度", 1180, 593)],
                [_box("下一个难度", 1180, 593)],
            ]
        )
        runner_win = ar.AdventRunner(
            drv_win,
            dry_run=False,
            sleep_fn=_fake_sleep,
            clock_fn=lambda: now[0],
        )
        res_win = runner_win.monitor_battle(
            "hard",
            max_seconds=300,
            poll_interval_s=5.0,
            phase_roster=roster,
            auto_settle="next_diff",
        )
        self.assertTrue(res_win["ok"])
        self.assertEqual(res_win["outcome"], "VICTORY")
        self.assertEqual([e["phase"] for e in res_win["phase_events"]], ["P1", "P2"])
        self.assertEqual(res_win["settle"]["status"], "ENTERED_NEXT_DIFF")
        self.assertIn((1180, 593), [xy for xy, _ in drv_win.taps])

        # 端到端失败监控 -> 即使传 next_diff，失败也强制点「离开 (126,660)」回难度选择
        now2 = [0.0]
        drv_fail = FakeAdventDriver(
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("一队主C", 250, 520)],
                [_box("FAILED", 640, 220), _box("离开", 126, 660)],
                [_box("离开", 126, 660)],
                [_box("请选择要进行的难度", 640, 120)],
            ]
        )
        runner_fail = ar.AdventRunner(
            drv_fail,
            dry_run=False,
            sleep_fn=lambda dt: now2.__setitem__(0, now2[0] + dt),
            clock_fn=lambda: now2[0],
        )
        res_fail = runner_fail.monitor_battle(
            "hell",
            max_seconds=300,
            poll_interval_s=5.0,
            phase_roster=roster,
            auto_settle="next_diff",
        )
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["outcome"], "DEFEAT")
        self.assertEqual(res_fail["settle"]["status"], "AT_DIFF_SELECT")
        self.assertIn((126, 660), [xy for xy, _ in drv_fail.taps])

    def test_zero_auto_stamina_refill_hard_guard(self) -> None:
        # 1) 策略配置层硬拦截叶子/天空石买体力开关
        for bad_cfg in (
            {"diff": "hard", "allow_stamina_refill": True},
            {"diff": "hard", "use_leif": True},
            {"diff": "hard", "use_skystone": True},
            {"diff": "hard", "battle": {"buy_energy": True}},
        ):
            with self.assertRaises(ar.AdventSafetyError) as ctx:
                ar.validate_advent_plan(bad_cfg)
            self.assertEqual(ctx.exception.code, "STAMINA_REFILL_FORBIDDEN")

        # 2) 弹窗检测：命中行动力不足/生命之叶/天空石时，严禁返回购买按钮，只返回取消
        boxes = [
            _box("行动力不足", 640, 220),
            _box("使用生命之叶购买", 760, 480),
            _box("使用天空石购买", 900, 480),
            _box("取消", 520, 480),
        ]
        det = ar.detect_stamina_refill_popup("行动力不足 | 使用生命之叶购买 | 取消", boxes)
        self.assertTrue(det["detected"])
        self.assertEqual(det["safe_close_xy"], (520, 480))

        # 若无取消按钮，safe_close_xy 必须为 None（由上层执行 keyevent 4，绝不误点购买）
        boxes_no_cancel = [
            _box("行动力不足", 640, 220),
            _box("消耗天空石恢复", 760, 480),
        ]
        det2 = ar.detect_stamina_refill_popup("行动力不足 | 消耗天空石恢复", boxes_no_cancel)
        self.assertTrue(det2["detected"])
        self.assertIsNone(det2["safe_close_xy"])

        # 3) 战斗启动前出现行动力不足弹窗：安全关闭并中止，绝不点购买或战斗开始
        drv = FakeAdventDriver(boxes_seq=[boxes])
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.monitor_battle("hard", max_seconds=60, poll_interval_s=1.0)
        self.assertFalse(res["ok"])
        self.assertEqual(res["outcome"], "STAMINA_EXHAUSTED_ABORT")
        self.assertEqual(drv.taps, [((520, 480), "stamina_guard_close_pre_start_hard")])


class TestAdventBossGuideAndTrialMatrix(unittest.TestCase):
    def test_dump_boss_guide_three_phases_ocr_and_report_files(self) -> None:
        drv = FakeAdventDriver(
            boxes_seq=[
                [_box("1阶段", 295, 165), _box("2阶段", 455, 165), _box("3阶段", 615, 165)],
                [
                    _box("第1阶段：熔岩领主", 640, 220),
                    _box("受到非自己回合攻击时发动反击并增伤", 640, 300),
                    _box("首领周期性获得强化效果与护盾，需要及时驱散", 640, 360),
                ],
                [
                    _box("受到非自己回合攻击时发动反击并增伤", 640, 300),  # 重复行须去重
                    _box("暴击命中时叠加易伤层数", 640, 420),
                ],
                [_box("1阶段", 295, 165), _box("2阶段", 455, 165), _box("3阶段", 615, 165)],
                [
                    _box("第2阶段：炽焰核心", 640, 220),
                    _box("附加多层烧伤并在大招时引爆全部烧伤", 640, 320),
                ],
                [
                    _box("第2阶段：炽焰核心", 640, 220),
                    _box("需要寒气精灵师快速解除弱化效果", 640, 400),
                ],
                [_box("1阶段", 295, 165), _box("2阶段", 455, 165), _box("3阶段", 615, 165)],
                [
                    _box("第3阶段：终焉化身", 640, 220),
                    _box("生命值低于50%进入狂暴并拉升速攻值", 640, 320),
                ],
                [
                    _box("暴击叠加易伤达到上限后全队伤害增加", 640, 400),
                ],
                [_box("点击关闭", 640, 694)],
            ]
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        with tempfile.TemporaryDirectory() as tmp:
            out_md = os.path.join(tmp, "boss_guide.md")
            res = runner.dump_boss_guide(
                in_battle=True,
                scroll_pages=1,
                diff="hell",
                scenario="flame_advent",
                out_report=out_md,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(drv.taps[0][0], (1004, 40))
            self.assertEqual(drv.taps[-1][0], (640, 694))
            self.assertEqual([p["phase"] for p in res["phases"]], ["P1", "P2", "P3"])

            p1, p2, p3 = res["phases"]
            p1_cats = {m["category"] for m in p1["mechanics"]}
            self.assertIn("counter_offturn_punish", p1_cats)
            self.assertIn("buff_dispel", p1_cats)
            self.assertIn("crit_vulnerability", p1_cats)
            # 重复文本只保留 1 条
            self.assertEqual(p1["lines"].count("受到非自己回合攻击时发动反击并增伤"), 1)

            p2_cats = {m["category"] for m in p2["mechanics"]}
            self.assertIn("burn_debuff_detonate", p2_cats)
            self.assertIn("element_class_rule", p2_cats)

            p3_cats = {m["category"] for m in p3["mechanics"]}
            self.assertIn("phase_enrage_summon", p3_cats)
            self.assertIn("cr_speed_control", p3_cats)

            self.assertTrue(os.path.isfile(res["report_files"]["md_path"]))
            self.assertTrue(os.path.isfile(res["report_files"]["json_path"]))
            self.assertIn("## 阶段机制总览", res["markdown"])

    def test_trial_matrix_guards_and_wipe_reason_classification(self) -> None:
        base_matrix = {
            "scenario": "hell_p2_trial",
            "diff": "hell",
            "target_phase": "P2",
            "candidates": [
                {"id": "c1", "team": {"front": "英雄1", "back": "英雄2", "top": "英雄3"}},
            ],
        }
        # 零拆装断言拦截
        for bad_extra in ({"allow_gear_swap": True}, {"zero_gear_swap": False}, {"regear": True}):
            with self.assertRaises(ar.AdventSafetyError) as ctx:
                ar.validate_trial_matrix({**base_matrix, **bad_extra})
            self.assertEqual(ctx.exception.code, "GEAR_SWAP_FORBIDDEN")

        # 零买体力硬守卫拦截
        with self.assertRaises(ar.AdventSafetyError) as ctx2:
            ar.validate_trial_matrix({**base_matrix, "use_leif": True})
        self.assertEqual(ctx2.exception.code, "STAMINA_REFILL_FORBIDDEN")

        # 5 类团灭原因全覆盖
        self.assertEqual(
            ar.classify_wipe_reason(
                "DEFEAT",
                reached_phase="P2",
                target_phase="P2",
                min_boss_hp_pct=62.0,
                elapsed_s=95,
                battle_logs=["首领获得免疫与护盾 未驱散"],
            ),
            "dispel_gap",
        )
        self.assertEqual(
            ar.classify_wipe_reason(
                "DEFEAT",
                reached_phase="P2",
                target_phase="P2",
                min_boss_hp_pct=48.0,
                elapsed_s=130,
                battle_logs=["进入狂暴阶段"],
            ),
            "dps_shortfall",
        )
        self.assertEqual(
            ar.classify_wipe_reason(
                "DEFEAT",
                reached_phase="P1",
                target_phase="P2",
                min_boss_hp_pct=80.0,
                elapsed_s=28,
                battle_logs=["烧伤引爆阵亡"],
            ),
            "survivability",
        )
        self.assertEqual(
            ar.classify_wipe_reason(
                "TIMEOUT",
                reached_phase="P2",
                target_phase="P2",
                min_boss_hp_pct=40.0,
                elapsed_s=240,
            ),
            "timeout",
        )
        self.assertEqual(
            ar.classify_wipe_reason(
                "DEFEAT",
                reached_phase="P2",
                target_phase="P2",
                min_boss_hp_pct=None,
                elapsed_s=90,
            ),
            "unknown",
        )
        self.assertEqual(
            ar.classify_wipe_reason(
                "VICTORY",
                reached_phase="P3",
                target_phase="P2",
                min_boss_hp_pct=0.0,
                elapsed_s=180,
            ),
            "none",
        )

    def test_trial_matrix_circuit_breaker_and_markdown_comparison(self) -> None:
        matrix_cfg = {
            "scenario": "hell_p2_ablation",
            "diff": "hell",
            "target_phase": "P2",
            "per_trial_timeout_s": 180,
            "max_consecutive_failures": 2,
            "candidates": [
                {
                    "id": "cand_a",
                    "name": "双驱散方案A",
                    "team": {"front": "测试A前", "back": "测试A后", "top": "测试A上"},
                },
                {
                    "id": "cand_b",
                    "name": "高爆方案B",
                    "team": {"front": "测试B前", "back": "测试B后", "top": "测试B上"},
                },
                {
                    "id": "cand_c",
                    "name": "备用方案C",
                    "team": {"front": "测试C前", "back": "测试C后", "top": "测试C上"},
                },
            ],
        }
        now = [0.0]

        def _tick(dt: float) -> None:
            now[0] += dt

        frame_plus = _make_blank_frame(yellow_plus_xy=(956, 260))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t2 = ar.ADVENT_TEAM_CP_BOXES[2]

        drv = FakeAdventDriver(
            frames=[frame_plus] * 35,
            boxes_seq=[
                # cand_a 开局已在备战页
                [_box("战斗开始", 918, 659)],
                # cand_a 编队 3 人（每人 1 次列表扫 + 1 次放置后扫）
                [_box("测试A前", 1120, 260)],
                [],
                [_box("测试A后", 1120, 260)],
                [],
                [_box("测试A上", 1120, 260)],
                [],
                # cand_a 开战 -> P2 剩 35% 血因护盾未驱散团灭 -> 离开回难度页
                [_box("战斗开始", 918, 659)],
                [_box("测试A前", 240, 500), _box("35000/100000", 640, 70), _box("护盾", 640, 120)],
                [_box("FAILED", 640, 220), _box("离开", 126, 660)],
                [_box("请选择要进行的难度", 640, 120)],
                # cand_b 开局位于难度选择页 -> 先重选地狱难度进入备战页再管理队伍 (P1-1)
                [_box("请选择要进行的难度", 640, 120)],
                [_box("战斗开始", 918, 659)],
                # cand_b 编队 3 人
                [_box("测试B前", 1120, 260)],
                [],
                [_box("测试B后", 1120, 260)],
                [],
                [_box("测试B上", 1120, 260)],
                [],
                # cand_b 开战 -> 早期暴毙团灭 -> 离开回难度页
                [_box("战斗开始", 918, 659)],
                [_box("测试B前", 240, 500), _box("78000/100000", 640, 70), _box("烧伤引爆", 640, 120)],
                [_box("FAILED", 640, 220), _box("离开", 126, 660)],
                [_box("请选择要进行的难度", 640, 120)],
            ],
            line_map={
                detail_roi: [""],
                cp_t2: [
                    "0", "100,000",
                    "100,000", "200,000",
                    "200,000", "300,000",
                    "300,000",
                    "0", "110,000",
                    "110,000", "210,000",
                    "210,000", "310,000",
                    "310,000",
                ],
            },
        )
        runner = ar.AdventRunner(
            drv,
            dry_run=False,
            sleep_fn=_tick,
            clock_fn=lambda: now[0],
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_report = os.path.join(tmp, "trial_report.md")
            res = runner.run_trial_matrix(matrix_cfg, poll_interval_s=15.0, out_report=out_report)

            self.assertTrue(res["circuit_breaker_triggered"])
            self.assertEqual(res["consecutive_failures"], 2)
            self.assertEqual(len(res["trials"]), 2)
            self.assertEqual(res["skipped_candidates"], ["cand_c"])
            self.assertTrue(res["zero_gear_swap_asserted"])
            self.assertTrue(res["zero_stamina_loss_guard"])

            # 排名第 1 应为推进更深/血量更低的 cand_a (35.0% vs 78.0%)
            self.assertEqual(res["ranked_trials"][0]["candidate_id"], "cand_a")
            self.assertEqual(res["ranked_trials"][0]["min_boss_hp_pct"], 35.0)
            self.assertEqual(res["ranked_trials"][0]["wipe_reason"], "dispel_gap")
            self.assertEqual(res["ranked_trials"][1]["candidate_id"], "cand_b")
            self.assertEqual(res["ranked_trials"][1]["wipe_reason"], "survivability")

            self.assertIn("双驱散方案A", res["markdown"])
            self.assertIn("`cand_c`", res["markdown"])
            self.assertTrue(os.path.isfile(res["report_files"]["md_path"]))
            self.assertTrue(os.path.isfile(res["report_files"]["json_path"]))
            # P1-1: 验证第 2 套候选先重选难度进备战页，再打开管理队伍
            tap_labels = [lbl for _, lbl in drv.taps]
            self.assertIn("select_advent_hell", tap_labels)
            manage_indices = [i for i, lbl in enumerate(tap_labels) if lbl == "open_team_manage"]
            self.assertEqual(len(manage_indices), 2)
            sel_idx = tap_labels.index("select_advent_hell")
            self.assertGreater(sel_idx, manage_indices[0])
            self.assertLess(sel_idx, manage_indices[1])

    def test_trial_matrix_timeout_triggers_zero_loss_retreat(self) -> None:
        matrix_cfg = {
            "diff": "hell",
            "target_phase": "P2",
            "per_trial_timeout_s": 20,
            "max_consecutive_failures": 2,
            "candidates": [
                {"id": "cand_timeout", "team": {"front": "超时前", "back": "超时后", "top": "超时上"}},
            ],
        }
        now = [0.0]

        def _tick(dt: float) -> None:
            now[0] += dt

        frame_plus = _make_blank_frame(yellow_plus_xy=(956, 260))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t2 = ar.ADVENT_TEAM_CP_BOXES[2]
        drv = FakeAdventDriver(
            frames=[frame_plus] * 22,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("超时前", 1120, 260)],
                [],
                [_box("超时后", 1120, 260)],
                [],
                [_box("超时上", 1120, 260)],
                [],
                [_box("战斗开始", 918, 659)],
                [_box("超时前", 240, 500), _box("50000/100000", 640, 70)],
                [_box("超时前", 240, 500), _box("45000/100000", 640, 70)],
                # 超时后触发 safe_retreat: 战斗中 -> 暂停 -> 放弃战斗 -> 结束
                [_box("战斗进行中", 640, 360)],
                [_box("放弃战斗", 639, 274)],
                [_box("结束", 748, 460)],
            ],
            line_map={
                detail_roi: [""],
                cp_t2: ["0", "100,000", "100,000", "200,000", "200,000", "300,000", "300,000"],
            },
        )
        runner = ar.AdventRunner(drv, dry_run=False, sleep_fn=_tick, clock_fn=lambda: now[0])
        res = runner.run_trial_matrix(matrix_cfg, poll_interval_s=15.0)
        trial = res["trials"][0]
        self.assertEqual(trial["outcome"], "TIMEOUT")
        self.assertEqual(trial["wipe_reason"], "timeout")
        self.assertTrue(trial["retreated_zero_loss"])
        taps = [xy for xy, _ in drv.taps]
        self.assertIn((1240, 40), taps)
        self.assertIn((639, 274), taps)
        self.assertIn((748, 460), taps)

    def test_p2_11_exact_failure_limit_breaker_and_boss_hp_pct_and_bad_cli(self) -> None:
        # (a) 候选数恰好等于 max_consecutive_failures (2 == 2) 且全败 -> breaker=True 且 ok=False
        matrix_cfg = {
            "diff": "hell",
            "target_phase": "P2",
            "per_trial_timeout_s": 120,
            "max_consecutive_failures": 2,
            "candidates": [
                {"id": "c1", "team": {"front": "甲前", "back": "甲后", "top": "甲上"}},
                {"id": "c2", "team": {"front": "乙前", "back": "乙后", "top": "乙上"}},
            ],
        }
        now = [0.0]

        def _tick(dt: float) -> None:
            now[0] += dt

        frame_plus = _make_blank_frame(yellow_plus_xy=(956, 260))
        detail_roi = ar.ADVENT_TEAM_FILTER_COORDS["detail_guard_roi"]
        cp_t2 = ar.ADVENT_TEAM_CP_BOXES[2]
        drv = FakeAdventDriver(
            frames=[frame_plus] * 35,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("甲前", 1120, 260)],
                [],
                [_box("甲后", 1120, 260)],
                [],
                [_box("甲上", 1120, 260)],
                [],
                [_box("战斗开始", 918, 659)],
                [_box("FAILED", 640, 220), _box("离开", 126, 660)],
                [_box("请选择要进行的难度", 640, 120)],
                [_box("请选择要进行的难度", 640, 120)],
                [_box("战斗开始", 918, 659)],
                [_box("乙前", 1120, 260)],
                [],
                [_box("乙后", 1120, 260)],
                [],
                [_box("乙上", 1120, 260)],
                [],
                [_box("战斗开始", 918, 659)],
                [_box("FAILED", 640, 220), _box("离开", 126, 660)],
                [_box("请选择要进行的难度", 640, 120)],
            ],
            line_map={
                detail_roi: [""],
                cp_t2: [
                    "0", "100,000",
                    "100,000", "200,000",
                    "200,000", "300,000",
                    "300,000",
                    "0", "100,000",
                    "100,000", "200,000",
                    "200,000", "300,000",
                    "300,000",
                ],
            },
        )
        res = ar.AdventRunner(drv, dry_run=False, sleep_fn=_tick, clock_fn=lambda: now[0]).run_trial_matrix(
            matrix_cfg, poll_interval_s=5.0
        )
        self.assertTrue(res["circuit_breaker_triggered"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["consecutive_failures"], 2)

        # (b) parse_boss_hp_pct 不误匹配拉条/Buff 百分比，但正确提取显式血量与 Boss 顶栏血量
        buff_boxes = [
            _box("速攻值增加 25%", 300, 320),
            _box("防御力提升 60%", 400, 360),
            _box("暴击率 100%", 500, 400),
            _box("效果命中 85%", 600, 80),
        ]
        self.assertIsNone(ar.parse_boss_hp_pct(buff_boxes, "速攻值增加 25% 防御力提升 60%"))
        self.assertEqual(ar.parse_boss_hp_pct([_box("首领血量 42.5%", 640, 70)]), 42.5)
        self.assertEqual(ar.parse_boss_hp_pct([_box("HP 38%", 640, 70)]), 38.0)
        self.assertEqual(ar.parse_boss_hp_pct([_box("35000/100000", 640, 70)]), 35.0)
        self.assertEqual(ar.parse_boss_hp_pct([_box("61.5%", 640, 75)]), 61.5)

        # (c) 坏参数/不存在 plan 文件返回规范错误 JSON，不抛未捕获异常
        script_path = os.path.join(SCRIPT_DIR, "advent_runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            bad_plan = os.path.join(tmp, "missing_plan.json")
            proc = subprocess.run(
                [sys.executable, script_path, "advent", "--plan", bad_plan, "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["code"], "INVALID_PLAN")

    def test_advent_standalone_cli_new_flags_dry_run(self) -> None:
        # 校验 advent_runner.register_subparser 新增 4 个参数且不破坏原参数
        parser = ar.build_parser()
        ns = parser.parse_args([
            "advent",
            "--diff",
            "hell",
            "--dump-guide",
            "--trial-matrix",
            "matrix.json",
            "--max-failures",
            "2",
            "--out-report",
            "report.md",
            "--dry-run",
        ])
        self.assertTrue(ns.dump_guide)
        self.assertEqual(ns.trial_matrix, "matrix.json")
        self.assertEqual(ns.max_failures, 2)
        self.assertEqual(ns.out_report, "report.md")

        script_path = os.path.join(SCRIPT_DIR, "advent_runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            matrix_path = os.path.join(tmp, "matrix.json")
            out_rep = os.path.join(tmp, "out_trial.md")
            with open(matrix_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "scenario": "cli_smoke",
                        "diff": "hell",
                        "target_phase": "P2",
                        "candidates": [
                            {"id": "c1", "team": {"front": "英雄甲", "back": "英雄乙", "top": "英雄丙"}},
                        ],
                    },
                    fh,
                    ensure_ascii=False,
                )

            proc = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "advent",
                    "--trial-matrix",
                    matrix_path,
                    "--max-failures",
                    "2",
                    "--out-report",
                    out_rep,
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
            self.assertEqual(payload["mode"], "dry_run")
            self.assertEqual(payload["actions_executed"], 0)
            self.assertEqual(payload["max_consecutive_failures"], 2)
            self.assertTrue(os.path.isfile(out_rep))

            guide_rep = os.path.join(tmp, "out_guide.md")
            proc_g = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "advent",
                    "--diff",
                    "hell",
                    "--dump-guide",
                    "--out-report",
                    guide_rep,
                    "--dry-run",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_g.returncode, 0, f"stderr={proc_g.stderr}\nstdout={proc_g.stdout}")
            payload_g = json.loads(proc_g.stdout)
            self.assertEqual(payload_g["mode"], "dry_run")
            self.assertEqual(payload_g["actions_executed"], 0)
            self.assertTrue(os.path.isfile(guide_rep))


class TestAdventCliAndHygiene(unittest.TestCase):
    def test_e7_cli_advent_dry_run_subprocess(self) -> None:
        cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
        plan_obj = {
            "scenario": "smoke_advent",
            "diff": "epic_hell",
            "teams": {
                "1": {"front": "英雄1", "back": "英雄2", "top": "英雄3"},
                "2": {"front": "英雄4", "back": "英雄5", "bot": "英雄6"},
                "3": {"front": "英雄7", "top": "英雄8", "bot": "英雄9"},
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = os.path.join(tmp, "plan.json")
            audit_path = os.path.join(tmp, "audit.json")
            with open(plan_path, "w", encoding="utf-8") as fh:
                json.dump(plan_obj, fh, ensure_ascii=False)

            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "advent",
                    "--plan",
                    plan_path,
                    "--diff",
                    "hell",
                    "--team-setup",
                    "--battle",
                    "--dry-run",
                    "--execute",  # --dry-run 优先，必须保持 0 点击
                    "--audit-log",
                    audit_path,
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
            self.assertEqual(payload["mode"], "dry_run")
            self.assertEqual(payload["actions_executed"], 0)
            self.assertEqual(payload["plan"]["diff"], "hell")
            self.assertEqual(payload["plan"]["total_heroes"], 9)
            self.assertTrue(os.path.isfile(audit_path))

        # 验证 argparse 支持全部约定开关
        ns = e7_cli.build_parser().parse_args([
            "advent",
            "--plan",
            "demo.json",
            "--diff",
            "hard",
            "--team-setup",
            "--battle",
            "--retreat",
            "--dry-run",
        ])
        self.assertEqual(ns.cmd, "advent")
        self.assertTrue(ns.team_setup and ns.battle and ns.retreat and ns.dry_run)

    def test_code_quality_and_hygiene_v190(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        private_ip_re = re.compile(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|43\.\d+\.\d+\.\d+)\b")
        for fname in ("advent_runner.py", "e7_cli.py", "test_advent_runner.py"):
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


if __name__ == "__main__":
    unittest.main()
