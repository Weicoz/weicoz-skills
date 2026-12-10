import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from okap_daily import (  # noqa: E402
    DEFAULT_WAIT_MCP_SEC,
    LOCAL_AI_EXIT_FALLBACK,
    LOCAL_AI_EXIT_UNCONFIGURED,
    XINGCI_TAB_FALLBACK_POS,
    LocalAiSuiteClient,
    build_big_month_card_recovery_snippet,
    build_parser,
    build_scan_xingci_snippet,
    configure_commission_file,
    detect_copyright_modal_block,
    is_big_month_card_timeout,
    is_stage_allowed,
    launch_stack,
    match_emulator_processes,
    match_stages_in_texts,
    parse_emulator_process_patterns,
    redact_secrets,
    run_daily_with_recovery,
    run_locate,
    run_scan_xingci,
)


class _FakeMcpClient:
    def __init__(self, responses: list[dict], token: str = "mcp-secret-bearer-token-xyz") -> None:
        self._responses = list(responses)
        self._token = token
        self.submitted_snippets: list[str] = []
        self.watched_run_ids: list[str] = []

    @property
    def _secrets(self) -> tuple[str, ...]:
        return (self._token,)

    def run_code_async(self, source: str) -> dict:
        self.submitted_snippets.append(source)
        run_id = f"run-{len(self.submitted_snippets)}"
        return {"run_id": run_id, "state": "running"}

    def watch(self, run_id: str, timeout_sec: int = 900, poll_interval: float = 5.0) -> dict:
        self.watched_run_ids.append(run_id)
        if not self._responses:
            raise AssertionError("Unexpected extra MCP watch call")
        resp = dict(self._responses.pop(0))
        resp.setdefault("run_id", run_id)
        return resp

    def run_code_wait(self, source: str, timeout_sec: int = 60, poll_interval: float = 1.0) -> dict:
        started = self.run_code_async(source)
        return self.watch(started["run_id"], timeout_sec=timeout_sec, poll_interval=poll_interval)


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def sleep(self, sec: float) -> None:
        self.now += float(sec)


class _FakeOcrBox:
    def __init__(self, x: float, y: float, name: str, width: float = 0.0, height: float = 0.0) -> None:
        self.x = x
        self.y = y
        self.name = name
        self.width = width
        self.height = height


class _FakeInteraction:
    def __init__(self) -> None:
        self.activated = 0

    def activate(self) -> None:
        self.activated += 1


class _FakeExecutor:
    def __init__(self) -> None:
        self.interaction = _FakeInteraction()


class _FakeDailyTask:
    def __init__(self, frames: list[list[_FakeOcrBox]], clock: _FakeClock, start_on_main: bool = True) -> None:
        self._frames = list(frames)
        self._clock = clock
        self._on_main = start_on_main
        self.executor = _FakeExecutor()
        self.clicks: list[tuple[int, int]] = []
        self.keys: list[str] = []
        self.sleeps: list[float] = []
        self.frame_calls = 0

    def ui_page_appear(self, page: object) -> bool:
        return self._on_main

    def send_key(self, key: str) -> None:
        self.keys.append(key)
        if key == "c":
            self._on_main = False

    def click(self, x: int, y: int) -> None:
        self.clicks.append((int(x), int(y)))

    def sleep(self, sec: float) -> None:
        self.sleeps.append(float(sec))
        self._clock.sleep(sec)

    def next_frame(self) -> int:
        idx = self.frame_calls
        self.frame_calls += 1
        return idx

    def ocr(self, frame: int) -> list[_FakeOcrBox]:
        if frame < len(self._frames):
            return self._frames[frame]
        return self._frames[-1] if self._frames else []


def _exec_scan_xingci_snippet(snippet: str, fake_task: _FakeDailyTask, fake_clock: _FakeClock) -> dict:
    """在离线伪造的 ok-ap 运行时中执行 build_scan_xingci_snippet 生成的代码。"""
    src_mod = types.ModuleType("src")
    tasks_mod = types.ModuleType("src.tasks")
    onetime_mod = types.ModuleType("src.tasks.onetime")
    daily_mod = types.ModuleType("src.tasks.onetime.daily_task")
    data_mod = types.ModuleType("src.data")
    page_mod = types.ModuleType("src.data.page")

    class DailyTask:
        pass

    daily_mod.DailyTask = DailyTask
    page_mod.page_main = object()

    class _FakeSelf:
        def get_task_by_class(self, cls: object) -> _FakeDailyTask:
            return fake_task

    ns: dict = {"self": _FakeSelf()}
    fake_modules = {
        "src": src_mod,
        "src.tasks": tasks_mod,
        "src.tasks.onetime": onetime_mod,
        "src.tasks.onetime.daily_task": daily_mod,
        "src.data": data_mod,
        "src.data.page": page_mod,
    }
    with mock.patch.dict(sys.modules, fake_modules):
        with mock.patch("time.monotonic", side_effect=fake_clock.monotonic):
            exec(compile(snippet, "<scan_xingci_snippet>", "exec"), ns)
    return ns["result_payload"]


