#!/usr/bin/env python3
"""《第七史诗》重登/异常自愈状态机离线单元测试（零真机/零 ADB/零 MuMu/零硬编码路径）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import ssl
import sys
import tempfile
import unittest
import urllib.error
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

    # ------------------------------------------------------------------
    # v1.16.0: 轻量连通性探针 & 3 分钟断线守候 + 连通秒冷重启重登单测
    # ------------------------------------------------------------------

    def test_probe_connectivity_success_and_405_fallback_to_get(self) -> None:
        """探针收到 200/302/403 均判定 online=True；HEAD 返回 405 时自动回退极小字节 GET。"""

        class _FakeResp:
            def __init__(self, status: int, body: bytes = b"ok") -> None:
                self.status = status
                self._body = body
                self.read_sizes: list[int] = []
                self.closed = False

            def getcode(self) -> int:
                return self.status

            def read(self, n: int = -1) -> bytes:
                self.read_sizes.append(n)
                return self._body[:n] if n >= 0 else self._body

            def close(self) -> None:
                self.closed = True

        # 1) 200 / 302 / 403 全部 online=True
        for code in (200, 302, 403):
            seen_methods: list[str] = []

            class _StatusOpener:
                def __init__(self, st: int) -> None:
                    self._st = st

                def open(self, req: Any, timeout: float = 0.0) -> Any:
                    seen_methods.append(req.get_method())
                    self.timeout = timeout
                    if self._st >= 300:
                        raise urllib.error.HTTPError(req.full_url, self._st, "status", {}, None)
                    return _FakeResp(self._st)

            with mock.patch.dict(os.environ, {}, clear=True):
                res = rec.probe_connectivity(
                    probe_url="https://example.test/ping",
                    probe_timeout_s=5.0,
                    opener_factory=lambda _p, _ctx, st=code: _StatusOpener(st),
                )
            self.assertTrue(res["online"], f"code={code} should be online: {res}")
            self.assertEqual(res["status_code"], code)
            self.assertEqual(res["method"], "HEAD")
            self.assertEqual(res["error"], "")
            self.assertEqual(seen_methods, ["HEAD"])

        # 2) HEAD 返回 405 -> 自动回退 GET + Range 读取 <= 64 字节
        get_resp = _FakeResp(200, b"x" * 128)
        calls: list[tuple[str, str]] = []

        class _Fallback405Opener:
            def open(self, req: Any, timeout: float = 0.0) -> Any:
                _ = timeout
                calls.append((req.get_method(), req.get_header("Range") or ""))
                if req.get_method() == "HEAD":
                    raise urllib.error.HTTPError(req.full_url, 405, "Method Not Allowed", {}, None)
                return get_resp

        with mock.patch.dict(os.environ, {}, clear=True):
            res_405 = rec.probe_connectivity(
                probe_url="https://example.test/no-head",
                opener_factory=lambda _p, _ctx: _Fallback405Opener(),
            )
        self.assertTrue(res_405["online"])
        self.assertEqual(res_405["method"], "GET")
        self.assertEqual(res_405["status_code"], 200)
        self.assertEqual(calls, [("HEAD", ""), ("GET", "bytes=0-63")])
        self.assertEqual(get_resp.read_sizes, [64])
        self.assertTrue(get_resp.closed)

    def test_probe_connectivity_failures_ssl_timeout_5xx_sanitized(self) -> None:
        """SSLError / TimeoutError / URLError / 5xx 均判定 online=False 且错误摘要自动脱敏。"""
        fake_prefixed_key = "sk-" + "testsecretkey1234567890"
        cases: list[tuple[str, Exception, int | None]] = [
            ("ssl", ssl.SSLError("EOF occurred in violation of protocol token=secret_abc_123456"), None),
            ("timeout", TimeoutError("timed out connecting via https://alice:topsecret@proxy.example.test:8080"), None),
            ("urlerr", urllib.error.URLError(f"connection refused api_key={fake_prefixed_key}"), None),
            ("http502", urllib.error.HTTPError("https://example.test/", 502, "Bad Gateway", {}, None), 502),
            ("http503", urllib.error.HTTPError("https://example.test/", 503, "Service Unavailable", {}, None), 503),
        ]
        for label, exc_obj, expected_code in cases:
            with self.subTest(case=label):
                class _ErrOpener:
                    def __init__(self, err: Exception) -> None:
                        self._err = err

                    def open(self, req: Any, timeout: float = 0.0) -> Any:
                        _ = (req, timeout)
                        raise self._err

                with mock.patch.dict(os.environ, {}, clear=True):
                    res = rec.probe_connectivity(
                        probe_url="https://example.test/",
                        opener_factory=lambda _p, _ctx, e=exc_obj: _ErrOpener(e),
                    )
                self.assertFalse(res["online"])
                self.assertEqual(res["status_code"], expected_code)
                self.assertTrue(bool(res["error"]))
                self.assertNotIn("secret_abc_123456", res["error"])
                self.assertNotIn("topsecret", res["error"])
                self.assertNotIn(fake_prefixed_key, res["error"])

    def test_probe_connectivity_rejects_invalid_scheme_and_resolves_proxy_priority(self) -> None:
        """非法 URL scheme 必须拒绝；代理优先级严格遵循 proxy_url > E7_PROXY_URL > HTTPS_PROXY/HTTP_PROXY > 直连。"""
        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.test/resource",
            "javascript:alert(1)",
            "https://",
            "not-a-url",
        ):
            with self.assertRaises(ValueError, msg=f"must reject {bad_url!r}"):
                rec.probe_connectivity(probe_url=bad_url)
            with mock.patch.dict(os.environ, {"E7_CONNECTIVITY_PROBE_URL": bad_url}, clear=True):
                with self.assertRaises(ValueError, msg=f"must reject env URL {bad_url!r}"):
                    rec.resolve_probe_url(None)

        with self.assertRaises(ValueError):
            rec.resolve_proxy_url("file:///tmp/proxy")

        captured_proxies: list[dict[str, str]] = []

        class _OkResp:
            status = 200

            def getcode(self) -> int:
                return 200

            def close(self) -> None:
                pass

        class _CaptureOpener:
            def open(self, req: Any, timeout: float = 0.0) -> Any:
                _ = (req, timeout)
                return _OkResp()

        def _factory(proxies: dict[str, str], _ctx: Any) -> Any:
            captured_proxies.append(dict(proxies))
            return _CaptureOpener()

        # 1) 无任何代理变量 -> 直连 ({})
        with mock.patch.dict(os.environ, {}, clear=True):
            res_direct = rec.probe_connectivity(opener_factory=_factory)
        self.assertTrue(res_direct["online"])
        self.assertFalse(res_direct["proxy_used"])
        self.assertEqual(res_direct["url"], rec.DEFAULT_CONNECTIVITY_PROBE_URL)
        self.assertEqual(captured_proxies[-1], {})

        # 2) 仅设 HTTPS_PROXY -> 走 HTTPS_PROXY
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://https-proxy.example.test:8080"}, clear=True):
            res_https_env = rec.probe_connectivity(opener_factory=_factory)
        self.assertTrue(res_https_env["proxy_used"])
        self.assertEqual(
            captured_proxies[-1],
            {
                "http": "http://https-proxy.example.test:8080",
                "https": "http://https-proxy.example.test:8080",
            },
        )

        # 3) E7_PROXY_URL 覆盖 HTTPS_PROXY
        with mock.patch.dict(
            os.environ,
            {
                "HTTPS_PROXY": "http://https-proxy.example.test:8080",
                "E7_PROXY_URL": "http://e7-proxy.example.test:8888",
            },
            clear=True,
        ):
            res_e7_env = rec.probe_connectivity(opener_factory=_factory)
        self.assertTrue(res_e7_env["proxy_used"])
        self.assertEqual(captured_proxies[-1]["https"], "http://e7-proxy.example.test:8888")

        # 4) 显式 proxy_url 参数覆盖 E7_PROXY_URL
        with mock.patch.dict(
            os.environ,
            {"E7_PROXY_URL": "http://e7-proxy.example.test:8888"},
            clear=True,
        ):
            res_arg = rec.probe_connectivity(
                proxy_url="http://arg-proxy.example.test:9090",
                opener_factory=_factory,
            )
        self.assertTrue(res_arg["proxy_used"])
        self.assertEqual(captured_proxies[-1]["https"], "http://arg-proxy.example.test:9090")

    def test_dry_run_wait_reconnect_zero_sleep_zero_probe_zero_side_effects(self) -> None:
        """dry-run 开启 --wait-reconnect 时严格 0 sleep、0 联网探测、0 点击/冷重启，仅在策略与计划中声明。"""
        drv = FakeRecoveryDriver([[_box("无法连接至版本服务器")]])
        sleep_calls: list[float] = []
        probe_calls: list[int] = []

        def _forbid_probe() -> dict[str, Any]:
            probe_calls.append(1)
            raise AssertionError("dry-run must never invoke probe_fn")

        runner = rec.E7RecoveryRunner(
            drv,
            dry_run=True,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=20,
            probe_url="https://example.test/health",
            proxy_url="http://user:pass@proxy.example.test:8080",
            probe_fn=_forbid_probe,
            sleep_fn=lambda dt: sleep_calls.append(dt),
            fault_dir=self.fault_dir,
        )
        res = runner.recover(target="expedition_map")
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(sleep_calls, [])
        self.assertEqual(probe_calls, [])
        self.assertEqual(drv.snaps, 0)
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.force_stops, [])
        self.assertEqual(drv.launches, [])
        self.assertEqual(res["reconnect_probes_total"], 0)
        self.assertTrue(res["safety_policy"]["wait_reconnect"])
        self.assertTrue(res["safety_policy"]["zero_network_probe_in_dry_run"])
        self.assertEqual(res["safety_policy"]["reconnect_interval_s"], 180.0)
        self.assertEqual(res["safety_policy"]["max_reconnect_wait_s"], 3600.0)
        self.assertEqual(res["safety_policy"]["max_reconnect_probes"], 20)
        self.assertTrue(res["safety_policy"]["proxy_configured"])
        self.assertNotIn("user:pass", json.dumps(res, ensure_ascii=False))
        self.assertIn("180s", res["plan"]["step_4"])

    def test_wait_reconnect_third_180s_probe_online_immediately_cold_restarts_and_reaches_target(self) -> None:
        """冷重启后仍断联 -> 每 180s 探测一次 -> 第 3 次报通立刻冷重启上线直达 expedition_map 且 0 故障单。"""
        now = [0.0]
        sleeps: list[float] = []

        def _fake_sleep(dt: float) -> None:
            sleeps.append(float(dt))
            now[0] += float(dt)

        probe_seq = [
            {"online": False, "status_code": None, "error": "SSLError: EOF"},
            {"online": False, "status_code": 502, "error": "HTTP 502: Bad Gateway"},
            {"online": True, "status_code": 200, "error": ""},
        ]
        probe_idx = [0]

        def _fake_probe() -> dict[str, Any]:
            i = probe_idx[0]
            probe_idx[0] += 1
            return probe_seq[min(i, len(probe_seq) - 1)]

        ver_err = [_box("无法连接至版本服务器"), _box("网络连接失败")]
        title = [_box("轻触屏幕开始")]
        lobby = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        battle = [_box("赛季", 308, 120), _box("一般", 126, 120)]
        season = [_box("暗影商会", 1120, 620), _box("远征队", 708, 201)]
        exp_map = [_box("我的通缉传单", 1115, 665), _box("远征队期限", 1000, 80)]

        # Step 1: ver_err -> 冷重启 #1
        # Step 2: 仍 ver_err -> 进入 180s 连线检测 -> 第 3 次报通 -> 立刻冷重启 #2
        # Step 3..7: title -> lobby -> battle -> season -> exp_map
        drv = FakeRecoveryDriver([ver_err, ver_err, title, lobby, battle, season, exp_map])
        progress_lines: list[str] = []
        runner = rec.E7RecoveryRunner(
            drv,
            dry_run=False,
            max_cold_restarts=1,
            cold_restart_wait_s=0.0,
            post_launch_wait_s=0.0,
            step_wait_s=0.0,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=20,
            probe_fn=_fake_probe,
            sleep_fn=_fake_sleep,
            clock_fn=lambda: now[0],
            progress_cb=progress_lines.append,
            fault_dir=self.fault_dir,
        )
        res = runner.recover(target="expedition_map")
        self.assertTrue(res["ok"], f"expected ok, got {res}")
        self.assertEqual(res["status"], "RECOVERED")
        self.assertEqual(res["final_state"], "EXPEDITION_MAP")
        self.assertEqual(sleeps, [180.0, 180.0, 180.0])
        self.assertEqual(res["reconnect_probes_total"], 3)
        self.assertEqual(res["reconnect_wait_elapsed_s"], 540.0)
        self.assertEqual(res["online_relogin_cycles_used"], 1)
        self.assertEqual(len(res["reconnect_probe_log"]), 3)
        self.assertFalse(res["reconnect_probe_log"][0]["online"])
        self.assertFalse(res["reconnect_probe_log"][1]["online"])
        self.assertTrue(res["reconnect_probe_log"][2]["online"])
        self.assertEqual(res["reconnect_probe_log"][2]["status_code"], 200)
        self.assertEqual(len(drv.force_stops), 2)
        self.assertEqual(len(drv.launches), 2)
        self.assertEqual(res["cold_restarts_used"], 2)
        self.assertIsNone(res["fault_record"])
        self.assertEqual(ft.list_faults(fault_dir=self.fault_dir), [])
        self.assertTrue(any("已连通" in line for line in progress_lines))
        self.assertIn("连线探针轨迹", res["audit_markdown"])

    def test_wait_reconnect_max_probes_timeout_fails_closed_and_records_fault(self) -> None:
        """超过 max_reconnect_probes 上限立刻 Fail-Closed 返回 RECONNECT_WATCH_TIMEOUT 并写脱敏故障单。"""
        now = [0.0]
        sleeps: list[float] = []

        def _fake_sleep(dt: float) -> None:
            sleeps.append(float(dt))
            now[0] += float(dt)

        ver_err = [_box("无法连接至版本服务器"), _box("网络连接失败")]
        drv = FakeRecoveryDriver([ver_err, ver_err])
        runner = rec.E7RecoveryRunner(
            drv,
            dry_run=False,
            max_cold_restarts=1,
            cold_restart_wait_s=0.0,
            post_launch_wait_s=0.0,
            step_wait_s=0.0,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=3,
            probe_fn=lambda: {
                "online": False,
                "status_code": None,
                "error": "TimeoutError: proxy https://u:mysecret@proxy.example.test:8080 failed token=abc123456789",
            },
            sleep_fn=_fake_sleep,
            clock_fn=lambda: now[0],
            fault_dir=self.fault_dir,
        )
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "RECONNECT_WATCH_TIMEOUT")
        self.assertEqual(res["reconnect_probes_total"], 3)
        self.assertEqual(sleeps, [180.0, 180.0, 180.0])
        self.assertEqual(len(drv.force_stops), 1)
        self.assertIsNotNone(res["fault_record"])
        assert res["fault_record"] is not None
        self.assertEqual(res["fault_record"]["error_code"], "RECONNECT_WATCH_TIMEOUT")

        faults = ft.list_faults(status="OPEN", fault_dir=self.fault_dir)
        self.assertEqual(len(faults), 1)
        fault_rec = faults[0]
        self.assertEqual(fault_rec["error_code"], "RECONNECT_WATCH_TIMEOUT")
        tail_json = json.dumps(fault_rec["tap_log_tail"], ensure_ascii=False)
        self.assertIn("reconnect_probe_log", tail_json)
        self.assertNotIn("mysecret", tail_json)
        self.assertNotIn("abc123456789", tail_json)
        probe_entries = [x for x in fault_rec["tap_log_tail"] if isinstance(x, dict) and x.get("action") == "reconnect_probe_log"]
        self.assertEqual(len(probe_entries), 1)
        self.assertEqual(len(probe_entries[0]["probes"]), 3)

    def test_wait_reconnect_max_wait_s_and_online_relogin_cycle_cap_prevent_infinite_loop(self) -> None:
        """双重防死循环上限：(1) max_reconnect_wait_s 总时长上限；(2) 探针报通后重登连续失败 max_online_relogin_cycles=2 熔断。"""
        # 子例 A：总守候时长上限 300s（180s + 120s = 300s 立即熔断）
        now_a = [0.0]
        sleeps_a: list[float] = []

        def _sleep_a(dt: float) -> None:
            sleeps_a.append(float(dt))
            now_a[0] += float(dt)

        watch = rec.wait_for_connectivity(
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=300.0,
            max_reconnect_probes=20,
            probe_fn=lambda: {"online": False, "status_code": 503, "error": "HTTP 503"},
            sleep_fn=_sleep_a,
            clock_fn=lambda: now_a[0],
        )
        self.assertFalse(watch["online"])
        self.assertEqual(watch["reason"], "MAX_RECONNECT_WAIT_EXCEEDED")
        self.assertEqual(watch["probes_run"], 2)
        self.assertEqual(sleeps_a, [180.0, 120.0])

        # 子例 B：探针每次都报通，但游戏冷重启后仍持续 code:301 -> 达 max_online_relogin_cycles=2 立即熔断写单
        now_b = [0.0]

        def _sleep_b(dt: float) -> None:
            now_b[0] += float(dt)

        ver_err = [_box("无法连接至版本服务器"), _box("code : 301")]
        drv_b = FakeRecoveryDriver([ver_err] * 10)
        runner_b = rec.E7RecoveryRunner(
            drv_b,
            dry_run=False,
            max_cold_restarts=1,
            cold_restart_wait_s=0.0,
            post_launch_wait_s=0.0,
            step_wait_s=0.0,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=20,
            max_online_relogin_cycles=2,
            probe_fn=lambda: {"online": True, "status_code": 200, "error": ""},
            sleep_fn=_sleep_b,
            clock_fn=lambda: now_b[0],
            fault_dir=self.fault_dir,
        )
        res_b = runner_b.recover(target="expedition_map")
        self.assertFalse(res_b["ok"])
        self.assertEqual(res_b["error_code"], "RECONNECT_WATCH_TIMEOUT")
        self.assertEqual(res_b["online_relogin_cycles_used"], 2)
        # 1 次初始冷重启 + 2 次连通后立即冷重启 = 3 次，随后第 3 轮触发上限立即停手
        self.assertEqual(len(drv_b.force_stops), 3)
        self.assertEqual(res_b["cold_restarts_used"], 3)
        self.assertEqual(res_b["reconnect_probes_total"], 2)
        self.assertIsNotNone(res_b["fault_record"])

    def test_wait_reconnect_rejects_bool_and_negative_parameters(self) -> None:
        """严拒 bool、负数、0 探针次数与 NaN/Inf 等非法连线守候参数。"""
        bad_kwargs_list: list[dict[str, Any]] = [
            {"reconnect_interval_s": True},
            {"reconnect_interval_s": False},
            {"reconnect_interval_s": -1.0},
            {"reconnect_interval_s": float("nan")},
            {"max_reconnect_wait_s": True},
            {"max_reconnect_wait_s": -10.0},
            {"max_reconnect_wait_s": float("inf")},
            {"max_reconnect_probes": True},
            {"max_reconnect_probes": False},
            {"max_reconnect_probes": 0},
            {"max_reconnect_probes": -3},
            {"max_reconnect_probes": 2.5},
            {"probe_timeout_s": True},
            {"probe_timeout_s": 0.0},
            {"probe_timeout_s": -1.0},
            {"max_online_relogin_cycles": True},
            {"max_online_relogin_cycles": 0},
        ]
        for kw in bad_kwargs_list:
            with self.subTest(kw=kw):
                with self.assertRaises(ValueError):
                    rec.E7RecoveryRunner(dry_run=True, wait_reconnect=True, **kw)

        with self.assertRaises(ValueError):
            rec.wait_for_connectivity(reconnect_interval_s=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            rec.wait_for_connectivity(max_reconnect_probes=0)

    def test_cli_recover_wait_reconnect_dry_run_flags_and_no_proxy_leak(self) -> None:
        """recover CLI 正确解析全部 --wait-reconnect 新参数并支持 --dry-run --json-out 零副作用冒烟。"""
        parser = rec.build_parser()
        args = parser.parse_args(
            [
                "recover",
                "--target",
                "expedition_map",
                "--dry-run",
                "--wait-reconnect",
                "--reconnect-interval-s",
                "120",
                "--max-reconnect-wait-s",
                "1800",
                "--max-reconnect-probes",
                "10",
                "--probe-url",
                "https://example.test/status",
                "--proxy-url",
                "http://secret_user:secret_pwd@proxy.example.test:8080",
                "--json-out",
            ]
        )
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = rec.run_cli(args)
        self.assertEqual(rc, 0)
        raw_out = buf.getvalue()
        self.assertNotIn("secret_pwd", raw_out)
        data = json.loads(raw_out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["mode"], "dry_run")
        self.assertTrue(data["safety_policy"]["wait_reconnect"])
        self.assertEqual(data["safety_policy"]["reconnect_interval_s"], 120.0)
        self.assertEqual(data["safety_policy"]["max_reconnect_wait_s"], 1800.0)
        self.assertEqual(data["safety_policy"]["max_reconnect_probes"], 10)
        self.assertTrue(data["safety_policy"]["proxy_configured"])

    # ------------------------------------------------------------------
    # v1.16.0 红队清零回归单测（P0 凭据全路径脱敏 / P1 407&408&URL校验&双界步数 / P2 纵深防御）
    # ------------------------------------------------------------------

    def test_redteam_p0_proxy_credential_sanitization_all_schemes_and_cli_error_paths(self) -> None:
        """P0 回归：含 @ 密码、socks5://、无 scheme 代理凭据在 sanitize_text、异常与 CLI 错误输出中零泄漏。"""
        raw_samples = [
            ("http://alice:p@ss@word@proxy.example.test:8080/path", "p@ss@word"),
            ("socks5://bob:s3cr@t99@proxy.example.test:1080", "s3cr@t99"),
            ("charlie:topsecret42@proxy.example.test:8080", "topsecret42"),
            ("dave:p@ssword88@proxy.example.test:8080", "p@ssword88"),
        ]
        for raw_val, secret in raw_samples:
            with self.subTest(raw_val=raw_val):
                s1 = ft.sanitize_text(f"proxy failed: {raw_val}")
                s2 = rec._sanitize_probe_text(f"proxy failed: {raw_val}")
                self.assertNotIn(secret, s1)
                self.assertNotIn(secret, s2)
                self.assertIn("[REDACTED]@", s1)
                self.assertIn("[REDACTED]@", s2)

        # CLI 非法 socks5:// 含 @ 密码与无 scheme 含密码均不得在 JSON / stderr / audit_log 中泄漏密码
        parser = rec.build_parser()
        for bad_proxy, secret in (
            ("socks5://alice:p@ss@word@proxy.example.test:1080", "p@ss@word"),
            ("bob:plainsecret99@proxy.example.test:8080", "plainsecret99"),
        ):
            with self.subTest(bad_proxy=bad_proxy):
                with tempfile.TemporaryDirectory() as tmp_dir:
                    audit_path = os.path.join(tmp_dir, "err_audit.json")
                    args_json = parser.parse_args(
                        [
                            "recover",
                            "--dry-run",
                            "--wait-reconnect",
                            "--proxy-url",
                            bad_proxy,
                            "--audit-log",
                            audit_path,
                            "--json-out",
                        ]
                    )
                    buf_json = io.StringIO()
                    with redirect_stdout(buf_json):
                        rc_json = rec.run_cli(args_json)
                    self.assertEqual(rc_json, 1)
                    out_json = buf_json.getvalue()
                    self.assertNotIn(secret, out_json)
                    self.assertIn("[REDACTED]@", out_json)
                    with open(audit_path, "r", encoding="utf-8") as fh:
                        disk_txt = fh.read()
                    self.assertNotIn(secret, disk_txt)

                    args_txt = parser.parse_args(
                        ["recover", "--dry-run", "--wait-reconnect", "--proxy-url", bad_proxy]
                    )
                    err_buf = io.StringIO()
                    with mock.patch("sys.stderr", err_buf):
                        rc_txt = rec.run_cli(args_txt)
                    self.assertEqual(rc_txt, 1)
                    self.assertNotIn(secret, err_buf.getvalue())

    def test_redteam_p1_probe_407_408_offline_and_url_proxy_hardening(self) -> None:
        """P1-2 回归：HTTP 407/408 判离线；CRLF/空白/超界端口拒收；HTTPS_PROXY=host:port 自动补 http://。"""
        # 1) HTTP 407 / 408 均判 online=False（HEAD 与 405->GET 两条路均验证）
        for code, reason in ((407, "Proxy Authentication Required"), (408, "Request Timeout")):
            with self.subTest(http_code=code):
                class _ErrCodeOpener:
                    def __init__(self, st: int, rsn: str) -> None:
                        self._st = st
                        self._rsn = rsn

                    def open(self, req: Any, timeout: float = 0.0) -> Any:
                        _ = timeout
                        raise urllib.error.HTTPError(req.full_url, self._st, self._rsn, {}, None)

                with mock.patch.dict(os.environ, {}, clear=True):
                    res = rec.probe_connectivity(
                        probe_url="https://example.test/",
                        opener_factory=lambda _p, _ctx, c=code, r=reason: _ErrCodeOpener(c, r),
                    )
                self.assertFalse(res["online"])
                self.assertEqual(res["status_code"], code)
                self.assertIn(str(code), res["error"])

        # 2) CRLF / 控制字符 / 内部空白 / 非法端口全拒收
        bad_urls = [
            "https://example.test/\r\nX-Injected: 1",
            "https://example.test/\r\n",
            "https://example.test/with space",
            "https://example.test:0/",
            "https://example.test:65536/",
            "https://example.test:notaport/",
        ]
        for bad in bad_urls:
            with self.subTest(bad_probe_url=bad):
                with self.assertRaises(ValueError):
                    rec.resolve_probe_url(bad)
            with self.subTest(bad_proxy_url=bad):
                with self.assertRaises(ValueError):
                    rec.resolve_proxy_url(bad)

        # 3) HTTPS_PROXY=host:port 与 user:pass@host:port 自动补 http://，非法冒号前缀拒收
        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "proxy.example.test:8080"}, clear=True):
            self.assertEqual(rec.resolve_proxy_url(None), "http://proxy.example.test:8080")

        with mock.patch.dict(os.environ, {"HTTPS_PROXY": "alice:p@ss@proxy.example.test:8080"}, clear=True):
            self.assertEqual(rec.resolve_proxy_url(None), "http://alice:p@ss@proxy.example.test:8080")

        for bad_env_proxy in (
            "file:/etc/passwd",
            "javascript:alert(1)",
            "ftp:proxy.example.test:21",
            "socks5:proxy.example.test:1080",
            "socks4:proxy.example.test:1080",
            "proxy.example.test:70000",
            "proxy.example.test:0",
        ):
            with self.subTest(bad_env_proxy=bad_env_proxy):
                with mock.patch.dict(os.environ, {"HTTPS_PROXY": bad_env_proxy}, clear=True):
                    with self.assertRaises(ValueError):
                        rec.resolve_proxy_url(None)

    def test_redteam_p1_dual_step_budget_and_nav_mid_disconnect_wait_reconnect(self) -> None:
        """P1-4 回归：两轮冷重启各 15 帧黑屏不撞 MAX_STEPS_EXCEEDED；导航途中再次断线仍交由 wait_reconnect 托管。"""
        now = [0.0]

        def _sleep(dt: float) -> None:
            now[0] += float(dt)

        ver_err = [_box("无法连接至版本服务器"), _box("网络连接失败")]
        black: list[dict[str, Any]] = []
        title = [_box("轻触屏幕开始")]
        lobby = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        battle = [_box("赛季", 308, 120), _box("一般", 126, 120)]
        season = [_box("暗影商会", 1120, 620), _box("远征队", 708, 201)]
        exp_map = [_box("我的通缉传单", 1115, 665), _box("远征队期限", 1000, 80)]

        # 1) 两轮冷重启各 15 帧黑屏（总步数 1 + 15 + 1 + 15 + 5 = 37 > max_steps=25），单轮均 <= 25，必须成功
        frames_two_boots = (
            [ver_err]
            + [black] * 15
            + [ver_err]
            + [black] * 15
            + [title, lobby, battle, season, exp_map]
        )
        drv1 = FakeRecoveryDriver(frames_two_boots)
        runner1 = rec.E7RecoveryRunner(
            drv1,
            dry_run=False,
            max_steps=25,
            boot_unknown_streak=20,
            max_cold_restarts=1,
            cold_restart_wait_s=0.0,
            post_launch_wait_s=0.0,
            step_wait_s=0.0,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=10,
            probe_fn=lambda: {"online": True, "status_code": 200, "error": ""},
            sleep_fn=_sleep,
            clock_fn=lambda: now[0],
            fault_dir=self.fault_dir,
        )
        res1 = runner1.recover(target="expedition_map")
        self.assertTrue(res1["ok"], f"expected recovery success across 2x15 black frames, got {res1}")
        self.assertEqual(res1["final_state"], "EXPEDITION_MAP")
        self.assertGreater(res1["steps_taken"], 25)
        self.assertEqual(res1["online_relogin_cycles_used"], 1)

        # 2) 冷重启后进大厅导航途中再遇 NETWORK_RETRY_POPUP 耗尽重试 -> 必须交由 wait_reconnect 而非误报 NETWORK_RETRY_EXHAUSTED
        net_popup = [_box("网络连接异常", 640, 320), _box("点击重试", 640, 480)]
        frames_nav_drop = [
            ver_err,        # 冷重启 #1
            lobby,          # 进入大厅（Branch G 重置 restarted_for_network=False）
            net_popup,      # 导航途中重试 1/2
            net_popup,      # 导航途中重试 2/2
            net_popup,      # 重试耗尽 -> 必须进 wait_reconnect -> 探针报通 -> 冷重启 #2
            title,
            lobby,
            battle,
            season,
            exp_map,
        ]
        probe_calls: list[int] = []
        drv2 = FakeRecoveryDriver(frames_nav_drop)
        runner2 = rec.E7RecoveryRunner(
            drv2,
            dry_run=False,
            max_tap_retries=2,
            max_cold_restarts=1,
            cold_restart_wait_s=0.0,
            post_launch_wait_s=0.0,
            step_wait_s=0.0,
            wait_reconnect=True,
            reconnect_interval_s=180.0,
            max_reconnect_wait_s=3600.0,
            max_reconnect_probes=5,
            probe_fn=lambda: probe_calls.append(1) or {"online": True, "status_code": 200, "error": ""},
            sleep_fn=_sleep,
            clock_fn=lambda: now[0],
            fault_dir=self.fault_dir,
        )
        res2 = runner2.recover(target="expedition_map")
        self.assertTrue(res2["ok"], f"nav mid-disconnect must recover via wait_reconnect, got {res2}")
        self.assertEqual(len(probe_calls), 1)
        self.assertEqual(res2["online_relogin_cycles_used"], 1)
        self.assertEqual(len(drv2.force_stops), 2)

    def test_redteam_p2_record_failure_fault_dry_run_defense_in_depth(self) -> None:
        """P2-8 回归：dry_run=True 下即使直接调用 _record_failure_fault 也必须返回 None 且 0 落盘。"""
        runner = rec.E7RecoveryRunner(dry_run=True, record_faults=True, fault_dir=self.fault_dir)
        rec_out = runner._record_failure_fault(
            error_code="RECONNECT_WATCH_TIMEOUT",
            message="should not write in dry_run",
            page_state="VERSION_SERVER_ERROR",
            ocr_snippet="",
            action_log=[],
            target="lobby",
        )
        self.assertIsNone(rec_out)
        self.assertFalse(os.path.exists(self.fault_dir))

    # =========================================================================
    # v1.17.0: 可选 weicoz-local-ai-suite 失败现场只读视觉诊断附注回归单测
    # =========================================================================

    def test_local_ai_diag_disabled_by_default_zero_calls_on_failure(self) -> None:
        """默认关闭 local_ai_diag 时，即使有现场截图且触发 UNKNOWN_SCREEN_TIMEOUT 也严格 0 调用。"""
        shot = os.path.join(self._tmp.name, "unknown_scene.png")
        with open(shot, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

        class _ShotDriver(FakeRecoveryDriver):
            def snap(self) -> Any:
                base = super().snap()
                base["image_path"] = shot
                return base

        called: list[Any] = []
        drv = _ShotDriver([[]] * 6)
        runner = self._make_runner(
            drv,
            max_unknown_streak=3,
            max_steps=6,
            diagnose_fn=lambda *a, **kw: called.append((a, kw)) or {"ok": True},
        )
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "UNKNOWN_SCREEN_TIMEOUT")
        self.assertEqual(called, [])
        self.assertIsNotNone(res["fault_record"])
        self.assertNotIn("local_ai_diag", res["fault_record"])

    def test_local_ai_diag_dry_run_flag_zero_calls_and_policy_visible(self) -> None:
        """--dry-run --local-ai-diag 严格 0 调用且在 safety_policy 中明示仅附注参考。"""
        called: list[int] = []
        parser = rec.build_parser()
        args = parser.parse_args(["recover", "--target", "expedition_map", "--dry-run", "--local-ai-diag", "--json-out"])
        buf = io.StringIO()
        with mock.patch("local_ai_diag.diagnose_unknown_screen", side_effect=lambda *a, **kw: called.append(1)):
            with redirect_stdout(buf):
                rc = rec.run_cli(args)
        self.assertEqual(rc, 0)
        self.assertEqual(called, [])
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "dry_run")
        self.assertTrue(payload["safety_policy"]["local_ai_diag"])
        self.assertTrue(payload["safety_policy"]["local_ai_diag_advisory_only"])
        self.assertTrue(payload["safety_policy"]["zero_local_ai_call_in_dry_run"])

    def test_local_ai_diag_enabled_writes_sanitized_annotation_without_driving_clicks(self) -> None:
        """开启 --local-ai-diag 在 UNKNOWN_SCREEN_TIMEOUT 失败写单时写入控件/坐标与归因附注，绝不驱动点击。"""
        shot = os.path.join(self._tmp.name, "unknown_popup.png")
        with open(shot, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

        class _ShotDriver(FakeRecoveryDriver):
            def snap(self) -> Any:
                base = super().snap()
                base["image_path"] = shot
                return base

        priv_ip = ".".join(["192", "168", "10", "55"])
        diag_calls: list[dict[str, Any]] = []

        def _fake_diag(image_path: str, context_hint: str, enabled: bool = False, timeout_s: float = 8.0) -> dict[str, Any]:
            diag_calls.append(
                {"image_path": image_path, "context_hint": context_hint, "enabled": enabled, "timeout_s": timeout_s}
            )
            return {
                "schema_version": "1.0.0",
                "ok": True,
                "status": "ok",
                "called": True,
                "advisory_only": True,
                "transport": "cli",
                "elements_total": 1,
                "elements": [{"id": 0, "type": "button", "content": f"关闭 {priv_ip}", "center": [1120, 88]}],
                "locate": {"target": "关闭", "center": [1120, 88]},
                "attribution": {"category": "popup_overlay", "confidence": 0.94, "model": "d3-mini"},
            }

        drv = _ShotDriver([[]] * 6)
        runner = self._make_runner(
            drv,
            max_unknown_streak=3,
            max_steps=6,
            local_ai_diag=True,
            local_ai_timeout_s=5.0,
            diagnose_fn=_fake_diag,
        )
        res = runner.recover(target="expedition_map")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "UNKNOWN_SCREEN_TIMEOUT")
        self.assertEqual(len(diag_calls), 1)
        self.assertEqual(diag_calls[0]["image_path"], shot)
        self.assertTrue(diag_calls[0]["enabled"])
        self.assertEqual(diag_calls[0]["timeout_s"], 5.0)
        # 绝不把小模型坐标用于实机点击
        self.assertEqual(drv.taps, [])
        self.assertEqual(res["actions_executed"], 0)

        fault = res["fault_record"]
        self.assertIsNotNone(fault)
        self.assertIn("local_ai_diag", fault)
        self.assertEqual(fault["local_ai_diag"]["attribution"]["category"], "popup_overlay")
        self.assertEqual(fault["local_ai_diag"]["elements"][0]["center"], [1120, 88])
        self.assertNotIn(priv_ip, json.dumps(fault, ensure_ascii=False))
        self.assertIn("--local-ai-diag", fault["repro_cmd"])
        self.assertIn("可选本地视觉诊断附注", res["audit_markdown"])
        self.assertIn("category=popup_overlay", res["audit_markdown"])

    def test_local_ai_diag_max_steps_degraded_or_hook_error_never_blocks_fault_write(self) -> None:
        """步数耗尽时即使本地诊断抛异常或退出码 3 降级，仍正常 Fail-Closed 写单且不崩溃；成功路径 0 调用。"""
        shot = os.path.join(self._tmp.name, "max_steps.png")
        with open(shot, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

        class _ShotDriver(FakeRecoveryDriver):
            def snap(self) -> Any:
                base = super().snap()
                base["image_path"] = shot
                return base

        # 1) MAX_STEPS_EXCEEDED 且诊断钩子异常 -> 优雅降级仍写单
        lobby_boxes = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        drv_fail = _ShotDriver([lobby_boxes] * 4)

        def _boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("simulated local gateway boom")

        runner_fail = self._make_runner(
            drv_fail,
            max_steps=2,
            local_ai_diag=True,
            diagnose_fn=_boom,
        )
        res_fail = runner_fail.recover(target="expedition_map")
        self.assertFalse(res_fail["ok"])
        self.assertEqual(res_fail["error_code"], "MAX_STEPS_EXCEEDED")
        self.assertIsNotNone(res_fail["fault_record"])
        self.assertEqual(res_fail["fault_record"]["local_ai_diag"]["status"], "degraded")

        # 2) 成功恢复路径：即使开启 local_ai_diag 也严格 0 调用
        ok_calls: list[int] = []
        drv_ok = _ShotDriver([lobby_boxes])
        runner_ok = self._make_runner(
            drv_ok,
            local_ai_diag=True,
            diagnose_fn=lambda *a, **kw: ok_calls.append(1) or {"ok": True},
        )
        res_ok = runner_ok.recover(target="lobby")
        self.assertTrue(res_ok["ok"])
        self.assertEqual(ok_calls, [])

    def test_redteam_p1_4_and_p2_4_diag_non_json_never_blocks_fault_write_and_doc_v120(self) -> None:
        """红队回归（P1-4/P2-4）：诊断钩子返回非 JSON/advisory_only=False 或反引号/\\r 均不阻断故障单落盘，且 docstring 同步 v1.2.0。"""
        from pathlib import Path

        self.assertIn("v1.2.0", rec.__doc__ or "")

        shot = os.path.join(self._tmp.name, "non_json_diag.png")
        with open(shot, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

        class _ShotDriver(FakeRecoveryDriver):
            def snap(self) -> Any:
                base = super().snap()
                base["image_path"] = shot
                return base

        drv = _ShotDriver([[]] * 5)
        runner = self._make_runner(
            drv,
            max_unknown_streak=3,
            max_steps=5,
            local_ai_diag=True,
            diagnose_fn=lambda *_a, **_kw: {
                "status": "ok`bad`\r\n",
                "advisory_only": False,
                "path_obj": Path("x/y.png"),
                "raw_set": {"k1", "k2"},
                "attribution": {"category": "ui_drift`inj`\r", "confidence": 0.8},
            },
        )
        res = runner.recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertIsNotNone(res["fault_record"])
        self.assertTrue(res["fault_record"]["local_ai_diag"]["advisory_only"])
        diag_md_lines = [ln for ln in res["audit_markdown"].splitlines() if "可选本地视觉诊断附注" in ln]
        self.assertEqual(len(diag_md_lines), 1)
        self.assertNotIn("\r", diag_md_lines[0])
        self.assertNotIn("`bad`", diag_md_lines[0])
        self.assertNotIn("`inj`", diag_md_lines[0])

    # =========================================================================
    # 2026-12-11 真实故障单回归：FLT-f1e5291e7272 / FLT-1b3b553d8789 / BACK 早停 / 指纹去重 / GBK
    # =========================================================================

    def test_flt_f1e5291e7272_launcher_ocr_and_foreground_probe_recovery_and_limit(self) -> None:
        """回归 FLT-f1e5291e7272：安卓/MuMu 桌面（含 Play商店）绝不误判 LOGIN_POPUP 死按 BACK；支持前台包名探针与拉起上限 Fail-Closed。"""
        real_launcher_boxes = [
            _box(t, 120 + (i % 4) * 260, 120 + (i // 4) * 140)
            for i, t in enumerate(
                [
                    "21:46",
                    "10",
                    "热血江湖：归来丨再赴少年，再赴江湖",
                    "每日新发现",
                    "游戏中心",
                    "Play商店",
                    "通讯录",
                    "神火大陆",
                    "灵妖动",
                    "新三国：荣耀再起",
                    "公测开启下载抽大额京东卡！",
                    "饼干人联盟",
                    "大航海时代",
                    "Play 游戏",
                    "第七史诗",
                ]
            )
        ]

        # 1) 纯 OCR 兜底（无前台探针）必须识别为 APP_NOT_IN_FOREGROUND，绝不误判为 LOGIN_POPUP
        cls_ocr = rec.classify_recovery_screen(real_launcher_boxes)
        self.assertEqual(cls_ocr["state"], "APP_NOT_IN_FOREGROUND")
        self.assertEqual(cls_ocr["action_hint"], "launch_app")

        # 2) 状态机完整回放：纯 OCR 桌面 -> 受控拉起游戏 -> 黑屏加载 -> 标题页 -> 大厅（0 次 BACK、0 次误点）
        lobby_boxes = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        drv_recover = FakeRecoveryDriver(
            [
                real_launcher_boxes,
                [],
                [_box("轻触屏幕开始")],
                lobby_boxes,
            ]
        )
        res_ok = self._make_runner(drv_recover, max_app_launches=2).recover(target="lobby")
        self.assertTrue(res_ok["ok"], f"expected recovery from launcher OCR, got {res_ok}")
        self.assertEqual(res_ok["final_state"], "LOBBY")
        self.assertEqual(res_ok["app_launches_used"], 1)
        self.assertEqual(drv_recover.launches, [rec.DEFAULT_ANDROID_PACKAGE])
        self.assertEqual(drv_recover.backs, [])
        self.assertEqual(drv_recover.force_stops, [])

        # 3) 前台包名探针解析与异常安全降级
        self.assertEqual(
            rec.parse_foreground_package(
                "  mCurrentFocus=Window{def u0 com.mumu.launcher/.Launcher}\n"
                "  mFocusedApp=ActivityRecord{abc u0 com.mumu.launcher/.Launcher t1}\n"
            ),
            "com.mumu.launcher",
        )
        # 瞬态 systemui 覆盖时回退 mFocusedApp，避免误判游戏退出
        self.assertEqual(
            rec.parse_foreground_package(
                "  mCurrentFocus=Window{111 u0 com.android.systemui/com.android.systemui.VolumeDialog}\n"
                "  mFocusedApp=ActivityRecord{222 u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity t9}\n"
            ),
            "com.stove.epic7.google",
        )
        self.assertIsNone(rec.parse_foreground_package("mCurrentFocus=null\nerror: device offline"))

        stub_fast = _StubFastDriver()
        stub_fast.exec = lambda _cmd: (_ for _ in ()).throw(RuntimeError("adb offline"))  # type: ignore[method-assign]
        live = rec.LiveRecoveryDriver(fast_driver=stub_fast, sleep_fn=lambda _s: None)  # type: ignore[arg-type]
        self.assertIsNone(live.get_foreground_package())

        # 前台探针抛异常时必须安全降级，绝不阻断正常游戏内恢复
        drv_degraded = FakeRecoveryDriver([[_box("网络连接异常"), _box("点击重试", 640, 480)], lobby_boxes])
        res_degraded = self._make_runner(
            drv_degraded,
            foreground_pkg_fn=lambda: (_ for _ in ()).throw(RuntimeError("probe timeout")),
        ).recover(target="lobby")
        self.assertTrue(res_degraded["ok"])
        self.assertEqual(res_degraded["final_state"], "LOBBY")

        # 4) 前台包名确认非目标游戏（即使 OCR 为空或竖屏 RESOLUTION_MISMATCH）-> 受控拉起后恢复
        fg_seq = iter(["com.android.launcher3", rec.DEFAULT_ANDROID_PACKAGE])

        class _PortraitOnLauncherDriver(FakeRecoveryDriver):
            def ocr_boxes(self, img: Any = None, crop: tuple[int, int, int, int] | None = None) -> list[dict[str, Any]]:
                if isinstance(img, dict) and img.get("idx") == 0:
                    raise rec.RecoverySafetyError("RESOLUTION_MISMATCH", "720x1280 portrait on launcher")
                return super().ocr_boxes(img, crop)

        drv_fg = _PortraitOnLauncherDriver([[], lobby_boxes])
        res_fg = self._make_runner(
            drv_fg,
            foreground_pkg_fn=lambda: next(fg_seq, rec.DEFAULT_ANDROID_PACKAGE),
        ).recover(target="lobby")
        self.assertTrue(res_fg["ok"])
        self.assertEqual(res_fg["app_launches_used"], 1)
        self.assertEqual(drv_fg.launches, [rec.DEFAULT_ANDROID_PACKAGE])

        # 5) 闪退死循环：连续命中 APP_NOT_IN_FOREGROUND 达到 max_app_launches 上限立即 Fail-Closed 并写单
        drv_loop = FakeRecoveryDriver([real_launcher_boxes] * 10)
        res_limit = self._make_runner(
            drv_loop,
            max_app_launches=2,
            max_steps=20,
            foreground_pkg_fn=lambda: "com.mumu.launcher",
        ).recover(target="expedition_map")
        self.assertFalse(res_limit["ok"])
        self.assertEqual(res_limit["error_code"], "APP_LAUNCH_LIMIT_EXCEEDED")
        self.assertEqual(res_limit["final_state"], "APP_NOT_IN_FOREGROUND")
        self.assertEqual(res_limit["app_launches_used"], 2)
        self.assertEqual(len(drv_loop.launches), 2)
        self.assertEqual(drv_loop.backs, [])
        self.assertEqual(drv_loop.taps, [])
        self.assertIsNotNone(res_limit["fault_record"])
        self.assertEqual(res_limit["fault_record"]["error_code"], "APP_LAUNCH_LIMIT_EXCEEDED")

    def test_flt_1b3b553d8789_app_update_required_fail_closed_under_wait_reconnect_and_no_false_positives(self) -> None:
        """回归 FLT-1b3b553d8789：客户端强制更新弹窗在 --wait-reconnect 下立即 Fail-Closed（0 探针/0 冷重启/0 点击/0 BACK）且零误伤。"""
        real_update_boxes = [
            _box("应用程序更新通知", 640, 260),
            _box("有新的应用程序更新,", 640, 340),
            _box("点击跳转至商店。", 640, 390),
            _box("点击重试", 642, 539),
            _box("App:1.0.1030 R:0 T:0 M:0'S:0 HK", 180, 690),
        ]

        # 1) 简中 / 繁中 / 英文客户端强更弹窗全覆盖
        for sample in (
            real_update_boxes,
            [_box("應用程式更新通知"), _box("有新的應用程式更新"), _box("點擊跳轉至商店"), _box("點擊重試")],
            [_box("App Update Notice"), _box("A new version of the app is available."), _box("Go to Store")],
            [_box("Update Required"), _box("Go to Store")],
        ):
            with self.subTest(sample=[b["text"] for b in sample]):
                cls = rec.classify_recovery_screen(sample)
                self.assertEqual(cls["state"], "APP_UPDATE_REQUIRED")
                self.assertEqual(cls["error_code"], "APP_UPDATE_REQUIRED")
                self.assertEqual(cls["action_hint"], "fail_closed_app_update_required")

        # 2) 开启 --wait-reconnect 回放真实 FLT-1b3b553d8789：第 1 步立即 Fail-Closed，0 探针/0 冷重启/0 点击/0 BACK
        probe_calls: list[int] = []
        drv = FakeRecoveryDriver([real_update_boxes] * 5)
        runner = self._make_runner(
            drv,
            wait_reconnect=True,
            max_tap_retries=2,
            max_cold_restarts=1,
            reconnect_interval_s=180.0,
            max_reconnect_probes=20,
            max_reconnect_wait_s=3600.0,
            probe_fn=lambda: probe_calls.append(1) or {"online": True, "status_code": 200, "error": ""},
        )
        res = runner.recover(target="expedition_map")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "APP_UPDATE_REQUIRED")
        self.assertEqual(res["final_state"], "APP_UPDATE_REQUIRED")
        self.assertEqual(res["steps_taken"], 1)
        self.assertEqual(res["actions_executed"], 0)
        self.assertEqual(res["cold_restarts_used"], 0)
        self.assertEqual(res["reconnect_probes_total"], 0)
        self.assertEqual(probe_calls, [])
        self.assertEqual(drv.taps, [])
        self.assertEqual(drv.backs, [])
        self.assertEqual(drv.force_stops, [])
        self.assertEqual(drv.launches, [])
        self.assertIsNotNone(res["fault_record"])
        self.assertEqual(res["fault_record"]["error_code"], "APP_UPDATE_REQUIRED")
        self.assertEqual(res["fault_record"]["severity"], "P0")

        # 3) 负例防误伤：普通网络重试、普通更新公告、促销前往商店、大厅常驻商店与版本服失败均不被误判
        non_update_cases = [
            ([_box("网络连接异常"), _box("点击重试", 640, 480)], "NETWORK_RETRY_POPUP"),
            ([_box("更新公告"), _box("今日不再显示", 220, 650), _box("关闭", 1150, 80)], "LOGIN_POPUP"),
            ([_box("限时礼包"), _box("前往商店", 640, 500), _box("￥68", 640, 420)], "LOGIN_POPUP"),
            ([_box("Special Pack"), _box("Update Sale"), _box("$4.99"), _box("Go to Store")], "LOGIN_POPUP"),
            (
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("商店", 110, 220), _box("公告", 220, 50), _box("战斗", 1210, 324)],
                "LOBBY",
            ),
            ([_box("无法连接至版本服务器"), _box("第七史诗"), _box("点击重试")], "VERSION_SERVER_ERROR"),
        ]
        for boxes, expected in non_update_cases:
            with self.subTest(expected=expected, texts=[b["text"] for b in boxes]):
                cls = rec.classify_recovery_screen(boxes)
                self.assertEqual(cls["state"], expected)

    def test_login_popup_back_stagnation_early_stop_and_multi_popup_still_passes(self) -> None:
        """连续无进展 LOGIN_POPUP + BACK 早停护栏（忽略时钟跳变，避免白耗 35 步），同时不误拦正常多连弹窗。"""
        # 1) 卡死弹窗（无关闭按钮，仅状态栏时间从 21:46 跳到 21:51）在 max_steps=35 下必须在第 5 步早停
        stuck_frames = [
            [_box(f"21:{46 + i}", 60, 20), _box("未知促销页", 640, 260), _box("限时礼包", 640, 420)]
            for i in range(10)
        ]
        drv_stuck = FakeRecoveryDriver(stuck_frames)
        res_stuck = self._make_runner(
            drv_stuck,
            max_steps=35,
            max_popup_back_stagnation=4,
        ).recover(target="lobby")
        self.assertFalse(res_stuck["ok"])
        self.assertEqual(res_stuck["error_code"], "POPUP_DISMISS_STALLED")
        self.assertEqual(res_stuck["final_state"], "LOGIN_POPUP")
        self.assertEqual(res_stuck["steps_taken"], 5)
        self.assertEqual(len(drv_stuck.backs), 4)
        self.assertIsNotNone(res_stuck["fault_record"])
        self.assertEqual(res_stuck["fault_record"]["error_code"], "POPUP_DISMISS_STALLED")

        # 2) 连续 6 张不同内容的登录弹窗（均无安全关闭/确认按钮，全部走 BACK）-> 必须全部安全按 BACK 消掉并到达大厅，绝不误停
        diff_popups = [
            [_box("维护公告", 640, 260), _box("服务器将于明日进行定期维护说明", 640, 380), _box("今日不再显示", 220, 650)],
            [_box("每日签到", 640, 260), _box("累计登录七日解锁丰厚好礼", 640, 380), _box("今日不再显示", 220, 650)],
            [_box("成长礼包", 640, 260), _box("新手限时特惠组合包上架", 640, 380), _box("立即购买", 640, 520)],
            [_box("支线故事活动", 640, 260), _box("全新英雄召唤概率提升预告", 640, 380), _box("今日不再显示", 220, 650)],
            [_box("世界竞技场新赛季", 640, 260), _box("段位结算头像框与皮肤奖励", 640, 380), _box("今日不再显示", 220, 650)],
            [_box("更新公告", 640, 260), _box("平衡性调整与专属装备说明", 640, 380), _box("今日不再显示", 220, 650)],
        ]
        lobby = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        drv_multi = FakeRecoveryDriver(diff_popups + [lobby])
        res_multi = self._make_runner(drv_multi, max_steps=12, max_popup_back_stagnation=4).recover(target="lobby")
        self.assertTrue(res_multi["ok"], f"multi distinct popups should succeed, got {res_multi}")
        self.assertEqual(res_multi["final_state"], "LOBBY")
        self.assertEqual(len(drv_multi.backs), 6)

    def test_version_server_error_variants_dedup_into_single_fault_ticket(self) -> None:
        """同根因 VERSION_SERVER_ERROR 在不同 OCR 噪点、HK/SG 节点后缀与 target 下必须归并到同一故障单并累加 count。"""
        variant_runs = [
            ("guild_war", [_box("无法连接至版本服务器"), _box("第士7史诗"), _box("App:1.0.1030 R:0 T:0 M:0 S:0 SG")]),
            ("lobby", [_box("无法连接至版本服务器"), _box("点击重试"), _box("App:1.0.1030 R:0 T:0 M:0 S:0 SG")]),
            ("lobby", [_box("无法连接至版本服务器"), _box("第士7史诗"), _box("App:1.0.1030 R:0 T:0 M:0 S:0 HK")]),
        ]
        fps: list[str] = []
        counts: list[int] = []
        for target_name, err_frame in variant_runs:
            drv = FakeRecoveryDriver([err_frame, err_frame])
            res = self._make_runner(drv, max_cold_restarts=1).recover(target=target_name)
            self.assertFalse(res["ok"])
            self.assertEqual(res["error_code"], "NETWORK_UNREACHABLE_AFTER_RESTART")
            self.assertIsNotNone(res["fault_record"])
            fps.append(res["fault_record"]["fingerprint"])
            counts.append(res["fault_record"]["count"])

        self.assertEqual(len(set(fps)), 1, f"fingerprints split across variants: {fps}")
        self.assertEqual(counts, [1, 2, 3])
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 1)

    def test_recover_cli_subprocess_gbk_console_no_encoding_error(self) -> None:
        """Windows GBK 控制台（PYTHONUTF8=0 PYTHONIOENCODING=gbk）执行 recover dry-run 的 JSON 与文本输出均零编码报错。"""
        import subprocess

        script_path = os.path.join(_SCRIPT_DIR, "e7_recovery.py")
        env = dict(os.environ)
        env["PYTHONUTF8"] = "0"
        env["PYTHONIOENCODING"] = "gbk"

        proc_json = subprocess.run(
            [sys.executable, script_path, "recover", "--target", "lobby", "--dry-run", "--json-out"],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc_json.returncode, 0, f"stderr={proc_json.stderr!r}")
        payload = json.loads(proc_json.stdout.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["mode"], "dry_run")
        self.assertTrue(payload["safety_policy"]["launcher_detection_enabled"])
        self.assertTrue(payload["safety_policy"]["fail_closed_on_app_update_required"])

        proc_txt = subprocess.run(
            [sys.executable, script_path, "recover", "--target", "expedition_map", "--dry-run"],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc_txt.returncode, 0, f"stderr={proc_txt.stderr!r}")
        self.assertIn("[recover] mode=dry_run", proc_txt.stdout.decode("utf-8"))

        # 同时验证严格 GBK 流（不可 reconfigure 时）输出含生僻字/特殊符号的恢复结果零 UnicodeEncodeError
        raw_buf = io.BytesIO()
        gbk_stream = io.TextIOWrapper(raw_buf, encoding="gbk", errors="strict")
        parser = rec.build_parser()
        args = parser.parse_args(["recover", "--target", "lobby", "--dry-run", "--json-out"])
        with redirect_stdout(gbk_stream):
            rc = rec.run_cli(args)
        gbk_stream.flush()
        self.assertEqual(rc, 0)
        strict_payload = json.loads(raw_buf.getvalue().decode("gbk"))
        self.assertTrue(strict_payload["ok"])

    # =========================================================================
    # 红队审查回归：P1-1 / P1-2 / P1-3 / P1-4 / P2-2 全量反例验证
    # =========================================================================

    def test_redteam_p1_1_launcher_ocr_no_false_positive_and_no_substring_double_count(self) -> None:
        """红队 P1-1 回归：前台已证实游戏在前台跳过 OCR 桌面兜底；消除 Google Play/Google 子串双计与游戏内强锚点误杀。"""
        fg_game = {"foreground_package": rec.DEFAULT_ANDROID_PACKAGE, "target_package": rec.DEFAULT_ANDROID_PACKAGE}

        # 1) 红队 3 个实测反例（带 fg=游戏 与 不带 fg 均不得误判为 APP_NOT_IN_FOREGROUND）
        counterexamples = [
            ([_box("已登录 Google Play"), _box("轻触屏幕开始")], "TITLE_SCREEN"),
            ([_box("Google Play"), _box("圣域", 380, 120), _box("战斗", 1210, 324)], "LOBBY"),
            (
                [
                    _box("第七史诗 12/11 维护公告"),
                    _box("维护结束后请在应用商店更新"),
                    _box("今日不再显示", 220, 650),
                    _box("关闭", 1150, 80),
                ],
                "LOGIN_POPUP",
            ),
        ]
        for boxes, expected in counterexamples:
            for finfo in (None, fg_game):
                with self.subTest(expected=expected, has_fg=finfo is not None, texts=[b["text"] for b in boxes]):
                    cls = rec.classify_recovery_screen(boxes, frame_info=finfo)
                    self.assertEqual(cls["state"], expected)

        # 2) 单框 "Google Play" 与 子串双框 ["Google Play", "Google"] 绝不绕过多特征门槛
        self.assertNotEqual(rec.classify_recovery_screen([_box("Google Play")])["state"], "APP_NOT_IN_FOREGROUND")
        self.assertNotEqual(
            rec.classify_recovery_screen([_box("Google Play"), _box("Google")])["state"],
            "APP_NOT_IN_FOREGROUND",
        )

        # 3) foreground_package == target_package 已证实在游戏内时，直接跳过纯 OCR 桌面兜底
        cls_fg_skip = rec.classify_recovery_screen(
            [_box("Play商店"), _box("游戏中心"), _box("第七史诗")],
            frame_info=fg_game,
        )
        self.assertNotEqual(cls_fg_skip["state"], "APP_NOT_IN_FOREGROUND")

    def test_redteam_p1_2_parse_foreground_package_excludes_systemui_and_multi_stack_priority(self) -> None:
        """红队 P1-2 回归：永不返回 com.android.systemui，且多栈严格按 topResumedActivity > mFocusedApp > mCurrentFocus > mResumedActivity。"""
        # 1) 仅剩 systemui 瞬态聚焦 + mFocusedApp=null -> 必须返回 None，绝不触发 APP_NOT_IN_FOREGROUND
        only_sysui = (
            "  mCurrentFocus=Window{111 u0 com.android.systemui/com.android.systemui.VolumeDialog}\n"
            "  mFocusedApp=null\n"
        )
        self.assertIsNone(rec.parse_foreground_package(only_sysui))

        # classify_recovery_screen 收到 systemui 也必须忽略，不得误判桌面
        lobby = [_box("圣域", 380, 120), _box("战斗", 1210, 324)]
        self.assertEqual(
            rec.classify_recovery_screen(
                lobby,
                frame_info={"foreground_package": "com.android.systemui", "target_package": rec.DEFAULT_ANDROID_PACKAGE},
            )["state"],
            "LOBBY",
        )
        drv = FakeRecoveryDriver([lobby])
        res = self._make_runner(drv, foreground_pkg_fn=lambda: "com.android.systemui").recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(drv.launches, [])

        # 2) Android 12/13 多栈：后台 launcher 的 mResumedActivity 排在 topResumedActivity 之前，仍必须返回 topResumedActivity
        multi_stack = (
            "  mResumedActivity: ActivityRecord{aaa u0 com.mumu.launcher/.Launcher t1}\n"
            "  mCurrentFocus=Window{bbb u0 com.android.vending/com.android.vending.AssetBrowserActivity}\n"
            "  mFocusedApp=ActivityRecord{ccc u0 com.example.other/.Main t2}\n"
            "  topResumedActivity=ActivityRecord{ddd u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity t9}\n"
        )
        self.assertEqual(rec.parse_foreground_package(multi_stack), "com.stove.epic7.google")

        # 3) 无 topResumedActivity 时 mFocusedApp 优先于 mCurrentFocus 与 mResumedActivity
        no_top = (
            "  mResumedActivity: ActivityRecord{aaa u0 com.mumu.launcher/.Launcher t1}\n"
            "  mCurrentFocus=Window{bbb u0 com.android.launcher3/.Launcher}\n"
            "  mFocusedApp=ActivityRecord{ccc u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity t9}\n"
        )
        self.assertEqual(rec.parse_foreground_package(no_top), "com.stove.epic7.google")

        # 4) 无 topResumedActivity & mFocusedApp 时非 systemui 的 mCurrentFocus 优先于 mResumedActivity
        only_focus_and_resumed = (
            "  mResumedActivity: ActivityRecord{aaa u0 com.mumu.launcher/.Launcher t1}\n"
            "  mCurrentFocus=Window{bbb u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity}\n"
        )
        self.assertEqual(rec.parse_foreground_package(only_focus_and_resumed), "com.stove.epic7.google")

    def test_redteam_p1_3_app_update_required_counter_evidence_and_tightened_cues(self) -> None:
        """红队 P1-3 回归：3 个常规公告/活动反例不得误判 APP_UPDATE_REQUIRED，真实客户端强更弹窗仍 100% 稳定命中。"""
        counterexamples = [
            [_box("更新公告"), _box("维护后请前往商店更新最新版本"), _box("今日不再显示", 220, 650), _box("关闭", 1150, 80)],
            [_box("活动更新通知"), _box("支线奖励已刷新"), _box("点击跳转至商店"), _box("今日不再显示", 220, 650), _box("关闭", 1150, 80)],
            [_box("Update Event"), _box("New rewards available"), _box("Go to Store"), _box("Close", 1150, 80)],
        ]
        for boxes in counterexamples:
            with self.subTest(counterexample=[b["text"] for b in boxes]):
                cls = rec.classify_recovery_screen(boxes)
                self.assertNotEqual(cls["state"], "APP_UPDATE_REQUIRED")
                self.assertEqual(cls["state"], "LOGIN_POPUP")

        # 真实 FLT-1b3b553d8789 与无反证客户端强更上下文仍稳定命中 APP_UPDATE_REQUIRED
        positives = [
            [
                _box("应用程序更新通知"),
                _box("有新的应用程序更新,"),
                _box("点击跳转至商店。"),
                _box("点击重试", 642, 539),
                _box("App:1.0.1030 R:0 T:0 M:0'S:0 HK"),
            ],
            [_box("客户端有新版本"), _box("请前往商店更新"), _box("点击重试")],
            [_box("New version available"), _box("Go to Store"), _box("Retry")],
        ]
        for boxes in positives:
            with self.subTest(positive=[b["text"] for b in boxes]):
                self.assertEqual(rec.classify_recovery_screen(boxes)["state"], "APP_UPDATE_REQUIRED")

    def test_redteam_p1_4_popup_back_stagnation_resists_fps_punctuation_order_and_ocr_jitter(self) -> None:
        """红队 P1-4 回归：FPS/倒计时/标点/框序/轻度 OCR 抖动下停滞护栏仍准确早停，空与极短集合安全边界成立。"""
        # 1) 同一停滞弹窗在每帧出现 FPS 跳动、时钟/倒计时变化、标点缺失、框序打乱与 1 字 OCR 抖动
        jitter_frames = [
            [_box("58 FPS", 40, 20), _box("21:46", 90, 20), _box("限时特惠礼包！"), _box("立即前往，仅剩 03:12:09"), _box("神秘商店促销活动说明详情")],
            [_box("神秘商店促销活动说明详情"), _box("限时特惠礼包"), _box("立即前往 仅剩 03:12:05"), _box("59FPS", 40, 20), _box("21:47", 90, 20)],
            [_box("60 FPS", 40, 20), _box("立即前往 仅剩 11 秒"), _box("神秘商店促销活动说明详清"), _box("限时特惠礼包！"), _box("21:47", 90, 20)],
            [_box("限时特惠礼包"), _box("58FPS", 40, 20), _box("神秘商店促销活动说明详情"), _box("立即前往，仅剩 9 秒"), _box("21:48", 90, 20)],
            [_box("神秘商店促销活动说明详情"), _box("60 FPS", 40, 20), _box("限时特惠礼包"), _box("立即前往 仅剩 7 秒"), _box("21:49", 90, 20)],
            [_box("59 FPS", 40, 20), _box("限时特惠礼包！"), _box("神秘商店促销活动说明详情"), _box("立即前往 仅剩 5 秒")],
        ]
        drv = FakeRecoveryDriver(jitter_frames)
        res = self._make_runner(drv, max_steps=35, max_popup_back_stagnation=4).recover(target="lobby")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error_code"], "POPUP_DISMISS_STALLED")
        self.assertEqual(res["steps_taken"], 5)
        self.assertEqual(len(drv.backs), 4)

        # 2) 空集合与极短集合边界安全
        self.assertFalse(rec._screen_signatures_similar(frozenset(), frozenset()))
        self.assertFalse(rec._screen_signatures_similar(frozenset({"通知"}), frozenset({"通知", "商店"})))
        self.assertTrue(rec._screen_signatures_similar(frozenset({"通知"}), frozenset({"通知"})))

    def test_redteam_p2_2_live_driver_fg_probe_fallback_timeout_and_filtered_commands(self) -> None:
        """红队 P2-2 回归：前台探针使用短超时轻量过滤命令，单命令异常/超时/仅 systemui 自动回退下一条备选命令。"""
        import time as _time

        # 1) 桩驱动：第 1 条命令抛异常 -> 第 2 条仅返回 systemui -> 第 3 条返回游戏包名
        seen_cmds: list[str] = []

        class _FlakyExecFast(_StubFastDriver):
            def exec(self, cmd: str) -> str:
                seen_cmds.append(cmd)
                if len(seen_cmds) == 1:
                    raise RuntimeError("transient shell error")
                if len(seen_cmds) == 2:
                    return "mCurrentFocus=Window{1 u0 com.android.systemui/com.android.systemui.VolumeDialog}\n"
                return "topResumedActivity=ActivityRecord{9 u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity t9}\n"

        live_flaky = rec.LiveRecoveryDriver(
            fast_driver=_FlakyExecFast(),  # type: ignore[arg-type]
            sleep_fn=lambda _s: None,
            fg_probe_timeout_s=0.5,
        )
        self.assertEqual(live_flaky.get_foreground_package(), "com.stove.epic7.google")
        self.assertEqual(len(seen_cmds), 3)
        self.assertTrue(all("grep -E" in c for c in seen_cmds))

        # 2) 桩驱动超时保护：第 1 条命令阻塞超时 -> 自动继续执行第 2 条命令并返回桌面包名
        calls_slow = [0]

        class _SlowFirstFast(_StubFastDriver):
            def exec(self, cmd: str) -> str:
                calls_slow[0] += 1
                if calls_slow[0] == 1:
                    _time.sleep(0.35)
                    return ""
                return "mFocusedApp=ActivityRecord{2 u0 com.mumu.launcher/.Launcher t1}\n"

        live_slow = rec.LiveRecoveryDriver(
            fast_driver=_SlowFirstFast(),  # type: ignore[arg-type]
            sleep_fn=lambda _s: None,
            fg_probe_timeout_s=0.05,
        )
        t0 = _time.monotonic()
        pkg = live_slow.get_foreground_package()
        elapsed = _time.monotonic() - t0
        self.assertEqual(pkg, "com.mumu.launcher")
        self.assertLess(elapsed, 0.30)

        # 3) 带 adb + serial 的驱动走 subprocess.run(timeout=...)，TimeoutExpired 自动回退下一条命令
        import subprocess

        class _RealLikeFast(_StubFastDriver):
            adb = "adb"
            serial = "127.0.0.1:16384"

        sub_calls: list[dict[str, Any]] = []

        def _fake_sub_run(cmd_list: list[str], **kwargs: Any) -> Any:
            sub_calls.append({"cmd": cmd_list, "timeout": kwargs.get("timeout")})
            if len(sub_calls) == 1:
                raise subprocess.TimeoutExpired(cmd=cmd_list, timeout=kwargs.get("timeout", 3.0))
            return mock.Mock(
                returncode=0,
                stdout="mFocusedApp=ActivityRecord{5 u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity t5}\n",
            )

        live_sub = rec.LiveRecoveryDriver(
            fast_driver=_RealLikeFast(),  # type: ignore[arg-type]
            sleep_fn=lambda _s: None,
            fg_probe_timeout_s=2.5,
        )
        with mock.patch("e7_recovery.subprocess.run", side_effect=_fake_sub_run):
            self.assertEqual(live_sub.get_foreground_package(), "com.stove.epic7.google")
        self.assertEqual(len(sub_calls), 2)
        self.assertEqual(sub_calls[0]["timeout"], 2.5)
        self.assertIn("grep -E", sub_calls[0]["cmd"][-1])


if __name__ == "__main__":
    unittest.main()
