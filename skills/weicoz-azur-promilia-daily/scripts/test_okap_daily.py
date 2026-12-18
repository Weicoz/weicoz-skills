import io
import json
import os
import re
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
    DEFAULT_MAX_ORDERS,
    DEFAULT_WAIT_MCP_SEC,
    LOCAL_AI_EXIT_FALLBACK,
    LOCAL_AI_EXIT_UNCONFIGURED,
    SKILL_VERSION,
    XINGCI_TAB_FALLBACK_POS,
    LocalAiSuiteClient,
    McpClient,
    _build_interactive_task_ps_script,
    _build_query_ap_and_ok_ap_ps_script,
    _build_stop_ok_ap_ps_script,
    _launch_via_interactive_task,
    _make_unique_task_name,
    _query_ap_and_ok_ap_processes,
    _query_running_processes,
    _stop_ok_ap_processes,
    _try_one_shot_local_ai_locate,
    build_big_month_card_recovery_snippet,
    build_daily_run_snippet,
    build_parser,
    build_scan_xingci_snippet,
    build_weekly_audit_snippet,
    cmd_run,
    cmd_status,
    cmd_watch,
    configure_commission_file,
    detect_copyright_modal_block,
    discover_mcp_connections,
    extract_conn_pid,
    is_big_month_card_timeout,
    is_pid_alive,
    is_stage_allowed,
    launch_stack,
    match_emulator_processes,
    match_stages_in_texts,
    parse_emulator_process_patterns,
    parse_run_summary,
    parse_weekly_audit_ocr,
    probe_mcp_connection,
    read_seed_shop_requested_from_config,
    redact_pii_text,
    redact_secrets,
    resolve_game_exe,
    resolve_main_window_config_path,
    resolve_mcp_conn_dir,
    resolve_ok_ap_launch_spec,
    resolve_ok_script_log_path,
    resolve_working_dir,
    run_daily_with_recovery,
    run_locate,
    run_scan_xingci,
    run_weekly_audit,
    sanitize_weekly_audit,
    validate_locate_click_candidate,
    wait_for_live_mcp_connection,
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
                pid_alive_checker=lambda pid: True,
                mcp_prober=lambda url, token: (True, None),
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
                pid_alive_checker=lambda pid: True,
                mcp_prober=lambda url, token: (True, None),
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertEqual(code2, 0)
            self.assertEqual(out2["launched"], ["ok-ap"])
            self.assertEqual(out2["emulator_guard"]["reason"], "no_game")

    # ------------------------------------------------------------------
    # v1.2.0 场景 2：ok-ap 升级首次版权模态框阻塞 MCP 自愈
    # ------------------------------------------------------------------

    def test_v120_parser_launch_defaults_wait_mcp_180s_and_guard_flags(self):
        parser = build_parser()
        ns = parser.parse_args(["launch"])
        self.assertEqual(DEFAULT_WAIT_MCP_SEC, 180)
        self.assertEqual(ns.wait_mcp, 180)
        self.assertFalse(ns.allow_emulator_coexist)
        self.assertFalse(ns.prune_stale_mcp)
        self.assertEqual(ns.emulator_process, [])

        ns_custom = parser.parse_args([
            "launch",
            "--allow-emulator-coexist",
            "--prune-stale-mcp",
            "--emulator-process",
            "CustomEmu",
            "--wait-mcp",
            "120",
        ])
        self.assertTrue(ns_custom.allow_emulator_coexist)
        self.assertTrue(ns_custom.prune_stale_mcp)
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
                pid_alive_checker=lambda pid: pid == 5555,
                mcp_prober=lambda url, token: (True, None),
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
        self.assertEqual(task.clicks[0], (int(round(0.208 * 1920)), int(round(0.949 * 1080))))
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
        self.assertEqual(task.clicks[0], (int(round(0.165 * 1920)), int(round(0.955 * 1080))))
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
        # 超时后绝不能盲点星赐页签或 4 个槽位（finally 仅允许点击右上角关闭按钮归位）
        close_pos = (int(round(0.973 * 1920)), int(round(0.037 * 1080)))
        self.assertTrue(all(pt == close_pos for pt in task.clicks))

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

    # ------------------------------------------------------------------
    # 红队审查回归单测（P0-1 / P0-2 / P1-1..P1-6 / P2-1..P2-3）
    # ------------------------------------------------------------------

    @staticmethod
    def _assert_valid_powershell_syntax(test_case: unittest.TestCase, ps_script: str) -> None:
        if os.name != "nt":
            return
        check_cmd = (
            "$errors = $null; "
            "[void][System.Management.Automation.Language.Parser]::ParseInput("
            "$env:WEICOZ_PS_UNDER_TEST, [ref]$null, [ref]$errors); "
            "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
        )
        env = dict(os.environ)
        env["WEICOZ_PS_UNDER_TEST"] = ps_script
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", check_cmd],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
            check=False,
        )
        test_case.assertEqual(proc.returncode, 0, f"PowerShell 语法校验失败：{proc.stderr}")

    def test_p0_1_stop_ok_ap_ps_script_uses_target_pid_and_fails_loudly(self):
        script = _build_stop_ok_ap_ps_script([1234, 5678])
        self.assertIn("foreach ($targetPid in $targets)", script)
        self.assertIn("Stop-Process -Id $targetPid", script)
        # 严禁使用 PowerShell 只读自动常量 $pid
        self.assertIsNone(re.search(r"\$pid\b", script, re.IGNORECASE))
        self._assert_valid_powershell_syntax(self, script)

        # subprocess 返回非零时必须抛出 RuntimeError，绝不静默伪报成功
        with mock.patch("okap_daily._query_ap_and_ok_ap_processes", return_value=([], [4321])):
            with mock.patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(["powershell"], 1, stdout="", stderr="Access Denied"),
            ):
                with self.assertRaises(RuntimeError):
                    _stop_ok_ap_processes()

        # launch_stack 捕获停止失败后，必须如实回报 restarted_ok_ap=False 与 error，绝不伪报成功
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            working = ok_dir / "data" / "apps" / "ok-ap" / "working"
            (working / "logs" / "mcp" / "connections").mkdir(parents=True)
            (working / "configs").mkdir(parents=True)
            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            (working / "logs" / "ok-script.log").write_text(
                "2026-12-10 INFO ok-script init\n2026-12-10 INFO update success, show copyright\n",
                encoding="utf-8",
            )
            (working / "configs" / "main_window.json").write_text(
                json.dumps({"last_version": "1.2.0"}),
                encoding="utf-8",
            )
            clock = _FakeClock()
            launched_tasks: list[str] = []

            def _fail_stop():
                raise RuntimeError("Stop-Process Access Denied")

            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=working / "logs" / "mcp" / "connections",
                game_exe=None,
                no_game=True,
                wait_mcp=2,
                poll_interval=2.0,
                ap_ok_inspector=lambda: ([], [4321]),
                task_launcher=lambda name, exe, args, cwd: launched_tasks.append(name),
                ok_ap_stopper=_fail_stop,
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertEqual(code, 2)
            rec = out["copyright_modal_recovery"]
            self.assertTrue(rec["triggered"])
            self.assertFalse(rec["restarted_ok_ap"])
            self.assertEqual(rec["attempts"], 1)
            self.assertIn("Access Denied", rec["error"])
            self.assertEqual(launched_tasks, [])

    def test_p0_2_interactive_task_ps_script_env_only_try_finally_and_unique_name(self):
        script = _build_interactive_task_ps_script()
        self.assertIn("$env:WEICOZ_TASK_NAME", script)
        self.assertIn("$env:WEICOZ_TASK_EXE", script)
        self.assertIn("$env:WEICOZ_TASK_ARGS", script)
        self.assertIn("$env:WEICOZ_TASK_WORKDIR", script)
        self.assertIn("try {", script)
        self.assertIn("finally {", script)
        self.assertIn("Unregister-ScheduledTask", script)
        self._assert_valid_powershell_syntax(self, script)

        n1 = _make_unique_task_name("Weicoz_Launch_OkAp_Tmp")
        n2 = _make_unique_task_name("Weicoz_Launch_OkAp_Tmp")
        self.assertNotEqual(n1, n2)
        self.assertIn(f"_{os.getpid()}_", n1)

        malicious_exe = "C:\\O'Connor\\app.exe'; Start-Process calc; '"
        captured: dict = {}

        def _fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch("subprocess.run", side_effect=_fake_run):
            _launch_via_interactive_task("Weicoz_Inject'Test", malicious_exe, "/c 'echo hi'", "C:\\O'Connor")

        # 脚本正文绝不包含任何用户输入，所有路径通过环境变量安全传递
        ps_body = captured["cmd"][-1]
        self.assertNotIn("Start-Process calc", ps_body)
        self.assertNotIn("O'Connor", ps_body)
        self.assertEqual(captured["kwargs"]["env"]["WEICOZ_TASK_EXE"], malicious_exe)
        self.assertEqual(captured["kwargs"]["timeout"], 30)

    def test_p1_1_process_queries_fail_closed_on_empty_zero_or_timeout(self):
        # 1) 空 stdout -> RuntimeError（绝不返回 [] 放行）
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess(["powershell"], 0, stdout="   ", stderr="")):
            with self.assertRaises(RuntimeError):
                _query_running_processes()

        # 2) 0 个进程 JSON "[]" -> RuntimeError
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess(["powershell"], 0, stdout="[]", stderr="")):
            with self.assertRaises(RuntimeError):
                _query_running_processes()

        # 3) TimeoutExpired -> RuntimeError 且必须带 timeout=15
        seen_timeouts: list = []

        def _timeout_run(cmd, **kwargs):
            seen_timeouts.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 15))

        with mock.patch("subprocess.run", side_effect=_timeout_run):
            with self.assertRaises(RuntimeError):
                _query_running_processes()
            with self.assertRaises(RuntimeError):
                _query_ap_and_ok_ap_processes()
        self.assertEqual(seen_timeouts, [15, 15])

        # 4) ap_ok_inspector 抛错时 launch_stack 必须 Fail-Closed 返回 3
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            ok_dir.mkdir()
            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=ok_dir / "conn",
                game_exe=None,
                no_game=False,
                allow_emulator_coexist=False,
                ap_ok_inspector=lambda: (_ for _ in ()).throw(RuntimeError("CIM timeout")),
            )
            self.assertEqual(code, 3)
            self.assertEqual(out["error_code"], "EMULATOR_CHECK_FAILED")

    def test_p1_2_copyright_modal_already_running_ignores_old_log_and_stale_mtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log_path = root / "ok-script.log"
            mw_path = root / "main_window.json"

            # 场景 A：旧日志有 copyright，但最新一次 ok-script init 之后没有 -> 绝不误杀
            log_path.write_text(
                "2026-12-08 INFO ok-script init\n"
                "2026-12-08 INFO update success, show copyright\n"
                "2026-12-10 INFO ok-script init\n"
                "2026-12-10 INFO loading OpenVINO...\n",
                encoding="utf-8",
            )
            mw_path.write_text(json.dumps({"last_version": "1.2.0"}), encoding="utf-8")
            res_after_init = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                previous_version="1.2.0",
                ok_ap_already_running=True,
            )
            self.assertFalse(res_after_init["blocked"])

            # 场景 B：日志无新 init 标记，但 main_window.json mtime 为 2 小时前 -> 绝不误杀
            log_path.write_text("2026-12-08 INFO update success, show copyright\n", encoding="utf-8")
            stale_now = mw_path.stat().st_mtime + 7200.0
            res_stale_mw = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                previous_version="1.2.0",
                previous_main_window_mtime=mw_path.stat().st_mtime,
                ok_ap_already_running=True,
                now_wall_time=stale_now,
            )
            self.assertFalse(res_stale_mw["blocked"])

            # 场景 C：最近一次 init 后出现 copyright 且 main_window.json 刚在 15s 前写入 -> 准确命中
            log_path.write_text(
                "2026-12-10 INFO ok-script init\n"
                "2026-12-10 INFO update success, show copyright\n",
                encoding="utf-8",
            )
            fresh_now = mw_path.stat().st_mtime + 15.0
            res_fresh = detect_copyright_modal_block(
                log_path=log_path,
                main_window_path=mw_path,
                mcp_ready=False,
                previous_version="1.2.0",
                previous_main_window_mtime=mw_path.stat().st_mtime,
                ok_ap_already_running=True,
                now_wall_time=fresh_now,
            )
            self.assertTrue(res_fresh["blocked"])

    def test_p1_3_scan_xingci_try_finally_returns_to_main_and_unparseable_fails_closed(self):
        # 1) 超时与异常退出均通过 finally 安全关闭角色页回主界面
        class _ReturningDailyTask(_FakeDailyTask):
            def __init__(self, *args, raise_on_ocr: bool = False, **kwargs):
                super().__init__(*args, **kwargs)
                self._raise_on_ocr = raise_on_ocr

            def send_key(self, key: str) -> None:
                super().send_key(key)
                if key == "esc":
                    self._on_main = True

            def ocr(self, frame: int) -> list[_FakeOcrBox]:
                if self._raise_on_ocr:
                    raise RuntimeError("OCR crash")
                return super().ocr(frame)

        clock1 = _FakeClock()
        task_timeout = _ReturningDailyTask([[_FakeOcrBox(900, 500, "加载中")]], clock1, start_on_main=True)
        payload_to = _exec_scan_xingci_snippet(
            build_scan_xingci_snippet([0.140], char_page_timeout_sec=2.0, poll_interval_sec=1.0),
            task_timeout,
            clock1,
        )
        self.assertFalse(payload_to["ok"])
        self.assertTrue(payload_to["on_main"])
        self.assertIn("esc", task_timeout.keys)

        clock2 = _FakeClock()
        task_exc = _ReturningDailyTask([[]], clock2, start_on_main=True, raise_on_ocr=True)
        payload_exc = _exec_scan_xingci_snippet(
            build_scan_xingci_snippet([0.140]),
            task_exc,
            clock2,
        )
        self.assertFalse(payload_exc["ok"])
        self.assertEqual(payload_exc["error_code"], "SCAN_XINGCI_EXCEPTION")
        self.assertTrue(payload_exc["on_main"])
        self.assertIn("esc", task_exc.keys)

        # 2) 不可解析或未显式 ok=True 的结果一律 Fail-Closed
        for bad_res in ("", "焚灼之域 plain text", "{}", '{"char_page_ready": true}', None):
            fake = _FakeMcpClient(responses=[{"state": "succeeded", "result": bad_res}])
            out, code = run_scan_xingci(fake, slots_count=4)
            self.assertEqual(code, 1, f"bad_res={bad_res!r} 必须 Fail-Closed 返回 1")
            self.assertFalse(out["ok"])
            self.assertEqual(out["recommended_stages"], [])

    def test_p1_4_local_ai_http_corrupt_json_non_dict_oserror_and_mcp_factory_error_degrade(self):
        class _FakeHttpResp:
            def __init__(self, body: str) -> None:
                self._buf = io.BytesIO(body.encode("utf-8"))

            def read(self) -> bytes:
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _FakeOpener:
            def __init__(self, body: str) -> None:
                self._body = body

            def open(self, req, timeout=30.0):
                return _FakeHttpResp(self._body)

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "screen.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            ai_http = LocalAiSuiteClient(
                cli_path=None,
                base_url="http://127.0.0.1:8100",
                auto_discover_cli=False,
            )

            # 1) HTTP 损坏 JSON -> 优雅降级退出码 3
            with mock.patch("urllib.request.build_opener", return_value=_FakeOpener("{broken-json")):
                res_bad = ai_http.locate(img, target="星赐")
            self.assertFalse(res_bad["ok"])
            self.assertEqual(res_bad["status"], "degraded")
            self.assertEqual(res_bad["upstream_exit_code"], LOCAL_AI_EXIT_FALLBACK)

            # 2) HTTP 非 dict JSON（如数组或字符串）-> 优雅降级退出码 3
            for non_dict_body in ("[1, 2, 3]", '"plain-string"'):
                with mock.patch("urllib.request.build_opener", return_value=_FakeOpener(non_dict_body)):
                    res_nd = ai_http.parse(img)
                self.assertFalse(res_nd["ok"])
                self.assertEqual(res_nd["status"], "degraded")
                self.assertEqual(res_nd["upstream_exit_code"], LOCAL_AI_EXIT_FALLBACK)

            # 3) HTTP 图片读取 OSError -> 优雅降级退出码 3
            missing_img = Path(tmp) / "does_not_exist.png"
            res_os = ai_http.locate(missing_img, target="星赐")
            self.assertFalse(res_os["ok"])
            self.assertEqual(res_os["upstream_exit_code"], LOCAL_AI_EXIT_FALLBACK)

            # 4) run_locate 中 mcp_client_factory() 抛异常 -> 优雅降级退出码 3（不 Traceback）
            out_loc, code_loc = run_locate(
                target="星赐",
                screenshot=None,
                local_ai_client=ai_http,
                game_running_checker=lambda: True,
                mcp_client_factory=lambda: (_ for _ in ()).throw(RuntimeError("no mcp conn file")),
            )
            self.assertEqual(code_loc, LOCAL_AI_EXIT_FALLBACK)
            self.assertEqual(out_loc["status"], "degraded")

            # 5) _try_one_shot_local_ai_locate 捕获 frame_capturer 异常不击穿主流程
            coords, rec = _try_one_shot_local_ai_locate(
                object(),
                local_ai_client=ai_http,
                target="星赐",
                roi_name="xingci_tab",
                frame_capturer=lambda c: (_ for _ in ()).throw(OSError("capture failed")),
            )
            self.assertIsNone(coords)
            self.assertEqual(rec["status"], "degraded")
            self.assertEqual(rec["upstream_exit_code"], LOCAL_AI_EXIT_FALLBACK)

    def test_p1_5_safe_roi_confidence_gate_and_missing_source_btn_readonly_diag(self):
        # 1) ROI 与置信度门禁单测
        ok_hit, _ = validate_locate_click_candidate(
            {"normalized": [0.20, 0.95], "score": 0.90},
            roi_name="xingci_tab",
        )
        self.assertTrue(ok_hit)

        bad_roi, reason_roi = validate_locate_click_candidate(
            {"normalized": [0.85, 0.20], "score": 0.99},
            roi_name="xingci_tab",
        )
        self.assertFalse(bad_roi)
        self.assertIn("ROI", reason_roi)

        bad_conf, reason_conf = validate_locate_click_candidate(
            {"normalized": [0.20, 0.95], "score": 0.40},
            roi_name="xingci_tab",
        )
        self.assertFalse(bad_conf)
        self.assertIn("置信度", reason_conf)

        no_conf, _ = validate_locate_click_candidate(
            {"normalized": [0.20, 0.95]},
            roi_name="xingci_tab",
        )
        self.assertFalse(no_conf)

        # 2) XINGCI_TAB_NOT_READY 时若 locate 返回越界坐标 -> 拒绝自动点击，绝不重试盲点
        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "tab_fail.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")

            def _bad_roi_runner(cmd, env, timeout):
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"x": 1600, "y": 200, "confidence": 0.95}),
                    stderr="",
                )

            ai_bad = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="http://127.0.0.1:8100",
                runner=_bad_roi_runner,
                auto_discover_cli=False,
            )
            fake_tab = _FakeMcpClient(responses=[{
                "state": "succeeded",
                "result": json.dumps({
                    "ok": False,
                    "error_code": "XINGCI_TAB_NOT_READY",
                    "char_page_ready": True,
                    "xingci_tab_ready": False,
                    "slots": [],
                }),
            }])
            out_rej, code_rej = run_scan_xingci(
                fake_tab,
                slots_count=4,
                local_ai_diag=True,
                local_ai_client=ai_bad,
                frame_capturer=lambda c: shot,
            )
            self.assertEqual(code_rej, 1)
            self.assertEqual(len(fake_tab.submitted_snippets), 1)
            self.assertTrue(out_rej["local_ai_diag"]["auto_click_rejected"])
            self.assertFalse(out_rej["local_ai_diag"]["auto_clicked"])

            # 3) missing_source_btn=True 时仅做只读诊断附注，绝不对已关闭弹窗发起盲点重试
            def _src_runner(cmd, env, timeout):
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({"x": 1350, "y": 760, "confidence": 0.92}),
                    stderr="",
                )

            ai_src = LocalAiSuiteClient(
                cli_path=Path(tmp) / "local_ai_suite.py",
                base_url="http://127.0.0.1:8100",
                runner=_src_runner,
                auto_discover_cli=False,
            )
            fake_src = _FakeMcpClient(responses=[{
                "state": "succeeded",
                "result": json.dumps({
                    "ok": True,
                    "char_page_ready": True,
                    "xingci_tab_ready": True,
                    "on_main": True,
                    "slots": [{
                        "slot": 1,
                        "missing_count": 1,
                        "missing_details": [{"info": ["炎鬃燃魂"], "sources": [], "missing_source_btn": True}],
                    }],
                }, ensure_ascii=False),
            }])
            out_src, code_src = run_scan_xingci(
                fake_src,
                slots_count=1,
                local_ai_diag=True,
                local_ai_client=ai_src,
                frame_capturer=lambda c: shot,
            )
            self.assertEqual(code_src, 0)
            self.assertEqual(len(fake_src.submitted_snippets), 1)
            self.assertTrue(out_src["local_ai_diag"]["read_only"])
            self.assertFalse(out_src["local_ai_diag"]["auto_clicked"])
            self.assertEqual(out_src["local_ai_diag"]["suggested_pixel"], [1350, 760])

    def test_p1_6_internal_ai_client_secrets_private_hostname_and_ipv6_redacted(self):
        priv_host = "ai-gw.corp.internal"
        priv_url = f"http://{priv_host}:8100"
        priv_tok = "tok-env-secret-654321"
        ipv6_addr = "[fd00:1234::5]:8100"

        def _leaky_subprocess(cmd, **kwargs):
            return subprocess.CompletedProcess(
                cmd,
                3,
                stdout="",
                stderr=f"connect failed {priv_host}:8100 via {ipv6_addr} Bearer {priv_tok}",
            )

        with tempfile.TemporaryDirectory() as tmp:
            shot = Path(tmp) / "fail.png"
            shot.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            with mock.patch.dict(
                os.environ,
                {"LOCAL_AI_SUITE_URL": priv_url, "LOCAL_AI_SUITE_TOKEN": priv_tok},
                clear=False,
            ):
                with mock.patch("subprocess.run", side_effect=_leaky_subprocess):
                    # 不显式传入 local_ai_client，触发函数内部新建 LocalAiSuiteClient()
                    fake_run = _FakeMcpClient(responses=[{
                        "state": "failed",
                        "error": f"TimeoutError hitting {priv_host} and {ipv6_addr} token={priv_tok}",
                    }])
                    res_run, code_run = run_daily_with_recovery(
                        fake_run,
                        homestead=True,
                        commission=False,
                        claim=False,
                        watch=True,
                        poll_interval=0.1,
                        local_ai_diag=True,
                        local_ai_client=None,
                        diag_screenshot=shot,
                    )
                    self.assertEqual(code_run, 1)
                    dumped_run = json.dumps(res_run, ensure_ascii=False)
                    self.assertNotIn(priv_host, dumped_run)
                    self.assertNotIn(priv_tok, dumped_run)
                    self.assertNotIn("fd00:1234::5", dumped_run)

                    fake_scan = _FakeMcpClient(responses=[{
                        "state": "succeeded",
                        "result": json.dumps({
                            "ok": False,
                            "error_code": "XINGCI_TAB_NOT_READY",
                            "error": f"err {priv_host} {ipv6_addr} {priv_tok}",
                            "char_page_ready": True,
                            "xingci_tab_ready": False,
                            "slots": [],
                        }),
                    }])
                    res_scan, code_scan = run_scan_xingci(
                        fake_scan,
                        slots_count=1,
                        local_ai_diag=True,
                        local_ai_client=None,
                        frame_capturer=lambda c: shot,
                    )
                    self.assertEqual(code_scan, 1)
                    dumped_scan = json.dumps(res_scan, ensure_ascii=False)
                    self.assertNotIn(priv_host, dumped_scan)
                    self.assertNotIn(priv_tok, dumped_scan)
                    self.assertNotIn("fd00:1234::5", dumped_scan)

    def test_p2_1_scan_xingci_dynamic_resolution_and_p2_2_missing_cmd_increments_attempts(self):
        # P2-1: 2560x1440 动态分辨率缩放
        class _FakeFrame2K:
            shape = (1440, 2560, 3)

        class _Task2K(_FakeDailyTask):
            def next_frame(self):
                idx = self.frame_calls
                self.frame_calls += 1
                self._last_idx = idx
                return _FakeFrame2K()

            def ocr(self, frame):
                idx = getattr(self, "_last_idx", 0)
                if idx < len(self._frames):
                    return self._frames[idx]
                return self._frames[-1]

        clock = _FakeClock()
        frames_2k = [
            [
                _FakeOcrBox(160, 80, "DETAILS", 120, 40),
                _FakeOcrBox(462, 1348, "星赐", 100, 40),  # center=(512, 1368) -> (0.200, 0.950)
            ],
            [
                _FakeOcrBox(1700, 220, "临阶度", 100, 30),
                _FakeOcrBox(1800, 560, "已赐予", 80, 30),
            ],
        ]
        task_2k = _Task2K(frames_2k, clock, start_on_main=True)
        payload_2k = _exec_scan_xingci_snippet(build_scan_xingci_snippet([0.140]), task_2k, clock)
        self.assertTrue(payload_2k["ok"])
        self.assertEqual(payload_2k["frame_size"], [2560, 1440])
        # 点击星赐页签使用 2560x1440 缩放坐标 (512, 1368)，而非硬编码 1920x1080
        self.assertEqual(task_2k.clicks[0], (512, 1368))

        # P2-2: ok-ap.cmd 缺失时递增 attempts=1，避免每 2s 重复刷盘检测
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            working = ok_dir / "data" / "apps" / "ok-ap" / "working"
            (working / "logs" / "mcp" / "connections").mkdir(parents=True)
            (working / "configs").mkdir(parents=True)
            # 故意不创建 ok-ap.cmd
            (working / "logs" / "ok-script.log").write_text(
                "2026-12-10 INFO ok-script init\n2026-12-10 INFO update success, show copyright\n",
                encoding="utf-8",
            )
            (working / "configs" / "main_window.json").write_text(
                json.dumps({"last_version": "1.2.0"}),
                encoding="utf-8",
            )
            clock_miss = _FakeClock()
            detect_calls = {"n": 0}
            orig_detect = detect_copyright_modal_block

            def _counting_detect(**kwargs):
                detect_calls["n"] += 1
                return orig_detect(**kwargs)

            with mock.patch("okap_daily.detect_copyright_modal_block", side_effect=_counting_detect):
                out_miss, code_miss = launch_stack(
                    ok_ap_dir=ok_dir,
                    conn_dir=working / "logs" / "mcp" / "connections",
                    game_exe=None,
                    no_game=True,
                    wait_mcp=10,
                    poll_interval=2.0,
                    ap_ok_inspector=lambda: ([], [7777]),
                    sleep_fn=clock_miss.sleep,
                    monotonic_fn=clock_miss.monotonic,
                )
            self.assertEqual(code_miss, 2)
            self.assertEqual(out_miss["copyright_modal_recovery"]["attempts"], 1)
            self.assertEqual(detect_calls["n"], 1)

    def test_dual_layout_path_resolvers_pyappify_and_source_fork(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_game_pyappify = str(root / "Games" / "AzurPromiliaA" / "AzurPromilia.exe")
            mock_game_source = str(root / "Games" / "AzurPromiliaB" / "AzurPromilia.exe")

            # 1) 传统 PyAppify 安装包布局：<OK_AP_DIR>/data/apps/ok-ap/working
            pkg_dir = root / "ok-ap"
            pkg_working = pkg_dir / "data" / "apps" / "ok-ap" / "working"
            (pkg_working / "configs").mkdir(parents=True)
            (pkg_working / "logs").mkdir(parents=True)
            (pkg_working / "configs" / "devices.json").write_text(
                json.dumps({"pc_full_path": mock_game_pyappify}),
                encoding="utf-8",
            )
            (pkg_working / "logs" / "ok-script.log").write_text("init\n", encoding="utf-8")
            (pkg_working / "configs" / "main_window.json").write_text(
                json.dumps({"last_version": "1.2.0"}),
                encoding="utf-8",
            )

            # 2) 源码/Fork 根目录布局（如 ok-ap-plus）：根目录含 main.py
            src_dir = root / "ok-ap-plus"
            (src_dir / "configs").mkdir(parents=True)
            (src_dir / "logs").mkdir(parents=True)
            (src_dir / "main.py").write_text("print('ok-ap-plus')\n", encoding="utf-8")
            (src_dir / "configs" / "devices.json").write_text(
                json.dumps({"pc_full_path": mock_game_source}),
                encoding="utf-8",
            )

            # 3) 空目录（两者皆无）：保持返回传统 working 路径兼容旧提示
            empty_dir = root / "ok-ap-empty"
            empty_dir.mkdir(parents=True)

            # 4) 混合目录（同时存在 working 与 main.py）：优先 PyAppify 布局向后兼容
            hybrid_dir = root / "ok-ap-hybrid"
            hybrid_working = hybrid_dir / "data" / "apps" / "ok-ap" / "working"
            hybrid_working.mkdir(parents=True)
            (hybrid_dir / "main.py").write_text("# hybrid\n", encoding="utf-8")

            clean_env = {
                k: v for k, v in os.environ.items()
                if k not in ("OK_AP_MCP_CONN_DIR", "AZUR_PROMILIA_EXE", "OK_AP_DIR")
            }
            with mock.patch.dict(os.environ, clean_env, clear=True):
                # PyAppify 布局断言
                self.assertEqual(resolve_working_dir(pkg_dir), pkg_working)
                self.assertEqual(
                    resolve_mcp_conn_dir(pkg_dir),
                    pkg_working / "logs" / "mcp" / "connections",
                )
                self.assertEqual(resolve_game_exe(pkg_dir), Path(mock_game_pyappify))
                self.assertEqual(
                    resolve_ok_script_log_path(pkg_dir),
                    pkg_working / "logs" / "ok-script.log",
                )
                self.assertEqual(
                    resolve_main_window_config_path(pkg_dir),
                    pkg_working / "configs" / "main_window.json",
                )

                # 源码/Fork 布局断言（日志文件与 main_window.json 尚未落盘时也应指向根目录布局）
                self.assertEqual(resolve_working_dir(src_dir), src_dir)
                self.assertEqual(
                    resolve_mcp_conn_dir(src_dir),
                    src_dir / "logs" / "mcp" / "connections",
                )
                self.assertEqual(resolve_game_exe(src_dir), Path(mock_game_source))
                self.assertEqual(
                    resolve_ok_script_log_path(src_dir),
                    src_dir / "logs" / "ok-script.log",
                )
                self.assertEqual(
                    resolve_main_window_config_path(src_dir),
                    src_dir / "configs" / "main_window.json",
                )

                # 源码/Fork 布局落盘日志与 main_window.json 后断言
                (src_dir / "logs" / "ok-script.log").write_text("ok-script init\n", encoding="utf-8")
                (src_dir / "configs" / "main_window.json").write_text(
                    json.dumps({"last_version": "2.0.0"}),
                    encoding="utf-8",
                )
                self.assertEqual(
                    resolve_ok_script_log_path(src_dir),
                    src_dir / "logs" / "ok-script.log",
                )
                self.assertEqual(
                    resolve_main_window_config_path(src_dir),
                    src_dir / "configs" / "main_window.json",
                )

                # 空目录回退 & 混合目录优先级
                self.assertEqual(
                    resolve_working_dir(empty_dir),
                    empty_dir / "data" / "apps" / "ok-ap" / "working",
                )
                self.assertEqual(resolve_working_dir(hybrid_dir), hybrid_working)

    def test_source_fork_launch_spec_and_launch_stack_with_copyright_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1) PyAppify 布局 -> cmd.exe /c "<ok-ap.cmd>"
            pkg_dir = root / "ok-ap"
            pkg_dir.mkdir(parents=True)
            pkg_cmd = pkg_dir / "ok-ap.cmd"
            pkg_cmd.write_text("@echo off\n", encoding="utf-8")
            self.assertEqual(
                resolve_ok_ap_launch_spec(pkg_dir),
                ("cmd.exe", f'/c "{pkg_cmd}"', str(pkg_dir)),
            )

            # 2) 源码/Fork 布局 -> 优先 .venv/Scripts/pythonw.exe "<main.py>"
            src_dir = root / "ok-ap-plus"
            (src_dir / ".venv" / "Scripts").mkdir(parents=True)
            (src_dir / "logs" / "mcp" / "connections").mkdir(parents=True)
            (src_dir / "configs").mkdir(parents=True)
            main_py = src_dir / "main.py"
            main_py.write_text("# ok-ap-plus entry\n", encoding="utf-8")
            venv_pyw = src_dir / ".venv" / "Scripts" / "pythonw.exe"
            venv_py = src_dir / ".venv" / "Scripts" / "python.exe"
            venv_py.write_text("", encoding="utf-8")
            self.assertEqual(
                resolve_ok_ap_launch_spec(src_dir),
                (str(venv_py), f'"{main_py}"', str(src_dir)),
            )
            venv_pyw.write_text("", encoding="utf-8")
            self.assertEqual(
                resolve_ok_ap_launch_spec(src_dir),
                (str(venv_pyw), f'"{main_py}"', str(src_dir)),
            )

            # 3) 源码/Fork 布局缺失虚拟环境且无 ok-ap.cmd -> 返回 None 且 launch_stack 友好报错
            bare_src = root / "ok-ap-bare"
            bare_src.mkdir(parents=True)
            (bare_src / "main.py").write_text("# bare\n", encoding="utf-8")
            self.assertIsNone(resolve_ok_ap_launch_spec(bare_src))
            with self.assertRaises(SystemExit) as ctx_err:
                launch_stack(
                    ok_ap_dir=bare_src,
                    conn_dir=bare_src / "logs" / "mcp" / "connections",
                    game_exe=None,
                    no_game=True,
                    ap_ok_inspector=lambda: ([], []),
                )
            self.assertIn("pythonw.exe", str(ctx_err.exception))

            # 4) 源码/Fork 布局 launch_stack 首次启动 + 升级版权弹窗 1 次安全重启自愈
            clock = _FakeClock()
            launched_calls: list[tuple[str, str, str, str]] = []
            stopped_calls: list[int] = []
            conn_dir = src_dir / "logs" / "mcp" / "connections"

            def _fake_launch(name: str, exe: str, args: str, workdir: str) -> None:
                launched_calls.append((name, exe, args, workdir))
                if len(launched_calls) == 1:
                    (src_dir / "logs" / "ok-script.log").write_text(
                        "2026-12-11 INFO ok-script init\n"
                        "2026-12-11 INFO update success, show copyright\n",
                        encoding="utf-8",
                    )
                    (src_dir / "configs" / "main_window.json").write_text(
                        json.dumps({"last_version": "2.0.1"}),
                        encoding="utf-8",
                    )
                elif len(launched_calls) == 2:
                    (conn_dir / "9001-12345.json").write_text(
                        json.dumps({"url": "http://127.0.0.1:12345/mcp", "pid": 9001, "token": "tok-test-9001"}),
                        encoding="utf-8",
                    )

            def _fake_stop() -> list[int]:
                stopped_calls.append(1)
                return [9000]

            out, code = launch_stack(
                ok_ap_dir=src_dir,
                conn_dir=conn_dir,
                game_exe=None,
                no_game=True,
                wait_mcp=10,
                poll_interval=1.0,
                restart_settle_sec=0.0,
                ap_ok_inspector=lambda: ([], []),
                task_launcher=_fake_launch,
                ok_ap_stopper=_fake_stop,
                pid_alive_checker=lambda pid: pid == 9001,
                mcp_prober=lambda url, token: (True, None),
                sleep_fn=clock.sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertEqual(code, 0)
            self.assertTrue(out["ok"])
            self.assertTrue(out["mcp_ready"])
            self.assertEqual(len(launched_calls), 2)
            self.assertEqual(launched_calls[0][1:], (str(venv_pyw), f'"{main_py}"', str(src_dir)))
            self.assertEqual(launched_calls[1][1:], (str(venv_pyw), f'"{main_py}"', str(src_dir)))
            self.assertEqual(len(stopped_calls), 1)
            self.assertTrue(out["copyright_modal_recovery"]["recovered"])
            self.assertFalse(out["copyright_modal_recovery"]["killed_game"])

    def test_process_query_and_stop_scripts_match_pythonw_and_python_without_collateral(self):
        query_script = _build_query_ap_and_ok_ap_ps_script()
        stop_script = _build_stop_ok_ap_ps_script([1234, 5678])

        for ps in (query_script, stop_script):
            self.assertIn("pythonw.exe", ps)
            self.assertIn("python.exe", ps)
            self.assertIn("*ok-ap*", ps)
            self.assertIn("*okap_daily.py*", ps)
            self.assertIn("AzurPromilia*", ps)
            self.assertIsNone(re.search(r"\$pid\b", ps, re.IGNORECASE))
            self._assert_valid_powershell_syntax(self, ps)

        # Windows 下直接用 PowerShell 评估与脚本一致的进程过滤条件，离线校验不误伤无关进程
        if os.name == "nt":
            eval_ps = (
                "$procs = @("
                "  [pscustomobject]@{ ProcessId = 101; Name = 'pythonw.exe'; CommandLine = '\"D:\\tools\\ok-ap\\data\\apps\\ok-ap\\pythonw.exe\" main.py' },"
                "  [pscustomobject]@{ ProcessId = 102; Name = 'pythonw.exe'; CommandLine = '\"C:\\dev\\ok-ap-plus\\.venv\\Scripts\\pythonw.exe\" main.py' },"
                "  [pscustomobject]@{ ProcessId = 103; Name = 'python.exe';  CommandLine = '\"C:\\dev\\ok-ap-plus\\.venv\\Scripts\\python.exe\" main.py' },"
                "  [pscustomobject]@{ ProcessId = 201; Name = 'AzurPromilia.exe'; CommandLine = '\"D:\\Games\\AzurPromilia\\AzurPromilia.exe\" -start=ok-ap' },"
                "  [pscustomobject]@{ ProcessId = 202; Name = 'python.exe';  CommandLine = 'python okap_daily.py --ok-ap-dir C:\\dev\\ok-ap-plus launch' },"
                "  [pscustomobject]@{ ProcessId = 203; Name = 'python.exe';  CommandLine = 'python C:\\dev\\other_app\\main.py' },"
                "  [pscustomobject]@{ ProcessId = 204; Name = 'pythonw.exe'; CommandLine = '\"C:\\dev\\ok-ww\\.venv\\Scripts\\pythonw.exe\" main.py' }"
                "); "
                "$matched = @($procs | Where-Object { "
                "  ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') "
                "  -and $_.Name -notlike 'AzurPromilia*' "
                "  -and $_.CommandLine -like '*ok-ap*' "
                "  -and $_.CommandLine -notlike '*okap_daily.py*' "
                "} | ForEach-Object { [int]$_.ProcessId }); "
                "$matched | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", eval_ps],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            self.assertEqual(json.loads(proc.stdout.strip()), [101, 102, 103])

    # ------------------------------------------------------------------
    # v1.3.0 升级单测与对抗用例
    # ------------------------------------------------------------------

    @staticmethod
    def _build_fake_daily_runtime(
        *,
        clock: _FakeClock,
        hwnd: int = 987654,
        with_mouse_module: bool = True,
        ensure_main_side_effect=None,
        home_daily_side_effect=None,
        mill_config: dict | None = None,
        mill_side_effect=None,
        order_rounds: list[list] | None = None,
        seed_requested: list[str] | None = None,
        commission_side_effect=None,
        claim_side_effect=None,
        page_appear_fn=None,
        ocr_frames: list[list[_FakeOcrBox]] | None = None,
    ) -> dict:
        """构建离线模拟 ok-ap 运行时，用于真实 exec 验证生成的 MCP 代码片段。"""
        events: list[str] = []
        fg_calls: list[tuple[int, bool]] = []
        ui_ensure_calls: list[str] = []

        src_mod = types.ModuleType("src")
        tasks_mod = types.ModuleType("src.tasks")
        onetime_mod = types.ModuleType("src.tasks.onetime")
        daily_mod = types.ModuleType("src.tasks.onetime.daily_task")
        home_mod = types.ModuleType("src.tasks.onetime.home_daily_task")
        mill_mod = types.ModuleType("src.tasks.onetime.home_mill_task")
        order_mod = types.ModuleType("src.tasks.onetime.home_order_task")
        seed_mod = types.ModuleType("src.tasks.onetime.seed_shop_task")
        comm_mod = types.ModuleType("src.tasks.onetime.commission_daily_task")
        claim_mod = types.ModuleType("src.tasks.onetime.claim_daily_task")
        data_mod = types.ModuleType("src.data")
        page_mod = types.ModuleType("src.data.page")

        class PageNotFoundError(Exception):
            pass

        class _FakePage:
            def __init__(self, name: str) -> None:
                self.name = name

            def __repr__(self) -> str:
                return f"Page({self.name})"

        page_main = _FakePage("page_main")
        page_home = _FakePage("page_home")
        page_menu = _FakePage("page_menu")
        page_commission = _FakePage("page_commission")
        page_commission_daily_material = _FakePage("page_commission_daily_material")
        page_commission_daily_boss = _FakePage("page_commission_daily_boss")
        page_commission_daily_equipment = _FakePage("page_commission_daily_equipment")
        page_active = _FakePage("page_active")
        page_big_month_card = _FakePage("page_big_month_card")

        page_mod.PageNotFoundError = PageNotFoundError
        page_mod.page_main = page_main
        page_mod.page_home = page_home
        page_mod.page_menu = page_menu
        page_mod.page_commission = page_commission
        page_mod.page_commission_daily_material = page_commission_daily_material
        page_mod.page_commission_daily_boss = page_commission_daily_boss
        page_mod.page_commission_daily_equipment = page_commission_daily_equipment
        page_mod.page_active = page_active
        page_mod.page_big_month_card = page_big_month_card

        state = {
            "current_page": page_main,
            "frame_idx": 0,
            "ensure_main_calls": [],
            "mill_seen_configs": [],
            "order_submitted": [],
            "order_produce_calls": 0,
            "order_wait_existing_calls": 0,
            "order_run_calls": 0,
            "order_scan_calls": 0,
            "seed_run_calls": 0,
            "seed_clicks": 0,
            "commission_run_calls": 0,
            "claim_run_calls": 0,
        }
        frames_pool = list(ocr_frames or [[]])

        class _BaseFakeTask:
            def __init__(self) -> None:
                self.executor = _FakeExecutor()
                self.safe_box = (0.5, 0.9)
                self.clicks: list = []
                self.keys: list[str] = []
                self.config: dict = {}

            def get_game_hwnd(self) -> int:
                return hwnd

            def sleep(self, sec: float) -> None:
                clock.sleep(sec)

            def next_frame(self):
                idx = state["frame_idx"]
                state["frame_idx"] += 1
                return idx

            def ocr(self, frame=None):
                idx = frame if isinstance(frame, int) else 0
                if idx < len(frames_pool):
                    return frames_pool[idx]
                return frames_pool[-1] if frames_pool else []

            def click(self, *args, **kwargs):
                self.clicks.append(args)
                return True

            def send_key(self, key: str, **kwargs):
                self.keys.append(key)

            def box_of_screen(self, x1, y1, x2, y2):
                return (x1, y1, x2, y2)

            def ui_page_appear(self, page) -> bool:
                if page_appear_fn is not None:
                    return bool(page_appear_fn(page, state, clock))
                return state["current_page"] is page

            def ui_ensure(self, page, time_out=30.0) -> bool:
                ui_ensure_calls.append(getattr(page, "name", str(page)))
                state["current_page"] = page
                return True

        class DailyTask(_BaseFakeTask):
            def ensure_main(self, esc=True, time_out=90, after_sleep=0):
                state["ensure_main_calls"].append(time_out)
                events.append("ensure_main")
                if ensure_main_side_effect is not None:
                    return ensure_main_side_effect(self, state, clock, time_out)
                state["current_page"] = page_main
                return None

        class HomeDailyTask(_BaseFakeTask):
            def run_home_daily(self):
                events.append("homestead")
                if home_daily_side_effect is not None:
                    return home_daily_side_effect(self, state)
                state["current_page"] = page_main

        class HomeMillTask(_BaseFakeTask):
            def __init__(self) -> None:
                super().__init__()
                self.config = dict(
                    mill_config if mill_config is not None else {"循环执行": True, "先执行家园每日收菜": True}
                )
                self.total_started = 0

            def run(self):
                events.append("mill")
                state["mill_seen_configs"].append(dict(self.config))
                if mill_side_effect is not None:
                    return mill_side_effect(self, state)
                self.total_started = 2

        class HomeOrderTask(_BaseFakeTask):
            def _board(self):
                state["current_page"] = "page_home_order"

            def _scan_board(self):
                idx = state["order_scan_calls"]
                state["order_scan_calls"] += 1
                if not order_rounds:
                    return []
                if idx < len(order_rounds):
                    return list(order_rounds[idx])
                return list(order_rounds[-1])

            def _submit(self, card):
                if not events or events[-1] != "orders":
                    events.append("orders")
                state["order_submitted"].append(card)
                return True

            def _produce(self, *args, **kwargs):
                state["order_produce_calls"] += 1
                raise AssertionError("严禁调用 HomeOrderTask._produce()")

            def _wait_existing(self, *args, **kwargs):
                state["order_wait_existing_calls"] += 1
                raise AssertionError("严禁调用 HomeOrderTask._wait_existing()")

            def run(self):
                state["order_run_calls"] += 1
                raise AssertionError("严禁调用 HomeOrderTask.run()")

        class SeedShopTask(_BaseFakeTask):
            def _requested(self):
                return list(seed_requested or [])

            def click(self, *args, **kwargs):
                state["seed_clicks"] += 1
                return super().click(*args, **kwargs)

            def run(self):
                events.append("seed_shop")
                state["seed_run_calls"] += 1

        class CommissionDailyTask(_BaseFakeTask):
            def __init__(self) -> None:
                super().__init__()
                self.config = {"选择委托": "焚灼之域", "使用游戏内自动战斗": True}

            @property
            def commission_name(self):
                return self.config["选择委托"]

            @property
            def commission_type(self):
                return "daily_boss"

            def _game_auto_combat_enabled(self, frame):
                return None

            def _finish_commission(self, auto_flag, cost):
                pass

            def run(self):
                state["commission_run_calls"] += 1
                if not events or events[-1] != "commission":
                    events.append("commission")
                if commission_side_effect is not None:
                    return commission_side_effect(self, state, clock, PageNotFoundError)
                state["current_page"] = page_main

        class ClaimDailyTask(_BaseFakeTask):
            def run(self):
                events.append("claim")
                state["claim_run_calls"] += 1
                if claim_side_effect is not None:
                    return claim_side_effect(self, state)
                state["current_page"] = page_main

            def claim_big_month_card(self):
                events.append("claim_big_month_card")
                state["current_page"] = page_main

        daily_mod.DailyTask = DailyTask
        home_mod.HomeDailyTask = HomeDailyTask
        mill_mod.HomeMillTask = HomeMillTask
        order_mod.HomeOrderTask = HomeOrderTask
        seed_mod.SeedShopTask = SeedShopTask
        comm_mod.CommissionDailyTask = CommissionDailyTask
        comm_mod.COMMISSION_COSTS = {"daily_material": 30, "daily_boss": 30, "daily_equipment": 40}
        claim_mod.ClaimDailyTask = ClaimDailyTask

        instances = {
            DailyTask: DailyTask(),
            HomeDailyTask: HomeDailyTask(),
            HomeMillTask: HomeMillTask(),
            HomeOrderTask: HomeOrderTask(),
            SeedShopTask: SeedShopTask(),
            CommissionDailyTask: CommissionDailyTask(),
            ClaimDailyTask: ClaimDailyTask(),
        }

        class _FakeSelf:
            def get_task_by_class(self, cls):
                return instances.get(cls)

        fake_modules: dict = {
            "src": src_mod,
            "src.tasks": tasks_mod,
            "src.tasks.onetime": onetime_mod,
            "src.tasks.onetime.daily_task": daily_mod,
            "src.tasks.onetime.home_daily_task": home_mod,
            "src.tasks.onetime.home_mill_task": mill_mod,
            "src.tasks.onetime.home_order_task": order_mod,
            "src.tasks.onetime.seed_shop_task": seed_mod,
            "src.tasks.onetime.commission_daily_task": comm_mod,
            "src.tasks.onetime.claim_daily_task": claim_mod,
            "src.data": data_mod,
            "src.data.page": page_mod,
        }
        if with_mouse_module:
            inter_mod = types.ModuleType("src.interaction")
            mouse_mod = types.ModuleType("src.interaction.mouse")

            def _fake_ensure_foreground(h, *, activate=True):
                fg_calls.append((int(h), bool(activate)))
                return True

            mouse_mod.ensure_foreground = _fake_ensure_foreground
            fake_modules["src.interaction"] = inter_mod
            fake_modules["src.interaction.mouse"] = mouse_mod

        return {
            "self_obj": _FakeSelf(),
            "modules": fake_modules,
            "instances": instances,
            "classes": {
                "DailyTask": DailyTask,
                "HomeDailyTask": HomeDailyTask,
                "HomeMillTask": HomeMillTask,
                "HomeOrderTask": HomeOrderTask,
                "SeedShopTask": SeedShopTask,
                "CommissionDailyTask": CommissionDailyTask,
                "ClaimDailyTask": ClaimDailyTask,
            },
            "pages": {
                "page_main": page_main,
                "page_home": page_home,
                "page_menu": page_menu,
                "page_commission": page_commission,
                "page_active": page_active,
            },
            "events": events,
            "fg_calls": fg_calls,
            "ui_ensure_calls": ui_ensure_calls,
            "state": state,
        }

    def test_v130_stale_mcp_conn_skipped_pruned_alive_probed_and_mcp_client_selection(self):
        self.assertEqual(SKILL_VERSION, "1.3.0")
        self.assertEqual(DEFAULT_WAIT_MCP_SEC, 180)
        self.assertTrue(is_pid_alive(os.getpid()))
        self.assertFalse(is_pid_alive(0))
        self.assertFalse(is_pid_alive(-42))

        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap"
            ok_dir.mkdir(parents=True)
            (ok_dir / "ok-ap.cmd").write_text("@echo off\n", encoding="utf-8")
            conn_dir = ok_dir / "logs" / "mcp" / "connections"
            conn_dir.mkdir(parents=True)

            # 创建死 PID（较新 mtime）与存活 PID（稍旧 mtime）
            alive_file = conn_dir / "2222-8002.json"
            dead_file = conn_dir / "1111-8001.json"
            dead_tok = "tok-dead-secret-1111"
            alive_tok = "tok-alive-secret-2222"
            alive_file.write_text(
                json.dumps({"url": "http://127.0.0.1:8002/mcp", "pid": 2222, "token": alive_tok}),
                encoding="utf-8",
            )
            dead_file.write_text(
                json.dumps({"url": "http://127.0.0.1:8001/mcp", "pid": 1111, "token": dead_tok}),
                encoding="utf-8",
            )
            os.utime(alive_file, (1700000100, 1700000100))
            os.utime(dead_file, (1700000200, 1700000200))

            self.assertEqual(extract_conn_pid(dead_file, None), 1111)

            # 1) discover_mcp_connections 过滤死 PID，仅返回存活 PID
            live, stale = discover_mcp_connections(conn_dir, pid_alive_checker=lambda pid: pid == 2222)
            self.assertEqual([c["pid"] for c in live], [2222])
            self.assertEqual([s["pid"] for s in stale], [1111])
            self.assertTrue(dead_file.exists())

            # 2) McpClient 优先跳过更新但死掉的 1111，选中存活的 2222（回环地址经 ProxyHandler({}) 绕过系统代理）
            init_urls: list[str] = []

            class _FakeResp:
                status = 200
                headers = {"mcp-session-id": "sid-2222"}

                def read(self) -> bytes:
                    return b'data: {"jsonrpc":"2.0","id":1,"result":{"serverInfo":{"name":"ok-ap"}}}\n'

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            class _FakeLoopbackOpener:
                def open(self, req, timeout=30):
                    init_urls.append(req.full_url)
                    return _FakeResp()

            with mock.patch("urllib.request.build_opener", return_value=_FakeLoopbackOpener()):
                cli = McpClient(conn_dir, pid_alive_checker=lambda pid: pid == 2222)
            self.assertEqual(cli.pid, 2222)
            self.assertEqual(cli.url, "http://127.0.0.1:8002/mcp")
            self.assertEqual(init_urls[0], "http://127.0.0.1:8002/mcp")
            self.assertEqual(len(cli.skipped_stale_connections), 1)

            # 全部为死 PID 时 McpClient 抛出明确 RuntimeError
            with self.assertRaises(RuntimeError) as ctx_dead:
                McpClient(conn_dir, pid_alive_checker=lambda pid: False)
            self.assertIn("陈旧连接文件", str(ctx_dead.exception))

            # 3) launch_stack：仅有死 PID 时绝不提前返回 mcp_ready=True；存活 PID 须经探活成功才就绪
            alive_file.unlink()
            clock = _FakeClock()
            probe_attempts = {"n": 0}
            poll_step = {"n": 0}

            def _fake_sleep(sec: float) -> None:
                clock.sleep(sec)
                poll_step["n"] += 1
                if poll_step["n"] == 2:
                    # 第 2 轮写入新存活 PID 连接文件，但首次探活故意失败（服务监听未就绪）
                    alive_file.write_text(
                        json.dumps({"url": "http://127.0.0.1:8002/mcp", "pid": 2222, "token": alive_tok}),
                        encoding="utf-8",
                    )

            def _fake_probe(url: str, token: str):
                probe_attempts["n"] += 1
                if probe_attempts["n"] == 1:
                    return False, f"Connection refused Bearer {token}"
                return True, None

            out, code = launch_stack(
                ok_ap_dir=ok_dir,
                conn_dir=conn_dir,
                game_exe=None,
                no_game=True,
                wait_mcp=180,
                prune_stale_mcp=True,
                poll_interval=2.0,
                ap_ok_inspector=lambda: ([], [2222]),
                pid_alive_checker=lambda pid: pid == 2222,
                mcp_prober=_fake_probe,
                sleep_fn=_fake_sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertEqual(code, 0)
            self.assertTrue(out["mcp_ready"])
            self.assertEqual(out["wait_mcp_sec"], 180)
            self.assertEqual(out["mcp_connection"]["pid"], 2222)
            self.assertEqual(probe_attempts["n"], 2)
            self.assertFalse(dead_file.exists())  # prune_stale_mcp=True 已清理死 PID 文件
            self.assertTrue(alive_file.exists())
            dumped = json.dumps(out, ensure_ascii=False)
            self.assertNotIn(dead_tok, dumped)
            self.assertNotIn(alive_tok, dumped)

            # 4) probe_mcp_connection 真实解析 SSE/JSON 及脱敏失败原因
            class _ProbeOpener:
                def __init__(self, body: str) -> None:
                    self._body = body

                def open(self, req, timeout=5.0):
                    r = _FakeResp()
                    r.read = lambda: self._body.encode("utf-8")
                    return r

            with mock.patch(
                "urllib.request.build_opener",
                return_value=_ProbeOpener('data: {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05"}}\n'),
            ):
                ok_p, err_p = probe_mcp_connection("http://127.0.0.1:8002/mcp", alive_tok)
            self.assertTrue(ok_p)
            self.assertIsNone(err_p)

            with mock.patch(
                "urllib.request.build_opener",
                return_value=_ProbeOpener(f'{{"jsonrpc":"2.0","id":1,"error":"unauthorized Bearer {alive_tok}"}}'),
            ):
                ok_bad, err_bad = probe_mcp_connection("http://127.0.0.1:8002/mcp", alive_tok)
            self.assertFalse(ok_bad)
            self.assertIsNotNone(err_bad)
            self.assertNotIn(alive_tok, err_bad or "")

    def test_v130_foreground_guard_prefers_ensure_foreground_and_falls_back_on_import_error(self):
        # 1) 存在 src.interaction.mouse.ensure_foreground 时优先调用 ensure_foreground(hwnd, activate=True)
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(clock=clock1, hwnd=556677, with_mouse_module=True)
        snippet_daily = build_daily_run_snippet(homestead=True, commission=False, claim=False)
        self.assertIn("from src.interaction.mouse import ensure_foreground", snippet_daily)
        self.assertIn("ensure_foreground(hwnd, activate=True)", snippet_daily)

        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet_daily, "<daily_fg_ok>", "exec"), ns1)
        self.assertGreaterEqual(len(rt1["fg_calls"]), 2)
        self.assertTrue(all(call == (556677, True) for call in rt1["fg_calls"]))
        # 成功调用 ensure_foreground 时无需退回 activate()
        d1 = rt1["instances"][rt1["classes"]["DailyTask"]]
        self.assertEqual(d1.executor.interaction.activated, 0)

        # 2) 旧版 ok-ap 无 src.interaction.mouse 时优雅回退 interaction.activate()
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(clock=clock2, hwnd=556677, with_mouse_module=False)
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet_daily, "<daily_fg_fallback>", "exec"), ns2)
        d2 = rt2["instances"][rt2["classes"]["DailyTask"]]
        self.assertGreaterEqual(d2.executor.interaction.activated, 1)

        # 3) scan-xingci 与 big_month_card_recovery 同样内置 ensure_foreground(hwnd, activate=True)
        scan_snippet = build_scan_xingci_snippet([0.140])
        bmc_snippet = build_big_month_card_recovery_snippet()
        self.assertIn("ensure_foreground(hwnd, activate=True)", scan_snippet)
        self.assertIn("ensure_foreground(hwnd, activate=True)", bmc_snippet)

    def test_v130_ensure_main_cold_login_wgc_fallback_check_and_bounded_retry(self):
        # 1) 首次 ensure_main(time_out=150) 成功，且严格在 homestead 之前执行
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(clock=clock1)
        snippet = build_daily_run_snippet(homestead=True, commission=False, claim=False)
        self.assertIn("ENSURE_MAIN_TIMEOUT = 150.0", snippet)
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<em_ok>", "exec"), ns1)
        self.assertEqual(rt1["state"]["ensure_main_calls"], [150.0])
        self.assertEqual(rt1["events"][:2], ["ensure_main", "homestead"])
        self.assertEqual(ns1["summary"]["ensure_main"], "ok")

        # 2) 首次因 WGC->BitBlt 回退超时抛错，但二次核验 ui_page_appear(page_main) 为 True -> 立即恢复
        clock2 = _FakeClock()

        def _wgc_timeout_but_already_main(task, st, clk, timeout):
            st["current_page"] = rt2["pages"]["page_main"]
            raise RuntimeError("Failed to ensure main.")

        rt2 = self._build_fake_daily_runtime(clock=clock2, ensure_main_side_effect=_wgc_timeout_but_already_main)
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet, "<em_check_recover>", "exec"), ns2)
        self.assertEqual(rt2["state"]["ensure_main_calls"], [150.0])
        self.assertEqual(ns2["summary"]["ensure_main"], "recovered:ui_page_appear_check")
        self.assertEqual(ns2["summary"]["homestead"], "ok")

        # 3) 首次失败且不在主界面 -> 最多 1 次有界重试后成功
        clock3 = _FakeClock()

        def _retry_once_then_ok(task, st, clk, timeout):
            if len(st["ensure_main_calls"]) == 1:
                st["current_page"] = None
                raise RuntimeError("WGC capture timeout")
            st["current_page"] = rt3["pages"]["page_main"]

        rt3 = self._build_fake_daily_runtime(clock=clock3, ensure_main_side_effect=_retry_once_then_ok)
        ns3 = {"self": rt3["self_obj"]}
        with mock.patch.dict(sys.modules, rt3["modules"]):
            with mock.patch("time.monotonic", side_effect=clock3.monotonic):
                exec(compile(snippet, "<em_retry_ok>", "exec"), ns3)
        self.assertEqual(len(rt3["state"]["ensure_main_calls"]), 2)
        self.assertEqual(ns3["summary"]["ensure_main"], "recovered:retry")
        self.assertEqual(ns3["summary"]["ensure_main_attempts"], 2)

        # 4) 连续两次均失败且不在主界面 -> 严格限制最多重试 1 次（共 2 次）并抛出异常
        clock4 = _FakeClock()

        def _always_fail(task, st, clk, timeout):
            st["current_page"] = None
            raise RuntimeError("still stuck on login")

        rt4 = self._build_fake_daily_runtime(clock=clock4, ensure_main_side_effect=_always_fail)
        ns4 = {"self": rt4["self_obj"]}
        with self.assertRaises(RuntimeError):
            with mock.patch.dict(sys.modules, rt4["modules"]):
                with mock.patch("time.monotonic", side_effect=clock4.monotonic):
                    exec(compile(snippet, "<em_retry_exhausted>", "exec"), ns4)
        self.assertEqual(len(rt4["state"]["ensure_main_calls"]), 2)

    def test_v130_f4_commission_5s_fade_grace_retries_and_times_out_cleanly(self):
        # 1) 首次抛 PageNotFoundError("Unknown page.")，前 3 次轮询未到，第 4 次（2.0s 内）到达 page_commission -> 立即重试成功
        clock1 = _FakeClock()
        poll_hits = {"n": 0}

        def _comm_fade_once(task, st, clk, pnf_cls):
            if st["commission_run_calls"] == 1:
                st["current_page"] = None
                raise pnf_cls("Unknown page.")
            st["current_page"] = rt1["pages"]["page_main"]

        def _appear_after_fade(page, st, clk):
            if st["commission_run_calls"] == 1 and page is rt1["pages"]["page_commission"]:
                poll_hits["n"] += 1
                if poll_hits["n"] >= 4:
                    st["current_page"] = page
                    return True
                return False
            return st["current_page"] is page

        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            commission_side_effect=_comm_fade_once,
            page_appear_fn=_appear_after_fade,
        )
        snippet = build_daily_run_snippet(homestead=False, commission=True, claim=False)
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<f4_fade_recover>", "exec"), ns1)
        self.assertEqual(rt1["state"]["commission_run_calls"], 2)
        self.assertEqual(ns1["summary"]["commission"], "ok")
        self.assertTrue(ns1["summary"]["commission_fade_retried"])

        # 2) 对抗用例：5.0s 淡入宽限期满仍未到达已知页面 -> 抛出 PageNotFoundError，绝不盲目重试
        clock2 = _FakeClock()

        def _comm_stuck_unknown(task, st, clk, pnf_cls):
            st["current_page"] = None
            raise pnf_cls("Unknown page.")

        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            commission_side_effect=_comm_stuck_unknown,
        )
        ns2 = {"self": rt2["self_obj"]}
        start_t = clock2.monotonic()
        with self.assertRaises(Exception) as ctx_pnf:
            with mock.patch.dict(sys.modules, rt2["modules"]):
                with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                    exec(compile(snippet, "<f4_fade_timeout>", "exec"), ns2)
        self.assertIn("Unknown page", str(ctx_pnf.exception))
        self.assertEqual(rt2["state"]["commission_run_calls"], 1)
        self.assertGreaterEqual(clock2.monotonic() - start_t, 5.0)

    def test_v130_orders_ready_only_excludes_normal_never_calls_produce_or_wait_existing(self):
        snippet = build_daily_run_snippet(
            homestead=False,
            commission=False,
            claim=False,
            orders=True,
            include_normal_orders=False,
            max_orders=10,
        )
        # 硬性静态防线：严禁出现 _produce / _wait_existing / _read_catalog / ho.run()
        self.assertNotIn("_produce", snippet)
        self.assertNotIn("_wait_existing", snippet)
        self.assertNotIn("_read_catalog", snippet)
        self.assertNotIn("ho.run()", snippet)

        class _FakeCard:
            def __init__(self, title: str, tier: str, total: int, ready: bool) -> None:
                self.title = title
                self.tier = tier
                self.total = total
                self.ready = ready

        # 1) 默认排除 normal 且仅提交 ready=True，完成后返回 page_main
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            order_rounds=[
                [
                    _FakeCard("普通面粉单", "normal", 5, True),
                    _FakeCard("中级盐单", "intermediate", 8, True),
                    _FakeCard("高级茄酱单", "advanced", 12, True),
                    _FakeCard("高级缺料单", "advanced", 10, False),
                ],
                [
                    _FakeCard("普通面粉单", "normal", 5, True),
                    _FakeCard("高级缺料单", "advanced", 10, False),
                ],
            ],
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<orders_default>", "exec"), ns1)
        sm1 = ns1["summary"]
        self.assertEqual(sm1["orders"], "ok")
        self.assertEqual(sm1["orders_delivered_count"], 2)
        self.assertEqual([o["title"] for o in sm1["orders_delivered"]], ["中级盐单", "高级茄酱单"])
        self.assertEqual(rt1["state"]["order_produce_calls"], 0)
        self.assertEqual(rt1["state"]["order_wait_existing_calls"], 0)
        self.assertEqual(rt1["state"]["order_run_calls"], 0)
        self.assertEqual(rt1["ui_ensure_calls"][-1], "page_main")

        # 2) --include-normal-orders + --max-orders 2 + 无限订单对抗上限（最多 3 轮）
        snippet_inc = build_daily_run_snippet(
            homestead=False,
            commission=False,
            claim=False,
            orders=True,
            include_normal_orders=True,
            max_orders=2,
        )
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            order_rounds=[[_FakeCard("普通面粉单", "normal", 5, True)]],
        )
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet_inc, "<orders_cap>", "exec"), ns2)
        self.assertEqual(ns2["summary"]["orders_delivered_count"], 2)
        self.assertEqual(ns2["summary"]["orders_delivered"][0]["tier"], "normal")

        # 3) 对抗：每轮都有 1 张现成高级订单且 max_orders=10 -> 严格最多扫描 3 轮即停
        clock3 = _FakeClock()
        rt3 = self._build_fake_daily_runtime(
            clock=clock3,
            order_rounds=[[_FakeCard("循环高级单", "advanced", 3, True)]],
        )
        ns3 = {"self": rt3["self_obj"]}
        with mock.patch.dict(sys.modules, rt3["modules"]):
            with mock.patch("time.monotonic", side_effect=clock3.monotonic):
                exec(compile(snippet, "<orders_max_rounds>", "exec"), ns3)
        self.assertEqual(ns3["summary"]["orders_rounds"], 3)
        self.assertEqual(ns3["summary"]["orders_delivered_count"], 3)

    def test_v130_mill_forces_single_round_and_dedupes_home_claim_when_homestead_ran(self):
        # 1) 同次 run 同时跑 --homestead 与 --mill：强制 循环执行=False 且 先执行家园每日收菜=False，结束后恢复原配置
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            mill_config={"循环执行": True, "先执行家园每日收菜": True},
        )
        snippet_both = build_daily_run_snippet(homestead=True, mill=True, commission=False, claim=False)
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet_both, "<mill_with_home>", "exec"), ns1)
        self.assertEqual(ns1["summary"]["mill"], "ok")
        self.assertEqual(ns1["summary"]["mill_started"], 2)
        self.assertEqual(
            rt1["state"]["mill_seen_configs"],
            [{"循环执行": False, "先执行家园每日收菜": False}],
        )
        hm1 = rt1["instances"][rt1["classes"]["HomeMillTask"]]
        self.assertTrue(hm1.config["循环执行"])
        self.assertTrue(hm1.config["先执行家园每日收菜"])
        self.assertEqual(rt1["ui_ensure_calls"][-1], "page_main")

        # 2) 仅跑 --mill 不跑 --homestead：仍强制 循环执行=False，但保留用户原本的 先执行家园每日收菜=True
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            mill_config={"循环执行": True, "先执行家园每日收菜": True},
        )
        snippet_only = build_daily_run_snippet(homestead=False, mill=True, commission=False, claim=False)
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet_only, "<mill_only>", "exec"), ns2)
        self.assertEqual(
            rt2["state"]["mill_seen_configs"],
            [{"循环执行": False, "先执行家园每日收菜": True}],
        )

    def test_v130_seed_shop_skips_with_zero_clicks_when_unconfigured_and_runs_when_configured(self):
        snippet = build_daily_run_snippet(homestead=False, seed_shop=True, commission=False, claim=False)

        # 1) 0 勾选 -> 零点击零消费、不置前、不进 ensure_main，直接返回 skipped_no_seeds_configured
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(clock=clock1, seed_requested=[])
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<seed_skip>", "exec"), ns1)
        self.assertEqual(ns1["summary"]["ensure_main"], "skipped")
        self.assertEqual(ns1["summary"]["seed_shop"], "skipped_no_seeds_configured")
        self.assertEqual(ns1["summary"]["seed_shop_requested"], [])
        self.assertEqual(rt1["state"]["ensure_main_calls"], [])
        self.assertEqual(rt1["fg_calls"], [])
        self.assertEqual(rt1["state"]["seed_run_calls"], 0)
        self.assertEqual(rt1["state"]["seed_clicks"], 0)

        # 2) 已勾选种子 -> 正常执行并回到 page_main
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(clock=clock2, seed_requested=["金麦种子", "红茄种子"])
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet, "<seed_run>", "exec"), ns2)
        self.assertEqual(ns2["summary"]["seed_shop"], "ok")
        self.assertEqual(ns2["summary"]["seed_shop_requested"], ["金麦种子", "红茄种子"])
        self.assertEqual(rt2["state"]["seed_run_calls"], 1)
        self.assertEqual(rt2["ui_ensure_calls"][-1], "page_main")

    def test_v130_full_pipeline_execution_order_and_weekly_audit_redaction(self):
        class _FakeCard:
            def __init__(self, title: str, tier: str, total: int, ready: bool) -> None:
                self.title = title
                self.tier = tier
                self.total = total
                self.ready = ready

        mock_ip = ".".join(["198", "51", "100", "99"])
        secret_tok = "mcp-weekly-secret-998877"
        fake_uid = "100234567"
        fake_bare_uid = "987654321"
        fake_email = "tester@example.com"
        fake_phone = "13812345678"

        # 构造全链路执行（含顺序核验与带敏感水印的周常审计 OCR）
        clock = _FakeClock()
        ocr_frames = [
            # f0 in_combat check（跳过不消耗 ocr）
            # daily tab OCR
            [
                _FakeOcrBox(100, 100, "日常活跃"),
                _FakeOcrBox(200, 100, "100/100"),
                _FakeOcrBox(1700, 1040, f"UID: {fake_uid}"),
            ],
            # weekly tab OCR
            [
                _FakeOcrBox(100, 100, "周常活跃"),
                _FakeOcrBox(200, 100, "350/500"),
                _FakeOcrBox(300, 300, "完成家园订单 2/3"),
                _FakeOcrBox(300, 400, "参与每日委托"),
                _FakeOcrBox(800, 400, "5/5"),
                _FakeOcrBox(1700, 1040, fake_bare_uid),
                _FakeOcrBox(1600, 1040, fake_email),
            ],
            # commission page OCR
            [
                _FakeOcrBox(1600, 40, "180/300"),
                _FakeOcrBox(400, 500, "往厄残影"),
                _FakeOcrBox(420, 560, "剩余奖励次数 3/3"),
                _FakeOcrBox(1700, 1040, f"UID:{fake_uid} {fake_phone}"),
            ],
        ]
        # frame 0 被 f0 = c.next_frame() 消耗，所以前置 1 帧空占位
        rt = self._build_fake_daily_runtime(
            clock=clock,
            order_rounds=[[_FakeCard("高级注文", "advanced", 5, True)], []],
            seed_requested=["金麦种子"],
            ocr_frames=[[], *ocr_frames],
        )
        snippet = build_daily_run_snippet(
            homestead=True,
            mill=True,
            orders=True,
            seed_shop=True,
            commission=True,
            claim=True,
            audit_weekly=True,
        )
        ns = {"self": rt["self_obj"]}
        with mock.patch.dict(sys.modules, rt["modules"]):
            with mock.patch("time.monotonic", side_effect=clock.monotonic):
                exec(compile(snippet, "<full_order>", "exec"), ns)

        # 验证固定执行顺序：ensure_main -> homestead -> mill -> orders -> seed_shop -> commission -> claim -> audit_weekly
        self.assertEqual(
            rt["events"],
            ["ensure_main", "homestead", "mill", "orders", "seed_shop", "commission", "claim"],
        )
        self.assertEqual(ns["summary"]["audit_weekly"], "ok")
        self.assertTrue(ns["summary"]["weekly_audit"]["returned_to_main"])
        self.assertEqual(rt["ui_ensure_calls"][-1], "page_main")

        # 宿主侧 run_daily_with_recovery + sanitize_weekly_audit 脱敏与结构化校验
        raw_summary = dict(ns["summary"])
        # 对抗注入：即使远端未脱敏原样带回 UID/邮箱/手机/IP/Token，宿主层仍须彻底脱敏
        raw_summary["weekly_audit"] = {
            "read_only": True,
            "daily_ocr": ["日常活跃", "100/100", f"UID: {fake_uid}", f"host {mock_ip}:8080"],
            "weekly_ocr": [
                "周常活跃",
                "350/500",
                "完成家园订单 2/3",
                "参与每日委托",
                "5/5",
                fake_bare_uid,
                fake_email,
            ],
            "commission_ocr": [
                "180/300",
                "往厄残影",
                "剩余次数 3/3",
                f"Bearer {secret_tok}",
                fake_phone,
            ],
            "returned_to_main": True,
        }
        fake_cli = _FakeMcpClient(
            token=secret_tok,
            responses=[{"state": "succeeded", "result": json.dumps(raw_summary, ensure_ascii=False)}],
        )
        res, code = run_daily_with_recovery(
            fake_cli,
            homestead=True,
            mill=True,
            orders=True,
            seed_shop=True,
            commission=True,
            claim=True,
            audit_weekly=True,
            watch=True,
            poll_interval=0.1,
        )
        self.assertEqual(code, 0)
        wa = res["weekly_audit"]
        self.assertTrue(wa["read_only"])
        self.assertTrue(wa["returned_to_main"])
        self.assertEqual(wa["daily_active"], {"current": 100, "max": 100, "raw": "100/100"})
        self.assertEqual(wa["weekly_active"], {"current": 350, "max": 500, "raw": "350/500"})
        self.assertEqual(wa["wang_e_can_ying"], {"found": True, "remaining": 3, "max": 3, "raw": "3/3"})
        self.assertTrue(any("完成家园订单" in t["text"] for t in wa["weekly_tasks"]))

        dumped = json.dumps(res, ensure_ascii=False)
        for leak in (fake_uid, fake_bare_uid, fake_email, fake_phone, mock_ip, secret_tok):
            self.assertNotIn(leak, dumped)

        # 独立 audit-weekly 子命令与 run_weekly_audit 校验
        wa_snippet = build_weekly_audit_snippet()
        self.assertIn("ensure_foreground(hwnd, activate=True)", wa_snippet)
        self.assertIn("page_active", wa_snippet)
        self.assertIn("page_commission", wa_snippet)
        fake_wa_cli = _FakeMcpClient(
            token=secret_tok,
            responses=[{"state": "succeeded", "result": json.dumps(raw_summary["weekly_audit"], ensure_ascii=False)}],
        )
        wa_out, wa_code = run_weekly_audit(fake_wa_cli, poll_interval=0.1)
        self.assertEqual(wa_code, 0)
        self.assertTrue(wa_out["ok"])
        self.assertEqual(wa_out["weekly_audit"]["wang_e_can_ying"]["remaining"], 3)
        wa_dumped = json.dumps(wa_out, ensure_ascii=False)
        for leak in (fake_uid, fake_bare_uid, fake_email, fake_phone, mock_ip, secret_tok):
            self.assertNotIn(leak, wa_dumped)

    def test_v130_parser_homestead_and_weekly_audit_defaults_and_presets(self):
        parser = build_parser()
        ns_def = parser.parse_args(["run", "--homestead", "--commission", "--claim"])
        self.assertFalse(ns_def.mill)
        self.assertFalse(ns_def.orders)
        self.assertFalse(ns_def.include_normal_orders)
        self.assertEqual(ns_def.max_orders, DEFAULT_MAX_ORDERS)
        self.assertFalse(ns_def.seed_shop)
        self.assertFalse(ns_def.all_homestead)
        self.assertFalse(ns_def.audit_weekly)

        ns_full = parser.parse_args([
            "run",
            "--all-homestead",
            "--include-normal-orders",
            "--max-orders",
            "6",
            "--commission",
            "--claim",
            "--audit-weekly",
        ])
        self.assertTrue(ns_full.all_homestead)
        self.assertTrue(ns_full.include_normal_orders)
        self.assertEqual(ns_full.max_orders, 6)
        self.assertTrue(ns_full.audit_weekly)

        ns_audit = parser.parse_args(["audit-weekly", "--timeout", "90"])
        self.assertEqual(ns_audit.command, "audit-weekly")
        self.assertEqual(ns_audit.timeout, 90)

        # 纯函数单元测试：redact_pii_text & parse_weekly_audit_ocr & sanitize_weekly_audit
        self.assertNotIn("100987654", redact_pii_text("UID: 100987654"))
        parsed_ocr = parse_weekly_audit_ocr(
            ["日常活跃 100/100"],
            ["周常活跃 500/500", "完成家园订单 3/3"],
            ["往厄残影", "0/3"],
        )
        self.assertEqual(parsed_ocr["wang_e_can_ying"]["remaining"], 0)
        self.assertEqual(parsed_ocr["wang_e_can_ying"]["max"], 3)
        self.assertEqual(sanitize_weekly_audit(None)["weekly_tasks"], [])

    # ------------------------------------------------------------------
    # v1.3.0 红队复审清零回归单测（P0-1..P0-3 / P1-1..P1-5 / P2-1..P2-3）
    # ------------------------------------------------------------------

    def test_rt_p0_1_run_wait_mcp_parser_and_cmd_run_polling(self):
        parser = build_parser()
        ns_default = parser.parse_args(["run", "--homestead", "--commission", "--claim"])
        self.assertEqual(ns_default.wait_mcp, 0)

        ns_compat = parser.parse_args([
            "run",
            "--homestead",
            "--commission",
            "--claim",
            "--wait-mcp",
            "180",
            "--watch",
        ])
        self.assertEqual(ns_compat.wait_mcp, 180)
        self.assertTrue(ns_compat.watch)

        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap-plus"
            (ok_dir / "main.py").parent.mkdir(parents=True)
            (ok_dir / "main.py").write_text("# ok-ap-plus\n", encoding="utf-8")
            conn_dir = ok_dir / "logs" / "mcp" / "connections"
            conn_dir.mkdir(parents=True)
            (conn_dir / "1111-8001.json").write_text(
                json.dumps({"url": "http://127.0.0.1:8001/mcp", "pid": 1111, "token": "tok-dead"}),
                encoding="utf-8",
            )

            # 1) wait_for_live_mcp_connection 忽略死 PID，等待存活 PID 并经探活通过
            clock = _FakeClock()
            step = {"n": 0}
            probe_calls = {"n": 0}

            def _sleep(sec: float) -> None:
                clock.sleep(sec)
                step["n"] += 1
                if step["n"] == 1:
                    (conn_dir / "3333-8003.json").write_text(
                        json.dumps({"url": "http://127.0.0.1:8003/mcp", "pid": 3333, "token": "tok-live"}),
                        encoding="utf-8",
                    )

            def _probe(url: str, token: str):
                probe_calls["n"] += 1
                if probe_calls["n"] == 1:
                    return False, "initializing"
                return True, None

            wait_ok = wait_for_live_mcp_connection(
                conn_dir,
                wait_sec=20,
                poll_interval=2.0,
                pid_alive_checker=lambda pid: pid == 3333,
                mcp_prober=_probe,
                sleep_fn=_sleep,
                monotonic_fn=clock.monotonic,
            )
            self.assertTrue(wait_ok["ready"])
            self.assertEqual(wait_ok["connection"]["pid"], 3333)
            self.assertEqual(probe_calls["n"], 2)

            # 2) cmd_run --wait-mcp 超时返回退出码 2 且绝不构造 McpClient
            ns_timeout = parser.parse_args([
                "--ok-ap-dir",
                str(ok_dir),
                "run",
                "--homestead",
                "--wait-mcp",
                "15",
            ])
            buf = io.StringIO()
            with mock.patch(
                "okap_daily.wait_for_live_mcp_connection",
                return_value={"ready": False, "connection": None, "stale_mcp_files": [], "last_probe_error": "timeout"},
            ) as mock_wait:
                with mock.patch("okap_daily.McpClient", side_effect=AssertionError("未就绪不得建 McpClient")):
                    with mock.patch("sys.stdout", buf):
                        rc = cmd_run(ns_timeout)
            self.assertEqual(rc, 2)
            mock_wait.assert_called_once()
            parsed_out = json.loads(buf.getvalue())
            self.assertEqual(parsed_out["state"], "mcp_not_ready")

    def test_rt_p0_2_config_in_memory_override_zero_disk_writes(self):
        class _FakePersistentConfig(dict):
            """模拟 ok.util.config.Config(dict)：任何直接 __setitem__/pop/update 都会落盘 save_file()。"""

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.save_file_calls = 0

            def save_file(self):
                self.save_file_calls += 1

            def __setitem__(self, key, val):
                super().__setitem__(key, val)
                self.save_file()

            def pop(self, *args):
                res = super().pop(*args)
                self.save_file()
                return res

            def update(self, *args, **kwargs):
                super().update(*args, **kwargs)
                self.save_file()

        clock = _FakeClock()
        rt = self._build_fake_daily_runtime(clock=clock)
        hm = rt["instances"][rt["classes"]["HomeMillTask"]]
        comm = rt["instances"][rt["classes"]["CommissionDailyTask"]]
        hm.config = _FakePersistentConfig({"循环执行": True, "先执行家园每日收菜": True})
        comm.config = _FakePersistentConfig({"选择委托": "焚灼之域", "使用游戏内自动战斗": False})

        seen_comm_cfg: list[dict] = []
        orig_comm_run = comm.run

        def _capture_comm_run():
            seen_comm_cfg.append(dict(comm.config))
            return orig_comm_run()

        comm.run = _capture_comm_run

        snippet = build_daily_run_snippet(
            homestead=True,
            mill=True,
            commission=True,
            claim=False,
            stage_override="苍雷之卫",
            in_game_auto=True,
        )
        ns = {"self": rt["self_obj"]}
        with mock.patch.dict(sys.modules, rt["modules"]):
            with mock.patch("time.monotonic", side_effect=clock.monotonic):
                exec(compile(snippet, "<p0_2_zero_disk>", "exec"), ns)

        # 运行时确实生效
        self.assertEqual(rt["state"]["mill_seen_configs"], [{"循环执行": False, "先执行家园每日收菜": False}])
        self.assertEqual(seen_comm_cfg, [{"选择委托": "苍雷之卫", "使用游戏内自动战斗": True}])
        # 运行结束后恢复原值
        self.assertTrue(hm.config["循环执行"])
        self.assertTrue(hm.config["先执行家园每日收菜"])
        self.assertEqual(comm.config["选择委托"], "焚灼之域")
        self.assertFalse(comm.config["使用游戏内自动战斗"])
        # 全程 0 次落盘 save_file()
        self.assertEqual(hm.config.save_file_calls, 0)
        self.assertEqual(comm.config.save_file_calls, 0)

    def test_rt_p0_3_weekly_audit_remote_compact_survives_2000_char_truncation(self):
        # 每屏 50 条 OCR 噪声与长文本（共 150 条）模拟 1080p 真实满屏 OCR
        daily_50 = [
            _FakeOcrBox(100, 100, "日常活跃"),
            _FakeOcrBox(200, 100, "100/100"),
            _FakeOcrBox(1700, 1040, "玩家UID:1234567890"),
        ] + [_FakeOcrBox(50, 150 + i * 10, f"日常冗余条目信息文本超长描述段落编号_{i:02d}_补充内容") for i in range(47)]

        weekly_50 = [
            _FakeOcrBox(100, 100, "周常活跃"),
            _FakeOcrBox(200, 100, "420/500"),
            _FakeOcrBox(1700, 1040, "账号987654321012"),
        ] + [_FakeOcrBox(50, 150 + i * 10, f"周常任务超长描述标题测试编号_{i:02d}_含大量附加文字 {i % 3}/3") for i in range(47)]

        comm_50 = [
            _FakeOcrBox(1600, 40, "240/300"),
            _FakeOcrBox(400, 500, "往厄残影"),
            _FakeOcrBox(420, 560, "剩余奖励次数 2/3"),
            _FakeOcrBox(1700, 1040, "玩家ID：1122334455"),
        ] + [_FakeOcrBox(50, 150 + i * 10, f"委托页面其他副本名称与长说明文字条目_{i:02d}_额外文本") for i in range(46)]

        # 1) build_daily_run_snippet(..., audit_weekly=True)
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            ocr_frames=[daily_50, weekly_50, comm_50],
        )
        snippet_daily = build_daily_run_snippet(
            homestead=True,
            commission=False,
            claim=True,
            audit_weekly=True,
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet_daily, "<p0_3_daily>", "exec"), ns1)
        summary = ns1["summary"]
        wa = summary["weekly_audit"]
        self.assertNotIn("daily_ocr", wa)
        self.assertNotIn("weekly_ocr", wa)
        self.assertNotIn("commission_ocr", wa)
        self.assertLessEqual(len(wa["weekly_tasks"]), 12)
        self.assertEqual(wa["daily_active"], {"current": 100, "max": 100, "raw": "100/100"})
        self.assertEqual(wa["weekly_active"], {"current": 420, "max": 500, "raw": "420/500"})
        self.assertEqual(wa["wang_e_can_ying"], {"found": True, "remaining": 2, "max": 3, "raw": "2/3"})

        # 模拟 ok-script mcp_runner.py:365 `repr(result.value)[:2000]` 截断检验
        repr_summary = repr(summary)
        self.assertLess(len(repr_summary), 1500)
        reparsed = parse_run_summary(repr_summary[:2000])
        self.assertEqual(reparsed, summary)
        for leak in ("1234567890", "987654321012", "1122334455"):
            self.assertNotIn(leak, repr_summary)

        # 2) 独立 build_weekly_audit_snippet() 同样紧凑且经 [:2000] 可完整解析
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            ocr_frames=[daily_50, weekly_50, comm_50],
        )
        wa_snippet = build_weekly_audit_snippet()
        ns2 = {"self": rt2["self_obj"]}
        # 将最后一个表达式赋值给 __res__ 模拟 MCP Runner 捕获返回值
        wrapped_wa = wa_snippet.rstrip()
        idx_last = wrapped_wa.rfind("_run_readonly_weekly_audit(")
        wrapped_wa = wrapped_wa[:idx_last] + "__wa_res__ = " + wrapped_wa[idx_last:]
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(wrapped_wa, "<p0_3_standalone>", "exec"), ns2)
        wa_res = ns2["__wa_res__"]
        repr_wa = repr(wa_res)
        self.assertLess(len(repr_wa), 1500)
        self.assertEqual(parse_run_summary(repr_wa[:2000]), wa_res)

    def test_rt_p1_1_orders_order_read_error_rescan_and_finally_persists_delivered(self):
        class OrderReadError(RuntimeError):
            pass

        class _FakeCard:
            def __init__(self, title: str, tier: str, total: int, ready: bool) -> None:
                self.title = title
                self.tier = tier
                self.total = total
                self.ready = ready

        # 1) 同轮多单提交第 2 张遇列位移 OrderReadError -> 内层 break 触发外层重扫续交成功
        clock1 = _FakeClock()
        card_a = _FakeCard("高级注文A", "advanced", 5, True)
        card_b = _FakeCard("高级注文B", "advanced", 8, True)
        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            order_rounds=[[card_a, card_b], [card_b], []],
        )
        ho1 = rt1["instances"][rt1["classes"]["HomeOrderTask"]]
        sub_calls = {"n": 0}

        def _submit_shift(card):
            sub_calls["n"] += 1
            if sub_calls["n"] == 2:
                raise OrderReadError("Order moved or disappeared: 高级注文B")
            rt1["state"]["order_submitted"].append(card)
            return True

        ho1._submit = _submit_shift
        snippet = build_daily_run_snippet(homestead=False, orders=True, commission=False, claim=False)
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<p1_1_shift>", "exec"), ns1)
        self.assertEqual(ns1["summary"]["orders"], "ok")
        self.assertEqual(ns1["summary"]["orders_delivered_count"], 2)
        self.assertEqual([o["title"] for o in ns1["summary"]["orders_delivered"]], ["高级注文A", "高级注文B"])
        self.assertEqual(ns1["summary"]["orders_rounds"], 3)

        # 2) 中途遇不可恢复异常时，finally 仍持久化之前已交订单数与列表，且回到 page_main
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            order_rounds=[[card_a], [card_b]],
        )
        ho2 = rt2["instances"][rt2["classes"]["HomeOrderTask"]]
        sub_calls2 = {"n": 0}

        def _submit_boom(card):
            sub_calls2["n"] += 1
            if sub_calls2["n"] == 1:
                rt2["state"]["order_submitted"].append(card)
                return True
            raise RuntimeError("unexpected board crash")

        ho2._submit = _submit_boom
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet, "<p1_1_persist>", "exec"), ns2)
        self.assertTrue(ns2["summary"]["orders"].startswith("failed: RuntimeError"))
        self.assertEqual(ns2["summary"]["orders_delivered_count"], 1)
        self.assertEqual([o["title"] for o in ns2["summary"]["orders_delivered"]], ["高级注文A"])
        self.assertEqual(rt2["ui_ensure_calls"][-1], "page_main")

    def test_rt_p1_2_non_commission_skips_c_next_frame_and_stage0_wgc_safe(self):
        # 1) 不跑 commission 时绝不调用 c.next_frame()
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(clock=clock1)
        comm1 = rt1["instances"][rt1["classes"]["CommissionDailyTask"]]
        comm_frame_calls = {"n": 0}

        def _spy_comm_frame():
            comm_frame_calls["n"] += 1
            raise AssertionError("未开启 --commission 不得调用 c.next_frame()")

        comm1.next_frame = _spy_comm_frame
        snippet_no_comm = build_daily_run_snippet(
            homestead=False,
            mill=True,
            orders=True,
            commission=False,
            claim=False,
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet_no_comm, "<p1_2_no_comm>", "exec"), ns1)
        self.assertEqual(comm_frame_calls["n"], 0)

        # 2) 开启 commission 时 ensure_main 严格早于 c.next_frame()；c.next_frame() 抛错时置 None 不前置崩溃
        clock2 = _FakeClock()
        rt2 = self._build_fake_daily_runtime(clock=clock2)
        comm2 = rt2["instances"][rt2["classes"]["CommissionDailyTask"]]

        def _comm_frame_wgc_err():
            rt2["events"].append("c.next_frame")
            raise RuntimeError("WGC frame unavailable")

        comm2.next_frame = _comm_frame_wgc_err
        snippet_comm = build_daily_run_snippet(homestead=False, commission=True, claim=False)
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet_comm, "<p1_2_wgc_safe>", "exec"), ns2)
        self.assertEqual(ns2["summary"]["ensure_main"], "ok")
        self.assertEqual(ns2["summary"]["commission"], "ok")
        self.assertLess(rt2["events"].index("ensure_main"), rt2["events"].index("c.next_frame"))

        # 3) c.next_frame() 返回 None 时安全跳过 _game_auto_combat_enabled 并正常执行 c.run()
        clock3 = _FakeClock()
        rt3 = self._build_fake_daily_runtime(clock=clock3)
        comm3 = rt3["instances"][rt3["classes"]["CommissionDailyTask"]]
        comm3.next_frame = lambda: (rt3["events"].append("c.next_frame") or None)
        comm3._game_auto_combat_enabled = lambda f: (_ for _ in ()).throw(AssertionError("f0 为 None 时不得调用"))
        ns3 = {"self": rt3["self_obj"]}
        with mock.patch.dict(sys.modules, rt3["modules"]):
            with mock.patch("time.monotonic", side_effect=clock3.monotonic):
                exec(compile(snippet_comm, "<p1_2_none_frame>", "exec"), ns3)
        self.assertEqual(ns3["summary"]["commission"], "ok")
        self.assertLess(rt3["events"].index("ensure_main"), rt3["events"].index("c.next_frame"))

        # 4) _finish_commission 抛出真实战斗异常（如 CombatTeamError）绝不被吞，必须向上传播
        class CombatTeamError(RuntimeError):
            pass

        clock4 = _FakeClock()
        rt4 = self._build_fake_daily_runtime(clock=clock4)
        comm4 = rt4["instances"][rt4["classes"]["CommissionDailyTask"]]
        comm4._game_auto_combat_enabled = lambda f: True
        comm4._finish_commission = lambda auto, cost: (_ for _ in ()).throw(CombatTeamError("avatar not bound"))
        ns4 = {"self": rt4["self_obj"]}
        with self.assertRaises(CombatTeamError):
            with mock.patch.dict(sys.modules, rt4["modules"]):
                with mock.patch("time.monotonic", side_effect=clock4.monotonic):
                    exec(compile(snippet_comm, "<p1_2_finish_err>", "exec"), ns4)

    def test_rt_p1_3_seed_shop_only_host_local_skip_without_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_dir = Path(tmp) / "ok-ap-plus"
            (ok_dir / "configs").mkdir(parents=True)
            (ok_dir / "main.py").write_text("# fork\n", encoding="utf-8")

            # 缺 SeedShopTask.json 但存在 configs/ -> []
            self.assertEqual(read_seed_shop_requested_from_config(ok_dir), [])

            seed_cfg = ok_dir / "configs" / "SeedShopTask.json"
            seed_cfg.write_text(json.dumps({"金麦种子": False, "红茄种子": False}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(read_seed_shop_requested_from_config(ok_dir), [])

            # 单独 cmd_run --seed-shop：0 勾选直接本地跳过，不调 wait_mcp 也不建 McpClient
            parser = build_parser()
            ns = parser.parse_args(["--ok-ap-dir", str(ok_dir), "run", "--seed-shop", "--wait-mcp", "180"])
            buf = io.StringIO()
            with mock.patch("okap_daily.wait_for_live_mcp_connection", side_effect=AssertionError("不得等 MCP")):
                with mock.patch("okap_daily.McpClient", side_effect=AssertionError("不得建 McpClient")):
                    with mock.patch("sys.stdout", buf):
                        rc = cmd_run(ns)
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertTrue(out["skipped_mcp"])
            self.assertEqual(out["summary"]["seed_shop"], "skipped_no_seeds_configured")
            self.assertEqual(out["summary"]["ensure_main"], "skipped")

            # 勾选 1 种种子 -> 返回 ["金麦种子"]
            seed_cfg.write_text(json.dumps({"金麦种子": True, "红茄种子": False}, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(read_seed_shop_requested_from_config(ok_dir), ["金麦种子"])

            # 损坏 JSON -> 返回 None（交由远端兜底）
            seed_cfg.write_text("{broken", encoding="utf-8")
            self.assertIsNone(read_seed_shop_requested_from_config(ok_dir))

    def test_rt_p1_4_task_disabled_exception_never_swallowed(self):
        class TaskDisabledException(Exception):
            pass

        class _FakeCard:
            title = "高级单"
            tier = "advanced"
            total = 5
            ready = True

        # 依次验证各关键阶段抛出 TaskDisabledException 均必须立即向外传播，绝不被吞
        cases = [
            ("ensure_main", dict(homestead=True, commission=False, claim=False), dict(ensure_main_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")))),
            ("homestead", dict(homestead=True, commission=False, claim=False), dict(home_daily_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")))),
            ("mill", dict(homestead=False, mill=True, commission=False, claim=False), dict(mill_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")))),
            ("commission", dict(homestead=False, commission=True, claim=False), dict(commission_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")))),
            ("claim", dict(homestead=False, commission=False, claim=True), dict(claim_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")))),
        ]
        for label, run_kw, rt_kw in cases:
            clock = _FakeClock()
            rt = self._build_fake_daily_runtime(clock=clock, **rt_kw)
            snippet = build_daily_run_snippet(**run_kw)
            ns = {"self": rt["self_obj"]}
            with self.assertRaises(TaskDisabledException, msg=f"{label} 吞掉了 TaskDisabledException"):
                with mock.patch.dict(sys.modules, rt["modules"]):
                    with mock.patch("time.monotonic", side_effect=clock.monotonic):
                        exec(compile(snippet, f"<tde_{label}>", "exec"), ns)

        # orders._submit 抛出 TaskDisabledException 必须立即传播
        clock_o = _FakeClock()
        rt_o = self._build_fake_daily_runtime(clock=clock_o, order_rounds=[[_FakeCard()]])
        ho = rt_o["instances"][rt_o["classes"]["HomeOrderTask"]]
        ho._submit = lambda card: (_ for _ in ()).throw(TaskDisabledException("stopped"))
        with self.assertRaises(TaskDisabledException):
            with mock.patch.dict(sys.modules, rt_o["modules"]):
                with mock.patch("time.monotonic", side_effect=clock_o.monotonic):
                    exec(compile(build_daily_run_snippet(homestead=False, orders=True, commission=False, claim=False), "<tde_orders>", "exec"), {"self": rt_o["self_obj"]})

        # audit_weekly 阶段抛出 TaskDisabledException 必须立即传播
        clock_w = _FakeClock()
        rt_w = self._build_fake_daily_runtime(clock=clock_w)
        d_w = rt_w["instances"][rt_w["classes"]["DailyTask"]]
        d_w.ui_ensure = lambda pg, time_out=30.0: (_ for _ in ()).throw(TaskDisabledException("stopped"))
        with self.assertRaises(TaskDisabledException):
            with mock.patch.dict(sys.modules, rt_w["modules"]):
                with mock.patch("time.monotonic", side_effect=clock_w.monotonic):
                    exec(compile(build_daily_run_snippet(homestead=False, commission=False, claim=False, audit_weekly=True), "<tde_audit>", "exec"), {"self": rt_w["self_obj"]})

        # big_month_card_recovery 抛出 TaskDisabledException 必须立即传播
        clock_b = _FakeClock()
        rt_b = self._build_fake_daily_runtime(clock=clock_b)
        cl_b = rt_b["instances"][rt_b["classes"]["ClaimDailyTask"]]
        cl_b.claim_big_month_card = lambda: (_ for _ in ()).throw(TaskDisabledException("stopped"))
        with self.assertRaises(TaskDisabledException):
            with mock.patch.dict(sys.modules, rt_b["modules"]):
                with mock.patch("time.monotonic", side_effect=clock_b.monotonic):
                    exec(compile(build_big_month_card_recovery_snippet(), "<tde_bmc>", "exec"), {"self": rt_b["self_obj"]})

        # scan-xingci 抛出 TaskDisabledException 必须立即传播且不再执行回主界面点击
        clock_s = _FakeClock()
        task_s = _FakeDailyTask([[]], clock_s, start_on_main=True)
        task_s.ocr = lambda frame: (_ for _ in ()).throw(TaskDisabledException("stopped"))
        with self.assertRaises(TaskDisabledException):
            _exec_scan_xingci_snippet(build_scan_xingci_snippet([0.140]), task_s, clock_s)
        self.assertEqual(task_s.clicks, [])

    def test_rt_p1_5_chinese_adjacent_uid_and_status_scan_xingci_redaction(self):
        # 1) 中文紧邻 UID / 账号 / 玩家ID 与 14 位数字均须脱敏
        samples = [
            ("玩家UID:123456789", "123456789"),
            ("昵称账号987654321", "987654321"),
            ("当前玩家ID：55667788", "55667788"),
            ("水印12345678901234尾部", "12345678901234"),
        ]
        for raw, secret_num in samples:
            cleaned = redact_pii_text(raw)
            self.assertNotIn(secret_num, cleaned, f"未能脱敏：{raw!r} -> {cleaned!r}")

        # 2) run_scan_xingci 输出中 raw_result 含中文紧邻 UID 时必须脱敏
        fake_scan_cli = _FakeMcpClient(responses=[{
            "state": "succeeded",
            "result": json.dumps({
                "ok": True,
                "char_page_ready": True,
                "xingci_tab_ready": True,
                "on_main": True,
                "slots": [{"slot": 1, "texts": ["玩家UID:109876543", "12345678901234"], "missing_details": []}],
            }, ensure_ascii=False),
        }])
        scan_out, scan_code = run_scan_xingci(fake_scan_cli, slots_count=1)
        self.assertEqual(scan_code, 0)
        scan_dumped = json.dumps(scan_out, ensure_ascii=False)
        self.assertNotIn("109876543", scan_dumped)
        self.assertNotIn("12345678901234", scan_dumped)

        # 3) cmd_status 输出中 ocr_preview 含中文紧邻 UID 时必须脱敏
        fake_st_cli = _FakeMcpClient(responses=[{
            "state": "succeeded",
            "result": json.dumps({
                "foreground_window": "AzurPromilia",
                "ocr_preview": ["主界面", "玩家UID:209876543", "账号99887766554433"],
            }, ensure_ascii=False),
        }])
        parser = build_parser()
        ns_st = parser.parse_args(["--mcp-conn-dir", "dummy", "status"])
        buf = io.StringIO()
        with mock.patch("okap_daily.McpClient", return_value=fake_st_cli):
            with mock.patch("okap_daily._is_game_running", return_value=True):
                with mock.patch("sys.stdout", buf):
                    rc_st = cmd_status(ns_st)
        self.assertEqual(rc_st, 0)
        st_dumped = buf.getvalue()
        self.assertNotIn("209876543", st_dumped)
        self.assertNotIn("99887766554433", st_dumped)

    def test_rt_p2_1_p2_2_p2_3_ctypes_64bit_probe_result_and_hwnd_type_guard(self):
        import ctypes as _ctypes

        # [P2-1] 64 位 Windows kernel32 argtypes/restype 显式声明 + ERROR_ACCESS_DENIED(5) / ERROR_INVALID_PARAMETER(87)
        class _FakeWinFunc:
            def __init__(self, ret):
                self.argtypes = None
                self.restype = None
                self._ret = ret

            def __call__(self, *args):
                return self._ret

        class _FakeKernel32:
            def __init__(self, open_ret: int) -> None:
                self.OpenProcess = _FakeWinFunc(open_ret)
                self.GetExitCodeProcess = _FakeWinFunc(1)
                self.CloseHandle = _FakeWinFunc(1)

        if os.name == "nt":
            k_denied = _FakeKernel32(open_ret=0)
            with mock.patch("ctypes.WinDLL", return_value=k_denied):
                with mock.patch("ctypes.get_last_error", return_value=5):
                    self.assertTrue(is_pid_alive(12345))
            self.assertEqual(k_denied.OpenProcess.restype, _ctypes.c_void_p)
            self.assertEqual(k_denied.OpenProcess.argtypes, [_ctypes.c_uint32, _ctypes.c_int, _ctypes.c_uint32])
            self.assertEqual(k_denied.CloseHandle.argtypes, [_ctypes.c_void_p])

            k_invalid = _FakeKernel32(open_ret=0)
            with mock.patch("ctypes.WinDLL", return_value=k_invalid):
                with mock.patch("ctypes.get_last_error", return_value=87):
                    self.assertFalse(is_pid_alive(12345))

        # [P2-2] probe_mcp_connection 拒绝缺少 result 字段的 200 JSON
        class _EmptyJsonResp:
            status = 200

            def read(self) -> bytes:
                return b'{"jsonrpc":"2.0","id":1}'

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class _OpenerNoResult:
            def open(self, req, timeout=5.0):
                return _EmptyJsonResp()

        with mock.patch("urllib.request.build_opener", return_value=_OpenerNoResult()):
            ok_no_res, err_no_res = probe_mcp_connection("http://127.0.0.1:8002/mcp", "tok-probe")
        self.assertFalse(ok_no_res)
        self.assertIn("result", err_no_res or "")

        # [P2-3] _resolve_task_hwnd 拒绝非 int / bool / HwndWindow 对象，优雅回退 interaction.activate()
        class _FakeHwndWindowObj:
            pass

        clock = _FakeClock()
        rt = self._build_fake_daily_runtime(clock=clock, hwnd=0, with_mouse_module=True)
        d_task = rt["instances"][rt["classes"]["DailyTask"]]
        d_task.get_game_hwnd = lambda: True  # bool 是 int 子类，必须拒绝
        d_task.executor.interaction.hwnd = _FakeHwndWindowObj()
        snippet = build_daily_run_snippet(homestead=True, commission=False, claim=False)
        ns = {"self": rt["self_obj"]}
        with mock.patch.dict(sys.modules, rt["modules"]):
            with mock.patch("time.monotonic", side_effect=clock.monotonic):
                exec(compile(snippet, "<p2_3_hwnd_guard>", "exec"), ns)
        self.assertEqual(rt["fg_calls"], [])
        self.assertGreaterEqual(d_task.executor.interaction.activated, 1)

    def test_rt_r2_p2_1_status_run_id_and_watch_redact_uid_but_preserve_run_id(self):
        numeric_run_id = "20261215123456"
        secret_tok = "tok-watch-status-9988"

        class _StubCli:
            _secrets = (secret_tok,)

            def call_tool(self, name, args):
                return {
                    "run_id": numeric_run_id,
                    "state": "succeeded",
                    "result": f"玩家UID:109876543 Bearer {secret_tok}",
                    "logs": ["账号987654321012 完成"],
                }

            def watch(self, run_id, timeout_sec=900, poll_interval=10.0):
                return {
                    "run_id": run_id,
                    "recovery_run_id": "20261215999999",
                    "state": "succeeded",
                    "result": f"玩家UID:209876543 Bearer {secret_tok}",
                }

        parser = build_parser()
        # 1) status --run-id
        ns_st = parser.parse_args(["--mcp-conn-dir", "dummy", "status", "--run-id", numeric_run_id])
        buf_st = io.StringIO()
        with mock.patch("okap_daily.McpClient", return_value=_StubCli()):
            with mock.patch("sys.stdout", buf_st):
                rc_st = cmd_status(ns_st)
        self.assertEqual(rc_st, 0)
        out_st = json.loads(buf_st.getvalue())
        self.assertEqual(out_st["run_id"], numeric_run_id)
        dumped_st = buf_st.getvalue()
        self.assertNotIn("109876543", dumped_st)
        self.assertNotIn("987654321012", dumped_st)
        self.assertNotIn(secret_tok, dumped_st)

        # 2) watch --run-id
        ns_w = parser.parse_args(["--mcp-conn-dir", "dummy", "watch", "--run-id", numeric_run_id])
        buf_w = io.StringIO()
        with mock.patch("okap_daily.McpClient", return_value=_StubCli()):
            with mock.patch("sys.stdout", buf_w):
                rc_w = cmd_watch(ns_w)
        self.assertEqual(rc_w, 0)
        out_w = json.loads(buf_w.getvalue())
        self.assertEqual(out_w["run_id"], numeric_run_id)
        self.assertEqual(out_w["recovery_run_id"], "20261215999999")
        dumped_w = buf_w.getvalue()
        self.assertNotIn("209876543", dumped_w)
        self.assertNotIn(secret_tok, dumped_w)

    def test_rt_r2_p2_2_and_p2_3_help_hygiene_and_full_load_summary_under_1800(self):
        # [P2-2] CLI --help 文案不得泄露私有脚本名
        parser = build_parser()
        run_help = parser._subparsers._group_actions[0].choices["run"].format_help()
        self.assertNotIn("game_ops_switch.py", run_help)

        # [P2-3] 满载：10 单超长标题订单 + 全 12 种子 + 150 条 OCR 夹具下 repr(summary) < 1800 且可完整解析
        class _LongCard:
            def __init__(self, idx: int) -> None:
                self.title = f"超长高级家园订单商品名称编号第{idx:02d}号附带极长补充修饰后缀"
                self.tier = "advanced"
                self.total = 99
                self.ready = True

        all_12_seeds = [
            "金麦种子", "新月薯种子", "丰盈玉米种子", "脆心红萝种子",
            "红茄种子", "糖心包菜种子", "狼椒种子", "水灵瓜种子",
            "金沙南瓜种子", "派派种子", "月麻种子", "云棉种子",
        ]
        daily_50 = [_FakeOcrBox(100, 100, "日常活跃"), _FakeOcrBox(200, 100, "100/100")] + [
            _FakeOcrBox(50, 150 + i * 10, f"日常满载长文案_{i:02d}_额外说明文字内容") for i in range(48)
        ]
        weekly_50 = [_FakeOcrBox(100, 100, "周常活跃"), _FakeOcrBox(200, 100, "500/500")] + [
            _FakeOcrBox(50, 150 + i * 10, f"周常任务超长描述标题_{i:02d}_补充文字 {i % 3}/3") for i in range(48)
        ]
        comm_50 = [_FakeOcrBox(400, 500, "往厄残影"), _FakeOcrBox(420, 560, "剩余次数 3/3")] + [
            _FakeOcrBox(50, 150 + i * 10, f"委托页满载文本_{i:02d}_附加说明") for i in range(48)
        ]

        clock = _FakeClock()
        rt = self._build_fake_daily_runtime(
            clock=clock,
            order_rounds=[[_LongCard(i) for i in range(1, 11)], []],
            seed_requested=all_12_seeds,
            # frame 0 被 commission 内 c.next_frame() 消耗，后 3 帧给 audit_weekly
            ocr_frames=[[], daily_50, weekly_50, comm_50],
        )
        snippet = build_daily_run_snippet(
            homestead=True,
            mill=True,
            orders=True,
            max_orders=10,
            seed_shop=True,
            commission=True,
            claim=True,
            audit_weekly=True,
        )
        ns = {"self": rt["self_obj"]}
        with mock.patch.dict(sys.modules, rt["modules"]):
            with mock.patch("time.monotonic", side_effect=clock.monotonic):
                exec(compile(snippet, "<r2_full_load>", "exec"), ns)

        summary = ns["summary"]
        self.assertEqual(summary["orders"], "ok")
        self.assertEqual(summary["orders_delivered_count"], 10)
        self.assertEqual(len(summary["seed_shop_requested"]), 12)
        self.assertEqual(summary["audit_weekly"], "ok")
        repr_summary = repr(summary)
        self.assertLess(len(repr_summary), 1800, f"满载 summary 过长：{len(repr_summary)}")
        self.assertEqual(parse_run_summary(repr_summary[:2000]), summary)

    def test_rt_r3_p2_3_dense_10char_full_load_and_big_month_card_timeout_under_1800(self):
        class _DenseCard:
            def __init__(self, idx: int) -> None:
                # 10 字高密度中文标题，覆盖 10 单高频截断边界
                self.title = f"高密家园高级订单{idx:02d}"
                self.tier = "advanced"
                self.total = 99
                self.ready = True

        all_12_seeds = [
            "金麦种子", "新月薯种子", "丰盈玉米种子", "脆心红萝种子",
            "红茄种子", "糖心包菜种子", "狼椒种子", "水灵瓜种子",
            "金沙南瓜种子", "派派种子", "月麻种子", "云棉种子",
        ]
        daily_50 = [_FakeOcrBox(100, 100, "日常活跃"), _FakeOcrBox(200, 100, "100/100")] + [
            _FakeOcrBox(50, 150 + i * 10, f"日常高密文本_{i:02d}_补充") for i in range(48)
        ]
        weekly_50 = [_FakeOcrBox(100, 100, "周常活跃"), _FakeOcrBox(200, 100, "500/500")] + [
            _FakeOcrBox(50, 150 + i * 10, f"高密周常任务条目{i:02d} {i % 3}/3") for i in range(48)
        ]
        comm_50 = [_FakeOcrBox(400, 500, "往厄残影"), _FakeOcrBox(420, 560, "剩余次数 3/3")] + [
            _FakeOcrBox(50, 150 + i * 10, f"委托高密条目_{i:02d}_补充") for i in range(48)
        ]
        snippet = build_daily_run_snippet(
            homestead=True,
            mill=True,
            orders=True,
            max_orders=10,
            seed_shop=True,
            commission=True,
            claim=True,
            audit_weekly=True,
        )

        # 1) 10 字高密度 10 单 + 12 种子 + 150 OCR 全 ok
        clock1 = _FakeClock()
        rt1 = self._build_fake_daily_runtime(
            clock=clock1,
            order_rounds=[[_DenseCard(i) for i in range(1, 11)], []],
            seed_requested=all_12_seeds,
            ocr_frames=[[], daily_50, weekly_50, comm_50],
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<r3_dense_ok>", "exec"), ns1)
        sm1 = ns1["summary"]
        r1 = repr(sm1)
        self.assertEqual(sm1["orders_delivered_count"], 10)
        self.assertEqual(sm1["claim"], "ok")
        self.assertLess(len(r1), 1800, f"高密满载全 ok 超限：{len(r1)}")
        self.assertEqual(parse_run_summary(r1[:2000]), sm1)

        # 2) 同满载夹具叠加 page_big_month_card 30s 超时 -> 仍 < 1800 且大月卡超时信号完整保留
        clock2 = _FakeClock()

        def _bmc_timeout_exc(task, st):
            raise TimeoutError(
                "WaitFailedException: UI goto page_big_month_card timed out after 30.0s "
                "while waiting for big_month_card_task_check with long diagnostic context " + ("x" * 180)
            )

        rt2 = self._build_fake_daily_runtime(
            clock=clock2,
            order_rounds=[[_DenseCard(i) for i in range(1, 11)], []],
            seed_requested=all_12_seeds,
            claim_side_effect=_bmc_timeout_exc,
            ocr_frames=[[], daily_50, weekly_50, comm_50],
        )
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet, "<r3_dense_bmc_timeout>", "exec"), ns2)
        sm2 = ns2["summary"]
        r2 = repr(sm2)
        self.assertEqual(sm2["orders_delivered_count"], 10)
        self.assertEqual(sm2["big_month_card"], "timeout: page_big_month_card")
        self.assertLess(len(r2), 1800, f"满载+大月卡超时超限：{len(r2)}")
        self.assertEqual(parse_run_summary(r2[:2000]), sm2)
        self.assertTrue(is_big_month_card_timeout({"state": "succeeded", "result": r2[:2000]}))

    # ------------------------------------------------------------------
    # ok-ap-plus v0.11.3 (43c683c) 跨仓兼容性回归单测（P0-1 / P0-2 / P2-1）
    # ------------------------------------------------------------------

    def _build_v0113_runtime(
        self,
        *,
        clock: _FakeClock,
        board_rows_by_round: list[list[list]] | None = None,
        board_counts: list[int] | None = None,
        submit_side_effect=None,
        row_side_effect=None,
        scan_only_board: bool = False,
        scan_side_effect=None,
        commission_stage: str = "焚灼之域",
        commission_type_val: str = "daily_boss",
        in_combat_flag=None,
    ) -> dict:
        """构造模拟上游 ok-ap-plus v0.11.3 的离线运行态：
        - 无 src.tasks.onetime.home_mill_task（已由家园终端替代）
        - HomeOrderTask 仅保留 __init__ / run()，看板逻辑迁入 src.home.orders.board::OrderBoard
        - CommissionDailyTask 支持 event: 祖灵战歌，但 COMMISSION_COSTS 不含 event
        """
        rt = self._build_fake_daily_runtime(clock=clock)
        modules = dict(rt["modules"])
        # 模拟上游删除 home_mill_task.py
        modules["src.tasks.onetime.home_mill_task"] = None

        page_mod = modules["src.data.page"]

        class _FakePageV113:
            def __init__(self, name: str) -> None:
                self.name = name

            def __repr__(self) -> str:
                return f"Page({self.name})"

        page_home_order = _FakePageV113("page_home_order")
        page_mod.page_home_order = page_home_order

        # 新版 HomeOrderTask：仅 __init__ / run()，不再提供 _board / _scan_board / _submit
        base_cls = rt["classes"]["HomeDailyTask"].__mro__[1]

        class V0113HomeOrderTask(base_cls):
            def run(self):
                rt["state"]["order_run_calls"] += 1
                raise AssertionError("严禁调用新版 HomeOrderTask.run()（会触发 TerminalRunner 排产）")

        v113_ho = V0113HomeOrderTask()
        modules["src.tasks.onetime.home_order_task"].HomeOrderTask = V0113HomeOrderTask
        rt["classes"]["HomeOrderTask"] = V0113HomeOrderTask
        rt["instances"][V0113HomeOrderTask] = v113_ho

        class HomeReadError(RuntimeError):
            pass

        v113_state = {
            "board_inits": 0,
            "read_count_calls": 0,
            "row_calls": [],
            "submit_calls": [],
            "orders_called": 0,
            "scan_calls": [],
            "comm_logs": [],
            "finish_commission_calls": [],
        }

        rounds_data = list(board_rows_by_round or [])
        counts_iter = iter(board_counts if board_counts is not None else [
            sum(len(r) for r in rnd) for rnd in rounds_data
        ])

        if scan_only_board:
            class _BoardScan:
                def __init__(self, orders, submitted: int) -> None:
                    self.orders = orders
                    self.submitted = submitted

            class OrderBoard:
                def __init__(self, task) -> None:
                    v113_state["board_inits"] += 1
                    self.task = task

                def scan(self, *, ordinary=False, planned=None, on_delivery=None, on_submit=None):
                    v113_state["scan_calls"].append({"ordinary": ordinary, "planned": planned})
                    if scan_side_effect is not None:
                        return scan_side_effect(self, ordinary=ordinary, on_submit=on_submit)
                    if on_submit is not None:
                        on_submit(2)
                    return _BoardScan([], 2)
        else:
            class OrderBoard:
                def __init__(self, task) -> None:
                    v113_state["board_inits"] += 1
                    self.task = task
                    self._round_cursor = -1

                def _read_count(self) -> int:
                    v113_state["read_count_calls"] += 1
                    self._round_cursor += 1
                    try:
                        return next(counts_iter)
                    except StopIteration:
                        return 0

                def _row(self, row: int, size: int, previous_y=None):
                    v113_state["row_calls"].append((self._round_cursor, row, size, previous_y))
                    if row_side_effect is not None:
                        return row_side_effect(self, self._round_cursor, row, size, previous_y, HomeReadError)
                    if 0 <= self._round_cursor < len(rounds_data):
                        rows = rounds_data[self._round_cursor]
                        if row < len(rows):
                            return (f"frame_{self._round_cursor}_{row}", list(rows[row]))
                    return (f"frame_{self._round_cursor}_{row}", [])

                def _orders(self, frame, cards):
                    v113_state["orders_called"] += 1
                    raise AssertionError("现成订单模式不应因未就绪卡片调用 OrderBoard._orders()")

                def _submit(self, card, remaining, pending):
                    if not rt["events"] or rt["events"][-1] != "orders":
                        rt["events"].append("orders")
                    v113_state["submit_calls"].append((card, remaining, pending))
                    if submit_side_effect is not None:
                        return submit_side_effect(self, card, remaining, pending, HomeReadError)
                    rt["state"]["order_submitted"].append(card)
                    return (True, None, [])

        home_pkg = types.ModuleType("src.home")
        home_orders_pkg = types.ModuleType("src.home.orders")
        board_mod = types.ModuleType("src.home.orders.board")
        board_mod.OrderBoard = OrderBoard
        modules["src.home"] = home_pkg
        modules["src.home.orders"] = home_orders_pkg
        modules["src.home.orders.board"] = board_mod

        # 配置委托任务（支持 event 祖灵战歌）
        comm_cls = rt["classes"]["CommissionDailyTask"]
        comm_inst = rt["instances"][comm_cls]
        comm_inst.config = {"选择委托": commission_stage, "使用游戏内自动战斗": True}
        comm_inst.log_warning = lambda msg: v113_state["comm_logs"].append(("warning", str(msg)))
        comm_inst.log_info = lambda msg: v113_state["comm_logs"].append(("info", str(msg)))
        comm_inst._game_auto_combat_enabled = lambda frame: in_combat_flag
        comm_inst._finish_commission = lambda auto_flag, cost: v113_state["finish_commission_calls"].append((auto_flag, cost))
        type(comm_inst).commission_type = property(lambda _self: commission_type_val)

        rt["modules"] = modules
        rt["v113_state"] = v113_state
        rt["HomeReadError"] = HomeReadError
        return rt

    def test_v0113_p0_1_mill_skips_cleanly_without_failing_step_and_preserves_legacy(self):
        # 1) v0.11.3+ 环境：无 home_mill_task -> 安全跳过且不触发 _has_failed_step（exit_code == 0）
        clock = _FakeClock()
        rt = self._build_v0113_runtime(clock=clock)
        snippet = build_daily_run_snippet(
            homestead=True,
            mill=True,
            orders=False,
            commission=False,
            claim=False,
        )
        ns = {"self": rt["self_obj"]}
        with mock.patch.dict(sys.modules, rt["modules"]):
            with mock.patch("time.monotonic", side_effect=clock.monotonic):
                exec(compile(snippet, "<v0113_mill_skip>", "exec"), ns)

        sm = ns["summary"]
        self.assertEqual(sm["homestead"], "ok")
        self.assertEqual(sm["mill"], "skipped: replaced_by_upstream_home_terminal")
        self.assertEqual(sm["mill_started"], 0)
        self.assertEqual(sm["warnings"], [])

        # 宿主侧 run_daily_with_recovery 验证：skipped: replaced_by_upstream_home_terminal 不触发失败退出码
        fake_cli = _FakeMcpClient(
            responses=[{"state": "succeeded", "result": repr(sm)}],
        )
        out, rc = run_daily_with_recovery(
            fake_cli,
            homestead=True,
            mill=True,
            commission=False,
            claim=False,
            watch=True,
            poll_interval=0.1,
        )
        self.assertEqual(rc, 0)
        self.assertEqual(out["summary"]["mill"], "skipped: replaced_by_upstream_home_terminal")

        # 2) 旧版 ok-ap-plus 回退：HomeMillTask 存在时保持原单轮排产语义
        clock_leg = _FakeClock()
        rt_leg = self._build_fake_daily_runtime(
            clock=clock_leg,
            mill_config={"循环执行": True, "先执行家园每日收菜": True},
        )
        ns_leg = {"self": rt_leg["self_obj"]}
        with mock.patch.dict(sys.modules, rt_leg["modules"]):
            with mock.patch("time.monotonic", side_effect=clock_leg.monotonic):
                exec(compile(snippet, "<legacy_mill_ok>", "exec"), ns_leg)
        self.assertEqual(ns_leg["summary"]["mill"], "ok")
        self.assertEqual(ns_leg["summary"]["mill_started"], 2)
        self.assertEqual(
            rt_leg["state"]["mill_seen_configs"],
            [{"循环执行": False, "先执行家园每日收菜": False}],
        )

    def test_v0113_p0_2_orders_adapts_order_board_ready_only_and_falls_back_to_legacy(self):
        class _V113Card:
            def __init__(self, x: int, y: int, tier: int, ready: bool) -> None:
                self.x = x
                self.y = y
                self.tier = tier
                self.ready = ready

        snippet = build_daily_run_snippet(
            homestead=False,
            commission=False,
            claim=False,
            orders=True,
            include_normal_orders=False,
            max_orders=10,
        )
        # 静态防线：严禁出现触发新生产或等待的调用
        for forbidden in ("_produce", "_wait_existing", "_read_catalog", "ho.run()", "TerminalRunner", "fulfil_orders", "terminal_store"):
            self.assertNotIn(forbidden, snippet)

        # 1) v0.11.3 OrderBoard 默认排除 tier=1 (normal) 与 ready=False，仅提交 tier=2/3 且 ready=True，且不调 _orders/run
        clock1 = _FakeClock()
        row0 = [
            _V113Card(793, 290, 1, True),   # normal -> 排除
            _V113Card(1095, 290, 2, True),  # intermediate -> 提交
            _V113Card(1398, 290, 3, False), # advanced 未就绪 -> 跳过，且不调 _orders()
            _V113Card(1700, 290, 3, True),  # advanced -> 提交
        ]
        row1 = [
            _V113Card(793, 590, 1, True),   # normal -> 排除
            _V113Card(1095, 590, 2, False), # 未就绪 -> 跳过
        ]
        rt1 = self._build_v0113_runtime(
            clock=clock1,
            board_rows_by_round=[[row0, row1]],
            board_counts=[6],
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<v0113_orders_default>", "exec"), ns1)
        sm1 = ns1["summary"]
        self.assertEqual(sm1["orders"], "ok")
        self.assertEqual(sm1["orders_delivered_count"], 2)
        self.assertEqual([o["tier"] for o in sm1["orders_delivered"]], ["intermediate", "advanced"])
        self.assertEqual(sm1["orders_rounds"], 1)
        self.assertEqual(rt1["state"]["order_run_calls"], 0)
        self.assertEqual(rt1["v113_state"]["orders_called"], 0)
        self.assertEqual([c[1] for c in rt1["v113_state"]["submit_calls"]], [6, 5])
        self.assertEqual(rt1["ui_ensure_calls"][-1], "page_main")

        # 2) --include-normal-orders + --max-orders 2：允许 tier=1 且严格止步于 2 单
        snippet_inc = build_daily_run_snippet(
            homestead=False,
            commission=False,
            claim=False,
            orders=True,
            include_normal_orders=True,
            max_orders=2,
        )
        clock2 = _FakeClock()
        rt2 = self._build_v0113_runtime(
            clock=clock2,
            board_rows_by_round=[[row0, row1]],
            board_counts=[6],
        )
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet_inc, "<v0113_orders_cap>", "exec"), ns2)
        self.assertEqual(ns2["summary"]["orders"], "ok")
        self.assertEqual(ns2["summary"]["orders_delivered_count"], 2)
        self.assertEqual([o["tier"] for o in ns2["summary"]["orders_delivered"]], ["normal", "intermediate"])
        # 未滚动到第 2 行即停止
        self.assertEqual(len(rt2["v113_state"]["row_calls"]), 1)

        # 3) --max-orders 0：零进板零点击直接 ok
        snippet_zero = build_daily_run_snippet(
            homestead=False,
            commission=False,
            claim=False,
            orders=True,
            max_orders=0,
        )
        clock_z = _FakeClock()
        rt_z = self._build_v0113_runtime(clock=clock_z, board_rows_by_round=[[row0]], board_counts=[4])
        ns_z = {"self": rt_z["self_obj"]}
        with mock.patch.dict(sys.modules, rt_z["modules"]):
            with mock.patch("time.monotonic", side_effect=clock_z.monotonic):
                exec(compile(snippet_zero, "<v0113_orders_zero>", "exec"), ns_z)
        self.assertEqual(ns_z["summary"]["orders"], "ok")
        self.assertEqual(ns_z["summary"]["orders_delivered_count"], 0)
        self.assertEqual(rt_z["v113_state"]["board_inits"], 0)

        # 4) 同轮提交第 1 张后遇 HomeReadError -> 离板重进收拢空位并在第 2 轮续交第 2 张成功
        clock3 = _FakeClock()
        c_a = _V113Card(793, 290, 2, True)
        c_b = _V113Card(1095, 290, 3, True)
        sub_n = {"n": 0}

        def _submit_shift(_board, card, remaining, pending, err_cls):
            sub_n["n"] += 1
            if sub_n["n"] == 2:
                raise err_cls("Order count changed unexpectedly")
            return (True, None, [])

        rt3 = self._build_v0113_runtime(
            clock=clock3,
            board_rows_by_round=[[[c_a, c_b]], [[c_b]]],
            board_counts=[2, 1],
            submit_side_effect=_submit_shift,
        )
        ns3 = {"self": rt3["self_obj"]}
        with mock.patch.dict(sys.modules, rt3["modules"]):
            with mock.patch("time.monotonic", side_effect=clock3.monotonic):
                exec(compile(snippet, "<v0113_orders_rescan>", "exec"), ns3)
        self.assertEqual(ns3["summary"]["orders"], "ok")
        self.assertEqual(ns3["summary"]["orders_delivered_count"], 2)
        self.assertEqual(ns3["summary"]["orders_rounds"], 2)
        self.assertIn("page_home", rt3["ui_ensure_calls"])
        self.assertEqual(rt3["ui_ensure_calls"][-1], "page_main")

        # 5) 仅暴露公开 OrderBoard.scan() 的精简实现仍可安全提交且在异常时保留 on_submit 计数
        clock4 = _FakeClock()
        rt4 = self._build_v0113_runtime(clock=clock4, scan_only_board=True)
        ns4 = {"self": rt4["self_obj"]}
        with mock.patch.dict(sys.modules, rt4["modules"]):
            with mock.patch("time.monotonic", side_effect=clock4.monotonic):
                exec(compile(snippet, "<v0113_orders_scan_only>", "exec"), ns4)
        self.assertEqual(ns4["summary"]["orders"], "ok")
        self.assertEqual(ns4["summary"]["orders_delivered_count"], 2)
        self.assertEqual(rt4["v113_state"]["scan_calls"], [{"ordinary": False, "planned": None}])

        # 6) 新版 OrderBoard._submit 抛出 TaskDisabledException 必须立即向上传播且不被吞
        class TaskDisabledException(Exception):
            pass

        clock5 = _FakeClock()
        rt5 = self._build_v0113_runtime(
            clock=clock5,
            board_rows_by_round=[[[c_a]]],
            board_counts=[1],
            submit_side_effect=lambda *a: (_ for _ in ()).throw(TaskDisabledException("stopped")),
        )
        with self.assertRaises(TaskDisabledException):
            with mock.patch.dict(sys.modules, rt5["modules"]):
                with mock.patch("time.monotonic", side_effect=clock5.monotonic):
                    exec(compile(snippet, "<v0113_orders_tde>", "exec"), {"self": rt5["self_obj"]})

        # 7) 旧版回退：无 src.home.orders.board 时走 HomeOrderTask._board/_scan_board/_submit
        class _LegacyCard:
            def __init__(self, title: str, tier: str, total: int, ready: bool) -> None:
                self.title = title
                self.tier = tier
                self.total = total
                self.ready = ready

        clock_leg = _FakeClock()
        rt_leg = self._build_fake_daily_runtime(
            clock=clock_leg,
            order_rounds=[[_LegacyCard("中级旧单", "intermediate", 5, True)], []],
        )
        mods_leg = dict(rt_leg["modules"])
        mods_leg["src.home.orders.board"] = None
        ns_leg = {"self": rt_leg["self_obj"]}
        with mock.patch.dict(sys.modules, mods_leg):
            with mock.patch("time.monotonic", side_effect=clock_leg.monotonic):
                exec(compile(snippet, "<legacy_orders_fallback>", "exec"), ns_leg)
        self.assertEqual(ns_leg["summary"]["orders"], "ok")
        self.assertEqual(ns_leg["summary"]["orders_delivered_count"], 1)
        self.assertEqual(ns_leg["summary"]["orders_delivered"][0]["title"], "中级旧单")

    def test_v0113_p2_1_commission_event_combat_resume_avoids_keyerror_and_keeps_daily_resume(self):
        snippet = build_daily_run_snippet(
            homestead=False,
            commission=True,
            claim=False,
        )

        # 1) event (祖灵战歌) 处于残局战斗中（in_combat=True）且 COMMISSION_COSTS 无 event 键 -> 不崩 KeyError、写明日志、继续 c.run()
        clock1 = _FakeClock()
        rt1 = self._build_v0113_runtime(
            clock=clock1,
            commission_stage="祖灵战歌",
            commission_type_val="event",
            in_combat_flag=True,
        )
        ns1 = {"self": rt1["self_obj"]}
        with mock.patch.dict(sys.modules, rt1["modules"]):
            with mock.patch("time.monotonic", side_effect=clock1.monotonic):
                exec(compile(snippet, "<v0113_event_resume>", "exec"), ns1)
        sm1 = ns1["summary"]
        self.assertEqual(sm1["commission"], "ok")
        self.assertEqual(sm1["stage"], "祖灵战歌")
        self.assertEqual(sm1.get("commission_resume_skipped"), "unknown_cost:event")
        self.assertEqual(rt1["v113_state"]["finish_commission_calls"], [])
        self.assertEqual(rt1["state"]["commission_run_calls"], 1)
        self.assertTrue(
            any("event" in msg and "COMMISSION_COSTS" in msg for _lvl, msg in rt1["v113_state"]["comm_logs"]),
            f"应记录跳过残局续跑告警日志，实际：{rt1['v113_state']['comm_logs']}",
        )
        self.assertLess(len(repr(sm1)), 1500)

        # 2) 常规每日委托（daily_boss）残局战斗中 -> 仍正常按 COMMISSION_COSTS['daily_boss']=30 调 _finish_commission
        clock2 = _FakeClock()
        rt2 = self._build_v0113_runtime(
            clock=clock2,
            commission_stage="焚灼之域",
            commission_type_val="daily_boss",
            in_combat_flag=True,
        )
        ns2 = {"self": rt2["self_obj"]}
        with mock.patch.dict(sys.modules, rt2["modules"]):
            with mock.patch("time.monotonic", side_effect=clock2.monotonic):
                exec(compile(snippet, "<v0113_daily_resume>", "exec"), ns2)
        self.assertEqual(ns2["summary"]["commission"], "ok")
        self.assertNotIn("commission_resume_skipped", ns2["summary"])
        self.assertEqual(rt2["v113_state"]["finish_commission_calls"], [(True, 30)])
        self.assertEqual(rt2["state"]["commission_run_calls"], 1)

        # 3) 全链路 v0.11.3 (--all-homestead + --commission(event) + --claim) 端到端离线运行 exit_code == 0
        class _V113Card:
            def __init__(self, x: int, y: int, tier: int, ready: bool) -> None:
                self.x = x
                self.y = y
                self.tier = tier
                self.ready = ready

        clock3 = _FakeClock()
        rt3 = self._build_v0113_runtime(
            clock=clock3,
            board_rows_by_round=[[[_V113Card(793, 290, 3, True)]]],
            board_counts=[1],
            commission_stage="祖灵战歌",
            commission_type_val="event",
            in_combat_flag=False,
        )
        snippet_all = build_daily_run_snippet(
            homestead=True,
            mill=True,
            orders=True,
            seed_shop=True,
            commission=True,
            claim=True,
        )
        ns3 = {"self": rt3["self_obj"]}
        with mock.patch.dict(sys.modules, rt3["modules"]):
            with mock.patch("time.monotonic", side_effect=clock3.monotonic):
                exec(compile(snippet_all, "<v0113_all_pipeline>", "exec"), ns3)
        sm3 = ns3["summary"]
        self.assertEqual(sm3["homestead"], "ok")
        self.assertEqual(sm3["mill"], "skipped: replaced_by_upstream_home_terminal")
        self.assertEqual(sm3["orders"], "ok")
        self.assertEqual(sm3["orders_delivered_count"], 1)
        self.assertEqual(sm3["commission"], "ok")
        self.assertEqual(sm3["claim"], "ok")
        fake_cli_all = _FakeMcpClient(responses=[{"state": "succeeded", "result": repr(sm3)}])
        _out3, rc3 = run_daily_with_recovery(
            fake_cli_all,
            homestead=True,
            mill=True,
            orders=True,
            seed_shop=True,
            commission=True,
            claim=True,
            watch=True,
            poll_interval=0.1,
        )
        self.assertEqual(rc3, 0)


if __name__ == "__main__":
    unittest.main()
