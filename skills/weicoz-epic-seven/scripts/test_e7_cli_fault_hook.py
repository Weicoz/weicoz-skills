#!/usr/bin/env python3
"""e7_cli.py 全局故障自动落单钩子单元测试。"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import batch_enhancer as be
import batch_selector as bs
import e7_cli
import fault_tracker as ft


class TestE7CliFaultHook(unittest.TestCase):
    def _list_faults(self, fault_dir: str) -> list[dict]:
        return ft.list_faults(fault_dir=fault_dir)

    def test_execute_safety_exception_auto_records_fault(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {
                ft.ENV_FAULT_DIR: td,
                e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: "",
            }

            def boom(_args):
                raise bs.BatchSelectorSafetyError(
                    "SLOT_ALIGN_CONFLICT",
                    "4x4 槽位存在歧义无法唯一对齐",
                    {"page_state": "batch_preview", "snapshot_path": "snap.png"},
                )

            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(e7_cli, "run_select_batch", side_effect=boom), \
                 redirect_stderr(buf):
                rc = e7_cli.main(["select-batch", "--export", "exp.json", "--execute"])

            self.assertEqual(rc, 2)
            self.assertIn("SLOT_ALIGN_CONFLICT", buf.getvalue())
            faults = self._list_faults(td)
            self.assertEqual(len(faults), 1)
            f0 = faults[0]
            self.assertEqual(f0["script"], "e7_cli:select-batch")
            self.assertEqual(f0["error_code"], "SLOT_ALIGN_CONFLICT")
            self.assertEqual(f0["page_state"], "BATCH_PREVIEW")
            self.assertEqual(f0["severity"], "P1")
            self.assertIn("select-batch", f0["repro_cmd"])

    def test_execute_nonzero_return_extracts_stderr_code_and_preserves_output(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {
                ft.ENV_FAULT_DIR: td,
                e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: "",
            }

            def fail_rc(_args):
                print("错误：[STAGE_SETTLE_TIMEOUT] 槽位 0 强化徽章未落定", file=sys.stderr)
                return 2

            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(e7_cli, "run_batch_enhance", side_effect=fail_rc), \
                 redirect_stderr(buf):
                rc = e7_cli.main(["batch-enhance", "--registry", "reg.json", "--execute"])

            self.assertEqual(rc, 2)
            self.assertIn("STAGE_SETTLE_TIMEOUT", buf.getvalue())
            faults = self._list_faults(td)
            self.assertEqual(len(faults), 1)
            self.assertEqual(faults[0]["script"], "e7_cli:batch-enhance")
            self.assertEqual(faults[0]["error_code"], "STAGE_SETTLE_TIMEOUT")

    def test_dry_run_never_pollutes_fault_tracker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {
                ft.ENV_FAULT_DIR: td,
                e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: "",
            }

            def fail_dry(_args):
                print("错误：[CONFIG_ERROR] 离线 dry-run 参数错误", file=sys.stderr)
                return 2

            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(e7_cli, "run_lock_cli", side_effect=fail_dry), \
                 redirect_stderr(buf):
                rc_explicit = e7_cli.main(["lock", "--ids", "1", "--dry-run"])
                rc_default = e7_cli.main(["lock", "--ids", "1"])

            self.assertEqual(rc_explicit, 2)
            self.assertEqual(rc_default, 2)
            self.assertEqual(self._list_faults(td), [])

    def test_env_var_and_no_fault_log_flag_disable_recording(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            def boom(_args):
                raise be.BatchEnhanceSafetyError("PARSE_ERROR", "实机 OCR 解析失败")

            # 1) 环境变量 E7_DISABLE_AUTO_FAULT_LOG=1 关闭自动落单，并保留异常退出语义
            buf_env = io.StringIO()
            with mock.patch.dict(
                os.environ,
                {ft.ENV_FAULT_DIR: td, e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: "1"},
                clear=False,
            ), mock.patch.object(e7_cli, "run_batch_enhance", side_effect=boom), redirect_stderr(buf_env):
                with self.assertRaises(be.BatchEnhanceSafetyError):
                    e7_cli.main(["batch-enhance", "--registry", "reg.json", "--execute"])
            self.assertEqual(self._list_faults(td), [])

            # 2) --no-fault-log 置于子命令前或后均关闭自动落单
            def fail_rc(_args):
                print("错误：[LOCK_STATE_UNKNOWN] 锁态未知", file=sys.stderr)
                return 2

            for argv in (
                ["--no-fault-log", "lock", "--ids", "1", "--execute"],
                ["lock", "--ids", "1", "--execute", "--no-fault-log"],
            ):
                buf = io.StringIO()
                with mock.patch.dict(
                    os.environ,
                    {ft.ENV_FAULT_DIR: td, e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: ""},
                    clear=False,
                ), mock.patch.object(e7_cli, "run_lock_cli", side_effect=fail_rc), redirect_stderr(buf):
                    rc = e7_cli.main(argv)
                self.assertEqual(rc, 2)
                self.assertIn("LOCK_STATE_UNKNOWN", buf.getvalue())
            self.assertEqual(self._list_faults(td), [])

    def test_fault_recorder_failure_never_masks_original_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = {
                ft.ENV_FAULT_DIR: td,
                e7_cli.ENV_DISABLE_AUTO_FAULT_LOG: "",
            }

            def boom(_args):
                raise RuntimeError("RAW_DEVICE_CRASH")

            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(e7_cli, "run_craft_cli", side_effect=boom), \
                 mock.patch.object(e7_cli, "record_fault", side_effect=OSError("disk full")), \
                 redirect_stderr(buf):
                rc = e7_cli.main(["craft", "--execute"])

            self.assertEqual(rc, 2)
            self.assertIn("RAW_DEVICE_CRASH", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
