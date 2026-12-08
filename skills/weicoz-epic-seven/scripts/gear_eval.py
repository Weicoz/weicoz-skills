#!/usr/bin/env python3
"""《第七史诗》账号体检、双轨强化止损、属性变换石（含 min_reserve）与 K1–K8 跨界保底引擎（v1.2.1 / 规则 v2.2）。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations
import json, os, statistics, sys, time
from typing import Any

DEFAULT_RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "references", "gear_rules.json")
_REQ_SECTIONS = ("rule_version", "game_baseline", "last_verified", "es_bonus_anchors", "flat_gs_divisors", "substat_gs_weights", "reforge_lv90_gains", "sets", "cohesive_clusters", "stage_thresholds", "track_b_speed_rules", "k_archetypes", "account_stages", "mod_gem")
_RULES_CACHE: dict[tuple[str, int], dict[str, Any]] = {}
_DEF_BUNDLE_CACHE: tuple[float, dict[str, Any]] | None = None
_GAVELEET_CACHE: dict[str, bool] = {}

_STAT_BIT = {"AttackPercent": 1, "HealthPercent": 2, "DefensePercent": 4, "CriticalHitChancePercent": 8, "CriticalHitDamagePercent": 16, "EffectivenessPercent": 32, "EffectResistancePercent": 64, "Speed": 128, "Attack": 256, "Health": 512, "Defense": 1024}
_STAT_IDX = {"AttackPercent": 0, "HealthPercent": 1, "DefensePercent": 2, "CriticalHitChancePercent": 3, "CriticalHitDamagePercent": 4, "EffectivenessPercent": 5, "EffectResistancePercent": 6, "Speed": 7}
_SPD_BIT, _FLAT_MASK, _PCT_MAIN_MASK = 128, 1792, 0x7F
_PC11 = tuple(i.bit_count() for i in range(2048))
_FALLBACK_MOD = ("CriticalHitDamagePercent", "CriticalHitChancePercent", "AttackPercent", "HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent", "Speed")
_OFFENSE_MOD = frozenset({"DestructionSet", "CriticalSet", "AttackSet", "PenetrationSet", "FervorSet", "TorrentSet", "RageSet"})
_TANK_MOD = frozenset({"HealthSet", "DefenseSet", "CounterSet", "LifestealSet", "ProtectionSet", "InjurySet"})
_RIGHT_SLOTS = frozenset({"Necklace", "Ring", "Boots"})
_FRIBBELS_HINT = "可联动 fribbels_optimize(use_substat_mods=True) 在全员配装时自动模拟上级变换石增益"
_EMPTY_MOD_BASE = {"eligible": False, "recommended": False, "high_mod_potential": False, "locked_to_modified_slot": False, "modified_slot_index": None, "source_index": None, "source_stat": "", "source_stat_zh": "", "source_value": 0.0, "source_rolls": 0, "target_stat": "", "target_stat_zh": "", "expected_range": None, "expected_value": 0.0, "tier": "none", "tier_label": "", "effective_gs_gain": 0.0, "net_total_gs_delta": 0.0, "warning": "", "fribbels_hint": _FRIBBELS_HINT}
_SKIPPED_MOD = {**_EMPTY_MOD_BASE, "range_tier": "skipped", "pre_mod_effective_gs": 0.0, "post_mod_effective_gs": 0.0, "pre_mod_total_gs": 0.0, "post_mod_total_gs": 0.0, "post_mod_reforged_es": 0.0, "suggestion": ""}
_SMAX85 = {"AttackPercent": 8.0, "HealthPercent": 8.0, "DefensePercent": 8.0, "EffectivenessPercent": 8.0, "EffectResistancePercent": 8.0, "Speed": 5.0, "CriticalHitChancePercent": 5.0, "CriticalHitDamagePercent": 7.0, "Attack": 47.0, "Health": 210.0, "Defense": 35.0}
_SMAX88 = {**_SMAX85, "AttackPercent": 9.0, "HealthPercent": 9.0, "DefensePercent": 9.0, "EffectivenessPercent": 9.0, "EffectResistancePercent": 9.0, "CriticalHitChancePercent": 6.0, "CriticalHitDamagePercent": 8.0, "Attack": 50.0, "Health": 230.0, "Defense": 38.0}
_REF_TH = {"AttackPercent": (8, 14, 20, 26, 32), "HealthPercent": (8, 14, 20, 26, 32), "DefensePercent": (8, 14, 20, 26, 32), "EffectivenessPercent": (8, 14, 20, 26, 32), "EffectResistancePercent": (8, 14, 20, 26, 32), "CriticalHitChancePercent": (5, 9, 13, 17, 21), "CriticalHitDamagePercent": (7, 13, 19, 25, 31), "Attack": (47, 90, 135, 180, 225), "Health": (210, 410, 610, 810, 1010), "Defense": (35, 68, 102, 135, 168)}


def _stats_mask(stats) -> int:
    m = 0
    for st in stats:
        m |= _STAT_BIT.get(st, 0)
    return m


def resolve_gear_rules_path(path: str | None = None) -> str:
    if path and str(path).strip():
        return os.path.abspath(str(path).strip())
    return os.path.abspath(p) if (p := os.environ.get("E7_GEAR_RULES_PATH", "").strip()) else DEFAULT_RULES_PATH


def _validate_gear_rules(data: Any, src_path: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError(f"gear_rules.json 根节点必须为 JSON 对象: {src_path}")
    if missing := [k for k in _REQ_SECTIONS if k not in data]:
        raise ValueError(f"gear_rules.json 缺少必需字段 {missing}: {src_path}")
    return data


def load_gear_rules(path: str | None = None) -> dict[str, Any]:
    resolved = resolve_gear_rules_path(path)
    if not os.path.isfile(resolved):
        raise FileNotFoundError(f"未找到装备规则真源 JSON：{resolved}\n请检查文件是否存在或设置 E7_GEAR_RULES_PATH。")
    with open(resolved, encoding="utf-8") as f:
        return _validate_gear_rules(json.load(f), resolved)


_main_compat = lambda is_r, mb, cm: (not is_r) or (mb == _SPD_BIT) or bool(mb & _PCT_MAIN_MASK & cm)


def _compile_rules_bundle(raw: dict[str, Any], resolved_path: str) -> dict[str, Any]:
    sc, st_cfg, tb = raw["sets"], raw["stage_thresholds"], raw["track_b_speed_rules"]
    k_raw, mg = raw["k_archetypes"], raw["mod_gem"]
    es_anc = {int(lv): tuple(float(v) for v in vals) for lv, vals in raw["es_bonus_anchors"].items()}

    def i16(a: tuple[float, ...]) -> tuple[float, ...]:
        return tuple(
            float(a[min(e // 3, 5)]) if (e >= 15 or e % 3 == 0)
            else a[e // 3] + (a[e // 3 + 1] - a[e // 3]) * ((e % 3) / 3.0)
            for e in range(16)
        )

    es_curves = tuple((lv, i16(es_anc[lv])) for lv in sorted(es_anc, reverse=True))
    weights = {k: float(v) for k, v in raw["substat_gs_weights"].items()}
    divisors = {k: float(v) for k, v in raw["flat_gs_divisors"].items()}
    factors = {**weights, **{k: 1.0 / v for k, v in divisors.items() if v > 0}}
    ref_gains = {st: {int(r): int(g) for r, g in tbl.items()} for st, tbl in raw["reforge_lv90_gains"].items()}
    ref_arr = {st: tuple(tbl.get(r, 0) for r in range(7)) for st, tbl in ref_gains.items()}
    stat_info = {
        st: (_STAT_BIT[st], _STAT_IDX.get(st, -1), factors.get(st, 0.0), ref_arr.get(st, (0,) * 7))
        for st in _STAT_BIT
    }

    clusters = tuple(set(c["stats"]) for c in raw["cohesive_clusters"])
    c_masks = tuple(_stats_mask(c["stats"]) for c in raw["cohesive_clusters"])
    c_stats = tuple(
        tuple(st for st in c["stats"] if st not in ("Attack", "Health", "Defense"))
        for c in raw["cohesive_clusters"]
    )
    set_grp_map = {
        sn: (
            1 if sn in _OFFENSE_MOD else (
                2 if sn in _TANK_MOD else (
                    3 if sn in ("HitSet", "WeakeningSet") else (
                        4 if sn == "ResistSet" else 0
                    )
                )
            )
        )
        for sn in sc["zh"]
    }
    compat_masks, compat_scored, cohesive4 = {}, {}, {}
    p0_syn_lut, coh3_lut, coh4_lut = {}, {}, {}
    default_quartet = ("HealthPercent", "DefensePercent", "EffectivenessPercent", "EffectResistancePercent")
    qm = _stats_mask(raw.get("pure_support_quartet", default_quartet))
    for is_r in (False, True):
        for mb in (0, *_STAT_BIT.values()):
            idxs = [i for i, cm in enumerate(c_masks) if _main_compat(is_r, mb, cm)]
            cms = compat_masks[(is_r, mb)] = tuple(c_masks[i] for i in idxs)
            c4 = cohesive4[(is_r, mb)] = frozenset(
                a | b | c | d
                for i in idxs
                for a, b, c, d in combinations((1 << k for k in range(8) if c_masks[i] & (1 << k)), 4)
            )
            q_ok = _main_compat(is_r, mb, qm | _SPD_BIT)
            p0_syn_lut[(is_r, mb)] = tuple(
                ((m & qm) == qm and q_ok) or any(_PC11[m & cm] >= 3 for cm in cms)
                for m in range(256)
            )
            coh3_lut[(is_r, mb)] = tuple(_PC11[m] >= 3 and any((m & cm) == m for cm in cms) for m in range(256))
            coh4_lut[(is_r, mb)] = tuple(m in c4 for m in range(256))
            for sg in range(5):
                compat_scored[(is_r, mb, sg)] = tuple(
                    (
                        i,
                        c_masks[i],
                        (6.0 if sg == 1 and (c_masks[i] & 17) else 0.0)
                        + (4.0 if sg == 2 and (c_masks[i] & 6) else 0.0)
                        + (12.0 if sg == 3 and (c_masks[i] & 32) else 0.0)
                        + (12.0 if sg == 4 and (c_masks[i] & 64) else 0.0),
                    )
                    for i in idxs
                )

    raw_ref = mg.get("reforged_greater_ranges") or mg.get("greater_ranges") or {}
    raw_unref = mg.get("unreforged_greater_ranges") or raw_ref
    mg_ref = {st: {int(r): (int(b[0]), int(b[1])) for r, b in tbl.items()} for st, tbl in raw_ref.items()}
    mg_unref = {st: {int(r): (int(b[0]), int(b[1])) for r, b in tbl.items()} for st, tbl in raw_unref.items()}
    rq = float(mg.get("expected_roll_quality", 0.50))
    mod_cands = {}
    for use_ref, tbl in ((True, mg_ref), (False, mg_unref)):
        for r in range(1, 7):
            ir = {}
            for st, rm in tbl.items():
                if r not in rm:
                    continue
                lo, hi = rm[r]
                ev = round(lo + (hi - lo) * rq, 1)
                r_lo, r_hi = mg_ref[st][r]
                ref_ev = round(r_lo + (r_hi - r_lo) * rq, 1)
                fw = factors.get(st, 0.0)
                ir[st] = (_STAT_BIT.get(st, 0), lo, hi, ev, ev * fw, ref_ev * fw)
            for ci in (-1, *range(len(c_stats))):
                order = _FALLBACK_MOD if ci < 0 else tuple(dict.fromkeys((*c_stats[ci], *_FALLBACK_MOD)))
                cm = 0 if ci < 0 else c_masks[ci]
                mod_cands[(use_ref, r, ci)] = tuple((st, *ir[st], bool(ir[st][0] & cm)) for st in order if st in ir)

    kc, k1, k2, k3, k4, k5, k6, k7, k8 = (k_raw[k] for k in ("common", "K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8"))
    k6s = frozenset(k6["secondary_stats"])
    k_flat = (
        int(kc["min_stage"]),
        bool(kc.get("require_yellow_es", True)),
        {int(k): float(v) for k, v in kc["core_cuts"].items()},
        weights.get("CriticalHitChancePercent", 1.6),
        weights.get("CriticalHitDamagePercent", 1.14),
        weights.get("Speed", 2.0),
        (
            k1["label"], bool(k1.get("cr_must_be_zero", True)), float(k1["sum_min_base"]),
            float(k1["sum_min_core_offset"]), frozenset(k1["excluded_sets"]), frozenset(k1["excluded_right_mains"]),
        ),
        (
            k2["label"], bool(k2.get("cr_must_be_zero", True)), bool(k2.get("cd_must_be_zero", True)),
            float(k2["support_sum_min"]), frozenset(k2["excluded_sets"]), frozenset(k2["excluded_right_mains"]),
        ),
        (
            k3["label"], bool(k3.get("atk_must_be_zero", True)), float(k3["crit_score_min"]),
            frozenset(k3["excluded_sets"]), frozenset(k3["excluded_right_mains"]),
        ),
        (
            k4["label"], float(k4["crit_score_min"]), float(k4["tank_sum_min"]),
            frozenset(k4["excluded_sets"]), frozenset(k4["excluded_right_mains"]),
            frozenset(k4["tank_only_excluded_right_mains"]),
        ),
        (
            k5["label"], float(k5["min_spd"]), float(k5["min_atk"]), float(k5["min_crit_score"]),
            frozenset(k5["excluded_sets"]), frozenset(k5["excluded_right_mains"]),
        ),
        (
            k6["label"], float(k6["secondary_min"]),
            "AttackPercent" in k6s, "DefensePercent" in k6s, "HealthPercent" in k6s,
            "CriticalHitDamagePercent" in k6s,
            frozenset(k6["excluded_sets"]), frozenset(k6["excluded_right_mains"]),
        ),
        (
            k7["label"], frozenset(k7["allowed_sets"]), float(k7["bulk_sum_min"]),
            frozenset(k7["allowed_right_mains"]),
        ),
        (
            k8["label"],
            tuple(float(k8["thresholds_le_9"][x]) for x in ("pct", "cd", "cr", "spd")),
            tuple(float(k8["thresholds_gt_9"][x]) for x in ("pct", "cd", "cr", "spd")),
        ),
    )
    tiers, mr = mg["roll_efficiency_tiers"], mg.get("min_reserve") or {}
    mg_forb = {sl: frozenset(sts) for sl, sts in mg.get("slot_forbidden_stats", {}).items()}
    mg_prot = {sn: frozenset(sts) for sn, sts in mg.get("set_protected_stats", {}).items()}
    quartet = set(raw.get("pure_support_quartet", default_quartet))
    mod_cfg = (
        tiers["1"], tiers["2"], tiers["3"],
        bool(mg.get("allow_speed_target_default", False)),
        float(mg.get("min_effective_gs_gain", 4.0)),
        float(mg.get("min_net_total_gs_delta", -2.0)),
        float(mg.get("min_remod_net_total_gs_delta", 3.0)),
        float(mg.get("min_remod_speed_gain", 1.5)),
        float(tiers["2"].get("min_gs_for_roll2", 58.0)),
        int(tiers["2"].get("min_spd_for_roll2", 14)),
        float(mg.get("min_p15_gs_for_top_list", 55.0)),
        int(mg.get("min_p15_spd_for_top_list", 13)),
    )
    return {
        "raw": raw, "path": resolved_path, "rule_version": str(raw["rule_version"]),
        "game_baseline": str(raw["game_baseline"]), "last_verified": str(raw["last_verified"]),
        "herodata_stale_days": int(raw.get("herodata_stale_days", 30)),
        "stage_zh": {k: v["label_zh"] for k, v in raw["account_stages"]["stages"].items()},
        "set_zh": dict(sc["zh"]), "extended_sets": frozenset(sc["extended_whitelist"]),
        "pure_offense_sets": frozenset(sc["pure_offense_conflict"]),
        "pure_offense_mains": frozenset(sc.get("pure_offense_conflict_mains", ("EffectResistancePercent", "EffectivenessPercent"))),
        "torrent_mains": frozenset(sc.get("torrent_conflict_mains", ("HealthPercent", "DefensePercent"))),
        "relaxed_plus0_sets": frozenset(sc["relaxed_plus0"]),
        "default_scarce_sets": frozenset(sc["default_scarce"]),
        "scarce_set_total_cut": int(sc["scarcity_cuts"]["scarce_set_total"]),
        "scarce_slot_set_cut": int(sc["scarcity_cuts"]["scarce_slot_set"]),
        "abundant_set_total_cut": int(sc["scarcity_cuts"]["abundant_set_total"]),
        "scarce_yellow_tolerance": float(sc["scarcity_cuts"].get("scarce_yellow_tolerance", 1.0)),
        "cohesive_clusters": clusters, "compat_masks": compat_masks, "compat_scored": compat_scored,
        "cohesive4": cohesive4, "p0_syn_lut": p0_syn_lut, "coh3_lut": coh3_lut, "coh4_lut": coh4_lut,
        "set_grp_map": set_grp_map, "pure_support_quartet": quartet, "pure_support_mask": qm,
        "es_bonus_anchors": es_anc, "es_curves": es_curves, "es_by_lv": dict(es_curves),
        "es_min_lv": min(es_anc), "es_below_70_min_scale": float(raw.get("es_below_70_min_scale", 0.45)),
        "es_90_15": float(es_anc[90][5]), "gs_factors": factors, "reforge_lv90_gains": ref_gains,
        "stat_info": stat_info,
        "heroic_green": {int(k): float(v) for k, v in st_cfg["heroic"]["green"].items()},
        "heroic_yellow": {int(k): float(v) for k, v in st_cfg["heroic"]["yellow"].items()},
        "epic88_green": {int(k): float(v) for k, v in st_cfg["epic_88_plus"]["green"].items()},
        "epic88_yellow": {int(k): float(v) for k, v in st_cfg["epic_88_plus"]["yellow"].items()},
        "epic88_single_flat_plus0": float(
            st_cfg["epic_88_plus"].get("single_flat_plus0", float(st_cfg["epic_88_plus"]["green"]["0"]) + 2.0)
        ),
        "epic85_green": {int(k): float(v) for k, v in st_cfg["epic_85"]["green"].items()},
        "epic85_yellow": {int(k): float(v) for k, v in st_cfg["epic_85"]["yellow"].items()},
        "epic85_p0": {k: float(v) for k, v in st_cfg["epic_85"]["plus0_base"].items()},
        "track_b_exclude_slots": frozenset(tb.get("exclude_slots", ["Boots"])),
        "track_b_plus0": tb["plus0"], "track_b_flat_right": tb["flat_right"],
        "track_b_mid": {g: {int(k): int(v) for k, v in tbl.items()} for g, tbl in tb["mid_stages"].items()},
        "k_flat": k_flat, "account_stages": raw["account_stages"], "mod_cands": mod_cands,
        "mod_gem_reforged_ranges": mg_ref, "mod_gem_unreforged_ranges": mg_unref,
        "mod_gem_forbidden": mg_forb, "mod_gem_set_protected": mg_prot,
        "mod_forb_m": {sl: _stats_mask(sts) for sl, sts in mg_forb.items()},
        "mod_prot_m": {sn: _stats_mask(sts) for sn, sts in mg_prot.items()},
        "mod_cfg": mod_cfg,
        "mr_default": int(mr.get("default", 2)),
        "mr_core": {k: int(v) for k, v in (mr.get("core_stats") or {}).items()},
    }


def _get_rules_bundle(rules: dict[str, Any] | None = None, path: str | None = None) -> dict[str, Any]:
    global _DEF_BUNDLE_CACHE
    if rules is not None:
        if "_compiled_bundle" in rules:
            return rules["_compiled_bundle"]
        return _compile_rules_bundle(_validate_gear_rules(rules, "<in-memory>"), "<in-memory>")
    env_p = os.environ.get("E7_GEAR_RULES_PATH", "").strip()
    if path is None and not env_p:
        if _DEF_BUNDLE_CACHE is not None and (time.monotonic() - _DEF_BUNDLE_CACHE[0]) < 0.5:
            return _DEF_BUNDLE_CACHE[1]
        resolved = DEFAULT_RULES_PATH
    else:
        resolved = resolve_gear_rules_path(path)
    try:
        mtime_ns = os.stat(resolved).st_mtime_ns
    except OSError:
        raise FileNotFoundError(f"未找到装备规则真源 JSON：{resolved}\n请检查文件是否存在或设置 E7_GEAR_RULES_PATH。")
    if (cached := _RULES_CACHE.get((resolved, mtime_ns))) is None:
        cached = _compile_rules_bundle(load_gear_rules(resolved), resolved)
        _RULES_CACHE.clear()
        _RULES_CACHE[(resolved, mtime_ns)] = cached
    if path is None and not env_p:
        _DEF_BUNDLE_CACHE = (time.monotonic(), cached)
    return cached


_INIT = _get_rules_bundle()
RULE_VERSION = _INIT["rule_version"]
GAME_BASELINE = _INIT["game_baseline"]
LAST_VERIFIED = _INIT["last_verified"]
HERODATA_STALE_DAYS = _INIT["herodata_stale_days"]
STAGE_ZH, SET_ZH = dict(_INIT["stage_zh"]), dict(_INIT["set_zh"])
GEAR_ZH = {"Weapon": "武器", "Helmet": "头盔", "Armor": "衣服", "Necklace": "项链", "Ring": "戒指", "Boots": "鞋子"}
RANK_ZH = {"Epic": "红", "Heroic": "紫", "Rare": "蓝", "Good": "绿", "Normal": "白"}
STAT_ZH = {"AttackPercent": "攻击%", "HealthPercent": "生命%", "DefensePercent": "防御%", "Attack": "固定攻", "Health": "固定血", "Defense": "固定防", "Speed": "速度", "EffectResistancePercent": "效果抗性%", "CriticalHitChancePercent": "暴击率%", "CriticalHitDamagePercent": "暴击伤害%", "EffectivenessPercent": "效果命中%", "DualAttackChancePercent": "夹攻率%"}
EXTENDED_SET_WHITELIST, PURE_OFFENSE_SETS = set(_INIT["extended_sets"]), set(_INIT["pure_offense_sets"])
RELAXED_PLUS0_SETS, DEFAULT_SCARCE_SETS = set(_INIT["relaxed_plus0_sets"]), set(_INIT["default_scarce_sets"])
SCARCE_SET_TOTAL_CUT = _INIT["scarce_set_total_cut"]
SCARCE_SLOT_SET_CUT = _INIT["scarce_slot_set_cut"]
ABUNDANT_SET_TOTAL_CUT = _INIT["abundant_set_total_cut"]
FLAT_SUBS = {"Attack", "Health", "Defense"}
PERCENT_MAIN_STATS = {"AttackPercent", "HealthPercent", "DefensePercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent"}
COHESIVE_STAT_CLUSTERS, PURE_SUPPORT_QUARTET = _INIT["cohesive_clusters"], set(_INIT["pure_support_quartet"])
LEVEL_ES_BONUS_ANCHORS, REFORGE_LV90_GAINS = dict(_INIT["es_bonus_anchors"]), dict(_INIT["reforge_lv90_gains"])
DEFAULT_PVE_PROTECTED = {"Sigret", "Furious", "Muwi", "Brieg", "Seaside Bellona", "Bellona", "Straze", "Vivian", "Cermia", "Immortal Wukong", "Cecilia", "Watcher Schuri", "Mascot Hazel", "Tamarinne", "Iseria", "Roana", "Adventurer Ras", "Sinful Angelica", "Commander Lorina", "Angelic Montmorancy"}
NON_BOOTS_SLOTS, ALL_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring"), ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")

def _as_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return isinstance(v, str) and v.strip().lower() in ("true", "1", "yes")


def is_unknown_set(sn: str, rules: dict[str, Any] | None = None) -> bool:
    return bool(sn) and sn not in _get_rules_bundle(rules)["set_zh"]


def set_display_name(sn: str, rules: dict[str, Any] | None = None) -> str:
    zh = _get_rules_bundle(rules)["set_zh"]
    if sn and sn not in zh:
        return f"未知新套装:{sn}(请核对版本更新)"
    return zh.get(sn, sn)


def is_in_storage(it: dict) -> bool:
    return _as_bool(it.get("storage", False))


def is_locked(it: dict) -> bool:
    return _as_bool(it.get("locked", False)) or _as_bool(it.get("l", False))


def spd_sub(it: dict) -> float:
    return sum(float(s["value"]) for s in it.get("substats", ()) if s["type"] == "Speed")


def calc_gs(it: dict, rules: dict[str, Any] | None = None) -> float:
    factors = _get_rules_bundle(rules)["gs_factors"]
    return round(sum(float(s["value"]) * factors.get(s["type"], 0.0) for s in it.get("substats", ())), 1)


def get_mod_gem_min_reserve(st: str, rules: dict[str, Any] | None = None) -> int:
    b = _get_rules_bundle(rules)
    return b["mr_core"].get(st, b["mr_default"])


def check_herodata_freshness(fribbels_dir: str | None = None, stale_days: int = HERODATA_STALE_DAYS, now_ts: float | None = None) -> dict:
    if not (fdir := (fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "")).strip()):
        return {"found": False, "path": "", "age_days": None, "is_stale": False, "message": "herodata.json: 未配置 E7_FRIBBELS_DIR（跳过缓存时效检测）"}
    if not os.path.isfile(hd := os.path.join(fdir, "data", "cache", "herodata.json")):
        return {"found": False, "path": hd, "age_days": None, "is_stale": False, "message": "herodata.json: 未在 Fribbels 目录找到缓存文件"}
    age = max(0.0, ((time.time() if now_ts is None else now_ts) - os.path.getmtime(hd)) / 86400.0)
    stale = age > float(stale_days)
    msg = (
        f"⚠️ herodata.json 已过期 {age:.1f} 天（>{stale_days}天阈值），建议启动 Fribbels 更新"
        if stale else f"herodata.json 缓存距今 {age:.1f} 天（有效期内 <= {stale_days} 天）"
    )
    return {"found": True, "path": hd, "age_days": round(age, 1), "is_stale": stale, "message": msg}


def load_fribbels_meta(fribbels_dir: str | None = None) -> tuple[dict, dict]:
    if not (fdir := fribbels_dir or os.environ.get("E7_FRIBBELS_DIR", "").strip()):
        return {}, {}
    hd, zh = {}, {}
    if os.path.isfile(hp := os.path.join(fdir, "data", "cache", "herodata.json")):
        with open(hp, encoding="utf-8") as f:
            hd = json.load(f)
    if os.path.isfile(zp := os.path.join(fdir, "data", "locales", "zh", "translation.json")):
        with open(zp, encoding="utf-8") as f:
            stack = [json.load(f)]
        while stack:
            if isinstance(cur := stack.pop(), dict):
                for k, v in cur.items():
                    if isinstance(v, str): zh[k] = v
                    elif isinstance(v, dict): stack.append(v)
    return hd, zh


def effective_level(it: dict) -> int:
    lv = int(it.get("level", 85) or 0)
    if lv == 56 and str(it.get("code") or "").startswith("esh1_"):
        m = it.get("main") or {}
        mt, mv = m.get("type", ""), float(m.get("value", 0) or 0)
        pct_60 = (
            "AttackPercent", "HealthPercent", "DefensePercent",
            "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent",
        )
        if (
            (mt == "Speed" and mv >= 40)
            or (mt == "CriticalHitChancePercent" and mv >= 50)
            or (mt in pct_60 and mv >= 60)
            or (mt == "Attack" and mv >= 475)
            or (mt == "Defense" and mv >= 285)
            or (mt == "Health" and mv >= 2450)
        ):
            return 78
    return lv


def _main_enhance_bonus(lv: int, enh: int, b: dict[str, Any]) -> float:
    c = 0 if enh <= 0 else (15 if enh >= 15 else int(enh))
    if (curve := b["es_by_lv"].get(lv)) is not None:
        return curve[c]
    for thresh, cv in b["es_curves"]:
        if lv >= thresh:
            return cv[c]
    min_lv = b["es_min_lv"]
    scale = max(b["es_below_70_min_scale"], lv / float(min_lv))
    base, idx, rem = b["es_bonus_anchors"][min_lv], c // 3, c % 3
    if idx >= 5 or rem == 0:
        return round(base[min(idx, 5)] * scale, 2)
    v0 = round(base[idx] * scale, 2)
    v1 = round(base[idx + 1] * scale, 2)
    return v0 + (v1 - v0) * (rem / 3.0)


def est_ingame_es(it: dict, rules: dict[str, Any] | None = None) -> float:
    b = _get_rules_bundle(rules)
    gs = round(sum(float(s["value"]) * b["gs_factors"].get(s["type"], 0.0) for s in it.get("substats", ())), 1)
    return round(gs + _main_enhance_bonus(effective_level(it), int(it.get("enhance", 0)), b), 1)


def _sub_rolls(sub: dict, lv: int) -> int:
    if sub.get("rolls") is not None:
        return max(1, int(sub["rolls"]))
    mx = (_SMAX88 if lv >= 88 else _SMAX85).get(sub.get("type", ""))
    return 2 if (mx is not None and float(sub.get("value", 0) or 0) > mx) else 1


def _est_ref_rolls(sub: dict) -> int:
    if (raw := sub.get("rolls")) is not None:
        return 1 if (r := int(raw)) < 1 else (6 if r > 6 else r)
    st, val = sub["type"], float(sub["value"])
    if st == "Speed":
        return 1 if val <= 4 else (2 if val <= 7 else (3 if val <= 11 else (4 if val <= 14 else 5)))
    if (th := _REF_TH.get(st)) is None:
        return 1
    for i, bound in enumerate(th, 1):
        if val <= bound:
            return i
    return 6


def is_gaveleets(it: dict, eff_lv: int | None = None) -> bool:
    if (effective_level(it) if eff_lv is None else eff_lv) != 85 or not (name := str(it.get("name") or "").strip().lower()):
        return False
    if (hit := _GAVELEET_CACHE.get(name)) is None:
        hit = ("gaveleet" in name) or SequenceMatcher(None, "gaveleet's", name).ratio() > 0.45
        if len(_GAVELEET_CACHE) < 4096:
            _GAVELEET_CACHE[name] = hit
    return hit


def is_reforgeable(it: dict, eff_lv: int | None = None) -> bool:
    lv = effective_level(it) if eff_lv is None else eff_lv
    if lv != 85 or is_gaveleets(it, 85):
        return False
    rf = it.get("reforgeable")
    return rf is None or _as_bool(rf)


def is_reforgeable_now(it: dict, eff_lv: int | None = None, enh: int | None = None) -> bool:
    cur_enh = int(it.get("enhance", 0)) if enh is None else enh
    return cur_enh == 15 and is_reforgeable(it, eff_lv)


def estimate_reforged_lv90(it: dict, rules: dict[str, Any] | None = None) -> tuple[float, float, int]:
    b = _get_rules_bundle(rules)
    lv, enh, sinfo, subs = effective_level(it), int(it.get("enhance", 0)), b["stat_info"], it.get("substats", ())
    ref_now, raw_gs, spd, r_gs, r_spd = is_reforgeable_now(it, lv, enh), 0.0, 0.0, 0.0, 0.0
    for s in subs:
        t, v = s["type"], s["value"]
        info = sinfo.get(t)
        fw = info[2] if info is not None else 0.0
        raw_gs += v * fw
        if t == "Speed": spd += v
        if ref_now:
            nv = v + (info[3][_est_ref_rolls(s)] if info is not None else 0)
            r_gs += nv * fw
            if t == "Speed": r_spd += nv
    gs = round(raw_gs, 1)
    if not ref_now:
        return gs, round(gs + _main_enhance_bonus(lv, enh, b), 1), int(round(spd))
    rgs = round(r_gs, 1)
    return rgs, round(rgs + b["es_90_15"], 1), int(round(r_spd))


def compute_inventory_stats(items: list[dict]) -> tuple[dict[str, int], dict[str, int], dict[tuple[str, str], int]]:
    sc, sp15, ssc = Counter(), Counter(), Counter()
    for it in items:
        if sn := it.get("set", ""):
            sc[sn] += 1
            if int(it.get("enhance", 0)) >= 15: sp15[sn] += 1
            if it.get("gear"): ssc[(sn, it["gear"])] += 1
    return dict(sc), dict(sp15), dict(ssc)


@dataclass
class AccountProfile:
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
        stages = _get_rules_bundle(rules)["account_stages"]["stages"]
        norm = stage if stage in stages else "mid_late"
        cfg = stages[norm]
        return cls(
            stage=norm,
            reforge_cull_es=float(cfg["reforge_cull_es"]),
            plus0_strictness_delta=float(cfg["plus0_strictness_delta"]),
            slot_spd_protect={k: int(v) for k, v in cfg["default_slot_spd_protect"].items()},
        )

    @classmethod
    def from_items(cls, items: list[dict], rules: dict[str, Any] | None = None) -> "AccountProfile":
        b = _get_rules_bundle(rules)
        f, acct = b["gs_factors"], b["account_stages"]
        ec = acct["classification"]["early"]
        endc = acct["classification"]["endgame"]
        cal = acct["slot_top5_calibration"]
        sc: dict[str, int] = {}
        sp15: dict[str, int] = {}
        ssc: dict[tuple[str, str], int] = {}
        lv90, p15_gs, slot_spds = 0, [], {sl: [] for sl in ALL_SLOTS}
        for it in items:
            lv = it.get("level")
            lv = 85 if lv is None else (effective_level(it) if lv == 56 else int(lv))
            enh = int(it.get("enhance", 0))
            sn, gr = it.get("set", ""), it.get("gear", "")
            if sn:
                sc[sn] = sc.get(sn, 0) + 1
                if enh >= 15:
                    sp15[sn] = sp15.get(sn, 0) + 1
                if gr:
                    sk = (sn, gr)
                    ssc[sk] = ssc.get(sk, 0) + 1
            if lv >= 90:
                lv90 += 1
            subs = it.get("substats")
            need_gs, want_spd = (enh >= 15 and lv >= 85), (gr in slot_spds)
            if subs and (need_gs or want_spd):
                gs_s, sp_s = 0.0, 0.0
                for s in subs:
                    st, v = s["type"], s["value"]
                    if need_gs:
                        gs_s += v * f.get(st, 0.0)
                    if want_spd and st == "Speed":
                        sp_s += v
                if need_gs:
                    p15_gs.append(round(gs_s, 1))
                if want_spd:
                    slot_spds[gr].append(int(round(sp_s)))
            else:
                if need_gs:
                    p15_gs.append(0.0)
                if want_spd:
                    slot_spds[gr].append(0)
        med_gs = round(float(statistics.median(p15_gs)), 1) if p15_gs else 0.0
        is_early = (
            lv90 < int(ec["lv90_lt"])
            or len(p15_gs) < int(ec["lv85_plus_p15_lt"])
            or (med_gs < float(ec["low_median_gs_lt"]) and lv90 < int(ec["low_median_lv90_lt"]))
        )
        is_endgame = (
            (lv90 >= int(endc["high_lv90_ge"]) and med_gs >= float(endc["high_median_gs_ge"]))
            or (lv90 >= int(endc["very_high_lv90_ge"]) and med_gs >= float(endc["very_high_median_gs_ge"]))
        )
        stage = "early" if is_early else ("endgame" if is_endgame else "mid_late")
        st_cfg, bins, above = acct["stages"][stage], cal["bins"], int(cal["above_max_protect_spd"])
        slot_top5 = {sl: sorted(slot_spds[sl], reverse=True)[:5] for sl in ALL_SLOTS}
        slot_prot: dict[str, int] = {}
        for sl in NON_BOOTS_SLOTS:
            if stage == "early":
                slot_prot[sl] = int(bins[0]["protect_spd"])
            else:
                t5 = slot_top5[sl]
                fifth = t5[4] if len(t5) >= 5 else (t5[-1] if t5 else 0)
                slot_prot[sl] = next((int(e["protect_spd"]) for e in bins if fifth <= int(e["max_fifth"])), above)
        slot_prot["Boots"] = int(cal["boots_early_protect_spd"] if stage == "early" else cal["boots_default_protect_spd"])
        return cls(
            stage=stage,
            lv85_plus_p15_count=len(p15_gs),
            lv90_count=lv90,
            median_gs_85plus_p15=med_gs,
            reforge_cull_es=float(st_cfg["reforge_cull_es"]),
            plus0_strictness_delta=float(st_cfg["plus0_strictness_delta"]),
            slot_spd_protect=slot_prot,
            slot_top5_spd=slot_top5,
            set_counts=sc,
            set_p15_counts=sp15,
            slot_set_counts=ssc,
            has_inventory_stats=bool(items),
        )

    def slot_speed_protect(self, gear: str) -> int:
        return int(self.slot_spd_protect.get(gear, 12 if gear in ("Weapon", "Helmet") else 13))


def classify_scarcity(
    set_name: str,
    gear: str,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
    *,
    _b: dict[str, Any] | None = None,
) -> str:
    b = _b if _b is not None else _get_rules_bundle(rules)
    if set_name and set_name not in b["set_zh"]:
        return "unknown"
    eff_sc = set_counts if set_counts is not None else (profile.set_counts if (profile and profile.has_inventory_stats) else None)
    eff_ssc = (
        slot_set_counts if slot_set_counts is not None
        else (profile.slot_set_counts if (profile and profile.has_inventory_stats) else None)
    )
    if eff_sc is not None or eff_ssc is not None:
        raw_t = eff_sc.get(set_name, 0) if eff_sc is not None else None
        if raw_t is None:
            tot = None
        elif isinstance(raw_t, dict):
            tot = int(raw_t.get("total", 0))
        elif isinstance(raw_t, (tuple, list)) and raw_t:
            tot = int(raw_t[0])
        else:
            tot = int(raw_t or 0)
        slot_c = int(eff_ssc.get((set_name, gear), 0)) if eff_ssc is not None else None
        if (tot is not None and tot < b["scarce_set_total_cut"]) or (slot_c is not None and slot_c <= b["scarce_slot_set_cut"]):
            return "scarce"
        return "abundant" if (tot is not None and tot >= b["abundant_set_total_cut"]) else "normal"
    return "scarce" if set_name in b["default_scarce_sets"] else "normal"


def is_strong_set_main_conflict(sn: str, mt: str, rules: dict[str, Any] | None = None) -> bool:
    b = _get_rules_bundle(rules)
    return (sn == "TorrentSet" and mt in b["torrent_mains"]) or (sn in b["pure_offense_sets"] and mt in b["pure_offense_mains"])


def has_eff_res_fork(it: dict, eff_lv: int | None = None) -> bool:
    if int(it.get("enhance", 0)) < 6:
        return False
    lv, es, rs = (effective_level(it) if eff_lv is None else eff_lv), None, None
    for s in it.get("substats", ()):
        if s["type"] == "EffectivenessPercent": es = s
        elif s["type"] == "EffectResistancePercent": rs = s
    return bool(es and rs and _sub_rolls(es, lv) >= 2 and _sub_rolls(rs, lv) >= 2)


def _has_3coh(nf_m: int, is_r: bool, mbit: int, b: dict[str, Any]) -> bool:
    return b["coh3_lut"][(is_r, mbit)][nf_m & 255]


def _has_p0_syn(nf_m: int, is_r: bool, mbit: int, b: dict[str, Any]) -> bool:
    return b["p0_syn_lut"][(is_r, mbit)][nf_m & 255]


def has_three_cohesive_non_flat(it: dict, rules: dict[str, Any] | None = None) -> bool:
    nf = _stats_mask(s["type"] for s in it.get("substats", ()) if s["type"] not in FLAT_SUBS)
    return _has_3coh(
        nf, it.get("gear", "Weapon") in _RIGHT_SLOTS,
        _STAT_BIT.get((it.get("main") or {}).get("type", ""), 0),
        _get_rules_bundle(rules),
    )


def has_plus0_synergy(it: dict, rules: dict[str, Any] | None = None) -> bool:
    nf = _stats_mask(s["type"] for s in it.get("substats", ()) if s["type"] not in FLAT_SUBS)
    return _has_p0_syn(
        nf, it.get("gear", "Weapon") in _RIGHT_SLOTS,
        _STAT_BIT.get((it.get("main") or {}).get("type", ""), 0),
        _get_rules_bundle(rules),
    )


def _track_a_cuts(
    rank: str, lv: int, stage: int, gear: str, sn: str, mt: str,
    scar: str, d0: float, syn: bool, b: dict[str, Any],
) -> tuple[float, float]:
    if rank == "Heroic":
        g, y = b["heroic_green"][stage], b["heroic_yellow"][stage]
        return (round(g + d0, 1), round(y + d0, 1)) if stage == 0 else (g, y)
    if lv >= 88:
        g, y = b["epic88_green"][stage], b["epic88_yellow"][stage]
        return (round(g + d0, 1), round(y + d0, 1)) if stage == 0 else (g, y)
    if stage != 0:
        return b["epic85_green"][stage], b["epic85_yellow"][stage]
    rel, p0 = b["relaxed_plus0_sets"], b["epic85_p0"]
    relaxed_hit = (
        (((sn in rel and scar != "abundant") or scar in ("scarce", "unknown")) and (sn in rel or syn))
        or (gear == "Boots" and mt == "Speed")
    )
    base_c0 = p0["relaxed_or_speed_boots"] if relaxed_hit else (p0["synergy"] if syn else p0["no_synergy"])
    c0 = round(base_c0 + d0, 1)
    return c0, c0


def _track_a_thresholds(
    it: dict,
    eff_lv: int,
    scarcity: str = "normal",
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> tuple[dict[int, float], dict[int, float]]:
    b = _get_rules_bundle(rules)
    rk, gr, sn = it.get("rank", "Epic"), it.get("gear", "Weapon"), it.get("set", "")
    mt = (it.get("main") or {}).get("type", "")
    d0 = profile.plus0_strictness_delta if profile is not None else 0.0
    nf = _stats_mask(s["type"] for s in it.get("substats", ()) if s["type"] not in FLAT_SUBS)
    syn = _has_p0_syn(nf, gr in _RIGHT_SLOTS, _STAT_BIT.get(mt, 0), b)
    pairs = {st: _track_a_cuts(rk, eff_lv, st, gr, sn, mt, scarcity, d0, syn, b) for st in (0, 3, 6, 9, 12, 15)}
    return {st: p[0] for st, p in pairs.items()}, {st: p[1] for st, p in pairs.items()}


def _detect_cross(
    vals: list[float], stage: int, gear: str, sn: str, mt: str,
    es: float, ycut: float, fork: bool, b: dict[str, Any],
) -> list[str]:
    atk, hp, df, cr, cd, eff, res, spd = vals
    min_st, req_y, ccuts, w_cr, w_cd, w_spd, k1, k2, k3, k4, k5, k6, k7, k8 = b["k_flat"]
    hits, is_r = [], gear in _RIGHT_SLOTS
    strong_conflict = (
        (sn == "TorrentSet" and mt in b["torrent_mains"])
        or (sn in b["pure_offense_sets"] and mt in b["pure_offense_mains"])
    )
    if stage >= min_st and (es >= ycut or not req_y) and not (is_r and mt in FLAT_SUBS) and not fork and not strong_conflict:
        core = ccuts[stage] if stage in ccuts else ccuts[max(k for k in ccuts if k <= stage)]
        csc = cr * w_cr + cd * w_cd
        if (
            (cr == 0 or not k1[1]) and (atk >= core or cd >= core)
            and (atk + cd) >= max(k1[2], core + k1[3])
            and sn not in k1[4] and (not is_r or mt not in k1[5])
        ):
            hits.append(k1[0])
        if (
            (cr == 0 or not k2[1]) and (cd == 0 or not k2[2]) and atk >= core
            and (hp + df + spd * w_spd + eff + res) >= k2[3]
            and sn not in k2[4] and (not is_r or mt not in k2[5])
        ):
            hits.append(k2[0])
        if (atk == 0 or not k3[1]) and hp >= core and csc >= k3[2] and sn not in k3[3] and (not is_r or mt not in k3[4]):
            hits.append(k3[0])
        k4c, k4t = csc >= k4[1], (hp + res) >= k4[2]
        if df >= core and (k4c or k4t) and sn not in k4[3] and (not is_r or (mt not in k4[4] and (k4c or mt not in k4[5]))):
            hits.append(k4[0])
        if eff >= core and (spd >= k5[1] or atk >= k5[2] or csc >= k5[3]) and sn not in k5[4] and (not is_r or mt not in k5[5]):
            hits.append(k5[0])
        k6_sec = (
            (k6[2] and atk >= k6[1]) or (k6[3] and df >= k6[1])
            or (k6[4] and hp >= k6[1]) or (k6[5] and cd >= k6[1])
        )
        if res >= core and k6_sec and sn not in k6[6] and (not is_r or mt not in k6[7]):
            hits.append(k6[0])
        if sn in k7[1] and (hp >= core or df >= core) and (hp + df + res + eff) >= k7[2] and (not is_r or mt in k7[3]):
            hits.append(k7[0])
    t8 = k8[1] if stage <= 9 else k8[2]
    if atk >= t8[0] or hp >= t8[0] or df >= t8[0] or eff >= t8[0] or res >= t8[0] or cd >= t8[1] or cr >= t8[2] or spd >= t8[3]:
        hits.append(k8[0])
    return hits


def detect_cross_archetypes(
    it: dict,
    yellow_cut: float | None = None,
    rules: dict[str, Any] | None = None,
    *,
    eval_es: float | None = None,
) -> list[str]:
    b = _get_rules_bundle(rules)
    lv, enh = effective_level(it), int(it.get("enhance", 0))
    stage = 15 if enh >= 15 else (enh // 3) * 3
    gr, sn, mt = it.get("gear", "Weapon"), it.get("set", ""), (it.get("main") or {}).get("type", "")
    vals, nf = [0.0] * 8, 0
    for s in it.get("substats", ()):
        if (ix := _STAT_IDX.get(s["type"], -1)) >= 0:
            vals[ix], nf = float(s["value"]), nf | _STAT_BIT[s["type"]]
    es = est_ingame_es(it, rules={"_compiled_bundle": b}) if eval_es is None else float(eval_es)
    if yellow_cut is None:
        p0_syn = _has_p0_syn(nf, gr in _RIGHT_SLOTS, _STAT_BIT.get(mt, 0), b)
        _, yellow_cut = _track_a_cuts(it.get("rank", "Epic"), lv, stage, gr, sn, mt, "normal", 0.0, p0_syn, b)
    return _detect_cross(vals, stage, gr, sn, mt, es, yellow_cut, has_eff_res_fork(it, lv), b)


def _eval_track_b(
    rank: str, gear: str, sn: str, mt: str, lv: int, stage: int,
    spd: float, spd_r: int | None, es: float, fcnt: int, d0: float, b: dict[str, Any],
) -> tuple[str | None, bool]:
    if gear in b["track_b_exclude_slots"]:
        return None, False
    is_spd, is_wh = sn == "SpeedSet", gear in ("Weapon", "Helmet")
    if gear in ("Necklace", "Ring") and mt in FLAT_SUBS:
        fr = b["track_b_flat_right"]
        if stage == 0:
            r0 = int(fr["plus0_min_spd"])
            return (f"🔥赌速达标(右三固值{r0}速起赌，当前{int(spd)}速 >= +0红线{r0}速)", False) if spd >= r0 else (None, False)
        if stage == 3:
            r3, mr = int(fr["plus3_min_spd"]), int(fr["plus3_min_rolls"])
            hit = (spd_r >= mr and spd >= r3) if spd_r is not None else spd >= r3
            return (f"🔥赌速达标(右三固值+3已跳速，当前{int(spd)}速)", False) if hit else (None, False)
        if stage == 6:
            c6 = int(fr["plus6_speed_set_min_spd"] if is_spd else fr["plus6_other_set_min_spd"])
            return (f"🔥赌速达标(右三固值当前{int(spd)}速 >= +6红线{c6}速)", False) if spd >= c6 else (None, False)
        cut_key = (
            "plus9_hard_protect_min_spd" if stage == 9
            else ("plus12_hard_protect_min_spd" if stage == 12 else "plus15_hard_protect_min_spd")
        )
        cut = int(fr[cut_key])
        return (f"🔥赌速达标(右三固值+{stage}达{int(spd)}速 >= {cut}速绝不止损线)", True) if spd >= cut else (None, False)
    if stage == 0:
        p0 = b["track_b_plus0"]
        if lv <= 84:
            rl = int(p0["lv84_or_lower_min_spd"])
            return (f"🔥赌速达标(Lv{lv}<=84 {rl}速起赌，当前{int(spd)}速 >= +0红线{rl}速)", False) if spd >= rl else (None, False)
        if is_wh:
            if rank == "Epic":
                req = int(p0["epic_wh_dual_flat_min_spd"] if fcnt >= 2 else p0["epic_wh_min_spd"])
                extra = f"（含双固值要求>={req}速）" if fcnt >= 2 else ""
                return (f"🔥赌速达标(武/头当前{int(spd)}速 >= +0红线{req}速{extra})", False) if spd >= req else (None, False)
            rh = int(p0["heroic_wh_min_spd"])
            return (f"🔥赌速达标(紫装武/头当前{int(spd)}速 >= +0红线{rh}速，试+3)", False) if spd >= rh else (None, False)
        if rank == "Epic":
            if spd >= (reo := int(p0["epic_other_min_spd"])):
                return f"🔥赌速达标(当前{int(spd)}速 >= +0红线{reo}速)", False
            obs = p0["epic_other_3spd_high_es"]
            ecut = round(float(obs["base_es_cut"]) + d0, 1)
            obs_ok = spd >= int(obs["min_spd"]) and fcnt <= int(obs["max_flat_subs"]) and es >= ecut
            if obs_ok:
                return f"🔥赌速达标(3速高分观察：<={int(obs['max_flat_subs'])}固值且估ES={es} >= {ecut})", False
            return None, False
        rho = int(p0["heroic_other_min_spd"])
        return (f"🔥赌速达标(紫装当前{int(spd)}速 >= +0红线{rho}速)", False) if spd >= rho else (None, False)
    mid = b["track_b_mid"]
    bucket = (mid["epic_speed_set"] if is_spd else mid["epic_other_set"]) if rank == "Epic" else (
        mid["heroic_wh"] if is_wh else mid["heroic_other"]
    )
    cut = bucket[stage]
    return (f"🔥赌速达标(当前{int(spd)}速 >= +{stage}红线{cut}速)", False) if spd >= cut else (None, False)


def _empty_mod(rtier: str, total_gs: float, ref_es: float, sug: str = "") -> dict[str, Any]:
    return {
        "eligible": False, "recommended": False, "high_mod_potential": False,
        "range_tier": rtier, "locked_to_modified_slot": False, "modified_slot_index": None,
        "source_index": None, "source_stat": "", "source_stat_zh": "", "source_value": 0.0,
        "source_rolls": 0, "target_stat": "", "target_stat_zh": "", "expected_range": None,
        "expected_value": 0.0, "tier": "none", "tier_label": "",
        "pre_mod_effective_gs": total_gs, "post_mod_effective_gs": total_gs,
        "effective_gs_gain": 0.0, "pre_mod_total_gs": total_gs, "post_mod_total_gs": total_gs,
        "net_total_gs_delta": 0.0, "post_mod_reforged_es": ref_es,
        "warning": "", "suggestion": sug, "fribbels_hint": _FRIBBELS_HINT,
    }


def _best_cluster(
    nf_m: int, sub_meta: list, skip_idx: int, scored: tuple,
    forb_m: int, mbit: int, occ_m: int | None, allow_spd: bool, prot_m: int,
) -> tuple[int, int]:
    pprot = nf_m & prot_m
    ban = _FLAT_MASK | forb_m | mbit | (occ_m or 0) | (0 if allow_spd else _SPD_BIT)
    best_i, best_m, best_sc, n = -1, 0, -1.0, len(sub_meta)
    for ci, cm, sb in scored:
        mm = nf_m & cm
        base = (
            _PC11[mm] * 100.0
            + sb
            + (50.0 if (occ_m is not None and (cm & ~ban)) else 0.0)
            + (_PC11[pprot & cm] * 120.0 if pprot else 0.0)
        )
        if base + 120.0 < best_sc:
            continue
        gs_s = 0.0
        if mm:
            for j in range(n):
                if j != skip_idx and (sub_meta[j][2] & mm):
                    gs_s += sub_meta[j][3]
        if (sc := base + gs_s) > best_sc:
            best_sc, best_i, best_m = sc, ci, cm
    return best_i, best_m


def _mod_ineligible_reason(subs: tuple | list, rank: str, lv: int, enh: int) -> str:
    if not subs:
        return ""
    if rank not in ("Epic", "Heroic"):
        return "低品质装备不建议使用属性变换石"
    if lv <= 84:
        return f"Lv{lv}<=84 旧装不建议使用属性变换石"
    if rank == "Heroic" and enh == 0:
        return "紫装 +0 尚未开启第 4 条副词条，暂不评估属性变换石"
    return f"当前强化 +{enh} 未达 +9，暂不评估变换石潜能"


def _recommend_mod(
    b: dict[str, Any], lv: int, rank: str, gear: str, sn: str, mt: str, enh: int,
    subs: tuple | list, sub_meta: list, mod_idx: int | None, nf_all: int, flat_cnt: int,
    total_gs: float, es: float, spd: int, ref_es: float, ref_now: bool,
    *,
    allow_speed_target: bool | None = None,
    gem_inventory: dict | None = None,
    min_reserve: int | dict[str, int] | None = None,
) -> dict[str, Any]:
    use_ref, rtier = lv >= 90, ("reforged" if lv >= 90 else "unreforged")
    if not subs or rank not in ("Epic", "Heroic") or lv <= 84 or (rank == "Heroic" and enh == 0) or enh < 9:
        return _empty_mod(rtier, total_gs, ref_es, _mod_ineligible_reason(subs, rank, lv, enh))

    t1, t2, t3, allow_def, min_eg, min_nd, min_rmd, min_rms, min_gs2, min_spd2, _, _ = b["mod_cfg"]
    allow_spd = allow_def if allow_speed_target is None else bool(allow_speed_target)
    is_r, mbit, locked_mod = gear in _RIGHT_SLOTS, _STAT_BIT.get(mt, 0), (mod_idx is not None)
    if not locked_mod and flat_cnt == 0 and nf_all in b["cohesive4"][(is_r, mbit)]:
        res = _empty_mod(rtier, total_gs, ref_es, "副词条已同向协同或均为核心/速度词条，无需使用属性变换石")
        res["pre_mod_effective_gs"] = res["post_mod_effective_gs"] = round(sum(m[3] for m in sub_meta), 1)
        return res

    scored = b["compat_scored"][(is_r, mbit, b["set_grp_map"].get(sn, 0))]
    forb_m, prot_m = b["mod_forb_m"].get(gear, 0), b["mod_prot_m"].get(sn, 0)
    if enh >= 15:
        wip_ok = True
    else:
        wip_y = _track_a_cuts(rank, lv, (enh // 3) * 3, gear, sn, mt, "normal", 0.0, _has_p0_syn(nf_all, is_r, mbit, b), b)[1]
        wip_ok = es >= wip_y
    full_ci, full_m = -1, 0
    if not locked_mod:
        full_ci, full_m = _best_cluster(nf_all, sub_meta, -1, scored, 0, mbit, None, allow_spd, prot_m)
        cand_idxs = [
            i for i, m in enumerate(sub_meta)
            if m[2] != _SPD_BIT and not (m[2] & prot_m)
            and ((m[2] & _FLAT_MASK) or (full_m and not (m[2] & full_m)))
        ]
        if not cand_idxs:
            res = _empty_mod(rtier, total_gs, ref_es, "副词条已同向协同或均为核心/速度词条，无需使用属性变换石")
            eff_nf = round(sum(m[3] for m in sub_meta if not (m[2] & _FLAT_MASK)), 1)
            res["pre_mod_effective_gs"] = res["post_mod_effective_gs"] = eff_nf
            return res
    else:
        cand_idxs = [mod_idx]

    best_k, best_d, any_res_blk, all_m, n_sub = None, None, False, 0, len(sub_meta)
    for m in sub_meta:
        all_m |= m[2]
    mod_cands, sinfo, mr_def, mr_core = b["mod_cands"], b["stat_info"], b["mr_default"], b["mr_core"]

    for idx in cand_idxs:
        src_st, src_val, src_bit, src_raw_gs = sub_meta[idx]
        src_sub = subs[idx]
        sr = max(1, int(src_sub["rolls"])) if ("rolls" in src_sub and src_sub["rolls"] is not None) else _est_ref_rolls(src_sub)
        cr, occ_m = (1 if sr < 1 else (6 if sr > 6 else sr)), all_m & ~src_bit
        o_nf = occ_m & ~_FLAT_MASK
        ban_fill = _FLAT_MASK | forb_m | mbit | occ_m | (0 if allow_spd else _SPD_BIT)
        if not locked_mod and (full_m & ~ban_fill):
            t_ci, t_m = full_ci, full_m
        else:
            t_ci, t_m = _best_cluster(o_nf, sub_meta, idx, scored, forb_m, mbit, occ_m, allow_spd, prot_m)
        o_match, o_eff = o_nf & t_m, 0.0
        o_cnt = _PC11[o_match]
        for j in range(n_sub):
            if j != idx and (sub_meta[j][2] & o_match):
                o_eff += sub_meta[j][3]
        src_in_c = bool(src_bit and not (src_bit & _FLAT_MASK) and (src_bit & t_m))
        pre_eff = round(o_eff + (src_raw_gs if src_in_c else 0.0), 1)
        if sr == 1:
            ti, r_ok = t1, (enh >= 15 or wip_ok)
            warn = "" if r_ok else f"+{enh} 半成品未达黄/绿线，暂不建议评估变换石"
        elif sr == 2:
            ti, r_ok = t2, (enh >= 15 and (total_gs >= min_gs2 or spd >= min_spd2))
            if enh < 15:
                warn = f"「{STAT_ZH.get(src_st, src_st)}」已跳 2 次（rolls==2 仅限 +15 高分/高速主力装评估）"
            elif r_ok:
                warn = ""
            else:
                warn = f"「{STAT_ZH.get(src_st, src_st)}」已跳 2 次（轻折损），当前分数/速度未达主力门槛，暂不建议洗"
        else:
            ti, r_ok = t3, False
            warn = f"警告：「{STAT_ZH.get(src_st, src_st)}」已跳 {sr} 次（rolls>=3），属性变换折损极大，不建议洗"

        ban_tgt = forb_m | mbit | occ_m | (0 if allow_spd else _SPD_BIT) | (0 if locked_mod else src_bit)
        for tgt, tbit, lo, hi, ev, t_raw_gs, ref_t_gs, t_in_c in mod_cands[(use_ref, cr, t_ci)]:
            if not t_in_c and best_k is not None and best_k[2]:
                break
            locked_skip = locked_mod and (
                (src_bit == _SPD_BIT and tbit != _SPD_BIT)
                or ((src_bit & prot_m) and tbit != src_bit)
                or (tbit == src_bit and ev <= src_val)
            )
            if (tbit & ban_tgt) or locked_skip:
                continue
            if gem_inventory is not None:
                avail = next((int(gem_inventory[k]) for k in ((sn, tgt), f"{sn}:{tgt}", tgt) if k in gem_inventory), 0)
                if isinstance(min_reserve, int):
                    floor = max(0, min_reserve)
                elif isinstance(min_reserve, dict):
                    floor = max(0, int(min_reserve.get(tgt, min_reserve.get("default", mr_def))))
                else:
                    floor = mr_core.get(tgt, mr_def)
                if avail <= floor:
                    any_res_blk = True
                    continue
            post_eff = round(o_eff + (t_raw_gs if t_in_c else 0.0), 1)
            eff_g, net_d = round(post_eff - pre_eff, 1), round(t_raw_gs - src_raw_gs, 1)
            g_ok, rm_r = (eff_g >= min_eg and net_d >= min_nd), ""
            if locked_mod:
                if src_bit == _SPD_BIT and tbit == _SPD_BIT and (ev - src_val) < min_rms:
                    g_ok, rm_r = False, f"速度预期提升仅 +{ev - src_val:.1f} (<{min_rms})，不建议重洗"
                elif net_d < min_rmd:
                    g_ok, rm_r = False, f"已改装槽位重洗总GS净增仅 {net_d:+.1f} (<+{min_rmd:.1f})，不建议重洗"
            rec = bool(r_ok and t_in_c and g_ok)
            hp_pot = bool(
                rec and sr == 1 and o_cnt >= 3
                and ((src_bit & _FLAT_MASK) or not src_in_c)
                and (enh >= 15 or (9 <= enh < 15 and wip_ok))
            )
            rk = (1 if rec else 0, 1 if hp_pot else 0, 1 if t_in_c else 0, -sr, eff_g, net_d, post_eff)
            if best_k is None or rk > best_k:
                best_k = rk
                best_d = (
                    idx, src_st, src_val, sr, cr, src_raw_gs, tgt, lo, hi, ev,
                    t_raw_gs, ref_t_gs, ti, pre_eff, post_eff, eff_g, net_d, rec, hp_pot, warn, rm_r,
                )

    if best_d is not None:
        (
            idx, src_st, src_val, sr, cr, src_raw_gs, tgt, lo, hi, ev,
            t_raw_gs, ref_t_gs, ti, pre_eff, post_eff, eff_g, net_d, rec, hp_pot, warn, rm_r,
        ) = best_d
        if ref_now:
            si = sinfo.get(src_st)
            src_ref_gs = (src_val + (si[3][cr] if si else 0)) * (si[2] if si else 0.0)
            post_ref_es = round(ref_es - src_ref_gs + ref_t_gs, 1)
        else:
            post_ref_es = round(ref_es - src_raw_gs + t_raw_gs, 1)
        sz, tz = STAT_ZH.get(src_st, src_st), STAT_ZH.get(tgt, tgt)
        u = "%" if "Percent" in tgt else ""
        ln = "（已转换槽位锁定，仅可重洗此条）" if locked_mod else ""
        if rec:
            lead = "建议+15后用上级变换石" if enh < 15 else "建议用上级变换石"
            tier_lbl = "Lv90重铸档" if use_ref else "未重铸/Lv88档"
            sug = (
                f"{lead}将「{sz}({sr}跳)」换为「{tz}」（{tier_lbl}上级石 {lo}-{hi}{u}，"
                f"均值{ev}{u}，有效GS {pre_eff}->{post_eff} +{eff_g}，总GS {net_d:+.1f}）{ln}"
            )
        elif warn:
            sug = f"{warn}{ln}"
        elif rm_r:
            sug = f"不建议重洗「{sz}({sr}跳)」：{rm_r}{ln}"
        else:
            sug = f"不建议洗「{sz}({sr}跳)」：换为「{tz}」净收益不足（有效GS {eff_g:+.1f}，总GS {net_d:+.1f}）{ln}"
        return {
            "eligible": True, "recommended": rec, "high_mod_potential": hp_pot,
            "range_tier": rtier, "locked_to_modified_slot": locked_mod, "modified_slot_index": mod_idx,
            "source_index": idx, "source_stat": src_st, "source_stat_zh": sz,
            "source_value": src_val, "source_rolls": sr, "target_stat": tgt, "target_stat_zh": tz,
            "expected_range": [lo, hi], "expected_value": ev,
            "tier": ti["tier"], "tier_label": ti["label"],
            "pre_mod_effective_gs": pre_eff, "post_mod_effective_gs": post_eff,
            "effective_gs_gain": eff_g, "pre_mod_total_gs": total_gs,
            "post_mod_total_gs": round(total_gs + net_d, 1), "net_total_gs_delta": net_d,
            "post_mod_reforged_es": post_ref_es, "warning": warn,
            "suggestion": sug, "fribbels_hint": _FRIBBELS_HINT,
        }

    res = _empty_mod(rtier, total_gs, ref_es)
    if locked_mod and mod_idx is not None:
        st, sv = sub_meta[mod_idx][0], sub_meta[mod_idx][1]
        sr = max(1, int(subs[mod_idx]["rolls"])) if subs[mod_idx].get("rolls") is not None else _est_ref_rolls(subs[mod_idx])
        ti = t1 if sr == 1 else (t2 if sr == 2 else t3)
        res.update({
            "eligible": True, "locked_to_modified_slot": True, "modified_slot_index": mod_idx,
            "source_index": mod_idx, "source_stat": st, "source_stat_zh": STAT_ZH.get(st, st),
            "source_value": sv, "source_rolls": sr, "tier": ti["tier"], "tier_label": ti["label"],
            "suggestion": f"已转换槽位为「{STAT_ZH.get(st, st)}({sr}跳)」，保持现状不建议重洗或改换其他属性（已转换槽位锁定）",
        })
    elif any_res_blk:
        res["reserve_blocked"] = True
        res["suggestion"] = "目标变换石库存已触及预留底线（min_reserve），已自动保护不消耗"
    return res


def recommend_mod_gem(
    it: dict,
    rules: dict[str, Any] | None = None,
    *,
    allow_speed_target: bool | None = None,
    gem_inventory: dict | None = None,
    min_reserve: int | dict[str, int] | None = None,
) -> dict[str, Any]:
    b = _get_rules_bundle(rules)
    lv, enh, sinfo, subs = effective_level(it), int(it.get("enhance", 0)), b["stat_info"], list(it.get("substats", ()))
    sub_meta, mod_idx, raw_gs, spd, nf_all, fcnt = [], None, 0.0, 0.0, 0, 0
    for i, s in enumerate(subs):
        st, v = s["type"], s["value"]
        bit, fw = (info[0], info[2]) if (info := sinfo.get(st)) is not None else (0, 0.0)
        raw_gs += (gsv := v * fw)
        if bit == _SPD_BIT:
            spd += v
        if bit & _FLAT_MASK:
            fcnt += 1
        else:
            nf_all |= bit
        if mod_idx is None and _as_bool(s.get("modified", False)):
            mod_idx = i
        sub_meta.append((st, float(v), bit, gsv))
    gs = round(raw_gs, 1)
    es = round(gs + _main_enhance_bonus(lv, enh, b), 1)
    ref_now = is_reforgeable_now(it, lv, enh)
    _, ref_es, _ = estimate_reforged_lv90(it, rules={"_compiled_bundle": b}) if ref_now else (gs, es, int(round(spd)))
    return _recommend_mod(
        b, lv, it.get("rank", "Epic"), it.get("gear", "Weapon"), it.get("set", ""),
        (it.get("main") or {}).get("type", ""), enh, subs, sub_meta, mod_idx, nf_all, fcnt,
        gs, es, int(round(spd)), ref_es, ref_now,
        allow_speed_target=allow_speed_target, gem_inventory=gem_inventory, min_reserve=min_reserve,
    )


def recommend_mod_candidates(
    items: list[dict],
    rules: dict[str, Any] | None = None,
    min_enhance: int = 15,
    profile: AccountProfile | None = None,
    *,
    gem_inventory: dict | None = None,
    min_reserve: int | dict[str, int] | None = None,
) -> list[tuple[dict, dict[str, Any]]]:
    b = _get_rules_bundle(rules)
    min_gs, min_spd = b["mod_cfg"][10], b["mod_cfg"][11]
    if profile is not None:
        prof = profile
    elif len(items) >= 50:
        prof = AccountProfile.from_items(items, rules={"_compiled_bundle": b})
    else:
        prof = AccountProfile.for_stage("mid_late", rules={"_compiled_bundle": b})
    filt = [
        it for it in items
        if effective_level(it) >= 85 and int(it.get("enhance", 0)) >= min_enhance and it.get("rank") in ("Epic", "Heroic")
    ]
    cands = [
        (it, ev["mod_potential"])
        for it, ev in zip(filt, _eval_batch_core(filt, b, prof, None, None, True))
        if not ev["verdict"].startswith("❌")
        and (min_enhance < 15 or ev["gs"] >= min_gs or ev["spd"] >= min_spd)
        and ev["mod_potential"]["recommended"]
    ]
    cands.sort(
        key=lambda p: (
            1 if p[1]["high_mod_potential"] else 0,
            -p[1]["source_rolls"],
            p[1]["effective_gs_gain"],
            p[1]["net_total_gs_delta"],
            p[1]["post_mod_effective_gs"],
        ),
        reverse=True,
    )
    if gem_inventory is None:
        return cands
    rem, out = dict(gem_inventory), []
    for it, _ in cands:
        mp = recommend_mod_gem(it, rules={"_compiled_bundle": b}, gem_inventory=rem, min_reserve=min_reserve)
        if mp["recommended"]:
            tgt, sn = mp["target_stat"], it.get("set", "")
            for k in ((sn, tgt), f"{sn}:{tgt}", tgt):
                if k in rem:
                    rem[k] = int(rem[k]) - 1
                    break
            out.append((it, mp))
    return out


def validate_enhance_ocr_transition(
    before_subs: list[dict],
    after_subs: list[dict],
    *,
    rank: str = "Epic",
    before_enhance: int = 0,
    after_enhance: int = 3,
) -> tuple[bool, list[str]]:
    """实时强化 OCR 词条守恒与单调不减校验：红装恒 4 条、已有词条不消失且数值单调不减。"""
    errs = []
    if after_enhance < before_enhance:
        errs.append(f"强化等级倒退: +{before_enhance} -> +{after_enhance}")
    if len({s.get("type", "") for s in after_subs}) != len(after_subs):
        errs.append("强化后出现重复副词条类型")
    if rank == "Epic" and (len(before_subs) != 4 or len(after_subs) != 4):
        errs.append(f"红装副词条数量违背守恒: {len(before_subs)} -> {len(after_subs)}")
    elif rank == "Heroic" and ((after_enhance >= 12 and len(after_subs) != 4) or not (len(before_subs) <= len(after_subs) <= 4)):
        errs.append(f"紫装 +{after_enhance} 副词条数量异常: {len(before_subs)} -> {len(after_subs)}")
    amap = {s.get("type", ""): float(s.get("value", 0) or 0) for s in after_subs}
    for s in before_subs:
        st, bv = s.get("type", ""), float(s.get("value", 0) or 0)
        if st not in amap:
            errs.append(f"已有副词条消失: {st}")
        elif amap[st] < bv:
            errs.append(f"副词条数值倒退: {st} ({bv} -> {amap[st]})")
    return not errs, errs


def _eval_batch_core(
    items: list[dict],
    b: dict[str, Any],
    prof: AccountProfile,
    set_counts,
    slot_set_counts,
    include_mod: bool = True,
) -> list[dict[str, Any]]:
    sinfo, es_by_lv, es_90_15 = b["stat_info"], b["es_by_lv"], b["es_90_15"]
    sinfo_get, es_lv_get = sinfo.get, es_by_lv.get
    p0_lut, c3_lut, c4_lut = b["p0_syn_lut"], b["coh3_lut"], b["coh4_lut"]
    set_zh, relaxed_p0, scar_tol = b["set_zh"], b["relaxed_plus0_sets"], b["scarce_yellow_tolerance"]
    pure_off, pure_off_m, tor_m, tb_excl = b["pure_offense_sets"], b["pure_offense_mains"], b["torrent_mains"], b["track_b_exclude_slots"]
    k_flat = b["k_flat"]
    p15_nf_min = min(k_flat[2].get(15, 24.0), k_flat[13][2][0], k_flat[13][2][1], k_flat[13][2][2])
    p15_spd_min = k_flat[13][2][3]
    p0_tb = b["track_b_plus0"]
    tb_min_spd = min(
        int(p0_tb["lv84_or_lower_min_spd"]), int(p0_tb["epic_wh_min_spd"]),
        int(p0_tb["heroic_wh_min_spd"]), int(p0_tb["epic_other_min_spd"]),
        int(p0_tb["heroic_other_min_spd"]), int(p0_tb["epic_other_3spd_high_es"]["min_spd"]),
        int(b["track_b_flat_right"]["plus0_min_spd"]),
    )
    cull_es, d0, p_stage = prof.reforge_cull_es, prof.plus0_strictness_delta, prof.stage
    cull_p5, cull_scar = round(cull_es + 5.0, 1), round(cull_es - scar_tol, 1)
    sf85_cut, sf88_cut = round(b["epic85_p0"]["single_flat"] + d0, 1), round(b["epic88_single_flat_plus0"] + d0, 1)
    slot_prot = {sl: prof.slot_speed_protect(sl) for sl in ALL_SLOTS}
    scar_cache: dict[tuple[str, str], str] = {}
    scar_get = scar_cache.get
    ta_cache: dict[tuple, tuple[float, float, float]] = {}
    ta_get = ta_cache.get
    out: list[dict[str, Any]] = []
    out_append = out.append
    _rslots, _sbit_get, _pc11, _fsubs = _RIGHT_SLOTS, _STAT_BIT.get, _PC11, FLAT_SUBS
    _gav_get, _round, _skip_mod = _GAVELEET_CACHE.get, round, _SKIPPED_MOD

    for it in items:
        lv = it["level"] if ("level" in it and it["level"] is not None) else 85
        if lv == 56:
            lv = effective_level(it)
        rank = it["rank"] if "rank" in it else "Epic"
        enh = int(it["enhance"]) if "enhance" in it else 0
        gear = it["gear"] if "gear" in it else "Weapon"
        sn = it["set"] if "set" in it else ""
        main_d = it["main"] if "main" in it else None
        mt = main_d["type"] if (main_d and "type" in main_d) else ""
        subs = it["substats"] if ("substats" in it and it["substats"]) else ()
        stage = 15 if enh >= 15 else (enh // 3) * 3
        lv_lk = it["locked"] if "locked" in it else False
        l_lk = it["l"] if "l" in it else False
        locked = (lv_lk or l_lk) if (type(lv_lk) is bool and type(l_lk) is bool) else is_locked(it)
        sk = (sn, gear)
        if (scarcity := scar_get(sk)) is None:
            scarcity = scar_cache[sk] = classify_scarcity(sn, gear, set_counts, slot_set_counts, prof, _b=b)

        ref_now = False
        if enh == 15 and lv == 85 and (not ("reforgeable" in it and it["reforgeable"] is False)):
            nm = it["name"] if "name" in it else ""
            if not nm:
                ref_now = True
            else:
                nl = str(nm).strip().lower()
                gv = _gav_get(nl)
                ref_now = (not gv) if gv is not None else (not is_gaveleets(it, 85))

        raw_gs = r_raw_gs = r_spd_f = spd = max_nf = 0.0
        fcnt = nf_mask = 0
        has_r1 = False
        spd_rolls = mod_idx = first_flat = eff_sub = res_sub = None
        need_mod = (enh >= 9 and lv >= 85 and (rank == "Epic" or rank == "Heroic") and bool(subs))

        i = 0
        for s in subs:
            st, val = s["type"], s["value"]
            info = sinfo_get(st)
            if info is not None:
                bit, ix, fw, rarr = info
                raw_gs += val * fw
            else:
                bit, ix, fw, rarr = 0, -1, 0.0, (0,) * 7
            r_raw = s["rolls"] if "rolls" in s else None
            if r_raw == 1 or (r_raw is None and not has_r1):
                has_r1 = True
            if bit & _FLAT_MASK:
                fcnt += 1
                if first_flat is None:
                    first_flat = s
            else:
                nf_mask |= bit
                if val > max_nf:
                    max_nf = val
                if ix == 7:
                    spd += val
                    if r_raw is not None:
                        spd_rolls = int(r_raw)
                elif ix == 5:
                    eff_sub = s
                elif ix == 6:
                    res_sub = s
            if need_mod and mod_idx is None and "modified" in s and s["modified"]:
                if s["modified"] is True or _as_bool(s["modified"]):
                    mod_idx = i
            if ref_now:
                cr = (1 if r_raw < 1 else (6 if r_raw > 6 else r_raw)) if type(r_raw) is int else _est_ref_rolls(s)
                nv = val + rarr[cr]
                r_raw_gs += nv * fw
                if bit == 128:
                    r_spd_f += nv
            i += 1

        gs = _round(raw_gs, 1)
        curve = es_lv_get(lv)
        enh_bonus = curve[15 if enh >= 15 else (0 if enh <= 0 else enh)] if curve is not None else _main_enhance_bonus(lv, enh, b)
        es = _round(gs + enh_bonus, 1)
        spd_i = int(_round(spd))
        if ref_now:
            ref_gs = _round(r_raw_gs, 1)
            ref_es = _round(ref_gs + es_90_15, 1)
            ref_spd = int(_round(r_spd_f))
        else:
            ref_gs, ref_es, ref_spd = gs, es, spd_i

        is_r, mbit = gear in _rslots, _sbit_get(mt, 0)
        lk_key = (is_r, mbit)
        nf8 = nf_mask & 255
        is_coh4 = (mod_idx is None and fcnt == 0 and c4_lut[lk_key][nf8])
        if include_mod:
            if need_mod and not is_coh4:
                sub_meta = [
                    (s["type"], float(s["value"]), inf[0] if (inf := sinfo_get(s["type"])) is not None else 0,
                     s["value"] * (inf[2] if inf is not None else 0.0))
                    for s in subs
                ]
                mod_info = _recommend_mod(
                    b, lv, rank, gear, sn, mt, enh, subs, sub_meta, mod_idx,
                    nf_mask, fcnt, gs, es, spd_i, ref_es, ref_now,
                )
            elif need_mod:
                mod_info = _empty_mod(
                    "reforged" if lv >= 90 else "unreforged",
                    gs, ref_es, "副词条已同向协同或均为核心/速度词条，无需使用属性变换石",
                )
            else:
                mod_info = _empty_mod(
                    "reforged" if lv >= 90 else "unreforged",
                    gs, ref_es, _mod_ineligible_reason(subs, rank, lv, enh),
                )
        else:
            mod_info = _skip_mod

        arch: list[str] = []
        if mod_info["high_mod_potential"]:
            mod_tag = (
                f"｜💎高变换潜能(换「{mod_info['source_stat_zh']}」->「{mod_info['target_stat_zh']}」"
                f"有效GS≈{mod_info['post_mod_effective_gs']})"
            )
        else:
            mod_tag = ""

        if rank not in ("Epic", "Heroic"):
            disp = ("萃取" if lv >= 85 else "出售或萃取") if enh == 0 else "出售换金币+强化粉"
            verdict = f"❌止损(品质为{RANK_ZH.get(rank, rank)}装，直接淘汰，建议{disp})"
        elif enh >= 15 and lv >= 85:
            ef_fork = bool(eff_sub and res_sub and _sub_rolls(eff_sub, lv) >= 2 and _sub_rolls(res_sub, lv) >= 2)
            if max_nf >= p15_nf_min or spd >= p15_spd_min:
                vals = [0.0] * 8
                for s in subs:
                    if (inf := sinfo_get(s["type"])) is not None and inf[1] >= 0:
                        vals[inf[1]] = vals[inf[1]] + s["value"] if inf[1] == 7 else s["value"]
                p15_ycut = cull_scar if scarcity in ("scarce", "unknown") else cull_es
                arch = _detect_cross(vals, stage, gear, sn, mt, ref_es, p15_ycut, ef_fork, b)
            es_lbl = "重铸后ES" if ref_now else "成品ES"
            if spd_i >= 12 or ref_spd >= slot_prot.get(gear, 13):
                verdict = f"🔥+15高速保护(当前{int(spd)}速/重铸后{ref_spd}速，{es_lbl}={ref_es}){mod_tag}"
            elif arch and any("K8" in a for a in arch):
                verdict = f"💎+15单条极值保底({es_lbl}={ref_es}，命中K8极值，建议锁定留作特化散件){mod_tag}"
            elif ref_es >= cull_p5:
                verdict = f"✅+15成品保留({es_lbl}={ref_es} >= {cull_p5}){mod_tag}"
            elif ref_es >= cull_es:
                verdict = f"⚠️+15重铸边缘观察({es_lbl}={ref_es}，处于{cull_es:.1f}-{cull_es + 4.9:.1f}区间，按需保留){mod_tag}"
            elif scarcity in ("unknown", "scarce") or (sn in relaxed_p0 and gear == "Boots" and mt == "Speed"):
                unk_pfx = f"未知新套装:{sn}(请核对版本更新)，" if scarcity == "unknown" else ""
                verdict = f"⚠️+15稀缺套保护({unk_pfx}{es_lbl}={ref_es} < 淘汰线{cull_es:.1f}，稀缺/缺位保底，人工复核){mod_tag}"
            else:
                lazy_mod_ok = (
                    not include_mod and need_mod and not is_coh4 and len(subs) >= 4
                    and fcnt <= 1 and has_r1 and _pc11[nf8] >= 3 and p0_lut[lk_key][nf8]
                )
                if lazy_mod_ok:
                    sub_meta = [
                        (s["type"], float(s["value"]), inf[0] if (inf := sinfo_get(s["type"])) is not None else 0,
                         s["value"] * (inf[2] if inf is not None else 0.0))
                        for s in subs
                    ]
                    mod_info = _recommend_mod(
                        b, lv, rank, gear, sn, mt, enh, subs, sub_meta, mod_idx,
                        nf_mask, fcnt, gs, es, spd_i, ref_es, ref_now,
                    )
                    if mod_info["high_mod_potential"]:
                        mod_tag = (
                            f"｜💎高变换潜能(换「{mod_info['source_stat_zh']}」->「{mod_info['target_stat_zh']}」"
                            f"有效GS≈{mod_info['post_mod_effective_gs']})"
                        )
                if mod_info["high_mod_potential"] and mod_info["post_mod_reforged_es"] >= cull_es:
                    verdict = (
                        f"⚠️+15高变换潜能观察({es_lbl}={ref_es}，"
                        f"打变换石后预计ES={mod_info['post_mod_reforged_es']} >= {cull_es:.1f}){mod_tag}"
                    )
                else:
                    equipped = bool(str(it.get("ingameEquippedId") or "").strip())
                    disp15 = (
                        "已穿戴旧+15零占格，默认原样保留在角色身上不拆卖" if equipped
                        else "无主+15优先梯次下放给PvE/2线/仓管零占格穿戴，实在溢出才可选出售"
                    )
                    verdict = f"❌止损(+15{es_lbl}={ref_es} < 淘汰线{cull_es:.1f}且无高速/K8/稀缺保底；{disp15})"
        else:
            disp = ("萃取" if lv >= 85 else "出售或萃取") if enh == 0 else "出售换金币+强化粉"
            if spd < tb_min_spd or gear in tb_excl:
                spd_v, hard_flat = None, False
            else:
                spd_v, hard_flat = _eval_track_b(rank, gear, sn, mt, lv, stage, spd, spd_rolls, es, fcnt, d0, b)
            if lv <= 84 and 0 <= enh < 15:
                verdict = f"{spd_v}，优先继续强化" if spd_v else f"❌止损(Lv{lv}<=84的+{enh}未满级胚且未达赌速线，建议{disp})"
            elif is_r and mt in _fsubs:
                if spd_v:
                    verdict = f"{spd_v}{'，必须锁定继续强化' if hard_flat else '，优先继续强化'}"
                else:
                    verdict = f"❌止损(右三件固值主属且未达赌速线，建议{disp})"
            elif (sn == "TorrentSet" and mt in tor_m) or (sn in pure_off and mt in pure_off_m):
                if spd_v and (spd >= 4 if stage == 0 else True):
                    verdict = f"{spd_v}，优先继续强化"
                else:
                    set_lbl = set_zh.get(sn, sn) if sn in set_zh else f"未知新套装:{sn}(请核对版本更新)"
                    verdict = f"❌止损(套装与主属强冲突：{set_lbl}配{STAT_ZH.get(mt, mt)}且无4速赌速，建议{disp})"
            else:
                p0_syn = p0_lut[lk_key][nf8] if stage in (0, 3, 6, 9, 12) else False
                tk = (
                    rank, lv >= 88, stage, scarcity,
                    p0_syn if stage == 0 else False, sn in relaxed_p0, gear == "Boots" and mt == "Speed",
                )
                if (cuts := ta_get(tk)) is None:
                    gc, yc = _track_a_cuts(rank, lv, stage, gear, sn, mt, scarcity, d0, p0_syn, b)
                    cuts = ta_cache[tk] = (gc, yc, _round(yc - scar_tol, 1))
                g_cut, y_cut, y_scar = cuts
                k_y_cut = y_scar if scarcity in ("scarce", "unknown") else y_cut
                ef_fork = bool(enh >= 6 and eff_sub and res_sub and _sub_rolls(eff_sub, lv) >= 2 and _sub_rolls(res_sub, lv) >= 2)
                if (stage >= 6 and max_nf >= 12.0) or max_nf >= 16.0:
                    vals = [0.0] * 8
                    for s in subs:
                        if (inf := sinfo_get(s["type"])) is not None and inf[1] >= 0:
                            vals[inf[1]] = vals[inf[1]] + s["value"] if inf[1] == 7 else s["value"]
                    arch = _detect_cross(vals, stage, gear, sn, mt, es, k_y_cut, ef_fork, b)
                has_k8 = bool(arch) and any("K8" in a for a in arch)
                single_flat_fail = (
                    fcnt == 1 and rank == "Epic" and lv >= 85 and not has_k8
                    and (
                        (stage == 0 and (not c3_lut[lk_key][nf8] or es < (sf88_cut if lv >= 88 else sf85_cut)))
                        or (stage in (3, 6, 9, 12) and (_sub_rolls(first_flat, lv) >= 2 or (es < g_cut and not (es >= k_y_cut and arch))))
                    )
                )
                if spd_v:
                    verdict = f"{spd_v}，优先继续强化"
                elif fcnt >= 2:
                    verdict = f"❌止损(双固定值副词条且无赌速，建议{disp})"
                elif ef_fork and not has_k8:
                    verdict = f"❌止损(命中与抗性双向分叉：+{stage}命/抗均有跳点 rolls>=2，建议{disp})"
                elif rank == "Heroic" and stage == 0 and (fcnt >= 1 or not c3_lut[lk_key][nf8]):
                    why = "含固定值副词条" if fcnt >= 1 else "3条副词条未同向协同"
                    verdict = f"❌止损(紫装+0非赌速{why}，建议{disp})"
                elif (
                    rank == "Heroic" and stage in (3, 6, 9)
                    and (fcnt >= 1 or not c3_lut[lk_key][nf8])
                    and not arch and not has_k8
                ):
                    if scarcity == "unknown":
                        verdict = f"⚠️稀缺套观察(未知新套装:{sn}(请核对版本更新)+{stage}紫装词条偏散，人工复核)"
                    elif scarcity == "scarce" and es >= y_scar:
                        verdict = f"⚠️稀缺套观察(紫装+{stage}无赌速且词条偏散，人工复核)"
                    elif stage == 9 and spd >= 10:
                        verdict = f"⚠️黄灯观望(紫装+9高基速{int(spd)}速，词条偏散，人工复核)"
                    else:
                        why = "含固定值副词条" if fcnt >= 1 else "3条副词条未同向协同"
                        verdict = f"❌止损(紫装+{stage}未达赌速线且{why}，建议{disp})"
                elif single_flat_fail:
                    lvt = "85" if lv == 85 else f"Lv{lv}"
                    if stage == 0:
                        sf_cut = sf88_cut if lv >= 88 else sf85_cut
                        if not c3_lut[lk_key][nf8]:
                            verdict = f"❌止损(单固定值{lvt}红其余3条未同向协同，建议{disp})"
                        else:
                            verdict = f"❌止损(单固定值{lvt}红+0估ES={es} < 单固门槛{sf_cut}，建议{disp})"
                    elif (fr := _sub_rolls(first_flat, lv)) >= 2:
                        verdict = f"❌止损(单固定值{lvt}红+{stage}固定值已吸收跳数 rolls={fr}>=2，建议{disp})"
                    elif scarcity in ("scarce", "unknown") and es >= y_scar:
                        s_lbl = f"未知新套装:{sn}(请核对版本更新)" if scarcity == "unknown" else "稀缺套"
                        verdict = f"⚠️稀缺套人工确认({s_lbl}单固定值0跳+{stage}估ES={es}，接近绿/黄线，人工复核)"
                    else:
                        verdict = f"❌止损(单固定值{lvt}红+{stage}估ES={es}未达绿线{g_cut}且无跨界保底，建议{disp})"
                elif rank == "Epic" and stage == 0 and fcnt == 0 and not p0_syn:
                    if scarcity == "unknown":
                        verdict = f"⚠️稀缺套观察(未知新套装:{sn}(请核对版本更新)词条偏散，人工复核)"
                    elif scarcity == "scarce" and es >= y_scar:
                        verdict = "⚠️稀缺套观察(词条偏散，人工复核)"
                    else:
                        verdict = f"❌止损(无固值词条分裂四不像，建议{disp})"
                elif rank == "Epic" and stage in (3, 6, 9, 12) and fcnt == 0 and not p0_syn and not arch and not has_k8:
                    if scarcity == "unknown":
                        verdict = f"⚠️稀缺套观察(未知新套装:{sn}(请核对版本更新)+{stage}词条偏散，人工复核)"
                    elif scarcity == "scarce" and es >= y_scar:
                        verdict = f"⚠️稀缺套观察(+{stage}无赌速且词条分裂，人工复核)"
                    else:
                        verdict = f"❌止损(+{stage}无赌速且无固值词条分裂四不像，建议{disp})"
                elif es >= g_cut:
                    verdict = f"✅绿灯继续强(估ES={es} >= +{stage}绿线{g_cut}){mod_tag}"
                elif es >= y_cut:
                    if arch:
                        verdict = f"💎黄灯+跨界保留(估ES={es}，可留给跨界/后续角色){mod_tag}"
                    else:
                        verdict = f"⚠️黄灯观望(估ES={es}，仅当词条高度协同或稀缺套才继续){mod_tag}"
                elif has_k8:
                    verdict = f"💎单条极值保底(估ES={es}，命中K8极值，建议锁定留作特化散件)"
                elif scarcity in ("scarce", "unknown") and es >= y_scar:
                    tg = f"未知新套装:{sn}(请核对版本更新)，" if scarcity == "unknown" else ""
                    if arch:
                        verdict = f"💎稀缺套+跨界保留({tg}估ES={es}，距+{stage}黄线{y_cut}差<={scar_tol}分，稀缺宽容命中跨界保底){mod_tag}"
                    else:
                        verdict = f"⚠️稀缺套人工确认({tg}估ES={es}，距+{stage}黄线{y_cut}差<={scar_tol}分，稀缺保护){mod_tag}"
                else:
                    verdict = f"❌红灯止损(估ES={es} < +{stage}黄线{y_cut}，建议{disp})"

        if scarcity == "unknown" and rank in ("Epic", "Heroic") and verdict.startswith("❌"):
            verdict = f"⚠️未知新套装保护(未知新套装:{sn}(请核对版本更新)，绝不误杀，请人工复核；原判:{verdict})"
        if verdict.startswith("❌") and mod_info is not _skip_mod:
            if mod_info.get("recommended") or mod_info.get("high_mod_potential"):
                mod_info["suggestion"] = "装备已判止损，不建议使用属性变换石"
            mod_info["recommended"] = mod_info["high_mod_potential"] = False
        out_append({
            "verdict": verdict, "es": es, "gs": gs, "spd": int(spd),
            "effective_level": lv, "archetypes": arch, "locked": locked,
            "scarcity": scarcity, "account_stage": p_stage,
            "reforged_gs": ref_gs, "reforged_es": ref_es, "reforged_spd": ref_spd,
            "mod_potential": mod_info,
        })
    return out


def evaluate_piece(
    it: dict,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    b = _get_rules_bundle(rules)
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late", rules={"_compiled_bundle": b})
    return _eval_batch_core([it], b, prof, set_counts, slot_set_counts, True)[0]


def evaluate_batch(
    items: list[dict],
    *,
    set_counts: dict | None = None,
    slot_set_counts: dict[tuple[str, str], int] | None = None,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
    include_mod_potential: bool = True,
) -> list[dict[str, Any]]:
    """高速批量评估：复用同一规则束与 AccountProfile；include_mod_potential=False 时仅在可能触发高变换潜能时计算变换石，判定 0 偏差。"""
    b = _get_rules_bundle(rules)
    if profile is not None:
        prof = profile
    elif items:
        prof = AccountProfile.from_items(items, rules={"_compiled_bundle": b})
    else:
        prof = AccountProfile.for_stage("mid_late", rules={"_compiled_bundle": b})
    return _eval_batch_core(items, b, prof, set_counts, slot_set_counts, include_mod_potential)


def is_p15_high_speed_protected(
    it: dict,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> bool:
    b = _get_rules_bundle(rules)
    prof = profile if profile is not None else AccountProfile.for_stage("mid_late", rules={"_compiled_bundle": b})
    ref_spd = estimate_reforged_lv90(it, rules={"_compiled_bundle": b})[2]
    return int(round(spd_sub(it))) >= 12 or ref_spd >= prof.slot_speed_protect(it.get("gear", "Weapon"))


def is_p15_scarce_slot_protected(
    it: dict,
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> bool:
    b = _get_rules_bundle(rules)
    sn, gr, mt = it.get("set", ""), it.get("gear", "Weapon"), (it.get("main") or {}).get("type", "")
    is_scarce = classify_scarcity(sn, gr, profile=profile, _b=b) in ("unknown", "scarce")
    return is_scarce or (sn in b["relaxed_plus0_sets"] and gr == "Boots" and mt == "Speed")


def recommend_reforge(
    items: list[dict],
    profile: AccountProfile | None = None,
    rules: dict[str, Any] | None = None,
) -> list[dict]:
    b = _get_rules_bundle(rules)
    rw = {"_compiled_bundle": b}
    if profile is not None:
        prof = profile
    elif len(items) >= 50:
        prof = AccountProfile.from_items(items, rules=rw)
    else:
        prof = AccountProfile.for_stage("mid_late", rules=rw)
    cands = []
    for it in items:
        if is_reforgeable_now(it) and it.get("rank") in ("Epic", "Heroic"):
            rgs, res, rspd = estimate_reforged_lv90(it, rules=rw)
            sn = it.get("set", "")
            keep = (
                res >= prof.reforge_cull_es
                or is_p15_high_speed_protected(it, prof, rules=rw)
                or (bool(sn) and sn not in b["set_zh"])
            )
            if keep:
                cands.append((rspd * 2.5 + rgs, it))
    return [it for _, it in sorted(cands, key=lambda p: -p[0])]


def find_ui_collisions(candidates: list[dict], pool: list[dict]) -> list[tuple[tuple[str, str, str, int, str], int, int]]:
    def sig(i: dict) -> tuple[str, str, str, int, str]:
        return (
            i.get("set", ""), i.get("gear", ""), i.get("rank", ""),
            int(i.get("enhance", 0)), (i.get("main") or {}).get("type", ""),
        )

    pc, cc = Counter(sig(i) for i in pool), Counter(sig(i) for i in candidates)
    return sorted(((s, c, pc[s]) for s, c in cc.items() if pc[s] >= 2), key=lambda x: (-x[1], -x[2], x[0]))


def audit_inventory(items: list[dict], heroes: list[dict] | None = None) -> dict[str, Any]:
    b = _get_rules_bundle()
    rw = {"_compiled_bundle": b}
    prof = AccountProfile.from_items(items, rules=rw)
    hids = {str(h.get("id", "")) for h in (heroes or ())}
    free = [i for i in items if str(i.get("ingameEquippedId", "")) not in hids]
    equipped_p15 = [i for i in items if str(i.get("ingameEquippedId", "")) in hids and int(i.get("enhance", 0)) == 15]
    f15 = [i for i in free if int(i.get("enhance", 0)) == 15]
    locked_free = [i for i in free if is_locked(i)]
    unknown_sets = sorted({i.get("set", "") for i in items if i.get("set", "") and i.get("set", "") not in b["set_zh"]})
    old_t, old_k, old_l, low_c, mid_w, spd_p, k8_p, sc_p, l85_l, mid_l = ([] for _ in range(10))
    cull_es = prof.reforge_cull_es
    for it, ev in zip(f15, _eval_batch_core(f15, b, prof, None, None, False)):
        hi_spd = ev["spd"] >= 12 or ev["reforged_spd"] >= prof.slot_speed_protect(it.get("gear", "Weapon"))
        k8_hit = any("K8" in a for a in ev["archetypes"])
        if ev["effective_level"] <= 84:
            if not hi_spd and not k8_hit and ev["gs"] < 60.0:
                bucket = old_l if ev["locked"] else (old_k if ev["scarcity"] == "unknown" else old_t)
            else:
                bucket = old_k
            bucket.append(it)
        elif hi_spd:
            spd_p.append(it)
        elif k8_hit:
            k8_p.append(it)
        elif ev["reforged_es"] < cull_es:
            if ev["locked"]:
                l85_l.append(it)
            elif is_p15_scarce_slot_protected(it, prof, rules=rw):
                sc_p.append(it)
            elif ev["mod_potential"]["high_mod_potential"] and ev["mod_potential"]["post_mod_reforged_es"] >= cull_es:
                mid_w.append(it)
            else:
                low_c.append(it)
        elif ev["reforged_es"] < (cull_es + 5.0):
            (mid_l if ev["locked"] else mid_w).append(it)
    f0 = [i for i in free if int(i.get("enhance", 0)) == 0]
    f0_spd, f0_hi = [], []
    for it, r in zip(f0, _eval_batch_core(f0, b, prof, None, None, False)):
        if r["verdict"].startswith("🔥"):
            f0_spd.append(it)
        elif r["verdict"].startswith("✅") and it.get("rank") == "Epic":
            f0_hi.append(it)
    return {
        "profile": prof, "free": free, "equipped_p15": equipped_p15, "f15": f15,
        "locked_free": locked_free, "old_trash": old_t, "old_keep": old_k,
        "old_locked_skipped": old_l, "lv85_low_cull": low_c, "lv85_mid_watch": mid_w,
        "lv85_spd_protected": spd_p, "lv85_k8_protected": k8_p, "lv85_scarce_protected": sc_p,
        "lv85_locked_skipped": l85_l, "lv85_mid_locked_skipped": mid_l,
        "f0_spd": f0_spd, "f0_hi": f0_hi,
        "collisions": find_ui_collisions(old_t + low_c, free), "unknown_sets": unknown_sets,
    }


def parse_single_spec(spec: str) -> dict[str, Any]:
    r_al = {
        "红": "Epic", "传说": "Epic", "epic": "Epic",
        "紫": "Heroic", "英雄": "Heroic", "heroic": "Heroic",
        "蓝": "Rare", "稀有": "Rare", "rare": "Rare",
        "绿": "Good", "优秀": "Good", "good": "Good",
        "白": "Normal", "普通": "Normal", "normal": "Normal",
    }
    s_al = {
        **{v: k for k, v in SET_ZH.items()},
        "破灭套": "DestructionSet", "贯通套": "PenetrationSet", "保护套": "ProtectionSet",
        "逆袭套": "ReversalSet", "回击套": "RiposteSet",
    }
    g_al = {**{v: k for k, v in GEAR_ZH.items()}, "铠甲": "Armor"}
    st_al = {
        "攻击%": "AttackPercent", "攻%": "AttackPercent", "生命%": "HealthPercent", "血%": "HealthPercent",
        "防御%": "DefensePercent", "防%": "DefensePercent", "固定攻": "Attack", "固攻": "Attack",
        "固定血": "Health", "固血": "Health", "固定防": "Defense", "固防": "Defense",
        "速度": "Speed", "速": "Speed", "暴击率%": "CriticalHitChancePercent",
        "暴击%": "CriticalHitChancePercent", "暴%": "CriticalHitChancePercent",
        "暴击伤害%": "CriticalHitDamagePercent", "爆伤%": "CriticalHitDamagePercent",
        "效果命中%": "EffectivenessPercent", "命中%": "EffectivenessPercent", "命%": "EffectivenessPercent",
        "效果抗性%": "EffectResistancePercent", "抗性%": "EffectResistancePercent", "抗%": "EffectResistancePercent",
    }
    kv = {k.strip().lower(): v.strip() for tok in spec.split() if "=" in tok for k, v in (tok.split("=", 1),)}
    subs = []
    for pair in kv.get("subs", "").split(","):
        if ":" in pair:
            p = pair.split(":")
            e: dict[str, Any] = {"type": st_al.get(p[0].strip(), p[0].strip()), "value": float(p[1].strip().rstrip("%"))}
            for ex in p[2:]:
                if (t := ex.strip().lower()).isdigit():
                    e["rolls"] = int(t)
                elif t in ("mod", "modified", "m"):
                    e["modified"] = True
            subs.append(e)
    rm = kv.get("main", "固定攻")
    if ":" in rm:
        raw_mt, raw_mv = rm.split(":", 1)
        mt, mv = st_al.get(raw_mt.strip(), raw_mt.strip()), float(raw_mv.strip().rstrip("%"))
    else:
        mt, mv = st_al.get(rm, rm), float(kv.get("main_val", 0) or 0)
    it: dict[str, Any] = {
        "level": int(kv.get("lv", 85)),
        "rank": r_al.get(kv.get("rank", "红").lower(), kv.get("rank", "Epic")),
        "enhance": int(kv.get("enh", 0)),
        "set": s_al.get(kv.get("set", "速度套"), kv.get("set", "SpeedSet")),
        "gear": g_al.get(kv.get("gear", "武器"), kv.get("gear", "Weapon")),
        "main": {"type": mt, "value": mv},
        "substats": subs,
    }
    if "code" in kv:
        it["code"] = kv["code"]
    if "locked" in kv or "l" in kv:
        it["locked"] = _as_bool(kv.get("locked", kv.get("l", False)))
    if "equipped" in kv and _as_bool(kv["equipped"]):
        it["ingameEquippedId"] = "equipped"
    return it


def _load_export(path: str | None) -> tuple[str, dict]:
    target = (path or os.environ.get("E7_EXPORT_JSON", "")).strip()
    if not target or not os.path.isfile(target):
        print("错误：未找到配装导出 JSON 文件（传 --json <路径> 或设 E7_EXPORT_JSON）。")
        raise SystemExit(2)
    with open(target, encoding="utf-8") as f:
        return target, json.load(f)


def _ensure_utf8_stdout() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _print_profile_header(prof: AccountProfile, fribbels_dir: str | None = None) -> None:
    b = _get_rules_bundle()
    stage_zh = b["stage_zh"].get(prof.stage, prof.stage)
    print(
        f"规则基线: v{b['rule_version']} ({b['game_baseline']}) | "
        f"账号练度: {stage_zh}({prof.stage}) | "
        f"Lv85+15中位GS={prof.median_gs_85plus_p15} | Lv90={prof.lv90_count}件"
    )
    print(
        f"动态阈值: +15重铸淘汰ES<{prof.reforge_cull_es} | +0严格度={prof.plus0_strictness_delta:+.1f} | "
        f"部位保护速线: 武{prof.slot_speed_protect('Weapon')}/头{prof.slot_speed_protect('Helmet')}/"
        f"衣{prof.slot_speed_protect('Armor')}/链{prof.slot_speed_protect('Necklace')}/戒{prof.slot_speed_protect('Ring')}"
    )
    if (hd := check_herodata_freshness(fribbels_dir, stale_days=b["herodata_stale_days"]))["found"] or hd["is_stale"]:
        print(f"元数据核验: {hd['message']}")


def _owner_label(it: dict, h_by_id: dict, cn) -> str:
    if (ow := h_by_id.get(str(it.get("ingameEquippedId", "")))):
        return cn(ow["name"])
    return "装备保管箱" if is_in_storage(it) else "背包闲置"


def run_eval(json_path: str | None, single: str = "", stage: str = "mid_late") -> int:
    _ensure_utf8_stdout()
    b = _get_rules_bundle()
    if single:
        prof, it = AccountProfile.for_stage(stage), parse_single_spec(single)
        res = evaluate_piece(it, profile=prof)
        lv_l = f"Lv{res['effective_level']}(原Lv{it['level']})" if res["effective_level"] != it["level"] else f"Lv{it['level']}"
        lk_tag = " [🔒已锁]" if res["locked"] else ""
        dec = (
            f"🔒已锁定保护（严禁淘汰；原评估: {res['verdict']}）"
            if (res["locked"] and res["verdict"].startswith("❌")) else res["verdict"]
        )
        print(
            f"单件评估 [v{b['rule_version']}/{b['game_baseline']}/{b['stage_zh'].get(prof.stage, prof.stage)}] | "
            f"{lv_l}+{it['enhance']} {RANK_ZH.get(it['rank'], it['rank'])} "
            f"{set_display_name(it['set'])}{GEAR_ZH.get(it['gear'], it['gear'])}{lk_tag}"
        )
        print(f"  估算游戏ES={res['es']} | 副词条GS={res['gs']} | 副速={res['spd']} | 稀缺度={res['scarcity']}")
        print(f"  决策: {dec}")
        if res["archetypes"]:
            print(f"  跨界保底命中: {'；'.join(res['archetypes'])}")
        if (mp := res.get("mod_potential") or {}).get("suggestion"):
            print(f"  变换石分析: {mp['suggestion']}")
            if mp.get("recommended"):
                print(f"  联动建议: {mp['fribbels_hint']}")
        return 0
    _, d = _load_export(json_path)
    items, hids = d.get("items", []), {str(h["id"]) for h in d.get("heroes", [])}
    prof = AccountProfile.from_items(items)
    wip = [i for i in items if 0 < int(i.get("enhance", 0)) < 15]
    f0 = [i for i in items if int(i.get("enhance", 0)) == 0 and str(i.get("ingameEquippedId", "")) not in hids]
    _print_profile_header(prof)
    print(f"=== 1. 强化半成品（+1 ~ +12）逐件止损评估：共 {len(wip)} 件 ===")
    wip_pairs = sorted(
        zip(wip, evaluate_batch(wip, profile=prof, include_mod_potential=False)),
        key=lambda p: (-int(p[0].get("enhance", 0)), -p[1]["es"]),
    )
    for it, r in wip_pairs:
        vs = f"🔒已锁定保护(跳过淘汰; 原判:{r['verdict']})" if (r["locked"] and r["verdict"].startswith("❌")) else r["verdict"]
        arch_s = f" | 跨界:{'/'.join(r['archetypes'])}" if r["archetypes"] else ""
        print(
            f"  +{it['enhance']:2d} Lv{r['effective_level']} {RANK_ZH.get(it.get('rank', ''), '')} "
            f"{set_display_name(it.get('set', ''))}{GEAR_ZH.get(it.get('gear', ''), ''):4s} "
            f"ES≈{r['es']:4.1f} 速={r['spd']:2d} -> {vs}{arch_s}"
        )
    cnt, lskip = Counter(), 0
    for r in evaluate_batch(f0, profile=prof, include_mod_potential=False):
        if r["locked"] and r["verdict"].startswith("❌"):
            lskip += 1
            cnt["🔒已锁定跳过淘汰"] += 1
        else:
            cnt[r["verdict"].split("(")[0]] += 1
    print(f"\n=== 2. 导出背包 +0 胚子分类统计：共 {len(f0)} 件（已锁保护跳过淘汰 {lskip} 件） ===")
    for k, v in cnt.most_common():
        print(f"  {k}: {v} 件")
    return 0


def run_audit(json_path: str | None, fribbels_dir: str | None = None) -> int:
    _ensure_utf8_stdout()
    src, d = _load_export(json_path)
    rep = audit_inventory(d.get("items", []), d.get("heroes", []))
    prof, cull_es = rep["profile"], rep["profile"].reforge_cull_es
    print(f"=== 背包科学审计报告 ({os.path.basename(src)}) ===")
    _print_profile_header(prof, fribbels_dir=fribbels_dir)
    if rep["unknown_sets"]:
        print(f"⚠️ 发现未知新套装 ID（已自动归入稀缺保护）: {', '.join(rep['unknown_sets'])}")
    print(f"已穿戴 +15 成品: {len(rep['equipped_p15'])} 件（零占格衣架，默认原样保留在角色身上不拆卖，贡献世界首领/活动战力）")
    print(f"导出未穿戴总数: {len(rep['free'])} (+15: {len(rep['f15'])}，已锁: {len(rep['locked_free'])})")
    print(
        f"1. 背包无主旧等级(<=84级)未锁低分无高速 +15: {len(rep['old_trash'])} 件"
        f"（优先梯次下放给PvE/2线/仓管零占格穿戴，实在溢出才可选出售；"
        f"保留 {len(rep['old_keep'])}；已锁跳过 {len(rep['old_locked_skipped'])}）"
    )
    print(
        f"2. 背包无主85+级未锁终生低分 +15 (重铸后ES<{cull_es}): {len(rep['lv85_low_cull'])} 件"
        f"（优先下放零占格衣架，实在溢出才可选出售；高速 {len(rep['lv85_spd_protected'])} / "
        f"K8 {len(rep['lv85_k8_protected'])} / 稀缺 {len(rep['lv85_scarce_protected'])} / "
        f"已锁跳过 {len(rep['lv85_locked_skipped'])}）"
    )
    print(
        f"3. 背包无主85+级未锁重铸边缘 +15 (重铸后ES {cull_es}-{cull_es + 4.9:.1f}): "
        f"{len(rep['lv85_mid_watch'])} 件（二档梯次下放主力池，不建议出售）"
    )
    print(f"4. 必留 +0 赌速金矿 : {len(rep['f0_spd'])} 件 | 5. 必留 +0 高分红胚 : {len(rep['f0_hi'])} 件")
    locked_p15_skip = len(rep["old_locked_skipped"]) + len(rep["lv85_locked_skipped"])
    print(f"6. 已锁定跳过件数汇总: 未穿戴已锁 {len(rep['locked_free'])} 件（免淘汰 +15 共 {locked_p15_skip} 件）")
    cols = rep["collisions"]
    if cols:
        print(f"7. UI 碰撞风险提醒: 共 {len(cols)} 组（涉及 {sum(c for _, c, _ in cols)} 件淘汰候选）")
    else:
        print("7. UI 碰撞风险提醒: 无碰撞风险")
    for (sn, gr, rk, eh, mt), c, p in cols[:10]:
        print(
            f"   - {set_display_name(sn)}{GEAR_ZH.get(gr, gr)}"
            f"({RANK_ZH.get(rk, rk)}+{eh}/{STAT_ZH.get(mt, mt)}): 淘汰 {c} / 同类 {p}"
        )
    return 0


def run_analyze(json_path: str | None, fribbels_dir: str | None = None, top_n: int = 15) -> int:
    _ensure_utf8_stdout()
    src, d = _load_export(json_path)
    hd, zh_map = load_fribbels_meta(fribbels_dir)
    cn, heroes, items = (lambda n: zh_map.get(n, n)), d.get("heroes", []), d.get("items", [])
    prof = AccountProfile.from_items(items)
    h_by_id, h_items = {str(h.get("id")): h for h in heroes}, defaultdict(list)
    for it in items:
        it["_gs"], it["_spd"], it["_eff_lv"] = calc_gs(it), spd_sub(it), effective_level(it)
        if (eid := str(it.get("ingameEquippedId", ""))) in h_by_id:
            h_items[eid].append(it)
    p15 = [i for i in items if int(i.get("enhance", 0)) == 15]
    print(f"=== 《第七史诗》全中文账号体检 ({os.path.basename(src)}) ===")
    _print_profile_header(prof, fribbels_dir=fribbels_dir)
    full6 = sum(1 for h in heroes if len(h_items[str(h.get("id"))]) == 6)
    print(f"英雄总数: {len(heroes)} | 满6件穿戴: {full6} | 装备总数: {len(items)} (+15: {len(p15)})")
    b75 = sum(1 for i in p15 if i["_gs"] >= 75)
    b70 = sum(1 for i in p15 if 70 <= i["_gs"] < 75)
    b65 = sum(1 for i in p15 if 65 <= i["_gs"] < 70)
    b60 = sum(1 for i in p15 if 60 <= i["_gs"] < 65)
    print(f"+15 装分分布: GS>=75({b75}) / 70-74.9({b70}) / 65-69.9({b65}) / 60-64.9({b60})")
    print("\n--- 套装分布 Top12 (总 / +15) ---")
    sc, sc15 = Counter(i.get("set", "Unknown") for i in items), Counter(i.get("set", "Unknown") for i in p15)
    for k, v in sc.most_common(12):
        print(f"  {set_display_name(k):8s}: {v:4d} (+15: {sc15[k]:4d})")
    print("\n--- 理论最高一速潜力（各非鞋部位 Top1 速度件） ---")
    best_all, best_sp = {}, {}
    for sl in NON_BOOTS_SLOTS:
        cands = sorted((i for i in items if i.get("gear") == sl), key=lambda x: -x["_spd"])
        c_sp = [i for i in cands if i.get("set") == "SpeedSet"]
        best_all[sl], best_sp[sl] = (cands[0]["_spd"] if cands else 0), (c_sp[0]["_spd"] if c_sp else 0)
        if cands:
            top, ow = cands[0], h_by_id.get(str(cands[0].get("ingameEquippedId", "")))
            pve_tag = " [🔒PvE保护]" if ow and ow.get("name") in DEFAULT_PVE_PROTECTED else ""
            print(
                f"  {GEAR_ZH[sl]}: {int(top['_spd'])}速 Lv{top['_eff_lv']} "
                f"{set_display_name(top['set'])} <- {_owner_label(top, h_by_id, cn)}{pve_tag}"
            )
    max_g = max(45 + sum(best_all[sl] if sl == off else best_sp[sl] for sl in NON_BOOTS_SLOTS) for off in ALL_SLOTS)
    print(
        f"  -> 速度套+45速鞋理论上限: 岚(129基)={int(129 * 1.25 + max_g)} | "
        f"新月露娜(124基)={int(124 * 1.25 + max_g)} | 支配者莉莉亚斯(121基)={int(121 * 1.25 + max_g)}"
    )
    fg = sorted(
        (i for i in items if str(i.get("ingameEquippedId", "")) not in h_by_id and (i["_gs"] >= 65 or i["_spd"] >= 15)),
        key=lambda x: (-x["_spd"], -x["_gs"]),
    )
    print(f"\n--- 背包闲置极品 (GS>=65 或 速>=15): 共 {len(fg)} 件，展示前 {min(top_n, len(fg))} 件 ---")
    for i in fg[:top_n]:
        loc = "保管箱" if is_in_storage(i) else "背包"
        print(
            f"  [{loc}] Lv{i['_eff_lv']}+{i['enhance']:2d} {set_display_name(i['set'])}"
            f"{GEAR_ZH.get(i['gear'], i['gear'])}({STAT_ZH.get(i['main']['type'], i['main']['type'])}) "
            f"GS={i['_gs']:4.1f} 速={int(i['_spd']):2d}"
        )
    unref = recommend_reforge(items, profile=prof)
    print(f"\n--- 优先重铸 Lv85 +15 优质胚: 共 {len(unref)} 件，展示前 {min(10, len(unref))} 件 ---")
    for i in unref[:10]:
        _, r_es, r_spd = estimate_reforged_lv90(i)
        print(
            f"  {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} "
            f"GS={i['_gs']:4.1f} 重铸ES={r_es:4.1f} 速={int(i['_spd']):2d}->{r_spd:2d} "
            f"<- {_owner_label(i, h_by_id, cn)}"
        )
    mc = recommend_mod_candidates(items, min_enhance=15, profile=prof)
    print(
        f"\n--- Top 待转换 +15 极品清单（上级变换石；建议联动 fribbels_optimize(use_substat_mods=True)）: "
        f"共 {len(mc)} 件，展示前 {min(10, len(mc))} 件 ---"
    )
    for i, mp in mc[:10]:
        print(
            f"  Lv{i['_eff_lv']}+15 {set_display_name(i['set'])}{GEAR_ZH.get(i['gear'], i['gear'])} "
            f"有效GS {mp['pre_mod_effective_gs']}->{mp['post_mod_effective_gs']}(+{mp['effective_gs_gain']}) "
            f"[{mp['source_stat_zh']}({mp['source_rolls']}跳)->{mp['target_stat_zh']}] "
            f"<- {_owner_label(i, h_by_id, cn)}"
        )
    unbuilt = sorted({
        cn(h["name"]) for h in heroes
        if (m := hd.get(h.get("name", "")))
        and m.get("rarity") == 5
        and m.get("attribute") in ("light", "dark")
        and not h_items[str(h.get("id"))]
    }) if hd else []
    if unbuilt:
        print(f"\n--- 未穿装光暗 5★ ({len(unbuilt)}): {'、'.join(unbuilt)} ---")
    return 0


def run_mod(
    json_path: str | None,
    single: str = "",
    fribbels_dir: str | None = None,
    top_n: int = 15,
    min_enhance: int = 15,
) -> int:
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
    src, d = _load_export(json_path)
    _, zh_map = load_fribbels_meta(fribbels_dir)
    cn, h_by_id = (lambda n: zh_map.get(n, n)), {str(h.get("id")): h for h in d.get("heroes", [])}
    cands = recommend_mod_candidates(d.get("items", []), min_enhance=min_enhance)
    print(f"=== 属性变换石 Top 待转换装备清单 ({os.path.basename(src)}, +{min_enhance} 及以上) ===")
    print(
        f"规则基线: v{b['rule_version']} ({b['game_baseline']}) | "
        f"符合推荐条件: {len(cands)} 件，展示前 {min(top_n, len(cands))} 件"
    )
    for it, mp in cands[:top_n]:
        pot_tag = " [💎高潜能]" if mp["high_mod_potential"] else ""
        print(
            f"  Lv{effective_level(it)}+{it['enhance']:2d} {set_display_name(it['set'])}"
            f"{GEAR_ZH.get(it['gear'], it['gear'])}{pot_tag} "
            f"有效GS {mp['pre_mod_effective_gs']}->{mp['post_mod_effective_gs']}(+{mp['effective_gs_gain']}) | "
            f"{mp['suggestion']} <- {_owner_label(it, h_by_id, cn)}"
        )
    print("提示: 实际换装优化时，请联动调用 fribbels_optimize(use_substat_mods=True) 自动搜索最优变换石组合。")
    return 0
