#!/usr/bin/env python3
"""mail-guard 全库深检（gmail_deep）：补齐 CLI 查不到的历史邮件检索。

为什么需要它：`mail-guard query --keyword` 只在「最新 limit*5 封」里本地过滤
（见 mail-guard/scripts/query_mail.py:315-316,340），旧邮件永远搜不到且静默返回空。

用法：
  gmail_deep.py folders <account>
  gmail_deep.py domains <account> [--min N] [--refresh]
  gmail_deep.py list    <account> "<gmail-query>" [--limit N]
  gmail_deep.py body    <account> "<gmail-query>" [--chars 3000] [--limit 3]
  gmail_deep.py body    <account> "uid:12345,67890"

account 取自 ~/.config/mail-guard/accounts.json（qq/gmail1/gmail2/outlook）。
只读：全部 BODY.PEEK，不改已读状态，不发起任何正文外链请求，不回显凭据。

Gmail 三个硬坑（本脚本已内置规避）：
  1. All Mail 文件夹名本地化 -> 按 LIST 里的 \\All 属性识别；
  2. 文件夹名含空格 -> select() 必须整体加双引号，否则 BAD Could not parse command；
  3. CJK 关键词走 X-GM-RAW 会被拒 -> 一律用 ASCII 查询 + 本地正文过滤。
连接策略：单连接 + 批量 fetch（默认 100/批），避免多次重连触发 SSL EOF 限流。
"""
from __future__ import annotations

import argparse
import email
import html
import imaplib
import json
import os
import re
import socket
import ssl
import struct
import sys
import tempfile
import time
from collections import defaultdict
from email.header import decode_header

ACCOUNTS = os.path.expanduser("~/.config/mail-guard/accounts.json")
BATCH = 100


# ---------------------------------------------------------------- 基础工具
def dec(raw: str | None) -> str:
    """RFC2047 头解码（=?UTF-8?B?...?= -> 文本）。"""
    if not raw:
        return ""
    out = []
    for part, enc in decode_header(raw):
        if isinstance(part, bytes):
            for candidate in (enc, "utf-8", "gb18030"):
                if not candidate:
                    continue
                try:
                    out.append(part.decode(candidate, errors="replace"))
                    break
                except Exception:
                    continue
            else:
                out.append(part.decode("utf-8", errors="replace"))
        else:
            out.append(part)
    return "".join(out).strip()


def quote(s: str) -> str:
    return '"' + s.replace('"', " ") + '"'


# ---------------------------------------------------------------- 连接
def _socks5_tunnel(proxy: str, host: str, port: int, timeout: int = 20) -> socket.socket:
    """SOCKS5 无认证 CONNECT。proxy 形如 127.0.0.1:7897。"""
    phost, _, pport = proxy.partition(":")
    sock = socket.create_connection((phost, int(pport or 1080)), timeout=timeout)
    sock.sendall(b"\x05\x01\x00")
    if sock.recv(2) != b"\x05\x00":
        raise RuntimeError("SOCKS5 认证协商失败")
    hb = host.encode()
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack(">H", port))
    resp = sock.recv(10)
    if len(resp) < 2 or resp[1] != 0:
        raise RuntimeError(f"SOCKS5 连接被拒（code={resp[1] if len(resp) > 1 else '?'}）")
    return sock


def connect(account: str) -> imaplib.IMAP4_SSL:
    cfg = json.load(open(ACCOUNTS))[account]
    host, port = cfg["host"], int(cfg.get("port") or 993)
    ctx = ssl.create_default_context()

    if cfg.get("proxy"):
        sslsock = ctx.wrap_socket(
            _socks5_tunnel(cfg["proxy"], host, port), server_hostname=host
        )

        class _Proxied(imaplib.IMAP4_SSL):
            def _create_socket(self, timeout):  # noqa: N802
                return sslsock

        mail = _Proxied(host, port, ssl_context=ctx)
        mail.sock.settimeout(120)
    else:
        mail = imaplib.IMAP4_SSL(host, port, ssl_context=ctx)
        mail.sock.settimeout(120)

    mail.login(cfg["user"], cfg["pass"])
    return mail


def all_mail_folder(mail: imaplib.IMAP4_SSL) -> str:
    """识别「全部邮件」：Gmail 中文账号是 [Gmail]/&YkBnCZCuTvY-，不是 All Mail。"""
    _, data = mail.list()
    names, flagged = [], None
    for raw in data or []:
        line = raw.decode("utf-8", errors="ignore")
        mo = re.search(r'"([^"]+)"\s*$', line)
        if mo:
            names.append(mo.group(1))
        if flagged is None and "\\All" in line and mo:
            flagged = mo.group(1)
    if flagged:
        return flagged
    for cand in ("[Gmail]/All Mail", "[Google Mail]/All Mail"):
        if cand in names:
            return cand
    for name in names:
        if "All Mail" in name:
            return name
    return "INBOX"


