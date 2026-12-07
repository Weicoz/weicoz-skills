#!/usr/bin/env python3
"""
《第七史诗》全简体中文账号体检、强化止损（+0/+3/+6/+9/+12/+15）与 K1–K8 跨界角色保底引擎。
（红队 v2.2 通用自适应版：支持 AccountProfile 随账号成长动态校准、Lv90 重铸预估、双表变换石、锁字段保护与未知新套装兜底）
"""

from dataclasses import dataclass, field
from difflib import SequenceMatcher
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from typing import Any

DEFAULT_RULES_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "references",
    "gear_rules.json",
)
_REQUIRED_RULE_SECTIONS = (
    "rule_version",
    "game_baseline",
    "last_verified",
    "es_bonus_anchors",
    "flat_gs_divisors",
    "substat_gs_weights",
    "reforge_lv90_gains",
    "sets",
    "cohesive_clusters",
    "stage_thresholds",
    "track_b_speed_rules",
    "k_archetypes",
    "account_stages",
    "mod_gem",
)
_RULES_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def resolve_gear_rules_path(path: str | None = None) -> str:
    """解析单一规则真源路径：显式参数 > 环境变量 E7_GEAR_RULES_PATH > 同 Skill references/gear_rules.json。"""
    if path and str(path).strip():
        return os.path.abspath(str(path).strip())
    env_path = os.environ.get("E7_GEAR_RULES_PATH", "").strip()
    if env_path:
        return os.path.abspath(env_path)
    return DEFAULT_RULES_PATH


def _validate_gear_rules(data: Any, src_path: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"gear_rules.json 根节点必须为 JSON 对象: {src_path}")
    missing = [key for key in _REQUIRED_RULE_SECTIONS if key not in data]
    if missing:
        raise ValueError(f"gear_rules.json 缺少必需字段 {missing}: {src_path}")
    return data


def load_gear_rules(path: str | None = None) -> dict[str, Any]:
    """
    加载《第七史诗》单一规则真源 gear_rules.json（对外公开接口，供 Fribbels MCP 等下游零耦合复用）。
    优先级：显式 path > 环境变量 E7_GEAR_RULES_PATH > 本 Skill 内置 references/gear_rules.json。
    """
    resolved = resolve_gear_rules_path(path)
    if not os.path.isfile(resolved):
        raise FileNotFoundError(
            f"未找到装备规则真源 JSON：{resolved}\n"
            "请检查文件是否存在，或正确设置环境变量 E7_GEAR_RULES_PATH。"
        )
    with open(resolved, encoding="utf-8") as f:
        raw = json.load(f)
    return _validate_gear_rules(raw, resolved)


def _compile_rules_bundle(raw: dict[str, Any], resolved_path: str) -> dict[str, Any]:
    sets_cfg = raw["sets"]
    set_zh = dict(sets_cfg["zh"])
    extended = set(sets_cfg["extended_whitelist"])
    pure_offense = set(sets_cfg["pure_offense_conflict"])
    pure_offense_mains = set(sets_cfg.get("pure_offense_conflict_mains", ("EffectResistancePercent", "EffectivenessPercent")))
    torrent_mains = set(sets_cfg.get("torrent_conflict_mains", ("HealthPercent", "DefensePercent")))
    relaxed_plus0 = set(sets_cfg["relaxed_plus0"])
    default_scarce = set(sets_cfg["default_scarce"])
    scarcity_cuts = sets_cfg["scarcity_cuts"]

    es_anchors = {
        int(lv): tuple(float(v) for v in vals)
        for lv, vals in raw["es_bonus_anchors"].items()
    }
    reforge_gains = {
        stat: {int(rolls): int(gain) for rolls, gain in tbl.items()}
        for stat, tbl in raw["reforge_lv90_gains"].items()
    }
    clusters = tuple(set(c["stats"]) for c in raw["cohesive_clusters"])
    pure_support_quartet = set(raw.get("pure_support_quartet", (
        "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent"
    )))

    st = raw["stage_thresholds"]
    heroic_green = {int(k): float(v) for k, v in st["heroic"]["green"].items()}
    heroic_yellow = {int(k): float(v) for k, v in st["heroic"]["yellow"].items()}
    epic88_green = {int(k): float(v) for k, v in st["epic_88_plus"]["green"].items()}
    epic88_yellow = {int(k): float(v) for k, v in st["epic_88_plus"]["yellow"].items()}
    epic88_single_flat_plus0 = float(
        st["epic_88_plus"].get("single_flat_plus0", epic88_green[0] + 2.0)
    )
    epic85_green = {int(k): float(v) for k, v in st["epic_85"]["green"].items()}
    epic85_yellow = {int(k): float(v) for k, v in st["epic_85"]["yellow"].items()}
    epic85_p0 = {k: float(v) for k, v in st["epic_85"]["plus0_base"].items()}

    tb = raw["track_b_speed_rules"]
    tb_mid = {
        group: {int(k): int(v) for k, v in tbl.items()}
        for group, tbl in tb["mid_stages"].items()
    }

    k_cfg = raw["k_archetypes"]
    k_core_cuts = {int(k): float(v) for k, v in k_cfg["common"]["core_cuts"].items()}

    acct = raw["account_stages"]
    stage_zh = {k: v["label_zh"] for k, v in acct["stages"].items()}

    mg = raw["mod_gem"]
    raw_ref_ranges = mg.get("reforged_greater_ranges") or mg.get("greater_ranges") or {}
    raw_unref_ranges = mg.get("unreforged_greater_ranges") or raw_ref_ranges
    mg_reforged_ranges = {
        stat: {int(r): (int(bounds[0]), int(bounds[1])) for r, bounds in tbl.items()}
        for stat, tbl in raw_ref_ranges.items()
    }
    mg_unreforged_ranges = {
        stat: {int(r): (int(bounds[0]), int(bounds[1])) for r, bounds in tbl.items()}
        for stat, tbl in raw_unref_ranges.items()
    }
    mg_forbidden = {slot: set(stats) for slot, stats in mg.get("slot_forbidden_stats", {}).items()}
    mg_set_protected = {sname: set(stats) for sname, stats in mg.get("set_protected_stats", {}).items()}

    return {
        "raw": raw,
        "path": resolved_path,
        "rule_version": str(raw["rule_version"]),
        "game_baseline": str(raw["game_baseline"]),
        "last_verified": str(raw["last_verified"]),
        "herodata_stale_days": int(raw.get("herodata_stale_days", 30)),
        "stage_zh": stage_zh,
        "set_zh": set_zh,
        "extended_sets": extended,
        "pure_offense_sets": pure_offense,
        "pure_offense_mains": pure_offense_mains,
        "torrent_mains": torrent_mains,
        "relaxed_plus0_sets": relaxed_plus0,
        "default_scarce_sets": default_scarce,
        "scarce_set_total_cut": int(scarcity_cuts["scarce_set_total"]),
        "scarce_slot_set_cut": int(scarcity_cuts["scarce_slot_set"]),
        "abundant_set_total_cut": int(scarcity_cuts["abundant_set_total"]),
        "scarce_yellow_tolerance": float(scarcity_cuts.get("scarce_yellow_tolerance", 1.0)),
        "cohesive_clusters": clusters,
        "pure_support_quartet": pure_support_quartet,
        "es_bonus_anchors": es_anchors,
        "es_below_70_min_scale": float(raw.get("es_below_70_min_scale", 0.45)),
        "flat_gs_divisors": {k: float(v) for k, v in raw["flat_gs_divisors"].items()},
        "substat_gs_weights": {k: float(v) for k, v in raw["substat_gs_weights"].items()},
        "reforge_lv90_gains": reforge_gains,
        "heroic_green": heroic_green,
        "heroic_yellow": heroic_yellow,
        "epic88_green": epic88_green,
        "epic88_yellow": epic88_yellow,
        "epic88_single_flat_plus0": epic88_single_flat_plus0,
        "epic85_green": epic85_green,
        "epic85_yellow": epic85_yellow,
        "epic85_p0": epic85_p0,
        "track_b_exclude_slots": set(tb.get("exclude_slots", ["Boots"])),
        "track_b_plus0": tb["plus0"],
        "track_b_flat_right": tb["flat_right"],
        "track_b_mid": tb_mid,
        "k_cfg": k_cfg,
        "k_core_cuts": k_core_cuts,
        "account_stages": acct,
        "mod_gem": mg,
        "mod_gem_ranges": mg_reforged_ranges,
        "mod_gem_reforged_ranges": mg_reforged_ranges,
        "mod_gem_unreforged_ranges": mg_unreforged_ranges,
        "mod_gem_forbidden": mg_forbidden,
        "mod_gem_set_protected": mg_set_protected,
    }


def _get_rules_bundle(rules: dict[str, Any] | None = None, path: str | None = None) -> dict[str, Any]:
    """获取已编译的规则束；优先使用显式 rules，其次按 (resolved_path, mtime_ns) 自动热感知 E7_GEAR_RULES_PATH。"""
    if rules is not None:
        if "_compiled_bundle" in rules:
            return rules["_compiled_bundle"]
        validated = _validate_gear_rules(rules, "<in-memory>")
        return _compile_rules_bundle(validated, "<in-memory>")
    resolved = resolve_gear_rules_path(path)
    if not os.path.isfile(resolved):
        raise FileNotFoundError(
            f"未找到装备规则真源 JSON：{resolved}\n"
            "请检查文件是否存在，或正确设置环境变量 E7_GEAR_RULES_PATH。"
        )
    mtime_ns = os.stat(resolved).st_mtime_ns
    cache_key = (resolved, mtime_ns)
    cached = _RULES_CACHE.get(cache_key)
    if cached is not None:
        return cached
    raw = load_gear_rules(resolved)
    bundle = _compile_rules_bundle(raw, resolved)
    _RULES_CACHE.clear()
    _RULES_CACHE[cache_key] = bundle
    return bundle


_INITIAL_BUNDLE = _get_rules_bundle()

RULE_VERSION = _INITIAL_BUNDLE["rule_version"]
GAME_BASELINE = _INITIAL_BUNDLE["game_baseline"]
LAST_VERIFIED = _INITIAL_BUNDLE["last_verified"]
HERODATA_STALE_DAYS = _INITIAL_BUNDLE["herodata_stale_days"]

STAGE_ZH = dict(_INITIAL_BUNDLE["stage_zh"])
SET_ZH = dict(_INITIAL_BUNDLE["set_zh"])
GEAR_ZH = {
    "Weapon": "武器",
    "Helmet": "头盔",
    "Armor": "衣服",
    "Necklace": "项链",
    "Ring": "戒指",
    "Boots": "鞋子",
}
RANK_ZH = {"Epic": "红", "Heroic": "紫", "Rare": "蓝", "Good": "绿", "Normal": "白"}
STAT_ZH = {
    "AttackPercent": "攻击%",
    "HealthPercent": "生命%",
    "DefensePercent": "防御%",
    "Attack": "固定攻",
    "Health": "固定血",
    "Defense": "固定防",
    "Speed": "速度",
    "EffectResistancePercent": "效果抗性%",
    "CriticalHitChancePercent": "暴击率%",
    "CriticalHitDamagePercent": "暴击伤害%",
    "EffectivenessPercent": "效果命中%",
    "DualAttackChancePercent": "夹攻率%",
}

# 以下模块级常量均从单一规则真源 references/gear_rules.json 初始化（保持向后兼容）
EXTENDED_SET_WHITELIST = set(_INITIAL_BUNDLE["extended_sets"])
PURE_OFFENSE_SETS = set(_INITIAL_BUNDLE["pure_offense_sets"])
RELAXED_PLUS0_SETS = set(_INITIAL_BUNDLE["relaxed_plus0_sets"])
DEFAULT_SCARCE_SETS = set(_INITIAL_BUNDLE["default_scarce_sets"])
SCARCE_SET_TOTAL_CUT = _INITIAL_BUNDLE["scarce_set_total_cut"]
SCARCE_SLOT_SET_CUT = _INITIAL_BUNDLE["scarce_slot_set_cut"]
ABUNDANT_SET_TOTAL_CUT = _INITIAL_BUNDLE["abundant_set_total_cut"]

# 固定值副词条集合（速度不属于固定值废条）
FLAT_SUBS = {"Attack", "Health", "Defense"}
# 百分比主属集合
PERCENT_MAIN_STATS = {
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
}

COHESIVE_STAT_CLUSTERS = _INITIAL_BUNDLE["cohesive_clusters"]
PURE_SUPPORT_QUARTET = set(_INITIAL_BUNDLE["pure_support_quartet"])
LEVEL_ES_BONUS_ANCHORS = dict(_INITIAL_BUNDLE["es_bonus_anchors"])
REFORGE_LV90_GAINS = dict(_INITIAL_BUNDLE["reforge_lv90_gains"])

# 默认 PvE 讨伐/远征/裂痕保护名单（未逐一核对现役编队前默认不动）
DEFAULT_PVE_PROTECTED = {
    "Sigret", "Furious", "Muwi", "Brieg", "Seaside Bellona", "Bellona",
    "Straze", "Vivian", "Cermia", "Immortal Wukong", "Cecilia",
    "Watcher Schuri", "Mascot Hazel", "Tamarinne", "Iseria", "Roana",
    "Adventurer Ras", "Sinful Angelica", "Commander Lorina", "Angelic Montmorancy",
}

NON_BOOTS_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring")
ALL_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")


def _as_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return False


def is_unknown_set(set_name: str, rules: dict[str, Any] | None = None) -> bool:
    """判断是否为官方新版本新增的未知套装 ID（不在当前 gear_rules.json sets.zh 中）。"""
    b = _get_rules_bundle(rules)
    return bool(set_name) and set_name not in b["set_zh"]


def set_display_name(set_name: str, rules: dict[str, Any] | None = None) -> str:
    """返回套装简体中文名；未知新套装自动标注提示防误杀。"""
    b = _get_rules_bundle(rules)
    if bool(set_name) and set_name not in b["set_zh"]:
        return f"未知新套装:{set_name}(请核对版本更新)"
    return b["set_zh"].get(set_name, set_name)


def is_in_storage(it: dict) -> bool:
    """准确判断装备是否位于装备保管箱（以布尔字段 storage 为准，避免字符串误判）。"""
    return _as_bool(it.get("storage", False))


def is_locked(it: dict) -> bool:
    """准确判断装备是否已锁定（同时兼容 locked 字段与 Fribbels 原始实时导出键 l）。"""
    return _as_bool(it.get("locked", False)) or _as_bool(it.get("l", False))


