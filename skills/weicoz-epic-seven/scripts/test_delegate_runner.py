#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/delegate_runner.py v1.0.0 完整离线单元测试。"""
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

import delegate_runner as dr


def _make_frame(w: int = 1280, h: int = 720, *, checked: bool = False) -> Any:
    """生成 1280x720 离线测试帧（checked=True 时在 prefer_stamina_box_roi 渲染亮绿勾选像素）。"""
    roi = dr.DELEGATE_COORDS["prefer_stamina_box_roi"]
    if dr.np is not None:
        img = dr.np.zeros((h, w, 3), dtype=dr.np.uint8)
        if checked:
            x1, y1, x2, y2 = roi
            img[y1 + 6:y2 - 6, x1 + 6:x2 - 6] = (40, 220, 60)  # BGR: G=220, R=60, B=40
        return img
    frame = [[(0, 0, 0) for _ in range(w)] for _ in range(h)]
    if checked:
        x1, y1, x2, y2 = roi
        for y in range(y1 + 6, y2 - 6):
            for x in range(x1 + 6, x2 - 6):
                frame[y][x] = (40, 220, 60)
    return frame


def _box(text: str, cx: int, cy: int, score: float = 0.99) -> dict[str, Any]:
    return {
        "text": text,
        "score": score,
        "cx": cx,
        "cy": cy,
        "box": [cx - 20, cy - 10, cx + 20, cy + 10],
    }


class FakeDelegateDriver:
    """离线可编程托管驱动桩，精确记录全部点击/滑动/返回与帧序列。"""

    def __init__(
        self,
        *,
        frames: list[Any] | None = None,
        boxes_seq: list[list[dict[str, Any]]] | None = None,
        line_map: dict[tuple[int, int, int, int], list[str]] | None = None,
    ) -> None:
        self.frames = list(frames or [_make_frame(checked=True)])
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
            return _make_frame(checked=False)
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


