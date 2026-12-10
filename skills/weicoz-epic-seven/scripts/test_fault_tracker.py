#!/usr/bin/env python3
"""《第七史诗》统一异常反馈单系统离线单元测试（零真机/零网络/零宿主机路径硬编码）。"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import fault_tracker as ft  # noqa: E402


class TestFaultTracker(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.fault_dir = os.path.join(self._tmp.name, "faults")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_resolve_fault_dir_priority(self) -> None:
        env_dir = os.path.join(self._tmp.name, "from_env")
        explicit_dir = os.path.join(self._tmp.name, "from_arg")
        with mock.patch.dict(os.environ, {ft.ENV_FAULT_DIR: env_dir}, clear=False):
            self.assertEqual(ft.resolve_fault_dir(explicit_dir), os.path.abspath(explicit_dir))
            self.assertEqual(ft.resolve_fault_dir(None), os.path.abspath(env_dir))
        with mock.patch.dict(os.environ, {ft.ENV_FAULT_DIR: ""}, clear=False):
            default_dir = ft.resolve_fault_dir(None)
            self.assertTrue(default_dir.endswith(os.path.join(".weicoz-e7", "faults")))

    def test_record_fault_schema_and_files_created(self) -> None:
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="NETWORK_UNREACHABLE_AFTER_RESTART",
            message="冷重启后仍无法连接至版本服务器",
            page_state="VERSION_SERVER_ERROR",
            ocr_snippet="无法连接至版本服务器 | 网络连接失败",
            tap_log=[{"step": 1, "action": "tap", "xy": [640, 455]}],
            repro_cmd="python e7_recovery.py --target expedition_map --execute",
            snapshot_path="snapshots/err_01.png",
            severity="P0",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(rec["schema_version"], "1.0.0")
        self.assertEqual(rec["status"], "OPEN")
        self.assertEqual(rec["count"], 1)
        self.assertEqual(rec["severity"], "P0")
        self.assertEqual(rec["fault_id"], f"FLT-{rec['fingerprint']}")
        self.assertEqual(len(rec["fingerprint"]), 12)
        self.assertEqual(rec["first_seen"], rec["last_seen"])
        self.assertEqual(rec["resolution_note"], "")
        self.assertEqual(rec["resolved_commit"], "")

        rec_file = os.path.join(self.fault_dir, f"{rec['fingerprint']}.json")
        index_file = os.path.join(self.fault_dir, "index.json")
        md_file = os.path.join(self.fault_dir, "OPEN_FAULTS.md")
        self.assertTrue(os.path.isfile(rec_file))
        self.assertTrue(os.path.isfile(index_file))
        self.assertTrue(os.path.isfile(md_file))

        with open(index_file, "r", encoding="utf-8") as fh:
            idx = json.load(fh)
        self.assertEqual(idx["counts"]["open"], 1)
        self.assertEqual(idx["counts"]["total"], 1)

    def test_dedup_merges_same_fingerprint_and_increments_count(self) -> None:
        first = ft.record_fault(
            script="expedition_runner",
            error_code="OCR_TIMEOUT",
            message="2026-12-09T10:00:01Z 等待入口超时 12.3s at (640, 360)",
            page_state="EXPEDITION_MAP",
            severity="P2",
            tap_log=[{"step": 1, "xy": [640, 360]}],
            fault_dir=self.fault_dir,
        )
        second = ft.record_fault(
            script="expedition_runner",
            error_code="OCR_TIMEOUT",
            message="2026-12-09T11:30:55Z 等待入口超时 18.7s at (645, 362)",
            page_state="EXPEDITION_MAP",
            severity="P0",
            tap_log=[{"step": 2, "xy": [645, 362]}],
            fault_dir=self.fault_dir,
        )
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(second["count"], 2)
        self.assertEqual(second["first_seen"], first["first_seen"])
        self.assertEqual(second["severity"], "P0")
        self.assertEqual(len(second["tap_log_tail"]), 2)
        self.assertEqual(len(ft.list_faults(status="ALL", fault_dir=self.fault_dir)), 1)

    def test_distinct_error_codes_do_not_collide(self) -> None:
        r301 = ft.record_fault(
            script="e7_recovery",
            error_code="NETWORK_CODE_ERROR",
            message="服务器返回 code : 301",
            page_state="NETWORK_CODE_ERROR",
            fault_dir=self.fault_dir,
        )
        r302 = ft.record_fault(
            script="e7_recovery",
            error_code="NETWORK_CODE_ERROR",
            message="服务器返回 code : 302",
            page_state="NETWORK_CODE_ERROR",
            fault_dir=self.fault_dir,
        )
        self.assertNotEqual(r301["fingerprint"], r302["fingerprint"])
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 2)

    def test_tap_log_tail_capped_at_20_and_sanitized(self) -> None:
        fake_key = "sk-" + "z" * 24
        entries = [{"step": i, "token": fake_key, "msg": f"step-{i}"} for i in range(35)]
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="MAX_STEPS_EXCEEDED",
            message="超步数熔断",
            tap_log=entries,
            fault_dir=self.fault_dir,
        )
        self.assertEqual(len(rec["tap_log_tail"]), 20)
        self.assertEqual(rec["tap_log_tail"][0]["step"], 15)
        self.assertEqual(rec["tap_log_tail"][-1]["step"], 34)
        self.assertEqual(rec["tap_log_tail"][0]["token"], "[REDACTED]")
        self.assertNotIn(fake_key, json.dumps(rec))

    def test_atomic_write_leaves_no_tmp_and_preserves_old_on_failure(self) -> None:
        target = os.path.join(self.fault_dir, "atomic_check.json")
        ft._atomic_write_json(target, {"v": 1})
        self.assertTrue(os.path.isfile(target))
        leftovers = [f for f in os.listdir(self.fault_dir) if f.startswith(".tmp_fault_")]
        self.assertEqual(leftovers, [])

        with mock.patch("fault_tracker.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                ft._atomic_write_json(target, {"v": 2})

        with open(target, "r", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"v": 1})
        leftovers_after = [f for f in os.listdir(self.fault_dir) if f.startswith(".tmp_fault_")]
        self.assertEqual(leftovers_after, [])

    def test_resolve_fault_lifecycle_open_fixed_ignored_and_reopen(self) -> None:
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="黑屏超时",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
        )
        fixed = ft.resolve_fault(
            rec["fault_id"],
            note="已增加加载等待退避",
            commit="abc1234",
            status="FIXED",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(fixed["status"], "FIXED")
        self.assertEqual(fixed["resolution_note"], "已增加加载等待退避")
        self.assertEqual(fixed["resolved_commit"], "abc1234")
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 0)
        self.assertEqual(len(ft.list_faults(status="FIXED", fault_dir=self.fault_dir)), 1)

        # FIXED 后若再次复发 -> 自动重开为 OPEN，count 递增
        reopened = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="黑屏超时",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(reopened["status"], "OPEN")
        self.assertEqual(reopened["count"], 2)
        self.assertEqual(reopened["resolved_commit"], "")

        # IGNORED 后再次命中 -> 保持 IGNORED，仅累计 count
        ignored = ft.resolve_fault(rec["fingerprint"], note="已知活动页忽略", status="IGNORED", fault_dir=self.fault_dir)
        self.assertEqual(ignored["status"], "IGNORED")
        again = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="黑屏超时",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(again["status"], "IGNORED")
        self.assertEqual(again["count"], 3)

    def test_list_faults_filtering_and_sorting(self) -> None:
        ft.record_fault("script_a", "ERR_LOW", "msg low", severity="P2", fault_dir=self.fault_dir)
        ft.record_fault("script_a", "ERR_HIGH", "msg high", severity="P0", fault_dir=self.fault_dir)
        for _ in range(3):
            ft.record_fault("script_b", "ERR_MED", "msg med", severity="P1", fault_dir=self.fault_dir)

        open_all = ft.list_faults(status="OPEN", fault_dir=self.fault_dir)
        self.assertEqual([r["severity"] for r in open_all], ["P0", "P1", "P2"])

        only_b = ft.list_faults(status="OPEN", script="script_b", fault_dir=self.fault_dir)
        self.assertEqual(len(only_b), 1)
        self.assertEqual(only_b[0]["count"], 3)

    def test_sanitize_text_redacts_tokens_keys_ips_and_user_paths(self) -> None:
        priv_ip = ".".join(["192", "168", "88", "12"])
        pub_ip = ".".join(["43", "156", "22", "9"])
        fake_sk = "sk-" + "AbCdEf1234567890abcd"
        fake_gh = "ghp_" + "9876543210abcdef1234"
        mac_path = "/" + "Users" + "/" + "developer" + "/secrets/key.json"
        linux_path = "/" + "home" + "/" + "devuser" + "/e7.log"
        win_path = "C:" + "\\" + "Users" + "\\" + "devwin" + "\\AppData\\e7.json"

        raw = (
            f"Authorization: Bearer tok_supersecret_999 "
            f"--api-key {fake_sk} token={fake_gh} "
            f"host={priv_ip}:16384 remote={pub_ip} local=127.0.0.1 any=0.0.0.0 "
            f"mac={mac_path} linux={linux_path} win={win_path}"
        )
        cleaned = ft.sanitize_text(raw)
        self.assertNotIn("tok_supersecret_999", cleaned)
        self.assertNotIn(fake_sk, cleaned)
        self.assertNotIn(fake_gh, cleaned)
        self.assertNotIn(priv_ip, cleaned)
        self.assertNotIn(pub_ip, cleaned)
        self.assertNotIn("developer", cleaned)
        self.assertNotIn("devuser", cleaned)
        self.assertNotIn("devwin", cleaned)
        self.assertIn("127.0.0.1", cleaned)
        self.assertIn("0.0.0.0", cleaned)
        self.assertIn("[REDACTED_IP]", cleaned)
        self.assertIn("[REDACTED_USER]", cleaned)
        self.assertIn("Bearer [REDACTED]", cleaned)

    def test_sanitize_payload_recursive_nested_structures(self) -> None:
        priv_ip = ".".join(["10", "0", "4", "25"])
        payload = {
            "api_key": "my_secret_val",
            "nested": {
                "authorization": "Bearer abcdefgh123456",
                "items": [f"connect to {priv_ip}", ("ok", 42, None)],
            },
            "safe_num": 1280,
        }
        cleaned = ft.sanitize_payload(payload)
        self.assertEqual(cleaned["api_key"], "[REDACTED]")
        self.assertEqual(cleaned["nested"]["authorization"], "[REDACTED]")
        self.assertIn("[REDACTED_IP]", cleaned["nested"]["items"][0])
        self.assertEqual(cleaned["nested"]["items"][1], ["ok", 42, None])
        self.assertEqual(cleaned["safe_num"], 1280)

    def test_record_fault_sanitizes_repro_cmd_ocr_and_snapshot(self) -> None:
        priv_ip = ".".join(["172", "16", "10", "8"])
        fake_tok = "sk-" + "1234567890abcdef1234"
        win_snap = "D:" + "\\" + "Users" + "\\" + "tester" + "\\snap.png"
        rec = ft.record_fault(
            script="e7_cli",
            error_code="ADB_ERROR",
            message=f"failed connecting to {priv_ip}",
            ocr_snippet=f"token={fake_tok}",
            repro_cmd=f"python e7_cli.py --serial {priv_ip}:5555 --token {fake_tok}",
            snapshot_path=win_snap,
            fault_dir=self.fault_dir,
        )
        dumped = json.dumps(rec, ensure_ascii=False)
        self.assertNotIn(priv_ip, dumped)
        self.assertNotIn(fake_tok, dumped)
        self.assertNotIn("tester", dumped)
        self.assertIn("[REDACTED_IP]", rec["repro_cmd"])
        self.assertIn("[REDACTED_USER]", rec["snapshot_path"])

    def test_summarize_faults_counts_top_recurring_and_markdown(self) -> None:
        r1 = ft.record_fault("e7_recovery", "ERR_A", "故障A", severity="P1", fault_dir=self.fault_dir)
        ft.record_fault("e7_recovery", "ERR_A", "故障A", severity="P1", fault_dir=self.fault_dir)
        ft.record_fault("e7_recovery", "ERR_A", "故障A", severity="P1", fault_dir=self.fault_dir)
        r2 = ft.record_fault("expedition_runner", "ERR_B", "故障B", severity="P0", fault_dir=self.fault_dir)
        r3 = ft.record_fault("delegate_runner", "ERR_C", "故障C", severity="P2", fault_dir=self.fault_dir)
        ft.resolve_fault(r3["fault_id"], note="已解决", commit="deadbee", status="FIXED", fault_dir=self.fault_dir)

        summary = ft.summarize_faults(fault_dir=self.fault_dir)
        self.assertEqual(summary["open_count"], 2)
        self.assertEqual(summary["fixed_count"], 1)
        self.assertEqual(summary["ignored_count"], 0)
        self.assertEqual(summary["top_recurring"][0]["fault_id"], r1["fault_id"])
        self.assertEqual(summary["top_recurring"][0]["count"], 3)
        self.assertTrue(os.path.isfile(summary["md_path"]))

        with open(summary["md_path"], "r", encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn(r1["fault_id"], md_text)
        self.assertIn(r2["fault_id"], md_text)
        self.assertNotIn(r3["fault_id"], md_text)

    def test_validation_errors_on_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            ft.record_fault("", "ERR", "msg", fault_dir=self.fault_dir)
        with self.assertRaises(ValueError):
            ft.record_fault("script", "", "msg", fault_dir=self.fault_dir)
        with self.assertRaises(ValueError):
            ft.record_fault("script", "ERR", "msg", severity="P9", fault_dir=self.fault_dir)
        with self.assertRaises(FileNotFoundError):
            ft.resolve_fault("FLT-000000000000", fault_dir=self.fault_dir)

    def test_cli_register_subparser_list_show_resolve_export(self) -> None:
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="VERSION_ERR",
            message="无法连接至版本服务器",
            page_state="VERSION_SERVER_ERROR",
            severity="P0",
            fault_dir=self.fault_dir,
        )
        parent = argparse.ArgumentParser()
        sub = parent.add_subparsers(dest="cmd", required=True)
        ft.register_subparser(sub)

        # 1) list --json-out
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ft.run_cli(parent.parse_args(["faults", "list", "--fault-dir", self.fault_dir, "--json-out"]))
        self.assertEqual(rc, 0)
        listed = json.loads(buf.getvalue())
        self.assertTrue(listed["ok"])
        self.assertEqual(listed["count"], 1)

        # 2) show --json-out
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ft.run_cli(parent.parse_args(["faults", "show", rec["fault_id"], "--fault-dir", self.fault_dir, "--json-out"]))
        self.assertEqual(rc, 0)
        shown = json.loads(buf.getvalue())
        self.assertEqual(shown["fault"]["fingerprint"], rec["fingerprint"])

        # 3) resolve --json-out
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ft.run_cli(
                parent.parse_args(
                    [
                        "faults",
                        "resolve",
                        rec["fault_id"],
                        "--note",
                        "已切换节点",
                        "--commit",
                        "112233a",
                        "--fault-dir",
                        self.fault_dir,
                        "--json-out",
                    ]
                )
            )
        self.assertEqual(rc, 0)
        resolved = json.loads(buf.getvalue())
        self.assertEqual(resolved["fault"]["status"], "FIXED")

        # 4) export --out --json-out
        out_json = os.path.join(self._tmp.name, "exported_faults.json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ft.run_cli(
                parent.parse_args(["faults", "export", "--out", out_json, "--fault-dir", self.fault_dir, "--json-out"])
            )
        self.assertEqual(rc, 0)
        exported = json.loads(buf.getvalue())
        self.assertEqual(exported["summary"]["fixed_count"], 1)
        self.assertTrue(os.path.isfile(out_json))

    def test_cli_main_standalone_and_missing_show_returns_nonzero(self) -> None:
        ft.record_fault("e7_recovery", "NET_301", "code : 301", fault_dir=self.fault_dir)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = ft.main(["--json-out", "--fault-dir", self.fault_dir, "list"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["count"], 1)

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc_missing = ft.main(["show", "FLT-nonexistent00", "--fault-dir", self.fault_dir])
        self.assertEqual(rc_missing, 1)

    def test_sanitize_json_kv_hyphen_and_camel_keys(self) -> None:
        raw_json_str = '{"password": "super_secret_pwd", "apiKey": "myKey999", "X-Api-Key": "hdrKey123"}'
        cleaned_str = ft.sanitize_text(raw_json_str)
        self.assertNotIn("super_secret_pwd", cleaned_str)
        self.assertNotIn("myKey999", cleaned_str)
        self.assertNotIn("hdrKey123", cleaned_str)
        parsed = json.loads(cleaned_str)
        self.assertEqual(parsed["password"], "[REDACTED]")
        self.assertEqual(parsed["apiKey"], "[REDACTED]")
        self.assertEqual(parsed["X-Api-Key"], "[REDACTED]")

        payload = {
            "X-Api-Key": "secret-a",
            "access-token": "secret-b",
            "apiKey": "secret-c",
            "accessToken": "secret-d",
            "clientSecret": "secret-e",
            "normalField": "keep_me",
        }
        cleaned_payload = ft.sanitize_payload(payload)
        for k in ("X-Api-Key", "access-token", "apiKey", "accessToken", "clientSecret"):
            self.assertEqual(cleaned_payload[k], "[REDACTED]", f"key={k} not redacted")
        self.assertEqual(cleaned_payload["normalField"], "keep_me")

    def test_sanitize_pem_jwt_and_bracketed_user_paths(self) -> None:
        pem_head = "-----" + "BEGIN RSA " + "PRIVATE " + "KEY" + "-----"
        pem_foot = "-----" + "END RSA " + "PRIVATE " + "KEY" + "-----"
        fake_pem = f"{pem_head}\nMIIEowIBAAKCAQEA1234567890\n{pem_foot}"
        fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV"
        unix_paren = "(/" + "Users" + "/" + "alice" + ")"
        linux_arr = '[/' + "home" + "/" + "bob" + "]"
        win_json = '{"p": "C:' + "\\" + "Users" + "\\" + "carol" + '"}'

        raw = f"pem={fake_pem} jwt={fake_jwt} u={unix_paren} l={linux_arr} w={win_json}"
        cleaned = ft.sanitize_text(raw)
        self.assertNotIn("MIIEowIBAAKCAQEA1234567890", cleaned)
        self.assertNotIn("SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV", cleaned)
        self.assertNotIn("alice", cleaned)
        self.assertNotIn("bob", cleaned)
        self.assertNotIn("carol", cleaned)
        self.assertIn("[REDACTED_PEM_KEY]", cleaned)
        self.assertIn("[REDACTED_JWT]", cleaned)
        self.assertIn("[REDACTED_USER]", cleaned)

    def test_export_cli_sanitizes_summary_paths(self) -> None:
        ft.record_fault("e7_recovery", "ERR_EXPORT", "export check", fault_dir=self.fault_dir)
        fake_summary = {
            "schema_version": ft.FAULT_SCHEMA_VERSION,
            "fault_dir": "C:" + "\\" + "Users" + "\\" + "secretowner" + "\\faults",
            "total_count": 1,
            "open_count": 1,
            "fixed_count": 0,
            "ignored_count": 0,
            "top_recurring": [],
            "index_path": "/" + "Users" + "/" + "secretowner" + "/faults/index.json",
            "md_path": "/" + "home" + "/" + "secretowner" + "/faults/OPEN_FAULTS.md",
        }
        out_json = os.path.join(self._tmp.name, "sanitized_export.json")
        parent = argparse.ArgumentParser()
        sub = parent.add_subparsers(dest="cmd", required=True)
        ft.register_subparser(sub)
        buf = io.StringIO()
        with mock.patch("fault_tracker.summarize_faults", return_value=fake_summary):
            with redirect_stdout(buf):
                rc = ft.run_cli(
                    parent.parse_args(
                        ["faults", "export", "--out", out_json, "--fault-dir", self.fault_dir, "--json-out"]
                    )
                )
        self.assertEqual(rc, 0)
        exported = json.loads(buf.getvalue())
        self.assertNotIn("secretowner", json.dumps(exported))
        self.assertIn("[REDACTED_USER]", exported["summary"]["fault_dir"])
        self.assertIn("[REDACTED_USER]", exported["summary"]["index_path"])
        self.assertIn("[REDACTED_USER]", exported["summary"]["md_path"])
        with open(out_json, "r", encoding="utf-8") as fh:
            file_text = fh.read()
        self.assertNotIn("secretowner", file_text)

    def test_atomic_write_retries_on_transient_permission_error(self) -> None:
        target = os.path.join(self.fault_dir, "retry_perm.json")
        real_replace = os.replace
        calls = {"n": 0}
        sleeps: list[float] = []

        def flaky_replace(src: str, dst: str) -> None:
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError("transient lock")
            real_replace(src, dst)

        with mock.patch("fault_tracker.os.replace", side_effect=flaky_replace):
            ft._atomic_write_text(target, '{"ok": true}\n', max_retries=5, sleep_fn=sleeps.append)

        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(sleeps), 2)
        self.assertTrue(all(0.02 <= s <= 0.05 for s in sleeps))
        with open(target, "r", encoding="utf-8") as fh:
            self.assertEqual(json.loads(fh.read()), {"ok": True})

    def test_fault_dir_lock_cleans_stale_lock_and_releases(self) -> None:
        os.makedirs(self.fault_dir, exist_ok=True)
        lock_path = os.path.join(self.fault_dir, ft.LOCK_FILENAME)
        with open(lock_path, "w", encoding="utf-8") as fh:
            fh.write("stale lock\n")
        # 把 mtime 设为 120 秒前模拟僵死进程遗留锁
        old_ts = os.path.getmtime(lock_path) - 120.0
        os.utime(lock_path, (old_ts, old_ts))

        rec = ft.record_fault("e7_recovery", "LOCK_TEST", "stale lock recovery", fault_dir=self.fault_dir)
        self.assertEqual(rec["count"], 1)
        self.assertFalse(os.path.exists(lock_path))

    def test_get_fault_blocks_path_traversal(self) -> None:
        outside_path = os.path.join(self._tmp.name, "outside.json")
        with open(outside_path, "w", encoding="utf-8") as fh:
            json.dump({"fault_id": "LEAKED", "fingerprint": "000000000000"}, fh)
        os.makedirs(self.fault_dir, exist_ok=True)

        self.assertIsNone(ft.get_fault("../outside", fault_dir=self.fault_dir))
        self.assertIsNone(ft.get_fault("..\\outside", fault_dir=self.fault_dir))
        self.assertIsNone(ft.get_fault("FLT-../outside", fault_dir=self.fault_dir))

    def test_gbk_strict_stdout_json_and_plain_text_with_non_gbk_chars(self) -> None:
        """回归 Windows GBK 控制台编码崩溃：含 \\u2027 / ★ / ⚠️ 字符在严格 gbk stdout 下必须零崩溃并输出合法 JSON/文本。"""
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="MAX_STEPS_EXCEEDED",
            message="超时 秘密\u2027狡免窟 ★ ⚠️",
            page_state="LOBBY",
            ocr_snippet="★ New Substory 支线故事 | 秘密\u2027狡免窟 | ⚠️ 提示",
            fault_dir=self.fault_dir,
        )
        # 追加超过 8192B 的负载，验证先内存预检编码再输出不会出现半截写入污染 JSON
        ft.record_fault(
            script="e7_recovery",
            error_code="LARGE_PAYLOAD_CHECK",
            message="大负载填充 " + ("A" * 10000) + " 秘密\u2027狡免窟",
            page_state="LOBBY",
            ocr_snippet="B" * 4000 + "秘密\u2027狡免窟",
            fault_dir=self.fault_dir,
        )

        parent = argparse.ArgumentParser()
        sub = parent.add_subparsers(dest="cmd", required=True)
        ft.register_subparser(sub)

        # 1) --json-out 在严格 gbk TextIOWrapper 下不崩、不半截、无损可解析
        raw_json_buf = io.BytesIO()
        gbk_stdout = io.TextIOWrapper(raw_json_buf, encoding="gbk", errors="strict")
        with redirect_stdout(gbk_stdout):
            rc = ft.run_cli(parent.parse_args(["faults", "list", "--status", "OPEN", "--fault-dir", self.fault_dir, "--json-out"]))
        gbk_stdout.flush()
        self.assertEqual(rc, 0)
        parsed = json.loads(raw_json_buf.getvalue().decode("gbk"))
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["count"], 2)
        by_id = {f["fault_id"]: f for f in parsed["faults"]}
        self.assertIn(rec["fault_id"], by_id)
        self.assertIn("秘密\u2027狡免窟", by_id[rec["fault_id"]]["ocr_snippet"])
        self.assertIn("★", by_id[rec["fault_id"]]["ocr_snippet"])

        # 2) 纯文本模式（不带 --json-out）在严格 gbk TextIOWrapper 下也不崩
        raw_txt_buf = io.BytesIO()
        gbk_txt_stdout = io.TextIOWrapper(raw_txt_buf, encoding="gbk", errors="strict")
        with redirect_stdout(gbk_txt_stdout):
            rc_txt = ft.run_cli(parent.parse_args(["faults", "list", "--status", "OPEN", "--fault-dir", self.fault_dir]))
        gbk_txt_stdout.flush()
        self.assertEqual(rc_txt, 0)
        txt_out = raw_txt_buf.getvalue().decode("gbk")
        self.assertIn(rec["fault_id"], txt_out)
        self.assertIn("MAX_STEPS_EXCEEDED", txt_out)

    def test_e7_cli_subprocess_gbk_env_faults_list_json_and_text(self) -> None:
        """端到端验证 e7_cli.py faults list 在 PYTHONUTF8=0 + PYTHONIOENCODING=gbk 子进程下稳定返回 exit 0。"""
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="MAX_STEPS_EXCEEDED",
            message="超时 秘密\u2027狡免窟 ★",
            page_state="LOBBY",
            ocr_snippet="★ New Substory | 秘密\u2027狡免窟 | ⚠️",
            fault_dir=self.fault_dir,
        )
        cli_path = os.path.join(_SCRIPT_DIR, "e7_cli.py")
        gbk_env = dict(os.environ)
        gbk_env["PYTHONUTF8"] = "0"
        gbk_env["PYTHONIOENCODING"] = "gbk"

        # 1) --json-out
        proc_json = subprocess.run(
            [sys.executable, cli_path, "faults", "list", "--status", "OPEN", "--fault-dir", self.fault_dir, "--json-out"],
            capture_output=True,
            env=gbk_env,
            check=False,
        )
        self.assertEqual(proc_json.returncode, 0, f"stderr={proc_json.stderr!r} stdout={proc_json.stdout!r}")
        payload = json.loads(proc_json.stdout.decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["faults"][0]["fault_id"], rec["fault_id"])
        self.assertIn("秘密\u2027狡免窟", payload["faults"][0]["ocr_snippet"])
        self.assertIn("★", payload["faults"][0]["ocr_snippet"])

        # 2) 不带 --json-out（纯文本）
        proc_txt = subprocess.run(
            [sys.executable, cli_path, "faults", "list", "--status", "OPEN", "--fault-dir", self.fault_dir],
            capture_output=True,
            env=gbk_env,
            check=False,
        )
        self.assertEqual(proc_txt.returncode, 0, f"stderr={proc_txt.stderr!r} stdout={proc_txt.stdout!r}")
        txt_out = proc_txt.stdout.decode("utf-8")
        self.assertIn(rec["fault_id"], txt_out)
        self.assertIn("秘密\u2027狡免窟", txt_out)

    def test_redteam_p2_stdio_reconfigure_and_lying_stream_atomic_fallbacks(self) -> None:
        """红队 P2-2 回归：reconfigure 抛 TypeError/NotImplementedError 不崩、虚报 utf-8 流不二次抛错、JSON 永不拼接双 JSON。"""
        # 1) configure_utf8_stdio 捕获 TypeError 与 NotImplementedError
        class BadReconfigStream:
            def __init__(self, exc: Exception) -> None:
                self._exc = exc

            def reconfigure(self, **_kwargs) -> None:
                raise self._exc

        with (
            mock.patch.object(sys, "stdout", BadReconfigStream(TypeError("bad kwargs"))),
            mock.patch.object(sys, "stderr", BadReconfigStream(NotImplementedError("unsupported"))),
        ):
            ft.configure_utf8_stdio()

        # 2) 虚报 encoding="utf-8" 却拒绝非 ASCII 的流：safe_print_text 强制 ASCII 降级不二次抛错
        class LyingUtf8Stream:
            encoding = "utf-8"

            def __init__(self) -> None:
                self.chunks: list[str] = []

            def write(self, s: str) -> int:
                s.encode("ascii")
                self.chunks.append(s)
                return len(s)

            def flush(self) -> None:
                pass

        lying_txt = LyingUtf8Stream()
        ft.safe_print_text("超时 秘密\u2027狡免窟 ★", stream=lying_txt)
        rendered_txt = "".join(lying_txt.chunks)
        self.assertTrue(rendered_txt.isascii())
        self.assertIn("?", rendered_txt)

        # 3) 可 seek 的虚报 utf-8 流在半截写入后抛 UnicodeEncodeError：safe_print_json 必须回滚且仅输出单份合法 JSON
        class PartialLyingSeekableStream:
            encoding = "utf-8"

            def __init__(self) -> None:
                self._buf = io.StringIO()

            def tell(self) -> int:
                return self._buf.tell()

            def seek(self, pos: int) -> int:
                return self._buf.seek(pos)

            def truncate(self, pos: int | None = None) -> int:
                return self._buf.truncate(pos)

            def flush(self) -> None:
                self._buf.flush()

            def write(self, s: str) -> int:
                for ch in s:
                    if ord(ch) > 127:
                        raise UnicodeEncodeError("ascii", s, s.index(ch), s.index(ch) + 1, "lying utf8")
                    self._buf.write(ch)
                return len(s)

            def getvalue(self) -> str:
                return self._buf.getvalue()

        partial_stream = PartialLyingSeekableStream()
        payload = {"ok": True, "ocr": "秘密\u2027狡免窟 ★", "pad": "X" * 200}
        ft.safe_print_json(payload, stream=partial_stream)
        raw_out = partial_stream.getvalue()
        parsed = json.loads(raw_out)
        self.assertEqual(parsed, payload)

        # 4) 无 encoding 属性的非 StringIO 未知流：safe_print_json 首次即用 ensure_ascii=True，单次写入无二次重试
        class UnknownNoEncodingStream:
            def __init__(self) -> None:
                self.writes: list[str] = []

            def write(self, s: str) -> int:
                s.encode("ascii")
                self.writes.append(s)
                return len(s)

            def flush(self) -> None:
                pass

        unknown_stream = UnknownNoEncodingStream()
        ft.safe_print_json(payload, stream=unknown_stream)
        self.assertEqual(len(unknown_stream.writes), 1)
        self.assertEqual(json.loads(unknown_stream.writes[0]), payload)

    def test_record_fault_local_ai_diag_optional_backward_compat_and_sanitization(self) -> None:
        """回归 v1.17.0：local_ai_diag 默认 None 完全向后兼容；传入时脱敏、限容、不改指纹且写入 OPEN_FAULTS.md。"""
        base_rec = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="连续 4 步处于未知界面",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
        )
        self.assertNotIn("local_ai_diag", base_rec)

        priv_ip = ".".join(["10", "88", "0", "7"])
        fake_sk = "sk-" + "FaultDiagSecret1234567890"
        win_path = "C:" + "\\" + "Users" + "\\" + "tester01" + "\\shot.png"
        diag_payload = {
            "schema_version": "1.0.0",
            "ok": True,
            "status": "ok",
            "advisory_only": True,
            "token": fake_sk,
            "context_hint": f"from {priv_ip} file={win_path}",
            "elements": [
                {"id": i, "type": "button", "content": f"关闭 {priv_ip} " + ("X" * 60), "center": [640, 480]}
                for i in range(40)
            ],
            "attribution": {"category": "popup_overlay", "confidence": 0.91, "model": "d3-mini"},
        }
        merged = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="连续 4 步处于未知界面",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
            local_ai_diag=diag_payload,
        )
        # 指纹去重保持一致，count 累加
        self.assertEqual(merged["fingerprint"], base_rec["fingerprint"])
        self.assertEqual(merged["count"], 2)
        self.assertIn("local_ai_diag", merged)
        self.assertTrue(merged["local_ai_diag"]["advisory_only"])
        self.assertEqual(merged["local_ai_diag"]["token"], "[REDACTED]")

        # 全量脱敏与字节体积上限校验
        serialized = json.dumps(merged, ensure_ascii=False)
        self.assertNotIn(priv_ip, serialized)
        self.assertNotIn(fake_sk, serialized)
        self.assertNotIn("tester01", serialized)
        diag_bytes = len(json.dumps(merged["local_ai_diag"], ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(diag_bytes, ft.MAX_LOCAL_AI_DIAG_BYTES)

        # 后续复现未传 local_ai_diag 时保留已有诊断附注
        merged_again = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="连续 4 步处于未知界面",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(merged_again["count"], 3)
        self.assertIn("local_ai_diag", merged_again)

        # OPEN_FAULTS.md 包含脱敏后的可读摘要
        with open(os.path.join(self.fault_dir, "OPEN_FAULTS.md"), "r", encoding="utf-8") as fh:
            md_text = fh.read()
        self.assertIn("Local AI Diag (advisory)", md_text)
        self.assertIn("category=popup_overlay", md_text)
        self.assertNotIn(priv_ip, md_text)

    def test_redteam_p1_p2_sanitize_ipv6_private_domains_advisory_lock_non_json_and_md_clean(self) -> None:
        """红队回归（P1-1/P1-4/P2-4）：IPv6/私有域名/非回环端口脱敏、advisory_only 强锁 True、非 JSON 原语归一化与 MD 清理。"""
        from pathlib import Path

        # 1) P1-1: IPv6、私有域名与非回环 IPv4 端口全部脱敏，且不误伤回环/时间戳/公开域名
        priv_v4 = ".".join(["192", "168", "50", "9"])
        raw = (
            f"v4={priv_v4}:8100 ts=http://gpu-box.tail99.ts.net:8100/v1 "
            f"local=nas.local:9000 lan=edge.lan:7788 "
            f"v6b=http://[fd7a:115c:a1e0::1]:8100/v1 v6=fe80::1234:5678 "
            f"loop=127.0.0.1:8100 loop6=[::1]:8100 time=2026-12-10T10:00:01Z pub=https://page.onstove.com/"
        )
        cleaned = ft.sanitize_text(raw)
        self.assertNotIn(priv_v4, cleaned)
        self.assertNotIn(":8100/v1", cleaned)
        self.assertNotIn("gpu-box.tail99.ts.net", cleaned)
        self.assertNotIn("nas.local", cleaned)
        self.assertNotIn(":9000", cleaned)
        self.assertNotIn("edge.lan", cleaned)
        self.assertNotIn(":7788", cleaned)
        self.assertNotIn("fd7a:115c:a1e0::1", cleaned)
        self.assertNotIn("fe80::1234:5678", cleaned)
        self.assertIn("127.0.0.1:8100", cleaned)
        self.assertIn("[::1]:8100", cleaned)
        self.assertIn("10:00:01", cleaned)
        self.assertIn("https://page.onstove.com/", cleaned)

        # 2) P1-4 + P2-4: advisory_only=False 强改 True、set/Path/NaN 零崩溃、超大中文严格 <= 4096B、MD 清理反引号与 \r
        dirty_diag = {
            "schema_version": "超长版本" * 200,
            "ok": True,
            "status": "ok`injected`\r\nline2",
            "advisory_only": False,
            "reason": "原因`bad`\r\n" + ("中" * 2000),
            "tags": {"b", "a"},
            "local_file": Path("snapshots/screen.png"),
            "nan_val": float("nan"),
            "attribution": {"category": "ui_drift`x`\r", "confidence": float("inf")},
        }
        rec = ft.record_fault(
            script="e7_recovery",
            error_code="UNKNOWN_SCREEN_TIMEOUT",
            message="红队回归测试",
            page_state="UNKNOWN",
            fault_dir=self.fault_dir,
            local_ai_diag=dirty_diag,
        )
        diag_out = rec["local_ai_diag"]
        self.assertTrue(diag_out["advisory_only"])
        diag_bytes = len(json.dumps(diag_out, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLessEqual(diag_bytes, ft.MAX_LOCAL_AI_DIAG_BYTES)

        with open(os.path.join(self.fault_dir, "OPEN_FAULTS.md"), "r", encoding="utf-8") as fh:
            md_text = fh.read()
        diag_lines = [ln for ln in md_text.splitlines() if "Local AI Diag (advisory):" in ln]
        self.assertEqual(len(diag_lines), 1)
        self.assertNotIn("\r", diag_lines[0])
        # 行内反引号仅有一对包裹整段摘要，内部无注入反引号
        self.assertEqual(diag_lines[0].count("`"), 2)

    def test_version_server_error_variants_dedup_consistent_fingerprint_and_count(self) -> None:
        """回归 FLT-0eb615b135e0 / FLT-dc290c423751 / FLT-42bae56799a2：3 条 VERSION_SERVER_ERROR 变体稳定生成同一指纹并累加 count。"""
        variants = [
            {
                "message": "冷重启后仍无法连接至版本服务器（无法连接至版本服务器 | 第士7史诗 | App:1.0.1030 R:0 T:0 M:0'S:0 SG），确认为网络/代理节点或官方维护故障，已 Fail-Closed 终止。",
                "ocr_snippet": "无法连接至版本服务器 | 第士7史诗 | App:1.0.1030 R:0 T:0 M:0'S:0 SG",
                "repro_cmd": "python e7_recovery.py recover --target guild_war --execute",
            },
            {
                "message": "冷重启后仍无法连接至版本服务器（无法连接至版本服务器 | 点击重试 | App:1.0.1030 R:0 T:0 M:0'S:0 SG），确认为网络/代理节点或官方维护故障，已 Fail-Closed 终止。",
                "ocr_snippet": "无法连接至版本服务器 | 点击重试 | App:1.0.1030 R:0 T:0 M:0'S:0 SG",
                "repro_cmd": "python e7_recovery.py recover --target lobby --execute",
            },
            {
                "message": "冷重启后仍无法连接至版本服务器（无法连接至版本服务器 | 第士7史诗 | App:1.0.1030 R:0 T:0 M:0'S:0 HK），确认为网络/代理节点或官方维护故障，已 Fail-Closed 终止。",
                "ocr_snippet": "无法连接至版本服务器 | 第士7史诗 | App:1.0.1030 R:0 T:0 M:0'S:0 HK",
                "repro_cmd": "python e7_recovery.py recover --target lobby --execute",
            },
        ]
        recs = [
            ft.record_fault(
                script="e7_recovery",
                error_code="NETWORK_UNREACHABLE_AFTER_RESTART",
                message=v["message"],
                page_state="VERSION_SERVER_ERROR",
                ocr_snippet=v["ocr_snippet"],
                repro_cmd=v["repro_cmd"],
                severity="P0",
                fault_dir=self.fault_dir,
            )
            for v in variants
        ]
        self.assertEqual(recs[0]["fingerprint"], recs[1]["fingerprint"])
        self.assertEqual(recs[1]["fingerprint"], recs[2]["fingerprint"])
        self.assertEqual([r["count"] for r in recs], [1, 2, 3])
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 1)

        # 同时校验 normalize_message 对 OCR 噪点、版本/区域后缀与动态参数归一化，且仍严格区分 code:301 与 code:302
        n_sg = ft.normalize_message(
            "冷重启失败（无法连接 | 第士7史诗 | SG）App:1.0.1030 R:0 T:0 M:0'S:0 SG probes=9/20 --target guild_war"
        )
        n_hk = ft.normalize_message(
            "冷重启失败（无法连接 | 点击重试 | HK）App:1.0.1030 R:0 T:0 M:0'S:0 HK probes=15/20 --target lobby"
        )
        self.assertEqual(n_sg, n_hk)

        fp_301 = ft.compute_fingerprint(
            "e7_recovery",
            "NETWORK_UNREACHABLE_AFTER_RESTART",
            "NETWORK_CODE_ERROR",
            "冷重启后仍持续返回网络错误 code:301，已终止。",
        )
        fp_302 = ft.compute_fingerprint(
            "e7_recovery",
            "NETWORK_UNREACHABLE_AFTER_RESTART",
            "NETWORK_CODE_ERROR",
            "冷重启后仍持续返回网络错误 code:302，已终止。",
        )
        self.assertNotEqual(fp_301, fp_302)

        # RECONNECT_WATCH_TIMEOUT 相同原因不同探针次数合并，不同原因保持区分
        fp_rw_a = ft.compute_fingerprint(
            "e7_recovery",
            "RECONNECT_WATCH_TIMEOUT",
            "VERSION_SERVER_ERROR",
            "断线连线守候超时仍未连通（MAX_RECONNECT_PROBES_EXCEEDED，probes=9/20，wait=1623.0s/3600.0s）",
        )
        fp_rw_b = ft.compute_fingerprint(
            "e7_recovery",
            "RECONNECT_WATCH_TIMEOUT",
            "VERSION_SERVER_ERROR",
            "断线连线守候超时仍未连通（MAX_RECONNECT_PROBES_EXCEEDED，probes=20/20，wait=3599.5s/3600.0s）",
        )
        fp_rw_c = ft.compute_fingerprint(
            "e7_recovery",
            "RECONNECT_WATCH_TIMEOUT",
            "VERSION_SERVER_ERROR",
            "连通性探针报通后重登上线连续失败达到上限 (2/2 轮)，累计探针 9 次，已 Fail-Closed 终止。",
        )
        self.assertEqual(fp_rw_a, fp_rw_b)
        self.assertNotEqual(fp_rw_a, fp_rw_c)

    def test_legacy_fault_records_backward_compat_read_list_and_resolve(self) -> None:
        """历史旧 fingerprint 故障单（如 FLT-0eb615b135e0 / FLT-dc290c423751 / FLT-42bae56799a2）必须保持 100% 读取与 resolve 兼容。"""
        os.makedirs(self.fault_dir, exist_ok=True)
        legacy_fps = ("0eb615b135e0", "dc290c423751", "42bae56799a2")
        for fp in legacy_fps:
            legacy_rec = {
                "schema_version": "1.0.0",
                "fault_id": f"FLT-{fp}",
                "fingerprint": fp,
                "status": "OPEN",
                "count": 2,
                "first_seen": "2026-12-10T12:00:00Z",
                "last_seen": "2026-12-10T13:00:00Z",
                "script": "e7_recovery",
                "error_code": "NETWORK_UNREACHABLE_AFTER_RESTART",
                "severity": "P0",
                "message": f"legacy record {fp}",
                "page_state": "VERSION_SERVER_ERROR",
                "ocr_snippet": "无法连接至版本服务器",
                "tap_log_tail": [],
                "repro_cmd": "python e7_recovery.py recover --target lobby --execute",
                "snapshot_path": "",
                "resolution_note": "",
                "resolved_commit": "",
            }
            with open(os.path.join(self.fault_dir, f"{fp}.json"), "w", encoding="utf-8") as fh:
                json.dump(legacy_rec, fh, ensure_ascii=False, indent=2)

        # 读取（完整 fault_id / 完整 fp / 前缀）与列表全部兼容
        got = ft.get_fault("FLT-0eb615b135e0", fault_dir=self.fault_dir)
        self.assertIsNotNone(got)
        assert got is not None
        self.assertEqual(got["fingerprint"], "0eb615b135e0")
        self.assertEqual(ft.get_fault("0eb615b1", fault_dir=self.fault_dir)["fault_id"], "FLT-0eb615b135e0")
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 3)

        # resolve 原地更新旧单不改旧 fault_id/fingerprint，且同步刷新索引与 Markdown
        resolved = ft.resolve_fault(
            "FLT-0eb615b135e0",
            note="已修复指纹分裂并归并新单",
            commit="abc1234",
            status="FIXED",
            fault_dir=self.fault_dir,
        )
        self.assertEqual(resolved["fault_id"], "FLT-0eb615b135e0")
        self.assertEqual(resolved["fingerprint"], "0eb615b135e0")
        self.assertEqual(resolved["status"], "FIXED")
        self.assertEqual(resolved["resolved_commit"], "abc1234")
        self.assertEqual(len(ft.list_faults(status="OPEN", fault_dir=self.fault_dir)), 2)
        self.assertEqual(len(ft.list_faults(status="FIXED", fault_dir=self.fault_dir)), 1)

        # GBK 控制台下经 CLI 列出并查看历史单不报编码错误
        e7_cli_path = os.path.join(_SCRIPT_DIR, "e7_cli.py")
        env = dict(os.environ)
        env["PYTHONUTF8"] = "0"
        env["PYTHONIOENCODING"] = "gbk"
        proc = subprocess.run(
            [sys.executable, e7_cli_path, "faults", "show", "FLT-0eb615b135e0", "--fault-dir", self.fault_dir, "--json-out"],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr!r}")
        shown = json.loads(proc.stdout.decode("utf-8"))
        self.assertTrue(shown["ok"])
        self.assertEqual(shown["fault"]["status"], "FIXED")

    def test_redteam_p2_1_metric_keys_nested_parens_and_consecutive_times(self) -> None:
        """红队 P2-1 回归：保留指标键名不坍塌、支持全角嵌套半角括号 OCR 折叠、同时覆盖 连续 N 步 与 连续 N 次。"""
        # 1) 不同指标键名绝不坍塌为同一指纹；相同指标键名不同数值合并
        self.assertNotEqual(
            ft.normalize_message("恢复失败 tap_retries=2"),
            ft.normalize_message("恢复失败 cold_restarts=1"),
        )
        self.assertEqual(
            ft.normalize_message("恢复失败 tap_retries=2"),
            ft.normalize_message("恢复失败 tap_retries=5"),
        )
        self.assertNotEqual(
            ft.compute_fingerprint("custom_script", "CUSTOM_ERR", "LOBBY", "预算耗尽 tap_retries=2"),
            ft.compute_fingerprint("custom_script", "CUSTOM_ERR", "LOBBY", "预算耗尽 cold_restarts=1"),
        )

        # 2) 全角括号内含半角括号（及半角嵌套半角括号）的 OCR 片段正确折叠
        self.assertEqual(
            ft.normalize_message("进入失败（无法连接 | 副本(地狱) | SG）"),
            ft.normalize_message("进入失败（无法连接 | 副本(普通) | HK）"),
        )
        self.assertEqual(
            ft.normalize_message("进入失败(无法连接 | 副本(地狱) | SG)"),
            ft.normalize_message("进入失败(无法连接 | 副本(普通) | HK)"),
        )

        # 3) 同时折叠 连续 N 步 与 连续 N 次，且保留 步/次 语义区分
        self.assertEqual(
            ft.normalize_message("连续 4 次 BACK 无变化"),
            ft.normalize_message("连续 15 次 BACK 无变化"),
        )
        self.assertEqual(
            ft.normalize_message("连续 4 步未知画面"),
            ft.normalize_message("连续 20 步未知画面"),
        )
        self.assertNotEqual(
            ft.normalize_message("连续 4 次"),
            ft.normalize_message("连续 4 步"),
        )


if __name__ == "__main__":
    unittest.main()
