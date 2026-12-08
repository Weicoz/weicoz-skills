#!/usr/bin/env python3
"""Windows pktmon 直连网卡抓包并经 Fribbels 公开接口还原全量英雄与装备 JSON（兼容 TUN 代理、零 Npcap）。"""
from __future__ import annotations
from collections import defaultdict
import json, os, subprocess, sys, tempfile, time, urllib.request

DEFAULT_FRIBBELS_API = "https://krivpfvxi0.execute-api.us-west-2.amazonaws.com/dev/getItems"
STAT_MAP = {
    "att_rate": "AttackPercent", "max_hp_rate": "HealthPercent", "def_rate": "DefensePercent",
    "att": "Attack", "max_hp": "Health", "def": "Defense", "speed": "Speed",
    "res": "EffectResistancePercent", "cri": "CriticalHitChancePercent",
    "cri_dmg": "CriticalHitDamagePercent", "acc": "EffectivenessPercent", "coop": "DualAttackChancePercent",
}
FLAT_STATS = frozenset({"max_hp", "speed", "att", "def"})
RANK_MAP = ("Unknown", "Normal", "Good", "Rare", "Heroic", "Epic")
COUNT_BY_RANK = {"Normal": 5, "Good": 6, "Rare": 7, "Heroic": 8, "Epic": 9}
OFFSET_BY_RANK = {"Normal": 0, "Good": 1, "Rare": 2, "Heroic": 3, "Epic": 4}
GEAR_TYPE_MAP = {"weapon": "Weapon", "helm": "Helmet", "armor": "Armor", "neck": "Necklace", "ring": "Ring", "boot": "Boots"}
GEAR_LETTER_MAP = {"w": "Weapon", "h": "Helmet", "a": "Armor", "n": "Necklace", "r": "Ring", "b": "Boots"}
SET_MAP = {
    "set_acc": "HitSet", "set_att": "AttackSet", "set_coop": "UnitySet", "set_counter": "CounterSet",
    "set_cri_dmg": "DestructionSet", "set_cri": "CriticalSet", "set_def": "DefenseSet", "set_immune": "ImmunitySet",
    "set_max_hp": "HealthSet", "set_penetrate": "PenetrationSet", "set_rage": "RageSet", "set_res": "ResistSet",
    "set_revenge": "RevengeSet", "set_scar": "InjurySet", "set_speed": "SpeedSet", "set_vampire": "LifestealSet",
    "set_shield": "ProtectionSet", "set_torrent": "TorrentSet", "set_revenant": "ReversalSet", "set_riposte": "RiposteSet",
    "set_might": "FervorSet", "set_weak": "WeakeningSet",
}
_r10 = lambda v: round(v * 10) / 10


def _convert_item(raw: dict) -> dict:
    item, g, op = dict(raw), raw.get("g", 0), raw.get("op") or []
    rank = RANK_MAP[g] if isinstance(g, int) and 0 <= g < len(RANK_MAP) else "Unknown"
    base = str(item.get("code", "")).split("_")[0]
    if item.get("type"):
        gear = GEAR_TYPE_MAP.get(item["type"], item["type"])
    else:
        gear = GEAR_LETTER_MAP.get(base[-1], "Unknown") if base else "Unknown"
    enh_steps = min(max(len(op) - 1, 0), COUNT_BY_RANK[rank]) - OFFSET_BY_RANK[rank] if rank in COUNT_BY_RANK else 0
    if op:
        mv = item.get("mainStatValue", op[0][1] if len(op[0]) > 1 else 0) or 0
        main_obj = {
            "type": STAT_MAP.get(op[0][0], op[0][0]),
            "value": mv if op[0][0] in FLAT_STATS else _r10(mv * 100),
        }
    else:
        main_obj = {"type": "Unknown", "value": 0}
    item.update({
        "rank": rank,
        "set": SET_MAP.get(item.get("f"), item.get("f", "Unknown")),
        "gear": gear,
        "level": item.get("level") or 0,
        "name": item.get("name") or "Unknown",
        "enhance": max(enh_steps * 3, 0),
        "ingameId": item.get("id"),
        "ingameEquippedId": str(item.get("p", "")),
        "main": main_obj,
    })
    acc: dict[str, dict] = {}
    for entry in op[1:]:
        ot, ov, ann = entry[0], entry[1], (entry[2] if len(entry) > 2 else None)
        st, val = STAT_MAP.get(ot, ot), (ov if ot in FLAT_STATS else _r10(ov * 100))
        if st in acc:
            acc[st]["value"] = _r10(acc[st]["value"] + val)
            if ann == "c":
                acc[st]["modified"] = True
            elif ann != "u":
                acc[st]["rolls"] += 1
        else:
            acc[st] = {"value": val, "rolls": 1, "modified": ann == "c"}
    item["substats"] = [{"type": k, **v} for k, v in acc.items()]
    return item


