#!/usr/bin/env python3
"""Offline unit & mock-HTTP tests for weicoz-local-ai-suite."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import local_ai_suite as mod


class _MockGatewayHandler(BaseHTTPRequestHandler):
    mode = "ok"
    last_path = ""
    last_body: dict = {}

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: dict):
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        _MockGatewayHandler.last_path = self.path
        if self.path == "/health":
            if _MockGatewayHandler.mode == "guard_reject":
                return self._send(
                    200,
                    {
                        "status": "ok",
                        "default_decision_model": "d3-mini",
                        "mem_guard": {"pool_ok": False, "solo_ok": False},
                    },
                )
            return self._send(
                200,
                {
                    "status": "ok",
                    "version": "2.1.1-memguard",
                    "default_decision_model": "d3-mini",
                    "mem_guard": {"pool_ok": True, "solo_ok": True},
                },
            )
        self._send(404, {"detail": "not found"})

    def do_POST(self):
        _MockGatewayHandler.last_path = self.path
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        body = json.loads(raw)
        _MockGatewayHandler.last_body = body

        if _MockGatewayHandler.mode == "503":
            return self._send(503, {"detail": "host_memory_guard: swap high"})

        if self.path == "/v1/ocr":
            return self._send(200, {"model": "rapidocr", "items": [{"text": "金额 100.00", "score": 0.99}]})
        if self.path == "/v1/systemone":
            state = str(body.get("state", ""))
            if "包含目标任务详情" in state:
                probs = {"high": 0.92, "medium": 0.06, "low": 0.02}
                choice = "high"
            else:
                probs = {"high": 0.05, "medium": 0.15, "low": 0.80}
                choice = "low"
            qname = next(iter((body.get("questions") or {"decision": {}}).keys()))
            return self._send(
                200,
                {
                    "routed_worker": body.get("model", "d3-mini"),
                    "answers": {qname: {"type": "choice", "choice": choice, "probabilities": probs, "confidence": 0.95}},
                },
            )
        self._send(404, {"detail": "not found"})


class LocalAISuiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _MockGatewayHandler)
        cls.port = cls.srv.server_address[1]
        cls.url = f"http://127.0.0.1:{cls.port}"
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        _MockGatewayHandler.mode = "ok"

    def _run(self, argv: list[str], env: dict[str, str] | None = None, stdin_text: str = ""):
        out, err = io.StringIO(), io.StringIO()
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("LOCAL_AI_SUITE_")}
        if env:
            clean_env.update(env)
        with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch("sys.stdin", io.StringIO(stdin_text)):
            with redirect_stdout(out), redirect_stderr(err):
                code = mod.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_missing_env_returns_exit_2(self):
        code, _, err = self._run(["health"])
        self.assertEqual(code, mod.EXIT_CONFIG_OR_USAGE)
        self.assertIn("LOCAL_AI_SUITE_URL", err)

    def test_health_ok(self):
        code, out, _ = self._run(["health"], env={"LOCAL_AI_SUITE_URL": self.url})
        self.assertEqual(code, mod.EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["default_decision_model"], "d3-mini")
        self.assertIsInstance(data.get("client_elapsed_ms"), (int, float))
        self.assertGreaterEqual(data["client_elapsed_ms"], 0.0)

    def test_503_triggers_graceful_fallback_exit_3(self):
        _MockGatewayHandler.mode = "503"
        code, _, err = self._run(
            ["decide", "--state", "hello", "--choice", "a=yes", "--choice", "b=no"],
            env={"LOCAL_AI_SUITE_URL": self.url},
        )
        self.assertEqual(code, mod.EXIT_FALLBACK)
        self.assertIn('"fallback": true', err)

    def test_unreachable_triggers_fallback_exit_3(self):
        code, _, err = self._run(["--timeout", "0.5", "health"], env={"LOCAL_AI_SUITE_URL": "http://127.0.0.1:1"})
        self.assertEqual(code, mod.EXIT_FALLBACK)
        self.assertIn('"fallback": true', err)

    def test_rerank_recall_sorts_by_relevance(self):
        sample = [
            {"id": "low1", "title": "闲聊记录", "summary": "无关内容", "lastTime": 200},
            {"id": "hit1", "title": "飞书收款目标任务", "summary": "包含目标任务详情", "lastTime": 100},
        ]
        code, out, _ = self._run(
            ["rerank-recall", "--query", "找目标任务", "--top", "2"],
            env={"LOCAL_AI_SUITE_URL": self.url},
            stdin_text=json.dumps(sample, ensure_ascii=False),
        )
        self.assertEqual(code, mod.EXIT_OK)
        data = json.loads(out)
        self.assertEqual(data["items"][0]["id"], "hit1")
        self.assertGreater(data["items"][0]["relevance_score"], data["items"][1]["relevance_score"])
        self.assertEqual(data["routed_models"], ["d3-mini"])
        self.assertIsInstance(data.get("client_elapsed_ms"), (int, float))

    def test_rerank_recall_respects_guard_pool_false(self):
        _MockGatewayHandler.mode = "guard_reject"
        sample = [{"id": "a", "title": "x", "summary": "y"}]
        code, _, err = self._run(
            ["rerank-recall", "--query", "x"],
            env={"LOCAL_AI_SUITE_URL": self.url},
            stdin_text=json.dumps(sample),
        )
        self.assertEqual(code, mod.EXIT_FALLBACK)
        self.assertIn("pool_ok=false", err)

    def test_ego_bridge_renders_url_without_hardcoding(self):
        with tempfile.TemporaryDirectory() as td:
            out_file = Path(td) / "helper.mjs"
            code, out, _ = self._run(["ego-bridge", "--out", str(out_file)], env={"LOCAL_AI_SUITE_URL": self.url})
            self.assertEqual(code, mod.EXIT_OK)
            rendered = out_file.read_text(encoding="utf-8")
            self.assertIn(self.url, rendered)
            self.assertNotIn("__LOCAL_AI_SUITE_URL__", rendered)


if __name__ == "__main__":
    unittest.main()