class TestDelegatePolicyAndSlider(unittest.TestCase):
    def test_coordinate_invariants_and_overrides(self) -> None:
        inv = dr.verify_delegate_coordinate_invariants()
        self.assertTrue(inv["ok"], f"坐标不变量校验失败: {inv['errors']}")
        self.assertEqual(dr.DELEGATE_COORDS["open_delegate_btn"], (224, 679))
        self.assertEqual(dr.DELEGATE_COORDS["prefer_stamina_checkbox"], (571, 322))
        self.assertEqual(dr.DELEGATE_COORDS["start_btn"], (640, 628))
        self.assertEqual(dr.DELEGATE_COORDS["confirm_btn"], (748, 460))
        self.assertEqual(dr.DELEGATE_COORDS["pet_config_btn"], (88, 639))
        self.assertEqual(dr.DELEGATE_COORDS["pet_accompany_btn"], (482, 616))
        self.assertFalse(dr.ALLOW_SKYSTONE_HARD_LOCK)

        overridden = dr.resolve_delegate_coords({"open_delegate_btn": [230, 675]})
        self.assertEqual(overridden["open_delegate_btn"], (230, 675))

        with self.assertRaises(ValueError):
            dr.resolve_delegate_coords({"open_delegate_btn": [1999, 100]})

    def test_skystone_and_leif_hard_locks(self) -> None:
        # 天空石永久硬禁
        with self.assertRaises(dr.DelegateSafetyError) as ctx:
            dr.assert_delegate_safety_policy(allow_skystone=True)
        self.assertEqual(ctx.exception.code, "SKYSTONE_FORBIDDEN")

        with self.assertRaises(dr.DelegateSafetyError) as ctx2:
            dr.assert_delegate_safety_policy(raw_config={"use_skystone": True})
        self.assertEqual(ctx2.exception.code, "SKYSTONE_FORBIDDEN")

        # 默认 max_leifs=0 允许
        ok_zero = dr.assert_delegate_safety_policy()
        self.assertEqual(ok_zero["max_leifs"], 0)
        self.assertEqual(ok_zero["leif_guard"], "HARD_LOCKED_ZERO")

        # max_leifs > 0 缺少二次校验或不匹配均拦截
        with self.assertRaises(dr.DelegateSafetyError) as ctx3:
            dr.assert_delegate_safety_policy(max_leifs=2)
        self.assertEqual(ctx3.exception.code, "LEIF_SECOND_CHECK_REQUIRED")

        with self.assertRaises(dr.DelegateSafetyError) as ctx4:
            dr.assert_delegate_safety_policy(max_leifs=2, confirm_max_leifs=1)
        self.assertEqual(ctx4.exception.code, "LEIF_CONFIRM_MISMATCH")

        ok_explicit = dr.assert_delegate_safety_policy(max_leifs=2, confirm_max_leifs=2)
        self.assertEqual(ok_explicit["max_leifs"], 2)

    def test_slider_calculation_and_natural_energy_cap(self) -> None:
        # 400 体力 / 80 = 5/100
        sp = dr.compute_slider_plan(400, current_energy=480, max_leifs=0)
        self.assertEqual(sp["target_units"], 5)
        self.assertEqual(sp["slider_label"], "5/100")
        self.assertEqual(sp["target_energy"], 400)
        self.assertEqual(sp["expected_natural_energy"], 400)
        self.assertEqual(sp["expected_leifs"], 0)

        # max_leifs=0 时 target_energy > current_energy 严格熔断
        with self.assertRaises(dr.DelegateSafetyError) as ctx:
            dr.compute_slider_plan(400, current_energy=320, max_leifs=0)
        self.assertEqual(ctx.exception.code, "INSUFFICIENT_NATURAL_ENERGY")

        # 显式允许 2 叶子时可覆盖 320 + 160 = 480 >= 400（消耗 1 叶子）
        sp_leif = dr.compute_slider_plan(400, current_energy=320, max_leifs=2)
        self.assertEqual(sp_leif["expected_natural_energy"], 320)
        self.assertEqual(sp_leif["expected_leifs"], 1)

        # 预算低于单格 80 体力拦截
        with self.assertRaises(dr.DelegateSafetyError) as ctx2:
            dr.compute_slider_plan(40, current_energy=200, max_leifs=0)
        self.assertEqual(ctx2.exception.code, "BUDGET_BELOW_MIN_UNIT")

    def test_dry_run_zero_clicks_all_modes(self) -> None:
        fake_drv = FakeDelegateDriver()
        runner = dr.DelegateRunner(fake_drv, dry_run=True)
        for mode in dr.DELEGATE_VALID_MODES:
            res = runner.start_delegated_battle(content_type=mode, energy_budget=400, current_energy=500)
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "dry_run")
            self.assertEqual(res["content_type"], mode)
            self.assertEqual(res["actions_executed"], 0)
            self.assertEqual(res["slider"]["slider_label"], "5/100")
        self.assertEqual(fake_drv.taps, [])
        with self.assertRaises(dr.DelegateSafetyError) as ctx:
            runner._safe_tap((100, 100), label="illegal")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")


