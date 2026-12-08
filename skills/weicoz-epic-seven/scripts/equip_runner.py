#!/usr/bin/env python3
"""《第七史诗》1280x720 国际服简中全自动换装确定性状态机（英雄内置筛选 + 管理装备六重筛选 + 三重零风险硬门禁）。"""
from __future__ import annotations

import difflib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Callable, Iterable, Protocol

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import batch_enhancer as be
import gear_eval as ge
import reforge_runner as rf
import regear_report as rr

EQUIP_SCHEMA_VERSION: str = "1.1"
CHECKPOINT_SCHEMA_VERSION: str = "1.0"
CONFIRM_BUTTON_REQUIRED_KEYWORD: str = "更换装备"
CONFIRM_BUTTON_FORBIDDEN_KEYWORDS: tuple[str, ...] = ("出售", "萃取", "删除", "天空石")
MAX_HERO_LIST_SWIPES: int = 3
MAX_GRID_PAGES: int = 3
MAX_GRID_CELLS: int = 30
HERO_LIST_PROBE_YS: tuple[int, ...] = (263, 325, 387, 447, 507, 567, 145, 204)
HERO_LIST_PROBE_X: int = 1100
HERO_LIST_PROBE_Y_OFFSET: int = 10
HERO_LIST_PROBE_TOLERANCE_PX: int = 22

# 1280x720 国际服简中英雄页内置筛选抽屉实机标定坐标（Savior Adin 端到端金丝雀验证）
HERO_FILTER_COORDS: dict[str, Any] = {
    "drawer_btn": (1148, 92),
    "attribute_y": 201,
    "attributes": {
        "all": (472, 201),
        "fire": (542, 201),
        "ice": (609, 201),
        "wind": (676, 201),
        "light": (743, 201),
        "dark": (811, 201),
    },
    "class_y": 296,
    "classes": {
        "all": (471, 296),
        "warrior": (542, 296),
        "knight": (609, 296),
        "assassin": (676, 296),
        "ranger": (743, 296),
        "mage": (811, 296),
        "manauser": (878, 296),
    },
    "grade_y": 390,
    "grades": {
        "all": (472, 390),
        "6": (542, 390),
        "5": (609, 390),
        "4": (676, 390),
        "3": (743, 390),
    },
    "hero_list_roi": (970, 120, 1265, 635),
    "hero_list_rows": (
        ((970, 120, 1265, 180), (1100, 155)),
        ((970, 180, 1265, 240), (1100, 214)),
        ((970, 240, 1265, 300), (1100, 273)),
        ((970, 300, 1265, 362), (1100, 335)),
        ((970, 362, 1265, 422), (1100, 397)),
        ((970, 422, 1265, 482), (1100, 457)),
        ((970, 482, 1265, 542), (1100, 517)),
        ((970, 542, 1265, 635), (1100, 577)),
    ),
    "hero_list_probe_ys": HERO_LIST_PROBE_YS,
    "hero_list_probe_x": HERO_LIST_PROBE_X,
    "hero_list_probe_y_offset": HERO_LIST_PROBE_Y_OFFSET,
    "hero_list_probe_tolerance_px": HERO_LIST_PROBE_TOLERANCE_PX,
    "hero_list_swipe_down": (1110, 580, 1110, 220, 350),
    "hero_title_roi": (55, 12, 360, 58),
    "equipment_tab": (42, 172),
    "manage_equip_btn": (575, 638),
}

# 1280x720 管理装备页套装多选弹层坐标（切换部位不重置套装，必先点 All 再选目标，最后点安全顶栏关闭）
EQUIP_SET_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (179, 166),
    "AttackSet": (227, 218),
    "DefenseSet": (527, 218),
    "HealthSet": (238, 272),
    "SpeedSet": (528, 272),
    "CriticalSet": (228, 325),
    "DestructionSet": (526, 323),
    "HitSet": (227, 377),
    "ResistSet": (527, 377),
    "LifestealSet": (227, 430),
    "CounterSet": (527, 430),
    "UnitySet": (227, 484),
    "ImmunitySet": (528, 484),
    "RageSet": (228, 536),
    "PenetrationSet": (527, 536),
    "RevengeSet": (227, 590),
    "InjurySet": (528, 590),
    "ProtectionSet": (208, 640),
    "TorrentSet": (528, 640),
}

# 1280x720 管理装备页主/副属性筛选弹层坐标（实机验证不自动关闭，每次选中后必点安全空白区 (450,100) 关闭）
EQUIP_STAT_FILTER_COORDS: dict[str, tuple[int, int]] = {
    "All": (697, 269),
    "HealthPercent": (1042, 269),
    "Attack": (710, 318),
    "Speed": (1005, 316),
    "Defense": (711, 366),
    "CriticalHitChancePercent": (1018, 365),
    "Health": (711, 413),
    "CriticalHitDamagePercent": (1029, 414),
    "AttackPercent": (734, 462),
    "EffectivenessPercent": (1010, 460),
    "DefensePercent": (735, 509),
    "EffectResistancePercent": (1028, 509),
}

# 1280x720 管理装备页六重同屏筛选、5x3 网格与三重门禁实机标定坐标
EQUIP_COORDS: dict[str, Any] = {
    "slot_tabs": {
        "Weapon": (762, 104),
        "Helmet": (822, 104),
        "Armor": (882, 104),
        "Necklace": (942, 104),
        "Ring": (1002, 104),
        "Boots": (1062, 104),
    },
    "sort_dropdown": (1160, 104),
    "sort_by_score": (1017, 392),
    "filter_btns": {
        "set": (795, 166),
        "main": (795, 213),
        "sub1": (995, 166),
        "sub2": (995, 213),
        "sub3": (1165, 166),
        "sub4": (1165, 213),
    },
    "filter_popup_close_safe": (450, 100),
    "set_popup_close_safe": (450, 100),
    "grid_xs": (780, 882, 984, 1086, 1188),
    "grid_ys": (310, 445, 580),
    "grid_swipe_down": (984, 580, 984, 310, 350),
    "gear_card_roi": (20, 215, 365, 560),
    "substat_rescan_roi": (220, 295, 360, 445),
    "reset_btn": (415, 670),
    "change_gear_btn": (1136, 670),
    "confirm_btn_roi": (660, 495, 880, 565),
    "cancel_btn": (532, 528),
    "confirm_btn": (769, 529),
    "gold_roi": (680, 10, 960, 55),
    "exit_manage_btn": (28, 35),
}

# 官方简中游戏内左侧装备详情卡可能出现的套装全称与简称别名
SET_CARD_ZH_ALIASES: dict[str, tuple[str, ...]] = {
    "AttackSet": ("攻击套装", "攻击套"),
    "DefenseSet": ("防御套装", "防御套"),
    "HealthSet": ("生命值套装", "生命套装", "生命套"),
    "SpeedSet": ("速度套装", "速度套"),
    "CriticalSet": ("暴击套装", "暴击套"),
    "DestructionSet": ("破灭套装", "毁灭套装", "毁灭套"),
    "HitSet": ("命中套装", "命中套"),
    "ResistSet": ("抵抗套装", "抗性套装", "抗性套"),
    "LifestealSet": ("吸血套装", "吸血套"),
    "CounterSet": ("反击套装", "反击套"),
    "UnitySet": ("夹攻套装", "夹攻套"),
    "ImmunitySet": ("免疫套装", "免疫套"),
    "RageSet": ("愤怒套装", "愤怒套"),
    "PenetrationSet": ("穿透套装", "穿透套"),
    "RevengeSet": ("复仇套装", "复仇套"),
    "InjurySet": ("伤口套装", "伤痕套装", "伤痕套"),
    "ProtectionSet": ("守护套装", "守护套"),
    "TorrentSet": ("激流套装", "激流套"),
    "ReversalSet": ("逆转套装", "逆转套", "反转套装"),
    "RiposteSet": ("反制套装", "反制套", "回击套装"),
    "FervorSet": ("全力套装", "全力套", "狂热套装", "狂热套"),
    "WeakeningSet": ("弱化套装", "弱化套"),
    "WarfareSet": ("交战套装", "交战套"),
    "PursuitSet": ("追击套装", "追击套"),
}

