#!/usr/bin/env python3
"""Read-only checker for employee replies to a Feishu salary notice batch.

Unified JSON precheck contract (docs/lint-contract.md):
  0 -> >= 1 recipient replied (check confirmed / questioned lists)
  1 -> 0 replies yet (all still pending)
  2 -> runtime / CLI / input error
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

DEFAULT_NOTICES_DIR = (
    Path(os.environ.get("WEICOZ_SALARY_STATE", str(Path.home() / ".local/state/weicoz-salary"))) / "notices"
)
DEFAULT_CONFIRM_PATTERN = (
    r"^(?:收到[，,。！! ]*)?(?:已)?(?:确认无误|确认|没问题|无误|对的|ok|OK|收到)[。.!！👍👌1\s]*$"
)
CARD_NUMBER_RE = re.compile(r"(?<!\d)\d{13,19}(?!\d)")


class ReplyCheckError(RuntimeError):
    pass


def mask_card_numbers(text: str) -> str:
    return CARD_NUMBER_RE.sub(lambda m: f"****{m.group(0)[-4:]}", text)


def invoke(args: list[str], timeout: int = 20) -> dict[str, Any]:
    try:
        proc = subprocess.run(["lark-cli", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReplyCheckError(f"飞书 CLI 执行失败或超时: {exc}") from None
    if proc.returncode != 0:
        detail = mask_card_numbers((proc.stderr or proc.stdout or "").strip()[:200])
        raise ReplyCheckError(f"lark-cli {' '.join(args[:2])} 失败: {detail}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise ReplyCheckError(f"lark-cli {' '.join(args[:2])} 返回非 JSON 输出") from None
    if not isinstance(data, dict):
        raise ReplyCheckError("lark-cli 响应顶层不是对象")
    return data


def find_latest_batch(month: str | None, state_dir: Path = DEFAULT_NOTICES_DIR) -> Path:
    pattern = f"*-{month}.json" if month else "*.json"
    files = sorted(state_dir.glob(pattern))
    if not files:
        raise FileNotFoundError(f"未找到批次文件: {state_dir}/{pattern}")
    return files[-1]


def _resolve_self_open_id(runner: Callable[[list[str]], dict[str, Any]]) -> str | None:
    try:
        adata = runner(["auth", "status"])
    except ReplyCheckError:
        return None
    user_info = (adata.get("identities") or {}).get("user") or {}
    return user_info.get("openId") or user_info.get("open_id") or adata.get("userOpenId")


def check_batch(
    batch_path: Path,
    *,
    self_open_id: str | None = None,
    confirm_pattern: str = DEFAULT_CONFIRM_PATTERN,
    page_size: int = 6,
    runner: Callable[[list[str]], dict[str, Any]] = invoke,
) -> tuple[int, dict[str, Any]]:
    try:
        confirm_re = re.compile(confirm_pattern)
    except re.error as exc:
        raise ReplyCheckError(f"确认词正则非法: {exc}") from None

    try:
        batch = json.loads(batch_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReplyCheckError(f"无法读取批次 JSON: {exc}") from None

    msgs = batch.get("messages") if isinstance(batch, dict) else None
    if not isinstance(msgs, list) or not msgs:
        raise ReplyCheckError("批次内无消息")

    if not self_open_id:
        self_open_id = _resolve_self_open_id(runner)

    confirmed: list[dict[str, Any]] = []
    questioned: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for entry in msgs:
        name = str(entry.get("name") or "")
        cid = entry.get("chat_id")
        since = str(entry.get("create_time") or "")[:16]
        if not cid:
            pending.append({"name": name, "amount": entry.get("amount"), "reason": "missing_chat_id"})
            warnings.append({
                "rule": "missing_chat_id",
                "target": name or "<unknown>",
                "line": 0,
                "detail": "批次记录缺少 chat_id，无法只读拉取会话消息",
            })
            continue

        data = runner(
            ["im", "+chat-messages-list", "--as", "user", "--chat-id", str(cid), "--page-size", str(page_size)]
        )
        items = (data.get("data") or {}).get("messages") or []
        replies = [
            m
            for m in items
            if (not since or str(m.get("create_time") or "")[:16] >= since)
            and (not self_open_id or (m.get("sender") or {}).get("id") != self_open_id)
            and (m.get("message_id") != entry.get("message_id"))
        ]
        if not replies:
            pending.append({"name": name, "amount": entry.get("amount")})
            continue

        replies.sort(key=lambda m: str(m.get("create_time") or ""), reverse=True)
        latest = replies[0]
        raw_text = str(latest.get("content") or "").strip()
        rec = {
            "name": name,
            "amount": entry.get("amount"),
            "time": latest.get("create_time"),
            "text": mask_card_numbers(raw_text)[:120],
        }
        if confirm_re.match(raw_text):
            confirmed.append(rec)
        else:
            questioned.append(rec)

    payload = {
        "ok": True,
        "gate": "payroll-reply-check",
        "mode": "precheck",
        "batch": str(batch_path),
        "month": batch.get("month"),
        "metrics": {
            "total": len(msgs),
            "confirmed": len(confirmed),
            "questioned": len(questioned),
            "pending": len(pending),
            "errors": 0,
            "warnings": len(warnings),
        },
        "confirmed": confirmed,
        "questioned": questioned,
        "pending": pending,
        "errors": [],
        "warnings": warnings,
    }
    has_reply = bool(confirmed or questioned)
    return (0 if has_reply else 1), payload


def _error_payload(detail: str, target: str = "") -> dict[str, Any]:
    return {
        "ok": False,
        "gate": "payroll-reply-check",
        "mode": "precheck",
        "metrics": {"total": 0, "confirmed": 0, "questioned": 0, "pending": 0, "errors": 1, "warnings": 0},
        "confirmed": [],
        "questioned": [],
        "pending": [],
        "errors": [{"rule": "runtime_error", "target": target, "line": 0, "detail": mask_card_numbers(detail)}],
        "warnings": [],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=Path, help="send_notices.py 生成的批次 JSON")
    ap.add_argument("--month", help="按月份自动选取最新批次，如 202611")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_NOTICES_DIR, help="批次 JSON 目录")
    ap.add_argument("--self-open-id", help="可选：发送人本人 open_id")
    ap.add_argument("--confirm-regex", default=DEFAULT_CONFIRM_PATTERN, help="可选：覆盖确认词匹配正则")
    ap.add_argument("--page-size", type=int, default=6, help="单会话拉取最近消息条数（默认 6）")
    ap.add_argument("--compact", action="store_true", help="输出单行紧凑 JSON")
    args = ap.parse_args(argv)

    target = str(args.batch or args.month or args.state_dir)
    try:
        bp = args.batch or find_latest_batch(args.month, args.state_dir)
        code, payload = check_batch(
            bp,
            self_open_id=args.self_open_id,
            confirm_pattern=args.confirm_regex,
            page_size=args.page_size,
        )
    except Exception as exc:
        print(
            json.dumps(
                _error_payload(str(exc), target),
                ensure_ascii=False,
                indent=None if args.compact else 2,
            )
        )
        return 2

    print(json.dumps(payload, ensure_ascii=False, indent=None if args.compact else 2))
    return code


if __name__ == "__main__":
    sys.exit(main())
