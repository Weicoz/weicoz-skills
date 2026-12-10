#!/usr/bin/env python3
"""《第七史诗》可选本地多模态异常诊断适配器离线单元测试（零外部网络/零真机/零硬编码路径）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from typing import Any
from unittest import mock

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import local_ai_diag as laid  # noqa: E402


def _write_dummy_png(path: str) -> str:
    # 最小合法 PNG 头占位字节（仅用于本地文件存在性与 base64 编码离线单测）
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    return path


class _MockLocalAIHandler(BaseHTTPRequestHandler):
    mode: str = "ok"
    request_log: list[dict[str, Any]] = []

    def log_message(self, fmt: str, *args: Any) -> None:
        _ = (fmt, args)

    def _send(self, code: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        body = json.loads(raw)
        _MockLocalAIHandler.request_log.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization", ""),
                "keys": sorted(body.keys()),
            }
        )
        if _MockLocalAIHandler.mode == "503":
            self._send(503, {"detail": "host_memory_guard: swap high"})
            return

        if self.path == "/v1/omniparser":
            self._send(
                200,
                {
                    "count": 2,
                    "elements": [
                        {"id": 1, "type": "button", "content": "点击重试", "center": [640, 460], "score": 0.96},
                        {"id": 2, "type": "text", "content": "维护通知", "center": [640, 220], "score": 0.88},
                    ],
                },
            )
            return

        if self.path == "/v1/vlm/locate":
            self._send(200, {"center": [642, 461], "box": [580, 440, 704, 482], "confidence": 0.91})
            return

        if self.path == "/v1/systemone":
            self._send(
                200,
                {
                    "routed_worker": "d3-mini",
                    "answers": {
                        "fault_category": {
                            "type": "choice",
                            "choice": "maintenance",
                            "confidence": 0.93,
                            "probabilities": {
                                "maintenance": 0.93,
                                "network_disconnect": 0.04,
                                "ui_drift": 0.01,
                                "popup_overlay": 0.01,
                                "script_bug": 0.01,
                            },
                        }
                    },
                },
            )
            return

        self._send(404, {"detail": "not found"})


class TestLocalAIDiag(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = HTTPServer(("127.0.0.1", 0), _MockLocalAIHandler)
        cls.port = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.shot_path = _write_dummy_png(os.path.join(self._tmp.name, "scene.png"))
        _MockLocalAIHandler.mode = "ok"
        _MockLocalAIHandler.request_log = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_disabled_by_default_zero_calls(self) -> None:
        called = {"subproc": 0, "http": 0}

        def _fail_sub(*_args: Any, **_kwargs: Any) -> Any:
            called["subproc"] += 1
            raise AssertionError("should not invoke subprocess when disabled")

        def _fail_http(*_args: Any, **_kwargs: Any) -> Any:
            called["http"] += 1
            raise AssertionError("should not invoke http when disabled")

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "error_code=UNKNOWN_SCREEN_TIMEOUT",
            enabled=False,
            subproc_run_fn=_fail_sub,
            http_call_fn=_fail_http,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["reason"], "disabled")
        self.assertFalse(res["called"])
        self.assertTrue(res["advisory_only"])
        self.assertEqual(called, {"subproc": 0, "http": 0})

    def test_missing_env_or_missing_screenshot_silently_skipped(self) -> None:
        res_env = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            env={},
            transport="http",
        )
        self.assertEqual(res_env["status"], "skipped")
        self.assertEqual(res_env["reason"], "env_not_configured")
        self.assertFalse(res_env["called"])

        res_bad_url = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            env={"LOCAL_AI_SUITE_URL": "file:///etc/passwd"},
            transport="http",
        )
        self.assertEqual(res_bad_url["status"], "skipped")
        self.assertEqual(res_bad_url["reason"], "invalid_url")
        self.assertFalse(res_bad_url["called"])

        res_no_img = laid.diagnose_unknown_screen(
            os.path.join(self._tmp.name, "nonexistent.png"),
            "ctx",
            enabled=True,
            env={"LOCAL_AI_SUITE_URL": self.url},
            transport="http",
        )
        self.assertEqual(res_no_img["status"], "skipped")
        self.assertEqual(res_no_img["reason"], "missing_screenshot")
        self.assertFalse(res_no_img["called"])

    def test_discover_local_ai_cli_supports_tiers_library_and_skills_dirs(self) -> None:
        fake_home = os.path.join(self._tmp.name, "fake_home")
        lib_script = os.path.join(
            fake_home, ".agents", "skill-tiers", "library", "weicoz-local-ai-suite", "scripts", "local_ai_suite.py"
        )
        skills_script = os.path.join(
            fake_home, ".agents", "skills", "weicoz-local-ai-suite", "scripts", "local_ai_suite.py"
        )
        os.makedirs(os.path.dirname(skills_script), exist_ok=True)
        with open(skills_script, "w", encoding="utf-8") as fh:
            fh.write("# stub\n")

        with mock.patch("local_ai_diag.os.path.expanduser", return_value=fake_home):
            found_skills = laid.discover_local_ai_cli()
        self.assertEqual(found_skills, os.path.realpath(skills_script))

        os.makedirs(os.path.dirname(lib_script), exist_ok=True)
        with open(lib_script, "w", encoding="utf-8") as fh:
            fh.write("# stub lib\n")
        with mock.patch("local_ai_diag.os.path.expanduser", return_value=fake_home):
            found_lib = laid.discover_local_ai_cli()
        self.assertEqual(found_lib, os.path.realpath(lib_script))

    def test_cli_exit_code_3_memory_guard_degrades_gracefully_without_retry(self) -> None:
        calls: list[list[str]] = []

        def _mock_run(cmd: list[str], **_kwargs: Any) -> Any:
            calls.append(cmd)
            err_json = json.dumps(
                {"ok": False, "fallback": True, "status_code": 503, "reason": "host_memory_guard: swap high"},
                ensure_ascii=False,
            )
            return SimpleNamespace(returncode=3, stdout="", stderr=err_json)

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "UNKNOWN_SCREEN_TIMEOUT",
            enabled=True,
            timeout_s=8.0,
            locate_target="关闭按钮",
            transport="cli",
            cli_path="stub_local_ai_suite.py",
            subproc_run_fn=_mock_run,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "degraded")
        self.assertEqual(res["exit_code"], 3)
        self.assertEqual(res["status_code"], 503)
        self.assertTrue(res["fallback"])
        self.assertEqual(res["reason"], "host_memory_guard")
        # 严格只调用 1 次 parse，命中退出码 3 立即停手，绝不重试热循环或继续调 locate/decide
        self.assertEqual(len(calls), 1)
        self.assertIn("parse", calls[0])

    def test_cli_exit_code_2_config_error_skips_gracefully(self) -> None:
        calls: list[list[str]] = []

        def _mock_run(cmd: list[str], **_kwargs: Any) -> Any:
            calls.append(cmd)
            return SimpleNamespace(returncode=2, stdout="", stderr="错误：未检测到本地模型网关地址。")

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="cli",
            cli_path="stub_local_ai_suite.py",
            subproc_run_fn=_mock_run,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "skipped")
        self.assertEqual(res["exit_code"], 2)
        self.assertEqual(len(calls), 1)

    def test_cli_timeout_degrades_gracefully(self) -> None:
        calls: list[list[str]] = []

        def _mock_timeout(cmd: list[str], **_kwargs: Any) -> Any:
            calls.append(cmd)
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=2.0)

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            timeout_s=2.0,
            transport="cli",
            cli_path="stub_local_ai_suite.py",
            subproc_run_fn=_mock_timeout,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "degraded")
        self.assertEqual(res["reason"], "timeout")
        self.assertEqual(res["exit_code"], 3)
        self.assertTrue(res["fallback"])
        self.assertEqual(len(calls), 1)

    def test_cli_success_parse_locate_decide_sanitizes_and_never_puts_token_in_argv(self) -> None:
        priv_ip = ".".join(["192", "168", "99", "8"])
        fake_sk = "sk-" + "TestSecretValue12345678"
        fake_tok = "tok_super_secret_bearer_999"
        mac_path = "/" + "Users" + "/" + "devuser" + "/shots/err.png"
        seen_cmds: list[list[str]] = []
        seen_envs: list[dict[str, str]] = []

        def _mock_run(cmd: list[str], **kwargs: Any) -> Any:
            seen_cmds.append(list(cmd))
            seen_envs.append(dict(kwargs.get("env") or {}))
            if "parse" in cmd:
                payload = {
                    "count": 3,
                    "elements": [
                        {
                            "id": 10,
                            "type": "button",
                            "content": f"重试 Bearer {fake_tok}",
                            "center": [640, 455],
                            "box": [580, 430, 700, 480],
                            "score": 0.97,
                        },
                        {
                            "id": 11,
                            "type": "text",
                            "content": f"连接 {priv_ip} 失败 {mac_path}",
                            "center": [640, 300],
                            "score": 0.91,
                        },
                        {
                            "id": 12,
                            "type": "icon",
                            "content": f"key={fake_sk}",
                            "box": [10, 20, 50, 60],
                            "score": 0.72,
                        },
                    ],
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload, ensure_ascii=False), stderr="")
            if "locate" in cmd:
                payload = {"center": [640, 455], "box": [580, 430, 700, 480], "confidence": 0.94}
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            if "decide" in cmd:
                payload = {
                    "routed_worker": "d3-mini",
                    "answers": {
                        "fault_category": {
                            "type": "choice",
                            "choice": "network_disconnect",
                            "confidence": 0.95,
                            "probabilities": {"network_disconnect": 0.95, "popup_overlay": 0.05},
                        }
                    },
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
            raise AssertionError(f"unexpected cmd: {cmd}")

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            f"host={priv_ip} path={mac_path} api_key={fake_sk}",
            enabled=True,
            timeout_s=8.0,
            locate_target="重试按钮",
            transport="cli",
            cli_path="stub_local_ai_suite.py",
            subproc_run_fn=_mock_run,
            env={
                "LOCAL_AI_SUITE_URL": f"http://{priv_ip}:8100",
                "LOCAL_AI_SUITE_TOKEN": fake_tok,
                "LOCAL_AI_SUITE_TIMEOUT": "60",
            },
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "ok")
        self.assertTrue(res["advisory_only"])
        self.assertEqual(res["transport"], "cli")
        self.assertEqual(res["elements_total"], 3)
        self.assertEqual(len(res["elements"]), 3)
        self.assertEqual(res["elements"][2]["center"], [30, 40])
        self.assertEqual(res["locate"]["center"], [640, 455])
        self.assertEqual(res["attribution"]["category"], "network_disconnect")
        self.assertEqual(res["attribution"]["model"], "d3-mini")

        # 验证 token 仅经环境变量传递，绝不出现在 CLI 参数中
        self.assertEqual(len(seen_cmds), 3)
        for cmd in seen_cmds:
            self.assertNotIn("--token", cmd)
            self.assertNotIn(fake_tok, " ".join(cmd))
        self.assertEqual(seen_envs[0]["LOCAL_AI_SUITE_TOKEN"], fake_tok)

        # 验证全量输出严格脱敏（无私有 IP、无明文 Token、无 sk- 密钥、无宿主机用户名）
        serialized = json.dumps(res, ensure_ascii=False)
        self.assertNotIn(priv_ip, serialized)
        self.assertNotIn(fake_sk, serialized)
        self.assertNotIn(fake_tok, serialized)
        self.assertNotIn("devuser", serialized)
        self.assertIn("[REDACTED_IP]", serialized)
        self.assertIn("[REDACTED_USER]", serialized)

    def test_http_transport_success_and_503_memory_guard(self) -> None:
        fake_local_tok = "tok_" + "local_test"
        # 1) HTTP 全链路成功
        res_ok = laid.diagnose_unknown_screen(
            self.shot_path,
            "error_code=VERSION_SERVER_ERROR",
            enabled=True,
            timeout_s=8.0,
            locate_target="点击重试按钮",
            transport="http",
            env={"LOCAL_AI_SUITE_URL": self.url, "LOCAL_AI_SUITE_TOKEN": fake_local_tok},
        )
        self.assertTrue(res_ok["ok"])
        self.assertEqual(res_ok["status"], "ok")
        self.assertEqual(res_ok["transport"], "http")
        self.assertEqual(len(res_ok["elements"]), 2)
        self.assertEqual(res_ok["locate"]["center"], [642, 461])
        self.assertEqual(res_ok["attribution"]["category"], "maintenance")
        self.assertEqual([r["path"] for r in _MockLocalAIHandler.request_log], ["/v1/omniparser", "/v1/vlm/locate", "/v1/systemone"])
        self.assertEqual(_MockLocalAIHandler.request_log[0]["auth"], "Bearer " + fake_local_tok)
        self.assertNotIn(fake_local_tok, json.dumps(res_ok))

        # 2) HTTP 503 内存护栏优雅降级且不重试
        _MockLocalAIHandler.request_log = []
        _MockLocalAIHandler.mode = "503"
        res_503 = laid.diagnose_unknown_screen(
            self.shot_path,
            "error_code=UNKNOWN_SCREEN_TIMEOUT",
            enabled=True,
            timeout_s=8.0,
            locate_target="关闭",
            transport="http",
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res_503["ok"])
        self.assertEqual(res_503["status"], "degraded")
        self.assertEqual(res_503["status_code"], 503)
        self.assertEqual(res_503["exit_code"], 3)
        self.assertEqual(res_503["reason"], "host_memory_guard")
        self.assertEqual(len(_MockLocalAIHandler.request_log), 1)

    def test_http_timeout_and_size_truncation_cap(self) -> None:
        # 1) HTTP TimeoutError 优雅降级
        def _raise_timeout(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise TimeoutError("timed out")

        res_to = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            timeout_s=1.0,
            transport="http",
            http_call_fn=_raise_timeout,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res_to["ok"])
        self.assertEqual(res_to["status"], "degraded")
        self.assertEqual(res_to["reason"], "timeout")

        # 2) 超大控件表严格截断防故障单膨胀
        huge_elements = [
            {
                "id": i,
                "type": "button",
                "content": f"控件_{i}_" + ("测试文本" * 30),
                "center": [100 + i, 200 + i],
                "box": [80 + i, 180 + i, 120 + i, 220 + i],
                "score": 0.99 - i * 0.001,
            }
            for i in range(60)
        ]

        def _huge_http(_url: str, path: str, _payload: dict[str, Any], **_kw: Any) -> dict[str, Any]:
            if path == "/v1/omniparser":
                return {"count": 60, "elements": huge_elements}
            return {
                "routed_worker": "d3-mini",
                "answers": {"fault_category": {"choice": "ui_drift", "confidence": 0.85, "probabilities": {"ui_drift": 0.85}}},
            }

        res_big = laid.diagnose_unknown_screen(
            self.shot_path,
            "长上下文 " * 100,
            enabled=True,
            timeout_s=8.0,
            max_elements=50,
            transport="http",
            http_call_fn=_huge_http,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertTrue(res_big["ok"])
        self.assertLessEqual(len(res_big["elements"]), laid.MAX_ELEMENTS_HARD_CAP)
        encoded = json.dumps(res_big, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(encoded), laid.MAX_DIAG_JSON_BYTES)


if __name__ == "__main__":
    unittest.main()