_ATTRIBUTE_ALIASES: dict[str, str] = {
    "fire": "fire",
    "flame": "fire",
    "火": "fire",
    "火系": "fire",
    "ice": "ice",
    "water": "ice",
    "frost": "ice",
    "水": "ice",
    "水系": "ice",
    "冰": "ice",
    "wind": "wind",
    "earth": "wind",
    "nature": "wind",
    "木": "wind",
    "木系": "wind",
    "自然": "wind",
    "light": "light",
    "光": "light",
    "光系": "light",
    "光明": "light",
    "dark": "dark",
    "暗": "dark",
    "暗系": "dark",
    "黑暗": "dark",
}

_CLASS_ALIASES: dict[str, str] = {
    "warrior": "warrior",
    "战士": "warrior",
    "knight": "knight",
    "骑士": "knight",
    "assassin": "assassin",
    "thief": "assassin",
    "盗贼": "assassin",
    "刺客": "assassin",
    "ranger": "ranger",
    "射手": "ranger",
    "mage": "mage",
    "魔导师": "mage",
    "法师": "mage",
    "manauser": "manauser",
    "soulweaver": "manauser",
    "soul_weaver": "manauser",
    "soul-weaver": "manauser",
    "精灵师": "manauser",
}

_EXTRA_HERO_ZH: dict[str, str] = {
    "Savior Adin": "救援者艾庭",
    "Adin": "艾庭",
}

_VALUE_TOKEN_RE = re.compile(r"\d+(?:,\d+)*(?:[%％])?")


