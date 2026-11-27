#!/usr/bin/env python3
"""只读多通道组网与串流连通性探针（纯标准库实现，无硬编码私有地址）。"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _find_bin(name: str, extra_candidates: list[str]) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for raw in extra_candidates:
        expanded = str(Path(os.path.expandvars(os.path.expanduser(raw))))
        if Path(expanded).is_file() and os.access(expanded, os.X_OK):
            return expanded
    return None


def _run_cmd(cmd: list[str], timeout: int = 12) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s"
    except OSError as exc:
        return 127, "", str(exc)


def probe_ping(host: str, count: int) -> dict[str, Any]:
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", str(count), host]
    elif system == "darwin":
        cmd = ["ping", "-c", str(count), "-i", "0.2", host]
    else:
        cmd = ["ping", "-c", str(count), "-i", "0.2", "-W", "2", host]
    rc, out, err = _run_cmd(cmd, timeout=max(10, count * 2))
    lines = [line.strip() for line in (out + "\n" + err).splitlines() if line.strip()]
    return {
        "host": host,
        "ok": rc == 0,
        "exit_code": rc,
        "summary_tail": lines[-3:] if lines else [],
    }


def probe_tcp(host: str, port: int, timeout: float = 3.0) -> dict[str, Any]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return {"host": host, "port": port, "open": True}
    except OSError as exc:
        return {"host": host, "port": port, "open": False, "error": str(exc)}


def probe_sunshine(host: str) -> dict[str, Any]:
    ports = {
        "https_47984": probe_tcp(host, 47984),
        "http_47989": probe_tcp(host, 47989),
    }
    serverinfo: dict[str, Any] = {"ok": False}
    url = f"http://{host}:47989/serverinfo"
    try:
        with urllib.request.urlopen(url, timeout=4.0) as resp:
            body = resp.read(512).decode("utf-8", errors="replace")
            serverinfo = {
                "ok": resp.status == 200,
                "status": resp.status,
                "snippet": body[:160].replace("\n", " "),
            }
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        serverinfo = {"ok": False, "error": str(exc)}
    return {"host": host, "ports": ports, "serverinfo": serverinfo}


def probe_easytier(rpc_portal: str, instance_id: str | None) -> dict[str, Any]:
    cli = _find_bin(
        "easytier-cli",
        ["$HOME/.local/bin/easytier-cli", "/usr/local/bin/easytier-cli"],
    )
    if not cli:
        return {"available": False, "error": "easytier-cli not found"}

    base = [cli, "-p", rpc_portal]
    if instance_id:
        base.extend(["-i", instance_id])

    rc_peer, out_peer, err_peer = _run_cmd(base + ["-o", "json", "peer"])
    peers: list[dict[str, Any]] | str
    if rc_peer == 0:
        try:
            raw = json.loads(out_peer)
            peers = [
                {
                    "hostname": item.get("hostname"),
                    "ipv4": item.get("ipv4"),
                    "cost": item.get("cost"),
                    "lat_ms": item.get("lat_ms"),
                    "loss_rate": item.get("loss_rate"),
                    "tunnel_proto": item.get("tunnel_proto"),
                    "nat_type": item.get("nat_type"),
                    "version": item.get("version"),
                }
                for item in raw
                if isinstance(item, dict)
            ]
        except json.JSONDecodeError:
            peers = out_peer[:400]
    else:
        peers = err_peer.strip() or out_peer.strip()

    rc_acl, out_acl, err_acl = _run_cmd(base + ["acl", "stats"])
    return {
        "available": True,
        "cli": cli,
        "peer_ok": rc_peer == 0,
        "peers": peers,
        "acl_ok": rc_acl == 0,
        "acl_rules": [
            line.strip()
            for line in (out_acl if rc_acl == 0 else err_acl).splitlines()
            if "drop_" in line or "PacketsDropped" in line or "Rules:" in line
        ],
    }


def probe_tailscale(target_ip: str | None, with_netcheck: bool) -> dict[str, Any]:
    ts = _find_bin(
        "tailscale",
        [
            "$HOME/.local/bin/tailscale",
            "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
            "/usr/bin/tailscale",
        ],
    )
    if not ts:
        return {"available": False, "error": "tailscale binary not found"}

    res: dict[str, Any] = {"available": True, "bin": ts}
    if target_ip:
        rc, out, err = _run_cmd([ts, "ping", "-c", "3", target_ip], timeout=12)
        res["ping"] = {
            "ok": rc == 0,
            "lines": [line.strip() for line in (out + "\n" + err).splitlines() if line.strip()],
        }
    if with_netcheck:
        rc_nc, out_nc, err_nc = _run_cmd([ts, "netcheck"], timeout=15)
        res["netcheck"] = {
            "ok": rc_nc == 0,
            "summary": [
                line.strip()
                for line in (out_nc + "\n" + err_nc).splitlines()
                if any(
                    k in line
                    for k in ("UDP:", "IPv4:", "MappingVaries", "PortMapping:", "Nearest DERP:", "tx")
                )
            ],
        }
    return res


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="只读多通道 P2P 组网与串流连通性探针")
    parser.add_argument("--lan-ip", help="物理局域网目标 IP（用于基线对照）")
    parser.add_argument("--easytier-ip", help="对端 EasyTier 虚拟 IP")
    parser.add_argument("--tailscale-ip", help="对端 Tailscale 虚拟 IP")
    parser.add_argument("--et-rpc", default="127.0.0.1:15999", help="EasyTier RPC 端点（默认 127.0.0.1:15999）")
    parser.add_argument("--et-instance", help="EasyTier 实例 ID（可选）")
    parser.add_argument("--sunshine-host", help="要检查 Sunshine 47984/47989 端口与 /serverinfo 的目标 IP")
    parser.add_argument("--ping-count", type=int, default=5, help="每次 ping 发送包数量（默认 5）")
    parser.add_argument("--netcheck", action="store_true", help="附加运行 tailscale netcheck")
    parser.add_argument("--json", action="store_true", help="输出紧凑 JSON")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report: dict[str, Any] = {"pings": {}, "easytier": None, "tailscale": None, "sunshine": None}

    for label, ip in (("lan", args.lan_ip), ("easytier", args.easytier_ip), ("tailscale", args.tailscale_ip)):
        if ip:
            report["pings"][label] = probe_ping(ip, args.ping_count)

    report["easytier"] = probe_easytier(args.et_rpc, args.et_instance)
    report["tailscale"] = probe_tailscale(args.tailscale_ip, args.netcheck)

    if args.sunshine_host:
        report["sunshine"] = probe_sunshine(args.sunshine_host)

    print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
