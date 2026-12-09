import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from okap_daily import (  # noqa: E402
    build_big_month_card_recovery_snippet,
    configure_commission_file,
    is_big_month_card_timeout,
    is_stage_allowed,
    match_stages_in_texts,
    redact_secrets,
    run_daily_with_recovery,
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


if __name__ == "__main__":
    unittest.main()
