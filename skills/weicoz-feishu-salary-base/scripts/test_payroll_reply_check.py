import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

import payroll_reply_check as checker


def write_batch(root: Path, messages: list[dict], month: str = "202610") -> Path:
    path = root / f"20261110T100000-{month}.json"
    path.write_text(
        json.dumps({"month": month, "title": "2026年10月工资条", "messages": messages}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


class PayrollReplyCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_no_replies_returns_exit_1(self):
        batch = write_batch(
            self.root,
            [
                {
                    "name": "张三",
                    "amount": "7700.00",
                    "chat_id": "oc_1",
                    "message_id": "om_1",
                    "create_time": "2026-11-10 10:00",
                }
            ],
        )

        def runner(args):
            if args == ["auth", "status"]:
                return {"identities": {"user": {"openId": "ou_sender"}}}
            return {
                "data": {
                    "messages": [
                        {
                            "message_id": "om_1",
                            "create_time": "2026-11-10 10:00",
                            "sender": {"id": "ou_sender"},
                            "content": "本月实发 7700.00 元",
                        },
                        {
                            "message_id": "om_old",
                            "create_time": "2026-11-09 18:00",
                            "sender": {"id": "ou_zs"},
                            "content": "收到确认",
                        },
                    ]
                }
            }

        code, payload = checker.check_batch(batch, runner=runner)
        self.assertEqual(code, 1)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["metrics"]["pending"], 1)
        self.assertEqual(payload["confirmed"], [])
        self.assertEqual(payload["questioned"], [])

    def test_classifies_confirmed_questioned_and_missing_chat_id(self):
        batch = write_batch(
            self.root,
            [
                {
                    "name": "张三",
                    "amount": "7700.00",
                    "chat_id": "oc_1",
                    "message_id": "om_1",
                    "create_time": "2026-11-10 10:00",
                },
                {
                    "name": "李四",
                    "amount": "8200.00",
                    "chat_id": "oc_2",
                    "message_id": "om_2",
                    "create_time": "2026-11-10 10:00",
                },
                {
                    "name": "王五",
                    "amount": "6500.00",
                    "message_id": "om_3",
                    "create_time": "2026-11-10 10:00",
                },
            ],
        )

        def runner(args):
            if args == ["auth", "status"]:
                return {"identities": {"user": {"openId": "ou_sender"}}}
            cid = args[args.index("--chat-id") + 1]
            if cid == "oc_1":
                return {
                    "data": {
                        "messages": [
                            {
                                "message_id": "om_11",
                                "create_time": "2026-11-10 10:05",
                                "sender": {"id": "ou_zs"},
                                "content": "收到，已确认无误",
                            }
                        ]
                    }
                }
            return {
                "data": {
                    "messages": [
                        {
                            "message_id": "om_21",
                            "create_time": "2026-11-10 10:06",
                            "sender": {"id": "ou_ls"},
                            "content": "补贴金额好像少算了，我的卡 6228480012345678901 请核对",
                        }
                    ]
                }
            }

        code, payload = checker.check_batch(batch, runner=runner)
        self.assertEqual(code, 0)
        self.assertEqual(payload["metrics"]["confirmed"], 1)
        self.assertEqual(payload["metrics"]["questioned"], 1)
        self.assertEqual(payload["metrics"]["pending"], 1)
        self.assertEqual(payload["confirmed"][0]["name"], "张三")
        self.assertEqual(payload["questioned"][0]["name"], "李四")
        # Reply text must redact 13-19 digit sequences.
        self.assertNotIn("6228480012345678901", payload["questioned"][0]["text"])
        self.assertIn("****8901", payload["questioned"][0]["text"])
        self.assertEqual(payload["pending"][0]["reason"], "missing_chat_id")

    def test_missing_batch_returns_exit_2(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = checker.main(["--batch", str(self.root / "nope.json"), "--compact"])
        self.assertEqual(rc, 2)
        out = json.loads(buf.getvalue())
        self.assertFalse(out["ok"])


if __name__ == "__main__":
    unittest.main()