def open_folder(account: str, folder: str | None = None):
    mail = connect(account)
    folder = folder or all_mail_folder(mail)
    # 坑 2：含空格的本地化文件夹名必须整体加引号
    typ, data = mail.select(quote(folder), readonly=True)
    if typ != "OK":
        raise RuntimeError(f"select {folder!r} 失败: {typ} {data}")
    total = int(data[0]) if data and data[0] else 0
    return mail, folder, total


# ---------------------------------------------------------------- 检索
def search_uids(mail, gmail_query: str) -> list[str]:
    """X-GM-RAW 检索引擎语法（from:/subject:/has:...）。仅 ASCII 可靠。"""
    if any(ord(c) > 127 for c in gmail_query):
        sys.exit(
            "[x] X-GM-RAW 不接受中文/非 ASCII 关键词（会报 BAD Could not parse command）。\n"
            "    请改用英文关键词，或先 `domains` 聚合发件人，再对该域名 `body` 读正文。"
        )
    typ, data = mail.uid("SEARCH", None, b"X-GM-RAW", quote(gmail_query).encode())
    if typ != "OK":
        raise RuntimeError(f"SEARCH {gmail_query!r} 失败: {typ} {data}")
    return [u.decode() for u in (data[0] or b"").split()]


def fetch_headers(mail, uids: list[str], chunk: int = BATCH) -> list[dict]:
    """批量抓信头（不含正文），返回按 UID 顺序的结果。"""
    rows = []
    for i in range(0, len(uids), chunk):
        part = uids[i : i + chunk]
        _, data = mail.uid(
            "FETCH",
            ",".join(part).encode(),
            "(UID BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])",
        )
        bad = {}
        for item in data or []:
            if not isinstance(item, tuple) or not item[1]:
                continue
            mo = re.search(rb"UID (\d+)", item[0])
            uid = mo.group(1).decode() if mo else ""
            msg = email.message_from_bytes(item[1])
            bad[uid] = {
                "uid": uid,
                "date": dec(msg.get("Date")),
                "from": dec(msg.get("From")),
                "subject": dec(msg.get("Subject")),
            }
        rows.extend(bad[u] for u in part if u in bad)
    return rows


def sender_domain(from_header: str) -> str:
    mo = re.search(r"@([\w.-]+\.[A-Za-z]{2,})", from_header or "")
    return mo.group(1).lower() if mo else "?"


def extract_text(msg: email.message.Message) -> str:
    """纯文本优先；无则离线剥 HTML 标签。绝不请求任何外部资源。"""
    if msg.is_multipart():
        plains = []
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    plains.append(
                        part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", "replace"
                        )
                    )
                except Exception:
                    pass
        if plains:
            return "\n".join(plains)
        for part in msg.walk():
            if part.get_content_type() != "text/html":
                continue
            try:
                body = part.get_payload(decode=True).decode(
                    part.get_content_charset() or "utf-8", "replace"
                )
            except Exception:
                continue
            body = re.sub(r"(?is)<(script|style).*?</\1>", " ", body)
            body = re.sub(r"(?s)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", body)
            body = re.sub(r"(?s)<[^>]+>", " ", body)
            body = html.unescape(body)
            body = re.sub(r"[ \t]+", " ", body)
            return re.sub(r"\n\s*\n+", "\n", body)
        return ""
    try:
        return msg.get_payload(decode=True).decode(
            msg.get_content_charset() or "utf-8", "replace"
        )
    except Exception:
        return ""


# ---------------------------------------------------------------- 子命令
def cmd_folders(account: str, _args) -> None:
    mail = connect(account)
    _, data = mail.list()
    for raw in data or []:
        print(" ", raw.decode("utf-8", errors="ignore"))
    print(f"-> All Mail = {all_mail_folder(mail)!r}")
    mail.logout()


