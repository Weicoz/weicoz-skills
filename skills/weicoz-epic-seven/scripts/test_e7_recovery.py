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
                [_box("维护公告"), _box("不再显示", 230, 660)],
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
                ],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual(drv.taps, [((220, 660), "popup_safe_close")])
        self.assertNotIn((640, 520), [xy for xy, _ in drv.taps])

    def test_login_announcement_and_checkin_popups_dismissed_safely(self) -> None:
        drv = FakeRecoveryDriver(
            [
                [_box("更新公告"), _box("今日不再", 210, 650)],
                [_box("每日签到"), _box("领取", 640, 580)],
                [_box("秘密商店", 55, 220), _box("圣域", 380, 120), _box("战斗", 1210, 324)],
            ]
        )
        runner = self._make_runner(drv)
        res = runner.recover(target="lobby")
        self.assertTrue(res["ok"])
        self.assertEqual([xy for xy, _ in drv.taps], [(210, 650), (640, 580)])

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


if __name__ == "__main__":
    unittest.main()