class TestOkapDaily(unittest.TestCase):
    def test_stage_filter_excludes_basic_training_by_default(self):
        self.assertFalse(is_stage_allowed("银光闪闪", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("结晶萃取", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("千锤百炼", exclude_basic_training=True))
        self.assertTrue(is_stage_allowed("银光闪闪", exclude_basic_training=False))
        self.assertTrue(is_stage_allowed("焚灼之域", exclude_basic_training=True))
        self.assertTrue(is_stage_allowed("苍雷之卫", exclude_basic_training=True))
        self.assertFalse(is_stage_allowed("不存在的关卡", exclude_basic_training=False))

    def test_match_stages_in_ocr_texts(self):
        ocr = [
            "炎鬃燃魂·辉",
            "当前拥有0",
            "+ 副本来源",
            "焚灼之域",
            "推荐LV.40",
            "银光闪闪",
        ]
        hits = match_stages_in_texts(ocr, exclude_basic_training=True)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["stage"], "焚灼之域")
        self.assertEqual(hits[0]["group"], "daily_boss")
        self.assertEqual(hits[0]["cost"], 30)

        hits_all = match_stages_in_texts(ocr, exclude_basic_training=False)
        self.assertEqual([h["stage"] for h in hits_all], ["焚灼之域", "银光闪闪"])

    def test_configure_commission_file_with_backup_and_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "CommissionDailyTask.json"
            bak = root / "backup"
            cfg.write_text(
                json.dumps({"选择委托": "银光闪闪", "使用游戏内自动战斗": False}, ensure_ascii=False),
                encoding="utf-8",
            )

            with self.assertRaises(ValueError):
                configure_commission_file(cfg, stage="银光闪闪", backup_dir=bak, exclude_basic_training=True)

            res = configure_commission_file(
                cfg,
                stage="焚灼之域",
                in_game_auto=True,
                backup_dir=bak,
                exclude_basic_training=True,
            )
            self.assertEqual(res["after"]["选择委托"], "焚灼之域")
            self.assertTrue(res["after"]["使用游戏内自动战斗"])
            self.assertIsNotNone(res["backup_path"])
            self.assertTrue(Path(res["backup_path"]).exists())

            backup_content = json.loads(Path(res["backup_path"]).read_text(encoding="utf-8"))
            self.assertEqual(backup_content["选择委托"], "银光闪闪")
            self.assertFalse(backup_content["使用游戏内自动战斗"])

    def test_detect_big_month_card_timeout_signals(self):
        self.assertTrue(
            is_big_month_card_timeout({
                "state": "failed",
                "error": "TimeoutError: wait page_big_month_card timed out after 30s",
            })
        )
        self.assertTrue(
            is_big_month_card_timeout({
                "state": "succeeded",
                "result": json.dumps({
                    "homestead": "ok",
                    "commission": "ok",
                    "claim": "failed: WaitFailedError: page_big_month_card 30s timeout",
                    "big_month_card": "timeout: WaitFailedError: page_big_month_card",
                }, ensure_ascii=False),
            })
        )
        self.assertTrue(is_big_month_card_timeout("跳转大月卡页超时 30s"))
        # 正常成功与无关报错不得误报
        self.assertFalse(
            is_big_month_card_timeout({
                "state": "succeeded",
                "result": {"homestead": "ok", "commission": "ok", "claim": "ok", "big_month_card": "ok"},
            })
        )
        self.assertFalse(
            is_big_month_card_timeout({
                "state": "failed",
                "error": "CombatTeamError: avatar not bound",
            })
        )
        self.assertFalse(is_big_month_card_timeout(None))

    def test_recovery_snippet_never_reruns_homestead_or_commission(self):
        snippet = build_big_month_card_recovery_snippet()
        self.assertNotIn("HomeDailyTask", snippet)
        self.assertNotIn("CommissionDailyTask", snippet)
        self.assertIn("page_main", snippet)
        self.assertIn("esc", snippet)
        self.assertIn("page_big_month_card", snippet)

    def test_big_month_card_timeout_recovers_in_single_retry_without_rerunning_completed_tasks(self):
        fake = _FakeMcpClient(
            responses=[
                {
                    "state": "succeeded",
                    "result": json.dumps({
                        "homestead": "ok",
                        "commission": "ok",
                        "claim": "failed: TimeoutError: wait page_big_month_card timed out after 30s",
                        "big_month_card": "timeout: TimeoutError: page_big_month_card",
                        "stage": "焚灼之域",
                        "homestead_leveled_up": False,
                        "warnings": [],
                    }, ensure_ascii=False),
                },
                {
                    "state": "succeeded",
                    "result": json.dumps({
                        "main_ready": True,
                        "big_month_card": "ok",
                        "recovered": True,
                    }, ensure_ascii=False),
                },
            ]
        )

        result, exit_code = run_daily_with_recovery(
            fake,
            homestead=True,
            commission=True,
            claim=True,
            stage_override="焚灼之域",
            in_game_auto=True,
            watch=True,
            poll_interval=0.1,
        )

        self.assertEqual(exit_code, 0)
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["summary"]["homestead"], "ok")
        self.assertEqual(result["summary"]["commission"], "ok")
        self.assertEqual(result["summary"]["claim"], "ok")
        self.assertEqual(result["summary"]["big_month_card"], "recovered")
        self.assertEqual(len(fake.submitted_snippets), 2)
        # 第二次仅跑大月卡自愈片段，绝对不能重跑家园或委托
        self.assertNotIn("HomeDailyTask", fake.submitted_snippets[1])
        self.assertNotIn("CommissionDailyTask", fake.submitted_snippets[1])
        self.assertTrue(result["big_month_card_recovery"]["recovered"])
        self.assertEqual(result["big_month_card_recovery"]["attempts"], 1)
        self.assertFalse(result["big_month_card_recovery"]["re_ran_homestead"])
        self.assertFalse(result["big_month_card_recovery"]["re_ran_commission"])

    def test_big_month_card_retry_still_fails_emits_structured_warning_preserves_state_and_redacts_token(self):
        secret_tok = "tok-live-9876543210-do-not-leak"
        fake = _FakeMcpClient(
            token=secret_tok,
            responses=[
                {
                    "state": "failed",
                    "error": f"TimeoutError: page_big_month_card 30s timeout (Authorization: Bearer {secret_tok})",
                    "logs": [
                        "HomeDailyTask completed",
                        "CommissionDailyTask completed",
                        f"ClaimDailyTask failed token={secret_tok} at page_big_month_card timeout 30s",
                    ],
                    "completed_tasks": ["HomeDailyTask", "CommissionDailyTask"],
                    "token": secret_tok,
                },
                {
                    "state": "succeeded",
                    "result": json.dumps({
                        "main_ready": True,
                        "big_month_card": f"timeout: TimeoutError: page_big_month_card 30s Bearer {secret_tok}",
                        "recovered": False,
                    }, ensure_ascii=False),
                },
            ],
        )

        # 即使调用方传入 max_bmc_retries=5，也受硬上限 1 次约束
        result, exit_code = run_daily_with_recovery(
            fake,
            homestead=True,
            commission=True,
            claim=True,
            watch=True,
            poll_interval=0.1,
            max_bmc_retries=5,
        )

        self.assertEqual(exit_code, 1)
        self.assertEqual(result["state"], "partial_failure")
        self.assertFalse(result["all_succeeded"])
        # 仅重试 1 次
        self.assertEqual(len(fake.submitted_snippets), 2)
        self.assertEqual(result["big_month_card_recovery"]["attempts"], 1)
        self.assertFalse(result["big_month_card_recovery"]["recovered"])
        # 前置已完成状态不得被抹掉
        self.assertEqual(result["summary"]["homestead"], "ok")
        self.assertEqual(result["summary"]["commission"], "ok")
        self.assertEqual(result["summary"]["big_month_card"], "timeout")
        # 精确结构化告警契约
        expected_warning = {
            "code": "BIG_MONTH_CARD_TIMEOUT",
            "unclaimed": True,
            "action_required": "手动核对大月卡页",
        }
        self.assertEqual(result["warnings"], [expected_warning])
        self.assertEqual(result["summary"]["warnings"], [expected_warning])

        # 严禁泄露任何 MCP Bearer Token
        dumped = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(secret_tok, dumped)
        self.assertIn("[REDACTED]", dumped)

    def test_redact_secrets_masks_headers_and_bearer_patterns(self):
        raw = {
            "Authorization": "Bearer abcdef1234567890",
            "nested": [{"token": "plain-secret", "msg": "err Bearer xyz99999999"}],
        }
        cleaned = redact_secrets(raw, secrets=("plain-secret",))
        dumped = json.dumps(cleaned, ensure_ascii=False)
        self.assertNotIn("abcdef1234567890", dumped)
        self.assertNotIn("plain-secret", dumped)
        self.assertNotIn("xyz99999999", dumped)
        self.assertEqual(cleaned["Authorization"], "[REDACTED]")
        self.assertEqual(cleaned["nested"][0]["token"], "[REDACTED]")

    def test_p2_2_big_month_card_recovery_empty_or_unparseable_result_fails_closed(self):
        for bad_result in ("", "   ", "non-json plain output", "{}"):
            fake = _FakeMcpClient(
                responses=[
                    {
                        "state": "failed",
                        "error": "TimeoutError: page_big_month_card 30s timeout",
                        "logs": ["HomeDailyTask completed", "CommissionDailyTask completed"],
                        "completed_tasks": ["HomeDailyTask", "CommissionDailyTask"],
                    },
                    {
                        "state": "succeeded",
                        "result": bad_result,
                    },
                ]
            )
            result, exit_code = run_daily_with_recovery(
                fake,
                homestead=True,
                commission=True,
                claim=True,
                watch=True,
                poll_interval=0.1,
            )
            self.assertEqual(exit_code, 1, f"bad_result={bad_result!r} 必须 Fail-Closed 返回 1")
            self.assertEqual(result["state"], "partial_failure")
            self.assertFalse(result["big_month_card_recovery"]["recovered"])
            self.assertEqual(result["summary"]["homestead"], "ok")
            self.assertEqual(result["summary"]["commission"], "ok")
            self.assertEqual(result["warnings"][0]["code"], "BIG_MONTH_CARD_TIMEOUT")

    # ------------------------------------------------------------------
    # v1.2.0 场景 1：模拟器与 AP 严格互斥防卡死守卫
    # ------------------------------------------------------------------

    def test_v120_emulator_patterns_default_and_env_cli_extension(self):
        with mock.patch.dict(os.environ, {"OK_AP_EMULATOR_PROCESSES": "CustomEmu.exe, Waydroid*"}, clear=False):
            patterns = parse_emulator_process_patterns(extra_cli=["MyAndroidBox", "ldvboxheadless.exe"])

        for expected in ("mumunxdevice", "mumuvmmheadless", "nemuheadless", "ldvboxheadless"):
            self.assertIn(expected, patterns)
        self.assertIn("customemu", patterns)
        self.assertIn("waydroid*", patterns)
        self.assertIn("myandroidbox", patterns)

        hits = match_emulator_processes(
            [
                {"Name": "explorer.exe", "ProcessId": 100},
                {"Name": "MuMuNxDevice.exe", "ProcessId": 2001},
                {"Name": "ldvboxheadless.exe", "ProcessId": 2002},
                {"Name": "WaydroidSession.exe", "ProcessId": 2003},
                {"Name": "MyAndroidBox.exe", "ProcessId": 2004},
            ],
            patterns,
        )
        self.assertEqual([h["pid"] for h in hits], [2001, 2002, 2003, 2004])

    def test_v120_launch_blocks_fail_closed_when_emulator_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            ok_dir.mkdir(parents=True)
            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            game_exe = Path(tmp) / "AzurPromilia.exe"
            game_exe.write_text("", encoding="utf-8")
            conn_dir = ok_dir / "data" / "apps" / "ok-ap" / "working" / "logs" / "mcp" / "connections"
            conn_dir.mkdir(parents=True)

            launched_calls: list[tuple] = []
            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=game_exe,
                allow_emulator_coexist=False,
                process_lister=lambda: [
                    {"Name": "MuMuVMMHeadless.exe", "ProcessId": 4100},
                    {"Name": "NemuHeadless.exe", "ProcessId": 4101},
                ],
                ap_ok_inspector=lambda: ([], []),
                task_launcher=lambda *a: launched_calls.append(a),
            )

            self.assertEqual(code, 3)
            self.assertFalse(out["ok"])
            self.assertTrue(out["blocked"])
            self.assertEqual(out["error_code"], "EMULATOR_COEXIST_BLOCKED")
            self.assertEqual(len(out["detected_emulators"]), 2)
            self.assertEqual(out["launched"], [])
            self.assertEqual(launched_calls, [])

    def test_v120_launch_blocks_fail_closed_when_process_inspection_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            ok_dir.mkdir(parents=True)
            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            conn_dir = ok_dir / "conn"
            conn_dir.mkdir(parents=True)

            launched_calls: list[tuple] = []

            def _boom():
                raise RuntimeError("WMI access denied")

            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=None,
                allow_emulator_coexist=False,
                process_lister=_boom,
                ap_ok_inspector=lambda: ([], []),
                task_launcher=lambda *a: launched_calls.append(a),
            )

            self.assertEqual(code, 3)
            self.assertFalse(out["ok"])
            self.assertTrue(out["blocked"])
            self.assertEqual(out["error_code"], "EMULATOR_CHECK_FAILED")
            self.assertEqual(launched_calls, [])

    def test_v120_launch_allow_emulator_coexist_explicit_override_and_no_game_bypass(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            ok_dir.mkdir(parents=True)
            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            game_exe = Path(tmp) / "AzurPromilia.exe"
            game_exe.write_text("", encoding="utf-8")
            conn_dir = ok_dir / "conn"
            conn_dir.mkdir(parents=True)
            (conn_dir / "100-9999.json").write_text(
                json.dumps({"url": "http://127.0.0.1:9999/mcp", "token": "t", "pid": 100}),
                encoding="utf-8",
            )

            launched_calls: list[tuple] = []
            clock = _FakeClock()
            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=game_exe,
                allow_emulator_coexist=True,
                process_lister=lambda: [{"Name": "MuMuNxDevice.exe", "ProcessId": 8888}],
                ap_ok_inspector=lambda: ([], []),
                task_launcher=lambda *a: launched_calls.append(a),
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )

            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertFalse(out["blocked"])
            self.assertTrue(out["emulator_guard"]["override"])
            self.assertEqual(len(out["detected_emulators"]), 1)
            self.assertEqual(out["launched"], ["ok-ap", "AzurPromilia"])
            self.assertEqual(len(launched_calls), 2)

            # --no-game 不启动 AzurPromilia，不触发模拟器阻断
            launched_no_game: list[tuple] = []
            out2, code2 = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=game_exe,
                no_game=True,
                allow_emulator_coexist=False,
                process_lister=lambda: [{"Name": "MuMuNxDevice.exe", "ProcessId": 8888}],
                ap_ok_inspector=lambda: ([], []),
                task_launcher=lambda *a: launched_no_game.append(a),
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertEqual(code2, 0)
            self.assertEqual(out2["launched"], ["ok-ap"])
            self.assertEqual(out2["emulator_guard"]["reason"], "no_game")

    # ------------------------------------------------------------------
    # v1.2.0 场景 2：ok-ap 升级首次版权模态框阻塞 MCP 自愈
    # ------------------------------------------------------------------

    def test_v120_parser_launch_defaults_wait_mcp_90s_and_guard_flags(self):
        parser = build_parser()
        ns = parser.parse_args(["launch"])
        self.assertEqual(DEFAULT_WAIT_MCP_SEC, 90)
        self.assertEqual(ns.wait_mcp, 90)
        self.assertFalse(ns.allow_emulator_coexist)
        self.assertEqual(ns.emulator_process, [])

        ns_custom = parser.parse_args([
            "launch",
            "--allow-emulator-coexist",
            "--emulator-process",
            "CustomEmu",
            "--wait-mcp",
            "120",
        ])
        self.assertTrue(ns_custom.allow_emulator_coexist)
        self.assertEqual(ns_custom.emulator_process, ["CustomEmu"])
        self.assertEqual(ns_custom.wait_mcp, 120)

    def test_v120_detect_copyright_modal_block_precision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "ok-script.log"
            mw_path = root / "main_window.json"

            # 1) 旧日志包含历史版权记录但 offset 已越过 -> 不误触发
            old_line = "2026-12-01 INFO update success, show copyright\n"
            log_path.write_text(old_line, encoding="utf-8")
            mw_path.write_text(json.dumps({"last_version": "0.8.0"}), encoding="utf-8")
            old_offset = log_path.stat().st_size

            res_stale = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                log_start_offset=old_offset,
                previous_version="0.8.0",
            )
            self.assertFalse(res_stale["blocked"])

            # 2) 本次新增日志出现 update success, show copyright，但 main_window.json 无版本 -> 不触发
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write("2026-12-10 INFO update success, show copyright\n")
            mw_path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
            res_no_ver = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                log_start_offset=old_offset,
                previous_version="0.8.0",
            )
            self.assertFalse(res_no_ver["blocked"])

            # 3) main_window.json 已写入新版本且 MCP 未就绪 -> 精准命中
            mw_path.write_text(json.dumps({"last_version": "0.9.0"}), encoding="utf-8")
            res_hit = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                log_start_offset=old_offset,
                previous_version="0.8.0",
            )
            self.assertTrue(res_hit["blocked"])
            self.assertEqual(res_hit["version"], "0.9.0")

            # 4) MCP 已就绪 -> 不触发
            res_ready = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=True,
                log_start_offset=old_offset,
                previous_version="0.8.0",
            )
            self.assertFalse(res_ready["blocked"])

    def test_v120_launch_restarts_only_ok_ap_once_on_copyright_modal_and_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            working = ok_dir / "data" / "apps" / "ok-ap" / "working"
            logs_dir = working / "logs"
            cfg_dir = working / "configs"
            conn_dir = logs_dir / "mcp" / "connections"
            logs_dir.mkdir(parents=True)
            cfg_dir.mkdir(parents=True)
            conn_dir.mkdir(parents=True)

            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            game_exe = Path(tmp) / "AzurPromilia.exe"
            game_exe.write_text("", encoding="utf-8")
            log_path = logs_dir / "ok-script.log"
            mw_path = cfg_dir / "main_window.json"
            log_path.write_text("2026-12-09 INFO startup normal\n", encoding="utf-8")
            mw_path.write_text(json.dumps({"last_version": "1.0.0"}), encoding="utf-8")

            clock = _FakeClock()
            launched_tasks: list[tuple] = []
            stop_calls: list[int] = []
            poll_count = {"n": 0}

            def _fake_sleep(sec: float) -> None:
                clock.sleep(sec)
                poll_count["n"] += 1
                if poll_count["n"] == 1:
                    # 模拟 ok-ap 升级后卡在版权模态框：写日志 + 写新版本，但无 MCP 连接文件
                    with log_path.open("a", encoding="utf-8") as fh:
                        fh.write("2026-12-10 INFO update success, show copyright\n")
                    mw_path.write_text(json.dumps({"last_version": "1.0.1"}), encoding="utf-8")
                elif len(stop_calls) == 1 and not list(conn_dir.glob("*.json")):
                    # 安全重启 ok-ap 后顺利初始化 MCP
                    (conn_dir / "5555-8123.json").write_text(
                        json.dumps({"url": "http://127.0.0.1:8123/mcp", "token": "tok", "pid": 5555}),
                        encoding="utf-8",
                    )

            def _fake_stop_ok_ap() -> list[int]:
                stop_calls.append(1)
                return [3333]

            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=game_exe,
                wait_mcp=90,
                poll_interval=2.0,
                restart_settle_sec=1.0,
                process_lister=lambda: [{"Name": "explorer.exe", "ProcessId": 100}],
                ap_ok_inspector=lambda: ([], []),
                task_launcher=lambda name, exe, args, cwd: launched_tasks.append((name, exe, args)),
                ok_ap_stopper=_fake_stop_ok_ap,
                sleep_fn=_fake_sleep,
                monotonic_fn=clock.monotonic,
            )

            self.assertEqual(code, 0)
            self.assertTrue(out["mcp_ready"])
            self.assertEqual(out["wait_mcp_sec"], 90)
            self.assertEqual(len(stop_calls), 1)
            # 启动顺序：ok-ap -> AzurPromilia -> 仅重启 ok-ap（绝不重启或强杀游戏）
            self.assertEqual([t[0] for t in launched_tasks], [
                "Weicoz_Launch_OkAp_Tmp",
                "Weicoz_Launch_Azur_Tmp",
                "Weicoz_Launch_OkAp_Tmp",
            ])
            self.assertEqual(out["launched"], ["ok-ap", "AzurPromilia", "ok-ap(restarted)"])
            rec = out["copyright_modal_recovery"]
            self.assertTrue(rec["triggered"])
            self.assertTrue(rec["restarted_ok_ap"])
            self.assertFalse(rec["killed_game"])
            self.assertEqual(rec["attempts"], 1)
            self.assertEqual(rec["detected_version"], "1.0.1")
            self.assertTrue(rec["recovered"])

    def test_v120_launch_copyright_modal_restart_strictly_bounded_to_one_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            working = ok_dir / "data" / "apps" / "ok-ap" / "working"
            logs_dir = working / "logs"
            cfg_dir = working / "configs"
            conn_dir = logs_dir / "mcp" / "connections"
            logs_dir.mkdir(parents=True)
            cfg_dir.mkdir(parents=True)
            conn_dir.mkdir(parents=True)

            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            log_path = logs_dir / "ok-script.log"
            mw_path = cfg_dir / "main_window.json"
            log_path.write_text("2026-12-10 INFO update success, show copyright\n", encoding="utf-8")
            mw_path.write_text(json.dumps({"last_version": "2.0.0"}), encoding="utf-8")

            clock = _FakeClock()
            stop_calls: list[int] = []
            launched_tasks: list[str] = []

            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=None,
                no_game=True,
                wait_mcp=6,
                poll_interval=2.0,
                restart_settle_sec=0.5,
                ap_ok_inspector=lambda: ([], [4444]),
                task_launcher=lambda name, exe, args, cwd: launched_tasks.append(name),
                ok_ap_stopper=lambda: (stop_calls.append(1) or [4444]),
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )

            self.assertEqual(code, 2)
            self.assertFalse(out["mcp_ready"])
            self.assertEqual(len(stop_calls), 1)
            self.assertEqual(launched_tasks, ["Weicoz_Launch_OkAp_Tmp"])
            rec = out["copyright_modal_recovery"]
            self.assertTrue(rec["triggered"])
            self.assertEqual(rec["attempts"], 1)
            self.assertFalse(rec["recovered"])
            self.assertFalse(rec["killed_game"])

    # ------------------------------------------------------------------
    # v1.2.0 场景 3：scan-xingci 弱加载 OCR 到达守卫
    # ------------------------------------------------------------------

    def test_v120_scan_xingci_snippet_uses_15s_ocr_polling_no_fixed_55_sleep(self):
        snippet = build_scan_xingci_snippet([0.140, 0.228, 0.318, 0.408])
        self.assertNotIn("t.sleep(5.5)", snippet)
        self.assertIn("CHAR_PAGE_TIMEOUT = 15.0", snippet)
        self.assertIn("星赐", snippet)
        self.assertIn("DETAILS", snippet)
        self.assertIn("临阶度", snippet)
        self.assertIn(repr(XINGCI_TAB_FALLBACK_POS), snippet)

    def test_v120_scan_xingci_weak_load_ocr_arrival_clicks_ocr_tab_and_verifies_entry(self):
        clock = _FakeClock()
        # 前 3 帧未加载完成，第 4 帧出现 DETAILS + 底部 星赐（自定义坐标 0.208, 0.949）
        frames = [
            [],
            [_FakeOcrBox(800, 500, "加载中")],
            [],
            [
                _FakeOcrBox(120, 60, "DETAILS", 100, 30),
                _FakeOcrBox(360, 1010, "星赐", 80, 30),  # center=(400,1025) -> (0.208, 0.949)
            ],
            # 点击星赐页签后首帧仍在切换中，第二帧到达星赐页（临阶度 + 未赐予）
            [_FakeOcrBox(120, 60, "DETAILS", 100, 30)],
            [
                _FakeOcrBox(1280, 170, "临阶度", 80, 24),
                _FakeOcrBox(1300, 420, "未赐予", 60, 24),
            ],
            # 点开未赐予节点 -> 星赐信息
            [
                _FakeOcrBox(1100, 300, "炎鬃燃魂·辉"),
                _FakeOcrBox(1200, 700, "前往获取", 80, 30),
            ],
            # 点击前往获取 -> 副本来源
            [
                _FakeOcrBox(1100, 400, "焚灼之域"),
                _FakeOcrBox(1100, 460, "银光闪闪"),
            ],
            # 槽位 2: 已赐予
            [_FakeOcrBox(1280, 170, "临阶度"), _FakeOcrBox(1300, 420, "已赐予")],
            # 槽位 3: 可赐予
            [_FakeOcrBox(1280, 170, "临阶度"), _FakeOcrBox(1300, 420, "可赐予")],
            # 槽位 4: 已赐予
            [_FakeOcrBox(1280, 170, "临阶度"), _FakeOcrBox(1300, 420, "已赐予")],
        ]
        task = _FakeDailyTask(frames, clock, start_on_main=True)
        snippet = build_scan_xingci_snippet([0.140, 0.228, 0.318, 0.408])
        payload = _exec_scan_xingci_snippet(snippet, task, clock)

        self.assertTrue(payload["ok"])
        self.assertTrue(payload["char_page_ready"])
        self.assertEqual(payload["char_matched_marker"], "DETAILS")
        self.assertTrue(payload["xingci_tab_ready"])
        self.assertEqual(payload["tab_click_source"], "ocr")
        self.assertEqual(payload["tab_click_pos"], [0.208, 0.949])
        # 验证第一次点击命中了 OCR 定位坐标而非回退坐标
        self.assertEqual(task.clicks[0], (int(0.208 * 1920), int(0.949 * 1080)))
        self.assertEqual(len(payload["slots"]), 4)
        self.assertEqual(payload["slots"][0]["missing_count"], 1)
        self.assertEqual(payload["slots"][2]["grantable_count"], 1)

        # 宿主侧 run_scan_xingci 正确提取非基础训练副本并返回 0
        fake_cli = _FakeMcpClient(responses=[{"state": "succeeded", "result": json.dumps(payload, ensure_ascii=False)}])
        out, code = run_scan_xingci(fake_cli, slots_count=4, allow_basic_training=False)
        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual([s["stage"] for s in out["recommended_stages"]], ["焚灼之域"])

    def test_v120_scan_xingci_falls_back_to_default_tab_pos_when_ocr_missing_xingci_box(self):
        clock = _FakeClock()
        frames = [
            # 命中 DETAILS 但无「星赐」按钮文本 -> 回退 (0.165, 0.955)
            [_FakeOcrBox(120, 60, "DETAILS", 100, 30)],
            # 点击回退坐标后进入星赐页
            [_FakeOcrBox(1280, 170, "临阶度"), _FakeOcrBox(1300, 420, "已赐予")],
            [_FakeOcrBox(1280, 170, "临阶度"), _FakeOcrBox(1300, 420, "已赐予")],
        ]
        task = _FakeDailyTask(frames, clock, start_on_main=True)
        snippet = build_scan_xingci_snippet([0.140, 0.228])
        payload = _exec_scan_xingci_snippet(snippet, task, clock)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tab_click_source"], "fallback")
        self.assertEqual(payload["tab_click_pos"], [0.165, 0.955])
        self.assertEqual(task.clicks[0], (int(0.165 * 1920), int(0.955 * 1080)))
        self.assertEqual(len(payload["slots"]), 2)

    def test_v120_scan_xingci_char_page_timeout_fails_closed_no_false_zeros(self):
        clock = _FakeClock()
        frames = [[_FakeOcrBox(900, 500, "主界面加载中")]]
        task = _FakeDailyTask(frames, clock, start_on_main=True)
        snippet = build_scan_xingci_snippet(
            [0.140, 0.228, 0.318, 0.408],
            char_page_timeout_sec=15.0,
            poll_interval_sec=1.0,
        )
        payload = _exec_scan_xingci_snippet(snippet, task, clock)

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "CHAR_PAGE_LOAD_TIMEOUT")
        self.assertFalse(payload["char_page_ready"])
        self.assertFalse(payload["xingci_tab_ready"])
        self.assertEqual(payload["slots"], [])
        self.assertGreaterEqual(payload["char_wait_sec"], 15.0)
        # 超时后绝不能盲点星赐页签或 4 个槽位
        self.assertEqual(task.clicks, [])

        fake_cli = _FakeMcpClient(responses=[{"state": "succeeded", "result": json.dumps(payload, ensure_ascii=False)}])
        out, code = run_scan_xingci(fake_cli, slots_count=4)
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "CHAR_PAGE_LOAD_TIMEOUT")
        self.assertEqual(out["recommended_stages"], [])

    def test_v120_scan_xingci_tab_not_entered_fails_closed_no_false_zeros(self):
        clock = _FakeClock()
        # 角色页命中 DETAILS + 星赐，但点击后始终停留在 DETAILS 未进入星赐页签
        frames = [
            [_FakeOcrBox(120, 60, "DETAILS", 100, 30), _FakeOcrBox(310, 1020, "星赐", 60, 24)],
            [_FakeOcrBox(120, 60, "DETAILS", 100, 30), _FakeOcrBox(310, 1020, "星赐", 60, 24)],
        ]
        task = _FakeDailyTask(frames, clock, start_on_main=True)
        snippet = build_scan_xingci_snippet(
            [0.140, 0.228, 0.318, 0.408],
            char_page_timeout_sec=15.0,
            xingci_tab_timeout_sec=4.0,
            poll_interval_sec=0.8,
        )
        payload = _exec_scan_xingci_snippet(snippet, task, clock)

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error_code"], "XINGCI_TAB_NOT_READY")
        self.assertTrue(payload["char_page_ready"])
        self.assertFalse(payload["xingci_tab_ready"])
        self.assertEqual(payload["slots"], [])
        # 只允许点过星赐页签（含最多 1 次补点），绝不能去点左侧 4 个槽位 (x=80)
        self.assertTrue(all(cx != int(0.042 * 1920) for cx, _ in task.clicks))

        fake_cli = _FakeMcpClient(responses=[{"state": "succeeded", "result": json.dumps(payload, ensure_ascii=False)}])
        out, code = run_scan_xingci(fake_cli, slots_count=4)
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "XINGCI_TAB_NOT_READY")

    # ------------------------------------------------------------------
    # v1.2.0 场景 4：weicoz-local-ai-suite 可选视觉定位与只读异常诊断
    # ------------------------------------------------------------------

    def test_v120_parser_local_ai_flags_default_off_and_locate_subcommand(self):
        parser = build_parser()
        ns_run = parser.parse_args(["run", "--homestead"])
        self.assertFalse(ns_run.local_ai_diag)
        ns_scan = parser.parse_args(["scan-xingci"])
        self.assertFalse(ns_scan.local_ai_diag)
        ns_loc = parser.parse_args([
            "locate",
            "--target",
            "底部星赐页签",
            "--screenshot",
            "dummy.png",
            "--decide-choice",
            "hit=命中目标",
        ])
        self.assertEqual(ns_loc.target, "底部星赐页签")
        self.assertEqual(ns_loc.screenshot, "dummy.png")
        self.assertEqual(ns_loc.decide_choice, ["hit=命中目标"])

    def test_v120_locate_success_returns_controls_candidates_and_redacts_token_and_ip(self):
        mock_ip = ".".join(["198", "51", "100", "42"])
        mock_url = f"http://{mock_ip}:8100"
        mock_tok = "local-ai-secret-token-998877"
        invoked_cmds: list[list[str]] = []

        def _fake_runner(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
            invoked_cmds.append(list(cmd))
            # 确保 Token 仅通过环境变量传递，不出现在命令行参数中
            self.assertNotIn(mock_tok, " ".join(cmd))
            self.assertEqual(env.get("LOCAL_AI_SUITE_URL"), mock_url)
            self.assertEqual(env.get("LOCAL_AI_SUITE_TOKEN"), mock_tok)
            if "parse" in cmd:
                payload = {
                    "elements": [
                        {"id": 1, "label": "DETAILS", "bbox": [100, 50, 220, 90]},
                        {"id": 2, "label": "星赐", "bbox": [280, 1005, 360, 1055]},
                    ],
                    "debug_host": f"served_by {mock_ip}:8100 Bearer {mock_tok}",
                }
            elif "locate" in cmd:
                payload = {
                    "x": 320,
                    "y": 1030,
                    "target": "底部星赐页签",
                    "confidence": 0.94,
                    "gateway_url": mock_url,
                }
            else:
                payload = {
                    "routed_worker": "d3-mini",
                    "answers": {"locate_decision": {"choice": "confirm", "probabilities": {"confirm": 0.96}}},
                }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload, ensure_ascii=False), stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "screen.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_cli = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url=mock_url,
                token=mock_tok,
                runner=_fake_runner,
                auto_discover_cli=False,
            )
            out, code = run_locate(
                target="底部星赐页签",
                screenshot=img,
                decide_choices={"confirm": "确认坐标合理", "retry": "需人工复核"},
                local_ai_client=ai_cli,
            )

        self.assertEqual(code, 0)
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], "ok")
        self.assertTrue(out["read_only"])
        self.assertEqual(out["controls_count"], 2)
        self.assertEqual(out["candidates"][0]["pixel"], [320, 1030])
        self.assertAlmostEqual(out["candidates"][0]["normalized"][0], round(320 / 1920, 4))
        self.assertEqual(out["decide"]["answers"]["locate_decision"]["choice"], "confirm")
        self.assertEqual(len(invoked_cmds), 3)

        dumped = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(mock_tok, dumped)
        self.assertNotIn(mock_ip, dumped)
        self.assertIn("[REDACTED", dumped)

    def test_v120_locate_exit_code_3_graceful_degrade_on_memory_guard(self):
        mock_ip = ".".join(["198", "51", "100", "43"])
        mock_url = f"http://{mock_ip}:8100"
        mock_tok = "tok-guard-554433"

        def _runner_503(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(
                cmd,
                LOCAL_AI_EXIT_FALLBACK,
                stdout="",
                stderr=f"HTTP 503 host_memory_guard from {mock_url} Bearer {mock_tok}",
            )

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "screen.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_cli = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url=mock_url,
                token=mock_tok,
                runner=_runner_503,
                auto_discover_cli=False,
            )
            out, code = run_locate(target="前往获取按钮", screenshot=img, local_ai_client=ai_cli)

        self.assertEqual(code, LOCAL_AI_EXIT_FALLBACK)
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "degraded")
        self.assertTrue(out["degraded"])
        self.assertTrue(out["fallback"])
        self.assertEqual(out["upstream_exit_code"], 3)
        self.assertEqual(out["candidates"], [])
        dumped = json.dumps(out, ensure_ascii=False)
        self.assertNotIn(mock_ip, dumped)
        self.assertNotIn(mock_tok, dumped)

    def test_v120_locate_unconfigured_skips_with_zero_calls(self):
        calls: list = []

        def _should_not_run(*args, **kwargs):
            calls.append(args)
            raise AssertionError("未配置 LOCAL_AI_SUITE_URL 时不得调用子进程")

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "screen.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_cli = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="",
                token="",
                runner=_should_not_run,
                auto_discover_cli=False,
            )
            out, code = run_locate(target="底部星赐页签", screenshot=img, local_ai_client=ai_cli)

        self.assertEqual(code, LOCAL_AI_EXIT_UNCONFIGURED)
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], "skipped")
        self.assertTrue(out["skipped"])
        self.assertEqual(calls, [])

    def test_v120_run_failure_attaches_local_ai_diag_and_default_off_makes_zero_calls(self):
        # 1) 默认关闭（local_ai_diag=False）：0 次调用，不附加 local_ai_diag
        runner_calls: list = []
        capture_calls: list = []
        ai_spy = LocalAiSuiteClient(
            base_url="http://127.0.0.1:8100",
            runner=lambda *a: runner_calls.append(a),
            auto_discover_cli=False,
        )
        fake_off = _FakeMcpClient(responses=[{
            "state": "failed",
            "error": "TimeoutError: Unknown page stuck at 09/第九小队",
        }])
        res_off, code_off = run_daily_with_recovery(
            fake_off,
            homestead=True,
            commission=True,
            claim=False,
            watch=True,
            poll_interval=0.1,
            local_ai_diag=False,
            local_ai_client=ai_spy,
            frame_capturer=lambda c: capture_calls.append(c),
        )
        self.assertEqual(code_off, 1)
        self.assertNotIn("local_ai_diag", res_off)
        self.assertEqual(runner_calls, [])
        self.assertEqual(capture_calls, [])

        # 2) 开启 --local-ai-diag：失败时执行只读 parse + decide 附注空编队诊断（绝不自动点击）
        def _diag_runner(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
            if "parse" in cmd:
                data = {"elements": [{"label": "09"}, {"label": "第九小队"}, {"label": "开始挑战"}]}
            else:
                data = {
                    "routed_worker": "d3-mini",
                    "answers": {"anomaly_type": {"choice": "empty_team", "probabilities": {"empty_team": 0.93}}},
                }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(data, ensure_ascii=False), stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "latest.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_on = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="http://127.0.0.1:8100",
                runner=_diag_runner,
                auto_discover_cli=False,
            )
            fake_on = _FakeMcpClient(responses=[{
                "state": "failed",
                "error": "TimeoutError: Unknown page stuck at 09/第九小队",
            }])
            res_on, code_on = run_daily_with_recovery(
                fake_on,
                homestead=True,
                commission=True,
                claim=False,
                watch=True,
                poll_interval=0.1,
                local_ai_diag=True,
                local_ai_client=ai_on,
                diag_screenshot=shot,
            )

        self.assertEqual(code_on, 1)
        self.assertIn("local_ai_diag", res_on)
        diag = res_on["local_ai_diag"]
        self.assertEqual(diag["status"], "ok")
        self.assertEqual(diag["controls_count"], 3)
        self.assertEqual(diag["diagnosis"]["category"], "empty_team")
        self.assertTrue(diag["read_only"])
        self.assertFalse(diag["auto_clicked"])

        # 3) BIG_MONTH_CARD_TIMEOUT 重试后仍失败 + local-ai 返回退出码 3：优雅降级不崩溃
        def _degrade_runner(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(cmd, 3, stdout="", stderr="503 host_memory_guard")

        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "bmc.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_deg = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="http://127.0.0.1:8100",
                runner=_degrade_runner,
                auto_discover_cli=False,
            )
            fake_bmc = _FakeMcpClient(responses=[
                {
                    "state": "failed",
                    "error": "TimeoutError: page_big_month_card 30s timeout",
                    "completed_tasks": ["HomeDailyTask", "CommissionDailyTask"],
                },
                {
                    "state": "succeeded",
                    "result": json.dumps({"main_ready": True, "big_month_card": "timeout", "recovered": False}),
                },
            ])
            res_bmc, code_bmc = run_daily_with_recovery(
                fake_bmc,
                homestead=True,
                commission=True,
                claim=True,
                watch=True,
                poll_interval=0.1,
                local_ai_diag=True,
                local_ai_client=ai_deg,
                diag_screenshot=shot,
            )

        self.assertEqual(code_bmc, 1)
        self.assertEqual(res_bmc["state"], "partial_failure")
        self.assertEqual(res_bmc["warnings"][0]["code"], "BIG_MONTH_CARD_TIMEOUT")
        self.assertEqual(res_bmc["local_ai_diag"]["status"], "degraded")
        self.assertEqual(res_bmc["local_ai_diag"]["upstream_exit_code"], 3)
        self.assertFalse(res_bmc["local_ai_diag"]["auto_clicked"])

    def test_v120_scan_xingci_local_ai_diag_one_shot_fallback_and_default_off(self):
        # 1) 默认关闭：即使 XINGCI_TAB_NOT_READY 也 0 调用 local-ai
        spy_calls: list = []
        ai_spy = LocalAiSuiteClient(
            base_url="http://127.0.0.1:8100",
            runner=lambda *a: spy_calls.append(a),
            auto_discover_cli=False,
        )
        fake_off = _FakeMcpClient(responses=[{
            "state": "succeeded",
            "result": json.dumps({
                "ok": False,
                "error_code": "XINGCI_TAB_NOT_READY",
                "char_page_ready": True,
                "xingci_tab_ready": False,
                "slots": [],
            }),
        }])
        out_off, code_off = run_scan_xingci(
            fake_off,
            slots_count=4,
            local_ai_diag=False,
            local_ai_client=ai_spy,
        )
        self.assertEqual(code_off, 1)
        self.assertEqual(spy_calls, [])
        self.assertNotIn("local_ai_diag", out_off)

        # 2) 开启 --local-ai-diag：首轮未进星赐页签 -> 一次性 locate 兜底 -> 重试成功
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "char.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")

            def _loc_runner(cmd: list[str], env: dict[str, str], timeout: float) -> subprocess.CompletedProcess:
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"x": 384, "y": 1026, "confidence": 0.91}),
                    stderr="",
                )

            ai_on = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="http://127.0.0.1:8100",
                runner=_loc_runner,
                auto_discover_cli=False,
            )
            fake_on = _FakeMcpClient(responses=[
                {
                    "state": "succeeded",
                    "result": json.dumps({
                        "ok": False,
                        "error_code": "XINGCI_TAB_NOT_READY",
                        "char_page_ready": True,
                        "xingci_tab_ready": False,
                        "slots": [],
                    }),
                },
                {
                    "state": "succeeded",
                    "result": json.dumps({
                        "ok": True,
                        "char_page_ready": True,
                        "xingci_tab_ready": True,
                        "tab_click_source": "local_ai_locate",
                        "slots": [{"slot": 1, "missing_count": 1, "missing_details": [{"sources": ["焚灼之域"]}]}],
                    }, ensure_ascii=False),
                },
            ])
            out_on, code_on = run_scan_xingci(
                fake_on,
                slots_count=4,
                local_ai_diag=True,
                local_ai_client=ai_on,
                frame_capturer=lambda c: shot,
            )

        self.assertEqual(code_on, 0)
        self.assertTrue(out_on["ok"])
        self.assertEqual([s["stage"] for s in out_on["recommended_stages"]], ["焚灼之域"])
        self.assertTrue(out_on["local_ai_diag"]["retried"])
        self.assertEqual(out_on["local_ai_diag"]["used_pixel"], [384, 1026])
        self.assertEqual(len(fake_on.submitted_snippets), 2)
        self.assertIn("XINGCI_TAB_OVERRIDE = (0.2, 0.95)", fake_on.submitted_snippets[1])


if __name__ == "__main__":
    unittest.main()