class EquipSafetyError(RuntimeError):
    """自动换装硬门禁 Fail-Closed 熔断异常。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def _atomic_write_json(path: str, payload: Any) -> str:
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".equip_tmp_", suffix=".json", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, abs_path)
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    return abs_path


def _norm_key(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip()).lower()


def _clean_ocr_text(text: str) -> str:
    return re.sub(r"[\s·•・\-_|:：,，.。/\\()（）\[\]【】]+", "", str(text or "")).strip()


def _normalize_attribute(raw: Any) -> str | None:
    tok = _norm_key(raw)
    if not tok:
        return None
    return _ATTRIBUTE_ALIASES.get(tok)


def _normalize_class(raw: Any) -> str | None:
    tok = _norm_key(raw).replace(" ", "")
    if not tok:
        return None
    return _CLASS_ALIASES.get(tok)


def _normalize_grade(raw: Any) -> str | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        n = int(str(raw).strip().rstrip("★*星"))
    except (TypeError, ValueError):
        return None
    return str(n) if n in (3, 4, 5, 6) else None


def _parse_wave_filter(raw: str | Iterable[Any] | None) -> set[int]:
    if raw is None:
        return set()
    tokens: list[str]
    if isinstance(raw, str):
        if not raw.strip():
            return set()
        tokens = [t.strip() for t in re.split(r"[,;，；\s]+", raw) if t.strip()]
    else:
        tokens = [str(x).strip() for x in raw if str(x).strip()]
    out: set[int] = set()
    for tok in tokens:
        m = re.search(r"\d+", tok)
        if m:
            out.add(int(m.group(0)))
    return out


def load_herodata_index(herodata: dict[str, Any] | list[Any] | str | None) -> dict[str, dict[str, Any]]:
    """加载并索引 Fribbels herodata.json（支持路径、字典或列表格式）。"""
    data: Any = herodata
    if isinstance(herodata, str):
        path = herodata.strip()
        if not path:
            return {}
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    idx: dict[str, dict[str, Any]] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if not isinstance(v, dict):
                continue
            entry = dict(v)
            entry.setdefault("name", k)
            for key_cand in (k, entry.get("name"), entry.get("code"), entry.get("id")):
                nk = _norm_key(key_cand)
                if nk:
                    idx[nk] = entry
    elif isinstance(data, list):
        for v in data:
            if not isinstance(v, dict):
                continue
            for key_cand in (v.get("name"), v.get("code"), v.get("id")):
                nk = _norm_key(key_cand)
                if nk:
                    idx[nk] = v
    return idx


def load_locale_zh_map(
    locale_zh: dict[str, Any] | str | None = None,
    fribbels_dir: str = "",
) -> dict[str, str]:
    """加载官方简体中文英雄译名表，合并 Fribbels 元数据与内置兜底译名。"""
    merged: dict[str, str] = {}
    merged.update(rr._BUILTIN_HERO_ZH)
    merged.update(_EXTRA_HERO_ZH)
    if fribbels_dir:
        try:
            _, meta_zh = ge.load_fribbels_meta(fribbels_dir)
            if isinstance(meta_zh, dict):
                for k, v in meta_zh.items():
                    if k and v:
                        merged[str(k)] = str(v)
        except Exception:
            pass
    raw_map: Any = locale_zh
    if isinstance(locale_zh, str):
        path = locale_zh.strip()
        if path:
            with open(path, "r", encoding="utf-8") as f:
                raw_map = json.load(f)
        else:
            raw_map = None
    if isinstance(raw_map, dict):
        src = raw_map.get("heroes") if isinstance(raw_map.get("heroes"), dict) else raw_map
        for k, v in src.items():
            if isinstance(v, str) and v.strip():
                merged[str(k)] = v.strip()
            elif isinstance(v, dict):
                zh = str(v.get("name") or v.get("zh") or v.get("zh_name") or "").strip()
                if zh:
                    merged[str(k)] = zh
    return merged


def _resolve_hero_zh_name(hero: dict[str, Any], zh_map: dict[str, str]) -> str:
    for field in ("name_zh", "zh_name", "display_name"):
        val = str(hero.get(field) or "").strip()
        if val:
            return val
    name = str(hero.get("name") or "").strip()
    if name in zh_map:
        return zh_map[name]
    low = _norm_key(name)
    for k, v in zh_map.items():
        if _norm_key(k) == low:
            return v
    return rr._resolve_hero_zh(hero, zh_map=zh_map)


def _extract_hero_wave_map(plan_data: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    hw = plan_data.get("hero_waves")
    if isinstance(hw, dict):
        for k, v in hw.items():
            m = re.search(r"\d+", str(v))
            if m:
                out[_norm_key(k)] = int(m.group(0))
    waves = plan_data.get("waves")
    if isinstance(waves, list):
        for w_cfg in waves:
            if not isinstance(w_cfg, dict):
                continue
            m = re.search(r"\d+", str(w_cfg.get("wave", "")))
            if not m:
                continue
            wn = int(m.group(0))
            for h in w_cfg.get("heroes") or ():
                hname = h.get("name") if isinstance(h, dict) else str(h)
                nk = _norm_key(hname)
                if nk:
                    out[nk] = wn
    return out


def _infer_hero_grade(
    plan_hero: dict[str, Any],
    base_hero: dict[str, Any] | None,
    raw_hero: dict[str, Any] | None,
) -> str | None:
    for src in (plan_hero, base_hero, raw_hero):
        if not isinstance(src, dict):
            continue
        for key in ("grade", "stars", "star"):
            g = _normalize_grade(src.get(key))
            if g is not None:
                return g
        lv = src.get("level")
        if isinstance(lv, (int, float)) and not isinstance(lv, bool) and lv > 50:
            return "6"
    return None


def _safe_num(val: Any) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def order_substats_for_sub1(
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """按账号全量非保管箱同桶统计优化副属性顺序，选严格落后数最少的词条作 sub1（并列优先 Speed，再按数值降序）。"""
    valid_subs: list[dict[str, Any]] = []
    for sub in item.get("substats") or ():
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type") or "").strip()
        if not st:
            continue
        valid_subs.append({"type": st, "value": sub.get("value"), "modified": bool(sub.get("modified", False))})
    if len(valid_subs) <= 1:
        return valid_subs

    gear = str(item.get("gear") or item.get("slot") or "").strip()
    set_name = str(item.get("set") or "").strip()
    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or item.get("main_type") or "").strip()
    sub_types = frozenset(s["type"] for s in valid_subs)

    bucket_peers: list[dict[str, float]] = []
    for it in inventory_items or ():
        if not isinstance(it, dict) or ge.is_in_storage(it):
            continue
        it_gear = str(it.get("gear") or it.get("slot") or "").strip()
        if it_gear != gear:
            continue
        if str(it.get("set") or "").strip() != set_name:
            continue
        it_main = it.get("main") if isinstance(it.get("main"), dict) else {}
        it_main_type = str(it_main.get("type") or it.get("main_type") or "").strip()
        if it_main_type != main_type:
            continue
        peer_map: dict[str, float] = {}
        for ps in it.get("substats") or ():
            if isinstance(ps, dict):
                pst = str(ps.get("type") or "").strip()
                if pst:
                    peer_map[pst] = _safe_num(ps.get("value"))
        if frozenset(peer_map.keys()) != sub_types:
            continue
        bucket_peers.append(peer_map)

    ranked: list[tuple[tuple[int, int, float, int], dict[str, Any]]] = []
    for idx, sub in enumerate(valid_subs):
        st = sub["type"]
        val = _safe_num(sub.get("value"))
        strictly_ahead = sum(1 for pm in bucket_peers if pm.get(st, float("-inf")) > val)
        key = (strictly_ahead, 0 if st == "Speed" else 1, -val, idx)
        ranked.append((key, sub))
    ranked.sort(key=lambda pair: pair[0])
    return [sub for _, sub in ranked]


def _normalize_target_item(
    slot: str,
    item: dict[str, Any],
    inventory_items: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    main = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main.get("type") or item.get("main_type") or "").strip()
    main_val = main.get("value", item.get("main_value"))
    item_with_slot = dict(item)
    item_with_slot.setdefault("gear", slot)
    subs_out = order_substats_for_sub1(item_with_slot, inventory_items=inventory_items)
    return {
        "slot": slot,
        "id": str(item.get("id") or ""),
        "set": str(item.get("set") or "").strip(),
        "level": int(item.get("level") or 0),
        "enhance": int(item.get("enhance") or 0),
        "main": {"type": main_type, "value": main_val},
        "substats": subs_out,
    }


def build_equip_plan(
    base_data: dict[str, Any],
    plan_data: dict[str, Any],
    *,
    raw_data: dict[str, Any] | None = None,
    herodata: dict[str, Any] | list[Any] | str | None = None,
    locale_zh: dict[str, Any] | str | None = None,
    fribbels_dir: str = "",
    waves: str | Iterable[Any] | None = None,
) -> list[dict[str, Any]]:
    """计算基准与目标配装方案的逐英雄、逐部位差异换装任务（仅包含有变更的英雄与部位）。"""
    base_items = rr._index_items(base_data)
    plan_items = rr._index_items(plan_data)
    raw_items = rr._index_items(raw_data) if raw_data else {}
    merged_items: dict[str, dict[str, Any]] = {}
    merged_items.update(raw_items)
    merged_items.update(base_items)
    merged_items.update(plan_items)
    non_storage_items = [it for it in merged_items.values() if not ge.is_in_storage(it)]

    _, base_heroes = rr._collect_hero_map(base_data)
    _, raw_heroes = rr._collect_hero_map(raw_data) if raw_data else ([], {})
    plan_hero_list, _ = rr._collect_hero_map(plan_data)
    hd_idx = load_herodata_index(herodata)
    zh_map = load_locale_zh_map(locale_zh, fribbels_dir=fribbels_dir)
    wave_filter = _parse_wave_filter(waves)
    plan_wave_map = _extract_hero_wave_map(plan_data)

    tasks: list[dict[str, Any]] = []
    for ph in plan_hero_list:
        hid = str(ph.get("id") or "")
        hname = str(ph.get("name") or hid).strip()
        if not hname:
            continue
        bh = base_heroes.get(_norm_key(hid)) or base_heroes.get(_norm_key(hname))
        rh = raw_heroes.get(_norm_key(hid)) or raw_heroes.get(_norm_key(hname))

        hero_wave: int | None = None
        if ph.get("wave") is not None:
            m = re.search(r"\d+", str(ph.get("wave")))
            if m:
                hero_wave = int(m.group(0))
        if hero_wave is None:
            hero_wave = plan_wave_map.get(_norm_key(hname)) or plan_wave_map.get(_norm_key(hid))
        if wave_filter and (hero_wave is None or hero_wave not in wave_filter):
            continue

        base_eq = rr._extract_hero_equipment(bh, base_items) if bh else {}
        plan_eq = rr._extract_hero_equipment(ph, merged_items)
        changes: list[dict[str, Any]] = []
        for slot in ge.ALL_SLOTS:
            target_it = plan_eq.get(slot)
            if not target_it:
                continue
            cur_it = base_eq.get(slot)
            cur_id = str(cur_it.get("id") or "") if isinstance(cur_it, dict) else ""
            tgt_id = str(target_it.get("id") or "")
            if cur_id and tgt_id and cur_id == tgt_id:
                continue
            changes.append(_normalize_target_item(slot, target_it, inventory_items=non_storage_items))
        if not changes:
            continue

        hd_entry = hd_idx.get(_norm_key(hname)) or hd_idx.get(_norm_key(ph.get("code"))) or {}
        attr = _normalize_attribute(
            ph.get("attribute") or (bh or {}).get("attribute") or hd_entry.get("attribute")
        )
        role = _normalize_class(
            ph.get("role")
            or ph.get("class")
            or (bh or {}).get("role")
            or hd_entry.get("role")
            or hd_entry.get("class")
        )
        grade = _infer_hero_grade(ph, bh, rh)
        name_zh = _resolve_hero_zh_name(ph, zh_map)

        tasks.append(
            {
                "hero_id": hid or hname,
                "hero_name": hname,
                "name_zh": name_zh,
                "wave": hero_wave,
                "attribute": attr,
                "role": role,
                "grade": grade,
                "changes": changes,
            }
        )
    return tasks


def fuzzy_match_hero_name(ocr_text: str, target_zh: str) -> tuple[bool, float]:
    """对英雄列表/标题 OCR 文本与官方简中名执行模糊匹配，返回 (是否命中, 置信度 0..1)。"""
    clean_ocr = _clean_ocr_text(ocr_text)
    clean_tgt = _clean_ocr_text(target_zh)
    if not clean_ocr or not clean_tgt:
        return False, 0.0
    if clean_tgt in clean_ocr:
        return True, 1.0
    ratio = difflib.SequenceMatcher(None, clean_tgt, clean_ocr).ratio()
    # 滑动窗口比对（防列表项含等级/战力/星级杂字稀释整体 ratio）
    best = ratio
    tlen = len(clean_tgt)
    if len(clean_ocr) > tlen:
        for i in range(0, len(clean_ocr) - tlen + 1):
            win = clean_ocr[i:i + tlen]
            w_ratio = difflib.SequenceMatcher(None, clean_tgt, win).ratio()
            if w_ratio > best:
                best = w_ratio
    common_chars = sum(1 for ch in set(clean_tgt) if ch in clean_ocr)
    if tlen == 1:
        return False, best
    if tlen == 2:
        return (best >= 0.75 and common_chars >= 1), best
    if tlen == 3:
        return (best >= 0.66 and common_chars >= 2), best
    return (best >= 0.60 and common_chars >= max(2, tlen - 2)), best


def verify_hero_title(title_text: str, target_zh: str) -> tuple[bool, float]:
    """严格校验左上角英雄标题 ROI (55,12,360,58)，确保绝不给错英雄换装。"""
    clean_ocr = _clean_ocr_text(title_text)
    clean_tgt = _clean_ocr_text(target_zh)
    if not clean_ocr or not clean_tgt:
        return False, 0.0
    if clean_tgt in clean_ocr:
        return True, 1.0
    tlen = len(clean_tgt)
    best = difflib.SequenceMatcher(None, clean_tgt, clean_ocr).ratio()
    if len(clean_ocr) > tlen:
        for i in range(0, len(clean_ocr) - tlen + 1):
            r = difflib.SequenceMatcher(None, clean_tgt, clean_ocr[i:i + tlen]).ratio()
            if r > best:
                best = r
    common_chars = sum(1 for ch in set(clean_tgt) if ch in clean_ocr)
    if tlen >= 4:
        return (best >= 0.75 and common_chars >= tlen - 1), best
    return False, best


def _set_name_candidates(set_key: str) -> tuple[str, ...]:
    cands: list[str] = list(SET_CARD_ZH_ALIASES.get(set_key, ()))
    zh_short = ge.SET_ZH.get(set_key, "")
    if zh_short and zh_short not in cands:
        cands.append(zh_short)
    if set_key and set_key not in cands:
        cands.append(set_key)
    return tuple(cands)


def _extract_value_tokens(text: str) -> list[str]:
    norm = rf._strip_thousand_commas(str(text or ""))
    out: list[str] = []
    for tok in _VALUE_TOKEN_RE.findall(norm):
        out.append(tok.replace("％", "%"))
    return out


def verify_gear_card(
    card_text: str,
    item: dict[str, Any],
    *,
    rescan_text: str = "",
) -> dict[str, Any]:
    """严格校验左侧装备详情卡 ROI (20,215,365,560) 的套装 + 主属性 + 全部副属性（支持 2x 重扫补全单位数）。"""
    raw_card = str(card_text or "")
    compact_card = rf._compact_text(raw_card)
    raw_rescan = str(rescan_text or "")
    compact_rescan = rf._compact_text(raw_rescan)
    combined_raw = f"{raw_card}\n{raw_rescan}" if raw_rescan else raw_card
    combined_compact = rf._compact_text(combined_raw)

    set_key = str(item.get("set") or "").strip()
    set_cands = _set_name_candidates(set_key)
    ok_set = bool(set_cands) and any(rf._compact_text(c) in compact_card for c in set_cands)

    main_obj = item.get("main") if isinstance(item.get("main"), dict) else {}
    main_type = str(main_obj.get("type") or "").strip()
    main_ui = rf.STAT_UI_ZH.get(main_type, main_type)
    main_val_tok = rf._format_ui_stat_value(main_type, main_obj.get("value"))
    ok_main = bool(main_ui and main_val_tok) and rf._stat_pair_in_text(
        main_ui, main_val_tok, raw_card, compact_card
    )

    valid_subs = [
        s for s in (item.get("substats") or ())
        if isinstance(s, dict) and str(s.get("type") or "").strip()
    ]
    matched_subs: list[str] = []
    matched_val_tokens: list[str] = []
    pending_subs: list[tuple[str, str, str]] = []

    for sub in valid_subs:
        st = str(sub.get("type") or "").strip()
        sub_ui = rf.STAT_UI_ZH.get(st, st)
        sub_val_tok = rf._format_ui_stat_value(st, sub.get("value"))
        label = f"{sub_ui}:{sub_val_tok}"
        if sub_ui and sub_val_tok and rf._stat_pair_in_text(sub_ui, sub_val_tok, raw_card, compact_card):
            matched_subs.append(label)
            matched_val_tokens.append(sub_val_tok)
        else:
            pending_subs.append((sub_ui, sub_val_tok, label))

    rescanned_matched: list[str] = []
    missing_subs: list[str] = []
    if pending_subs and raw_rescan:
        rescan_pool = _extract_value_tokens(raw_rescan)
        # 先扣除首扫已命中的数值，防止相同数值被重复借用
        for mtok in matched_val_tokens:
            if mtok in rescan_pool:
                rescan_pool.remove(mtok)
        for sub_ui, sub_val_tok, label in pending_subs:
            if sub_ui and sub_val_tok and rf._stat_pair_in_text(
                sub_ui, sub_val_tok, combined_raw, combined_compact
            ):
                matched_subs.append(label)
                rescanned_matched.append(label)
                if sub_val_tok in rescan_pool:
                    rescan_pool.remove(sub_val_tok)
            elif (
                sub_ui
                and sub_val_tok
                and (rf._compact_text(sub_ui) in compact_card)
                and (sub_val_tok in rescan_pool)
            ):
                matched_subs.append(label)
                rescanned_matched.append(label)
                rescan_pool.remove(sub_val_tok)
            else:
                missing_subs.append(label)
    else:
        missing_subs = [label for _, _, label in pending_subs]

    expected_subs = len(valid_subs)
    ok_subs = expected_subs > 0 and len(matched_subs) == expected_subs and not missing_subs
    has_single_digit_missing = any(
        bool(re.fullmatch(r"\d%?", val_tok)) for _, val_tok, _ in pending_subs
    )
    needs_rescan = bool(ok_set and ok_main and pending_subs and not raw_rescan)
    return {
        "matched": bool(ok_set and ok_main and ok_subs),
        "ok_set": ok_set,
        "ok_main": ok_main,
        "ok_substats": ok_subs,
        "expected_substats": expected_subs,
        "matched_substats": matched_subs,
        "missing_substats": missing_subs,
        "rescanned_matched": rescanned_matched,
        "needs_rescan": needs_rescan,
        "has_single_digit_missing": has_single_digit_missing,
        "set": set_key,
        "main": f"{main_ui}:{main_val_tok}",
    }


def verify_confirm_equip_button(
    btn_text: str,
    *,
    allow_paid_gold: bool = False,
) -> dict[str, Any]:
    """免费换装 0 金币硬锁：校验确认按钮 ROI (660,495,880,565) 含「更换装备」且默认无任何非零金币数字。"""
    raw = str(btn_text or "")
    compact = rf._compact_text(raw)
    has_keyword = CONFIRM_BUTTON_REQUIRED_KEYWORD in compact
    hit_forbidden = [kw for kw in CONFIRM_BUTTON_FORBIDDEN_KEYWORDS if kw in compact]
    stripped = compact.replace(CONFIRM_BUTTON_REQUIRED_KEYWORD, "")
    digit_tokens = re.findall(r"\d[\d,]*", stripped)
    nonzero_amounts: list[int] = []
    for tok in digit_tokens:
        try:
            val = int(tok.replace(",", ""))
        except ValueError:
            continue
        if val > 0:
            nonzero_amounts.append(val)
    paid_blocked = (not allow_paid_gold) and len(nonzero_amounts) > 0
    ok = has_keyword and (not hit_forbidden) and (not paid_blocked)
    code = "OK"
    reason = ""
    if hit_forbidden:
        code = "FORBIDDEN_KEYWORD"
        reason = f"确认按钮出现危险禁词: {hit_forbidden}"
    elif not has_keyword:
        code = "CONFIRM_BUTTON_MISMATCH"
        reason = f"确认按钮缺少关键词「{CONFIRM_BUTTON_REQUIRED_KEYWORD}」: {raw!r}"
    elif paid_blocked:
        code = "PAID_GOLD_BLOCKED"
        reason = f"检测到非零换装金币消耗 {nonzero_amounts}（免费换装 0 金币硬锁拦截）"
    return {
        "ok": ok,
        "code": code,
        "reason": reason,
        "has_keyword": has_keyword,
        "hit_forbidden": hit_forbidden,
        "nonzero_amounts": nonzero_amounts,
        "raw_text": raw,
    }


def load_checkpoint(path: str) -> dict[str, Any]:
    """加载持久化断点续跑 checkpoint JSON。"""
    if not path or not os.path.exists(path):
        return {
            "schema_version": CHECKPOINT_SCHEMA_VERSION,
            "completed_heroes": [],
            "completed_names": [],
            "skipped_heroes": [],
            "records": [],
            "updated_at": "",
        }
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise EquipSafetyError("CHECKPOINT_INVALID", f"checkpoint 文件格式非法: {path}")
    data.setdefault("schema_version", CHECKPOINT_SCHEMA_VERSION)
    data.setdefault("completed_heroes", [])
    data.setdefault("completed_names", [])
    data.setdefault("skipped_heroes", [])
    data.setdefault("records", [])
    return data


def save_checkpoint(path: str, checkpoint: dict[str, Any]) -> str:
    """原子持久化断点续跑 checkpoint JSON。"""
    payload = dict(checkpoint)
    payload["schema_version"] = CHECKPOINT_SCHEMA_VERSION
    payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
    return _atomic_write_json(path, payload)


class EquipDriver(Protocol):
    """自动换装底层驱动协议（便于真机 ADB 与离线单测 Mock 无缝切换）。"""

    def verify_environment(self) -> None: ...
    def refresh_frame(self) -> str: ...
    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None: ...
    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None: ...
    def read_hero_list_entries(self) -> list[dict[str, Any]]: ...
    def read_hero_title_text(self) -> str: ...
    def read_gear_card_text(self) -> str: ...
    def rescan_substats_2x(self) -> str: ...
    def read_confirm_button_text(self) -> str: ...
    def read_gold_text(self) -> str: ...


class AdbEquipDriver:
    """复用 adb_cleaner 极速截屏与 batch_enhancer CPU OCR 单例的 1280x720 真实换装驱动。"""

    def __init__(
        self,
        *,
        adb: str = "",
        serial: str = "",
        out_dir: str = "",
        ocr_fn: Callable[[str, tuple[int, int, int, int]], str] | None = None,
    ) -> None:
        self.adb = adb or os.environ.get("E7_ADB_PATH", "").strip() or "adb"
        self.serial = serial or os.environ.get("E7_ADB_SERIAL", "").strip()
        self.out_dir = out_dir or os.environ.get("E7_LOG_DIR", "").strip() or os.path.join(os.getcwd(), "e7_logs")
        self._ocr_fn = ocr_fn
        self._frame_path = ""
        self._gray_cache: list[list[int]] | None = None
        self._frame_seq = 0

    def verify_environment(self) -> None:
        if not self.serial:
            raise EquipSafetyError("ENVIRONMENT_ERROR", "未指定 ADB 设备序列号（请传 --serial 或设置 E7_ADB_SERIAL）")
        if not ac._is_game_in_foreground(ac._run_adb(self.adb, self.serial, "shell", "dumpsys", "window")):
            raise EquipSafetyError("ENVIRONMENT_ERROR", "前台焦点非《第七史诗》，已中止")
        ok, res = ac._verify_resolution_1280x720(self.adb, self.serial)
        if not ok:
            raise EquipSafetyError("ENVIRONMENT_ERROR", f"分辨率为 {res}，非 1280x720，已中止")

    def refresh_frame(self) -> str:
        os.makedirs(self.out_dir, exist_ok=True)
        self._frame_seq += 1
        shot = os.path.join(self.out_dir, f"equip_{self._frame_seq:04d}.png")
        shot_path, _ = ac.capture_screen(self.adb, self.serial, shot)
        rgb = be.decode_png_rgb(shot_path)
        h = len(rgb)
        w = len(rgb[0]) if h else 0
        if (w, h) != ac.EXPECTED_RESOLUTION:
            raise EquipSafetyError("ENVIRONMENT_ERROR", f"截屏实际尺寸为 {w}x{h}，非 1280x720，已中止")
        self._frame_path = shot_path
        self._gray_cache = [
            [int(round(0.299 * r + 0.587 * g + 0.114 * b)) for r, g, b in row]
            for row in rgb
        ]
        return shot_path

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        ac._tap(self.adb, self.serial, xy, wait_s)

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None:
        ac._run_adb(
            self.adb,
            self.serial,
            "shell",
            "input",
            "swipe",
            str(start_xy[0]),
            str(start_xy[1]),
            str(end_xy[0]),
            str(end_xy[1]),
            str(max(100, int(duration_ms))),
        )
        time.sleep(wait_s)

    def _ocr_roi(self, roi: tuple[int, int, int, int]) -> str:
        if not self._frame_path or self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        if self._ocr_fn is not None:
            return str(self._ocr_fn(self._frame_path, roi) or "").strip()
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(be._crop_2d(self._gray_cache, roi), work_dir=self.out_dir)

    def _ocr_gray_2d(self, gray_2d: list[list[int]]) -> str:
        if self._ocr_fn is not None:
            os.makedirs(self.out_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix="e7_equip_2x_", suffix=".png", dir=self.out_dir)
            os.close(fd)
            try:
                be.write_gray_png(tmp_path, gray_2d)
                h = len(gray_2d)
                w = len(gray_2d[0]) if h else 0
                return str(self._ocr_fn(tmp_path, (0, 0, w, h)) or "").strip()
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        engine = be.get_shared_cpu_ocr()
        return engine.recognize_gray_roi(gray_2d, work_dir=self.out_dir)

    def read_hero_list_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for roi, center_xy in HERO_FILTER_COORDS["hero_list_rows"]:
            txt = self._ocr_roi(roi)
            if txt:
                entries.append({"text": txt, "xy": center_xy, "roi": roi})
        return entries

    def read_hero_title_text(self) -> str:
        return self._ocr_roi(HERO_FILTER_COORDS["hero_title_roi"])

    def read_gear_card_text(self) -> str:
        return self._ocr_roi(EQUIP_COORDS["gear_card_roi"])

    def rescan_substats_2x(self) -> str:
        if not self._frame_path or self._gray_cache is None:
            self.refresh_frame()
        assert self._gray_cache is not None
        cropped = be._crop_2d(self._gray_cache, EQUIP_COORDS["substat_rescan_roi"])
        upscaled = be.preprocess_numeric_roi_2x(cropped, scale=2, pad=12, bg_value=0)
        return self._ocr_gray_2d(upscaled)

    def read_confirm_button_text(self) -> str:
        return self._ocr_roi(EQUIP_COORDS["confirm_btn_roi"])

    def read_gold_text(self) -> str:
        return self._ocr_roi(EQUIP_COORDS["gold_roi"])


class EquipStateMachine:
    """《第七史诗》全自动换装确定性状态机（默认 dry_run=True 严格 0 点击，三重硬门禁 Fail-Closed）。"""

    def __init__(
        self,
        driver: EquipDriver | None,
        hero_tasks: list[dict[str, Any]],
        *,
        dry_run: bool = True,
        allow_paid_gold: bool = False,
        checkpoint_path: str = "",
        tap_wait_s: float = 0.35,
    ) -> None:
        self.driver = driver
        self.hero_tasks = list(hero_tasks)
        self.dry_run = bool(dry_run)
        self.allow_paid_gold = bool(allow_paid_gold)
        self.checkpoint_path = str(checkpoint_path or "").strip()
        self.tap_wait_s = float(tap_wait_s)
        self.tap_log: list[dict[str, Any]] = []
        self.checkpoint = load_checkpoint(self.checkpoint_path) if self.checkpoint_path else load_checkpoint("")

    def _safe_tap(self, xy: tuple[int, int], label: str, wait_s: float | None = None) -> None:
        if self.dry_run:
            raise EquipSafetyError("DRY_RUN_VIOLATION", f"--dry-run 模式下严禁任何点击: {label} {xy}")
        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法点击 {label}")
        w = self.tap_wait_s if wait_s is None else float(wait_s)
        self.tap_log.append({"xy": list(xy), "label": label, "wait_s": w})
        self.driver.tap(xy, wait_s=w, label=label)

    def _safe_swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int,
        label: str,
        wait_s: float = 0.5,
    ) -> None:
        if self.dry_run:
            raise EquipSafetyError("DRY_RUN_VIOLATION", f"--dry-run 模式下严禁任何滑动: {label}")
        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", f"执行模式缺少 driver，无法滑动 {label}")
        self.tap_log.append({"swipe": [list(start_xy), list(end_xy)], "label": label, "duration_ms": duration_ms})
        self.driver.swipe(start_xy, end_xy, duration_ms=duration_ms, wait_s=wait_s, label=label)

    def _is_hero_completed(self, task: dict[str, Any]) -> bool:
        completed_ids = {_norm_key(x) for x in self.checkpoint.get("completed_heroes") or ()}
        completed_names = {_norm_key(x) for x in self.checkpoint.get("completed_names") or ()}
        return (_norm_key(task.get("hero_id")) in completed_ids) or (
            _norm_key(task.get("hero_name")) in completed_names
        )

    def _persist_checkpoint(self) -> None:
        if self.checkpoint_path:
            save_checkpoint(self.checkpoint_path, self.checkpoint)

    def _select_hero_with_filter(self, task: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        assert self.driver is not None
        attr = task.get("attribute")
        role = task.get("role")
        grade = task.get("grade")
        name_zh = str(task.get("name_zh") or task.get("hero_name") or "")

        # 1) 打开英雄页内置筛选抽屉并按 属性 + 职业 + 级别 精准过滤
        self._safe_tap(HERO_FILTER_COORDS["drawer_btn"], "hero_filter_open", wait_s=0.4)
        self._safe_tap(HERO_FILTER_COORDS["attributes"]["all"], "hero_attr_all", wait_s=0.25)
        if attr and attr in HERO_FILTER_COORDS["attributes"]:
            self._safe_tap(HERO_FILTER_COORDS["attributes"][attr], f"hero_attr:{attr}", wait_s=0.25)

        self._safe_tap(HERO_FILTER_COORDS["classes"]["all"], "hero_class_all", wait_s=0.25)
        if role and role in HERO_FILTER_COORDS["classes"]:
            self._safe_tap(HERO_FILTER_COORDS["classes"][role], f"hero_class:{role}", wait_s=0.25)

        self._safe_tap(HERO_FILTER_COORDS["grades"]["all"], "hero_grade_all", wait_s=0.25)
        if grade and grade in HERO_FILTER_COORDS["grades"]:
            self._safe_tap(HERO_FILTER_COORDS["grades"][grade], f"hero_grade:{grade}", wait_s=0.25)

        self._safe_tap(HERO_FILTER_COORDS["drawer_btn"], "hero_filter_close", wait_s=0.45)

        # 2) 右侧英雄列表 OCR 模糊匹配 + 左上角标题强校验
        swipe_sx, swipe_sy, swipe_ex, swipe_ey, swipe_ms = HERO_FILTER_COORDS["hero_list_swipe_down"]
        for page in range(MAX_HERO_LIST_SWIPES + 1):
            self.driver.refresh_frame()
            entries = self.driver.read_hero_list_entries()
            scored: list[tuple[float, dict[str, Any]]] = []
            for ent in entries:
                ok_m, score = fuzzy_match_hero_name(str(ent.get("text") or ""), name_zh)
                if ok_m:
                    scored.append((score, ent))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            for score, ent in scored:
                xy = tuple(ent["xy"])
                self._safe_tap((int(xy[0]), int(xy[1])), f"hero_list_select:{name_zh}", wait_s=0.5)
                self.driver.refresh_frame()
                title_text = self.driver.read_hero_title_text()
                ok_title, title_score = verify_hero_title(title_text, name_zh)
                if ok_title:
                    self._safe_tap(HERO_FILTER_COORDS["equipment_tab"], "hero_equipment_tab", wait_s=0.4)
                    self._safe_tap(HERO_FILTER_COORDS["manage_equip_btn"], "hero_manage_equip", wait_s=0.6)
                    return True, {
                        "page": page,
                        "list_score": round(score, 3),
                        "title_text": title_text,
                        "title_score": round(title_score, 3),
                    }
            # 短名盲区回退：遍历标准槽位行中 ±22px 内无已识别名字的行，点击 (1100, ry+10) 后回读左上角标题栏确认
            recognized_ys = [
                int(ent["xy"][1])
                for ent in entries
                if str(ent.get("text") or "").strip() and isinstance(ent.get("xy"), (list, tuple))
            ]
            tol = int(HERO_FILTER_COORDS["hero_list_probe_tolerance_px"])
            probe_x = int(HERO_FILTER_COORDS["hero_list_probe_x"])
            probe_dy = int(HERO_FILTER_COORDS["hero_list_probe_y_offset"])
            for ry in HERO_FILTER_COORDS["hero_list_probe_ys"]:
                if any(abs(y - ry) <= tol for y in recognized_ys):
                    continue
                self._safe_tap((probe_x, ry + probe_dy), f"hero_list_probe:{name_zh}:y{ry}", wait_s=0.5)
                self.driver.refresh_frame()
                title_text = self.driver.read_hero_title_text()
                ok_title, title_score = verify_hero_title(title_text, name_zh)
                if ok_title:
                    self._safe_tap(HERO_FILTER_COORDS["equipment_tab"], "hero_equipment_tab", wait_s=0.4)
                    self._safe_tap(HERO_FILTER_COORDS["manage_equip_btn"], "hero_manage_equip", wait_s=0.6)
                    return True, {
                        "page": page,
                        "probe_fallback": True,
                        "probe_y": ry,
                        "title_text": title_text,
                        "title_score": round(title_score, 3),
                    }
            if page < MAX_HERO_LIST_SWIPES:
                self._safe_swipe((swipe_sx, swipe_sy), (swipe_ex, swipe_ey), swipe_ms, "hero_list_swipe")
        return False, {"reason": f"未在筛选列表找到并确认英雄「{name_zh}」"}

    def _apply_slot_filters(self, item: dict[str, Any], *, set_sort: bool) -> None:
        slot = str(item["slot"])
        close_safe = EQUIP_COORDS["filter_popup_close_safe"]
        self._safe_tap(EQUIP_COORDS["slot_tabs"][slot], f"slot_tab:{slot}", wait_s=0.35)
        if set_sort:
            self._safe_tap(EQUIP_COORDS["sort_dropdown"], "sort_dropdown_open", wait_s=0.35)
            self._safe_tap(EQUIP_COORDS["sort_by_score"], "sort_by_score", wait_s=0.35)

        # 套装多选弹层：切换部位不重置套装，必先点 All (179,166)，再点目标套装，再点安全空白区 (450,100) 关闭
        self._safe_tap(EQUIP_COORDS["filter_btns"]["set"], "filter_set_open", wait_s=0.35)
        self._safe_tap(EQUIP_SET_FILTER_COORDS["All"], "filter_set_all", wait_s=0.25)
        set_key = str(item.get("set") or "").strip()
        if set_key in EQUIP_SET_FILTER_COORDS:
            self._safe_tap(EQUIP_SET_FILTER_COORDS[set_key], f"filter_set:{set_key}", wait_s=0.25)
        self._safe_tap(close_safe, "filter_set_close", wait_s=0.35)

        # 主属性弹层：实机不自动关闭，选中后必点安全空白区 (450,100) 关闭
        main_type = str((item.get("main") or {}).get("type") or "").strip()
        self._safe_tap(EQUIP_COORDS["filter_btns"]["main"], "filter_main_open", wait_s=0.3)
        main_xy = EQUIP_STAT_FILTER_COORDS.get(main_type, EQUIP_STAT_FILTER_COORDS["All"])
        self._safe_tap(main_xy, f"filter_main:{main_type or 'All'}", wait_s=0.25)
        self._safe_tap(close_safe, "filter_main_close", wait_s=0.3)

        # 4 个副属性弹层：实机不自动关闭，每选中 1 项必点安全空白区 (450,100) 关闭；不足 4 条时清回 All
        subs = [
            str(s.get("type") or "").strip()
            for s in (item.get("substats") or ())
            if isinstance(s, dict) and str(s.get("type") or "").strip()
        ]
        for idx, btn_key in enumerate(("sub1", "sub2", "sub3", "sub4")):
            self._safe_tap(EQUIP_COORDS["filter_btns"][btn_key], f"filter_{btn_key}_open", wait_s=0.25)
            st = subs[idx] if idx < len(subs) else ""
            sub_xy = EQUIP_STAT_FILTER_COORDS.get(st, EQUIP_STAT_FILTER_COORDS["All"])
            self._safe_tap(sub_xy, f"filter_{btn_key}:{st or 'All'}", wait_s=0.25)
            self._safe_tap(close_safe, f"filter_{btn_key}_close", wait_s=0.25)

    def _find_and_select_slot_item(self, item: dict[str, Any], *, set_sort: bool) -> dict[str, Any]:
        assert self.driver is not None
        self._apply_slot_filters(item, set_sort=set_sort)
        prev_card = ""
        same_count = 0
        last_verdict: dict[str, Any] = {}
        rescans_used = 0
        scanned = 0
        swipe_sx, swipe_sy, swipe_ex, swipe_ey, swipe_ms = EQUIP_COORDS["grid_swipe_down"]
        grid_ys = EQUIP_COORDS["grid_ys"]
        seen_page_heads: set[str] = set()

        for page_idx in range(MAX_GRID_PAGES):
            if scanned >= MAX_GRID_CELLS:
                break
            page_rows = list(enumerate(grid_ys)) if page_idx == 0 else list(enumerate(grid_ys))[1:]
            reached_end = False
            first_card_of_page = ""

            for row_idx, y in page_rows:
                for col_idx, x in enumerate(EQUIP_COORDS["grid_xs"]):
                    if scanned >= MAX_GRID_CELLS:
                        reached_end = True
                        break
                    scanned += 1
                    self._safe_tap((x, y), f"grid_cell:{item['slot']}:p{page_idx}r{row_idx}c{col_idx}", wait_s=0.4)
                    self.driver.refresh_frame()
                    card_text = self.driver.read_gear_card_text()
                    verdict = verify_gear_card(card_text, item)
                    if not verdict["matched"] and verdict["needs_rescan"]:
                        rescans_used += 1
                        rescan_text = self.driver.rescan_substats_2x()
                        verdict = verify_gear_card(card_text, item, rescan_text=rescan_text)
                    last_verdict = verdict
                    if verdict["matched"]:
                        return {
                            "matched": True,
                            "slot": item["slot"],
                            "item_id": item.get("id", ""),
                            "page": page_idx,
                            "cell": [x, y],
                            "row": row_idx,
                            "col": col_idx,
                            "scanned": scanned,
                            "rescans": rescans_used,
                            "verdict": verdict,
                        }
                    compact_cur = rf._compact_text(card_text)
                    if not first_card_of_page and compact_cur:
                        first_card_of_page = compact_cur
                        if page_idx > 0 and first_card_of_page in seen_page_heads:
                            reached_end = True
                            break
                    if not compact_cur or (prev_card and compact_cur == prev_card):
                        same_count += 1
                        if same_count >= 2:
                            reached_end = True
                            break
                    else:
                        same_count = 0
                    prev_card = compact_cur
                if reached_end:
                    break

            if first_card_of_page:
                seen_page_heads.add(first_card_of_page)
            if reached_end or scanned >= MAX_GRID_CELLS:
                break
            if page_idx + 1 < MAX_GRID_PAGES:
                self._safe_swipe(
                    (swipe_sx, swipe_sy),
                    (swipe_ex, swipe_ey),
                    swipe_ms,
                    f"grid_swipe:{item['slot']}:p{page_idx + 1}",
                )

        return {
            "matched": False,
            "slot": item["slot"],
            "item_id": item.get("id", ""),
            "scanned": scanned,
            "rescans": rescans_used,
            "verdict": last_verdict,
        }

    def run(self) -> dict[str, Any]:
        """执行自动换装（默认 dry_run=True 仅输出规划且严格 0 点击；execute 下受三重门禁保护）。"""
        if self.dry_run:
            preview_heroes: list[dict[str, Any]] = []
            skipped_resume = 0
            for task in self.hero_tasks:
                resumed = self._is_hero_completed(task)
                if resumed:
                    skipped_resume += 1
                preview_heroes.append(
                    {
                        "hero_id": task["hero_id"],
                        "hero_name": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "wave": task["wave"],
                        "attribute": task["attribute"],
                        "role": task["role"],
                        "grade": task["grade"],
                        "changed_slots": [c["slot"] for c in task["changes"]],
                        "already_completed": resumed,
                    }
                )
            return {
                "schema_version": EQUIP_SCHEMA_VERSION,
                "mode": "dry_run",
                "status": "DRY_RUN_READY",
                "allow_paid_gold": self.allow_paid_gold,
                "total_heroes": len(self.hero_tasks),
                "pending_heroes": len(self.hero_tasks) - skipped_resume,
                "skipped_from_checkpoint": skipped_resume,
                "total_taps": 0,
                "heroes": preview_heroes,
            }

        if self.driver is None:
            raise EquipSafetyError("DRIVER_MISSING", "执行模式必须提供有效 EquipDriver")
        self.driver.verify_environment()

        completed: list[dict[str, Any]] = []
        skipped_resume: list[str] = []
        skipped_incomplete: list[dict[str, Any]] = []

        for task in self.hero_tasks:
            if self._is_hero_completed(task):
                skipped_resume.append(task["hero_name"])
                continue

            found, hero_meta = self._select_hero_with_filter(task)
            if not found:
                rec = {
                    "hero_id": task["hero_id"],
                    "hero_name": task["hero_name"],
                    "name_zh": task["name_zh"],
                    "status": "skipped_hero_not_found",
                    "details": hero_meta,
                }
                skipped_incomplete.append(rec)
                self.checkpoint["skipped_heroes"].append(rec)
                self._persist_checkpoint()
                continue

            slot_results: list[dict[str, Any]] = []
            failed_slot: dict[str, Any] | None = None
            for idx, item in enumerate(task["changes"]):
                sres = self._find_and_select_slot_item(item, set_sort=(idx == 0))
                slot_results.append(sres)
                if not sres["matched"]:
                    failed_slot = sres
                    break

            # 门禁 1：按英雄原子应用——任一部位未 100% 匹配立即点重置 (415,670) 并跳过
            if failed_slot is not None:
                self._safe_tap(EQUIP_COORDS["reset_btn"], f"hero_atomic_reset:{task['name_zh']}", wait_s=0.45)
                self._safe_tap(EQUIP_COORDS["exit_manage_btn"], f"exit_manage_after_reset:{task['name_zh']}", wait_s=0.5)
                rec = {
                    "hero_id": task["hero_id"],
                    "hero_name": task["hero_name"],
                    "name_zh": task["name_zh"],
                    "status": "skipped_incomplete",
                    "rolled_back": True,
                    "failed_slot": failed_slot["slot"],
                    "slot_results": slot_results,
                }
                skipped_incomplete.append(rec)
                self.checkpoint["skipped_heroes"].append(rec)
                self._persist_checkpoint()
                continue

            # 门禁 2：免费换装 0 金币硬锁
            self.driver.refresh_frame()
            gold_before = rf.parse_gold_amount(self.driver.read_gold_text())
            self._safe_tap(EQUIP_COORDS["change_gear_btn"], f"change_gear:{task['name_zh']}", wait_s=0.5)
            self.driver.refresh_frame()
            btn_text = self.driver.read_confirm_button_text()
            btn_check = verify_confirm_equip_button(btn_text, allow_paid_gold=self.allow_paid_gold)
            if not btn_check["ok"]:
                self._safe_tap(EQUIP_COORDS["cancel_btn"], f"cancel_blocked_equip:{task['name_zh']}", wait_s=0.45)
                raise EquipSafetyError(
                    btn_check["code"],
                    f"英雄「{task['name_zh']}」换装确认熔断: {btn_check['reason']}",
                    {
                        "hero": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "confirm_check": btn_check,
                        "total_taps": len(self.tap_log),
                    },
                )

            self._safe_tap(EQUIP_COORDS["confirm_btn"], f"confirm_equip:{task['name_zh']}", wait_s=0.6)
            self.driver.refresh_frame()
            gold_after = rf.parse_gold_amount(self.driver.read_gold_text())
            gold_spent = (gold_before - gold_after) if (gold_before is not None and gold_after is not None) else None
            if (not self.allow_paid_gold) and (gold_spent is not None) and gold_spent != 0:
                raise EquipSafetyError(
                    "GOLD_SPENT_DETECTED",
                    f"英雄「{task['name_zh']}」确认换装后检测到金币变化: {gold_before} -> {gold_after} (差额 {gold_spent})",
                    {
                        "hero": task["hero_name"],
                        "name_zh": task["name_zh"],
                        "gold_before": gold_before,
                        "gold_after": gold_after,
                        "gold_spent": gold_spent,
                    },
                )

            # 门禁 3：每完成 1 名英雄持久化 checkpoint 并跳出管理装备 (28,35)
            hero_rec = {
                "hero_id": task["hero_id"],
                "hero_name": task["hero_name"],
                "name_zh": task["name_zh"],
                "wave": task["wave"],
                "status": "completed",
                "gold_before": gold_before,
                "gold_after": gold_after,
                "gold_spent": gold_spent,
                "hero_match": hero_meta,
                "slot_results": slot_results,
            }
            completed.append(hero_rec)
            self.checkpoint["completed_heroes"].append(task["hero_id"])
            self.checkpoint["completed_names"].append(task["hero_name"])
            self.checkpoint["records"].append(hero_rec)
            self._persist_checkpoint()
            self._safe_tap(EQUIP_COORDS["exit_manage_btn"], f"exit_manage:{task['name_zh']}", wait_s=0.5)

        return {
            "schema_version": EQUIP_SCHEMA_VERSION,
            "mode": "execute",
            "status": "COMPLETED",
            "allow_paid_gold": self.allow_paid_gold,
            "completed_count": len(completed),
            "skipped_from_checkpoint": len(skipped_resume),
            "skipped_incomplete_count": len(skipped_incomplete),
            "total_taps": len(self.tap_log),
            "completed": completed,
            "skipped_resume": skipped_resume,
            "skipped_incomplete": skipped_incomplete,
        }


def _write_equip_audit(
    audit_json_path: str,
    audit_md_path: str,
    summary: dict[str, Any],
) -> None:
    if not audit_json_path:
        return
    _atomic_write_json(audit_json_path, summary)
    if audit_md_path:
        lines = [
            "# 《第七史诗》全自动换装审计报告",
            "",
            f"- 模式：`{summary.get('mode')}` | 状态：`{summary.get('status')}` | 允许付金币：`{summary.get('allow_paid_gold')}`",
            f"- 完成英雄数：`{summary.get('completed_count', 0)}` | 断点跳过：`{summary.get('skipped_from_checkpoint', 0)}` "
            f"| 回滚跳过：`{summary.get('skipped_incomplete_count', 0)}` | 总点击：`{summary.get('total_taps', 0)}`",
        ]
        if summary.get("error"):
            lines.append(f"- 熔断错误：`{summary['error']}`")
        os.makedirs(os.path.dirname(os.path.abspath(audit_md_path)) or ".", exist_ok=True)
        with open(audit_md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def run_equip_cli(args: Any) -> int:
    """e7_cli.py equip 子命令入口（默认 --dry-run，显式 --execute 才实机换装）。"""
    ge._ensure_utf8_stdout()
    base_path = str(getattr(args, "base", "") or os.environ.get("E7_EXPORT_JSON", "")).strip()
    plan_path = str(getattr(args, "plan", "") or "").strip()
    if not base_path or not plan_path:
        print("错误：必须提供 --base（或 E7_EXPORT_JSON）与 --plan 参数。", file=sys.stderr)
        return 2
    with open(base_path, "r", encoding="utf-8") as f:
        base_data = json.load(f)
    with open(plan_path, "r", encoding="utf-8") as f:
        plan_data = json.load(f)

    raw_path = str(getattr(args, "raw", "") or "").strip()
    raw_data = None
    if raw_path:
        with open(raw_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)

    tasks = build_equip_plan(
        base_data,
        plan_data,
        raw_data=raw_data,
        herodata=str(getattr(args, "herodata", "") or "").strip() or None,
        locale_zh=str(getattr(args, "locale_zh", "") or "").strip() or None,
        fribbels_dir=str(getattr(args, "fribbels_dir", "") or os.environ.get("E7_FRIBBELS_DIR", "")).strip(),
        waves=str(getattr(args, "waves", "") or "").strip() or None,
    )

    is_execute = bool(getattr(args, "execute", False)) and not bool(getattr(args, "dry_run", False))
    allow_paid_gold = bool(getattr(args, "allow_paid_gold", False))
    checkpoint_path = str(getattr(args, "checkpoint", "") or "").strip()
    out_dir = str(getattr(args, "out_dir", "") or "").strip()
    audit_log = str(getattr(args, "audit_log", "") or "").strip()
    wave_label = str(getattr(args, "wave_label", "") or "").strip()
    resolved = be.resolve_audit_paths(audit_log=audit_log, out_dir=out_dir)
    if resolved is not None:
        audit_json_path, audit_md_path = resolved
        if not audit_log and out_dir:
            ts_tag = datetime.now().strftime("%Y%m%d-%H%M%S")
            slug = re.sub(r"[^A-Za-z0-9_-]+", "_", wave_label).strip("_")
            stem = os.path.join(out_dir, f"equip_audit_{slug}_{ts_tag}" if slug else f"equip_audit_{ts_tag}")
            audit_json_path, audit_md_path = f"{stem}.json", f"{stem}.md"
    else:
        audit_json_path, audit_md_path = "", ""

    driver = None
    if is_execute:
        driver = AdbEquipDriver(
            adb=str(getattr(args, "adb", "") or "").strip(),
            serial=str(getattr(args, "serial", "") or "").strip(),
            out_dir=out_dir,
        )

    sm = EquipStateMachine(
        driver,
        tasks,
        dry_run=not is_execute,
        allow_paid_gold=allow_paid_gold,
        checkpoint_path=checkpoint_path,
    )
    try:
        res = sm.run()
        _write_equip_audit(audit_json_path, audit_md_path, res)
        if getattr(args, "json_out", False):
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(
                f"[equip] mode={res['mode']} status={res['status']} "
                f"heroes={len(tasks)} taps={res.get('total_taps', 0)} "
                f"allow_paid_gold={allow_paid_gold}"
            )
            for h in res.get("heroes") or res.get("completed") or ():
                slots_txt = ",".join(h.get("changed_slots") or [s["slot"] for s in h.get("slot_results") or ()])
                print(f"  - {h.get('name_zh') or h.get('hero_name')} ({h.get('hero_name')}): {slots_txt}")
        return 0
    except EquipSafetyError as exc:
        err_payload = {
            "schema_version": EQUIP_SCHEMA_VERSION,
            "mode": "execute" if is_execute else "dry_run",
            "status": "ABORTED",
            "allow_paid_gold": allow_paid_gold,
            "total_taps": len(sm.tap_log),
            "error": str(exc),
            "code": exc.code,
            "details": exc.details,
        }
        _write_equip_audit(audit_json_path, audit_md_path, err_payload)
        if getattr(args, "json_out", False):
            print(json.dumps(err_payload, ensure_ascii=False, indent=2))
        else:
            print(f"[equip] 熔断中止: {exc}", file=sys.stderr)
        return 1