class TestDelegateExecutionAndGuards(unittest.TestCase):
    def test_happy_path_start_delegate_battle_zero_leifs(self) -> None:
        unchecked_frame = _make_frame(checked=False)
        checked_frame = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]

        drv = FakeDelegateDriver(
            frames=[
                unchecked_frame,  # prep scan
                unchecked_frame,  # open popup (checkbox not checked yet)
                checked_frame,    # after tapping prefer_stamina_checkbox -> checked!
                checked_frame,    # after slider tap
                checked_frame,    # pre-start OCR scan
                checked_frame,    # pre-confirm OCR scan
                checked_frame,    # post-confirm toast poll
            ],
            boxes_seq=[
                [_box("战斗开始", 918, 659), _box("托管战斗", 224, 679)],
                [_box("托管战斗", 640, 140), _box("优先使用持有的行动力", 640, 322), _box("1/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("优先使用持有的行动力", 640, 322), _box("1/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [
                    _box("托管战斗", 640, 140),
                    _box("5/100", 640, 380),
                    _box("预计消耗行动力:400", 640, 480),
                    _box("预计次数:10次", 640, 520),
                    _box("00:18:30", 640, 550),
                    _box("预计完成:10:30", 640, 580),
                ],
                [
                    _box("开始托管战斗", 640, 260),
                    _box("消耗行动力:400", 640, 340),
                    _box("预计次数:10次", 640, 380),
                    _box("确认", 748, 460),
                    _box("取消", 532, 460),
                ],
                [_box("托管战斗已开始", 640, 360)],
            ],
            line_map={energy_roi: ["480/154"]},
        )
        runner = dr.DelegateRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.start_delegated_battle(content_type="hunt", energy_budget=400, max_leifs=0)

        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "DELEGATED_STARTED")
        self.assertEqual(res["content_type"], "hunt")
        self.assertEqual(res["slider_units"], 5)
        self.assertEqual(res["estimated_runs"], 10)
        self.assertEqual(res["estimated_duration"], "00:18:30")
        self.assertEqual(res["estimated_finish_time"], "10:30")
        self.assertEqual(res["natural_energy_used"], 400)
        self.assertEqual(res["leifs_used"], 0)
        self.assertEqual(res["skystone_used"], 0)
        self.assertTrue(res["prefer_stamina_checked"])
        tapped_xys = [xy for xy, _ in drv.taps]
        self.assertIn((224, 679), tapped_xys)
        self.assertIn((571, 322), tapped_xys)
        self.assertIn((640, 628), tapped_xys)
        self.assertIn((748, 460), tapped_xys)

    def test_prefer_stamina_unchecked_aborts_immediately(self) -> None:
        unchecked = _make_frame(checked=False)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]
        drv = FakeDelegateDriver(
            frames=[unchecked] * 6,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("优先使用持有的行动力", 640, 322)],
                [_box("托管战斗", 640, 140), _box("优先使用持有的行动力", 640, 322)],
                [_box("托管战斗", 640, 140), _box("优先使用持有的行动力", 640, 322)],
                [_box("取消", 532, 460)],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner = dr.DelegateRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.start_delegated_battle(content_type="advent", energy_budget=400)

        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "PREFER_STAMINA_UNCHECKED_ABORT")
        self.assertFalse(res["prefer_stamina_checked"])
        # 绝不能点击开始或确认
        tapped_xys = [xy for xy, _ in drv.taps]
        self.assertNotIn((640, 628), tapped_xys)
        self.assertNotIn((748, 460), tapped_xys)
        self.assertIn((532, 460), tapped_xys)

    def test_pre_confirm_skystone_and_leif_popup_abort(self) -> None:
        checked = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]

        # 场景 1：二次确认弹窗出现「天空石」禁词 -> 立刻取消，绝不点确认 (748, 460)
        drv_sky = FakeDelegateDriver(
            frames=[checked] * 6,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380), _box("消耗行动力:400", 640, 480)],
                [_box("消耗天空石购买行动力", 640, 350), _box("确认", 748, 460), _box("取消", 532, 460)],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner_sky = dr.DelegateRunner(drv_sky, dry_run=False, sleep_fn=lambda _: None)
        res_sky = runner_sky.start_delegated_battle(content_type="rift", energy_budget=400, max_leifs=0)
        self.assertFalse(res_sky["ok"])
        self.assertEqual(res_sky["status"], "PRE_CONFIRM_OCR_ABORT")
        self.assertEqual(res_sky["reason_code"], "FORBIDDEN_POPUP_KEYWORD")
        self.assertNotIn((748, 460), [xy for xy, _ in drv_sky.taps])
        self.assertIn((532, 460), [xy for xy, _ in drv_sky.taps])

        # 场景 2：点击开始前弹窗出现「消耗生命之叶:3」且 max_leifs=0 -> 立刻取消，绝不点开始 (640, 628)
        drv_leif = FakeDelegateDriver(
            frames=[checked] * 5,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [
                    _box("托管战斗", 640, 140),
                    _box("消耗行动力:400", 640, 450),
                    _box("消耗生命之叶:3", 640, 500),
                    _box("取消", 532, 460),
                ],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner_leif = dr.DelegateRunner(drv_leif, dry_run=False, sleep_fn=lambda _: None)
        res_leif = runner_leif.start_delegated_battle(content_type="altar", energy_budget=400, max_leifs=0)
        self.assertFalse(res_leif["ok"])
        self.assertEqual(res_leif["status"], "PRE_START_OCR_ABORT")
        self.assertEqual(res_leif["reason_code"], "LEIF_FORBIDDEN")
        self.assertNotIn((640, 628), [xy for xy, _ in drv_leif.taps])

    def test_missing_pet_abort_and_auto_pet_recovery(self) -> None:
        checked = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]

        # auto_pet=False：弹窗提示需先配置宠物 -> 取消中止
        drv_no_pet = FakeDelegateDriver(
            frames=[checked] * 4,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("需先配置宠物才可开始托管战斗", 640, 340), _box("关闭", 640, 460)],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner_no_pet = dr.DelegateRunner(drv_no_pet, dry_run=False, sleep_fn=lambda _: None)
        res_no_pet = runner_no_pet.start_delegated_battle(content_type="advent", energy_budget=400, auto_pet=False)
        self.assertFalse(res_no_pet["ok"])
        self.assertEqual(res_no_pet["status"], "PET_REQUIRED_ABORT")
        self.assertNotIn((88, 639), [xy for xy, _ in drv_no_pet.taps])

        # auto_pet=True：自动按 (88,639)->(482,616) 配置同行并成功启动托管
        drv_auto = FakeDelegateDriver(
            frames=[checked] * 9,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("需先配置宠物才可开始托管战斗", 640, 340), _box("关闭", 640, 460)],
                [_box("同行", 482, 616)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380), _box("消耗行动力:400", 640, 480)],
                [_box("开始托管", 640, 260), _box("消耗行动力:400", 640, 350), _box("确认", 748, 460)],
                [_box("托管战斗已开始", 640, 360)],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner_auto = dr.DelegateRunner(drv_auto, dry_run=False, sleep_fn=lambda _: None)
        res_auto = runner_auto.start_delegated_battle(content_type="sidestory", energy_budget=400, auto_pet=True)
        self.assertTrue(res_auto["ok"])
        self.assertTrue(res_auto["pet_attached"])
        taps = [xy for xy, _ in drv_auto.taps]
        self.assertIn((88, 639), taps)
        self.assertIn((482, 616), taps)

    def test_first_clear_record_missing_aborts_cleanly(self) -> None:
        checked = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]
        drv = FakeDelegateDriver(
            frames=[checked] * 4,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("为预估战斗时长，需要留下1次通关记录", 640, 340), _box("确认", 640, 460), _box("关闭", 640, 500)],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        runner = dr.DelegateRunner(drv, dry_run=False, sleep_fn=lambda _: None)
        res = runner.start_delegated_battle(content_type="advent", energy_budget=400)
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "FIRST_CLEAR_REQUIRED_ABORT")
        self.assertIn("通关记录", res["message"])
        self.assertNotIn((640, 628), [xy for xy, _ in drv.taps])

    def test_check_status_readonly_and_collect_result(self) -> None:
        # 只读状态查询：运行中（严格 0 点击）
        drv_run = FakeDelegateDriver(
            boxes_seq=[[_box("托管战斗进行中", 1100, 580), _box("3/10", 1100, 610), _box("剩余时间 12分30秒", 1100, 640)]]
        )
        st = dr.check_delegated_status(drv_run)
        self.assertTrue(st["ok"])
        self.assertTrue(st["read_only"])
        self.assertEqual(st["state"], "RUNNING")
        self.assertTrue(st["active"])
        self.assertEqual(st["completed_runs"], 3)
        self.assertEqual(st["total_runs"], 10)
        self.assertEqual(st["remaining_runs"], 7)
        self.assertEqual(st["remaining_time"], "12分30秒")
        self.assertEqual(drv_run.taps, [])

        # 若仍在运行中尝试收菜：安全拒绝，0 点击
        col_running = dr.collect_delegated_result(drv_run, dry_run=False)
        self.assertFalse(col_running["ok"])
        self.assertEqual(col_running["status"], "DELEGATED_STILL_RUNNING")
        self.assertEqual(drv_run.taps, [])

        # 完成后结算收菜：提取胜负、消耗与奖励并点击确认
        drv_done = FakeDelegateDriver(
            boxes_seq=[
                [_box("托管战斗已完成", 1100, 580), _box("查看托管结果", 1100, 610)],
                [
                    _box("托管结果", 640, 160),
                    _box("10胜0负", 640, 240),
                    _box("消耗行动力:400", 640, 300),
                    _box("装备根源x120", 520, 420),
                    _box("传说饰品强化石x4", 740, 420),
                    _box("领取", 640, 615),
                ],
            ]
        )
        col_ok = dr.collect_delegated_result(drv_done, dry_run=False)
        self.assertTrue(col_ok["ok"])
        self.assertEqual(col_ok["status"], "DELEGATED_COLLECTED")
        self.assertEqual(col_ok["result"]["wins"], 10)
        self.assertEqual(col_ok["result"]["losses"], 0)
        self.assertEqual(col_ok["result"]["total_runs"], 10)
        self.assertEqual(col_ok["result"]["stamina_spent"], 400)
        self.assertEqual(col_ok["result"]["leifs_spent"], 0)
        self.assertIn("装备根源x120", col_ok["result"]["rewards"])
        self.assertEqual([xy for xy, _ in drv_done.taps], [(1100, 610), (640, 615)])


