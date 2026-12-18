#!/usr/bin/env python3
"""weicoz-azur-promilia-homestead 薄转发桩离线单元测试（纯 Python 标准库）。"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

STUB_PATH = Path(__file__).resolve().with_name("homestead.py")


def _load_stub():
    spec = importlib.util.spec_from_file_location("homestead_stub_under_test", STUB_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


stub = _load_stub()


class TestHomesteadStub(unittest.TestCase):
    def test_priority_env_bin_over_path_and_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit = root / "custom-apctl"
            explicit.write_text("#!/bin/sh\n", encoding="utf-8")
            venv_bin = root / "engine" / ".venv" / "bin" / "apctl"
            venv_bin.parent.mkdir(parents=True)
            venv_bin.write_text("#!/bin/sh\n", encoding="utf-8")

            cmd = stub.resolve_apctl_command(
                env={
                    stub.ENV_ENGINE_BIN: str(explicit),
                    stub.ENV_ENGINE_DIR: str(root / "engine"),
                },
                which=lambda name: "/usr/local/bin/apctl" if name == "apctl" else None,
            )
            self.assertEqual(cmd, [str(explicit)])

    def test_env_bin_invalid_fails_closed(self) -> None:
        with self.assertRaises(stub.ApCtlNotFoundError):
            stub.resolve_apctl_command(
                env={stub.ENV_ENGINE_BIN: "/nonexistent/path/apctl"},
                which=lambda name: "/usr/local/bin/apctl" if name == "apctl" else None,
            )

    def test_env_bin_rejects_self_recursion(self) -> None:
        with self.assertRaises(stub.ApCtlNotFoundError):
            stub.resolve_apctl_command(
                env={stub.ENV_ENGINE_BIN: str(STUB_PATH)},
                which=lambda _name: None,
            )

    def test_priority_path_over_engine_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp)
            venv_exe = engine / ".venv" / "Scripts" / "apctl.exe"
            venv_exe.parent.mkdir(parents=True)
            venv_exe.write_bytes(b"")

            cmd = stub.resolve_apctl_command(
                env={stub.ENV_ENGINE_DIR: str(engine)},
                which=lambda name: "/opt/bin/apctl" if name == "apctl" else None,
            )
            self.assertEqual(cmd, ["/opt/bin/apctl"])

    def test_engine_dir_prefers_venv_windows_and_posix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            win_engine = Path(tmp) / "win"
            win_exe = win_engine / ".venv" / "Scripts" / "apctl.exe"
            win_exe.parent.mkdir(parents=True)
            win_exe.write_bytes(b"")
            self.assertEqual(
                stub.resolve_apctl_command(
                    env={stub.ENV_ENGINE_DIR: str(win_engine)},
                    which=lambda name: "/usr/bin/uv" if name == "uv" else None,
                ),
                [str(win_exe)],
            )

            posix_engine = Path(tmp) / "posix"
            posix_bin = posix_engine / ".venv" / "bin" / "apctl"
            posix_bin.parent.mkdir(parents=True)
            posix_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertEqual(
                stub.resolve_apctl_command(
                    env={stub.ENV_ENGINE_DIR: str(posix_engine)},
                    which=lambda name: "/usr/bin/uv" if name == "uv" else None,
                ),
                [str(posix_bin)],
            )

    def test_engine_dir_falls_back_to_uv_run_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp)
            cmd = stub.resolve_apctl_command(
                env={stub.ENV_ENGINE_DIR: str(engine)},
                which=lambda name: "/usr/bin/uv" if name == "uv" else None,
            )
            self.assertEqual(cmd, ["/usr/bin/uv", "run", "--directory", str(engine), "apctl"])

    def test_forward_args_and_exit_codes(self) -> None:
        sample_args = ["plan", "--roster", "roster.json", "--out", "plan.json", "--live-ranch-count", "18"]
        for expected_rc in (0, 1, 2, 3):
            with self.subTest(returncode=expected_rc):
                with (
                    mock.patch.object(stub, "resolve_apctl_command", return_value=["/mock/apctl"]),
                    mock.patch.object(
                        stub.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess(args=[], returncode=expected_rc),
                    ) as mock_run,
                ):
                    rc = stub.main(sample_args)
                    self.assertEqual(rc, expected_rc)
                    mock_run.assert_called_once_with(["/mock/apctl", "homestead", *sample_args], check=False)

    def test_missing_engine_prints_clear_guide_and_nonzero_exit(self) -> None:
        stderr_buf = io.StringIO()
        with (
            mock.patch.dict(stub.os.environ, {}, clear=True),
            mock.patch.object(stub.shutil, "which", return_value=None),
            contextlib.redirect_stderr(stderr_buf),
        ):
            rc = stub.main(["--help"])
        output = stderr_buf.getvalue()
        self.assertEqual(rc, 127)
        self.assertIn("AP_OPS_ENGINE_BIN", output)
        self.assertIn("AP_OPS_ENGINE_DIR", output)
        self.assertIn("ap-ops-engine", output)
        self.assertIn("uv run --directory", output)

    def test_permission_and_os_error_exit_codes(self) -> None:
        for exc, expected_rc in ((PermissionError("denied"), 126), (OSError("broken"), 127)):
            stderr_buf = io.StringIO()
            with (
                mock.patch.object(stub, "resolve_apctl_command", return_value=["/mock/apctl"]),
                mock.patch.object(stub.subprocess, "run", side_effect=exc),
                contextlib.redirect_stderr(stderr_buf),
            ):
                rc = stub.main(["preflight"])
            self.assertEqual(rc, expected_rc)
            self.assertIn("[homestead]", stderr_buf.getvalue())

    def test_stdlib_only_and_no_hardcoded_private_paths(self) -> None:
        source = STUB_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        stdlib = sys.stdlib_module_names
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertIn(alias.name.split(".")[0], stdlib)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertIn(node.module.split(".")[0], stdlib)

        forbidden_patterns = (
            r"[A-Za-z]:\\Users\\",
            r"[A-Za-z]:/Users/",
            r"/Users/[A-Za-z0-9._-]+/",
            r"\b(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b",
        )
        for pat in forbidden_patterns:
            self.assertIsNone(re.search(pat, source), f"命中禁止硬编码模式：{pat}")


if __name__ == "__main__":
    unittest.main()