def cmd_domains(account: str, args) -> None:
    """全库聚合发件域名，按封数升序 —— 稀有发件人里藏着注册/欢迎/产品邮件。"""
    state_path = os.path.join(tempfile.gettempdir(), f"mg_deep_{account}.json")
    state = {"done": [], "dom": {}}
    if os.path.exists(state_path) and not args.refresh:
        try:
            state = json.load(open(state_path))
        except Exception:
            pass

    mail, folder, total = open_folder(account, args.folder)
    typ, data = mail.uid("SEARCH", None, b"ALL")
    all_uids = [u.decode() for u in (data[0] or b"").split()]
    done = set(state["done"])
    todo = [u for u in all_uids if u not in done]
    print(f"[{account}] folder={folder} total={len(all_uids)} todo={len(todo)}", flush=True)

    dom: dict[str, dict] = defaultdict(lambda: {"n": 0, "s": []})
    dom.update(state["dom"])

    for i in range(0, len(todo), BATCH):
        chunk = todo[i : i + BATCH]
        rows = []
        for attempt in range(3):
            try:
                rows = fetch_headers(mail, chunk, chunk=len(chunk))
                break
            except Exception as exc:  # 坑 4：限流时重连一次再退避
                print(f"  retry({attempt + 1}) {exc}", flush=True)
                time.sleep(5 * (attempt + 1))
                try:
                    mail.logout()
                except Exception:
                    pass
                mail, folder, _ = open_folder(account, args.folder)
        for row in rows:
            domain = sender_domain(row["from"])
            entry = dom[domain]
            entry["n"] += 1
            if len(entry["s"]) < 2:
                entry["s"].append([row["date"][:25], row["subject"][:80], row["uid"]])
            done.add(row["uid"])
        state["done"], state["dom"] = sorted(done), dict(dom)
        json.dump(state, open(state_path, "w"))
        print(f"  {i + len(rows)}/{len(todo)}", flush=True)

    try:
        mail.logout()
    except Exception:
        pass

    print("\n=== 发件域名（按封数升序；1-4 封的优先看）===")
    for domain, entry in sorted(dom.items(), key=lambda kv: kv[1]["n"]):
        if entry["n"] < args.min:
            continue
        print(f"{entry['n']:5d}  {domain}")
        for date, subject, uid in entry["s"]:
            print(f"         {date} | {subject} | uid={uid}")
    print(f"\nstate: {state_path}")


def cmd_list(account: str, args) -> None:
    mail, folder, _ = open_folder(account, args.folder)
    uids = search_uids(mail, args.query)
    print(f"[{account}] {folder} | query={args.query!r} hits={len(uids)}")
    show = uids[-args.limit :] if len(uids) > args.limit else uids
    for row in fetch_headers(mail, show):
        print(f"  [{row['uid']}] {row['date'][:31]} | {row['from'][:45]} | {row['subject'][:80]}")
    mail.logout()


def cmd_body(account: str, args) -> None:
    mail, folder, _ = open_folder(account, args.folder)
    if args.query.startswith("uid:"):
        uids = [u.strip() for u in args.query[4:].split(",") if u.strip()]
    else:
        uids = search_uids(mail, args.query)
        uids = uids[-args.limit :] if len(uids) > args.limit else uids
    print(f"[{account}] {folder} | hits={len(uids)}")
    if not uids:
        mail.logout()
        return
    for i in range(0, len(uids), 20):
        part = uids[i : i + 20]
        _, data = mail.uid("FETCH", ",".join(part).encode(), "(BODY.PEEK[])")
        for item in data or []:
            if not isinstance(item, tuple) or not item[1]:
                continue
            mo = re.search(rb"UID (\d+)", item[0])
            msg = email.message_from_bytes(item[1])
            body = re.sub(r"\n{2,}", "\n", extract_text(msg)).strip()
            print("=" * 78)
            print(f"UID: {mo.group(1).decode() if mo else '?'}")
            print(f"Date: {dec(msg.get('Date'))}")
            print(f"From: {dec(msg.get('From'))}")
            print(f"Subject: {dec(msg.get('Subject'))}")
            print(f"BODY:\n{body[: args.chars]}")
    mail.logout()


def main() -> None:
    parser = argparse.ArgumentParser(description="mail-guard Gmail 全库深检")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("account", help="qq / gmail1 / gmail2 / outlook")
        p.add_argument("--folder", default=None, help="默认自动识别「全部邮件」")

    p = sub.add_parser("folders", help="列出文件夹并显示识别到的 All Mail")
    common(p)

    p = sub.add_parser("domains", help="全库聚合发件域名（升序，稀有发件人优先）")
    common(p)
    p.add_argument("--min", type=int, default=1, help="只显示封数 >= N 的域名")
    p.add_argument("--refresh", action="store_true", help="忽略断点续跑状态")

    p = sub.add_parser("list", help="Gmail 语法检索，只列信头")
    common(p)
    p.add_argument("query", help='如 \'from:ploy.ai\'、\'subject:"invoice"\'')
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("body", help="抓候选邮件正文（支持 uid:1,2,3）")
    common(p)
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=3)
    p.add_argument("--chars", type=int, default=3000)

    args = parser.parse_args()
    {"folders": cmd_folders, "domains": cmd_domains, "list": cmd_list, "body": cmd_body}[
        args.cmd
    ](args.account, args)


if __name__ == "__main__":
    try:
        main()
    except imaplib.IMAP4.error as exc:
        msg = str(exc)
        if "UNEXPECTED_EOF" in msg or "SSLEOFError" in msg:
            sys.exit(
                "[x] Gmail IMAP 限流（SSL EOF）。不是代理问题：\n"
                "    curl -x socks5h://127.0.0.1:7897 -sI https://google.com 若正常即证明。\n"
                "    等待约 150 秒后重试；重试时全程只用单连接 + 批量 fetch。"
            )
        sys.exit(f"[x] IMAP 错误: {exc}")
    except ssl.SSLError as exc:
        sys.exit(f"[x] SSL 错误（多为限流或代理未放通 993）: {exc}")