class TestDelegateCliAndHygiene(unittest.TestCase):
    def test_register_subparser_and_cli_dry_run_subprocess(self) -> None:
        # 校验标准 register_subparser(subparsers) + run_cli(args) 契约
        root = argparse.ArgumentParser()
        sub = root.add_subparsers(dest="cmd", required=True)
        dr.register_subparser(sub)
        ns = root.parse_args([
            "delegate",
            "--mode",
            "hunt",
            "--energy-budget",
            "400",
            "--current-energy",
            "480",
            "--dry-run",
            "--json-out",
        ])
        self.assertEqual(ns.cmd, "delegate")
        self.assertEqual(ns.mode, "hunt")
        self.assertEqual(ns.energy_budget, 400)
        self.assertIsNone(ns.max_leifs)

        script_path = os.path.join(SCRIPT_DIR, "delegate_runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = os.path.join(tmp, "delegate_audit.json")
            proc = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "delegate",
                    "--mode",
                    "advent",
                    "--energy-budget",
                    "400",
                    "--current-energy",
                    "480",
                    "--dry-run",
                    "--execute",  # --dry-run 优先，严格 0 点击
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
            self.assertEqual(payload["slider"]["slider_label"], "5/100")
            self.assertEqual(payload["safety"]["leif_guard"], "HARD_LOCKED_ZERO")
            self.assertTrue(os.path.isfile(audit_path))

    def test_p0_1_slider_ignores_top_bar_and_fail_closed_guards(self) -> None:
        # 顶栏 480/154 与 80/100 (cy=30) 不得被当成滑块；弹窗内 3/100 (cy=380) 正确命中
        boxes = [
            _box("480/154", 580, 30),
            _box("80/100", 700, 30),
            _box("托管战斗", 640, 140),
            _box("3/100", 640, 380),
            _box("预计消耗行动力:240", 640, 480),
        ]
        raw = " ".join(b["text"] for b in boxes)
        parsed = dr.parse_delegate_popup(raw, boxes)
        self.assertEqual(parsed["slider_current"], 3)
        self.assertEqual(parsed["slider_max"], 100)

        # 纯文本中顶栏 480/154 排在前面时只认 /100 滑块
        parsed_txt = dr.parse_delegate_popup("480/154 托管战斗 5/100 预计消耗行动力:400")
        self.assertEqual(parsed_txt["slider_current"], 5)
        self.assertEqual(parsed_txt["slider_max"], 100)

        # 仅有顶栏 80/100 (cy=30) 且弹窗滑块缺失 -> 返回 None（不误读顶栏）
        only_top = [_box("80/100", 580, 30), _box("托管战斗", 640, 140)]
        parsed_none = dr.parse_delegate_popup("80/100 托管战斗", only_top)
        self.assertIsNone(parsed_none["slider_current"])

        # _calibrate_slider 未读出 OCR 时严格 Fail-Closed，绝不伪造 target_units
        checked = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]
        drv_slider_fail = FakeDelegateDriver(
            frames=[checked] * 6,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("480/154", 580, 30)],
                [_box("托管战斗", 640, 140), _box("480/154", 580, 30)],
                [_box("取消", 532, 460)],
            ],
            line_map={energy_roi: ["480/154"]},
        )
        res_sf = dr.DelegateRunner(drv_slider_fail, dry_run=False, sleep_fn=lambda _: None).start_delegated_battle(
            content_type="advent", energy_budget=400
        )
        self.assertFalse(res_sf["ok"])
        self.assertEqual(res_sf["status"], "SLIDER_CALIBRATION_ABORT")
        self.assertIsNone(res_sf["slider"]["slider_units"])
        self.assertNotIn((640, 628), [xy for xy, _ in drv_slider_fail.taps])
        self.assertNotIn((748, 460), [xy for xy, _ in drv_slider_fail.taps])

        # --execute 顶栏体力未读出（eff_current_energy is None）严格 Fail-Closed，0 点击中止
        drv_no_en = FakeDelegateDriver(
            frames=[checked] * 3,
            boxes_seq=[[_box("战斗开始", 918, 659)]],
            line_map={energy_roi: [""]},
        )
        res_ne = dr.DelegateRunner(drv_no_en, dry_run=False, sleep_fn=lambda _: None).start_delegated_battle(
            content_type="hunt", energy_budget=400, max_leifs=0
        )
        self.assertFalse(res_ne["ok"])
        self.assertEqual(res_ne["status"], "CURRENT_ENERGY_UNREADABLE_ABORT")
        self.assertEqual(drv_no_en.taps, [])

        # planned_energy is None 时 verify_delegate_popup_safety 严格 Fail-Closed
        chk_none = dr.verify_delegate_popup_safety(
            {"forbidden_hits": [], "planned_leifs": 0, "planned_energy": None},
            max_energy=400,
            max_leifs=0,
            current_energy=480,
        )
        self.assertFalse(chk_none["ok"])
        self.assertEqual(chk_none["primary_code"], "PLANNED_ENERGY_UNKNOWN")

        # 实机弹窗未读出预计体力时拦截在点击开始前，绝不点开始/确认
        drv_no_pe = FakeDelegateDriver(
            frames=[checked] * 6,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380), _box("取消", 532, 460)],
            ],
            line_map={energy_roi: ["480/154"]},
        )
        res_npe = dr.DelegateRunner(drv_no_pe, dry_run=False, sleep_fn=lambda _: None).start_delegated_battle(
            content_type="advent", energy_budget=400, max_leifs=0
        )
        self.assertFalse(res_npe["ok"])
        self.assertEqual(res_npe["status"], "PRE_START_OCR_ABORT")
        self.assertEqual(res_npe["reason_code"], "PLANNED_ENERGY_UNKNOWN")
        self.assertNotIn((640, 628), [xy for xy, _ in drv_no_pe.taps])
        self.assertNotIn((748, 460), [xy for xy, _ in drv_no_pe.taps])

    def test_p0_2_unknown_status_fail_closed_and_nonzero_exit(self) -> None:
        # 黑屏/空读返回 UNKNOWN 时必须 ok=False, status="error", active=True，CLI 退出码非 0
        drv_blank = FakeDelegateDriver(boxes_seq=[[]])
        st = dr.check_delegated_status(drv_blank)
        self.assertFalse(st["ok"])
        self.assertEqual(st["status"], "error")
        self.assertEqual(st["state"], "UNKNOWN")
        self.assertTrue(st["active"])
        self.assertEqual(drv_blank.taps, [])

        ns = argparse.Namespace(
            action="status",
            mode=None,
            energy_budget=None,
            energy_per_unit=None,
            current_energy=None,
            max_leifs=None,
            confirm_max_leifs=None,
            auto_pet=False,
            config="",
            out_dir="",
            audit_log="",
            dry_run=False,
            execute=False,
            json_out=True,
        )
        buf = io.StringIO()
        orig_stdout = sys.stdout
        try:
            sys.stdout = buf
            rc = dr.run_cli(ns, driver=FakeDelegateDriver(boxes_seq=[[]]))
        finally:
            sys.stdout = orig_stdout
        self.assertNotEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["state"], "UNKNOWN")
        self.assertTrue(payload["active"])

        # 确认轮询遇到空读（UNKNOWN）绝不能误判为 DELEGATED_STARTED
        checked = _make_frame(checked=True)
        energy_roi = dr.DELEGATE_COORDS["top_energy_roi"]
        drv_blank_post = FakeDelegateDriver(
            frames=[checked] * 8,
            boxes_seq=[
                [_box("战斗开始", 918, 659)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380)],
                [_box("托管战斗", 640, 140), _box("5/100", 640, 380), _box("消耗行动力:400", 640, 480)],
                [_box("开始托管", 640, 260), _box("消耗行动力:400", 640, 350), _box("确认", 748, 460)],
                [],
            ],
            line_map={energy_roi: ["500/154"]},
        )
        res_post = dr.DelegateRunner(drv_blank_post, dry_run=False, sleep_fn=lambda _: None).start_delegated_battle(
            content_type="hunt", energy_budget=400, confirm_poll_attempts=2, confirm_poll_interval_s=0.0
        )
        self.assertFalse(res_post["ok"])
        self.assertEqual(res_post["status"], "DELEGATED_START_UNCONFIRMED")

    def test_p1_4_config_six_params_and_cli_override_and_p2_14_bad_inputs(self) -> None:
        script_path = os.path.join(SCRIPT_DIR, "delegate_runner.py")
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "delegate_cfg.json")
            cfg_data = {
                "mode": "rift",
                "energy_budget": 320,
                "energy_per_unit": 80,
                "current_energy": 200,
                "max_leifs": 2,
                "confirm_max_leifs": 2,
            }
            with open(cfg_path, "w", encoding="utf-8") as fh:
                json.dump(cfg_data, fh, ensure_ascii=False)

            # 全部 6 项由 --config 驱动生效
            proc_cfg = subprocess.run(
                [sys.executable, script_path, "delegate", "--config", cfg_path, "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_cfg.returncode, 0, f"stderr={proc_cfg.stderr}\nstdout={proc_cfg.stdout}")
            p1 = json.loads(proc_cfg.stdout)
            self.assertEqual(p1["content_type"], "rift")
            self.assertEqual(p1["slider"]["energy_budget"], 320)
            self.assertEqual(p1["slider"]["energy_per_unit"], 80)
            self.assertEqual(p1["slider"]["current_energy"], 200)
            self.assertEqual(p1["safety"]["max_leifs"], 2)
            self.assertEqual(p1["slider"]["expected_leifs"], 2)

            # 显式 CLI 覆写 config
            proc_ov = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "delegate",
                    "--config",
                    cfg_path,
                    "--mode",
                    "hunt",
                    "--energy-budget",
                    "240",
                    "--current-energy",
                    "300",
                    "--max-leifs",
                    "0",
                    "--dry-run",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_ov.returncode, 0, f"stderr={proc_ov.stderr}\nstdout={proc_ov.stdout}")
            p2 = json.loads(proc_ov.stdout)
            self.assertEqual(p2["content_type"], "hunt")
            self.assertEqual(p2["slider"]["energy_budget"], 240)
            self.assertEqual(p2["slider"]["current_energy"], 300)
            self.assertEqual(p2["safety"]["max_leifs"], 0)

            # P2-14: 损坏 JSON / 不存在 config / 非法整数返回规范错误 JSON 而非未捕获 traceback
            bad_cfg = os.path.join(tmp, "broken.json")
            with open(bad_cfg, "w", encoding="utf-8") as fh:
                fh.write("{not-valid-json")
            proc_bad = subprocess.run(
                [sys.executable, script_path, "delegate", "--config", bad_cfg, "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_bad.returncode, 1)
            err_bad = json.loads(proc_bad.stdout)
            self.assertFalse(err_bad["ok"])
            self.assertEqual(err_bad["code"], "INVALID_CONFIG")

            proc_bad_inst = subprocess.run(
                [
                    sys.executable,
                    script_path,
                    "delegate",
                    "--action",
                    "status",
                    "--nemu-instance-id",
                    "not_an_int",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                check=False,
            )
            self.assertEqual(proc_bad_inst.returncode, 1)
            err_inst = json.loads(proc_bad_inst.stdout)
            self.assertFalse(err_inst["ok"])

    def test_p1_5_leif_energy_fixed_80_not_energy_per_unit(self) -> None:
        self.assertEqual(dr.LEIF_ENERGY_VALUE, 80)
        # energy_per_unit=160 时，160 现有体力 + 1 叶子(固定 80) = 240 < 320，必须拦截
        with self.assertRaises(dr.DelegateSafetyError) as ctx:
            dr.compute_slider_plan(320, current_energy=160, max_leifs=1, energy_per_unit=160)
        self.assertEqual(ctx.exception.code, "INSUFFICIENT_TOTAL_ENERGY")

        # 允许 2 叶子（2*80=160）时通过，expected_leifs 应为 2（而非 1）
        sp = dr.compute_slider_plan(320, current_energy=160, max_leifs=2, energy_per_unit=160)
        self.assertEqual(sp["target_units"], 2)
        self.assertEqual(sp["target_energy"], 320)
        self.assertEqual(sp["expected_leifs"], 2)

    def test_code_quality_and_hygiene(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        private_ip_re = re.compile(r"\b(?:10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|43\.\d+\.\d+\.\d+)\b")
        for fname in ("delegate_runner.py", "test_delegate_runner.py"):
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