def check_herodata_freshness(
    fribbels_dir: str | None = None,
    stale_days: int = HERODATA_STALE_DAYS,
    now_ts: float | None = None,
) -> dict:
    """检查 Fribbels herodata.json 缓存是否过期，方便紧跟官方版本迭代。"""
    fdir = (fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "")).strip()
    if not fdir:
        return {
            "found": False,
            "path": "",
            "age_days": None,
            "is_stale": False,
            "message": "herodata.json: 未配置 E7_FRIBBELS_DIR（跳过缓存时效检测）",
        }
    hd_path = os.path.join(fdir, "data", "cache", "herodata.json")
    if not os.path.isfile(hd_path):
        return {
            "found": False,
            "path": hd_path,
            "age_days": None,
            "is_stale": False,
            "message": "herodata.json: 未在 Fribbels 目录找到缓存文件",
        }
    ref_now = time.time() if now_ts is None else now_ts
    age_days = max(0.0, (ref_now - os.path.getmtime(hd_path)) / 86400.0)
    is_stale = age_days > float(stale_days)
    if is_stale:
        msg = f"⚠️ herodata.json 已过期 {age_days:.1f} 天（>{stale_days}天阈值），建议启动 Fribbels 更新英雄与新套装元数据"
    else:
        msg = f"herodata.json 缓存距今 {age_days:.1f} 天（有效期内 <= {stale_days} 天）"
    return {
        "found": True,
        "path": hd_path,
        "age_days": round(age_days, 1),
        "is_stale": is_stale,
        "message": msg,
    }


