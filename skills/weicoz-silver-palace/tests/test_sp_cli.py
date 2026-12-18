#!/usr/bin/env python3
"""weicoz-silver-palace 薄转发桩离线单元测试（纯 Python 标准库，兼容 pytest 与 unittest）。"""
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

SKILL_DIR = Path(__file__).resolve().parent.parent
STUB_PATH = SKILL_DIR / "scripts" / "sp_cli.py"


def _load_stub():
    spec = importlib.util.spec_from_file_location("sp_cli_stub_under_test", STUB_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


stub = _load_stub()


class TestSpCli(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp_dir.name)

    def tearDown(self) -> None:
        self._tmp_dir.cleanup()

    def test_priority_sp_ctl_bin_file_over_path_and_engine_dir(self) -> None:
        explicit = self.tmp_path / "custom-spctl"
        explicit.write_text("#!/bin/sh\n", encoding="utf-8")

        engine = self.tmp_path / "engine"
        venv_bin = engine / ".venv" / "bin" / "spctl"
        venv_bin.parent.mkdir(parents=True)
        venv_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        cmd = stub.resolve_spctl_command(
            env={
                stub.ENV_CTL_BIN: str(explicit),
                stub.ENV_ENGINE_DIR: str(engine),
            },
            which=lambda name: "/virtual/bin/spctl" if name == "spctl" else "/virtual/bin/uv",
        )
        self.assertEqual(cmd, [str(explicit)])

    def test_sp_ctl_bin_resolves_via_which_command_name(self) -> None:
        cmd = stub.resolve_spctl_command(
            env={stub.ENV_CTL_BIN: "spctl-custom"},
            which=lambda name: "/virtual/bin/spctl-custom" if name == "spctl-custom" else None,
        )
        self.assertEqual(cmd, ["/virtual/bin/spctl-custom"])

    def test_sp_ctl_bin_missing_fails_closed_with_127(self) -> None:
        missing_path = str(self.tmp_path / "does-not-exist" / "spctl")
        with self.assertRaises(stub.SpCtlNotFoundError):
            stub.resolve_spctl_command(
                env={stub.ENV_CTL_BIN: missing_path},
                which=lambda name: "/virtual/bin/spctl" if name == "spctl" else None,
            )

        stderr_buf = io.StringIO()
        with (
            mock.patch.dict(stub.os.environ, {stub.ENV_CTL_BIN: missing_path}, clear=True),
            mock.patch.object(stub.shutil, "which", return_value="/virtual/bin/spctl"),
            contextlib.redirect_stderr(stderr_buf),
        ):
            rc = stub.main(["doctor"])
        output = stderr_buf.getvalue()
        self.assertEqual(rc, 127)
        self.assertIn("[sp_cli]", output)
        self.assertIn("SP_CTL_BIN", output)
        self.assertIn("sp-ops-engine", output)

    def test_prevents_self_recursion_via_env_and_path(self) -> None:
        with self.assertRaises(stub.SpCtlNotFoundError):
            stub.resolve_spctl_command(
                env={stub.ENV_CTL_BIN: str(STUB_PATH)},
                which=lambda _name: None,
            )

        engine = self.tmp_path / "engine"
        venv_exe = engine / ".venv" / "Scripts" / "spctl.exe"
        venv_exe.parent.mkdir(parents=True)
        venv_exe.write_bytes(b"")

        # PATH 命中自身时必须跳过，继续回退到 SP_OPS_ENGINE_DIR/.venv
        cmd = stub.resolve_spctl_command(
            env={stub.ENV_ENGINE_DIR: str(engine)},
            which=lambda name: str(STUB_PATH) if name == "spctl" else None,
        )
        self.assertEqual(cmd, [str(venv_exe)])

        # 若无其他回退则抛出 SpCtlNotFoundError
        with self.assertRaises(stub.SpCtlNotFoundError):
            stub.resolve_spctl_command(
                env={},
                which=lambda name: str(STUB_PATH) if name == "spctl" else None,
            )

    def test_priority_path_over_engine_dir(self) -> None:
        engine = self.tmp_path / "engine"
        venv_exe = engine / ".venv" / "Scripts" / "spctl.exe"
        venv_exe.parent.mkdir(parents=True)
        venv_exe.write_bytes(b"")

        cmd = stub.resolve_spctl_command(
            env={stub.ENV_ENGINE_DIR: str(engine)},
            which=lambda name: "/virtual/bin/spctl" if name == "spctl" else "/virtual/bin/uv",
        )
        self.assertEqual(cmd, ["/virtual/bin/spctl"])

    def test_engine_dir_prefers_venv_windows_and_posix(self) -> None:
        win_engine = self.tmp_path / "win_engine"
        win_exe = win_engine / ".venv" / "Scripts" / "spctl.exe"
        win_exe.parent.mkdir(parents=True)
        win_exe.write_bytes(b"")

        self.assertEqual(
            stub.resolve_spctl_command(
                env={stub.ENV_ENGINE_DIR: str(win_engine)},
                which=lambda name: "/virtual/bin/uv" if name == "uv" else None,
            ),
            [str(win_exe)],
        )

        posix_engine = self.tmp_path / "posix_engine"
        posix_bin = posix_engine / ".venv" / "bin" / "spctl"
        posix_bin.parent.mkdir(parents=True)
        posix_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        self.assertEqual(
            stub.resolve_spctl_command(
                env={stub.ENV_ENGINE_DIR: str(posix_engine)},
                which=lambda name: "/virtual/bin/uv" if name == "uv" else None,
            ),
            [str(posix_bin)],
        )

    def test_engine_dir_falls_back_to_uv_run_project(self) -> None:
        engine = self.tmp_path / "uv_engine"
        engine.mkdir()

        cmd = stub.resolve_spctl_command(
            env={stub.ENV_ENGINE_DIR: str(engine)},
            which=lambda name: "/virtual/bin/uv" if name == "uv" else None,
        )
        self.assertEqual(cmd, ["/virtual/bin/uv", "run", "--project", str(engine), "spctl"])

    def test_missing_all_candidates_prints_guide_and_returns_127(self) -> None:
        stderr_buf = io.StringIO()
        with (
            mock.patch.dict(stub.os.environ, {}, clear=True),
            mock.patch.object(stub.shutil, "which", return_value=None),
            contextlib.redirect_stderr(stderr_buf),
        ):
            rc = stub.main(["paths", "--json"])
        output = stderr_buf.getvalue()
        self.assertEqual(rc, 127)
        self.assertIn("SP_CTL_BIN", output)
        self.assertIn("SP_OPS_ENGINE_DIR", output)
        self.assertIn("uv run --project", output)
        self.assertIn("spctl paths --json", output)
        self.assertIn("spctl doctor", output)

    def test_forwards_args_and_subprocess_exit_codes(self) -> None:
        sample_args = ["inspect", "--live", "--confirm-readonly-nav", "--live-scope", "summary"]
        for expected_rc in (0, 1, 2, 42):
            with self.subTest(returncode=expected_rc):
                with (
                    mock.patch.object(stub, "resolve_spctl_command", return_value=["/virtual/spctl"]),
                    mock.patch.object(
                        stub.subprocess,
                        "run",
                        return_value=subprocess.CompletedProcess(args=[], returncode=expected_rc),
                    ) as mock_run,
                ):
                    rc = stub.main(sample_args)
                    self.assertEqual(rc, expected_rc)
                    mock_run.assert_called_once_with(["/virtual/spctl", *sample_args], check=False)

    def test_real_subprocess_exit_code_passthrough(self) -> None:
        helper = self.tmp_path / "fake_spctl.py"
        helper.write_text(
            "import sys\n"
            "assert sys.argv[1:] == ['inspect', '--from-shots', 'demo']\n"
            "raise SystemExit(7)\n",
            encoding="utf-8",
        )
        with mock.patch.object(
            stub,
            "resolve_spctl_command",
            return_value=[sys.executable, str(helper)],
        ):
            rc = stub.main(["inspect", "--from-shots", "demo"])
        self.assertEqual(rc, 7)

    def test_keyboard_interrupt_permission_and_os_error_exit_codes(self) -> None:
        cases = (
            (KeyboardInterrupt(), 130, False),
            (PermissionError("denied"), 126, True),
            (OSError("exec failed"), 127, True),
        )
        for exc, expected_rc, expect_stderr in cases:
            with self.subTest(exc=type(exc).__name__):
                stderr_buf = io.StringIO()
                with (
                    mock.patch.object(stub, "resolve_spctl_command", return_value=["/virtual/spctl"]),
                    mock.patch.object(stub.subprocess, "run", side_effect=exc),
                    contextlib.redirect_stderr(stderr_buf),
                ):
                    rc = stub.main(["doctor"])
                self.assertEqual(rc, expected_rc)
                if expect_stderr:
                    self.assertIn("[sp_cli]", stderr_buf.getvalue())

    def test_stdlib_only_and_open_source_hygiene(self) -> None:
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
            r"-----BEGIN .*PRI" + r"VATE KEY-----",
        )
        for doc_path in (STUB_PATH, SKILL_DIR / "SKILL.md", SKILL_DIR / "README.md"):
            content = doc_path.read_text(encoding="utf-8")
            for pat in forbidden_patterns:
                self.assertIsNone(re.search(pat, content), f"{doc_path.name} 命中禁止模式：{pat}")


if __name__ == "__main__":
    unittest.main()
