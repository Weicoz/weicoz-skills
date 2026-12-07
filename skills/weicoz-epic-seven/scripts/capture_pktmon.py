#!/usr/bin/env python3
"""
Windows 内置 pktmon 直连 TUN 虚拟网卡/物理网卡抓取《第七史诗》登录 TCP 3333/5222 包，
并经 Fribbels 公开解析接口还原最新全量英雄与装备 JSON（兼容虚拟网卡代理、零 Npcap 依赖）。
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections import Counter, defaultdict

DEFAULT_FRIBBELS_API = "https://krivpfvxi0.execute-api.us-west-2.amazonaws.com/dev/getItems"

STAT_MAP = {
    "att_rate": "AttackPercent",
    "max_hp_rate": "HealthPercent",
    "def_rate": "DefensePercent",
    "att": "Attack",
    "max_hp": "Health",
    "def": "Defense",
    "speed": "Speed",
    "res": "EffectResistancePercent",
    "cri": "CriticalHitChancePercent",
    "cri_dmg": "CriticalHitDamagePercent",
    "acc": "EffectivenessPercent",
    "coop": "DualAttackChancePercent",
}
FLAT_STATS = {"max_hp", "speed", "att", "def"}
RANK_MAP = ["Unknown", "Normal", "Good", "Rare", "Heroic", "Epic"]
COUNT_BY_RANK = {"Normal": 5, "Good": 6, "Rare": 7, "Heroic": 8, "Epic": 9}
OFFSET_BY_RANK = {"Normal": 0, "Good": 1, "Rare": 2, "Heroic": 3, "Epic": 4}
GEAR_TYPE_MAP = {
    "weapon": "Weapon",
    "helm": "Helmet",
    "armor": "Armor",
    "neck": "Necklace",
    "ring": "Ring",
    "boot": "Boots",
}
GEAR_LETTER_MAP = {"w": "Weapon", "h": "Helmet", "a": "Armor", "n": "Necklace", "r": "Ring", "b": "Boots"}
SET_MAP = {
    "set_acc": "HitSet",
    "set_att": "AttackSet",
    "set_coop": "UnitySet",
    "set_counter": "CounterSet",
    "set_cri_dmg": "DestructionSet",
    "set_cri": "CriticalSet",
    "set_def": "DefenseSet",
    "set_immune": "ImmunitySet",
    "set_max_hp": "HealthSet",
    "set_penetrate": "PenetrationSet",
    "set_rage": "RageSet",
    "set_res": "ResistSet",
    "set_revenge": "RevengeSet",
    "set_scar": "InjurySet",
    "set_speed": "SpeedSet",
    "set_vampire": "LifestealSet",
    "set_shield": "ProtectionSet",
    "set_torrent": "TorrentSet",
    "set_revenant": "ReversalSet",
    "set_riposte": "RiposteSet",
}


def _round10ths(val: float) -> float:
    return round(val * 10) / 10


def _convert_item(raw: dict) -> dict:
    item = dict(raw)
    g = item.get("g", 0)
    item["rank"] = RANK_MAP[g] if isinstance(g, int) and 0 <= g < len(RANK_MAP) else "Unknown"
    if not item.get("type"):
        code = str(item.get("code", ""))
        base = code.split("_")[0] if code else ""
        item["gear"] = GEAR_LETTER_MAP.get(base[-1], "Unknown") if base else "Unknown"
    else:
        item["gear"] = GEAR_TYPE_MAP.get(item["type"], item["type"])
    item["set"] = SET_MAP.get(item.get("f"), item.get("f", "Unknown"))
    item["level"] = item.get("level") or 0
    item["name"] = item.get("name") or "Unknown"
    op = item.get("op") or []
    rank = item["rank"]
    if rank in COUNT_BY_RANK:
        cnt = min(max(len(op) - 1, 0), COUNT_BY_RANK[rank])
        item["enhance"] = max((cnt - OFFSET_BY_RANK[rank]) * 3, 0)
    else:
        item["enhance"] = 0
    item["ingameId"] = item.get("id")
    item["ingameEquippedId"] = str(item.get("p", ""))
    if op:
        mtype_raw = op[0][0]
        mval = item.get("mainStatValue", op[0][1] if len(op[0]) > 1 else 0)
        if mval is None:
            mval = 0
        main_val = mval if mtype_raw in FLAT_STATS else _round10ths(mval * 100)
        item["main"] = {"type": STAT_MAP.get(mtype_raw, mtype_raw), "value": main_val}
    else:
        item["main"] = {"type": "Unknown", "value": 0}
    stat_acc = {}
    for entry in op[1:]:
        op_type = entry[0]
        op_val = entry[1]
        ann = entry[2] if len(entry) > 2 else None
        stype = STAT_MAP.get(op_type, op_type)
        val = op_val if op_type in FLAT_STATS else _round10ths(op_val * 100)
        if stype in stat_acc:
            stat_acc[stype]["value"] = _round10ths(stat_acc[stype]["value"] + val)
            if ann == "u":
                pass
            elif ann == "c":
                stat_acc[stype]["modified"] = True
            else:
                stat_acc[stype]["rolls"] += 1
        else:
            stat_acc[stype] = {"value": val, "rolls": 1, "modified": ann == "c"}
    item["substats"] = [
        {"type": k, "value": v["value"], "rolls": v["rolls"], "modified": v["modified"]}
        for k, v in stat_acc.items()
    ]
    return item


def _load_scapy(fribbels_dir: str | None = None):
    fdir = fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "").strip()
    if fdir:
        py_dir = os.path.join(fdir, "data", "py")
        if os.path.isdir(py_dir) and py_dir not in sys.path:
            sys.path.insert(0, py_dir)
    try:
        from scapy.all import IP, Raw, TCP, rdpcap
        return rdpcap, IP, TCP, Raw
    except ImportError:
        print(
            "错误：未找到 scapy 模块。\n"
            "请先安装 scapy（pip install scapy），或设置环境变量 E7_FRIBBELS_DIR 指向本机 Fribbels 目录以复用其内置 scapy。"
        )
        raise SystemExit(2)


def decode_pcap_to_json(pcap_path: str, out_json: str, fribbels_dir: str | None = None, api_url: str | None = None) -> int:
    rdpcap, IP, TCP, Raw = _load_scapy(fribbels_dir)
    print(f"读取抓包文件: {pcap_path}")
    pkts = rdpcap(pcap_path)
    acks = defaultdict(list)
    seen_loads = set()
    port_bytes = Counter()

    for p in pkts:
        raw = bytes(p)
        ip = None
        if len(raw) >= 20 and (raw[0] >> 4) == 4:
            ip = IP(raw)
        elif len(raw) >= 34 and raw[12:14] == b"\x08\x00" and (raw[14] >> 4) == 4:
            ip = IP(raw[14:])
        if ip is None or TCP not in ip:
            continue
        tcp = ip[TCP]
        if Raw not in tcp or not tcp[Raw].load:
            continue
        payload = bytes(tcp[Raw].load)
        port_bytes[(tcp.sport, tcp.dport)] += len(payload)
        if tcp.sport in (3333, 5222) or tcp.dport in (3333, 5222):
            h = payload.hex()
            if h not in seen_loads:
                seen_loads.add(h)
                acks[tcp.ack].append({"seq": tcp.seq, "data": payload})

    hex_chunks = []
    for bufs in acks.values():
        bufs.sort(key=lambda x: x["seq"])
        hex_chunks.append(b"".join(x["data"] for x in bufs).hex())

    total_kb = sum(len(x) for x in hex_chunks) / 2000.0
    print(f"匹配 TCP 3333/5222 流数: {len(hex_chunks)}，共 {total_kb:.1f} KB")
    if not hex_chunks:
        print("错误：未捕获到 3333/5222 登录数据包。请确认在抓包期间完成了从标题页进入大厅的动作，且网卡组件 ID 正确。")
        return 3

    endpoint = (api_url or os.environ.get("E7_FRIBBELS_API_URL", "").strip() or DEFAULT_FRIBBELS_API)
    req = urllib.request.Request(
        endpoint,
        data=json.dumps({"data": hex_chunks}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read().decode("utf-8"))

    if res.get("status") != "SUCCESS":
        print(f"错误：解析接口返回异常状态: {res.get('status')}")
        return 4

    equips = [x for x in (res.get("data") or []) if x.get("f")]
    units_lists = res.get("units") or []
    raw_units = max(units_lists, key=len) if units_lists else []

    converted_items = [_convert_item(x) for x in equips]
    converted_units = []
    for u in raw_units:
        if not u.get("name") or not u.get("id"):
            continue
        cu = dict(u)
        cu["stars"] = u.get("g")
        cu["awaken"] = u.get("z")
        converted_units.append(cu)

    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"heroes": converted_units, "items": converted_items, "inventory": res.get("inventory") or {}}, f, ensure_ascii=False)

    print(f"解码成功！已保存: {out_json}（英雄 {len(converted_units)} 名，装备 {len(converted_items)} 件）")
    return 0


def run_capture(args) -> int:
    if args.list_nics:
        res = subprocess.run(["pktmon", "comp", "list"], text=True)
        return res.returncode

    out_json = (args.out or os.environ.get("E7_EXPORT_JSON", "")).strip()
    if not out_json:
        print("错误：请通过 --out <路径> 或环境变量 E7_EXPORT_JSON 指定导出 JSON 路径。")
        return 2

    if args.pcap:
        return decode_pcap_to_json(args.pcap, out_json, args.fribbels_dir, args.api_url)

    comp_id = (args.comp_id or os.environ.get("E7_PKTMON_COMP_ID", "")).strip()
    if not comp_id:
        print(
            "错误：未指定 pktmon 网卡组件 ID。\n"
            "请先运行 `e7_cli.py capture --list-nics` 查看 TUN/物理网卡 ID，再通过 --comp-id <ID> 或环境变量 E7_PKTMON_COMP_ID 指定。"
        )
        return 2

    with tempfile.TemporaryDirectory(prefix="e7_pktmon_") as td:
        etl = os.path.join(td, "e7_live.etl")
        pcap = os.path.join(td, "e7_live.pcapng")
        subprocess.run(["pktmon", "stop"], capture_output=True)
        subprocess.run(["pktmon", "filter", "remove"], capture_output=True)
        r = subprocess.run(["pktmon", "start", "--capture", "--comp", str(comp_id), "--pkt-size", "0", "--file-name", etl, "--file-size", "256"])
        if r.returncode != 0:
            print("错误：启动 pktmon 失败（需使用管理员权限终端运行）。")
            return r.returncode

        if args.relaunch_adb:
            adb = args.adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
            serial = args.serial or os.environ.get("E7_ADB_SERIAL", "").strip()
            pkg = args.package or os.environ.get("E7_PACKAGE_NAME", "").strip() or "com.stove.epic7.google"
            base = [adb] + (["-s", serial] if serial else [])
            print(f"重启游戏包 {pkg} 并等待 {args.boot_wait}s 至标题页...")
            subprocess.run(base + ["shell", "am", "force-stop", pkg], capture_output=True)
            time.sleep(1)
            subprocess.run(base + ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"], capture_output=True)
            time.sleep(args.boot_wait)
            print(f"点击标题页进入大厅，等待 {args.lobby_wait}s 捕获全量下发数据包...")
            subprocess.run(base + ["shell", "input", "tap", "640", "360"], capture_output=True)
            time.sleep(args.lobby_wait)
        else:
            print(f"pktmon 监听中：请在 {args.manual_wait}s 内在游戏内完成重登进大厅...")
            time.sleep(args.manual_wait)

        subprocess.run(["pktmon", "stop"], check=False)
        subprocess.run(["pktmon", "etl2pcap", etl, "--out", pcap], check=True)
        return decode_pcap_to_json(pcap, out_json, args.fribbels_dir, args.api_url)
