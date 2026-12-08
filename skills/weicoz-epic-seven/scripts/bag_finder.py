#!/usr/bin/env python3
"""《第七史诗》1280x720 背包内置筛选、详细视图 4x4 网格几何与 8 大属性图标模板匹配（零硬编码）。"""
from __future__ import annotations

import json
import math
import os
import struct
import sys
import time
import zlib
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import gear_eval as ge

DEFAULT_ICON_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "references", "stat_icons")
STAT_ICON_NAMES = (
    "Attack", "Health", "Defense", "Speed",
    "CritChance", "CritDamage", "Effectiveness", "EffectResistance",
)

FILTER_COORDS: dict[str, Any] = {
    "filter_btn": (911, 108),
    "view": {"basic": (348, 218), "score": (479, 219), "detail": (609, 218)},
    "set_btn": (371, 328), "main_stat_btn": (371, 421), "substat_btn": (373, 561),
    "hide_equipped": (384, 624), "hide_max": (392, 670),
}

SET_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (719, 166), "AttackSet": (767, 218), "DefenseSet": (1067, 218),
    "HealthSet": (776, 272), "SpeedSet": (1067, 270), "CriticalSet": (767, 324),
    "DestructionSet": (1067, 324), "HitSet": (767, 377), "ResistSet": (1067, 377),
    "LifestealSet": (767, 430), "CounterSet": (1068, 430), "UnitySet": (766, 483),
    "ImmunitySet": (1067, 484), "RageSet": (768, 536), "PenetrationSet": (1068, 536),
    "RevengeSet": (751, 589), "InjurySet": (1068, 590), "ProtectionSet": (748, 640),
    "TorrentSet": (1048, 640),
}

STAT_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (720, 384), "HealthPercent": (1084, 385), "Attack": (754, 435),
    "Speed": (1059, 436), "Defense": (755, 485), "CriticalHitChancePercent": (1057, 485),
    "Health": (769, 535), "CriticalHitDamagePercent": (1068, 535), "AttackPercent": (780, 585),
    "EffectivenessPercent": (1067, 585), "DefensePercent": (780, 636), "EffectResistancePercent": (1069, 635),
}

DETAIL_GRID: dict[str, Any] = {
    "cols": 4, "rows": 4, "dx": 171, "icon_size": (17, 17), "value_x_offset": 14,
    "card_x": (189, 360, 531, 702), "sub_icon_x": (250, 421, 592, 763),
    "row_y": (
        {"main": 168, "subs": (192, 213, 234, 255), "score": 249},
        {"main": 297, "subs": (321, 342, 362, 383), "score": 378},
        {"main": 425, "subs": (450, 471, 491, 511), "score": 506},
        {"main": 555, "subs": (579, 600, 620, 640), "score": 635},
    ),
}

_SET_ALIASES = {
    "全部": "All", "攻击套装": "AttackSet", "攻击套": "AttackSet", "防御套装": "DefenseSet",
    "防御套": "DefenseSet", "生命值套装": "HealthSet", "生命套": "HealthSet", "速度套装": "SpeedSet",
    "速度套": "SpeedSet", "暴击套装": "CriticalSet", "暴击套": "CriticalSet", "破灭套装": "DestructionSet",
    "毁灭套": "DestructionSet", "命中套装": "HitSet", "命中套": "HitSet", "抵抗套装": "ResistSet",
    "抗性套": "ResistSet", "吸血套装": "LifestealSet", "吸血套": "LifestealSet", "反击套装": "CounterSet",
    "反击套": "CounterSet", "夹攻套装": "UnitySet", "夹攻套": "UnitySet", "免疫套装": "ImmunitySet",
    "免疫套": "ImmunitySet", "愤怒套装": "RageSet", "愤怒套": "RageSet", "穿透套装": "PenetrationSet",
    "穿透套": "PenetrationSet", "复仇套装": "RevengeSet", "复仇套": "RevengeSet", "伤口套装": "InjurySet",
    "伤痕套": "InjurySet", "守护套装": "ProtectionSet", "守护套": "ProtectionSet", "激流套装": "TorrentSet",
    "激流套": "TorrentSet",
}