def load_fribbels_meta(fribbels_dir: str | None = None) -> tuple[dict, dict]:
    """从 E7_FRIBBELS_DIR 加载 herodata.json 与简体中文译名表（缺失时降级为空字典）。"""
    fdir = fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "").strip()
    herodata: dict = {}
    zh_map: dict[str, str] = {}
    if not fdir:
        return herodata, zh_map

    hd_path = os.path.join(fdir, "data", "cache", "herodata.json")
    if os.path.isfile(hd_path):
        with open(hd_path, encoding="utf-8") as f:
            herodata = json.load(f)

    zh_path = os.path.join(fdir, "data", "locales", "zh", "translation.json")
    if os.path.isfile(zh_path):
        with open(zh_path, encoding="utf-8") as f:
            raw = json.load(f)

        def walk(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if isinstance(v, str):
                        zh_map[k] = v
                    else:
                        walk(v)

        walk(raw)
    return herodata, zh_map


def effective_level(it: dict) -> int:
    """解析装备真实评估等级：识别 Origin 赠装 esh1_*（标称 Lv56、实为 Lv78 主属档）。"""
    lv = int(it.get("level", 85) or 0)
    code = str(it.get("code", "") or "")
    if code.startswith("esh1_") and lv == 56:
        main = it.get("main") or {}
        mtype = main.get("type", "")
        mval = float(main.get("value", 0) or 0)
        is_lv78_main = (
            (mtype == "Speed" and mval >= 40)
            or (mtype in ("AttackPercent", "HealthPercent", "DefensePercent", "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent") and mval >= 60)
            or (mtype == "CriticalHitChancePercent" and mval >= 50)
            or (mtype == "Attack" and mval >= 475)
            or (mtype == "Defense" and mval >= 285)
            or (mtype == "Health" and mval >= 2450)
        )
        if is_lv78_main:
            return 78
    return lv


def calc_gs(it: dict, rules: dict[str, Any] | None = None) -> float:
    """经典副词条 Gear Score 计算（权重与固定值除数取自 gear_rules.json）。"""
    b = _get_rules_bundle(rules)
    weights = b["substat_gs_weights"]
    divisors = b["flat_gs_divisors"]
    gs = 0.0
    for s in it.get("substats", []):
        t, v = s["type"], float(s["value"])
        if t in weights:
            gs += v * weights[t]
        elif t in divisors and divisors[t] > 0:
            gs += v / divisors[t]
    return round(gs, 1)


def spd_sub(it: dict) -> float:
    return sum(float(s["value"]) for s in it.get("substats", []) if s["type"] == "Speed")


def _level_bonus_curve(lv: int, bundle: dict[str, Any] | None = None) -> tuple[float, float, float, float, float, float]:
    """按装备等级（70/78/85/88/90）返回主属性强化加分锚点。"""
    b = bundle if bundle is not None else _get_rules_bundle()
    anchors = b["es_bonus_anchors"]
    for threshold in sorted(anchors.keys(), reverse=True):
        if lv >= threshold:
            return anchors[threshold]
    min_lv = min(anchors.keys())
    scale = max(b["es_below_70_min_scale"], lv / float(min_lv))
    return tuple(round(x * scale, 2) for x in anchors[min_lv])


def _main_enhance_bonus(lv: int, enh: int, bundle: dict[str, Any] | None = None) -> float:
    """按装备等级与强化等级插值计算主属性加分。"""
    clamped = max(0, min(15, int(enh)))
    anchors = _level_bonus_curve(lv, bundle)
    idx = clamped // 3
    rem = clamped % 3
    if idx >= 5 or rem == 0:
        return float(anchors[min(idx, 5)])
    lo = anchors[idx]
    hi = anchors[idx + 1]
    return lo + (hi - lo) * (rem / 3.0)


def est_ingame_es(it: dict, rules: dict[str, Any] | None = None) -> float:
    """估算游戏内显示装备分数（ES）：副词条分(GS) + 按装备等级(70/78/85/88/90)与强化等级校准的主属加分。"""
    b = _get_rules_bundle(rules)
    gs = calc_gs(it, rules={"_compiled_bundle": b})
    eff_lv = effective_level(it)
    enh = int(it.get("enhance", 0))
    bonus = _main_enhance_bonus(eff_lv, enh, b)
    return round(gs + bonus, 1)


def _sub_rolls(sub: dict, eff_lv: int) -> int:
    """获取单条副词条跳数（优先读取导出 JSON 的 rolls 字段，缺省时按单跳上限反推下界）。"""
    raw_rolls = sub.get("rolls")
    if raw_rolls is not None:
        return max(1, int(raw_rolls))
    stype = sub.get("type", "")
    val = float(sub.get("value", 0) or 0)
    if stype in ("AttackPercent", "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent"):
        max_single = 9.0 if eff_lv >= 88 else 8.0
        return 2 if val > max_single else 1
    if stype == "Speed":
        max_single = 5.0
        return 2 if val > max_single else 1
    if stype == "CriticalHitChancePercent":
        max_single = 6.0 if eff_lv >= 88 else 5.0
        return 2 if val > max_single else 1
    if stype == "CriticalHitDamagePercent":
        max_single = 8.0 if eff_lv >= 88 else 7.0
        return 2 if val > max_single else 1
    if stype == "Attack":
        max_single = 50.0 if eff_lv >= 88 else 47.0
        return 2 if val > max_single else 1
    if stype == "Health":
        max_single = 230.0 if eff_lv >= 88 else 210.0
        return 2 if val > max_single else 1
    if stype == "Defense":
        max_single = 38.0 if eff_lv >= 88 else 35.0
        return 2 if val > max_single else 1
    return 1


def _estimate_rolls_for_reforge(sub: dict) -> int:
    """为 Lv85 -> Lv90 重铸预估副词条 rolls（优先读取显式 rolls，缺省时按常见单跳均值估算 1..6）。"""
    raw_rolls = sub.get("rolls")
    if raw_rolls is not None:
        return max(1, min(6, int(raw_rolls)))
    stype = sub.get("type", "")
    val = float(sub.get("value", 0) or 0)
    if stype == "Speed":
        if val <= 4:
            return 1
        if val <= 7:
            return 2
        if val <= 11:
            return 3
        if val <= 14:
            return 4
        return 5
    if stype in ("AttackPercent", "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent"):
        thresholds = (8, 14, 20, 26, 32)
    elif stype == "CriticalHitChancePercent":
        thresholds = (5, 9, 13, 17, 21)
    elif stype == "CriticalHitDamagePercent":
        thresholds = (7, 13, 19, 25, 31)
    elif stype == "Attack":
        thresholds = (47, 90, 135, 180, 225)
    elif stype == "Health":
        thresholds = (210, 410, 610, 810, 1010)
    elif stype == "Defense":
        thresholds = (35, 68, 102, 135, 168)
    else:
        return 1
    for idx, bound in enumerate(thresholds, start=1):
        if val <= bound:
            return idx
    return 6


def is_gaveleets(it: dict) -> bool:
    """识别深渊 85 级不可重铸特装（Gaveleet's 系列，对齐 Fribbels reforge.js/augmenter.py）。"""
    if effective_level(it) != 85:
        return False
    name = str(it.get("name") or "").strip().lower()
    if not name:
        return False
    return SequenceMatcher(None, "gaveleet's", name).ratio() > 0.45 or "gaveleet" in name


def is_reforgeable(it: dict) -> bool:
    """判断装备是否属于可重铸 Lv85 装备（排除深渊 Gaveleet's 等不可重铸特装与显式 reforgeable=False/0）。"""
    if effective_level(it) != 85:
        return False
    if is_gaveleets(it):
        return False
    if "reforgeable" in it and it["reforgeable"] is not None and not _as_bool(it["reforgeable"]):
        return False
    return True


def is_reforgeable_now(it: dict) -> bool:
    """判断装备当前是否可立即重铸（可重铸 Lv85 且已满 +15）。"""
    return is_reforgeable(it) and int(it.get("enhance", 0)) == 15


def estimate_reforged_lv90(it: dict, rules: dict[str, Any] | None = None) -> tuple[float, float, int]:
    """
    计算装备重铸至 Lv90 后的预期 (reforged_gs, reforged_es, reforged_spd)：
    - 仅可重铸 Lv85 且 +15 装备可重铸：按各词条 rolls 查官方 Lv90 增量表（速度 rolls 1->0, 2->1, 3->2, 4->3, 5+->4），
      主属性加分取 Lv90 标准 +27.5；
    - Lv88/Lv90/<=Lv84、不可重铸特装（如深渊 Gaveleet's）或未满 +15 装备不可重铸，原样返回当前 (gs, es, spd)。
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    gs = calc_gs(it, rules=r_wrap)
    es = est_ingame_es(it, rules=r_wrap)
    spd = int(round(spd_sub(it)))
    if not is_reforgeable_now(it):
        return gs, es, spd

    reforged_subs = []
    reforged_spd = 0.0
    gains_tbl = b["reforge_lv90_gains"]
    for s in it.get("substats", []):
        stype = s.get("type", "")
        val = float(s.get("value", 0) or 0)
        rolls = _estimate_rolls_for_reforge(s)
        gain = gains_tbl.get(stype, {}).get(rolls, 0)
        new_val = val + gain
        reforged_subs.append({"type": stype, "value": new_val})
        if stype == "Speed":
            reforged_spd += new_val

    reforged_gs = calc_gs({"substats": reforged_subs}, rules=r_wrap)
    reforged_es = round(reforged_gs + b["es_bonus_anchors"][90][5], 1)
    return reforged_gs, reforged_es, int(round(reforged_spd))


def _explicit_stat_rolls(it: dict, stat_type: str) -> int | None:
    """若导出数据显式携带指定词条 rolls，则返回整数跳数，否则返回 None。"""
    for s in it.get("substats", []):
        if s.get("type") == stat_type and s.get("rolls") is not None:
            return int(s["rolls"])
    return None


def _extract_set_total(val) -> int:
    if isinstance(val, dict):
        return int(val.get("total", 0))
    if isinstance(val, (tuple, list)) and val:
        return int(val[0])
    return int(val or 0)


def compute_inventory_stats(items: list[dict]) -> tuple[dict[str, int], dict[str, int], dict[tuple[str, str], int]]:
    """实时统计全账号套装总件数、套装 +15 件数与套装×部位件数（覆盖背包+保管箱+已穿戴）。"""
    set_counts: Counter[str] = Counter()
    set_p15_counts: Counter[str] = Counter()
    slot_set_counts: Counter[tuple[str, str]] = Counter()
    for it in items:
        sname = it.get("set", "")
        gear = it.get("gear", "")
        if not sname:
            continue
        set_counts[sname] += 1
        if int(it.get("enhance", 0)) >= 15:
            set_p15_counts[sname] += 1
        if gear:
            slot_set_counts[(sname, gear)] += 1
    return dict(set_counts), dict(set_p15_counts), dict(slot_set_counts)


@dataclass
class AccountProfile:
    """
    通用账号动态校准画像（随账号成长自动收紧阈值，零硬编码个人静态数字）：
    - stage: early / mid_late / endgame（按全号 Lv85+15 GS 中位与 Lv90 件数自动判定）；
    - reforge_cull_es: +15 重铸淘汰 ES 线（early 74.0 / mid_late 80.0 / endgame 84.0）；
    - plus0_strictness_delta: +0 严格度动态微调（early -1.0 / mid_late 0.0 / endgame +1.0）；
    - slot_spd_protect: 各部位动态速度保护线（按全号各部位 Top-5 副速分布动态校准，短板自动留 >=12，成熟部位自动上浮）；
    - set_counts / set_p15_counts / slot_set_counts: 实时套装与部位稀缺度统计。
    """

    stage: str = "mid_late"
    lv85_plus_p15_count: int = 0
    lv90_count: int = 0
    median_gs_85plus_p15: float = 0.0
    reforge_cull_es: float = 80.0
    plus0_strictness_delta: float = 0.0
    slot_spd_protect: dict[str, int] = field(default_factory=dict)
    slot_top5_spd: dict[str, list[int]] = field(default_factory=dict)
    set_counts: dict[str, int] = field(default_factory=dict)
    set_p15_counts: dict[str, int] = field(default_factory=dict)
    slot_set_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    has_inventory_stats: bool = False

    @classmethod
    def for_stage(cls, stage: str = "mid_late", rules: dict[str, Any] | None = None) -> "AccountProfile":
        b = _get_rules_bundle(rules)
        stages_cfg = b["account_stages"]["stages"]
        norm = stage if stage in stages_cfg else "mid_late"
        cfg = stages_cfg[norm]
        return cls(
            stage=norm,
            reforge_cull_es=float(cfg["reforge_cull_es"]),
            plus0_strictness_delta=float(cfg["plus0_strictness_delta"]),
            slot_spd_protect={k: int(v) for k, v in cfg["default_slot_spd_protect"].items()},
            has_inventory_stats=False,
        )

    @classmethod
    def from_items(cls, items: list[dict], rules: dict[str, Any] | None = None) -> "AccountProfile":
        """根据账号完整导出装备列表动态计算练度分档、部位速度保护线与套装稀缺度（阈值取自 gear_rules.json）。"""
        b = _get_rules_bundle(rules)
        r_wrap = {"_compiled_bundle": b}
        acct_cfg = b["account_stages"]
        cls_cfg = acct_cfg["classification"]
        stages_cfg = acct_cfg["stages"]
        cal_cfg = acct_cfg["slot_top5_calibration"]

        set_counts, set_p15_counts, slot_set_counts = compute_inventory_stats(items)

        p15_85plus = [
            it for it in items
            if int(it.get("enhance", 0)) >= 15 and effective_level(it) >= 85
        ]
        lv90_count = sum(1 for it in items if effective_level(it) >= 90)
        gs_values = [calc_gs(it, rules=r_wrap) for it in p15_85plus]
        median_gs = round(float(statistics.median(gs_values)), 1) if gs_values else 0.0

        # 1) 动态账号练度分档
        early_c = cls_cfg["early"]
        end_c = cls_cfg["endgame"]
        if (
            lv90_count < int(early_c["lv90_lt"])
            or len(p15_85plus) < int(early_c["lv85_plus_p15_lt"])
            or (median_gs < float(early_c["low_median_gs_lt"]) and lv90_count < int(early_c["low_median_lv90_lt"]))
        ):
            stage = "early"
        elif (
            (lv90_count >= int(end_c["high_lv90_ge"]) and median_gs >= float(end_c["high_median_gs_ge"]))
            or (lv90_count >= int(end_c["very_high_lv90_ge"]) and median_gs >= float(end_c["very_high_median_gs_ge"]))
        ):
            stage = "endgame"
        else:
            stage = "mid_late"

        st_cfg = stages_cfg[stage]
        reforge_cull_es = float(st_cfg["reforge_cull_es"])
        plus0_delta = float(st_cfg["plus0_strictness_delta"])

        # 2) 动态部位速度保护线（按全号各部位 Top-5 副速分布动态校准）
        slot_top5_spd: dict[str, list[int]] = {}
        slot_spd_protect: dict[str, int] = {}
        bins = cal_cfg["bins"]
        above_max = int(cal_cfg["above_max_protect_spd"])
        for sl in NON_BOOTS_SLOTS:
            spds = sorted(
                (int(round(spd_sub(it))) for it in items if it.get("gear") == sl),
                reverse=True,
            )
            top5 = spds[:5]
            slot_top5_spd[sl] = top5
            fifth = top5[4] if len(top5) >= 5 else (top5[-1] if top5 else 0)
            if stage == "early":
                protect = int(bins[0]["protect_spd"])
            else:
                protect = above_max
                for entry in bins:
                    if fifth <= int(entry["max_fifth"]):
                        protect = int(entry["protect_spd"])
                        break
            slot_spd_protect[sl] = protect
        slot_spd_protect["Boots"] = (
            int(cal_cfg["boots_early_protect_spd"])
            if stage == "early"
            else int(cal_cfg["boots_default_protect_spd"])
        )
        slot_top5_spd["Boots"] = sorted(
            (int(round(spd_sub(it))) for it in items if it.get("gear") == "Boots"),
            reverse=True,
        )[:5]

        return cls(
            stage=stage,
            lv85_plus_p15_count=len(p15_85plus),
            lv90_count=lv90_count,
            median_gs_85plus_p15=median_gs,
            reforge_cull_es=reforge_cull_es,
            plus0_strictness_delta=plus0_delta,
            slot_spd_protect=slot_spd_protect,
            slot_top5_spd=slot_top5_spd,
            set_counts=set_counts,
            set_p15_counts=set_p15_counts,
            slot_set_counts=slot_set_counts,
            has_inventory_stats=bool(items),
        )

    def slot_speed_protect(self, gear: str) -> int:
        default_cut = 12 if gear in ("Weapon", "Helmet") else 13
        return int(self.slot_spd_protect.get(gear, default_cut))


def classify_scarcity(
    set_name: str,
    gear: str,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> str:
    """
    判定当前套装×部位的动态稀缺等级：
    - unknown: 官方新版本未知套装 ID（不在 gear_rules.json sets.zh），最高优先级保护绝不误杀；
    - scarce: 套装总件数 < 30 或 套装×部位件数 <= 2（无实盘统计时回退 default_scarce）；
    - abundant: 套装总件数 >= 100（严格执行止损线）；
    - normal: 常规套装。
    """
    b = _get_rules_bundle(rules)
    if bool(set_name) and set_name not in b["set_zh"]:
        return "unknown"

    eff_sc = set_counts if set_counts is not None else (
        profile.set_counts if (profile is not None and profile.has_inventory_stats) else None
    )
    eff_ssc = slot_set_counts if slot_set_counts is not None else (
        profile.slot_set_counts if (profile is not None and profile.has_inventory_stats) else None
    )

    if eff_sc is not None or eff_ssc is not None:
        total_cnt = _extract_set_total(eff_sc.get(set_name, 0)) if eff_sc is not None else None
        slot_cnt = int(eff_ssc.get((set_name, gear), 0)) if eff_ssc is not None else None
        if (total_cnt is not None and total_cnt < b["scarce_set_total_cut"]) or (
            slot_cnt is not None and slot_cnt <= b["scarce_slot_set_cut"]
        ):
            return "scarce"
        if total_cnt is not None and total_cnt >= b["abundant_set_total_cut"]:
            return "abundant"
        return "normal"

    if set_name in b["default_scarce_sets"]:
        return "scarce"
    return "normal"


def is_strong_set_main_conflict(
    set_name: str, main_type: str, rules: dict[str, Any] | None = None
) -> bool:
    """检测套装 × 主属性强冲突胚。"""
    b = _get_rules_bundle(rules)
    if set_name == "TorrentSet" and main_type in b["torrent_mains"]:
        return True
    if set_name in b["pure_offense_sets"] and main_type in b["pure_offense_mains"]:
        return True
    return False


def has_eff_res_fork(it: dict, eff_lv: int | None = None) -> bool:
    """仅在 +6 及以上且命中与抗性双向均有跳点（rolls >= 2）时判定分叉止损。"""
    enh = int(it.get("enhance", 0))
    if enh < 6:
        return False
    lv = effective_level(it) if eff_lv is None else eff_lv
    eff_sub = next((s for s in it.get("substats", []) if s.get("type") == "EffectivenessPercent"), None)
    res_sub = next((s for s in it.get("substats", []) if s.get("type") == "EffectResistancePercent"), None)
    if not eff_sub or not res_sub:
        return False
    return _sub_rolls(eff_sub, lv) >= 2 and _sub_rolls(res_sub, lv) >= 2


def _main_compatible_with_cluster(gear: str, main_type: str, cluster: set[str]) -> bool:
    """校验右三件主属性（速度鞋或百分比主属）是否与目标词条方向兼容。"""
    if gear not in ("Necklace", "Ring", "Boots"):
        return True
    if main_type == "Speed":
        return "Speed" in cluster or True
    if main_type in PERCENT_MAIN_STATS:
        return main_type in cluster
    return False


def has_three_cohesive_non_flat(it: dict, rules: dict[str, Any] | None = None) -> bool:
    """校验装备的 3 条非固定副词条是否同向协同（且与右三件主属兼容）。"""
    b = _get_rules_bundle(rules)
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    non_flat = {s["type"] for s in it.get("substats", []) if s.get("type") not in FLAT_SUBS}
    if len(non_flat) < 3:
        return False
    for cluster in b["cohesive_clusters"]:
        if non_flat.issubset(cluster) and _main_compatible_with_cluster(gear, main_type, cluster):
            return True
    return False


def has_plus0_synergy(it: dict, rules: dict[str, Any] | None = None) -> bool:
    """判定 +0 85 红胚是否具备有效词条协同（纯辅助 血%+防%+命%+抗% 显式保留）。"""
    b = _get_rules_bundle(rules)
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    non_flat = {s["type"] for s in it.get("substats", []) if s.get("type") not in FLAT_SUBS}

    quartet = b["pure_support_quartet"]
    # 纯辅助 血%+防%+命%+抗% 在 +0 明确保留（不按命中+抗性冲突否决）
    if quartet.issubset(non_flat) and _main_compatible_with_cluster(
        gear, main_type, quartet | {"Speed"}
    ):
        return True

    for cluster in b["cohesive_clusters"]:
        if len(non_flat & cluster) >= 3 and _main_compatible_with_cluster(gear, main_type, cluster):
            return True
    return False


def _track_a_thresholds(
    it: dict,
    eff_lv: int,
    scarcity: str = "normal",
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> tuple[dict[int, float], dict[int, float]]:
    """计算轨道 A 绿灯 / 黄灯阈值（严格遵循品质判断优先于等级判断，并叠加账号练度 +0 严格度）。"""
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    rank = it.get("rank", "Epic")
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    delta0 = profile.plus0_strictness_delta if profile is not None else 0.0

    if rank == "Heroic":
        green = dict(b["heroic_green"])
        yellow = dict(b["heroic_yellow"])
        c0 = round(green[0] + delta0, 1)
        green[0] = c0
        yellow[0] = round(yellow[0] + delta0, 1)
        return green, yellow

    if eff_lv >= 88:
        green = dict(b["epic88_green"])
        yellow = dict(b["epic88_yellow"])
        green[0] = round(green[0] + delta0, 1)
        yellow[0] = round(yellow[0] + delta0, 1)
        return green, yellow

    # 85 级传说红装：+0 区分稀缺高价值套/速度鞋(25)、有协同(26)、无协同普通套(28)
    relaxed_sets = b["relaxed_plus0_sets"]
    p0_cfg = b["epic85_p0"]
    relaxed_set = (set_name in relaxed_sets and scarcity != "abundant") or scarcity in ("scarce", "unknown")
    if (relaxed_set and (set_name in relaxed_sets or has_plus0_synergy(it, rules=r_wrap))) or (
        gear == "Boots" and main_type == "Speed"
    ):
        base0 = p0_cfg["relaxed_or_speed_boots"]
    elif has_plus0_synergy(it, rules=r_wrap):
        base0 = p0_cfg["synergy"]
    else:
        base0 = p0_cfg["no_synergy"]
    cut0 = round(base0 + delta0, 1)

    green = {0: cut0, **b["epic85_green"]}
    yellow = {0: cut0, **b["epic85_yellow"]}
    return green, yellow


def detect_cross_archetypes(
    it: dict,
    yellow_cut: float | None = None,
    rules: dict[str, Any] | None = None,
    *,
    eval_es: float | None = None,
) -> list[str]:
    """
    检测 K1–K8 跨界与未来角色保底原型（双门槛收紧版，参数取自 gear_rules.json）：
    - K1–K7 必须同时满足：阶段 >= +6、达到该阶段轨道 A 黄灯分（稀缺套同步享 scarce_tol 宽容）、套装/主属兼容、无命抗双向分叉、
      且核心单条达到 +6 >= 12% / +9 >= 16% / +12 >= 20%；
    - 仅 K8 单条极值怪允许无视黄灯分直接保底。
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    k_cfg = b["k_cfg"]
    common_cfg = k_cfg["common"]
    eff_lv = effective_level(it)
    enh = int(it.get("enhance", 0))
    stage = 15 if enh >= 15 else (enh // 3) * 3
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    es = est_ingame_es(it, rules=r_wrap) if eval_es is None else float(eval_es)

    subs = {s["type"]: float(s["value"]) for s in it.get("substats", [])}
    atk = subs.get("AttackPercent", 0.0)
    hp = subs.get("HealthPercent", 0.0)
    df = subs.get("DefensePercent", 0.0)
    cr = subs.get("CriticalHitChancePercent", 0.0)
    cd = subs.get("CriticalHitDamagePercent", 0.0)
    spd = subs.get("Speed", 0.0)
    eff = subs.get("EffectivenessPercent", 0.0)
    res = subs.get("EffectResistancePercent", 0.0)
    hits: list[str] = []

    if yellow_cut is None:
        _, y_map = _track_a_thresholds(it, eff_lv, rules=r_wrap)
        yellow_cut = y_map[stage]

    is_right = gear in ("Necklace", "Ring", "Boots")
    flat_right = is_right and main_type in FLAT_SUBS
    strong_conflict = is_strong_set_main_conflict(set_name, main_type, rules=r_wrap)
    w_cr = b["substat_gs_weights"].get("CriticalHitChancePercent", 1.6)
    w_cd = b["substat_gs_weights"].get("CriticalHitDamagePercent", 1.14)
    w_spd = b["substat_gs_weights"].get("Speed", 2.0)

    min_stage = int(common_cfg["min_stage"])
    require_yellow = bool(common_cfg.get("require_yellow_es", True))
    es_ok = (es >= yellow_cut) if require_yellow else True

    if stage >= min_stage and es_ok and not flat_right and not strong_conflict and not has_eff_res_fork(it, eff_lv):
        core_cuts = b["k_core_cuts"]
        core_cut = core_cuts.get(stage, core_cuts[max(k for k in core_cuts if k <= stage)])

        # K1 必暴核
        k1 = k_cfg["K1"]
        if (
            (cr == 0 if k1.get("cr_must_be_zero", True) else True)
            and max(atk, cd) >= core_cut
            and (atk + cd) >= max(float(k1["sum_min_base"]), core_cut + float(k1["sum_min_core_offset"]))
            and set_name not in k1["excluded_sets"]
            and (not is_right or main_type not in k1["excluded_right_mains"])
        ):
            hits.append(k1["label"])

        # K2 无暴攻核/引爆
        k2 = k_cfg["K2"]
        if (
            (cr == 0 if k2.get("cr_must_be_zero", True) else True)
            and (cd == 0 if k2.get("cd_must_be_zero", True) else True)
            and atk >= core_cut
            and (hp + df + spd * w_spd + eff + res) >= float(k2["support_sum_min"])
            and set_name not in k2["excluded_sets"]
            and (not is_right or main_type not in k2["excluded_right_mains"])
        ):
            hits.append(k2["label"])

        # K3 血核双暴
        k3 = k_cfg["K3"]
        if (
            (atk == 0 if k3.get("atk_must_be_zero", True) else True)
            and hp >= core_cut
            and (cr * w_cr + cd * w_cd) >= float(k3["crit_score_min"])
            and set_name not in k3["excluded_sets"]
            and (not is_right or main_type not in k3["excluded_right_mains"])
        ):
            hits.append(k3["label"])

        # K4 防核体系
        k4 = k_cfg["K4"]
        k4_crit = (cr * w_cr + cd * w_cd) >= float(k4["crit_score_min"])
        k4_tank = (hp + res) >= float(k4["tank_sum_min"])
        k4_main_ok = not is_right or (
            main_type not in k4["excluded_right_mains"]
            and (k4_crit or main_type not in k4["tank_only_excluded_right_mains"])
        )
        if df >= core_cut and (k4_crit or k4_tank) and set_name not in k4["excluded_sets"] and k4_main_ok:
            hits.append(k4["label"])

        # K5 命中输出
        k5 = k_cfg["K5"]
        if (
            eff >= core_cut
            and (spd >= float(k5["min_spd"]) or atk >= float(k5["min_atk"]) or (cr * w_cr + cd * w_cd) >= float(k5["min_crit_score"]))
            and set_name not in k5["excluded_sets"]
            and (not is_right or main_type not in k5["excluded_right_mains"])
        ):
            hits.append(k5["label"])

        # K6 抗性反手
        k6 = k_cfg["K6"]
        sec_min = float(k6["secondary_min"])
        sec_ok = any(subs.get(st_key, 0.0) >= sec_min for st_key in k6["secondary_stats"])
        if (
            res >= core_cut
            and sec_ok
            and set_name not in k6["excluded_sets"]
            and (not is_right or main_type not in k6["excluded_right_mains"])
        ):
            hits.append(k6["label"])

        # K7 输出套全肉散件
        k7 = k_cfg["K7"]
        if (
            set_name in k7["allowed_sets"]
            and max(hp, df) >= core_cut
            and (hp + df + res + eff) >= float(k7["bulk_sum_min"])
            and (not is_right or main_type in k7["allowed_right_mains"])
        ):
            hits.append(k7["label"])

    # K8 单条极值怪：唯一允许无视黄灯分直接保底的原型
    k8 = k_cfg["K8"]
    k8_t = k8["thresholds_le_9"] if stage <= 9 else k8["thresholds_gt_9"]
    max_pct = max([atk, hp, df, eff, res], default=0.0)
    if (
        max_pct >= float(k8_t["pct"])
        or cd >= float(k8_t["cd"])
        or cr >= float(k8_t["cr"])
        or spd >= float(k8_t["spd"])
    ):
        hits.append(k8["label"])

    return hits


def _evaluate_track_b(
    it: dict,
    eff_lv: int,
    stage: int,
    spd: float,
    es: float | None = None,
    flat_sub_count: int | None = None,
    plus0_delta: float = 0.0,
    rules: dict[str, Any] | None = None,
) -> tuple[str | None, bool]:
    """
    轨道 B（赌一速防误杀 + 消除 3 速倒挂 v2.1，阈值全部取自 gear_rules.json）：
    - 所有鞋子（Boots）均不进轨道 B；
    - <=Lv84 的 +0 胚子仅 4 速红/紫允许进入；
    - 右三件固定主属仅 4 速起、+3 不跳速即止，一旦 +9 >= 11 或 +12 >= 13 绝不止损；
    - +0 武器/头盔全套装：85 红 >=3 速（若含双固定值则要求 >=4 速），85 紫 >=3 速（试 +3）；
    - +0 衣服/项链/戒指全套装：>=4 速直接进；3 速仅在「<=1 固定值且 估ES >= 28.0(+delta)」时允许进赌速观察；
    - +3/+6/+9/+12：速度套红 6/8/10/12；非速红 7/10/12/14；紫武/头 6/9/12/12；紫衣/链/戒 7/11/12/12（+9 全非鞋 >=12 速保护）。
    返回: (spd_verdict, is_hard_protected_flat_right)
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    gear = it.get("gear", "Weapon")
    if gear in b["track_b_exclude_slots"]:
        return None, False

    rank = it.get("rank", "Epic")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    is_speed_set = set_name == "SpeedSet"
    is_wh = gear in ("Weapon", "Helmet")
    flat_right = gear in ("Necklace", "Ring") and main_type in FLAT_SUBS

    if es is None:
        es = est_ingame_es(it, rules=r_wrap)
    if flat_sub_count is None:
        flat_sub_count = sum(1 for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)

    fr = b["track_b_flat_right"]
    if flat_right:
        if stage == 0:
            req0 = int(fr["plus0_min_spd"])
            if spd >= req0:
                return f"🔥赌速达标(右三固值{req0}速起赌，当前{int(spd)}速 >= +0红线{req0}速)", False
            return None, False
        if stage == 3:
            req3 = int(fr["plus3_min_spd"])
            min_rolls = int(fr["plus3_min_rolls"])
            explicit_rolls = _explicit_stat_rolls(it, "Speed")
            jumped = (explicit_rolls >= min_rolls and spd >= req3) if explicit_rolls is not None else (spd >= req3)
            if jumped:
                return f"🔥赌速达标(右三固值+3已跳速，当前{int(spd)}速)", False
            return None, False
        if stage == 6:
            cut6 = int(fr["plus6_speed_set_min_spd"] if is_speed_set else fr["plus6_other_set_min_spd"])
            if spd >= cut6:
                return f"🔥赌速达标(右三固值当前{int(spd)}速 >= +6红线{cut6}速)", False
            return None, False
        if stage == 9:
            cut9 = int(fr["plus9_hard_protect_min_spd"])
            if spd >= cut9:
                return f"🔥赌速达标(右三固值+9达{int(spd)}速 >= {cut9}速绝不止损线)", True
            return None, False
        if stage >= 12:
            cut = int(fr["plus12_hard_protect_min_spd"] if stage == 12 else fr["plus15_hard_protect_min_spd"])
            if spd >= cut:
                return f"🔥赌速达标(右三固值+{stage}达{int(spd)}速 >= {cut}速绝不止损线)", True
            return None, False

    # +0 赌速解倒挂规则
    p0 = b["track_b_plus0"]
    if stage == 0:
        if eff_lv <= 84:
            req_low = int(p0["lv84_or_lower_min_spd"])
            if spd >= req_low:
                return f"🔥赌速达标(Lv{eff_lv}<=84 {req_low}速起赌，当前{int(spd)}速 >= +0红线{req_low}速)", False
            return None, False

        if is_wh:
            if rank == "Epic":
                req = int(p0["epic_wh_dual_flat_min_spd"] if flat_sub_count >= 2 else p0["epic_wh_min_spd"])
                if spd >= req:
                    extra = f"（含双固值要求>={req}速）" if flat_sub_count >= 2 else ""
                    return f"🔥赌速达标(武/头当前{int(spd)}速 >= +0红线{req}速{extra})", False
                return None, False
            # 85 紫武/头放开 3 速起赌（试 +3）
            req_h_wh = int(p0["heroic_wh_min_spd"])
            if spd >= req_h_wh:
                return f"🔥赌速达标(紫装武/头当前{int(spd)}速 >= +0红线{req_h_wh}速，试+3)", False
            return None, False

        # 衣服 / 项链 / 戒指（非固值主属）：全套装统一口径
        if rank == "Epic":
            req_eo = int(p0["epic_other_min_spd"])
            if spd >= req_eo:
                return f"🔥赌速达标(当前{int(spd)}速 >= +0红线{req_eo}速)", False
            obs = p0["epic_other_3spd_high_es"]
            spd3_es_cut = round(float(obs["base_es_cut"]) + plus0_delta, 1)
            if spd >= int(obs["min_spd"]) and flat_sub_count <= int(obs["max_flat_subs"]) and es >= spd3_es_cut:
                return f"🔥赌速达标(3速高分观察：<={int(obs['max_flat_subs'])}固值且估ES={es} >= {spd3_es_cut})", False
            return None, False

        # 85 紫装衣服/项链/戒指仅 4 速起
        req_ho = int(p0["heroic_other_min_spd"])
        if spd >= req_ho:
            return f"🔥赌速达标(紫装当前{int(spd)}速 >= +0红线{req_ho}速)", False
        return None, False

    # +3 / +6 / +9 / +12 / +15 阶段赌速线
    mid = b["track_b_mid"]
    if rank == "Epic":
        spd_cuts = mid["epic_speed_set"] if is_speed_set else mid["epic_other_set"]
    else:
        spd_cuts = mid["heroic_wh"] if is_wh else mid["heroic_other"]

    cut = spd_cuts[stage]
    if spd >= cut:
        return f"🔥赌速达标(当前{int(spd)}速 >= +{stage}红线{cut}速)", False
    return None, False


def _disposal_hint(enh: int, eff_lv: int) -> str:
    """Origin 真实废胚处理建议：+0 Lv85 垃圾萃取，+3~+12 失败废胚出售换金币+强化粉。"""
    if enh == 0:
        return "萃取" if eff_lv >= 85 else "出售或萃取"
    return "出售换金币+强化粉"


def _stat_gs_value(stype: str, val: float, bundle: dict[str, Any]) -> float:
    weights = bundle["substat_gs_weights"]
    divisors = bundle["flat_gs_divisors"]
    if stype in weights:
        return val * weights[stype]
    if stype in divisors and divisors[stype] > 0:
        return val / divisors[stype]
    return 0.0


def _best_cluster_for_substats(
    subs: list[dict],
    gear: str,
    main_type: str,
    set_name: str,
    bundle: dict[str, Any],
    *,
    forbidden_stats: set[str] | None = None,
    occupied_stats: set[str] | None = None,
    allow_speed_target: bool = False,
    protected_stats: set[str] | None = None,
) -> set[str]:
    """根据给定副词条列表、部位主属与套装，挑选得分最高且存在合法可洗词条的同向协同簇（尊重套装核心定位与禁洗速度规则）。"""
    best_cluster: set[str] = set()
    best_score = -1.0
    forb = forbidden_stats or set()
    occ = occupied_stats or set()
    prot = protected_stats or set()
    present_protected = {s.get("type", "") for s in subs if s.get("type", "") in prot}
    offense_sets = {"DestructionSet", "CriticalSet", "AttackSet", "PenetrationSet", "FervorSet", "TorrentSet", "RageSet"}
    tank_sets = {"HealthSet", "DefenseSet", "CounterSet", "LifestealSet", "ProtectionSet", "InjurySet"}
    for cluster in bundle["cohesive_clusters"]:
        if not _main_compatible_with_cluster(gear, main_type, cluster):
            continue
        matched = [s for s in subs if s.get("type") in cluster and s.get("type") not in FLAT_SUBS]
        cnt = len(matched)
        gs_sum = sum(_stat_gs_value(s.get("type", ""), float(s.get("value", 0) or 0), bundle) for s in matched)
        bonus = 0.0
        if occupied_stats is not None:
            has_legal_fill = any(
                st not in FLAT_SUBS
                and st not in forb
                and st != main_type
                and st not in occ
                and (allow_speed_target or st != "Speed")
                for st in cluster
            )
            if has_legal_fill:
                bonus += 50.0
        if present_protected:
            prot_hits = len(present_protected & cluster)
            bonus += prot_hits * 120.0
        if set_name in offense_sets and ("CriticalHitDamagePercent" in cluster or "AttackPercent" in cluster):
            bonus += 6.0
        if set_name in tank_sets and ("HealthPercent" in cluster or "DefensePercent" in cluster):
            bonus += 4.0
        if set_name in ("HitSet", "WeakeningSet") and "EffectivenessPercent" in cluster:
            bonus += 12.0
        if set_name == "ResistSet" and "EffectResistancePercent" in cluster:
            bonus += 12.0
        score = cnt * 100.0 + gs_sum + bonus
        if score > best_score:
            best_score = score
            best_cluster = cluster
    return best_cluster


def recommend_mod_gem(
    it: dict,
    rules: dict[str, Any] | None = None,
    *,
    allow_speed_target: bool | None = None,
) -> dict[str, Any]:
    """
    属性变换石（上级变换石 Greater Mod Gem）分析与潜能评分引擎（v2.2，规则取自 gear_rules.json mod_gem）：
    - 严格拆分 Lv90（reforged_greater_ranges）与 Lv88/未重铸 Lv85（unreforged_greater_ranges）双表，支持 rolls=1..6 不截断；
    - 禁洗速度铁律：默认禁止将 Speed 作为 target_stat（除非显式 allow_speed_target=True）；禁止洗掉未锁定的 Speed；
      已锁定 modified=True 槽位本身为 Speed 时，禁止诱导洗成其他属性，也禁止为 <1.5 速微小提升重洗；
    - 尊重套装核心定位（命中套不洗命中、抗性套不洗抗性、暴击/毁灭套不洗双暴等）；
    - 扣减源词条净收益门槛：需同时满足 effective_gs_gain >= 4.0 且 net_total_gs_delta >= -2.0；
      已改装重洗槽位额外要求 net_total_gs_delta >= 3.0；
    - 过滤 Lv<=84 旧装、低品质装、紫装 +0、以及 +0~+6 半成品；+9/+12 仅过黄/绿线且 rolls==1 单废条给潜力提示，
      rolls==2 仅限 +15 高分/高速主力装。
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    mg_cfg = b["mod_gem"]
    forbidden_map = b["mod_gem_forbidden"]
    set_protected_map = b["mod_gem_set_protected"]
    tiers_cfg = mg_cfg["roll_efficiency_tiers"]
    roll_quality = float(mg_cfg.get("expected_roll_quality", 0.50))
    allow_spd = (
        bool(mg_cfg.get("allow_speed_target_default", False))
        if allow_speed_target is None
        else bool(allow_speed_target)
    )
    min_eff_gain = float(mg_cfg.get("min_effective_gs_gain", 4.0))
    min_net_delta = float(mg_cfg.get("min_net_total_gs_delta", -2.0))
    min_remod_delta = float(mg_cfg.get("min_remod_net_total_gs_delta", 3.0))
    min_remod_spd_gain = float(mg_cfg.get("min_remod_speed_gain", 1.5))

    eff_lv = effective_level(it)
    rank = it.get("rank", "Epic")
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    enh = int(it.get("enhance", 0))
    subs = list(it.get("substats", []))
    total_gs = calc_gs(it, rules=r_wrap)
    spd = int(round(spd_sub(it)))
    _, ref_es, _ = estimate_reforged_lv90(it, rules=r_wrap)

    use_reforged_table = eff_lv >= 90
    range_tier = "reforged" if use_reforged_table else "unreforged"
    ranges_tbl = b["mod_gem_reforged_ranges"] if use_reforged_table else b["mod_gem_unreforged_ranges"]
    reforged_ranges_tbl = b["mod_gem_reforged_ranges"]

    empty_res: dict[str, Any] = {
        "eligible": False,
        "recommended": False,
        "high_mod_potential": False,
        "range_tier": range_tier,
        "locked_to_modified_slot": False,
        "modified_slot_index": None,
        "source_index": None,
        "source_stat": "",
        "source_stat_zh": "",
        "source_value": 0.0,
        "source_rolls": 0,
        "target_stat": "",
        "target_stat_zh": "",
        "expected_range": None,
        "expected_value": 0.0,
        "tier": "none",
        "tier_label": "",
        "pre_mod_effective_gs": total_gs,
        "post_mod_effective_gs": total_gs,
        "effective_gs_gain": 0.0,
        "pre_mod_total_gs": total_gs,
        "post_mod_total_gs": total_gs,
        "net_total_gs_delta": 0.0,
        "post_mod_reforged_es": ref_es,
        "warning": "",
        "suggestion": "",
        "fribbels_hint": "可联动 fribbels_optimize(use_substat_mods=True) 在全员配装时自动模拟上级变换石增益",
    }
    if not subs:
        return empty_res
    if rank not in ("Epic", "Heroic"):
        empty_res["suggestion"] = "低品质装备不建议使用属性变换石"
        return empty_res
    if eff_lv <= 84:
        empty_res["suggestion"] = f"Lv{eff_lv}<=84 旧装不建议使用属性变换石"
        return empty_res
    if rank == "Heroic" and enh == 0:
        empty_res["suggestion"] = "紫装 +0 尚未开启第 4 条副词条，暂不评估属性变换石"
        return empty_res
    if enh < 9:
        empty_res["suggestion"] = f"当前强化 +{enh} 未达 +9，暂不评估变换石潜能"
        return empty_res

    wip_passes_yellow = True
    if enh < 15:
        stage_wip = (enh // 3) * 3
        _, yellow_wip = _track_a_thresholds(it, eff_lv, rules=r_wrap)
        wip_passes_yellow = est_ingame_es(it, rules=r_wrap) >= yellow_wip[stage_wip]

    modified_indices = [idx for idx, s in enumerate(subs) if _as_bool(s.get("modified", False))]
    locked_to_mod = bool(modified_indices)
    mod_slot_idx = modified_indices[0] if locked_to_mod else None
    eligible_indices = [mod_slot_idx] if locked_to_mod and mod_slot_idx is not None else list(range(len(subs)))
    forbidden_stats = forbidden_map.get(gear, set())
    set_protected = set_protected_map.get(set_name, set())

    # 识别无锁定时是否存在废条/偏散词条：严禁洗掉未锁定的 Speed 与套装核心定位属性
    full_cluster = _best_cluster_for_substats(
        subs,
        gear,
        main_type,
        set_name,
        b,
        allow_speed_target=allow_spd,
        protected_stats=set_protected,
    )
    waste_indices: list[int] = []
    if not locked_to_mod:
        for idx in eligible_indices:
            stype = subs[idx].get("type", "")
            if stype == "Speed":
                continue
            if stype in set_protected:
                continue
            if stype in FLAT_SUBS or (full_cluster and stype not in full_cluster):
                waste_indices.append(idx)
        if not waste_indices:
            eff_gs_all = round(
                sum(
                    _stat_gs_value(s.get("type", ""), float(s.get("value", 0) or 0), b)
                    for s in subs
                    if s.get("type") not in FLAT_SUBS
                ),
                1,
            )
            empty_res["pre_mod_effective_gs"] = eff_gs_all
            empty_res["post_mod_effective_gs"] = eff_gs_all
            empty_res["suggestion"] = "副词条已同向协同或均为核心/速度词条，无需使用属性变换石"
            return empty_res
        candidate_indices = waste_indices
    else:
        candidate_indices = eligible_indices

    best_plan: dict[str, Any] | None = None
    best_rank_key: tuple | None = None

    min_gs_r2 = float(tiers_cfg["2"].get("min_gs_for_roll2", 58.0))
    min_spd_r2 = int(tiers_cfg["2"].get("min_spd_for_roll2", 14))

    for idx in candidate_indices:
        src_sub = subs[idx]
        src_type = src_sub.get("type", "")
        src_val = float(src_sub.get("value", 0) or 0)
        src_rolls = max(1, int(src_sub["rolls"])) if src_sub.get("rolls") is not None else _estimate_rolls_for_reforge(src_sub)
        clamped_rolls = max(1, min(6, src_rolls))
        other_subs = [s for j, s in enumerate(subs) if j != idx]
        other_types = {s.get("type", "") for s in other_subs}

        target_cluster = _best_cluster_for_substats(
            other_subs,
            gear,
            main_type,
            set_name,
            b,
            forbidden_stats=forbidden_stats,
            occupied_stats=other_types,
            allow_speed_target=allow_spd,
            protected_stats=set_protected,
        )
        other_cohesive_cnt = sum(1 for s in other_subs if s.get("type") in target_cluster and s.get("type") not in FLAT_SUBS)
        other_eff_gs = sum(
            _stat_gs_value(s.get("type", ""), float(s.get("value", 0) or 0), b)
            for s in other_subs
            if s.get("type") in target_cluster and s.get("type") not in FLAT_SUBS
        )
        src_in_cluster = src_type in target_cluster and src_type not in FLAT_SUBS
        src_eff_gs = _stat_gs_value(src_type, src_val, b) if src_in_cluster else 0.0
        pre_eff_gs = round(other_eff_gs + src_eff_gs, 1)

        # 跳数分级（+9/+12 仅允许 rolls==1 且过黄/绿线；rolls==2 仅限 +15 高分/高速主力装）
        if src_rolls == 1:
            t_info = tiers_cfg["1"]
            tier = t_info["tier"]
            tier_label = t_info["label"]
            roll_ok = True if enh >= 15 else wip_passes_yellow
            warning = "" if roll_ok else f"+{enh} 半成品未达黄/绿线，暂不建议评估变换石"
        elif src_rolls == 2:
            t_info = tiers_cfg["2"]
            tier = t_info["tier"]
            tier_label = t_info["label"]
            is_high_val = (enh >= 15) and (total_gs >= min_gs_r2 or spd >= min_spd_r2)
            roll_ok = is_high_val
            if enh < 15:
                warning = f"「{STAT_ZH.get(src_type, src_type)}」已跳 2 次（rolls==2 仅限 +15 高分/高速主力装评估）"
            else:
                warning = "" if roll_ok else f"「{STAT_ZH.get(src_type, src_type)}」已跳 2 次（轻折损），当前分数/速度未达主力门槛，暂不建议洗"
        else:
            t_info = tiers_cfg["3"]
            tier = t_info["tier"]
            tier_label = t_info["label"]
            roll_ok = False
            warning = f"警告：「{STAT_ZH.get(src_type, src_type)}」已跳 {src_rolls} 次（rolls>=3），属性变换折损极大，不建议洗"

        # 枚举合法替换词条（严守部位禁区 + 主/副词条唯一性 + 禁洗速度 + 尊重套装核心定位）
        preferred_stats = [st for st in target_cluster if st not in FLAT_SUBS]
        fallback_stats = [
            "CriticalHitDamagePercent",
            "CriticalHitChancePercent",
            "AttackPercent",
            "HealthPercent",
            "DefensePercent",
            "EffectivenessPercent",
            "EffectResistancePercent",
            "Speed",
        ]
        ordered_candidates = list(dict.fromkeys(preferred_stats + fallback_stats))

        for tgt_stat in ordered_candidates:
            if tgt_stat not in ranges_tbl:
                continue
            if clamped_rolls not in ranges_tbl[tgt_stat]:
                continue
            if tgt_stat in forbidden_stats:
                continue
            if tgt_stat == main_type:
                continue
            if tgt_stat in other_types:
                continue
            # 禁洗速度铁律：默认禁止将 Speed 作为 target_stat；已锁定速度槽位禁止洗成其他属性
            if locked_to_mod and src_type == "Speed" and tgt_stat != "Speed":
                continue
            if tgt_stat == "Speed" and not allow_spd:
                continue
            # 已锁定套装核心定位词条不洗为非核心属性
            if locked_to_mod and src_type in set_protected and tgt_stat != src_type:
                continue
            if (not locked_to_mod) and tgt_stat == src_type:
                continue

            lo, hi = ranges_tbl[tgt_stat][clamped_rolls]
            exp_val = round(lo + (hi - lo) * roll_quality, 1)
            if locked_to_mod and tgt_stat == src_type and exp_val <= src_val:
                continue

            tgt_in_cluster = tgt_stat in target_cluster and tgt_stat not in FLAT_SUBS
            tgt_eff_gs = _stat_gs_value(tgt_stat, exp_val, b) if tgt_in_cluster else 0.0
            post_eff_gs = round(other_eff_gs + tgt_eff_gs, 1)
            eff_gain = round(post_eff_gs - pre_eff_gs, 1)
            src_raw_gs = _stat_gs_value(src_type, src_val, b)
            tgt_raw_gs = _stat_gs_value(tgt_stat, exp_val, b)
            net_total_gs_delta = round(tgt_raw_gs - src_raw_gs, 1)
            post_total_gs = round(total_gs + net_total_gs_delta, 1)

            # 估算重铸 Lv90 后再打变换石的预期 ES（可重铸 Lv85+15 采用重铸后表，Lv88/90 采用当前表）
            if is_reforgeable_now(it):
                ref_src_gain = b["reforge_lv90_gains"].get(src_type, {}).get(min(6, src_rolls), 0)
                ref_src_gs = _stat_gs_value(src_type, src_val + ref_src_gain, b)
                ref_lo, ref_hi = reforged_ranges_tbl[tgt_stat][clamped_rolls]
                ref_tgt_exp = round(ref_lo + (ref_hi - ref_lo) * roll_quality, 1)
                ref_tgt_gs = _stat_gs_value(tgt_stat, ref_tgt_exp, b)
                post_mod_ref_es = round(ref_es - ref_src_gs + ref_tgt_gs, 1)
            else:
                post_mod_ref_es = round(ref_es - src_raw_gs + tgt_raw_gs, 1)

            # 净收益与重洗门槛校验
            gain_ok = (eff_gain >= min_eff_gain) and (net_total_gs_delta >= min_net_delta)
            remod_reason = ""
            if locked_to_mod:
                if src_type == "Speed" and tgt_stat == "Speed" and (exp_val - src_val) < min_remod_spd_gain:
                    gain_ok = False
                    remod_reason = f"速度预期提升仅 +{exp_val - src_val:.1f} (<{min_remod_spd_gain})，不建议重洗"
                elif net_total_gs_delta < min_remod_delta:
                    gain_ok = False
                    remod_reason = f"已改装槽位重洗总GS净增仅 {net_total_gs_delta:+.1f} (<+{min_remod_delta:.1f})，不建议重洗"

            recommended = bool(roll_ok and tgt_in_cluster and gain_ok)
            high_potential = bool(
                recommended
                and src_rolls == 1
                and other_cohesive_cnt >= 3
                and (src_type in FLAT_SUBS or not src_in_cluster)
                and (enh >= 15 or (9 <= enh < 15 and wip_passes_yellow))
            )

            src_zh = STAT_ZH.get(src_type, src_type)
            tgt_zh = STAT_ZH.get(tgt_stat, tgt_stat)
            unit = "%" if "Percent" in tgt_stat else ""
            stage_prefix = "建议+15后用上级变换石" if enh < 15 else "建议用上级变换石"
            lock_note = "（已转换槽位锁定，仅可重洗此条）" if locked_to_mod else ""
            tier_tag = "Lv90重铸档" if use_reforged_table else "未重铸/Lv88档"
            if recommended:
                suggestion = (
                    f"{stage_prefix}将「{src_zh}({src_rolls}跳)」换为「{tgt_zh}」"
                    f"（{tier_tag}上级石 {lo}-{hi}{unit}，均值{exp_val}{unit}，有效GS {pre_eff_gs}->{post_eff_gs} +{eff_gain}，总GS {net_total_gs_delta:+.1f}）{lock_note}"
                )
            elif warning:
                suggestion = f"{warning}{lock_note}"
            elif remod_reason:
                suggestion = f"不建议重洗「{src_zh}({src_rolls}跳)」：{remod_reason}{lock_note}"
            else:
                suggestion = (
                    f"不建议洗「{src_zh}({src_rolls}跳)」：换为「{tgt_zh}」净收益不足"
                    f"（有效GS {eff_gain:+.1f}，总GS {net_total_gs_delta:+.1f}）{lock_note}"
                )

            plan = {
                "eligible": True,
                "recommended": recommended,
                "high_mod_potential": high_potential,
                "range_tier": range_tier,
                "locked_to_modified_slot": locked_to_mod,
                "modified_slot_index": mod_slot_idx,
                "source_index": idx,
                "source_stat": src_type,
                "source_stat_zh": src_zh,
                "source_value": src_val,
                "source_rolls": src_rolls,
                "target_stat": tgt_stat,
                "target_stat_zh": tgt_zh,
                "expected_range": [lo, hi],
                "expected_value": exp_val,
                "tier": tier,
                "tier_label": tier_label,
                "pre_mod_effective_gs": pre_eff_gs,
                "post_mod_effective_gs": post_eff_gs,
                "effective_gs_gain": eff_gain,
                "pre_mod_total_gs": total_gs,
                "post_mod_total_gs": post_total_gs,
                "net_total_gs_delta": net_total_gs_delta,
                "post_mod_reforged_es": post_mod_ref_es,
                "warning": warning,
                "suggestion": suggestion,
                "fribbels_hint": "可联动 fribbels_optimize(use_substat_mods=True) 在全员配装时自动模拟上级变换石增益",
            }
            rank_key = (
                1 if recommended else 0,
                1 if high_potential else 0,
                1 if tgt_in_cluster else 0,
                -src_rolls,
                eff_gain,
                net_total_gs_delta,
                post_eff_gs,
            )
            if best_rank_key is None or rank_key > best_rank_key:
                best_rank_key = rank_key
                best_plan = plan

    if best_plan is not None:
        return best_plan

    # 已锁定 modified 槽位但无可推荐目标（例如已洗为 Speed 或套装核心属性）时，仍准确返回槽位元数据
    if locked_to_mod and mod_slot_idx is not None:
        src_sub = subs[mod_slot_idx]
        src_type = src_sub.get("type", "")
        src_val = float(src_sub.get("value", 0) or 0)
        src_rolls = max(1, int(src_sub["rolls"])) if src_sub.get("rolls") is not None else _estimate_rolls_for_reforge(src_sub)
        src_zh = STAT_ZH.get(src_type, src_type)
        t_key = "1" if src_rolls == 1 else ("2" if src_rolls == 2 else "3")
        empty_res.update(
            {
                "eligible": True,
                "locked_to_modified_slot": True,
                "modified_slot_index": mod_slot_idx,
                "source_index": mod_slot_idx,
                "source_stat": src_type,
                "source_stat_zh": src_zh,
                "source_value": src_val,
                "source_rolls": src_rolls,
                "tier": tiers_cfg[t_key]["tier"],
                "tier_label": tiers_cfg[t_key]["label"],
                "suggestion": f"已转换槽位为「{src_zh}({src_rolls}跳)」，保持现状不建议重洗或改换其他属性（已转换槽位锁定）",
            }
        )
    return empty_res


def recommend_mod_candidates(
    items: list[dict],
    rules: dict[str, Any] | None = None,
    min_enhance: int = 15,
    profile: AccountProfile | None = None,
) -> list[tuple[dict, dict[str, Any]]]:
    """筛选适合使用上级变换石的 Top 装备清单（按高潜能、有效 GS 增益与变换后有效分排序；自动过滤止损装）。"""
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    mg_cfg = b["mod_gem"]
    min_gs = float(mg_cfg.get("min_p15_gs_for_top_list", 55.0))
    min_spd = int(mg_cfg.get("min_p15_spd_for_top_list", 13))
    prof = profile if profile is not None else (
        AccountProfile.from_items(items, rules=r_wrap) if len(items) >= 50 else AccountProfile.for_stage("mid_late", rules=r_wrap)
    )

    results: list[tuple[dict, dict[str, Any]]] = []
    for it in items:
        if effective_level(it) < 85:
            continue
        if int(it.get("enhance", 0)) < min_enhance:
            continue
        if it.get("rank") not in ("Epic", "Heroic"):
            continue
        gs = calc_gs(it, rules=r_wrap)
        spd = int(round(spd_sub(it)))
        if min_enhance >= 15 and gs < min_gs and spd < min_spd:
            continue
        ev = evaluate_piece(it, profile=prof, rules=r_wrap)
        if ev["verdict"].startswith("❌"):
            continue
        mod_info = ev["mod_potential"]
        if mod_info["recommended"]:
            results.append((it, mod_info))

    results.sort(
        key=lambda pair: (
            1 if pair[1]["high_mod_potential"] else 0,
            -pair[1]["source_rolls"],
            pair[1]["effective_gs_gain"],
            pair[1]["net_total_gs_delta"],
            pair[1]["post_mod_effective_gs"],
        ),
        reverse=True,
    )
    return results


def evaluate_piece(
    it: dict,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> dict:
    """
    按双轨止损红线（轨道 A 常规高分 / 轨道 B 赌一速）+ 协同校验 + K1–K8 跨界保底 + 动态稀缺保护评估单件装备。
    - set_counts / slot_set_counts：可选传入本账号实盘套装统计（batch eval/audit 自动计算传入）；
    - profile：可选传入 AccountProfile（含动态练度分档与部位保护线；缺省回退 mid_late）；
    - rules：可选传入已加载的 gear_rules.json 字典（缺省按 E7_GEAR_RULES_PATH -> 内置 gear_rules.json 自动解析）。
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late", rules=r_wrap)
    eff_lv = effective_level(it)
    rank = it.get("rank", "Epic")
    enh = int(it.get("enhance", 0))
    gear = it.get("gear", "Weapon")
    set_name = it.get("set", "")
    main_type = (it.get("main") or {}).get("type", "")
    gs = calc_gs(it, rules=r_wrap)
    es = est_ingame_es(it, rules=r_wrap)
    spd = spd_sub(it)
    ref_gs, ref_es, ref_spd = estimate_reforged_lv90(it, rules=r_wrap)
    stage = 15 if enh >= 15 else (enh // 3) * 3
    disposal = _disposal_hint(enh, eff_lv)
    locked = is_locked(it)
    scarcity = classify_scarcity(
        set_name,
        gear,
        set_counts=set_counts,
        slot_set_counts=slot_set_counts,
        profile=prof,
        rules=r_wrap,
    )
    flat_sub_count = sum(1 for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)
    scarce_tol = b["scarce_yellow_tolerance"]
    mod_info = recommend_mod_gem(it, rules=r_wrap)

    def _result(verdict: str, archetypes: list[str] | None = None) -> dict:
        mod_out = dict(mod_info)
        if verdict.startswith("❌"):
            if mod_out.get("recommended") or mod_out.get("high_mod_potential"):
                mod_out["suggestion"] = "装备已判止损，不建议使用属性变换石"
            mod_out["recommended"] = False
            mod_out["high_mod_potential"] = False
        return {
            "verdict": verdict,
            "es": es,
            "gs": gs,
            "spd": int(spd),
            "effective_level": eff_lv,
            "archetypes": archetypes if archetypes is not None else [],
            "locked": locked,
            "scarcity": scarcity,
            "account_stage": prof.stage,
            "reforged_gs": ref_gs,
            "reforged_es": ref_es,
            "reforged_spd": ref_spd,
            "mod_potential": mod_out,
        }

    def _protect_unknown(verdict: str) -> str:
        if scarcity == "unknown" and verdict.startswith("❌"):
            return f"⚠️未知新套装保护({set_display_name(set_name, rules=r_wrap)}，绝不误杀，请人工复核；原判:{verdict})"
        return verdict

    # 1. 品质判断优先于等级判断：蓝/绿/白装直接止损
    if rank not in ("Epic", "Heroic"):
        return _result(f"❌止损(品质为{RANK_ZH.get(rank, rank)}装，直接淘汰，建议{disposal})")

    # 1.5 Lv85+ 已满 +15 成品统一按重铸后 ES / 速度 + AccountProfile 动态淘汰线 + K8 + 稀缺套保护判定
    if enh >= 15 and eff_lv >= 85:
        cull_es = prof.reforge_cull_es
        high_spd_p15 = is_p15_high_speed_protected(it, prof, rules=r_wrap)
        scarce_p15 = is_p15_scarce_slot_protected(it, prof, rules=r_wrap)
        k_p15_cut = round(cull_es - scarce_tol, 1) if scarcity in ("scarce", "unknown") else cull_es
        archetypes_p15 = detect_cross_archetypes(it, yellow_cut=k_p15_cut, eval_es=ref_es, rules=r_wrap)
        has_k8_p15 = any("K8" in a for a in archetypes_p15)
        es_label = "重铸后ES" if is_reforgeable_now(it) else "成品ES"
        mod_tag_p15 = (
            f"｜💎高变换潜能(换「{mod_info['source_stat_zh']}」->「{mod_info['target_stat_zh']}」有效GS≈{mod_info['post_mod_effective_gs']})"
            if mod_info["high_mod_potential"]
            else ""
        )
        if high_spd_p15:
            return _result(
                f"🔥+15高速保护(当前{int(spd)}速/重铸后{ref_spd}速，{es_label}={ref_es}){mod_tag_p15}",
                archetypes_p15,
            )
        if has_k8_p15:
            return _result(
                f"💎+15单条极值保底({es_label}={ref_es}，命中K8极值，建议锁定留作特化散件){mod_tag_p15}",
                archetypes_p15,
            )
        if ref_es >= round(cull_es + 5.0, 1):
            return _result(
                f"✅+15成品保留({es_label}={ref_es} >= {round(cull_es + 5.0, 1)}){mod_tag_p15}",
                archetypes_p15,
            )
        if ref_es >= cull_es:
            return _result(
                f"⚠️+15重铸边缘观察({es_label}={ref_es}，处于{cull_es:.1f}-{cull_es + 4.9:.1f}区间，按需保留){mod_tag_p15}",
                archetypes_p15,
            )
        if scarce_p15:
            tag_u = f"{set_display_name(set_name, rules=r_wrap)}，" if scarcity == "unknown" else ""
            return _result(
                f"⚠️+15稀缺套保护({tag_u}{es_label}={ref_es} < 淘汰线{cull_es:.1f}，稀缺/缺位保底，人工复核){mod_tag_p15}",
                archetypes_p15,
            )
        if mod_info["high_mod_potential"] and mod_info["post_mod_reforged_es"] >= cull_es:
            return _result(
                f"⚠️+15高变换潜能观察({es_label}={ref_es}，打变换石后预计ES={mod_info['post_mod_reforged_es']} >= {cull_es:.1f}){mod_tag_p15}",
                archetypes_p15,
            )
        return _result(
            _protect_unknown(f"❌止损(+15{es_label}={ref_es} < 淘汰线{cull_es:.1f}且无高速/K8/稀缺保底，建议出售或萃取)"),
            archetypes_p15,
        )

    # 2. 轨道 B 赌速判定（所有鞋子不进轨道 B；消除 3 速倒挂；+9 非鞋 >=12 速保护）
    spd_verdict, hard_protected_flat = _evaluate_track_b(
        it,
        eff_lv,
        stage,
        spd,
        es=es,
        flat_sub_count=flat_sub_count,
        plus0_delta=prof.plus0_strictness_delta,
        rules=r_wrap,
    )

    # 3. <=Lv84 拦截扩大至 0 <= enh < 15（除非已进高跳赌速轨 B）
    if eff_lv <= 84 and 0 <= enh < 15:
        if spd_verdict:
            return _result(f"{spd_verdict}，优先继续强化")
        return _result(_protect_unknown(f"❌止损(Lv{eff_lv}<=84的+{enh}未满级胚且未达赌速线，建议{disposal})"))

    # 4. 右三件固定主属性拦截（+9>=11 / +12>=13 绝不止损）
    flat_right = gear in ("Necklace", "Ring", "Boots") and main_type in FLAT_SUBS
    if flat_right:
        if spd_verdict:
            suffix = "，必须锁定继续强化" if hard_protected_flat else "，优先继续强化"
            return _result(f"{spd_verdict}{suffix}")
        return _result(_protect_unknown(f"❌止损(右三件固值主属且未达赌速线，建议{disposal})"))

    # 5. 套装 × 主属性强冲突拦截（无 4 速赌速直接止损）
    if is_strong_set_main_conflict(set_name, main_type, rules=r_wrap):
        has_4spd_gamble = bool(spd_verdict) and (spd >= 4 if stage == 0 else True)
        if has_4spd_gamble:
            return _result(f"{spd_verdict}，优先继续强化")
        set_cn = set_display_name(set_name, rules=r_wrap)
        main_cn = STAT_ZH.get(main_type, main_type)
        return _result(_protect_unknown(f"❌止损(套装与主属强冲突：{set_cn}配{main_cn}且无4速赌速，建议{disposal})"))

    green, yellow = _track_a_thresholds(it, eff_lv, scarcity=scarcity, profile=prof, rules=r_wrap)
    k_yellow_cut = round(yellow[stage] - scarce_tol, 1) if scarcity in ("scarce", "unknown") else yellow[stage]
    archetypes = detect_cross_archetypes(it, yellow_cut=k_yellow_cut, rules=r_wrap)
    has_k8 = any("K8" in a for a in archetypes)

    # 6. 轨道 B 达标直接优先继续强化
    if spd_verdict:
        return _result(f"{spd_verdict}，优先继续强化", archetypes)

    # 7. 双固定值副词条无赌速直接止损
    if flat_sub_count >= 2:
        return _result(_protect_unknown(f"❌止损(双固定值副词条且无赌速，建议{disposal})"))

    # 8. +6 及以上命中与抗性双向跳点分叉止损（禁止 +0 一票否决）
    if has_eff_res_fork(it, eff_lv) and not has_k8:
        return _result(_protect_unknown(f"❌止损(命中与抗性双向分叉：+{stage}命/抗均有跳点 rolls>=2，建议{disposal})"))

    # 9. 紫装 +0 非赌速严格拦截：含固定值副词条或 3 条副词条不同向协同直接止损
    if rank == "Heroic" and stage == 0:
        if flat_sub_count >= 1:
            return _result(_protect_unknown(f"❌止损(紫装+0非赌速含固定值副词条，建议{disposal})"))
        if not has_three_cohesive_non_flat(it, rules=r_wrap):
            return _result(_protect_unknown(f"❌止损(紫装+0非赌速3条副词条未同向协同，建议{disposal})"))

    # 10. 单固定值 Lv85+ 红装校验（覆盖 Lv85 与 Lv88/90，堵住 Lv88 单固分裂垃圾直通绿灯）：
    #     - stage == 0: 严格要求其余 3 条同向协同，且 est_ingame_es >= 单固门槛（Lv85: 28.0+delta / Lv88+: 31.0+delta）；
    #     - stage in (3, 6, 9, 12): 仅当固定值吸收跳数(rolls>=2)或未达绿/黄+K1-K8保底时止损。
    if flat_sub_count == 1 and rank == "Epic" and eff_lv >= 85 and not has_k8:
        lv_tag = "85" if eff_lv == 85 else f"Lv{eff_lv}"
        if stage == 0:
            single_flat_base = b["epic88_single_flat_plus0"] if eff_lv >= 88 else b["epic85_p0"]["single_flat"]
            single_flat_cut0 = round(single_flat_base + prof.plus0_strictness_delta, 1)
            if not has_three_cohesive_non_flat(it, rules=r_wrap):
                return _result(_protect_unknown(f"❌止损(单固定值{lv_tag}红其余3条未同向协同，建议{disposal})"))
            if es < single_flat_cut0:
                return _result(_protect_unknown(f"❌止损(单固定值{lv_tag}红+0估ES={es} < 单固门槛{single_flat_cut0}，建议{disposal})"))
        elif stage in (3, 6, 9, 12):
            flat_sub = next(s for s in it.get("substats", []) if s.get("type") in FLAT_SUBS)
            flat_rolls = _sub_rolls(flat_sub, eff_lv)
            if flat_rolls >= 2:
                return _result(_protect_unknown(f"❌止损(单固定值{lv_tag}红+{stage}固定值已吸收跳数 rolls={flat_rolls}>=2，建议{disposal})"))
            # 0 跳固定值优质半成品：过绿线或黄线(+稀缺宽容)+K1-K8 放行，否则按稀缺度裁决
            if es < green[stage] and not (es >= k_yellow_cut and archetypes):
                if scarcity in ("scarce", "unknown") and es >= round(yellow[stage] - scarce_tol, 1):
                    label = set_display_name(set_name, rules=r_wrap) if scarcity == "unknown" else "稀缺套"
                    return _result(f"⚠️稀缺套人工确认({label}单固定值0跳+{stage}估ES={es}，接近绿/黄线，人工复核)", archetypes)
                return _result(_protect_unknown(f"❌止损(单固定值{lv_tag}红+{stage}估ES={es}未达绿线{green[stage]}且无跨界保底，建议{disposal})"))

    # 11. 无固定值四不像拦截（stage == 0 红装，非赌速、非纯辅助四件套、任意 3 条副词条无协同簇）
    if rank == "Epic" and stage == 0 and flat_sub_count == 0 and not has_plus0_synergy(it, rules=r_wrap):
        if scarcity == "unknown":
            return _result(f"⚠️稀缺套观察({set_display_name(set_name, rules=r_wrap)}词条偏散，人工复核)")
        if scarcity == "scarce":
            return _result("⚠️稀缺套观察(词条偏散，人工复核)")
        return _result(f"❌止损(无固值词条分裂四不像，建议{disposal})")

    # 12. 轨道 A 绿/黄/红灯 + K1–K8 跨界保底（K1–K7 同步享稀缺套 scarce_tol 宽容）+ 高变换潜能标注
    mod_tag = (
        f"｜💎高变换潜能(换「{mod_info['source_stat_zh']}」->「{mod_info['target_stat_zh']}」有效GS≈{mod_info['post_mod_effective_gs']})"
        if mod_info["high_mod_potential"]
        else ""
    )
    if es >= green[stage]:
        verdict = f"✅绿灯继续强(估ES={es} >= +{stage}绿线{green[stage]}){mod_tag}"
    elif es >= yellow[stage]:
        if archetypes:
            verdict = f"💎黄灯+跨界保留(估ES={es}，可留给跨界/后续角色){mod_tag}"
        else:
            verdict = f"⚠️黄灯观望(估ES={es}，仅当词条高度协同或稀缺套才继续){mod_tag}"
    else:
        if has_k8:
            verdict = f"💎单条极值保底(估ES={es}，命中K8极值，建议锁定留作特化散件)"
        elif scarcity in ("scarce", "unknown") and es >= round(yellow[stage] - scarce_tol, 1):
            tag = f"{set_display_name(set_name, rules=r_wrap)}，" if scarcity == "unknown" else ""
            if archetypes:
                verdict = f"💎稀缺套+跨界保留({tag}估ES={es}，距+{stage}黄线{yellow[stage]}差<={scarce_tol}分，稀缺宽容命中跨界保底){mod_tag}"
            else:
                verdict = f"⚠️稀缺套人工确认({tag}估ES={es}，距+{stage}黄线{yellow[stage]}差<={scarce_tol}分，稀缺保护){mod_tag}"
        else:
            verdict = _protect_unknown(f"❌红灯止损(估ES={es} < +{stage}黄线{yellow[stage]}，建议{disposal})")

    return _result(verdict, archetypes)


def recommend_reforge(
    items: list[dict],
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> list[dict]:
    """
    筛选优先重铸 Lv85 +15 优质胚（v2.2 统一口径，与 Fribbels evaluator 达成 0 差异）：
    - 仅纳入可重铸 Lv85 +15 红/紫装（排除深渊 Gaveleet's 等不可重铸特装）；
    - 按 estimate_reforged_lv90() + AccountProfile 动态判定：重铸后 ES >= reforge_cull_es 或命中高速保护或未知新套装。
    """
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    prof = profile if profile is not None else (
        AccountProfile.from_items(items, rules=r_wrap) if len(items) >= 50 else AccountProfile.for_stage("mid_late", rules=r_wrap)
    )
    reforge_min_es = prof.reforge_cull_es

    cands: list[tuple[float, dict]] = []
    for it in items:
        if not is_reforgeable_now(it):
            continue
        if it.get("rank") not in ("Epic", "Heroic"):
            continue
        ref_gs, ref_es, ref_spd = estimate_reforged_lv90(it, rules=r_wrap)
        high_spd = is_p15_high_speed_protected(it, prof, rules=r_wrap)
        unknown_s = is_unknown_set(it.get("set", ""), rules=r_wrap)
        if ref_es < reforge_min_es and not high_spd and not unknown_s:
            continue
        score = ref_spd * 2.5 + ref_gs
        cands.append((score, it))
    cands.sort(key=lambda pair: -pair[0])
    return [it for _, it in cands]


def _ui_signature(it: dict) -> tuple[str, str, str, int, str]:
    """游戏内背包图标外观签名：(套装, 部位, 品质, 强化等级, 主属性)。"""
    return (
        it.get("set", ""),
        it.get("gear", ""),
        it.get("rank", ""),
        int(it.get("enhance", 0)),
        (it.get("main") or {}).get("type", ""),
    )


def find_ui_collisions(candidates: list[dict], pool: list[dict]) -> list[tuple[tuple[str, str, str, int, str], int, int]]:
    """检测淘汰候选与未穿戴池中是否存在同外观签名（同套装+部位+品质+强化+主属）的 UI 碰撞风险。"""
    pool_counter = Counter(_ui_signature(it) for it in pool)
    cand_counter = Counter(_ui_signature(it) for it in candidates)
    collisions = []
    for sig, c_cnt in cand_counter.items():
        p_cnt = pool_counter[sig]
        if p_cnt >= 2:
            collisions.append((sig, c_cnt, p_cnt))
    return sorted(collisions, key=lambda x: (-x[1], -x[2], x[0]))


def is_p15_high_speed_protected(
    it: dict,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> bool:
    """判定 +15 装备是否命中高速保护线（当前速 >= 12 或重铸 Lv90 后达该部位动态保护速线）。"""
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late", rules=r_wrap)
    spd = int(round(spd_sub(it)))
    _, _, ref_spd = estimate_reforged_lv90(it, rules=r_wrap)
    slot_cut = prof.slot_speed_protect(it.get("gear", "Weapon"))
    return spd >= 12 or ref_spd >= slot_cut


def is_p15_scarce_slot_protected(
    it: dict,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> bool:
    """判定 +15 低分装是否属于稀缺套、未知新套装或稀缺缺位保底（如穿透速鞋、全号<=2件部位）。"""
    b = _get_rules_bundle(rules)
    r_wrap = {"_compiled_bundle": b}
    set_name = it.get("set", "")
    gear = it.get("gear", "Weapon")
    main_type = (it.get("main") or {}).get("type", "")
    scarcity = classify_scarcity(set_name, gear, profile=profile, rules=r_wrap)
    if scarcity in ("unknown", "scarce"):
        return True
    if set_name in b["relaxed_plus0_sets"] and gear == "Boots" and main_type == "Speed":
        return True
    return False


def audit_inventory(items: list[dict], heroes: list[dict] | None = None) -> dict:
    """
    对完整导出装备列表执行结构审计（返回结构化结果，便于 CLI 打印与单元测试核验）：
    - 严禁把已锁定装（locked / l）与 K8 单条极值怪归入任何可淘汰清单；
    - 旧等级 +15 统一覆盖 <=Lv84（消除 Lv81–84 审计黑洞）；
    - Lv85+15 按重铸 Lv90 后预期 ES 与速度判定淘汰线（随 AccountProfile 动态调整）；
    - 自动统计已锁定跳过件数、K8 保护件数、未知新套装与同外观 UI 碰撞提醒。
    """
    profile = AccountProfile.from_items(items)
    hids = {str(h.get("id", "")) for h in (heroes or [])}
    free = [i for i in items if str(i.get("ingameEquippedId", "")) not in hids]
    f15 = [i for i in free if int(i.get("enhance", 0)) == 15]
    locked_free = [i for i in free if is_locked(i)]
    unknown_sets = sorted({i.get("set", "") for i in items if is_unknown_set(i.get("set", ""))})

    old_trash: list[dict] = []
    old_keep: list[dict] = []
    old_locked_skipped: list[dict] = []

    lv85_low_cull: list[dict] = []
    lv85_mid_watch: list[dict] = []
    lv85_spd_protected: list[dict] = []
    lv85_k8_protected: list[dict] = []
    lv85_scarce_protected: list[dict] = []
    lv85_locked_skipped: list[dict] = []
    lv85_mid_locked_skipped: list[dict] = []

    cull_es = profile.reforge_cull_es

    for it in f15:
        eff_lv = effective_level(it)
        gs = calc_gs(it)
        _, ref_es, ref_spd = estimate_reforged_lv90(it)
        locked = is_locked(it)
        high_spd = is_p15_high_speed_protected(it, profile)
        k8_hit = any("K8" in a for a in detect_cross_archetypes(it, yellow_cut=cull_es, eval_es=ref_es))

        if eff_lv <= 84:
            is_low_old = (not high_spd) and (not k8_hit) and gs < 60.0
            if is_low_old:
                if locked:
                    old_locked_skipped.append(it)
                elif is_unknown_set(it.get("set", "")):
                    old_keep.append(it)
                else:
                    old_trash.append(it)
            else:
                old_keep.append(it)
            continue

        if eff_lv >= 85:
            if high_spd:
                lv85_spd_protected.append(it)
                continue
            if k8_hit:
                lv85_k8_protected.append(it)
                continue
            if ref_es < cull_es and ref_spd < 12:
                if locked:
                    lv85_locked_skipped.append(it)
                elif is_p15_scarce_slot_protected(it, profile):
                    lv85_scarce_protected.append(it)
                else:
                    mod_p = recommend_mod_gem(it)
                    if mod_p["high_mod_potential"] and mod_p["post_mod_reforged_es"] >= cull_es:
                        lv85_mid_watch.append(it)
                    else:
                        lv85_low_cull.append(it)
            elif cull_es <= ref_es < (cull_es + 5.0) and ref_spd < 12:
                if locked:
                    lv85_mid_locked_skipped.append(it)
                else:
                    lv85_mid_watch.append(it)

    f0_free = [i for i in free if int(i.get("enhance", 0)) == 0]
    f0_spd: list[dict] = []
    f0_hi: list[dict] = []
    for it in f0_free:
        res = evaluate_piece(it, profile=profile)
        if res["verdict"].startswith("🔥"):
            f0_spd.append(it)
        elif res["verdict"].startswith("✅") and it.get("rank") == "Epic":
            f0_hi.append(it)

    all_cull_candidates = old_trash + lv85_low_cull
    collisions = find_ui_collisions(all_cull_candidates, free)

    return {
        "profile": profile,
        "free": free,
        "f15": f15,
        "locked_free": locked_free,
        "old_trash": old_trash,
        "old_keep": old_keep,
        "old_locked_skipped": old_locked_skipped,
        "lv85_low_cull": lv85_low_cull,
        "lv85_mid_watch": lv85_mid_watch,
        "lv85_spd_protected": lv85_spd_protected,
        "lv85_k8_protected": lv85_k8_protected,
        "lv85_scarce_protected": lv85_scarce_protected,
        "lv85_locked_skipped": lv85_locked_skipped,
        "lv85_mid_locked_skipped": lv85_mid_locked_skipped,
        "f0_spd": f0_spd,
        "f0_hi": f0_hi,
        "collisions": collisions,
        "unknown_sets": unknown_sets,
    }


def parse_single_spec(spec: str) -> dict:
    rank_alias = {
        "红": "Epic", "传说": "Epic", "epic": "Epic",
        "紫": "Heroic", "英雄": "Heroic", "heroic": "Heroic",
        "蓝": "Rare", "稀有": "Rare", "rare": "Rare",
        "绿": "Good", "优秀": "Good", "good": "Good",
        "白": "Normal", "普通": "Normal", "normal": "Normal",
    }
    set_alias = {v: k for k, v in SET_ZH.items()}
    set_alias.update({
        "破灭套": "DestructionSet",
        "贯通套": "PenetrationSet",
        "保护套": "ProtectionSet",
        "逆袭套": "ReversalSet",
        "回击套": "RiposteSet",
    })
    gear_alias = {v: k for k, v in GEAR_ZH.items()}
    gear_alias["铠甲"] = "Armor"
    stat_alias = {
        "攻击%": "AttackPercent", "攻%": "AttackPercent",
        "生命%": "HealthPercent", "血%": "HealthPercent",
        "防御%": "DefensePercent", "防%": "DefensePercent",
        "固定攻": "Attack", "固攻": "Attack",
        "固定血": "Health", "固血": "Health",
        "固定防": "Defense", "固防": "Defense",
        "速度": "Speed", "速": "Speed",
        "暴击率%": "CriticalHitChancePercent", "暴击%": "CriticalHitChancePercent", "暴%": "CriticalHitChancePercent",
        "暴击伤害%": "CriticalHitDamagePercent", "爆伤%": "CriticalHitDamagePercent",
        "效果命中%": "EffectivenessPercent", "命中%": "EffectivenessPercent", "命%": "EffectivenessPercent",
        "效果抗性%": "EffectResistancePercent", "抗性%": "EffectResistancePercent", "抗%": "EffectResistancePercent",
    }
    kv = {}
    for token in spec.split():
        if "=" in token:
            k, v = token.split("=", 1)
            kv[k.strip().lower()] = v.strip()
    subs = []
    for pair in kv.get("subs", "").split(","):
        if ":" in pair:
            parts = pair.split(":")
            sk, sv = parts[0].strip(), parts[1].strip()
            entry: dict[str, Any] = {"type": stat_alias.get(sk, sk), "value": float(sv.rstrip("%"))}
            for extra in parts[2:]:
                tok = extra.strip().lower()
                if tok.isdigit():
                    entry["rolls"] = int(tok)
                elif tok in ("mod", "modified", "m"):
                    entry["modified"] = True
            subs.append(entry)

    raw_main = kv.get("main", "固定攻")
    if ":" in raw_main:
        mk, mv = raw_main.split(":", 1)
        main_type = stat_alias.get(mk.strip(), mk.strip())
        main_val = float(mv.strip().rstrip("%"))
    else:
        main_type = stat_alias.get(raw_main, raw_main)
        main_val = float(kv.get("main_val", 0) or 0)

    item = {
        "level": int(kv.get("lv", 85)),
        "rank": rank_alias.get(kv.get("rank", "红").lower(), kv.get("rank", "Epic")),
        "enhance": int(kv.get("enh", 0)),
        "set": set_alias.get(kv.get("set", "速度套"), kv.get("set", "SpeedSet")),
        "gear": gear_alias.get(kv.get("gear", "武器"), kv.get("gear", "Weapon")),
        "main": {"type": main_type, "value": main_val},
        "substats": subs,
    }
    if "code" in kv:
        item["code"] = kv["code"]
    if "locked" in kv or "l" in kv:
        item["locked"] = _as_bool(kv.get("locked", kv.get("l", False)))
    return item


def _require_export_json(path: str | None) -> str:
    target = (path or os.environ.get("E7_EXPORT_JSON", "")).strip()
    if not target or not os.path.isfile(target):
        print(
            "错误：未找到配装导出 JSON 文件。\n"
            "请通过 --json <路径> 指定，或先设置环境变量：\n"
            "  set E7_EXPORT_JSON=<你的导出JSON路径>\n"
            "若尚无最新快照，请先运行 e7_cli.py capture 实时抓包导出。"
        )
        raise SystemExit(2)
    return target


def _ensure_utf8_stdout() -> None:
    """避免 Windows GBK 控制台输出中文与状态图标时触发 UnicodeEncodeError。"""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _print_profile_header(profile: AccountProfile, fribbels_dir: str | None = None) -> None:
    b = _get_rules_bundle()
    stage_cn = b["stage_zh"].get(profile.stage, profile.stage)
    print(
        f"规则基线: v{b['rule_version']} ({b['game_baseline']}) | 账号练度: {stage_cn}({profile.stage}) | "
        f"Lv85+15中位GS={profile.median_gs_85plus_p15} | Lv90={profile.lv90_count}件"
    )
    print(
        f"动态阈值: +15重铸淘汰ES<{profile.reforge_cull_es} | +0严格度={profile.plus0_strictness_delta:+.1f} | "
        f"部位保护速线: 武{profile.slot_speed_protect('Weapon')}/头{profile.slot_speed_protect('Helmet')}/"
        f"衣{profile.slot_speed_protect('Armor')}/链{profile.slot_speed_protect('Necklace')}/"
        f"戒{profile.slot_speed_protect('Ring')}"
    )
    hd = check_herodata_freshness(fribbels_dir, stale_days=b["herodata_stale_days"])
    if hd["found"] or hd["is_stale"]:
        print(f"元数据核验: {hd['message']}")


def run_eval(json_path: str | None, single: str = "", stage: str = "mid_late") -> int:
    _ensure_utf8_stdout()
    b = _get_rules_bundle()
    if single:
        prof = AccountProfile.for_stage(stage)
        it = parse_single_spec(single)
        res = evaluate_piece(it, profile=prof)
        lv_label = (
            f"Lv{res['effective_level']}(原Lv{it['level']})"
            if res["effective_level"] != it["level"]
            else f"Lv{it['level']}"
        )
        lock_tag = " [🔒已锁]" if res["locked"] else ""
        print(
            f"单件评估 [v{b['rule_version']}/{b['game_baseline']}/{b['stage_zh'].get(prof.stage, prof.stage)}] | "
            f"{lv_label}+{it['enhance']} {RANK_ZH.get(it['rank'], it['rank'])} "
            f"{set_display_name(it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}{lock_tag}"
        )
        print(f"  估算游戏ES={res['es']} | 副词条GS={res['gs']} | 副速={res['spd']} | 稀缺度={res['scarcity']}")
        if res["locked"] and res["verdict"].startswith("❌"):
            print(f"  决策: 🔒已锁定保护（严禁淘汰；原评估: {res['verdict']}）")
        else:
            print(f"  决策: {res['verdict']}")
        if res["archetypes"]:
            print(f"  跨界保底命中: {'；'.join(res['archetypes'])}")
        mp = res.get("mod_potential") or {}
        if mp.get("suggestion"):
            print(f"  变换石分析: {mp['suggestion']}")
            if mp.get("recommended"):
                print(f"  联动建议: {mp['fribbels_hint']}")
        return 0

    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    items = d.get("items", [])
    profile = AccountProfile.from_items(items)
    hids = {str(h["id"]) for h in d.get("heroes", [])}
    wip = [i for i in items if 0 < int(i.get("enhance", 0)) < 15]
    f0 = [i for i in items if int(i.get("enhance", 0)) == 0 and str(i.get("ingameEquippedId", "")) not in hids]

    _print_profile_header(profile)
    print(f"=== 1. 强化半成品（+1 ~ +12）逐件止损评估：共 {len(wip)} 件 ===")
    for it in sorted(wip, key=lambda x: (-int(x.get("enhance", 0)), -est_ingame_es(x))):
        r = evaluate_piece(it, profile=profile)
        arch = f" | 跨界:{'/'.join(r['archetypes'])}" if r["archetypes"] else ""
        r_cn = RANK_ZH.get(it.get("rank", ""), it.get("rank", ""))
        s_cn = set_display_name(it.get("set", ""))
        g_cn = GEAR_ZH.get(it.get("gear", ""), it.get("gear", ""))
        lv_show = r["effective_level"]
        verdict_show = (
            f"🔒已锁定保护(跳过淘汰; 原判:{r['verdict']})"
            if (r["locked"] and r["verdict"].startswith("❌"))
            else r["verdict"]
        )
        print(f"  +{it['enhance']:2d} Lv{lv_show} {r_cn} {s_cn}{g_cn:4s} ES≈{r['es']:4.1f} 速={r['spd']:2d} -> {verdict_show}{arch}")

    c: Counter[str] = Counter()
    locked_f0_skipped = 0
    for it in f0:
        r = evaluate_piece(it, profile=profile)
        if r["locked"] and r["verdict"].startswith("❌"):
            locked_f0_skipped += 1
            c["🔒已锁定跳过淘汰"] += 1
        else:
            c[r["verdict"].split("(")[0]] += 1
    print(f"\n=== 2. 导出背包 +0 胚子分类统计：共 {len(f0)} 件（已锁保护跳过淘汰 {locked_f0_skipped} 件） ===")
    for k, v in c.most_common():
        print(f"  {k}: {v} 件")
    return 0


def run_audit(json_path: str | None, fribbels_dir: str | None = None) -> int:
    _ensure_utf8_stdout()
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)

    report = audit_inventory(d.get("items", []), d.get("heroes", []))
    profile: AccountProfile = report["profile"]
    free = report["free"]
    f15 = report["f15"]
    locked_free = report["locked_free"]
    old_trash = report["old_trash"]
    old_keep = report["old_keep"]
    old_locked_skipped = report["old_locked_skipped"]
    lv85_low_cull = report["lv85_low_cull"]
    lv85_mid_watch = report["lv85_mid_watch"]
    lv85_spd_protected = report["lv85_spd_protected"]
    lv85_k8_protected = report["lv85_k8_protected"]
    lv85_scarce_protected = report["lv85_scarce_protected"]
    lv85_locked_skipped = report["lv85_locked_skipped"]
    f0_spd = report["f0_spd"]
    f0_hi = report["f0_hi"]
    collisions = report["collisions"]
    unknown_sets = report["unknown_sets"]

    cull_es = profile.reforge_cull_es
    total_locked_cull_skipped = len(old_locked_skipped) + len(lv85_locked_skipped)

    print(f"=== 背包科学审计报告 ({os.path.basename(src)}) ===")
    _print_profile_header(profile, fribbels_dir=fribbels_dir)
    if unknown_sets:
        print(f"⚠️ 发现未知新套装 ID（已自动归入稀缺保护，请核对官方版本更新）: {', '.join(unknown_sets)}")
    print(f"导出未穿戴总数: {len(free)} (其中 +15: {len(f15)}，已锁定保护: {len(locked_free)})")
    print(
        f"1. 旧等级(<=84级)未锁低分无高速 +15 可淘汰: {len(old_trash)} 件"
        f"（高速/高分/K8旧装保留 {len(old_keep)} 件；已锁定跳过 {len(old_locked_skipped)} 件）"
    )
    print(
        f"2. 85+级未锁终生低分 +15 (重铸后ES<{cull_es} 且无高速/K8/稀缺保底): {len(lv85_low_cull)} 件"
        f"（高速保护 {len(lv85_spd_protected)} 件；K8极值保护 {len(lv85_k8_protected)} 件；稀缺/缺位保护 {len(lv85_scarce_protected)} 件；已锁定跳过 {len(lv85_locked_skipped)} 件）"
    )
    print(f"3. 85+级未锁重铸边缘 +15 (重铸后ES {cull_es}-{cull_es + 4.9:.1f} 且无高速): {len(lv85_mid_watch)} 件")
    print(f"4. 必留 +0 赌速金矿 (符合轨道B起赌线) : {len(f0_spd)} 件")
    print(f"5. 必留 +0 高分红胚 (符合轨道A绿线)   : {len(f0_hi)} 件")
    print(f"6. 已锁定跳过件数汇总: 未穿戴已锁 {len(locked_free)} 件（其中直接拦截免淘汰 +15 共 {total_locked_cull_skipped} 件）")

    if collisions:
        total_col_cands = sum(c_cnt for _, c_cnt, _ in collisions)
        print(
            f"7. UI 碰撞风险提醒 (同套装+部位+品质+强化+主属): 共 {len(collisions)} 组"
            f"（涉及 {total_col_cands} 件淘汰候选），人工定位时务必核对副词条防误删："
        )
        for (sname, gear, rank, enh, mtype), c_cnt, p_cnt in collisions[:10]:
            print(
                f"   - {set_display_name(sname)}{GEAR_ZH.get(gear, gear)}"
                f"({RANK_ZH.get(rank, rank)}+{enh}/{STAT_ZH.get(mtype, mtype)}): "
                f"淘汰候选 {c_cnt} 件 / 未穿戴同类共 {p_cnt} 件"
            )
    else:
        print("7. UI 碰撞风险提醒 (同套装+部位+品质+强化+主属): 无碰撞风险")
    return 0


def run_analyze(json_path: str | None, fribbels_dir: str | None = None, top_n: int = 15) -> int:
    _ensure_utf8_stdout()
    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    herodata, zh_map = load_fribbels_meta(fribbels_dir)
    cn = lambda name: zh_map.get(name, name)

    heroes = d.get("heroes", [])
    items = d.get("items", [])
    profile = AccountProfile.from_items(items)
    hero_by_id = {str(h.get("id")): h for h in heroes}
    hero_items = defaultdict(list)
    for it in items:
        it["_gs"] = calc_gs(it)
        it["_spd"] = spd_sub(it)
        it["_eff_lv"] = effective_level(it)
        eid = str(it.get("ingameEquippedId", ""))
        if eid in hero_by_id:
            hero_items[eid].append(it)

    full_eq = [h for h in heroes if len(hero_items[str(h.get("id"))]) == 6]
    p15 = [i for i in items if int(i.get("enhance", 0)) == 15]
    print(f"=== 《第七史诗》全中文账号体检 ({os.path.basename(src)}) ===")
    _print_profile_header(profile, fribbels_dir=fribbels_dir)
    print(f"英雄总数: {len(heroes)} | 满6件穿戴: {len(full_eq)} | 装备总数: {len(items)} (+15: {len(p15)})")
    print(
        f"+15 装分分布: GS>=75({sum(1 for i in p15 if i['_gs'] >= 75)}) / "
        f"70-74.9({sum(1 for i in p15 if 70 <= i['_gs'] < 75)}) / "
        f"65-69.9({sum(1 for i in p15 if 65 <= i['_gs'] < 70)}) / "
        f"60-64.9({sum(1 for i in p15 if 60 <= i['_gs'] < 65)})"
    )

    print("\n--- 套装分布 Top12 (总 / +15) ---")
    sc = Counter(i.get("set", "Unknown") for i in items)
    sc15 = Counter(i.get("set", "Unknown") for i in p15)
    for k, v in sc.most_common(12):
        print(f"  {set_display_name(k):8s}: {v:4d} (+15: {sc15[k]:4d})")

    print("\n--- 理论最高一速潜力（各非鞋部位 Top1 速度件） ---")
    slots = ["Weapon", "Helmet", "Armor", "Necklace", "Ring"]
    best_all, best_sp = {}, {}
    for sl in slots:
        cands = sorted([i for i in items if i.get("gear") == sl], key=lambda x: -x["_spd"])
        cands_sp = sorted([i for i in items if i.get("gear") == sl and i.get("set") == "SpeedSet"], key=lambda x: -x["_spd"])
        best_all[sl] = cands[0]["_spd"] if cands else 0
        best_sp[sl] = cands_sp[0]["_spd"] if cands_sp else 0
        if cands:
            top = cands[0]
            owner = hero_by_id.get(str(top.get("ingameEquippedId", "")))
            owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(top) else "背包闲置")
            pve_tag = " [🔒PvE保护]" if owner and owner.get("name") in DEFAULT_PVE_PROTECTED else ""
            print(f"  {GEAR_ZH[sl]}: {int(top['_spd'])}速 Lv{top['_eff_lv']} {set_display_name(top['set'])} <- {owner_cn}{pve_tag}")

    max_gear_spd = 0
    for off in slots + ["Boots"]:
        tot = 45 + sum(best_all[sl] if sl == off else best_sp[sl] for sl in slots)
        max_gear_spd = max(max_gear_spd, tot)
    print(f"  -> 速度套+45速鞋理论上限: 岚(129基)={int(129*1.25+max_gear_spd)} | 新月露娜(124基)={int(124*1.25+max_gear_spd)} | 支配者莉莉亚斯(121基)={int(121*1.25+max_gear_spd)}")

    free_gems = sorted(
        [i for i in items if str(i.get("ingameEquippedId", "")) not in hero_by_id and (i["_gs"] >= 65 or i["_spd"] >= 15)],
        key=lambda x: (-x["_spd"], -x["_gs"]),
    )
    print(f"\n--- 背包闲置极品 (GS>=65 或 速>=15): 共 {len(free_gems)} 件，展示前 {min(top_n, len(free_gems))} 件 ---")
    for i in free_gems[:top_n]:
        loc = "保管箱" if is_in_storage(i) else "背包"
        print(
            f"  [{loc}] Lv{i['_eff_lv']}+{i['enhance']:2d} {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])}"
            f"({STAT_ZH.get(i['main']['type'], i['main']['type'])}) GS={i['_gs']:4.1f} 速={int(i['_spd']):2d}"
        )

    unref = recommend_reforge(items, profile=profile)
    print(
        f"\n--- 优先重铸 Lv85 +15 优质胚 (重铸后ES>={profile.reforge_cull_es} 或高速保护): "
        f"共 {len(unref)} 件，展示前 {min(10, len(unref))} 件 ---"
    )
    for i in unref[:10]:
        owner = hero_by_id.get(str(i.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(i) else "背包闲置")
        _, r_es, r_spd = estimate_reforged_lv90(i)
        print(
            f"  {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} "
            f"GS={i['_gs']:4.1f} 重铸ES={r_es:4.1f} 速={int(i['_spd']):2d}->{r_spd:2d} <- {owner_cn}"
        )

    mod_cands = recommend_mod_candidates(items, min_enhance=15, profile=profile)
    print(f"\n--- Top 待转换 +15 极品清单（上级变换石；建议联动 fribbels_optimize(use_substat_mods=True)）: 共 {len(mod_cands)} 件，展示前 {min(10, len(mod_cands))} 件 ---")
    for i, mp in mod_cands[:10]:
        owner = hero_by_id.get(str(i.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(i) else "背包闲置")
        print(
            f"  Lv{i['_eff_lv']}+15 {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} "
            f"有效GS {mp['pre_mod_effective_gs']}->{mp['post_mod_effective_gs']}(+{mp['effective_gs_gain']}) "
            f"[{mp['source_stat_zh']}({mp['source_rolls']}跳)->{mp['target_stat_zh']}] <- {owner_cn}"
        )

    if herodata:
        unbuilt_ml5 = []
        for h in heroes:
            m = herodata.get(h.get("name", ""))
            if m and m.get("rarity") == 5 and m.get("attribute") in ("light", "dark") and len(hero_items[str(h.get("id"))]) == 0:
                unbuilt_ml5.append(cn(h["name"]))
        if unbuilt_ml5:
            print(f"\n--- 未穿装光暗 5★ ({len(unbuilt_ml5)}): {'、'.join(sorted(set(unbuilt_ml5)))} ---")
    return 0


def run_mod(
    json_path: str | None,
    single: str = "",
    fribbels_dir: str | None = None,
    top_n: int = 15,
    min_enhance: int = 15,
) -> int:
    """属性变换石（上级变换石）单件分析或全号 Top 待转换极品榜单。"""
    _ensure_utf8_stdout()
    b = _get_rules_bundle()
    if single:
        it = parse_single_spec(single)
        mp = recommend_mod_gem(it)
        print(
            f"属性变换石分析 [v{b['rule_version']}/{b['game_baseline']}] | "
            f"Lv{effective_level(it)}+{it['enhance']} {RANK_ZH.get(it['rank'], it['rank'])} "
            f"{set_display_name(it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}"
        )
        print(
            f"  变换前有效GS={mp['pre_mod_effective_gs']} -> 变换后预期有效GS={mp['post_mod_effective_gs']} "
            f"(增益 {mp['effective_gs_gain']:+.1f}) | 跳数分级={mp['tier_label'] or mp['tier']}"
        )
        if mp["locked_to_modified_slot"]:
            print(f"  槽位约束: 已存在 modified 词条，锁定仅可重洗「{mp['source_stat_zh']}」")
        print(f"  建议: {mp['suggestion']}")
        if mp["warning"]:
            print(f"  风险提示: {mp['warning']}")
        print(f"  配装联动: {mp['fribbels_hint']}")
        return 0

    src = _require_export_json(json_path)
    with open(src, encoding="utf-8") as f:
        d = json.load(f)
    _, zh_map = load_fribbels_meta(fribbels_dir)
    cn = lambda name: zh_map.get(name, name)
    heroes = d.get("heroes", [])
    items = d.get("items", [])
    hero_by_id = {str(h.get("id")): h for h in heroes}
    cands = recommend_mod_candidates(items, min_enhance=min_enhance)

    print(
        f"=== 属性变换石 Top 待转换装备清单 ({os.path.basename(src)}, +{min_enhance} 及以上) ==="
    )
    print(f"规则基线: v{b['rule_version']} ({b['game_baseline']}) | 符合推荐条件: {len(cands)} 件，展示前 {min(top_n, len(cands))} 件")
    for it, mp in cands[:top_n]:
        owner = hero_by_id.get(str(it.get("ingameEquippedId", "")))
        owner_cn = cn(owner["name"]) if owner else ("装备保管箱" if is_in_storage(it) else "背包闲置")
        hp_tag = " [💎高潜能]" if mp["high_mod_potential"] else ""
        print(
            f"  Lv{effective_level(it)}+{it['enhance']:2d} {set_display_name(it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}{hp_tag} "
            f"有效GS {mp['pre_mod_effective_gs']}->{mp['post_mod_effective_gs']}(+{mp['effective_gs_gain']}) | "
            f"{mp['suggestion']} <- {owner_cn}"
        )
    print("提示: 实际换装优化时，请联动调用 fribbels_optimize(use_substat_mods=True) 自动搜索最优变换石组合。")
    return 0
