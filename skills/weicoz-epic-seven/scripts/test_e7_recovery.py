#!/usr/bin/env python3
"""《第七史诗》重登/异常自愈状态机离线单元测试（零真机/零 ADB/零 MuMu/零硬编码路径）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from typing import Any
from unittest import mock

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import e7_recovery as rec  # noqa: E402
import fault_tracker as ft  # noqa: E402


def _box(text: str, cx: int = 640, cy: int = 360, w: int = 120, h: int = 40) -> dict[str, Any]:
    return {
        "text": text,
        "score": 0.99,
        "cx": cx,
        "cy": cy,
        "box": [cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2],
    }


class FakeRecoveryDriver:
    """100% 离线可编程驱动桩（仅存在于测试文件中，严禁放入生产模块）。"""

    def __init__(self, frames: list[list[dict[str, Any]]]) -> None:
        self.frames = list(frames)
        self.frame_idx = 0
        self.snaps = 0
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.backs: list[str] = []
        self.force_stops: list[str] = []
        self.launches: list[str] = []
        self.closed = False

    def snap(self) -> Any:
        self.snaps += 1
        idx = min(self.frame_idx, max(0, len(self.frames) - 1))
        self.frame_idx += 1
        return {"idx": idx}

    def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
        _ = crop
        if not self.frames:
            return []
        idx = img["idx"] if isinstance(img, dict) and "idx" in img else 0
        return list(self.frames[idx])

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
        _ = wait_s
        self.taps.append((xy, label))

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.0,
        label: str = "",
    ) -> None:
        _ = (duration_ms, wait_s)
        self.swipes.append((start_xy, end_xy, label))

    def keyevent_back(self, wait_s: float = 1.0, label: str = "") -> None:
        _ = wait_s
        self.backs.append(label)

    def force_stop(self, package: str) -> str:
        self.force_stops.append(package)
        return f"force-stopped {package}"

    def launch_app(self, package: str) -> str:
        self.launches.append(package)
        return f"launched {package}"

    def close(self) -> None:
        self.closed = True


class _StubFastDriver:
    """验证 LiveRecoveryDriver 复用了 E7FastDriver 的轻量桩。"""

    def __init__(self) -> None:
        self.exec_cmds: list[str] = []
        self.taps: list[tuple[int, int]] = []
        self.closed = False

    def snap(self) -> Any:
        return "fake_frame"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.0) -> None:
        _ = wait_s
        self.taps.append(xy)

    def swipe(self, start_xy: tuple[int, int], end_xy: tuple[int, int], duration_ms: int = 300, wait_s: float = 0.25) -> None:
        _ = (start_xy, end_xy, duration_ms, wait_s)

    def exec(self, cmd: str) -> str:
        self.exec_cmds.append(cmd)
        return "OK"

    def close(self) -> None:
        self.closed = True


class TestE7Recovery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.fault_dir = os.path.join(self._tmp.name, "faults")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_runner(self, driver: FakeRecoveryDriver | None, **kwargs: Any) -> rec.E7RecoveryRunner:
        defaults: dict[str, Any] = {
            "dry_run": False,
            "fault_dir": self.fault_dir,
            "sleep_fn": lambda _s: None,
            "cold_restart_wait_s": 0.0,
            "post_launch_wait_s": 0.0,
            "step_wait_s": 0.0,
        }
        defaults.update(kwargs)
        return rec.E7RecoveryRunner(driver, **defaults)

    def test_dry_run_default_zero_side_effects(self) -> None:
        drv = FakeRecoveryDriver([[_box("无法连接至版本服务器")]])
        runner = rec.E7RecoveryRunner(drv, fault_dir=self.fault_dir)  # 默认 dry_run=True
        res = runner.recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["status"], "DRY_RUN_PLAN")
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(res["cold_restarts_used"], 0)
        self.assertEqual(drv.snaps, 0)
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.backs, [])
        self.assertEqual(drv.force_stops, [])
        self.assertEqual(drv.launches, [])
        self.assertTrue(res["safety_policy"]["skystone_and_shop_hard_locked"])

    def test_classify_all_13_screen_states(self) -> None:
        cases: list[tuple[list[dict[str, Any]], str]] = [
            ([_box("无法连接至版本服务器"), _box("网络连接失败")], "VERSION_SERVER_ERROR"),
            ([_box("连接发生错误 code : 301"), _box("确认", 640, 460)], "NETWORK_CODE_ERROR"),
            ([_box("服务器连接中断 code: 302")], "NETWORK_CODE_ERROR"),
            ([_box("网络连接异常"), _box("点击重试", 642, 470)], "NETWORK_RETRY_POPUP"),
            ([_box("Smilegate"), _box("轻触画面开始游戏"), _box("修复资源", 110, 670)], "TITLE_SCREEN"),
            ([_box("维护公告"), _box("今日不再显示", 220, 650), _box("关闭", 1150, 80)], "LOGIN_POPUP"),
            ([_box("秘密商店", 55, 220), _box("圣域", 400, 120), _box("光辉里程碑", 55, 160), _box("战斗", 1210, 324)], "LOBBY"),
            ([_box("一般", 126, 120), _box("赛季", 308, 120), _box("讨伐", 400, 320), _box("深渊", 700, 320)], "BATTLE_MENU"),
            ([_box("暗影商会", 200, 200), _box("远征队", 560, 360), _box("降临", 980, 360)], "SEASON_LOBBY"),
            ([_box("我的通缉传单", 240, 120), _box("远征队期限", 960, 120)], "EXPEDITION_MAP"),
            ([_box("非公开招募", 450, 520), _box("公开招募", 820, 520)], "EXPEDITION_RECRUIT"),
            ([_box("战斗结果", 640, 100), _box("远征队列表", 1040, 640)], "EXPEDITION_SETTLE"),
            ([_box("骑士团大厅", 220, 40), _box("骑士团团战", 920, 360)], "GUILD_LOBBY"),
            ([_box("敌方骑士团", 640, 80), _box("要塞", 400, 320), _box("战争准备", 1100, 640)], "GUILD_WAR"),
            ([], "UNKNOWN"),
        ]
        for boxes, expected in cases:
            cls = rec.classify_recovery_screen(boxes)
            self.assertEqual(cls["state"], expected, f"boxes={boxes} got={cls}")

        c301 = rec.classify_recovery_screen([_box("error code : 301")])
        self.assertEqual(c301["error_code"], "301")
        c302 = rec.classify_recovery_screen([_box("error code: 302")])
        self.assertEqual(c302["error_code"], "302")
        black = rec.classify_recovery_screen([], frame_info={"is_black": True, "mean_luma": 1.0})
        self.assertEqual(black["state"], "UNKNOWN")
        self.assertEqual(black["action_hint"], "wait_black_screen")

    def test_classify_lobby_with_activity_notice_icons_not_misclassified_as_popup(self) -> None:
        lobby_boxes = [
            _box("秘密商店", 55, 220),
            _box("圣域", 380, 100),
            _box("光辉里程碑", 55, 160),
            _box("战斗", 1210, 324),
            _box("活动", 55, 360),
            _box("公告", 55, 420),
        ]
        cls = rec.classify_recovery_screen(lobby_boxes)
        self.assertEqual(cls["state"], "LOBBY")

    def test_network_retry_popup_recovers_in_one_tap(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("与服务器的连接已中断"), _box("点击重试", 645, 468)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv, max_tap_retries=2, max_cold_restarts=1)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "RECOVERED")
        self.assertEqual(res["final_state"], "LOBBY")
        self.assertEqual(res["tap_retries_used"], 1)
        self.assertEqual(res["cold_restarts_used"], 0)
        self.assertEqual(drv.taps, [((645, 468), "network_popup_retry")])
        self.assertEqual(drv.force_stops, [])

    def test_network_retry_exhausted_escalates_to_cold_restart(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("网络连接异常"), _box("点击重试", 640, 460)],
                [_box("网络连接异常"), _box("点击重试", 640, 460)],
                [_box("网络连接异常"), _box("点击重试", 640, 460)],
                [_box("轻触画面开始")],
                [_box("秘密商店", 55, 220), _box("光辉里程碑", 55, 160), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv, max_tap_retries=2, max_cold_restarts=1)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(res["cold_restarts_used"], 1)
        self.assertEqual(drv.force_stops, [rec.DEFAULT_ANDROID_PACKAGE])
        self.assertEqual(drv.launches, [rec.DEFAULT_ANDROID_PACKAGE])

    def test_code_301_consecutive_triggers_cold_restart_and_navigates_to_expedition_map(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("发生错误 code : 301"), _box("确认", 640, 465)],
                [_box("发生错误 code : 301"), _box("确认", 640, 465)],
                [],  # 冷重启后加载黑屏
                [_box("Smilegate"), _box("点击屏幕")],
                [_box("维护公告"), _box("不再显示", 230, 660), _box("点击关闭", 1150, 80)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1208, 325)],
                [_box("一般", 126, 120), _box("赛季", 310, 122), _box("讨伐", 400, 320)],
                [_box("暗影商会", 220, 200), _box("远征队", 560, 380), _box("降临", 980, 380)],
                [_box("我的通缉传单", 240, 120), _box("远征队期限", 960, 120)],
            ]
        )
        runner = self._make_runner(drv, max_tap_retries=2, max_cold_restarts=1)
        res = runner.recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(res["cold_restarts_used"], 1)
        self.assertEqual(drv.force_stops, [rec.DEFAULT_ANDROID_PACKAGE])
        self.assertEqual(drv.launches, [rec.DEFAULT_ANDROID_PACKAGE])
        tapped_labels = [lbl for _, lbl in drv.taps]
        self.assertIn("network_code_301_retry", tapped_labels)
        self.assertIn("title_screen_enter", tapped_labels)
        self.assertIn("popup_safe_close", tapped_labels)
        self.assertIn("lobby_to_battle", tapped_labels)
        self.assertIn("battle_to_season", tapped_labels)
        self.assertIn("season_to_expedition", tapped_labels)
        self.assertIsNone(res["fault_record"])

    def test_code_302_triggers_cold_restart_with_env_package(self) -> None:
        custom_pkg = "com.stove.epic7.cn.test"
        drv = FakeRecoveryDriver(
            [
                [_box("连接失败 code: 302"), _box("确认", 640, 460)],
                [_box("连接失败 code: 302"), _box("确认", 640, 460)],
                [_box("Tap to Start")],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        with mock.patch.dict(os.environ, {rec.ENV_ANDROID_PACKAGE: custom_pkg}, clear=False):
            runner = self._make_runner(drv)
            res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(res["package"], custom_pkg)
        self.assertEqual(drv.force_stops, [custom_pkg])
        self.assertEqual(drv.launches, [custom_pkg])

    def test_version_server_error_persists_after_cold_restart_fails_closed_and_records_fault(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("无法连接至版本服务器"), _box("网络连接失败")],
                [],  # 重启后短暂加载
                [_box("无法连接至版本服务器"), _box("网络连接失败")],
            ]
        )
        runner = self._make_runner(drv, max_cold_restarts=1, record_faults=True)
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
        self.assertEqual(res["cold_restarts_used"], 1)
        self.assertEqual(len(drv.force_stops), 1)
        self.assertIsNotNone(res["fault_record"])
        self.assertEqual(res["fault_record"]["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
        self.assertEqual(res["fault_record"]["status"], "OPEN")

        faults = ft.list_faults(status="OPEN", fault_dir=self.fault_dir)
        self.assertEqual(len(faults), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.fault_dir, "OPEN_FAULTS.md")))

    def test_code_301_persists_after_cold_restart_fails_closed_and_records_fault(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
            ]
        )
        runner = self._make_runner(drv, max_tap_retries=2, max_cold_restarts=1)
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
        self.assertEqual(res["cold_restarts_used"], 1)
        self.assertIsNotNone(res["fault_record"])

    def test_commerce_popup_without_safe_close_uses_back_and_never_taps_buy(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [
                    _box("限时特惠礼包", 640, 150),
                    _box("消耗天空石立即购买", 640, 520),
                    _box("前往商店", 920, 520),
                ],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.backs, ["popup_keyevent_back"])

    def test_commerce_popup_with_safe_close_only_taps_close_not_purchase(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [
                    _box("推荐礼包", 640, 150),
                    _box("立即购买", 640, 520),
                    _box("今日不再显示", 220, 660),
                    _box("关闭", 1140, 85),
                ],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(drv.taps, [((1140, 85), "popup_safe_close")])
        self.assertNotIn((640, 520), [xy for xy, _ in drv.taps])
        self.assertNotIn((220, 660), [xy for xy, _ in drv.taps])

    def test_login_announcement_and_checkin_popups_dismissed_safely(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("更新公告"), _box("今日不再", 210, 650), _box("关闭", 1150, 80)],
                [_box("每日签到"), _box("领取", 640, 580)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual([xy for xy, _ in drv.taps], [(1150, 80), (640, 580)])

    def test_expedition_settle_and_recruit_restore_to_expedition_map(self) -> None:
        drv_settle = FakeRecoveryDriver(
            [
                [_box("战斗结果", 640, 120), _box("远征队列表", 1050, 650)],
                [_box("我的通缉传单", 240, 120), _box("远征队期限", 960, 120)],
            ]
        )
        res1 = self._make_runner(drv_settle).recover(target="expedition_map")
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv_settle.taps, [((1050, 650), "expedition_settle_exit")])

        drv_recruit = FakeRecoveryDriver(
            [
                [_box("非公开招募", 450, 520), _box("公开招募", 820, 520)],
                [_box("我的通缉传单", 240, 120), _box("远征队期限", 960, 120)],
            ]
        )
        res2 = self._make_runner(drv_recruit).recover(target="expedition_map")
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv_recruit.backs, ["expedition_recruit_back"])

    def test_navigate_to_guild_war_from_lobby_via_guild_lobby(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("骑士团", 1015, 648), _box("战斗", 1210, 324)],
                [_box("骑士团大厅", 200, 40), _box("骑士团团战", 910, 350)],
                [_box("敌方骑士团", 640, 80), _box("要塞", 400, 320), _box("战争准备", 1100, 640)],
            ]
        )
        res = self._make_runner(drv).recover(target="guild_war")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "GUILD_WAR")
        self.assertEqual([xy for xy, _ in drv.taps], [(1015, 648), (910, 350)])

    def test_navigate_to_battle_and_season_targets(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
                [_box("一般", 126, 120), _box("赛季", 308, 120), _box("讨伐", 400, 320)],
                [_box("暗影情报商人委托", 260, 200), _box("远征队", 560, 360), _box("降临", 980, 360)],
            ]
        )
        res = self._make_runner(drv).recover(target="season")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "SEASON_LOBBY")
        self.assertEqual([lbl for _, lbl in drv.taps], ["lobby_to_battle", "battle_to_season"])

    def test_max_steps_circuit_breaker_fails_closed_and_records_fault(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("轻触画面开始")],
                [_box("轻触画面开始")],
                [_box("轻触画面开始")],
            ]
        )
        runner = self._make_runner(drv, max_steps=3, record_faults=True)
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "MAX_STEPS_EXCEEDED")
        self.assertEqual(res["steps_taken"], 3)
        self.assertIsNotNone(res["fault_record"])
        self.assertEqual(res["fault_record"]["error_code"], "MAX_STEPS_EXCEEDED")

    def test_unknown_screen_timeout_fails_closed_and_records_fault(self) -> None:
        drv = FakeRecoveryDriver([[], [], [], []])
        runner = self._make_runner(drv, max_unknown_streak=3, max_steps=10, record_faults=True)
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "UNKNOWN_SCREEN_TIMEOUT")
        self.assertEqual(res["steps_taken"], 3)
        self.assertIsNotNone(res["fault_record"])

    def test_safety_guard_blocks_forbidden_tap_and_lobby_avatar_and_bad_package(self) -> None:
        boxes = [_box("天空石购买", 640, 500), _box("召唤", 800, 500)]
        ok_buy, hits_buy = rec.check_tap_safety(boxes, (640, 500), label="btn", current_state="LOGIN_POPUP")
        self.assertFalse(ok_buy)
        self.assertTrue(len(hits_buy) > 0)

        ok_avatar, hits_avatar = rec.check_tap_safety([], (39, 30), label="back", current_state="LOBBY")
        self.assertFalse(ok_avatar)
        self.assertIn("LOBBY_AVATAR_FORBIDDEN", hits_avatar)

        drv = FakeRecoveryDriver([])
        runner = self._make_runner(drv)
        with self.assertRaises(rec.RecoverySafetyError) as ctx:
            runner._safe_tap(boxes, (800, 500), label="try_summon", current_state="LOGIN_POPUP")
        self.assertEqual(ctx.exception.code, "FORBIDDEN_TAP_BLOCKED")
        self.assertEqual(drv.taps, [])

        with self.assertRaises(rec.RecoverySafetyError) as pkg_ctx:
            rec.resolve_android_package("com.stove.epic7; rm -rf /")
        self.assertEqual(pkg_ctx.exception.code, "INVALID_ANDROID_PACKAGE")

    def test_live_driver_reuses_e7_fast_driver_commands(self) -> None:
        stub_fast = _StubFastDriver()
        live = rec.LiveRecoveryDriver(fast_driver=stub_fast, sleep_fn=lambda _s: None)  # type: ignore[arg-type]
        live.tap((640, 360), wait_s=0.0)
        live.keyevent_back(wait_s=0.0)
        live.force_stop("com.stove.epic7.google")
        live.launch_app("com.stove.epic7.google")
        live.close()

        self.assertEqual(stub_fast.taps, [(640, 360)])
        self.assertEqual(
            stub_fast.exec_cmds,
            [
                "input keyevent 4",
                "am force-stop com.stove.epic7.google",
                "monkey -p com.stove.epic7.google -c android.intent.category.LAUNCHER 1",
            ],
        )
        self.assertTrue(stub_fast.closed)

    def test_cli_register_subparser_dry_run_execute_and_audit_files(self) -> None:
        parent = argparse.ArgumentParser()
        sub = parent.add_subparsers(dest="cmd", required=True)
        rec.register_subparser(sub)

        # 1) 默认 dry-run --json-out
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rec.run_cli(parent.parse_args(["recover", "--target", "expedition_map", "--json-out"]))
        self.assertEqual(rc, 0)
        dry_data = json.loads(buf.getvalue())
        self.assertEqual(dry_data["mode"], "dry_run")
        self.assertEqual(dry_data["actions_executed"], 0)

        # 2) --execute 配合可注入离线 driver + 审计 JSON & Markdown 输出
        audit_json = os.path.join(self._tmp.name, "audit.json")
        md_out = os.path.join(self._tmp.name, "audit.md")
        drv = FakeRecoveryDriver(
            [
                [_box("网络连接异常"), _box("点击重试", 640, 460)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        args = parent.parse_args(
            [
                "recover",
                "--target",
                "lobby",
                "--execute",
                "--max-tap-retries",
                "2",
                "--max-cold-restarts",
                "1",
                "--fault-dir",
                self.fault_dir,
                "--audit-log",
                audit_json,
                "--md-out",
                md_out,
                "--json-out",
            ]
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_exec = rec.run_cli(args, driver=drv)
        self.assertEqual(rc_exec, 0)
        exec_data = json.loads(buf.getvalue())
        self.assertTrue(exec_data["ok"])
        self.assertTrue(os.path.isfile(audit_json))
        self.assertTrue(os.path.isfile(md_out))

        # 3) main() 独立入口默认 dry-run
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_main = rec.main(["--target", "guild_war", "--json-out"])
        self.assertEqual(rc_main, 0)
        main_data = json.loads(buf.getvalue())
        self.assertEqual(main_data["mode"], "dry_run")
        self.assertEqual(main_data["target"], "guild_war")

    def test_p0_bare_tap_and_commerce_popup_never_classified_as_title_screen(self) -> None:
        # 1) 裸子串 "tap"（如促销文案或玩家昵称 "TapMaster"）绝不触发 TITLE_SCREEN
        self.assertNotIn("tap", rec.TITLE_SCREEN_KEYWORDS)
        cls_nick = rec.classify_recovery_screen([_box("TapMaster"), _box("欢迎回来")])
        self.assertEqual(cls_nick["state"], "UNKNOWN")

        # 2) 促销弹窗即便含 "Tap to Start" / "轻触"，因命中消费词必须严格优先判 LOGIN_POPUP(forbidden_popup=True)
        cls_promo = rec.classify_recovery_screen(
            [_box("Tap to Start"), _box("限时礼包"), _box("￥328", 640, 360)]
        )
        self.assertEqual(cls_promo["state"], "LOGIN_POPUP")
        self.assertTrue(cls_promo["forbidden_popup"])
        self.assertIsNone(cls_promo["close_xy"])

        # 3) 状态机遇到该弹窗绝不盲点 (640, 360)，仅执行 keyevent_back
        drv = FakeRecoveryDriver(
            [
                [_box("Tap to buy"), _box("组合包"), _box("$9.99", 640, 360)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        res = self._make_runner(drv).recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.backs, ["popup_keyevent_back"])

    def test_p1_translucent_commerce_popup_over_lobby_and_currency_price_guards(self) -> None:
        # 确认死常量 COMMERCE_POPUP_SIGNALS 已删除
        self.assertFalse(hasattr(rec, "COMMERCE_POPUP_SIGNALS"))

        # 半透明礼包/组合包/价签弹窗叠加在大厅锚点上时，绝不得被 is_lobby_anchored 抑制回落 LOBBY
        price_samples = ["￥328", "¥68", "$19.99", "CNY 128", "USD 4.99", "KRW 11000", "68元", "超值组合包", "立即前往"]
        for sample in price_samples:
            boxes = [
                _box("秘密商店", 55, 220),
                _box("圣域", 380, 120),
                _box("光辉里程碑", 55, 160),
                _box("战斗", 1210, 324),
                _box(sample, 640, 480),
            ]
            cls = rec.classify_recovery_screen(boxes)
            self.assertEqual(cls["state"], "LOGIN_POPUP", f"sample={sample!r} misclassified as {cls['state']}")
            self.assertTrue(cls["forbidden_popup"], f"sample={sample!r} must set forbidden_popup=True")

        # 状态机目标为 battle 时，若大厅被半透明价签礼包弹窗覆盖，严禁直接盲点战斗按钮
        drv = FakeRecoveryDriver(
            [
                [
                    _box("秘密商店", 55, 220),
                    _box("圣域", 380, 120),
                    _box("战斗", 1210, 324),
                    _box("新英雄组合包", 640, 260),
                    _box("¥198", 640, 520),
                ],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
                [_box("一般", 126, 120), _box("赛季", 308, 120), _box("讨伐", 400, 320)],
            ]
        )
        res = self._make_runner(drv).recover(target="battle")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "BATTLE_MENU")
        self.assertEqual(drv.backs, ["popup_keyevent_back"])
        self.assertEqual(drv.taps, [((1210, 324), "lobby_to_battle")])

    def test_p1_cold_restart_post_launch_wait_and_boot_unknown_streak(self) -> None:
        sleeps: list[float] = []
        # 冷重启后连续 12 帧黑屏加载，超过常规 max_unknown_streak=4，但在 boot_unknown_streak=20 内
        frames: list[list[dict[str, Any]]] = [
            [_box("无法连接至版本服务器")],
            *([[]] * 12),
            [_box("Smilegate"), _box("轻触画面开始")],
            [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
        ]
        drv = FakeRecoveryDriver(frames)
        runner = rec.E7RecoveryRunner(
            drv,
            dry_run=False,
            max_cold_restarts=1,
            max_steps=25,
            max_unknown_streak=4,
            boot_unknown_streak=20,
            cold_restart_wait_s=2.0,
            post_launch_wait_s=8.0,
            step_wait_s=0.5,
            fault_dir=self.fault_dir,
            sleep_fn=sleeps.append,
        )
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"], f"unexpected failure: {res}")
        self.assertEqual(res["cold_restarts_used"], 1)
        # 确认冷重启依次等待 cold_restart_wait_s=2.0 与 post_launch_wait_s=8.0
        self.assertEqual(sleeps[0], 2.0)
        self.assertEqual(sleeps[1], 8.0)

    def test_p1_live_driver_init_delegates_directly_to_e7_fast_driver(self) -> None:
        fake_fast = _StubFastDriver()
        with mock.patch("e7_recovery.fd.E7FastDriver", return_value=fake_fast) as mock_ctor:
            live = rec.LiveRecoveryDriver(
                adb="",
                serial="127.0.0.1:16384",
                nemu_folder="/virtual/mumu",
                nemu_instance_id=0,
                backend="nemu_ipc",
                out_dir="/virtual/out",
            )
        self.assertIs(live.fast, fake_fast)
        mock_ctor.assert_called_once_with(
            adb="",
            serial="127.0.0.1:16384",
            nemu_folder="/virtual/mumu",
            nemu_instance_id=0,
            backend="nemu_ipc",
            out_dir="/virtual/out",
        )

    def test_p2_popup_close_prefers_close_button_and_skips_checkbox(self) -> None:
        # 1) 仅有复选框「本日不再显示」无明确关闭按钮 -> close_xy 必须为 None，防止反复勾选复选框
        cls_only_cb = rec.classify_recovery_screen([_box("更新公告"), _box("本日不再显示", 220, 650)])
        self.assertEqual(cls_only_cb["state"], "LOGIN_POPUP")
        self.assertIsNone(cls_only_cb["close_xy"])
        self.assertEqual(cls_only_cb["action_hint"], "keyevent_back")

        # 2) 同时存在复选框与「点击关闭」按钮 -> 必须选「点击关闭」坐标
        cls_both = rec.classify_recovery_screen(
            [_box("更新公告"), _box("今日不再显示", 220, 650), _box("点击关闭", 640, 694)]
        )
        self.assertEqual(cls_both["close_xy"], (640, 694))

    def test_p2_max_cold_restarts_2_allows_two_restarts_before_fail_closed(self) -> None:
        # 1) 版本服报错 + max_cold_restarts=2 -> 执行满 2 次冷重启，第 3 次仍报错才 Fail-Closed
        drv_ver = FakeRecoveryDriver(
            [
                [_box("无法连接至版本服务器")],
                [_box("无法连接至版本服务器")],
                [_box("无法连接至版本服务器")],
            ]
        )
        res_ver = self._make_runner(drv_ver, max_cold_restarts=2).recover(target="lobby")
        self.assertFalse(res_ver["ok"])
        self.assertEqual(res_ver["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
        self.assertEqual(res_ver["cold_restarts_used"], 2)
        self.assertEqual(len(drv_ver.force_stops), 2)

        # 2) code:301 + max_cold_restarts=2 -> 第 1 次冷重启后再连续 2 次 code:301 允许第 2 次冷重启
        drv_301 = FakeRecoveryDriver(
            [
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
                [_box("code : 301"), _box("确认", 640, 460)],
            ]
        )
        res_301 = self._make_runner(drv_301, max_tap_retries=2, max_cold_restarts=2).recover(target="lobby")
        self.assertFalse(res_301["ok"])
        self.assertEqual(res_301["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
        self.assertEqual(res_301["cold_restarts_used"], 2)
        self.assertEqual(len(drv_301.force_stops), 2)

    def test_p2_live_driver_ocr_boxes_none_fallback_and_resolution_guard(self) -> None:
        stub_fast = _StubFastDriver()
        stub_fast.snap = lambda: None  # type: ignore[method-assign]
        live = rec.LiveRecoveryDriver(fast_driver=stub_fast, sleep_fn=lambda _s: None)  # type: ignore[arg-type]
        self.assertEqual(live.ocr_boxes(), [])

        # 非 1280x720 帧（例如 100x50）必须立即抛 RESOLUTION_MISMATCH
        bad_frame = [[(0, 0, 0)] * 100 for _ in range(50)]
        with self.assertRaises(rec.RecoverySafetyError) as ctx:
            live.ocr_boxes(img=bad_frame)
        self.assertEqual(ctx.exception.code, "RESOLUTION_MISMATCH")

    def test_p2_dry_run_with_out_dir_does_not_write_files_unless_explicit(self) -> None:
        out_dir = os.path.join(self._tmp.name, "dry_out")
        os.makedirs(out_dir, exist_ok=True)
        parent = argparse.ArgumentParser()
        sub = parent.add_subparsers(dest="cmd", required=True)
        rec.register_subparser(sub)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rec.run_cli(parent.parse_args(["recover", "--target", "lobby", "--out-dir", out_dir, "--json-out"]))
        self.assertEqual(rc, 0)
        # 默认 dry-run 传 --out-dir 不得自动落盘任何文件
        self.assertEqual(os.listdir(out_dir), [])

        # 显式传 --audit-log 时才原子写盘
        explicit_audit = os.path.join(out_dir, "explicit.json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc2 = rec.run_cli(
                parent.parse_args(
                    ["recover", "--target", "lobby", "--audit-log", explicit_audit, "--json-out"]
                )
            )
        self.assertEqual(rc2, 0)
        self.assertTrue(os.path.isfile(explicit_audit))

    def test_p1_real_lobby_with_shop_and_summon_nav_classified_as_lobby(self) -> None:
        real_lobby = [
            _box("秘密商店", 55, 220),
            _box("圣域", 380, 120),
            _box("商店", 1120, 640),
            _box("召唤", 1210, 640),
            _box("战斗", 1210, 324),
        ]
        # 1) 真实大厅含常驻「商店」「召唤」必须准确识别为 LOBBY，不得误判为 LOGIN_POPUP
        cls = rec.classify_recovery_screen(real_lobby)
        self.assertEqual(cls["state"], "LOBBY")

        # 2) check_tap_safety 对「商店」「召唤」坐标仍保持永久硬禁点击
        ok_shop, hits_shop = rec.check_tap_safety(real_lobby, (1120, 640), label="nav", current_state="LOBBY")
        self.assertFalse(ok_shop)
        self.assertIn("商店", hits_shop)
        ok_summon, hits_summon = rec.check_tap_safety(real_lobby, (1210, 640), label="nav", current_state="LOBBY")
        self.assertFalse(ok_summon)
        self.assertIn("召唤", hits_summon)

        # 3) 状态机在真实大厅导航到 battle 时直接点击「战斗」，0 次返回键
        drv = FakeRecoveryDriver(
            [
                real_lobby,
                [_box("一般", 126, 120), _box("赛季", 308, 120), _box("讨伐", 400, 320)],
            ]
        )
        res = self._make_runner(drv).recover(target="battle")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "BATTLE_MENU")
        self.assertEqual(drv.backs, [])
        self.assertEqual(drv.taps, [((1210, 324), "lobby_to_battle")])

        # 4) 半透明大厅叠加「成长礼包」或「￥68」仍必须强制判为 LOGIN_POPUP + forbidden_popup=True
        for promo_text in ("成长礼包", "￥68"):
            cls_promo = rec.classify_recovery_screen(real_lobby + [_box(promo_text, 640, 420)])
            self.assertEqual(cls_promo["state"], "LOGIN_POPUP", f"promo={promo_text}")
            self.assertTrue(cls_promo["forbidden_popup"], f"promo={promo_text}")

    def test_p1_guild_lobby_with_member_shop_classified_as_guild_lobby(self) -> None:
        guild_lobby = [
            _box("骑士团", 160, 40),
            _box("成员商店", 960, 560),
            _box("骑士团团战", 910, 350),
        ]
        # 1) 骑士团大厅含常驻「成员商店」必须准确识别为 GUILD_LOBBY
        cls = rec.classify_recovery_screen(guild_lobby)
        self.assertEqual(cls["state"], "GUILD_LOBBY")

        # 2) check_tap_safety 对「成员商店」仍保持永久硬禁点击
        ok_member_shop, hits = rec.check_tap_safety(guild_lobby, (960, 560), label="btn", current_state="GUILD_LOBBY")
        self.assertFalse(ok_member_shop)
        self.assertIn("商店", hits)

        # 3) 状态机目标 guild_war 直接点击「骑士团团战」，0 次返回键
        drv = FakeRecoveryDriver(
            [
                guild_lobby,
                [_box("敌方骑士团", 640, 80), _box("要塞", 400, 320), _box("战争准备", 1100, 640)],
            ]
        )
        res = self._make_runner(drv).recover(target="guild_war")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "GUILD_WAR")
        self.assertEqual(drv.backs, [])
        self.assertEqual(drv.taps, [((910, 350), "guild_to_war")])

        # 4) 骑士团大厅叠加「成长礼包」/「￥68」仍判 LOGIN_POPUP + forbidden_popup=True
        cls_promo = rec.classify_recovery_screen(guild_lobby + [_box("成长礼包", 640, 360), _box("￥68", 640, 460)])
        self.assertEqual(cls_promo["state"], "LOGIN_POPUP")
        self.assertTrue(cls_promo["forbidden_popup"])

    def test_title_screen_to_lobby_six_unknown_loading_frames_navigates_to_expedition_map(self) -> None:
        """回归 FLT-3898000669b7：未冷重启时点击标题页后经历 6 帧加载黑屏，仍应顺利进入大厅并导航至远征主地图。"""
        title_frame = [_box("Smilegate", 640, 120), _box("轻触画面开始游戏", 640, 620)]
        lobby_frame = [
            _box("秘密商店", 55, 220),
            _box("圣域", 380, 120),
            _box("战斗", 1210, 324),
        ]
        battle_frame = [
            _box("一般", 126, 120),
            _box("赛季", 308, 120),
            _box("讨伐", 400, 320),
        ]
        season_frame = [
            _box("暗影商会", 300, 200),
            _box("远征队", 560, 420),
            _box("降临", 800, 420),
        ]
        exp_map_frame = [
            _box("我的通缉传单", 240, 660),
            _box("远征队期限", 1000, 80),
        ]

        # 1) 不经冷重启：TITLE_SCREEN -> 6 帧 UNKNOWN 加载（> max_unknown_streak=4）-> LOBBY -> EXPEDITION_MAP
        drv = FakeRecoveryDriver(
            [
                title_frame,
                [],
                [],
                [],
                [],
                [],
                [],
                lobby_frame,
                battle_frame,
                season_frame,
                exp_map_frame,
            ]
        )
        runner = self._make_runner(drv, max_unknown_streak=4, boot_unknown_streak=20, max_steps=20)
        res = runner.recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "RECOVERED")
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(res["cold_restarts_used"], 0)
        self.assertIsNone(res["fault_record"])
        wait_entries = [e for e in res["action_log"] if e["action"] == "wait_loading"]
        self.assertEqual(len(wait_entries), 6)
        self.assertTrue(all("boot_phase=True" in e["detail"] for e in wait_entries))
        self.assertEqual(drv.force_stops, [])
        self.assertEqual(drv.launches, [])

        # 2) 进入非 TITLE/非 UNKNOWN 已登录画面后清除 boot_phase，后续若再陷入连续 4 帧未知黑屏仍及时熔断
        drv_post = FakeRecoveryDriver(
            [
                title_frame,
                [],
                [],
                lobby_frame,
                [],
                [],
                [],
                [],
            ]
        )
        runner_post = self._make_runner(drv_post, max_unknown_streak=4, boot_unknown_streak=20, max_steps=15)
        res_post = runner_post.recover(target="expedition_map")
        self.assertFalse(res_post["ok"])
        self.assertEqual(res_post["error_code"], "UNKNOWN_SCREEN_TIMEOUT")
        self.assertIn("boot_phase=False", res_post["message"])

        # 3) 连续在 TITLE_SCREEN 点击 >= 6 次无反应时自动拉长点击间隔，避免高频连点
        class RecordingWaitDriver(FakeRecoveryDriver):
            def __init__(self, frames: list[list[dict[str, Any]]]) -> None:
                super().__init__(frames)
                self.tap_waits: list[float] = []

            def tap(self, xy: tuple[int, int], wait_s: float = 0.0, label: str = "") -> None:
                self.tap_waits.append(float(wait_s))
                super().tap(xy, wait_s=wait_s, label=label)

        drv_slow = RecordingWaitDriver([title_frame] * 7 + [lobby_frame])
        runner_slow = self._make_runner(drv_slow, step_wait_s=0.8, max_steps=15)
        res_slow = runner_slow.recover(target="lobby")
        self.assertTrue(res_slow["ok"])
        self.assertEqual(len(drv_slow.tap_waits), 7)
        self.assertTrue(all(w == 0.8 for w in drv_slow.tap_waits[:5]))
        self.assertTrue(all(w >= 2.0 for w in drv_slow.tap_waits[5:]))

    def test_flt_967e78e2ddf8_season_lobby_with_activity_tab_navigates_to_expedition_map(self) -> None:
        """回归 FLT-967e78e2ddf8：实机赛季大厅含「活动品」「暗影商会」须判 SEASON_LOBBY 并直达远征主地图。"""
        real_season_lobby = [
            _box("战斗", 95, 36),
            _box("-般", 126, 120),
            _box("赛季", 308, 120),
            _box("活动品", 480, 120),
            _box("暗影情报商人委托", 260, 260),
            _box("星座考验", 420, 320),
            _box("远征队", 560, 420),
            _box("降临", 800, 420),
            _box("Rank.17", 180, 560),
            _box("持有的暗影硬币", 980, 36),
            _box("暗影商会", 1120, 620),
        ]
        exp_map_frame = [
            _box("我的通缉传单", 240, 660),
            _box("远征队期限", 1000, 80),
        ]

        cls = rec.classify_recovery_screen(real_season_lobby)
        self.assertEqual(cls["state"], "SEASON_LOBBY")
        self.assertFalse(cls["forbidden_popup"])

        drv = FakeRecoveryDriver([real_season_lobby, exp_map_frame])
        res = self._make_runner(drv).recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "RECOVERED")
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv.backs, [])
        self.assertEqual(drv.taps, [((560, 420), "season_to_expedition")])

    def test_flt_967e78e2ddf8_season_lobby_with_translucent_promo_popup_still_blocked(self) -> None:
        """回归 FLT-967e78e2ddf8：赛季大厅叠加半透明「成长礼包 ￥68」仍须拦截为 LOGIN_POPUP + forbidden_popup=True。"""
        real_season_lobby = [
            _box("战斗", 95, 36),
            _box("-般", 126, 120),
            _box("赛季", 308, 120),
            _box("活动品", 480, 120),
            _box("暗影情报商人委托", 260, 260),
            _box("远征队", 560, 420),
            _box("降临", 800, 420),
            _box("暗影商会", 1120, 620),
        ]
        promo_overlay = real_season_lobby + [
            _box("成长礼包", 640, 280),
            _box("￥68", 640, 460),
        ]
        cls = rec.classify_recovery_screen(promo_overlay)
        self.assertEqual(cls["state"], "LOGIN_POPUP")
        self.assertTrue(cls["forbidden_popup"])

        # 状态机遇促销覆盖必须安全 keyevent_back（绝不点击礼包/￥68），退出弹窗后再点击远征队抵达主地图
        exp_map_frame = [
            _box("我的通缉传单", 240, 660),
            _box("远征队期限", 1000, 80),
        ]
        drv = FakeRecoveryDriver([promo_overlay, real_season_lobby, exp_map_frame])
        res = self._make_runner(drv).recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv.backs, ["popup_keyevent_back"])
        self.assertEqual(drv.taps, [((560, 420), "season_to_expedition")])

    def test_flt_967e78e2ddf8_stamina_ratio_dollar_ocr_not_misclassified_as_commerce_popup(self) -> None:
        """回归 FLT-967e78e2ddf8：顶栏体力图标误识为 $50/360、$21/360 不得触发 CURRENCY_PRICE 消费弹窗踢回大厅。"""
        # 1) 纯函数验证：分数比值不命中货币价签，真实价签（含同屏并存）必须命中
        self.assertEqual(rec.find_strong_commerce_keywords("战斗 | $50/360 | 621,117,769 | 21,612"), [])
        self.assertEqual(rec.find_strong_commerce_keywords("战斗 | $21/360 | 远征队期限 | 我的通缉传单"), [])
        self.assertEqual(rec.find_strong_commerce_keywords("体力 $ 78 / 360 | ¥50/360"), [])
        self.assertIn("CURRENCY_PRICE", rec.find_strong_commerce_keywords("战斗 | $50/360 | ￥68"))
        self.assertIn("CURRENCY_PRICE", rec.find_strong_commerce_keywords("限时推荐 $19.99"))

        lobby_with_dollar_stamina = [
            _box("$78/360", 520, 34),
            _box("圣域", 380, 120),
            _box("光辉里程碑", 55, 160),
            _box("秘密商店", 55, 220),
            _box("战斗", 1212, 326),
            _box("活动", 55, 580),
            _box("商店", 1120, 640),
            _box("秘密‧狡免窟", 1180, 680),
        ]
        season_with_dollar_stamina = [
            _box("战斗", 95, 36),
            _box("$78/360", 520, 34),
            _box("-般", 126, 120),
            _box("赛季", 308, 120),
            _box("活动品", 480, 120),
            _box("暗影情报商人委托", 260, 260),
            _box("远征队", 708, 201),
            _box("降临", 800, 420),
            _box("暗影商会", 1120, 620),
        ]
        exp_map_with_dollar_stamina = [
            _box("战斗", 95, 36),
            _box("$50/360", 520, 34),
            _box("621,117,769", 760, 34),
            _box("21,612", 920, 34),
            _box("远征队期限", 1000, 80),
            _box("我的传单扫荡", 880, 600),
            _box("我的通缉传单", 1115, 665),
            _box("剩余9小时", 1080, 120),
        ]

        # 2) 各真实导航页含 $xx/360 时必须准确识别，forbidden_popup=False
        self.assertEqual(rec.classify_recovery_screen(lobby_with_dollar_stamina)["state"], "LOBBY")
        self.assertEqual(rec.classify_recovery_screen(season_with_dollar_stamina)["state"], "SEASON_LOBBY")
        cls_exp = rec.classify_recovery_screen(exp_map_with_dollar_stamina)
        self.assertEqual(cls_exp["state"], "EXPEDITION_MAP")
        self.assertFalse(cls_exp["forbidden_popup"])

        # 3) 完整导航链路 LOBBY -> tap_battle -> SEASON_LOBBY -> tap_expedition -> EXPEDITION_MAP，0 次误按 BACK
        drv = FakeRecoveryDriver(
            [
                lobby_with_dollar_stamina,
                season_with_dollar_stamina,
                exp_map_with_dollar_stamina,
            ]
        )
        res = self._make_runner(drv).recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv.backs, [])
        self.assertEqual(
            drv.taps,
            [((1212, 326), "lobby_to_battle"), ((708, 201), "season_to_expedition")],
        )

        # 4) 远征主地图虽含 $50/360，但若叠加真实促销价签 ￥68，仍必须强制拦截为 LOGIN_POPUP + forbidden_popup=True
        exp_with_real_promo = exp_map_with_dollar_stamina + [_box("￥68", 640, 480)]
        cls_promo = rec.classify_recovery_screen(exp_with_real_promo)
        self.assertEqual(cls_promo["state"], "LOGIN_POPUP")
        self.assertTrue(cls_promo["forbidden_popup"])
        self.assertTrue(cls_promo["strong_popup"])

    def test_flt_967e78e2ddf8_transition_frames_on_battle_and_expedition_paths_no_back_loop(self) -> None:
        """回归 FLT-967e78e2ddf8：LOBBY->BATTLE/SEASON 与 SEASON->EXPEDITION 含活动/限时/奖励词过渡帧不得被 BACK 踢回大厅。"""
        # 1) 战斗菜单顶栏 OCR 为「-般」「赛季」「活动品」+ 限时/奖励文案 -> 识别为 BATTLE_MENU，非弹窗
        battle_dash_general = [
            _box("战斗", 95, 36),
            _box("-般", 126, 120),
            _box("赛季", 308, 120),
            _box("活动品", 480, 120),
            _box("剩余10小时", 640, 260),
            _box("累积奖励", 640, 320),
        ]
        self.assertEqual(rec.classify_recovery_screen(battle_dash_general)["state"], "BATTLE_MENU")

        # 2) 赛季大厅半渲染帧（仅含「暗影商会」与「活动品」，无远征队/降临）-> 与分类器锚点一致判 SEASON_LOBBY
        partial_season = [
            _box("战斗", 95, 36),
            _box("-般", 126, 120),
            _box("赛季", 308, 120),
            _box("活动品", 480, 120),
            _box("暗影商会", 1120, 620),
        ]
        self.assertEqual(rec.classify_recovery_screen(partial_season)["state"], "SEASON_LOBBY")

        # 3) 完整链路含弱过渡帧：
        #    LOBBY -> tap_battle -> 弱过渡帧(活动/商店/限时奖励) -> wait_transition(0 BACK) -> BATTLE_MENU(-般)
        #    -> tap_season -> SEASON_LOBBY -> tap_expedition -> 弱过渡帧(活动/奖励) -> wait_transition(0 BACK) -> EXPEDITION_MAP(我的传单扫荡)
        lobby_frame = [
            _box("秘密商店", 55, 220),
            _box("圣域", 380, 120),
            _box("战斗", 1212, 326),
        ]
        weak_fade_after_battle = [
            _box("活动", 55, 580),
            _box("商店", 1120, 640),
            _box("剩余10小时", 640, 260),
            _box("限时奖励", 640, 320),
        ]
        season_frame = [
            _box("暗影商会", 1120, 620),
            _box("远征队", 708, 201),
            _box("活动品", 480, 120),
            _box("星座考验", 420, 320),
        ]
        weak_fade_after_expedition = [
            _box("活动", 480, 120),
            _box("限时", 640, 260),
            _box("奖励", 640, 320),
        ]
        exp_map_sweep_only = [
            _box("我的传单扫荡", 880, 600),
            _box("首领攻略", 1115, 595),
        ]

        drv = FakeRecoveryDriver(
            [
                lobby_frame,
                weak_fade_after_battle,
                battle_dash_general,
                season_frame,
                weak_fade_after_expedition,
                exp_map_sweep_only,
            ]
        )
        res = self._make_runner(drv).recover(target="expedition_map")
        self.assertTrue(res["ok"], f"expected recovery success, got {res}")
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(drv.backs, [])
        wait_trans = [e for e in res["action_log"] if e["action"] == "wait_transition"]
        self.assertEqual(len(wait_trans), 2)
        self.assertEqual(
            [lbl for _, lbl in drv.taps],
            ["lobby_to_battle", "battle_to_season", "season_to_expedition"],
        )

        # 4) 持续 2 帧以上的弱弹窗（非单帧过渡）第 2 帧必须立刻 BACK 关闭，绝不死等
        drv_sticky = FakeRecoveryDriver(
            [
                lobby_frame,
                weak_fade_after_battle,
                weak_fade_after_battle,
                season_frame,
                exp_map_sweep_only,
            ]
        )
        res_sticky = self._make_runner(drv_sticky).recover(target="expedition_map")
        self.assertTrue(res_sticky["ok"])
        self.assertEqual(drv_sticky.backs, ["popup_keyevent_back"])

        # 5) 刚点战斗后若弹出真实强促销弹窗（成长礼包 ￥68），严禁延迟等待，必须立刻 BACK 关闭
        strong_promo = [_box("成长礼包", 640, 280), _box("￥68", 640, 460)]
        drv_strong = FakeRecoveryDriver(
            [
                lobby_frame,
                strong_promo,
                season_frame,
                exp_map_sweep_only,
            ]
        )
        res_strong = self._make_runner(drv_strong).recover(target="expedition_map")
        self.assertTrue(res_strong["ok"])
        self.assertEqual([e for e in res_strong["action_log"] if e["action"] == "wait_transition"], [])
        self.assertEqual(drv_strong.backs, ["popup_keyevent_back"])

    def test_redteam_p1_periodic_price_tags_blocked_while_stamina_ratios_exempted(self) -> None:
        """红队 P1-1 回归：周期/限购价签全量拦截（含 check_tap_safety），顶栏体力分数噪声全量豁免。"""
        periodic_prices = [
            "$4.99/30天",
            "￥30/30天",
            "30元/30天",
            "US$4.99/30天",
            "NT$150/30日",
            "USD 4.99/30 days",
            "CNY 30/30天",
            "￥68/1次",
            "68元特权",
        ]
        exp_anchors = [_box("我的通缉传单", 1115, 665), _box("远征队期限", 1000, 80)]
        for tag in periodic_prices:
            self.assertIn("CURRENCY_PRICE", rec.find_strong_commerce_keywords(tag), f"strong miss: {tag!r}")
            self.assertIn("CURRENCY_PRICE", rec.find_forbidden_keywords(tag), f"forbidden miss: {tag!r}")
            cls = rec.classify_recovery_screen(exp_anchors + [_box(tag, 640, 480)])
            self.assertEqual(cls["state"], "LOGIN_POPUP", f"tag={tag!r} got={cls['state']}")
            self.assertTrue(cls["forbidden_popup"], f"tag={tag!r} forbidden_popup=False")
            self.assertTrue(cls["strong_popup"], f"tag={tag!r} strong_popup=False")
            ok_tap, hits = rec.check_tap_safety([_box(tag, 640, 480)], (640, 480), label="btn", current_state="LOGIN_POPUP")
            self.assertFalse(ok_tap, f"check_tap_safety must block {tag!r}")
            self.assertIn("CURRENCY_PRICE", hits, f"check_tap_safety hits missing CURRENCY_PRICE for {tag!r}")

        stamina_noises = [
            "$50/360",
            "$78/360",
            "$120/360",
            "$50 / 360",
            "￥50/360",
            "€50/360",
            "$360/360",
            "$1250/360",
        ]
        for noise in stamina_noises:
            self.assertEqual(rec.find_strong_commerce_keywords(f"战斗 | {noise} | 21,612"), [], f"false positive: {noise!r}")
            cls = rec.classify_recovery_screen(exp_anchors + [_box(noise, 520, 34)])
            self.assertEqual(cls["state"], "EXPEDITION_MAP", f"noise={noise!r} got={cls['state']}")
            self.assertFalse(cls["forbidden_popup"], f"noise={noise!r} forbidden_popup=True")

    def test_redteam_p1_secret_shop_interior_blocked_and_exited_via_back(self) -> None:
        """红队 P1-2 回归：秘密商店内页（秘密商店+天空石+立即更新，无购买词）必须判 LOGIN_POPUP(forbidden_popup=True) 并按 BACK 退出。"""
        secret_shop_interior = [
            _box("秘密商店", 180, 40),
            _box("天空石", 850, 620),
            _box("立即更新", 220, 620),
        ]
        cls = rec.classify_recovery_screen(secret_shop_interior)
        self.assertEqual(cls["state"], "LOGIN_POPUP")
        self.assertTrue(cls["forbidden_popup"])
        self.assertIsNone(cls["close_xy"])

        real_lobby = [
            _box("秘密商店", 55, 220),
            _box("圣域", 380, 120),
            _box("光辉里程碑", 55, 160),
            _box("战斗", 1212, 326),
        ]
        drv = FakeRecoveryDriver([secret_shop_interior, real_lobby])
        res = self._make_runner(drv).recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(res["final_state"], "LOBBY")
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.backs, ["popup_keyevent_back"])

    def test_redteam_p2_boss_guide_requires_expedition_co_keyword(self) -> None:
        """红队 P2-1 回归：降临首领攻略页仅含「首领攻略」不得误判为 EXPEDITION_MAP，与远征专属词共现才判 EXPEDITION_MAP。"""
        advent_boss_guide = [
            _box("降临", 120, 40),
            _box("首领攻略", 640, 80),
            _box("1阶段", 300, 200),
            _box("免疫信息", 900, 400),
        ]
        cls_advent = rec.classify_recovery_screen(advent_boss_guide)
        self.assertNotEqual(cls_advent["state"], "EXPEDITION_MAP")

        expedition_boss_guide = [
            _box("远征队", 180, 40),
            _box("首领攻略", 1115, 595),
        ]
        cls_exp = rec.classify_recovery_screen(expedition_boss_guide)
        self.assertEqual(cls_exp["state"], "EXPEDITION_MAP")


if __name__ == "__main__":
    unittest.main()