def _load_scapy(fribbels_dir: str | None = None):
    fdir = fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "").strip()
    if fdir and os.path.isdir(py_dir := os.path.join(fdir, "data", "py")) and py_dir not in sys.path:
        sys.path.insert(0, py_dir)
    try:
        from scapy.all import IP, Raw, TCP, rdpcap
        return rdpcap, IP, TCP, Raw
    except ImportError:
        print("错误：未找到 scapy（pip install scapy 或设置 E7_FRIBBELS_DIR）。")
        raise SystemExit(2)


def decode_pcap_to_json(pcap_path: str, out_json: str, fribbels_dir: str | None = None, api_url: str | None = None) -> int:
    rdpcap, IP, TCP, Raw = _load_scapy(fribbels_dir)
    acks, seen = defaultdict(list), set()
    for p in rdpcap(pcap_path):
        raw = bytes(p)
        if len(raw) >= 20 and (raw[0] >> 4) == 4:
            ip = IP(raw)
        elif len(raw) >= 34 and raw[12:14] == b"\x08\x00" and (raw[14] >> 4) == 4:
            ip = IP(raw[14:])
        else:
            ip = None
        if ip is None or TCP not in ip or Raw not in ip[TCP] or not ip[TCP][Raw].load:
            continue
        if not ({ip[TCP].sport, ip[TCP].dport} & {3333, 5222}):
            continue
        payload = bytes(ip[TCP][Raw].load)
        if (h := payload.hex()) not in seen:
            seen.add(h)
            acks[ip[TCP].ack].append((ip[TCP].seq, payload))
    hex_chunks = [b"".join(d for _, d in sorted(bufs, key=lambda x: x[0])).hex() for bufs in acks.values()]
    print(f"匹配 TCP 3333/5222 流数: {len(hex_chunks)}，共 {sum(len(x) for x in hex_chunks) / 2000.0:.1f} KB")
    if not hex_chunks:
        print("错误：未捕获到 3333/5222 登录数据包。")
        return 3
    endpoint = api_url or os.environ.get("E7_FRIBBELS_API_URL", "").strip() or DEFAULT_FRIBBELS_API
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
    items = [_convert_item(x) for x in (res.get("data") or []) if x.get("f")]
    ul = res.get("units") or []
    units = [{**u, "stars": u.get("g"), "awaken": u.get("z")} for u in (max(ul, key=len) if ul else []) if u.get("name") and u.get("id")]
    os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"heroes": units, "items": items, "inventory": res.get("inventory") or {}}, f, ensure_ascii=False)
    print(f"解码成功！已保存: {out_json}（英雄 {len(units)} 名，装备 {len(items)} 件）")
    return 0


def run_capture(args) -> int:
    if args.list_nics:
        return subprocess.run(["pktmon", "comp", "list"], text=True).returncode
    if not (out_json := (args.out or os.environ.get("E7_EXPORT_JSON", "")).strip()):
        print("错误：请传 --out 或设 E7_EXPORT_JSON。")
        return 2
    if args.pcap:
        return decode_pcap_to_json(args.pcap, out_json, args.fribbels_dir, args.api_url)
    if not (comp_id := (args.comp_id or os.environ.get("E7_PKTMON_COMP_ID", "")).strip()):
        print("错误：未指定 pktmon 网卡组件 ID（传 --comp-id 或设 E7_PKTMON_COMP_ID）。")
        return 2
    with tempfile.TemporaryDirectory(prefix="e7_pktmon_") as td:
        etl, pcap = os.path.join(td, "e7_live.etl"), os.path.join(td, "e7_live.pcapng")
        subprocess.run(["pktmon", "stop"], capture_output=True)
        subprocess.run(["pktmon", "filter", "remove"], capture_output=True)
        start_cmd = [
            "pktmon", "start", "--capture", "--comp", str(comp_id),
            "--pkt-size", "0", "--file-name", etl, "--file-size", "256",
        ]
        if (r := subprocess.run(start_cmd)).returncode != 0:
            print("错误：启动 pktmon 失败（需管理员权限）。")
            return r.returncode
        if args.relaunch_adb:
            adb = args.adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
            ser = args.serial or os.environ.get("E7_ADB_SERIAL", "").strip()
            pkg = args.package or os.environ.get("E7_PACKAGE_NAME", "").strip() or "com.stove.epic7.google"
            base = [adb] + (["-s", ser] if ser else [])
            subprocess.run(base + ["shell", "am", "force-stop", pkg], capture_output=True)
            time.sleep(1)
            launch_cmd = base + ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"]
            subprocess.run(launch_cmd, capture_output=True)
            time.sleep(args.boot_wait)
            subprocess.run(base + ["shell", "input", "tap", "640", "360"], capture_output=True)
            time.sleep(args.lobby_wait)
        else:
            print(f"pktmon 监听中：请在 {args.manual_wait}s 内重登进大厅...")
            time.sleep(args.manual_wait)
        subprocess.run(["pktmon", "stop"], check=False)
        subprocess.run(["pktmon", "etl2pcap", etl, "--out", pcap], check=True)
        return decode_pcap_to_json(pcap, out_json, args.fribbels_dir, args.api_url)
