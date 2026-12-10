#!/usr/bin/env python3
"""《第七史诗》可选本地多模态异常诊断适配器离线单元测试（零外部网络/零真机/零硬编码路径）。"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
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
        if _MockLocalAIHandler.mode == "empty_200":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if _MockLocalAIHandler.mode == "list_json":
            raw_list = b'["x"]'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw_list)))
            self.end_headers()
            self.wfile.write(raw_list)
            return
        if _MockLocalAIHandler.mode == "null_json":
            raw_null = b"null"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw_null)))
            self.end_headers()
            self.wfile.write(raw_null)
            return
        if _MockLocalAIHandler.mode == "str_json":
            raw_str = b'"oops"'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw_str)))
            self.end_headers()
            self.wfile.write(raw_str)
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

    # =========================================================================
    # 红队审查 4 P1 + 4 P2 回归单测
    # =========================================================================

    def test_redteam_p1_1_scrubs_private_domain_ipv6_port_and_bare_token_on_error_paths(self) -> None:
        """P1-1 回归：私有域名(*.ts.net/*.local/*.lan)、端口、IPv6 与无前缀裸 Token 在所有错误路径均彻底擦除。"""
        bare_tok = "opaqueBareSecretValue987654"
        cases = [
            ("http://gpu-box.tailnet99.ts.net:8100", "gpu-box.tailnet99.ts.net", "8100"),
            ("http://home-nas.local:9443", "home-nas.local", "9443"),
            ("http://edge-node.lan:7788", "edge-node.lan", "7788"),
            ("http://[fd7a:115c:a1e0::1]:8100", "fd7a:115c:a1e0::1", "8100"),
            ("http://internal-gw-host:8200", "internal-gw-host", "8200"),
        ]
        for url, host, port in cases:
            with self.subTest(url=url):
                def _fail_urlerror(*_a: Any, u: str = url, h: str = host, p: str = port, **_kw: Any) -> Any:
                    raise urllib.error.URLError(f"dial {u}/v1/omniparser ({h}:{p}) auth={bare_tok} bare {bare_tok}")

                res = laid.diagnose_unknown_screen(
                    self.shot_path,
                    f"ctx {url} {bare_tok}",
                    enabled=True,
                    transport="http",
                    http_call_fn=_fail_urlerror,
                    env={"LOCAL_AI_SUITE_URL": url, "LOCAL_AI_SUITE_TOKEN": bare_tok},
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "degraded")
                dumped = json.dumps(res, ensure_ascii=False)
                self.assertNotIn(url, dumped)
                self.assertNotIn(host, dumped)
                self.assertNotIn(f":{port}", dumped)
                self.assertNotIn(bare_tok, dumped)
                self.assertIn("[REDACTED_TOKEN]", dumped)

    def test_redteam_p1_2_non_dict_json_and_empty_responses_degrade_not_ok(self) -> None:
        """P1-2 回归：HTTP 非 dict JSON（['x']/null/'oops'）、空 HTTP 响应与空 CLI stdout 均须降级为 degraded。"""
        for mode, expected_reason in (
            ("empty_200", "empty_response"),
            ("list_json", "invalid_json_type"),
            ("null_json", "invalid_json_type"),
            ("str_json", "invalid_json_type"),
        ):
            with self.subTest(http_mode=mode):
                _MockLocalAIHandler.mode = mode
                res = laid.diagnose_unknown_screen(
                    self.shot_path,
                    "ctx",
                    enabled=True,
                    transport="http",
                    env={"LOCAL_AI_SUITE_URL": self.url},
                )
                self.assertFalse(res["ok"])
                self.assertEqual(res["status"], "degraded")
                self.assertEqual(res["reason"], expected_reason)

        # CLI exit 0 但 stdout 为空 -> degraded (empty_response)
        res_cli_empty = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="cli",
            cli_path="stub_local_ai_suite.py",
            subproc_run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout="   \n", stderr=""),
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res_cli_empty["ok"])
        self.assertEqual(res_cli_empty["status"], "degraded")
        self.assertEqual(res_cli_empty["reason"], "empty_response")

    def test_redteam_p1_3_cli_forces_utf8_flag_and_env_survives_windows_gbk_subprocess(self) -> None:
        """P1-3 回归：CLI 子进程强制 -X utf8 与 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8，真实子进程输出非 GBK 字符零乱码。"""
        seen_cmd: list[str] = []
        seen_env: dict[str, str] = {}

        def _capture_run(cmd: list[str], **kwargs: Any) -> Any:
            seen_cmd.extend(cmd)
            seen_env.update(kwargs.get("env") or {})
            return SimpleNamespace(returncode=0, stdout='{"count":0,"elements":[]}', stderr="")

        laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            enable_decide=False,
            transport="cli",
            cli_path="stub_cli.py",
            subproc_run_fn=_capture_run,
            env={"LOCAL_AI_SUITE_URL": self.url, "PYTHONUTF8": "0", "PYTHONIOENCODING": "gbk"},
        )
        self.assertEqual(seen_cmd[:3], [sys.executable, "-X", "utf8"])
        self.assertEqual(seen_env.get("PYTHONIOENCODING"), "utf-8")
        self.assertEqual(seen_env.get("PYTHONUTF8"), "1")

        # 真实子进程冒烟：在父环境强设 gbk/PYTHONUTF8=0 下输出中文与非 GBK 符号（★ ⚠️ \u2027）
        stub_script = os.path.join(self._tmp.name, "utf8_cli_stub.py")
        with open(stub_script, "w", encoding="utf-8") as fh:
            fh.write(
                "import json, sys\n"
                "print(json.dumps({'count': 1, 'elements': ["
                "{'id': 0, 'type': 'button', 'content': '★ ⚠️ 秘密\\u2027狡免窟 关闭', 'center': [640, 360]}"
                "]}, ensure_ascii=False))\n"
            )
        real_env = dict(os.environ)
        real_env["LOCAL_AI_SUITE_URL"] = self.url
        real_env["PYTHONUTF8"] = "0"
        real_env["PYTHONIOENCODING"] = "gbk"
        res_real = laid.diagnose_unknown_screen(
            self.shot_path,
            "gbk subprocess test",
            enabled=True,
            enable_decide=False,
            transport="cli",
            cli_path=stub_script,
            env=real_env,
        )
        self.assertTrue(res_real["ok"])
        self.assertEqual(res_real["elements"][0]["content"], "★ ⚠️ 秘密\u2027狡免窟 关闭")

    def test_redteam_p2_1_http_exception_caught_and_preserves_step1_elements(self) -> None:
        """P2-1 回归：Step 2/3 抛 http.client.HTTPException 时归类 degraded，不丢弃 Step 1 已解析控件。"""
        def _flaky_http(_url: str, path: str, _payload: dict[str, Any], **_kw: Any) -> dict[str, Any]:
            if path == "/v1/omniparser":
                return {"count": 1, "elements": [{"id": 0, "type": "button", "content": "确认", "center": [640, 480]}]}
            raise http.client.RemoteDisconnected("Remote end closed connection without response")

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            locate_target="确认按钮",
            transport="http",
            http_call_fn=_flaky_http,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["elements"]), 1)
        self.assertEqual(res["elements"][0]["content"], "确认")
        self.assertEqual(res["degraded_steps"][0]["step"], "locate")
        self.assertEqual(res["degraded_steps"][0]["reason"], "http_protocol_error")

    def test_redteam_p2_2_utf8_byte_hard_cap_and_file_response_limits(self) -> None:
        """P2-2 回归：任意 max_bytes（如 512）含多字节中文必收敛 <= cap；大图与超大响应被安全拦截。"""
        heavy = {
            "schema_version": "1.0.0",
            "ok": True,
            "status": "ok",
            "advisory_only": False,
            "context_hint": "超长中文上下文诊断信息" * 60,
            "reason": "超长中文降级原因说明" * 60,
            "detail": "超长中文详情" * 60,
            "elements": [{"id": i, "type": "button", "content": "中文按钮" * 15, "center": [100, 200]} for i in range(15)],
        }
        trimmed = laid.truncate_diag_payload(heavy, max_bytes=512)
        self.assertTrue(trimmed["advisory_only"])
        self.assertTrue(trimmed["truncated"])
        raw_bytes = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(raw_bytes), 512)

        # 大图文件硬上限拦截（0 网络/0 CLI 调用）
        with mock.patch("local_ai_diag.os.path.getsize", return_value=laid.MAX_IMAGE_FILE_BYTES + 1):
            res_big_img = laid.diagnose_unknown_screen(
                self.shot_path,
                "ctx",
                enabled=True,
                transport="http",
                http_call_fn=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should not call http")),
                env={"LOCAL_AI_SUITE_URL": self.url},
            )
        self.assertFalse(res_big_img["ok"])
        self.assertEqual(res_big_img["status"], "degraded")
        self.assertEqual(res_big_img["reason"], "image_too_large")
        self.assertFalse(res_big_img["called"])

        # 超大 HTTP 响应拦截
        res_big_resp = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="http",
            http_call_fn=lambda *_a, **_kw: (_ for _ in ()).throw(laid._ResponseTooLargeError("too large")),
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertFalse(res_big_resp["ok"])
        self.assertEqual(res_big_resp["status"], "degraded")
        self.assertEqual(res_big_resp["reason"], "response_too_large")

    def test_redteam_p2_3_malformed_ipv6_url_and_leading_dash_locate_target(self) -> None:
        """P2-3 回归：畸形 IPv6 URL 返回 invalid_url 不崩；前导 - 的 locate_target 用 --target=... 传递防误解析。"""
        for bad_ipv6 in ("http://[::1", "http://[invalid::ipv6", "http://[::1]extra:8100"):
            with self.subTest(bad_ipv6=bad_ipv6):
                cfg = laid.resolve_local_ai_config(env={"LOCAL_AI_SUITE_URL": bad_ipv6})
                self.assertFalse(cfg["configured"])
                self.assertEqual(cfg["reason"], "invalid_url")

        seen_cmds: list[list[str]] = []

        def _mock_run(cmd: list[str], **_kw: Any) -> Any:
            seen_cmds.append(list(cmd))
            if "parse" in cmd:
                return SimpleNamespace(returncode=0, stdout='{"count":0,"elements":[]}', stderr="")
            if "locate" in cmd:
                return SimpleNamespace(returncode=0, stdout='{"center":[100,200]}', stderr="")
            return SimpleNamespace(returncode=0, stdout='{"routed_worker":"d3-mini","answers":{"fault_category":{"choice":"ui_drift"}}}', stderr="")

        res = laid.diagnose_unknown_screen(
            self.shot_path,
            "-leading-dash-context",
            enabled=True,
            locate_target="-v --help 关闭按钮",
            transport="cli",
            cli_path="stub_cli.py",
            subproc_run_fn=_mock_run,
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertTrue(res["ok"])
        locate_cmd = [c for c in seen_cmds if "locate" in c][0]
        self.assertIn("--target=-v --help 关闭按钮", locate_cmd)
        decide_cmd = [c for c in seen_cmds if "decide" in c][0]
        self.assertTrue(any(arg.startswith("--state=") for arg in decide_cmd))

    def test_redteam_r2_p1_1_short_hostnames_preserve_schema_keys_and_enums(self) -> None:
        """第 2 轮红队 NEW P1-1 回归：http://ok:8100 / http://ai:8100 / http://box:8100 不得篡改 ok/box/status/maintenance。"""
        for short_url, short_host in (
            ("http://ok:8100", "ok"),
            ("http://ai:8100", "ai"),
            ("http://box:8100", "box"),
        ):
            with self.subTest(short_url=short_url):
                def _ok_http(_url: str, path: str, _payload: dict[str, Any], **_kw: Any) -> dict[str, Any]:
                    if path == "/v1/omniparser":
                        return {
                            "count": 1,
                            "elements": [
                                {
                                    "id": 0,
                                    "type": "button",
                                    "content": f"maintenance dial {short_url}/v1 ({short_host}:8100)",
                                    "center": [640, 480],
                                    "box": [600, 460, 680, 500],
                                    "score": 0.95,
                                }
                            ],
                        }
                    if path == "/v1/vlm/locate":
                        return {"center": [640, 480], "box": [600, 460, 680, 500], "confidence": 0.9}
                    return {
                        "routed_worker": "d3-mini",
                        "answers": {
                            "fault_category": {
                                "choice": "maintenance",
                                "confidence": 0.94,
                                "probabilities": {"maintenance": 0.94, "ui_drift": 0.06},
                            }
                        },
                    }

                res = laid.diagnose_unknown_screen(
                    self.shot_path,
                    f"maintenance check via {short_url} host={short_host}",
                    enabled=True,
                    locate_target="关闭按钮",
                    transport="http",
                    http_call_fn=_ok_http,
                    env={"LOCAL_AI_SUITE_URL": short_url},
                )
                self.assertIn("ok", res)
                self.assertTrue(res["ok"])
                self.assertEqual(res["status"], "ok")
                self.assertIn("box", res["elements"][0])
                self.assertEqual(res["elements"][0]["box"], [600, 460, 680, 500])
                self.assertIn("box", res["locate"])
                self.assertEqual(res["attribution"]["category"], "maintenance")
                self.assertIn("maintenance", res["attribution"]["probabilities"])
                self.assertIn("maintenance", res["elements"][0]["content"])
                dumped = json.dumps(res, ensure_ascii=False)
                self.assertNotIn(short_url, dumped)
                self.assertNotIn(f"{short_host}:8100", dumped)
                self.assertNotIn(f"host={short_host}", dumped)
                self.assertIn("[REDACTED_URL]", dumped)

    def test_redteam_r2_p2_1_straddling_240_char_boundary_token_and_url_zero_prefix_leak(self) -> None:
        """第 2 轮红队 NEW P2-1 回归：横跨第 240 字符边界的 Token/URL 在 CLI stderr 与 HTTPError 路径均零前缀泄露。"""
        import io

        boundary_tok = "BoundarySecretPrefix9876543210TailXYZ"
        boundary_url = "http://straddle-node.tail99.ts.net:8100"
        pad_stderr = "E" * 225
        # 1) CLI stderr JSON 路径（token 起始位置 225，横跨 240 截断边界；先脱敏再截断，绝无前缀泄露）
        stderr_json = json.dumps(
            {
                "ok": False,
                "fallback": True,
                "status_code": 503,
                "reason": f"{pad_stderr}{boundary_tok} {boundary_url}",
            },
            ensure_ascii=False,
        )
        res_cli_json = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="cli",
            cli_path="stub_cli.py",
            subproc_run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=3, stdout="", stderr=stderr_json),
            env={"LOCAL_AI_SUITE_URL": boundary_url, "LOCAL_AI_SUITE_TOKEN": boundary_tok},
        )
        self.assertEqual(res_cli_json["status"], "degraded")
        dumped_cli_json = json.dumps(res_cli_json, ensure_ascii=False)
        self.assertNotIn("Boundary", dumped_cli_json)
        self.assertNotIn("straddle-node", dumped_cli_json)
        self.assertIn("[REDACTED_TO", dumped_cli_json)

        # 2) CLI 纯文本 stderr 路径（URL 横跨 240 边界）
        stderr_plain = ("X" * 228) + boundary_url + " " + boundary_tok
        res_cli_plain = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="cli",
            cli_path="stub_cli.py",
            subproc_run_fn=lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout="", stderr=stderr_plain),
            env={"LOCAL_AI_SUITE_URL": boundary_url, "LOCAL_AI_SUITE_TOKEN": boundary_tok},
        )
        dumped_cli_plain = json.dumps(res_cli_plain, ensure_ascii=False)
        self.assertNotIn("straddle", dumped_cli_plain)
        self.assertNotIn("Boundary", dumped_cli_plain)
        self.assertIn("[REDACTED", dumped_cli_plain)

        # 3) HTTP HTTPError 响应体路径（Token 横跨 240 边界，位于 4096B 读入范围内）
        body_bytes = (("H" * 220) + boundary_tok + " " + boundary_url).encode("utf-8")

        def _raise_http_err(base_url: str, path: str, *_a: Any, **_kw: Any) -> Any:
            raise urllib.error.HTTPError(
                f"{base_url}{path}",
                503,
                "Service Unavailable",
                {},
                io.BytesIO(body_bytes),
            )

        res_http = laid.diagnose_unknown_screen(
            self.shot_path,
            "ctx",
            enabled=True,
            transport="http",
            http_call_fn=_raise_http_err,
            env={"LOCAL_AI_SUITE_URL": boundary_url, "LOCAL_AI_SUITE_TOKEN": boundary_tok},
        )
        self.assertEqual(res_http["status"], "degraded")
        self.assertEqual(res_http["status_code"], 503)
        dumped_http = json.dumps(res_http, ensure_ascii=False)
        self.assertNotIn("Boundary", dumped_http)
        self.assertNotIn("straddle", dumped_http)
        self.assertIn("[REDACT", dumped_http)


if __name__ == "__main__":
    unittest.main()