_STAT_ALIASES = {
    "全部": "All", "速度": "Speed", "速": "Speed", "攻击%": "AttackPercent", "攻%": "AttackPercent",
    "固定攻": "Attack", "攻击力": "Attack", "生命%": "HealthPercent", "血%": "HealthPercent",
    "固定血": "Health", "生命值": "Health", "防御%": "DefensePercent", "防%": "DefensePercent",
    "固定防": "Defense", "防御力": "Defense", "暴击率%": "CriticalHitChancePercent",
    "暴击率": "CriticalHitChancePercent", "暴击伤害%": "CriticalHitDamagePercent",
    "暴伤%": "CriticalHitDamagePercent", "效果命中%": "EffectivenessPercent",
    "效果命中": "EffectivenessPercent", "效果抗性%": "EffectResistancePercent",
    "效果抗性": "EffectResistancePercent",
}

_FIXED_ICON_MAP = {
    "Speed": "Speed", "CritChance": "CriticalHitChancePercent", "CritDamage": "CriticalHitDamagePercent",
    "Effectiveness": "EffectivenessPercent", "EffectResistance": "EffectResistancePercent",
}
_PCT_ICON_BASES = frozenset({"Attack", "Health", "Defense"})


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def decode_png_gray(path: str) -> list[list[int]]:
    """纯标准库 PNG 灰度解码（支持 8-bit 灰度/RGB/LA/RGBA 及全部 5 种行滤波）。"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"非有效 PNG 文件: {path}")
    pos, w, h, bit_d, ctype, idat = 8, 0, 0, 0, 0, bytearray()
    while pos + 8 <= len(raw):
        clen = struct.unpack("!I", raw[pos:pos + 4])[0]
        tag, chunk = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + clen]
        pos += 12 + clen
        if tag == b"IHDR":
            w, h, bit_d, ctype = struct.unpack("!IIBB", chunk[:10])
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    if bit_d != 8 or ctype not in (0, 2, 4, 6) or w <= 0 or h <= 0:
        raise ValueError(f"不支持的 PNG 格式 ({w}x{h}, depth={bit_d}, type={ctype}): {path}")
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    data, stride = zlib.decompress(bytes(idat)), w * bpp
    prev, rows, idx = bytearray(stride), [], 0
    for _ in range(h):
        ftype = data[idx]
        cur = bytearray(data[idx + 1:idx + 1 + stride])
        idx += 1 + stride
        if ftype == 1:
            for x in range(bpp, stride):
                cur[x] = (cur[x] + cur[x - bpp]) & 0xFF
        elif ftype == 2:
            for x in range(stride):
                cur[x] = (cur[x] + prev[x]) & 0xFF
        elif ftype == 3:
            for x in range(stride):
                cur[x] = (cur[x] + (((cur[x - bpp] if x >= bpp else 0) + prev[x]) >> 1)) & 0xFF
        elif ftype == 4:
            for x in range(stride):
                a = cur[x - bpp] if x >= bpp else 0
                c = prev[x - bpp] if x >= bpp else 0
                cur[x] = (cur[x] + _paeth(a, prev[x], c)) & 0xFF
        elif ftype != 0:
            raise ValueError(f"未知 PNG 行滤波类型 {ftype}: {path}")
        if ctype == 0:
            rows.append(list(cur))
        elif ctype == 4:
            rows.append([cur[x] for x in range(0, stride, 2)])
        else:
            rows.append([
                int(round(0.299 * cur[x] + 0.587 * cur[x + 1] + 0.114 * cur[x + 2]))
                for x in range(0, stride, bpp)
            ])
        prev = cur
    return rows


def load_stat_icons(icon_dir: str | None = None) -> dict[str, Any]:
    """加载 8 张 17x17 官方属性灰度模板（默认读取同 Skill 的 references/stat_icons/）。"""
    base = (icon_dir or "").strip() or DEFAULT_ICON_DIR
    if not os.path.isdir(base):
        raise FileNotFoundError(f"未找到属性图标模板目录: {base}")
    templates: dict[str, Any] = {}
    for name in STAT_ICON_NAMES:
        p = os.path.join(base, f"{name}.png")
        if not os.path.isfile(p):
            raise FileNotFoundError(f"缺少属性图标模板: {p}")
        templates[name] = decode_png_gray(p)
    return templates


def _to_gray_2d(img: Any) -> list[list[float]]:
    if hasattr(img, "tolist"):
        img = img.tolist()
    if not img or not img[0]:
        return []
    if isinstance(img[0][0], (list, tuple)):
        return [[0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2] for px in row] for row in img]
    return [[float(v) for v in row] for row in img]


def _zncc_max(roi: list[list[float]], tpl: list[list[float]]) -> float:
    rh, rw = len(roi), len(roi[0]) if roi else 0
    th, tw = len(tpl), len(tpl[0]) if tpl else 0
    if rh < th or rw < tw or th == 0 or tw == 0:
        return 0.0
    n, t_flat = th * tw, [v for row in tpl for v in row]
    t_mean = sum(t_flat) / n
    t_zero = [v - t_mean for v in t_flat]
    t_norm = math.sqrt(sum(v * v for v in t_zero))
    if t_norm <= 1e-9:
        return 0.0
    best = -1.0
    for dy in range(rh - th + 1):
        for dx in range(rw - tw + 1):
            p_flat = [roi[dy + y][dx + x] for y in range(th) for x in range(tw)]
            p_mean = sum(p_flat) / n
            dot = p_ss = 0.0
            for pv, tv in zip(p_flat, t_zero):
                dz = pv - p_mean
                dot += dz * tv
                p_ss += dz * dz
            sc = 0.0 if p_ss <= 1e-9 else dot / (t_norm * math.sqrt(p_ss))
            if sc > best:
                best = sc
    return best if best > -1.0 else 0.0


def _match_score_accel(roi_gray: Any, tpl: Any) -> float | None:
    try:
        import numpy as np
    except ImportError:
        return None
    r_arr = np.asarray(roi_gray, dtype=np.float32)
    t_arr = np.asarray(tpl, dtype=np.float32)
    if r_arr.ndim == 3:
        r_arr = 0.299 * r_arr[..., 0] + 0.587 * r_arr[..., 1] + 0.114 * r_arr[..., 2]
    if r_arr.ndim != 2 or t_arr.ndim != 2:
        return 0.0
    if r_arr.shape[0] < t_arr.shape[0] or r_arr.shape[1] < t_arr.shape[1]:
        return 0.0
    if float(np.std(r_arr)) <= 1e-6 or float(np.std(t_arr)) <= 1e-6:
        return 0.0
    try:
        import cv2
        val = float(cv2.matchTemplate(r_arr, t_arr, cv2.TM_CCOEFF_NORMED).max())
        return 0.0 if (math.isnan(val) or math.isinf(val)) else val
    except ImportError:
        th, tw = t_arr.shape
        t0 = t_arr - float(t_arr.mean())
        t_norm = float(np.linalg.norm(t0))
        best = -1.0
        for dy in range(r_arr.shape[0] - th + 1):
            for dx in range(r_arr.shape[1] - tw + 1):
                patch = r_arr[dy:dy + th, dx:dx + tw]
                p0 = patch - float(patch.mean())
                p_norm = float(np.linalg.norm(p0))
                sc = 0.0 if p_norm <= 1e-6 else float(np.sum(p0 * t0) / (t_norm * p_norm))
                if sc > best:
                    best = sc
        return best if best > -1.0 else 0.0


def match_stat_icon(
    roi_gray: Any,
    templates: dict[str, Any],
    min_score: float = 0.85,
    min_margin: float = 0.15,
) -> tuple[str, float, float]:
    """匹配 17x17 副词条图标；优先 OpenCV/NumPy，缺失时回退纯标准库 ZNCC，不达阈值一律 Fail-Closed 返回 UNKNOWN。"""
    if not templates:
        return "UNKNOWN", 0.0, 0.0
    scores: list[tuple[float, str]] = []
    roi_2d: list[list[float]] | None = None
    for name, tpl in templates.items():
        sc = _match_score_accel(roi_gray, tpl)
        if sc is None:
            if roi_2d is None:
                roi_2d = _to_gray_2d(roi_gray)
            sc = _zncc_max(roi_2d, _to_gray_2d(tpl))
        scores.append((sc, name))
    scores.sort(reverse=True)
    top_score, top_name = scores[0]
    margin = top_score - (scores[1][0] if len(scores) > 1 else 0.0)
    if top_score < min_score or margin < min_margin:
        return "UNKNOWN", round(top_score, 4), round(margin, 4)
    return top_name, round(top_score, 4), round(margin, 4)


def resolve_stat_type(icon_base: str, value_text: str) -> str:
    """结合右侧数值文本的 '%' 后缀区分百分比与固定值，映射为标准属性键；未知返回 UNKNOWN。"""
    base = (icon_base or "").strip()
    if base in _PCT_ICON_BASES:
        text = str(value_text or "")
        return f"{base}Percent" if ("%" in text or "％" in text) else base
    return _FIXED_ICON_MAP.get(base, "UNKNOWN")


def _resolve_key(raw: str, table: dict[str, tuple[int, int]], aliases: dict[str, str], label: str) -> str:
    token = raw.strip()
    if token in table:
        return token
    if token in aliases:
        return aliases[token]
    low = token.lower()
    for k in table:
        if k.lower() == low:
            return k
    raise ValueError(f"不支持的{label}筛选项: '{raw}'")


def build_filter_tap_plan(
    set_name: str | None = None,
    main_stat: str | None = None,
    substat: str | None = None,
    view: str = "detail",
    hide_equipped: bool = False,
    hide_max: bool = False,
) -> list[dict[str, Any]]:
    """生成确定性背包筛选点击计划（1280x720 国际服简中）。"""
    view_key = (view or "detail").strip().lower()
    if view_key not in FILTER_COORDS["view"]:
        raise ValueError(f"不支持的显示视图: '{view}'（仅支持 basic / score / detail）")
    plan: list[dict[str, Any]] = [
        {"step": "open_filter", "xy": FILTER_COORDS["filter_btn"], "wait_s": 0.6},
        {"step": f"view:{view_key}", "xy": FILTER_COORDS["view"][view_key], "wait_s": 0.4},
    ]
    if set_name and set_name.strip():
        ck = _resolve_key(set_name, SET_FILTER_COORDS, _SET_ALIASES, "套装")
        plan.append({"step": "open_set_panel", "xy": FILTER_COORDS["set_btn"], "wait_s": 0.5})
        plan.append({"step": f"set:{ck}", "xy": SET_FILTER_COORDS[ck], "wait_s": 0.4})
    if main_stat and main_stat.strip():
        ck = _resolve_key(main_stat, STAT_FILTER_COORDS, _STAT_ALIASES, "主能力值")
        plan.append({"step": "open_main_panel", "xy": FILTER_COORDS["main_stat_btn"], "wait_s": 0.5})
        plan.append({"step": f"main:{ck}", "xy": STAT_FILTER_COORDS[ck], "wait_s": 0.4})
    if substat and substat.strip():
        ck = _resolve_key(substat, STAT_FILTER_COORDS, _STAT_ALIASES, "副能力值")
        plan.append({"step": "open_sub_panel", "xy": FILTER_COORDS["substat_btn"], "wait_s": 0.5})
        plan.append({"step": f"sub:{ck}", "xy": STAT_FILTER_COORDS[ck], "wait_s": 0.4})
    if hide_equipped:
        plan.append({"step": "toggle_hide_equipped", "xy": FILTER_COORDS["hide_equipped"], "wait_s": 0.4})
    if hide_max:
        plan.append({"step": "toggle_hide_max", "xy": FILTER_COORDS["hide_max"], "wait_s": 0.4})
    plan.append({"step": "close_filter", "xy": FILTER_COORDS["filter_btn"], "wait_s": 0.6})
    return plan


def apply_bag_filter(
    set_name: str | None = None,
    main_stat: str | None = None,
    substat: str | None = None,
    view: str = "detail",
    hide_equipped: bool = False,
    hide_max: bool = False,
    *,
    adb: str = "",
    serial: str = "",
    out_dir: str = "",
    dry_run: bool = True,
) -> dict[str, Any]:
    """按计划执行背包筛选并截屏；默认 dry_run=True 仅输出点击计划不真点。"""
    plan = build_filter_tap_plan(
        set_name=set_name, main_stat=main_stat, substat=substat,
        view=view, hide_equipped=hide_equipped, hide_max=hide_max,
    )
    if dry_run:
        return {"mode": "dry-run", "view": view, "plan": plan, "screenshot": ""}
    adb_bin = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
    ser = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
    if not ser:
        raise RuntimeError("未指定 ADB 设备序列号（传 --serial 或设 E7_ADB_SERIAL）。")
    if not ac._is_game_in_foreground(ac._run_adb(adb_bin, ser, "shell", "dumpsys", "window")):
        raise RuntimeError("前台焦点非《第七史诗》，已中止。")
    ok, res_str = ac._verify_resolution_1280x720(adb_bin, ser)
    if not ok:
        raise RuntimeError(f"分辨率为 {res_str}，非 1280x720，已中止。")
    for item in plan:
        ac._tap(adb_bin, ser, item["xy"], item["wait_s"])
    save_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
    os.makedirs(save_dir, exist_ok=True)
    shot = os.path.join(save_dir, f"bag_find_{time.strftime('%Y%m%d-%H%M%S')}.png")
    shot_path, backend = ac.capture_screen(adb_bin, ser, shot)
    return {
        "mode": "execute", "view": view, "plan": plan,
        "screenshot": shot_path, "capture_backend": backend,
    }


def run_find_bag(args) -> int:
    """e7_cli.py find-bag 子命令入口（默认 --dry-run，显式 --execute 才真点）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    try:
        res = apply_bag_filter(
            set_name=getattr(args, "set_name", None), main_stat=getattr(args, "main_stat", None),
            substat=getattr(args, "substat", None), view=getattr(args, "view", "detail"),
            hide_equipped=bool(getattr(args, "hide_equipped", False)),
            hide_max=bool(getattr(args, "hide_max", False)),
            adb=getattr(args, "adb", ""), serial=getattr(args, "serial", ""),
            out_dir=getattr(args, "out_dir", ""), dry_run=dry_run,
        )
    except (ValueError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    if getattr(args, "json_out", False):
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    print(f"=== 背包内置筛选与详细视图导航 [{res['mode'].upper()}] (view={res['view']}) ===")
    for i, step in enumerate(res["plan"], 1):
        x, y = step["xy"]
        print(f"  {i:2d}. {step['step']:24s} -> ({x}, {y}) [wait {step['wait_s']:.1f}s]")
    if res.get("screenshot"):
        print(f"已截屏 ({res.get('capture_backend', '')}): {res['screenshot']}")
    else:
        print("提示：当前为 --dry-run 预演模式，未向模拟器发送点击；加 --execute 执行实机筛选。")
    return 0
