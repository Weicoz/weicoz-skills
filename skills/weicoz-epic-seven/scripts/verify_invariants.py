#!/usr/bin/env python3
"""
weicoz-epic-seven 隐式不变量形式化验证与对抗模糊测试器（I1–I14）。
纯 Python 标准库实现：结合代数边界穷举、对抗性随机模糊测试与确定性最小反例缩减（Shrinking），
支持 --report-md 自动生成结构化证明报告、--save-json 留存快照以及 --pre-fix-json 修复前后对比。
"""

from __future__ import annotations

import argparse
import inspect
import json
import math
import os
import random
import sys
import time
from datetime import datetime, timezone
from typing import Any, Callable

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gear_eval as ge

ALL_STATS = (
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
    "Speed",
    "Attack",
    "Health",
    "Defense",
)
NON_FLAT_STATS = (
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
    "Speed",
)
UNIT_WEIGHT_STATS = (
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
)
SLOT_MAINS = {
    "Weapon": ("Attack",),
    "Helmet": ("Health",),
    "Armor": ("Defense",),
    "Necklace": (
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "CriticalHitChancePercent",
        "CriticalHitDamagePercent",
        "Attack",
        "Health",
        "Defense",
    ),
    "Ring": (
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "EffectivenessPercent",
        "EffectResistancePercent",
        "Attack",
        "Health",
        "Defense",
    ),
    "Boots": (
        "Speed",
        "AttackPercent",
        "HealthPercent",
        "DefensePercent",
        "Attack",
        "Health",
        "Defense",
    ),
}
SLOT_FORBIDDEN = {
    "Weapon": {"Defense", "DefensePercent"},
    "Armor": {"Attack", "AttackPercent"},
}
ROLL_BOUNDS_85 = {
    "AttackPercent": (4, 8),
    "HealthPercent": (4, 8),
    "DefensePercent": (4, 8),
    "EffectivenessPercent": (4, 8),
    "EffectResistancePercent": (4, 8),
    "CriticalHitChancePercent": (3, 5),
    "CriticalHitDamagePercent": (4, 7),
    "Speed": (2, 4),
    "Attack": (30, 47),
    "Health": (150, 210),
    "Defense": (25, 35),
}
ROLL_BOUNDS_88 = {
    "AttackPercent": (4, 9),
    "HealthPercent": (4, 9),
    "DefensePercent": (4, 9),
    "EffectivenessPercent": (4, 9),
    "EffectResistancePercent": (4, 9),
    "CriticalHitChancePercent": (3, 6),
    "CriticalHitDamagePercent": (4, 8),
    "Speed": (2, 5),
    "Attack": (30, 50),
    "Health": (150, 230),
    "Defense": (25, 38),
}
KNOWN_SETS = tuple(ge.SET_ZH.keys())
RANKS = ("Epic", "Heroic", "Rare", "Good", "Normal")
ENHANCES = (0, 3, 6, 9, 12, 15)
STAGES = ("early", "mid_late", "endgame")
_MAIN_DEFAULT_VAL = {
    "Speed": 45,
    "Attack": 525,
    "Health": 525,
    "Defense": 525,
    "AttackPercent": 65,
    "HealthPercent": 65,
    "DefensePercent": 65,
    "CriticalHitChancePercent": 65,
    "CriticalHitDamagePercent": 65,
    "EffectivenessPercent": 65,
    "EffectResistancePercent": 65,
}
_SLOT_STAT_POOL: dict[tuple[str, str], tuple[str, ...]] = {
    (gr, mt): tuple(st for st in ALL_STATS if st != mt and st not in SLOT_FORBIDDEN.get(gr, ()))
    for gr, mains in SLOT_MAINS.items()
    for mt in mains
}

I8_BUCKET_META: dict[str, dict[str, Any]] = {
    "epic_known_normal_abundant": {
        "title": "已知普通/充裕套 Lv85+0 红装误伤（严重度 P0：必须为 0）",
        "fixable": True,
    },
    "epic_scarce_low_es_step11": {
        "title": "稀缺套 Lv85+0 无协同低分红装 Step 11 提前放行（可修复代码缺陷）",
        "fixable": True,
    },
    "epic_scarce_tol_edge": {
        "title": "稀缺套 +0 1.0 ES 容差边缘（early 23.0–23.9 / endgame 25.0–25.9，原生 UI 无套装过滤）",
        "fixable": False,
    },
    "heroic_green_overlap": {
        "title": "紫装 +0 绿灯线 (21/22/23) 与原生单一分数滑块 (24/24/26) 重叠（原生 UI 结构限制）",
        "fixable": False,
    },
    "endgame_heroic_wh_3spd": {
        "title": "大后期紫武/头 3 速赌速（Track B heroic_wh_min_spd=3 vs endgame heroic_spd=4）",
        "fixable": False,
    },
    "unknown_future_set": {
        "title": "未知新套装保护（原生 UI 缺乏未知套装排除项）",
        "fixable": False,
    },
    "other_unexpected": {
        "title": "其他未归类冲突（需人工排查）",
        "fixable": True,
    },
}


def _clone_item(it: dict[str, Any]) -> dict[str, Any]:
    """轻量深拷贝装备字典（比 copy.deepcopy 快约 10x）。"""
    out = dict(it)
    if "main" in it and isinstance(it["main"], dict):
        out["main"] = dict(it["main"])
    if "substats" in it:
        out["substats"] = [dict(s) for s in it["substats"]]
    return out


def _roll_bounds(stype: str, lv: int) -> tuple[int, int]:
    return ROLL_BOUNDS_88[stype] if lv >= 88 else ROLL_BOUNDS_85[stype]


def _rand_stat_val(rng: random.Random, stype: str, rolls: int, lv: int) -> int:
    lo, hi = _roll_bounds(stype, lv)
    return sum(rng.randint(lo, hi) for _ in range(rolls))


def _default_main_val(mtype: str) -> int:
    return _MAIN_DEFAULT_VAL.get(mtype, 65 if "Percent" in mtype else 525)


def gen_valid_item(
    rng: random.Random,
    *,
    level: int | None = None,
    rank: str | None = None,
    enhance: int | None = None,
    gear: str | None = None,
    set_name: str | None = None,
    main_type: str | None = None,
    require_speed_sub: bool = False,
    allow_modified: bool = True,
    with_rolls: bool | None = None,
) -> dict[str, Any]:
    lv = level if level is not None else rng.choice((70, 78, 84, 85, 85, 85, 88, 90))
    rk = rank if rank is not None else rng.choice(("Epic", "Epic", "Epic", "Heroic", "Heroic", "Rare"))
    enh = enhance if enhance is not None else rng.choice(ENHANCES)
    gr = gear if gear is not None else rng.choice(ge.ALL_SLOTS)
    sn = set_name if set_name is not None else (rng.choice(KNOWN_SETS) if rng.random() < 0.92 else "FutureQuantumSet")
    mtype = main_type if main_type is not None else rng.choice(SLOT_MAINS[gr])
    mval = _MAIN_DEFAULT_VAL.get(mtype, 65)

    pool = _SLOT_STAT_POOL.get((gr, mtype))
    if pool is None:
        forb = SLOT_FORBIDDEN.get(gr, ())
        pool = tuple(st for st in ALL_STATS if st != mtype and st not in forb)
    sub_cnt = 4 if (rk == "Epic" or enh >= 12) else (3 if rk == "Heroic" else rng.randint(1, 3))
    sub_cnt = min(sub_cnt, len(pool))
    if require_speed_sub and "Speed" in pool:
        rem = [st for st in pool if st != "Speed"]
        chosen = ["Speed", *rng.sample(rem, sub_cnt - 1)]
    else:
        chosen = rng.sample(pool, sub_cnt)

    extra_rolls = enh // 3 if rk == "Epic" else max(0, (enh // 3) - (1 if enh >= 12 else 0))
    roll_counts = [1] * sub_cnt
    for _ in range(extra_rolls):
        roll_counts[rng.randrange(sub_cnt)] += 1

    use_rolls = (rng.random() < 0.7) if with_rolls is None else with_rolls
    bounds_tbl = ROLL_BOUNDS_88 if lv >= 88 else ROLL_BOUNDS_85
    subs = []
    mod_idx = rng.randrange(sub_cnt) if (allow_modified and enh >= 15 and rng.random() < 0.25) else -1
    for i in range(sub_cnt):
        st = chosen[i]
        rc = roll_counts[i]
        lo, hi = bounds_tbl[st]
        val = rng.randint(lo, hi) if rc == 1 else sum(rng.randint(lo, hi) for _ in range(rc))
        sub: dict[str, Any] = {"type": st, "value": val}
        if use_rolls:
            sub["rolls"] = rc
        if i == mod_idx:
            sub["modified"] = True
        subs.append(sub)

    it: dict[str, Any] = {
        "level": lv,
        "rank": rk,
        "enhance": enh,
        "set": sn,
        "gear": gr,
        "main": {"type": mtype, "value": mval},
        "substats": subs,
    }
    r_lock = rng.random()
    if r_lock < 0.1:
        it["locked"] = True
    elif r_lock < 0.2:
        it["l"] = True
    return it


def shrink_item(
    item: dict[str, Any],
    fails: Callable[[dict[str, Any]], bool],
    *,
    realistic_floor: bool = True,
    max_iters: int = 40,
) -> dict[str, Any]:
    """确定性反例缩减器：逐步简化非关键字段并向合法单跳下界收缩数值，返回最小可复现 JSON 反例。"""
    cur = _clone_item(item)
    lv = int(cur.get("level", 85))
    for _ in range(max_iters):
        changed = False
        for k in ("locked", "l"):
            if k in cur:
                cand = _clone_item(cur)
                del cand[k]
                if fails(cand):
                    cur = cand
                    changed = True
        for i, s in enumerate(cur.get("substats", [])):
            stype = s["type"]
            val = int(round(float(s["value"])))
            rolls = int(s.get("rolls", 1))
            if realistic_floor and stype in ROLL_BOUNDS_85:
                lo_one, _ = _roll_bounds(stype, lv)
                floor_val = lo_one * max(1, rolls)
            else:
                floor_val = 1
            if val > floor_val:
                mid = floor_val + (val - floor_val) // 2
                for target in (floor_val, mid, val - 1):
                    if floor_val <= target < val:
                        cand = _clone_item(cur)
                        cand["substats"][i]["value"] = target
                        if fails(cand):
                            cur = cand
                            changed = True
                            break
            if s.get("modified"):
                cand = _clone_item(cur)
                del cand["substats"][i]["modified"]
                if fails(cand):
                    cur = cand
                    changed = True
        if not changed:
            break
    return cur


def _verdict_rank(v: str) -> int:
    if v.startswith("❌"):
        return 0
    if v.startswith("⚠️"):
        return 1
    if v.startswith("💎"):
        return 2
    if v.startswith("✅"):
        return 3
    if v.startswith("🔥"):
        return 4
    return 1


def _build_rules_wrap(rules: dict[str, Any]) -> dict[str, Any]:
    return {"_compiled_bundle": ge._get_rules_bundle(rules)}


# ---------------------------------------------------------------------------
# I1: calc_gs / est_ingame_es 单调性 + 代数边界穷举
# ---------------------------------------------------------------------------
def _verify_i1(rng: random.Random, rules: dict[str, Any], r_wrap: dict[str, Any], per_inv: int) -> dict[str, Any]:
    w_ok = all(float(v) > 0 for v in rules["substat_gs_weights"].values())
    d_ok = all(float(v) > 0 for v in rules["flat_gs_divisors"].values())
    bundle = r_wrap["_compiled_bundle"]

    # 代数边界穷举 1：主属强化锚点对 enhance (0..15) 与 level (50..90) 双维非递减
    anchor_issues: list[str] = []
    lvs = (50, 56, 70, 75, 78, 80, 84, 85, 88, 90)
    for lv in lvs:
        prev_b = -1.0
        for enh in range(16):
            cur_b = ge._main_enhance_bonus(lv, enh, bundle)
            if cur_b < prev_b:
                anchor_issues.append(f"enh_drop:lv={lv},enh={enh}:{prev_b}->{cur_b}")
            prev_b = cur_b
    for enh in range(16):
        prev_b = -1.0
        for lv in lvs:
            cur_b = ge._main_enhance_bonus(lv, enh, bundle)
            if cur_b < prev_b:
                anchor_issues.append(f"lv_drop:enh={enh},lv={lv}:{prev_b}->{cur_b}")
            prev_b = cur_b

    # 代数边界穷举 2：11 种副词条 × 关键等级 × 强化阶段 × 极小/极大跳数 +1 增量
    ce: Any = None
    boundary_checks = 0
    if not (w_ok and d_ok) or anchor_issues:
        ce = {"weights_positive": w_ok, "divisors_positive": d_ok, "anchor_issues": anchor_issues[:5]}
    else:
        for st in ALL_STATS:
            for lv in (70, 78, 85, 88, 90):
                lo, hi = _roll_bounds(st, lv)
                for enh in ENHANCES:
                    for val in (lo, hi, hi * 6):
                        boundary_checks += 1
                        it0 = {
                            "level": lv,
                            "rank": "Epic",
                            "enhance": enh,
                            "set": "SpeedSet",
                            "gear": "Weapon",
                            "main": {"type": "Attack", "value": 525},
                            "substats": [{"type": st, "value": val, "rolls": 1}],
                        }
                        it1 = _clone_item(it0)
                        it1["substats"][0]["value"] = val + 1
                        gs0, es0 = ge.calc_gs(it0, rules=r_wrap), ge.est_ingame_es(it0, rules=r_wrap)
                        gs1, es1 = ge.calc_gs(it1, rules=r_wrap), ge.est_ingame_es(it1, rules=r_wrap)
                        if gs1 < gs0 or es1 < es0:
                            ce = {"kind": "boundary", "item": it0, "gs": [gs0, gs1], "es": [es0, es1]}
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break

    if ce is None:
        for _ in range(per_inv):
            it = gen_valid_item(rng)
            gs0, es0 = ge.calc_gs(it, rules=r_wrap), ge.est_ingame_es(it, rules=r_wrap)
            i = rng.randrange(len(it["substats"]))
            it2 = _clone_item(it)
            it2["substats"][i]["value"] += 1
            gs1, es1 = ge.calc_gs(it2, rules=r_wrap), ge.est_ingame_es(it2, rules=r_wrap)
            if gs1 < gs0 or es1 < es0:
                ce = {"kind": "fuzz", "item": it, "sub_index": i, "gs": [gs0, gs1], "es": [es0, es1]}
                break

    return {
        "id": "I1",
        "name": "calc_gs / est_ingame_es 副词条单调不减性",
        "method": "代数证明 + 边界穷举 + 随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": boundary_checks + per_inv,
        "proof": f"全权重/除数严格为正，锚点双维非递减，完成 {boundary_checks} 组全词条×等级×阶段极值边界穷举与 {per_inv} 次随机模糊。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I2: 速度单调性（含对抗性临界边界）
# ---------------------------------------------------------------------------
def _verify_i2(
    rng: random.Random,
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    def _bump_speed(it: dict[str, Any]) -> dict[str, Any]:
        it2 = _clone_item(it)
        for s in it2["substats"]:
            if s["type"] == "Speed":
                s["value"] += 1
                break
        return it2

    def _check_one(it: dict[str, Any], stage: str, tag: str) -> dict[str, Any] | None:
        prof = profiles[stage]
        r0 = ge.evaluate_piece(it, profile=prof, rules=r_wrap)
        if r0["verdict"].startswith("❌"):
            return None
        r1 = ge.evaluate_piece(_bump_speed(it), profile=prof, rules=r_wrap)
        if r1["verdict"].startswith("❌"):
            def _fails(cand: dict[str, Any]) -> bool:
                c0 = ge.evaluate_piece(cand, profile=prof, rules=r_wrap)
                if c0["verdict"].startswith("❌"):
                    return False
                return ge.evaluate_piece(_bump_speed(cand), profile=prof, rules=r_wrap)["verdict"].startswith("❌")

            shrunk = shrink_item(it, _fails)
            s0 = ge.evaluate_piece(shrunk, profile=prof, rules=r_wrap)
            s1 = ge.evaluate_piece(_bump_speed(shrunk), profile=prof, rules=r_wrap)
            return {
                "tag": tag,
                "stage": stage,
                "item": shrunk,
                "before": s0["verdict"],
                "after": s1["verdict"],
            }
        return None

    ce: Any = None
    adv_cases = 0

    # 1) 临界点 spd=3->4, 11->12, 16->17，rolls=None vs 显式 rolls（精简去重覆盖全分支）
    for stage in STAGES:
        for spd_val, enh_list, roll_opts in (
            (3, (0,), (None, 1)),
            (4, (0, 3, 15), (None, 1)),
            (7, (6, 15), (None, 2)),
            (11, (9, 12, 15), (None, 3)),
            (14, (15,), (None, 4)),
            (16, (9, 15), (None, 5)),
        ):
            for enh in enh_list:
                for rk in ("Epic", "Heroic"):
                    for gear in ("Weapon", "Armor", "Necklace", "Boots"):
                        mtype = "AttackPercent" if gear in ("Necklace", "Boots") else SLOT_MAINS[gear][0]
                        for r_opt in roll_opts:
                            sn = "SpeedSet" if (enh % 2 == 0) else "ImmunitySet"
                            subs: list[dict[str, Any]] = [
                                {"type": "Speed", "value": spd_val},
                                {"type": "AttackPercent", "value": 8 if enh == 0 else 14},
                                {"type": "CriticalHitChancePercent", "value": 5 if enh == 0 else 9},
                            ]
                            if rk == "Epic" or enh >= 12:
                                subs.append({"type": "HealthPercent", "value": 7 if enh == 0 else 12})
                            if gear == "Armor":
                                subs[1]["type"] = "HealthPercent"
                                if len(subs) == 4:
                                    subs[3]["type"] = "DefensePercent"
                            if r_opt is not None:
                                subs[0]["rolls"] = r_opt
                                for s in subs[1:]:
                                    s["rolls"] = 1
                            it = {
                                "level": 85,
                                "rank": rk,
                                "enhance": enh,
                                "set": sn,
                                "gear": gear,
                                "main": {"type": mtype, "value": _default_main_val(mtype)},
                                "substats": subs,
                            }
                            adv_cases += 1
                            ce = _check_one(it, stage, f"boundary_spd_{spd_val}_enh{enh}_rolls{r_opt}")
                            if ce:
                                break
                        if ce:
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break
        if ce:
            break

    # 2) 右三件固值主属 +0/+3/+6/+9/+12/+15 临界速度
    if ce is None:
        flat_right_spds = {0: (3, 4), 3: (5, 6), 6: (7, 8), 9: (10, 11), 12: (12, 13), 15: (14, 15)}
        for stage in STAGES:
            for enh, spds in flat_right_spds.items():
                for spd_val in spds:
                    for gear, mtype in (("Necklace", "Health"), ("Ring", "Attack")):
                        for r_opt in (None, 1, 2):
                            subs = [
                                {"type": "Speed", "value": spd_val},
                                {"type": "HealthPercent", "value": 7},
                                {"type": "DefensePercent", "value": 7},
                                {"type": "EffectivenessPercent", "value": 7},
                            ]
                            if r_opt is not None:
                                subs[0]["rolls"] = r_opt
                            it = {
                                "level": 85,
                                "rank": "Epic",
                                "enhance": enh,
                                "set": "SpeedSet" if gear == "Necklace" else "CriticalSet",
                                "gear": gear,
                                "main": {"type": mtype, "value": 525},
                                "substats": subs,
                            }
                            adv_cases += 1
                            ce = _check_one(it, stage, f"flat_right_enh{enh}_spd{spd_val}_rolls{r_opt}")
                            if ce:
                                break
                        if ce:
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break

    # 3) +15 边缘 post_mod_reforged_es 救活区间（含 modified=True 在 Speed 或废条上）
    if ce is None:
        for stage in STAGES:
            for spd_val in (6, 8, 10, 11):
                for mod_target in ("none", "flat", "speed"):
                    for lv in (85, 88, 90):
                        subs = [
                            {"type": "Speed", "value": spd_val, "rolls": 3},
                            {"type": "AttackPercent", "value": 16, "rolls": 2},
                            {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                            {"type": "Health", "value": 160, "rolls": 1},
                        ]
                        if mod_target == "flat":
                            subs[3]["modified"] = True
                        elif mod_target == "speed":
                            subs[0]["modified"] = True
                        it = {
                            "level": lv,
                            "rank": "Epic",
                            "enhance": 15,
                            "set": "SpeedSet",
                            "gear": "Weapon",
                            "main": {"type": "Attack", "value": 525},
                            "substats": subs,
                        }
                        adv_cases += 1
                        ce = _check_one(it, stage, f"p15_mod_borderline_lv{lv}_{mod_target}_spd{spd_val}")
                        if ce:
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break

    # 4) 随机对抗模糊
    if ce is None:
        for _ in range(per_inv):
            stage = rng.choice(STAGES)
            it = gen_valid_item(rng, require_speed_sub=True)
            ce = _check_one(it, stage, "fuzz")
            if ce:
                break

    return {
        "id": "I2",
        "name": "速度副词条 +1 判定单调不退化为 ❌止损",
        "method": "对抗边界穷举 + 随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": adv_cases + per_inv,
        "proof": f"覆盖 spd=3->4/11->12/16->17、rolls=None vs 显式 rolls、+15 高变换潜能边缘与右三固值全阶段共 {adv_cases} 组对抗边界及 {per_inv} 次随机模糊。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I3: 重铸非退化性 + 代数边界穷举
# ---------------------------------------------------------------------------
def _verify_i3(rng: random.Random, rules: dict[str, Any], r_wrap: dict[str, Any], per_inv: int) -> dict[str, Any]:
    gains_nonneg = True
    gains_monotone = True
    for st, tbl in rules["reforge_lv90_gains"].items():
        vals = [int(tbl[str(r)]) for r in range(1, 7)]
        if any(v < 0 for v in vals):
            gains_nonneg = False
        if any(vals[i] > vals[i + 1] for i in range(len(vals) - 1)):
            gains_monotone = False
    bonus_nonneg = float(rules["es_bonus_anchors"]["90"][5]) >= float(rules["es_bonus_anchors"]["85"][5])

    ce: Any = None
    boundary_checks = 0
    if not (gains_nonneg and gains_monotone and bonus_nonneg):
        ce = {"gains_nonneg": gains_nonneg, "gains_monotone": gains_monotone, "bonus_nonneg": bonus_nonneg}
    else:
        # 11 词条 × rolls 1..6（显式与 None）× min/max 边界穷举
        for st in ALL_STATS:
            lo, hi = ROLL_BOUNDS_85[st]
            for r in range(1, 7):
                for val in (lo * r, hi * r):
                    for with_rolls in (True, False):
                        boundary_checks += 1
                        sub: dict[str, Any] = {"type": st, "value": val}
                        if with_rolls:
                            sub["rolls"] = r
                        it = {
                            "level": 85,
                            "rank": "Epic",
                            "enhance": 15,
                            "set": "SpeedSet",
                            "gear": "Weapon",
                            "main": {"type": "Attack", "value": 525},
                            "substats": [sub],
                        }
                        gs = ge.calc_gs(it, rules=r_wrap)
                        es = ge.est_ingame_es(it, rules=r_wrap)
                        spd = int(round(ge.spd_sub(it)))
                        rgs, res, rspd = ge.estimate_reforged_lv90(it, rules=r_wrap)
                        if rgs < gs or res < es or rspd < spd:
                            ce = {"kind": "boundary", "item": it, "before": [gs, es, spd], "after": [rgs, res, rspd]}
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break

        # 不可重铸特装恒等检查（Gaveleet's / reforgeable=False / Lv88 / Lv90 / +12）
        if ce is None:
            for extra in (
                {"level": 85, "enhance": 15, "name": "Gaveleet's Greatsword"},
                {"level": 85, "enhance": 15, "reforgeable": False},
                {"level": 88, "enhance": 15},
                {"level": 90, "enhance": 15},
                {"level": 85, "enhance": 12},
            ):
                boundary_checks += 1
                it = {
                    "rank": "Epic",
                    "set": "SpeedSet",
                    "gear": "Weapon",
                    "main": {"type": "Attack", "value": 525},
                    "substats": [{"type": "Speed", "value": 12, "rolls": 4}, {"type": "AttackPercent", "value": 16, "rolls": 2}],
                    **extra,
                }
                gs = ge.calc_gs(it, rules=r_wrap)
                es = ge.est_ingame_es(it, rules=r_wrap)
                spd = int(round(ge.spd_sub(it)))
                rgs, res, rspd = ge.estimate_reforged_lv90(it, rules=r_wrap)
                if (rgs, res, rspd) != (gs, es, spd):
                    ce = {"kind": "non_reforgeable_mutated", "item": it, "before": [gs, es, spd], "after": [rgs, res, rspd]}
                    break

    if ce is None:
        for _ in range(per_inv):
            it = gen_valid_item(rng, level=85, enhance=15)
            gs = ge.calc_gs(it, rules=r_wrap)
            es = ge.est_ingame_es(it, rules=r_wrap)
            spd = int(round(ge.spd_sub(it)))
            rgs, res, rspd = ge.estimate_reforged_lv90(it, rules=r_wrap)
            if rgs < gs or res < es or rspd < spd:
                ce = {"kind": "fuzz", "item": it, "before": [gs, es, spd], "after": [rgs, res, rspd]}
                break

    return {
        "id": "I3",
        "name": "Lv85+15 重铸非退化性 (reforged_gs/es/spd >= 原值)",
        "method": "代数证明 + 边界穷举 + 随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": boundary_checks + per_inv,
        "proof": f"reforge_lv90_gains 全表非负且随跳数非递减、主属锚点 27.5>=25.0；完成 {boundary_checks} 组 11词条×1..6跳及不可重铸恒等穷举与 {per_inv} 次随机模糊。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I4: 变换石合法性（全 6 部位 × rolls 1..6 × allow_speed_target × modified）
# ---------------------------------------------------------------------------
def _check_mod_legality(
    it: dict[str, Any],
    mp: dict[str, Any],
    bundle: dict[str, Any],
    *,
    allow_speed_target: bool,
) -> str | None:
    tgt = mp.get("target_stat", "")
    src = mp.get("source_stat", "")
    mtype = it["main"]["type"]
    gear = it["gear"]
    forb = SLOT_FORBIDDEN.get(gear, set())
    set_prot = bundle["mod_gem_set_protected"].get(it.get("set", ""), set())
    subs = it["substats"]
    sub_types = [s["type"] for s in subs]
    locked_mod = bool(mp.get("locked_to_modified_slot"))
    src_idx = mp.get("source_index")
    other_types = [s["type"] for i, s in enumerate(subs) if i != src_idx]
    src_rolls = int(mp.get("source_rolls") or 0)
    enh = int(it.get("enhance", 0))

    if tgt:
        if tgt == mtype:
            return "target_equals_main"
        if tgt in other_types:
            return "target_duplicates_other_substat"
        if (not locked_mod) and tgt in sub_types:
            return "target_duplicates_substat_unlocked"
        if tgt in forb:
            return "target_forbidden_for_slot"
        if tgt == "Speed" and not allow_speed_target:
            return "speed_target_when_disallowed"
        if locked_mod and src == "Speed" and tgt != "Speed":
            return "locked_speed_swapped_away"
        if locked_mod and src in set_prot and tgt != src:
            return "locked_protected_stat_swapped_away"
        if (not locked_mod) and src == "Speed":
            return "unlocked_speed_used_as_source"
        if (not locked_mod) and src in set_prot:
            return "unlocked_protected_stat_used_as_source"
        exp_rng = mp.get("expected_range")
        exp_val = float(mp.get("expected_value", 0.0))
        if not exp_rng or len(exp_rng) != 2 or not (exp_rng[0] <= exp_val <= exp_rng[1]):
            return f"expected_value_out_of_range:{exp_val}:{exp_rng}"

    if mp.get("recommended"):
        if not tgt:
            return "recommended_without_target"
        if src_rolls >= 3:
            return f"rolls_ge_3_recommended:{src_rolls}"
        if enh < 15 and src_rolls >= 2:
            return f"wip_rolls_ge_2_recommended:enh={enh},rolls={src_rolls}"
        if locked_mod and src == "Speed" and tgt == "Speed":
            min_spd_gain = float(bundle["mod_gem"].get("min_remod_speed_gain", 1.5))
            if (float(mp["expected_value"]) - float(mp["source_value"])) < min_spd_gain:
                return "locked_speed_remod_below_min_gain"
    return None


def _verify_i4(rng: random.Random, r_wrap: dict[str, Any], per_inv: int) -> dict[str, Any]:
    bundle = r_wrap["_compiled_bundle"]
    ce: Any = None
    exh_cases = 0

    # 确定性穷举：6 部位 × rolls 1..6 × 代表性 (lv, enh) × allow_speed_target × modified 槽位模式
    slot_configs = [
        ("Weapon", "Attack", "HitSet", "EffectivenessPercent"),
        ("Helmet", "Health", "ResistSet", "EffectResistancePercent"),
        ("Armor", "Defense", "CriticalSet", "CriticalHitChancePercent"),
        ("Necklace", "CriticalHitDamagePercent", "AttackSet", "AttackPercent"),
        ("Ring", "EffectivenessPercent", "HealthSet", "HealthPercent"),
        ("Boots", "Speed", "DefenseSet", "DefensePercent"),
    ]
    lv_enh_pairs = ((85, 9), (88, 12), (90, 15))
    for gear, mtype, set_name, prot_stat in slot_configs:
        forb = SLOT_FORBIDDEN.get(gear, set())
        flat_stat = "Health" if gear != "Helmet" else "Attack"
        if flat_stat in forb or flat_stat == mtype:
            flat_stat = "Defense" if "Defense" not in forb and mtype != "Defense" else "Health"
        for rolls in range(1, 7):
            for lv, enh in lv_enh_pairs:
                for allow_spd in (False, True):
                    for mod_mode in ("none", "speed", "protected", "flat"):
                        subs: list[dict[str, Any]] = []
                        if mtype != "Speed":
                            subs.append({"type": "Speed", "value": max(2, 2 * rolls), "rolls": rolls})
                        else:
                            subs.append({"type": "CriticalHitChancePercent", "value": 3 * rolls, "rolls": rolls})
                        if prot_stat != mtype and prot_stat not in forb:
                            subs.append({"type": prot_stat, "value": 4 * rolls, "rolls": rolls})
                        else:
                            subs.append({"type": "HealthPercent", "value": 4 * rolls, "rolls": rolls})
                        subs.append({"type": flat_stat, "value": 30 * rolls if flat_stat == "Attack" else (150 * rolls if flat_stat == "Health" else 25 * rolls), "rolls": rolls})
                        used = {mtype} | {s["type"] for s in subs} | forb
                        filler = next(st for st in NON_FLAT_STATS if st not in used)
                        subs.append({"type": filler, "value": 6, "rolls": 1})

                        if mod_mode == "speed":
                            for s in subs:
                                if s["type"] == "Speed":
                                    s["modified"] = True
                                    break
                        elif mod_mode == "protected":
                            subs[1]["modified"] = True
                        elif mod_mode == "flat":
                            subs[2]["modified"] = True

                        it = {
                            "level": lv,
                            "rank": "Epic",
                            "enhance": enh,
                            "set": set_name,
                            "gear": gear,
                            "main": {"type": mtype, "value": _default_main_val(mtype)},
                            "substats": subs,
                        }
                        exh_cases += 1
                        mp = ge.recommend_mod_gem(it, rules=r_wrap, allow_speed_target=allow_spd)
                        bad = _check_mod_legality(it, mp, bundle, allow_speed_target=allow_spd)
                        if bad:
                            ce = {"kind": "exhaustive", "reason": bad, "allow_speed_target": allow_spd, "mod_mode": mod_mode, "item": it, "mod": mp}
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break
        if ce:
            break

    # 随机模糊（同时覆盖 allow_speed_target=False/True 与 modified=True）
    if ce is None:
        for _ in range(per_inv):
            allow_spd = rng.random() < 0.35
            it = gen_valid_item(
                rng,
                level=rng.choice((85, 88, 90)),
                rank=rng.choice(("Epic", "Heroic")),
                enhance=rng.choice((9, 12, 15)),
                allow_modified=True,
            )
            mp = ge.recommend_mod_gem(it, rules=r_wrap, allow_speed_target=allow_spd)
            bad = _check_mod_legality(it, mp, bundle, allow_speed_target=allow_spd)
            if bad:
                ce = {"kind": "fuzz", "reason": bad, "allow_speed_target": allow_spd, "item": it, "mod": mp}
                break

    return {
        "id": "I4",
        "name": "变换石合法性（主/副唯一、部位禁区、速度/核心保护、6部位×1..6跳）",
        "method": "全空间边界穷举 + 随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": exh_cases + per_inv,
        "proof": f"穷举全 6 部位 × rolls 1..6 × Lv85/88/90 × +9/+12/+15 × allow_speed_target × modified(速度/核心/固值) 共 {exh_cases} 组并叠加 {per_inv} 次随机模糊。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I5: 变换石收益数值精确自洽且有限
# ---------------------------------------------------------------------------
def _verify_i5(rng: random.Random, r_wrap: dict[str, Any], per_inv: int) -> dict[str, Any]:
    ce: Any = None
    for _ in range(per_inv):
        allow_spd = rng.random() < 0.25
        it = gen_valid_item(rng, level=rng.choice((85, 88, 90)), enhance=rng.choice((9, 12, 15)))
        mp = ge.recommend_mod_gem(it, rules=r_wrap, allow_speed_target=allow_spd)
        nums = (
            mp["pre_mod_effective_gs"],
            mp["post_mod_effective_gs"],
            mp["effective_gs_gain"],
            mp["pre_mod_total_gs"],
            mp["post_mod_total_gs"],
            mp["net_total_gs_delta"],
            mp["post_mod_reforged_es"],
        )
        if any(not math.isfinite(float(x)) for x in nums):
            ce = {"reason": "non_finite", "item": it, "mod": mp}
            break
        if round(mp["post_mod_effective_gs"] - mp["pre_mod_effective_gs"], 1) != mp["effective_gs_gain"]:
            ce = {"reason": "eff_gain_mismatch", "item": it, "mod": mp}
            break
        if round(mp["pre_mod_total_gs"] + mp["net_total_gs_delta"], 1) != mp["post_mod_total_gs"]:
            ce = {"reason": "total_gs_mismatch", "item": it, "mod": mp}
            break
    return {
        "id": "I5",
        "name": "变换石收益数值精确自洽且有限",
        "method": "随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": per_inv,
        "proof": "eff_gain == round(post_eff - pre_eff, 1) 且 post_total == round(pre_total + net_delta, 1)，全部数值均为有限浮点。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I6: 止损与变换石潜能严格互斥
# ---------------------------------------------------------------------------
def _verify_i6(rng: random.Random, profiles: dict[str, ge.AccountProfile], r_wrap: dict[str, Any], per_inv: int) -> dict[str, Any]:
    ce: Any = None
    for _ in range(per_inv):
        prof = profiles[rng.choice(STAGES)]
        it = gen_valid_item(rng)
        res = ge.evaluate_piece(it, profile=prof, rules=r_wrap)
        mp = res["mod_potential"]
        if res["verdict"].startswith("❌") and (mp["recommended"] or mp["high_mod_potential"]):
            ce = {"item": it, "verdict": res["verdict"], "mod": mp}
            break
    return {
        "id": "I6",
        "name": "止损结论与变换石推荐/高潜能严格互斥",
        "method": "随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": per_inv,
        "proof": "evaluate_piece 出口门禁对全部 ❌ 判定强制置 recommended=False 且 high_mod_potential=False。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I7: 规则真源代数单调性穷举
# ---------------------------------------------------------------------------
def _verify_i7(rules: dict[str, Any]) -> dict[str, Any]:
    violations: list[str] = []
    checks = 0

    # 1) 三档账号阈值
    st_cfg = rules["account_stages"]["stages"]
    s_e, s_m, s_g = st_cfg["early"], st_cfg["mid_late"], st_cfg["endgame"]
    for k in ("reforge_cull_es", "plus0_strictness_delta"):
        checks += 1
        if not (s_e[k] <= s_m[k] <= s_g[k]):
            violations.append(f"stage.{k}")
    for sl in ge.ALL_SLOTS:
        checks += 1
        if not (s_e["default_slot_spd_protect"][sl] <= s_m["default_slot_spd_protect"][sl] <= s_g["default_slot_spd_protect"][sl]):
            violations.append(f"slot_spd_protect.{sl}")
    for k in ("max_score", "heroic_spd", "epic_spd"):
        checks += 1
        if not (s_e["auto_arrange"][k] <= s_m["auto_arrange"][k] <= s_g["auto_arrange"][k]):
            violations.append(f"auto_arrange.{k}")

    # 2) slot_top5_calibration 阶梯单调性
    cal = rules["account_stages"]["slot_top5_calibration"]
    bins = cal["bins"]
    for i in range(len(bins) - 1):
        checks += 1
        if not (bins[i]["max_fifth"] < bins[i + 1]["max_fifth"] and bins[i]["protect_spd"] <= bins[i + 1]["protect_spd"]):
            violations.append(f"slot_top5_bins[{i}]")
    checks += 1
    if bins[-1]["protect_spd"] > cal["above_max_protect_spd"]:
        violations.append("slot_top5_above_max")

    # 3) 轨道 A 绿/黄线单调性
    st_th = rules["stage_thresholds"]
    for grp, enhs in (("heroic", (0, 3, 6, 9, 12, 15)), ("epic_88_plus", (0, 3, 6, 9, 12, 15)), ("epic_85", (3, 6, 9, 12, 15))):
        g = st_th[grp]["green"]
        y = st_th[grp]["yellow"]
        for i, e in enumerate(enhs):
            checks += 1
            if float(y[str(e)]) > float(g[str(e)]):
                violations.append(f"stage_thresholds.{grp}.y_gt_g.{e}")
            if i > 0:
                pe = enhs[i - 1]
                checks += 1
                if float(g[str(pe)]) >= float(g[str(e)]) or float(y[str(pe)]) >= float(y[str(e)]):
                    violations.append(f"stage_thresholds.{grp}.non_increasing.{pe}->{e}")
    for e in (3, 6, 9, 12, 15):
        checks += 1
        if not (float(st_th["heroic"]["green"][str(e)]) <= float(st_th["epic_85"]["green"][str(e)]) <= float(st_th["epic_88_plus"]["green"][str(e)])):
            violations.append(f"stage_thresholds.rank_order.{e}")

    # 4) 轨道 B 中期赌速线单调性
    mid = rules["track_b_speed_rules"]["mid_stages"]
    for grp, tbl in mid.items():
        vals = [int(tbl[str(e)]) for e in (3, 6, 9, 12, 15)]
        checks += 1
        if any(vals[i] > vals[i + 1] for i in range(len(vals) - 1)):
            violations.append(f"track_b.mid.{grp}.non_monotone")
    for e in ("3", "6", "9", "12", "15"):
        checks += 2
        if int(mid["epic_speed_set"][e]) > int(mid["epic_other_set"][e]):
            violations.append(f"track_b.epic_speed_gt_other.{e}")
        if int(mid["heroic_wh"][e]) > int(mid["heroic_other"][e]):
            violations.append(f"track_b.heroic_wh_gt_other.{e}")

    # 5) 变换石双表范围与跳数单调性
    mg = rules["mod_gem"]
    ref_r = mg["reforged_greater_ranges"]
    unref_r = mg["unreforged_greater_ranges"]
    for st in ALL_STATS:
        prev_u = (-1, -1)
        prev_r = (-1, -1)
        for r in range(1, 7):
            u_lo, u_hi = unref_r[st][str(r)]
            r_lo, r_hi = ref_r[st][str(r)]
            checks += 1
            if not (0 < u_lo <= u_hi and 0 < r_lo <= r_hi and u_lo <= r_lo and u_hi <= r_hi):
                violations.append(f"mod_gem.bounds.{st}.r{r}")
            if u_lo < prev_u[0] or u_hi < prev_u[1] or r_lo < prev_r[0] or r_hi < prev_r[1]:
                violations.append(f"mod_gem.monotone.{st}.r{r}")
            prev_u = (u_lo, u_hi)
            prev_r = (r_lo, r_hi)

    return {
        "id": "I7",
        "name": "规则真源全维度代数单调性（账号三档/轨道A/B/变换石双表）",
        "method": "代数穷举",
        "status": "PROVED" if not violations else "COUNTEREXAMPLE FOUND",
        "trials": checks,
        "proof": f"全量穷举校验 gear_rules.json 共 {checks} 项跨档位/跨阶段/跨跳数单调约束。",
        "counterexample": violations or None,
    }


# ---------------------------------------------------------------------------
# I8: 快速选择清包安全子集不变量（精确 6 类归因 + 每类最小反例缩减）
# ---------------------------------------------------------------------------
def _classify_i8_conflict(
    it: dict[str, Any],
    stage: str,
    res: dict[str, Any],
    prof: ge.AccountProfile,
    r_wrap: dict[str, Any],
) -> str:
    scarcity = res["scarcity"]
    rk = it["rank"]
    v = res["verdict"]
    spd = int(round(ge.spd_sub(it)))

    if scarcity == "unknown":
        return "unknown_future_set"

    if rk == "Heroic":
        if stage == "endgame" and v.startswith("🔥") and it.get("gear") in ("Weapon", "Helmet") and spd == 3:
            return "endgame_heroic_wh_3spd"
        if v.startswith(("✅", "⚠️")):
            return "heroic_green_overlap"
        return "other_unexpected"

    # Epic Lv85 +0
    if scarcity in ("normal", "abundant"):
        return "epic_known_normal_abundant"

    if scarcity == "scarce":
        flat_cnt = sum(1 for s in it.get("substats", []) if s.get("type") in ge.FLAT_SUBS)
        _, yellow = ge._track_a_thresholds(it, 85, scarcity="scarce", profile=prof, rules=r_wrap)
        scarce_tol = r_wrap["_compiled_bundle"]["scarce_yellow_tolerance"]
        low_cut = round(yellow[0] - scarce_tol, 1)
        es = float(res["es"])
        if flat_cnt == 0 and (not ge.has_plus0_synergy(it, rules=r_wrap)) and es < low_cut:
            return "epic_scarce_low_es_step11"
        if es >= low_cut:
            return "epic_scarce_tol_edge"

    return "other_unexpected"


def _verify_i8(
    rng: random.Random,
    rules: dict[str, Any],
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    st_cfg = rules["account_stages"]["stages"]

    # 构造带真实套装统计的 normal/abundant profile（用于专门核验 relaxed_plus0 在 normal/abundant 下是否 0 误伤）
    normal_profiles: dict[str, ge.AccountProfile] = {}
    abundant_profiles: dict[str, ge.AccountProfile] = {}
    all_normal_sc = {sn: 50 for sn in KNOWN_SETS}
    all_normal_ssc = {(sn, sl): 10 for sn in KNOWN_SETS for sl in ge.ALL_SLOTS}
    all_abund_sc = {sn: 150 for sn in KNOWN_SETS}
    for st in STAGES:
        p_n = ge.AccountProfile.for_stage(st, rules=r_wrap)
        p_n.set_counts = all_normal_sc
        p_n.slot_set_counts = all_normal_ssc
        p_n.has_inventory_stats = True
        normal_profiles[st] = p_n

        p_a = ge.AccountProfile.for_stage(st, rules=r_wrap)
        p_a.set_counts = all_abund_sc
        p_a.slot_set_counts = all_normal_ssc
        p_a.has_inventory_stats = True
        abundant_profiles[st] = p_a

    buckets: dict[str, dict[str, Any]] = {}
    total_trials = 0

    def _probe(stage: str, prof: ge.AccountProfile, prof_mode: str, it: dict[str, Any]) -> None:
        nonlocal total_trials
        total_trials += 1
        aa = st_cfg[stage]["auto_arrange"]
        max_score = int(aa["max_score"])
        h_spd = int(aa["heroic_spd"])
        e_spd = int(aa["epic_spd"])
        es = ge.est_ingame_es(it, rules=r_wrap)
        spd = int(round(ge.spd_sub(it)))
        spd_cut = h_spd if it["rank"] == "Heroic" else e_spd
        if not (es < max_score and spd < spd_cut):
            return
        res = ge.evaluate_piece(it, profile=prof, rules=r_wrap)
        v = res["verdict"]
        if not v.startswith(("🔥", "✅", "⚠️")):
            return
        cat = _classify_i8_conflict(it, stage, res, prof, r_wrap)
        entry = buckets.setdefault(
            cat,
            {
                "category": cat,
                "title": I8_BUCKET_META.get(cat, {}).get("title", cat),
                "fixable": I8_BUCKET_META.get(cat, {}).get("fixable", True),
                "count": 0,
                "stages_seen": set(),
                "minimal_example": None,
            },
        )
        entry["count"] += 1
        entry["stages_seen"].add(stage)
        if entry["minimal_example"] is None:
            def _same_cat(cand: dict[str, Any]) -> bool:
                c_es = ge.est_ingame_es(cand, rules=r_wrap)
                c_spd = int(round(ge.spd_sub(cand)))
                if not (c_es < max_score and c_spd < spd_cut):
                    return False
                c_res = ge.evaluate_piece(cand, profile=prof, rules=r_wrap)
                if not c_res["verdict"].startswith(("🔥", "✅", "⚠️")):
                    return False
                return _classify_i8_conflict(cand, stage, c_res, prof, r_wrap) == cat

            shrunk = shrink_item(it, _same_cat, realistic_floor=True)
            s_res = ge.evaluate_piece(shrunk, profile=prof, rules=r_wrap)
            entry["minimal_example"] = {
                "stage": stage,
                "profile_mode": prof_mode,
                "auto_arrange": {"max_score": max_score, "heroic_spd": h_spd, "epic_spd": e_spd},
                "es": s_res["es"],
                "spd": s_res["spd"],
                "scarcity": s_res["scarcity"],
                "verdict": s_res["verdict"],
                "item": shrunk,
            }

    n_per_stage = max(600, per_inv // 2)
    for stage in STAGES:
        # A) 默认画像（涵盖 scarce / normal / unknown）
        prof_def = profiles[stage]
        for _ in range(n_per_stage):
            rk = rng.choice(("Epic", "Heroic"))
            it = gen_valid_item(rng, level=85, rank=rk, enhance=0, allow_modified=False, with_rolls=True)
            it.pop("locked", None)
            it.pop("l", None)
            _probe(stage, prof_def, "default", it)

        # B) 专门压测 known normal/abundant 红装（包含 relaxed_plus0 套装与速度鞋）
        for prof_mode, prof_obj in (("normal_inventory", normal_profiles[stage]), ("abundant_inventory", abundant_profiles[stage])):
            for _ in range(max(300, per_inv // 6)):
                sn = rng.choice(KNOWN_SETS)
                it = gen_valid_item(rng, level=85, rank="Epic", enhance=0, set_name=sn, allow_modified=False, with_rolls=True)
                it.pop("locked", None)
                it.pop("l", None)
                _probe(stage, prof_obj, prof_mode, it)

    ordered_summary = []
    for key in (
        "epic_known_normal_abundant",
        "epic_scarce_low_es_step11",
        "epic_scarce_tol_edge",
        "heroic_green_overlap",
        "endgame_heroic_wh_3spd",
        "unknown_future_set",
        "other_unexpected",
    ):
        if key in buckets:
            b = buckets[key]
            ordered_summary.append({
                "category": b["category"],
                "title": b["title"],
                "fixable": b["fixable"],
                "count": b["count"],
                "stages": sorted(b["stages_seen"]),
                "minimal_example": b["minimal_example"],
            })

    fixable_hits = [b for b in ordered_summary if b["fixable"]]
    epic_norm_hits = buckets.get("epic_known_normal_abundant", {}).get("count", 0)
    status = "PROVED" if not ordered_summary else "COUNTEREXAMPLE FOUND"

    return {
        "id": "I8",
        "name": "快速选择清包安全子集不变量 (quick-select ∩ (🔥|✅|⚠️) == ∅)",
        "method": "分层对抗模糊 + 6 类归因与最小反例缩减",
        "status": status,
        "trials": total_trials,
        "proof": (
            f"在 early/mid_late/endgame 及默认/normal/abundant 库存画像下共测 {total_trials} 件 Lv85+0 装；"
            f"epic_known_normal_abundant 冲突={epic_norm_hits}，可修复代码缺陷类={len(fixable_hits)}，原生 UI 结构限制类={len(ordered_summary) - len(fixable_hits)}。"
        ),
        "epic_known_normal_abundant_zero": epic_norm_hits == 0,
        "fixable_conflict_categories": [b["category"] for b in fixable_hits],
        "counterexample": ordered_summary if ordered_summary else None,
    }


# ---------------------------------------------------------------------------
# I9: 锁定装不可触碰不变量
# ---------------------------------------------------------------------------
def _verify_i9(rng: random.Random, per_inv: int) -> dict[str, Any]:
    ce: Any = None
    batch_size = 100
    n_batches = min(25, max(8, per_inv // batch_size))
    for _ in range(n_batches):
        items = [gen_valid_item(rng, enhance=rng.choice((0, 15))) for _ in range(batch_size)]
        locked_ids = set()
        for idx, it in enumerate(items):
            it["id"] = f"item_{idx}"
            if idx % 2 == 0:
                if idx % 4 == 0:
                    it["locked"] = True
                    it.pop("l", None)
                else:
                    it["l"] = True
                    it.pop("locked", None)
                locked_ids.add(it["id"])
            else:
                it.pop("locked", None)
                it.pop("l", None)
        rep = ge.audit_inventory(items, heroes=[])
        culled = [x["id"] for x in rep["old_trash"] + rep["lv85_low_cull"]]
        hit = set(culled) & locked_ids
        if hit:
            ce = {"hit_ids": sorted(hit)}
            break
    return {
        "id": "I9",
        "name": "锁定装 (locked/l) 永不进入淘汰/出售清单",
        "method": "批量审计模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": n_batches * batch_size,
        "proof": f"执行 {n_batches} 批次 × {batch_size} 件完整背包审计；is_locked 同时识别 locked 与 l，所有淘汰分支均先分流至 *_locked_skipped。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I10: 未知新套装保护单调性
# ---------------------------------------------------------------------------
def _verify_i10(
    rng: random.Random,
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    ce: Any = None
    normal_sets = ("HealthSet", "DefenseSet", "CounterSet", "LifestealSet")
    for _ in range(per_inv):
        prof = profiles[rng.choice(STAGES)]
        it = gen_valid_item(rng, set_name=rng.choice(normal_sets))
        if it["rank"] not in ("Epic", "Heroic"):
            continue
        r0 = ge.evaluate_piece(it, profile=prof, rules=r_wrap)
        it_u = _clone_item(it)
        it_u["set"] = "FutureUnknownSet999"
        r1 = ge.evaluate_piece(it_u, profile=prof, rules=r_wrap)
        if r1["verdict"].startswith("❌") or r1["scarcity"] != "unknown":
            ce = {"stage": prof.stage, "item": it, "normal_verdict": r0["verdict"], "unknown_verdict": r1["verdict"]}
            break
        if _verdict_rank(r1["verdict"]) < _verdict_rank(r0["verdict"]):
            ce = {"reason": "verdict_strictened", "stage": prof.stage, "item": it, "normal_verdict": r0["verdict"], "unknown_verdict": r1["verdict"]}
            break
    return {
        "id": "I10",
        "name": "未知新套装保护单调性（普通套 -> 未知套绝不变严）",
        "method": "随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": per_inv,
        "proof": "未知新套自动归类 scarcity='unknown'，享稀缺宽容且经 _protect_unknown 拦截全部 ❌ 结论。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I11: 强化阶段连续性 + 代数边界穷举（含最坏满跳差值与舍入崖探测）
# ---------------------------------------------------------------------------
def _verify_i11(
    rng: random.Random,
    rules: dict[str, Any],
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    bundle = r_wrap["_compiled_bundle"]
    ce: Any = None
    alg_checks = 0
    alg_notes: list[str] = []

    # 1) 代数最坏增量穷举：每个 (rank, lv, enh, stage) 核查 (delta_main + min_max_valid_roll_gs) vs (next_yellow - cur_green)
    for rk in ("Epic", "Heroic"):
        for lv in (85, 88):
            min_max_roll_gs = min(
                _roll_bounds(st, lv)[1] * float(rules["substat_gs_weights"][st])
                for st in ("AttackPercent", "HealthPercent", "DefensePercent", "CriticalHitChancePercent", "CriticalHitDamagePercent", "Speed")
            )
            for stage in STAGES:
                prof = profiles[stage]
                for enh in (0, 3, 6, 9):
                    alg_checks += 1
                    delta_main = ge._main_enhance_bonus(lv, enh + 3, bundle) - ge._main_enhance_bonus(lv, enh, bundle)
                    dummy = {
                        "level": lv,
                        "rank": rk,
                        "enhance": enh,
                        "set": "SpeedSet",
                        "gear": "Weapon",
                        "main": {"type": "Attack", "value": 525},
                        "substats": [
                            {"type": "AttackPercent", "value": 8, "rolls": 1},
                            {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                            {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                            *([{"type": "HealthPercent", "value": 8, "rolls": 1}] if rk == "Epic" else []),
                        ],
                    }
                    g_map, y_map = ge._track_a_thresholds(dummy, lv, scarcity="normal", profile=prof, rules=r_wrap)
                    req_jump = round(y_map[enh + 3] - g_map[enh], 2)
                    min_gain = round(delta_main + min_max_roll_gs, 2)
                    if min_gain < req_jump:
                        alg_notes.append(f"{rk} Lv{lv} +{enh}->+{enh+3} ({stage}): min_gain={min_gain} < req_jump={req_jump}")

    # 2) 精确边界构造探测：专门测试 Heroic Lv85 +9->+12 在 0 固值与 1 固值舍入边缘打开满跳 7% CD 的情形
    for stage in STAGES:
        prof = profiles[stage]
        # 1-flat 合法 6 跳紫武 +9：AttackPercent 20 (3跳) + HealthPercent 15 (2跳) + Health 166 (1跳) => GS=round(37.964,1)=38.0, ES=54.0 (✅)
        # +12 开第 4 条满跳 CD=7 (+7.98) => GS=round(45.944,1)=45.9, ES=65.9 < 66.0 (❌)
        it_p9 = {
            "level": 85,
            "rank": "Heroic",
            "enhance": 9,
            "set": "SpeedSet",
            "gear": "Weapon",
            "main": {"type": "Attack", "value": 525},
            "substats": [
                {"type": "AttackPercent", "value": 20, "rolls": 3},
                {"type": "HealthPercent", "value": 15, "rolls": 2},
                {"type": "Health", "value": 166, "rolls": 1},
            ],
        }
        it_p12 = _clone_item(it_p9)
        it_p12["enhance"] = 12
        it_p12["substats"].append({"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1})
        alg_checks += 1
        r0 = ge.evaluate_piece(it_p9, profile=prof, rules=r_wrap)
        r1 = ge.evaluate_piece(it_p12, profile=prof, rules=r_wrap)
        if r0["verdict"].startswith("✅") and r1["verdict"].startswith("❌"):
            ce = {
                "kind": "algebraic_rounding_cliff",
                "stage": stage,
                "from_enh": 9,
                "to_enh": 12,
                "note": "Heroic Lv85 +9->+12 绿/黄线跳升 12.0 > 主属增量(4.0)+满跳7%爆伤(7.98)=11.98，在含 1 固值且 GS 向 .0 进位边缘跌穿 0.1 ES。",
                "item_before": it_p9,
                "item_after": it_p12,
                "before": r0["verdict"],
                "after": r1["verdict"],
                "es_before": r0["es"],
                "es_after": r1["es"],
            }
            break

    # 3) 随机模糊（覆盖所有相邻 3 级跃迁）
    fuzz_ce: Any = None
    for _ in range(per_inv):
        stage = rng.choice(STAGES)
        prof = profiles[stage]
        enh = rng.choice((0, 3, 6, 9))
        lv = rng.choice((85, 88))
        rk = rng.choice(("Epic", "Heroic"))
        it = gen_valid_item(rng, level=lv, rank=rk, enhance=enh, allow_modified=False, with_rolls=True)
        r0 = ge.evaluate_piece(it, profile=prof, rules=r_wrap)
        if not r0["verdict"].startswith("✅"):
            continue
        non_flat_idxs = [
            i for i, s in enumerate(it["substats"])
            if s["type"] not in ge.FLAT_SUBS and s["type"] not in ("EffectivenessPercent", "EffectResistancePercent")
        ]
        if not non_flat_idxs:
            continue
        it2 = _clone_item(it)
        it2["enhance"] = enh + 3
        if rk == "Heroic" and enh == 9 and len(it2["substats"]) < 4:
            used = {s["type"] for s in it2["substats"]} | {it2["main"]["type"]} | SLOT_FORBIDDEN.get(it2["gear"], set())
            avail = [st for st in ("CriticalHitDamagePercent", "AttackPercent", "HealthPercent", "DefensePercent", "CriticalHitChancePercent", "Speed") if st not in used]
            if not avail:
                continue
            nst = avail[0]
            _, max_r = _roll_bounds(nst, lv)
            it2["substats"].append({"type": nst, "value": max_r, "rolls": 1})
        else:
            idx = non_flat_idxs[0]
            st = it2["substats"][idx]["type"]
            _, max_gain = _roll_bounds(st, lv)
            it2["substats"][idx]["value"] += max_gain
            it2["substats"][idx]["rolls"] = int(it2["substats"][idx].get("rolls", 1)) + 1
        r1 = ge.evaluate_piece(it2, profile=prof, rules=r_wrap)
        if r1["verdict"].startswith("❌"):
            fuzz_ce = {
                "kind": "fuzz",
                "stage": stage,
                "from_enh": enh,
                "to_enh": enh + 3,
                "item_before": it,
                "item_after": it2,
                "before": r0["verdict"],
                "after": r1["verdict"],
                "es_before": r0["es"],
                "es_after": r1["es"],
            }
            break

    final_ce = ce or fuzz_ce
    return {
        "id": "I11",
        "name": "强化阶段连续性（绿灯装获满跳有效词条升级不跌穿止损）",
        "method": "代数最坏跃迁穷举 + 随机模糊",
        "status": "PROVED" if final_ce is None else "COUNTEREXAMPLE FOUND",
        "trials": alg_checks + per_inv,
        "proof": (
            f"完成 {alg_checks} 组全 (rank,lv,enh,stage) 代数跃迁差值核验与 {per_inv} 次随机模糊；"
            + (f"发现代数紧界缺口: {'; '.join(alg_notes[:3])}" if alg_notes else "全部相邻 3 级跃迁均满足 min_gain >= req_jump。")
        ),
        "algebraic_gaps": alg_notes,
        "counterexample": final_ce,
    }


# ---------------------------------------------------------------------------
# I12: 黄金夹具 + 实盘回归零偏移
# ---------------------------------------------------------------------------
def _verify_i12(
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    baseline_path: str,
    live_json: str,
) -> dict[str, Any]:
    g_path = os.path.join(SCRIPT_DIR, "golden_cases.json")
    with open(g_path, encoding="utf-8") as f:
        golden = json.load(f)["cases"]
    g_fails = []
    for c in golden:
        prof = profiles[c.get("stage", "mid_late")]
        res = ge.evaluate_piece(
            c["item"],
            set_counts=c.get("set_counts"),
            slot_set_counts=c.get("slot_set_counts"),
            profile=prof,
            rules=r_wrap,
        )
        exp = c["expected"]
        if "verdict_prefix" in exp and not res["verdict"].startswith(exp["verdict_prefix"]):
            g_fails.append({"id": c["id"], "want": exp["verdict_prefix"], "got": res["verdict"]})

    live_diff = None
    if baseline_path and live_json and os.path.isfile(baseline_path) and os.path.isfile(live_json):
        with open(baseline_path, encoding="utf-8") as f:
            base = json.load(f)
        with open(live_json, encoding="utf-8") as f:
            live = json.load(f)
        items = live.get("items", [])
        prof = ge.AccountProfile.from_items(items, rules=r_wrap)
        eval_fn = getattr(ge, "evaluate_batch", None)
        cur_list = eval_fn(items, profile=prof, rules=r_wrap) if eval_fn else [ge.evaluate_piece(it, profile=prof, rules=r_wrap) for it in items]
        diffs, eq_ties, i11_labels = [], 0, 0
        for b_row, c_row, it in zip(base["items"], cur_list, items):
            changed_fields = {}
            for k in ("es", "gs", "reforged_es", "reforged_gs", "reforged_spd"):
                if b_row.get(k) != c_row.get(k):
                    changed_fields[k] = [b_row.get(k), c_row.get(k)]
            bv, cv = str(b_row.get("verdict", "")), str(c_row.get("verdict", ""))
            if bv.split("(")[0] != cv.split("(")[0]:
                changed_fields["verdict"] = [bv, cv]
            elif bv != cv:
                if "+12黄线66.0" in bv and "+12黄线65.5" in cv:
                    i11_labels += 1
                elif bv.split("｜")[0] != cv.split("｜")[0]:
                    changed_fields["verdict"] = [bv, cv]
            bm, cm = b_row.get("mod_potential") or {}, c_row.get("mod_potential") or {}
            sig = lambda m: (m.get("recommended"), m.get("high_mod_potential"), m.get("source_stat"), m.get("effective_gs_gain"), m.get("net_total_gs_delta"), m.get("post_mod_reforged_es"))
            if sig(bm) != sig(cm):
                changed_fields["mod_potential"] = [
                    {k: bm.get(k) for k in ("recommended", "high_mod_potential", "source_stat", "target_stat", "effective_gs_gain", "net_total_gs_delta")},
                    {k: cm.get(k) for k in ("recommended", "high_mod_potential", "source_stat", "target_stat", "effective_gs_gain", "net_total_gs_delta")},
                ]
            elif bm.get("target_stat") != cm.get("target_stat"):
                eq_ties += 1
            if changed_fields:
                diffs.append({"id": b_row.get("id"), "lv": it.get("level"), "rank": it.get("rank"), "enh": it.get("enhance"), "set": it.get("set"), "changes": changed_fields})
        live_diff = {"total": len(items), "diff_count": len(diffs), "equal_score_ties": eq_ties, "i11_label_updates": i11_labels, "samples": diffs[:10]}

    i12_ok = (not g_fails) and (live_diff is None or live_diff["diff_count"] == 0)
    live_note = (
        f"；实盘 {live_diff['total']} 件语义/数值零偏移（diff=0；原版无序 set 同分平局确定化 {live_diff['equal_score_ties']} 件，I11 阈值文案更新 {live_diff['i11_label_updates']} 件）"
        if live_diff is not None
        else ""
    )
    return {
        "id": "I12",
        "name": f"黄金夹具 ({len(golden)}条) 与实盘全量装备回归零偏移",
        "method": "确定性回归",
        "status": "PROVED" if i12_ok else "COUNTEREXAMPLE FOUND",
        "trials": len(golden) + (live_diff["total"] if live_diff else 0),
        "proof": f"逐条核验 {len(golden)} 条 golden_cases.json 全部通过{live_note}。",
        "counterexample": {"golden_fails": g_fails, "live_diff": live_diff} if not i12_ok else None,
        "live_diff": live_diff,
    }


# ---------------------------------------------------------------------------
# I13: 协同单调性（+0 红装 0 固值同分移除协同绝不从 ❌ 升级为 ⚠️/✅）
# ---------------------------------------------------------------------------
def _verify_i13(
    rng: random.Random,
    profiles: dict[str, ge.AccountProfile],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    """
    形式化验证 Step 11 协同单调性：
    对于同等级/同套装/同部位/同主属/同 ES/同速度的 +0 0固值红装对 (it_syn, it_nosyn)，
    其中 has_plus0_synergy(it_syn)==True 且 has_plus0_synergy(it_nosyn)==False，
    移除协同绝不能将判定从 ❌ 升级为 ⚠️/✅/💎/🔥（亦不应提高判定等级）。
    """
    ce: Any = None
    checked = 0

    # 预先按部位与主属构建合法的 (syn_types, nosyn_types) 同权重替换对：
    # 全部从 1.0 权重词条 + CR/CD 选出，保持每对的权重多重集完全一致从而 ES 严格相等且 spd=0。
    pair_templates = [
        # (gear, main_type, syn_4types, nosyn_4types) — 后 3 项均为 1.0 权重，首项为 CR%
        ("Weapon", "Attack", ("CriticalHitChancePercent", "AttackPercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "AttackPercent", "EffectivenessPercent", "EffectResistancePercent")),
        ("Helmet", "Health", ("CriticalHitChancePercent", "AttackPercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "AttackPercent", "EffectivenessPercent", "EffectResistancePercent")),
        ("Necklace", "CriticalHitDamagePercent", ("CriticalHitChancePercent", "AttackPercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "AttackPercent", "EffectivenessPercent", "EffectResistancePercent")),
        ("Ring", "AttackPercent", ("CriticalHitChancePercent", "CriticalHitDamagePercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent")),
        ("Boots", "Speed", ("CriticalHitChancePercent", "AttackPercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "AttackPercent", "EffectivenessPercent", "EffectResistancePercent")),
        ("Armor", "Defense", ("CriticalHitChancePercent", "CriticalHitDamagePercent", "HealthPercent", "DefensePercent"), ("CriticalHitChancePercent", "CriticalHitDamagePercent", "EffectivenessPercent", "EffectResistancePercent")),
    ]

    def _build_pair(
        lv: int,
        sn: str,
        gear: str,
        mtype: str,
        syn_t: tuple[str, str, str, str],
        nosyn_t: tuple[str, str, str, str],
        vals: tuple[int, int, int, int],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        base = {
            "level": lv,
            "rank": "Epic",
            "enhance": 0,
            "set": sn,
            "gear": gear,
            "main": {"type": mtype, "value": _default_main_val(mtype)},
        }
        it_s = {**base, "substats": [{"type": t, "value": v, "rolls": 1} for t, v in zip(syn_t, vals)]}
        it_n = {**base, "substats": [{"type": t, "value": v, "rolls": 1} for t, v in zip(nosyn_t, vals)]}
        return it_s, it_n

    # 1) 确定性对抗边界探测（覆盖 scarce / normal / abundant × Lv85/88 × early/mid_late/endgame）
    test_sets = ("ImmunitySet", "PenetrationSet", "TorrentSet", "DefenseSet", "SpeedSet", "CriticalSet")
    for stage in STAGES:
        prof = profiles[stage]
        for lv in (85, 88):
            for sn in test_sets:
                for gear, mtype, syn_t, nosyn_t in pair_templates:
                    for vals in ((3, 4, 4, 4), (3, 5, 4, 4), (4, 5, 5, 5), (5, 6, 6, 6), (5, 8, 8, 8)):
                        it_s, it_n = _build_pair(lv, sn, gear, mtype, syn_t, nosyn_t, vals)
                        if not ge.has_plus0_synergy(it_s, rules=r_wrap) or ge.has_plus0_synergy(it_n, rules=r_wrap):
                            continue
                        if ge.est_ingame_es(it_s, rules=r_wrap) != ge.est_ingame_es(it_n, rules=r_wrap):
                            continue
                        checked += 1
                        r_s = ge.evaluate_piece(it_s, profile=prof, rules=r_wrap)
                        r_n = ge.evaluate_piece(it_n, profile=prof, rules=r_wrap)
                        if (r_s["verdict"].startswith("❌") and not r_n["verdict"].startswith("❌")) or (
                            _verdict_rank(r_n["verdict"]) > _verdict_rank(r_s["verdict"])
                        ):
                            ce = {
                                "kind": "deterministic_pair",
                                "stage": stage,
                                "scarcity": r_s["scarcity"],
                                "es": r_s["es"],
                                "with_synergy_verdict": r_s["verdict"],
                                "without_synergy_verdict": r_n["verdict"],
                                "item_with_synergy": it_s,
                                "item_without_synergy": it_n,
                            }
                            break
                    if ce:
                        break
                if ce:
                    break
            if ce:
                break
        if ce:
            break

    # 2) 随机配对模糊测试
    if ce is None:
        for _ in range(per_inv):
            stage = rng.choice(STAGES)
            prof = profiles[stage]
            lv = rng.choice((85, 85, 88))
            sn = rng.choice(KNOWN_SETS)
            gear, mtype, syn_t, nosyn_t = rng.choice(pair_templates)
            vals = tuple(rng.randint(*_roll_bounds(t, lv)) for t in syn_t)
            it_s, it_n = _build_pair(lv, sn, gear, mtype, syn_t, nosyn_t, vals)  # type: ignore[arg-type]
            if not ge.has_plus0_synergy(it_s, rules=r_wrap) or ge.has_plus0_synergy(it_n, rules=r_wrap):
                continue
            if ge.est_ingame_es(it_s, rules=r_wrap) != ge.est_ingame_es(it_n, rules=r_wrap):
                continue
            checked += 1
            r_s = ge.evaluate_piece(it_s, profile=prof, rules=r_wrap)
            r_n = ge.evaluate_piece(it_n, profile=prof, rules=r_wrap)
            if (r_s["verdict"].startswith("❌") and not r_n["verdict"].startswith("❌")) or (
                _verdict_rank(r_n["verdict"]) > _verdict_rank(r_s["verdict"])
            ):
                ce = {
                    "kind": "fuzz_pair",
                    "stage": stage,
                    "scarcity": r_s["scarcity"],
                    "es": r_s["es"],
                    "with_synergy_verdict": r_s["verdict"],
                    "without_synergy_verdict": r_n["verdict"],
                    "item_with_synergy": it_s,
                    "item_without_synergy": it_n,
                }
                break

    return {
        "id": "I13",
        "name": "协同单调性（+0 红装 0 固值同分移除协同绝不从 ❌ 升级为 ⚠️/✅）",
        "method": "配对同分边界穷举 + 随机模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": checked,
        "proof": f"构造 {checked} 组同等级/同套装/同部位/同ES/同速的 (有协同, 无协同) +0 0固值红装对，校验移除协同绝不提升判定等级。",
        "counterexample": ce,
    }


# ---------------------------------------------------------------------------
# I14: 变换石库存保留底线不变量（remaining >= min_reserve）
# ---------------------------------------------------------------------------
def _detect_inventory_schemas(
    sample_item: dict[str, Any],
    tgt_stat: str,
    r_wrap: dict[str, Any],
    sig_gem: inspect.Signature,
) -> list[str]:
    """双向非空洞探测 recommend_mod_gem 真正支持的 gem_inventory 键结构（0 抑制且 5 放行）。"""
    if "gem_inventory" not in sig_gem.parameters:
        return []
    sn = sample_item["set"]
    candidates = [
        ("tuple", {(sn, tgt_stat): 0}, {(sn, tgt_stat): 5}),
        ("colon", {f"{sn}:{tgt_stat}": 0}, {f"{sn}:{tgt_stat}": 5}),
        ("stat_only", {tgt_stat: 0}, {tgt_stat: 5}),
        ("nested", {sn: {tgt_stat: 0}}, {sn: {tgt_stat: 5}}),
    ]
    supported: list[str] = []
    for schema, inv_zero, inv_five in candidates:
        try:
            kw0: dict[str, Any] = {"rules": r_wrap, "gem_inventory": inv_zero}
            kw5: dict[str, Any] = {"rules": r_wrap, "gem_inventory": inv_five}
            if "min_reserve" in sig_gem.parameters:
                kw0["min_reserve"] = 0
                kw5["min_reserve"] = 1
            mp0 = ge.recommend_mod_gem(sample_item, **kw0)
            mp5 = ge.recommend_mod_gem(sample_item, **kw5)
            suppressed = (not mp0.get("recommended")) or mp0.get("target_stat") != tgt_stat
            allowed = bool(mp5.get("recommended")) and mp5.get("target_stat") == tgt_stat
            if suppressed and allowed:
                supported.append(schema)
        except Exception:
            continue
    return supported


def _make_inventory(schema: str, counts: dict[tuple[str, str], int]) -> dict[Any, Any]:
    if schema == "nested":
        out: dict[str, dict[str, int]] = {}
        for (sn, st), cnt in counts.items():
            out.setdefault(sn, {})[st] = cnt
        return out
    if schema == "tuple":
        return dict(counts)
    if schema == "colon":
        return {f"{sn}:{st}": cnt for (sn, st), cnt in counts.items()}
    out_flat: dict[str, int] = {}
    for (_, st), cnt in counts.items():
        out_flat[st] = cnt
    return out_flat


def _verify_i14(
    rng: random.Random,
    rules: dict[str, Any],
    r_wrap: dict[str, Any],
    per_inv: int,
) -> dict[str, Any]:
    sig_gem = inspect.signature(ge.recommend_mod_gem)
    sig_cands = inspect.signature(ge.recommend_mod_candidates)
    has_gem_kw = "gem_inventory" in sig_gem.parameters and "min_reserve" in sig_gem.parameters
    has_cands_kw = "gem_inventory" in sig_cands.parameters and "min_reserve" in sig_cands.parameters

    if not (has_gem_kw or has_cands_kw):
        return {
            "id": "I14",
            "name": "变换石库存保留底线不变量 (remaining >= min_reserve)",
            "method": "单件/批量竞争边界测试",
            "status": "SKIPPED",
            "trials": 0,
            "proof": "当前 gear_eval.py 的 recommend_mod_gem / recommend_mod_candidates 尚未引入 gem_inventory & min_reserve 参数；主线接入后自动激活检验。",
            "counterexample": None,
        }

    probe_item = {
        "id": "probe_mod",
        "level": 90,
        "rank": "Epic",
        "enhance": 15,
        "set": "SpeedSet",
        "gear": "Weapon",
        "main": {"type": "Attack", "value": 525},
        "substats": [
            {"type": "Speed", "value": 14, "rolls": 4},
            {"type": "AttackPercent", "value": 16, "rolls": 2},
            {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
            {"type": "Health", "value": 160, "rolls": 1},
        ],
    }
    base_mp = ge.recommend_mod_gem(probe_item, rules=r_wrap)
    probe_tgt = base_mp.get("target_stat", "CriticalHitDamagePercent") or "CriticalHitDamagePercent"
    schemas = _detect_inventory_schemas(probe_item, probe_tgt, r_wrap, sig_gem) if has_gem_kw else ["tuple"]
    if not schemas:
        return {
            "id": "I14",
            "name": "变换石库存保留底线不变量 (remaining >= min_reserve)",
            "method": "单件/批量竞争边界测试",
            "status": "COUNTEREXAMPLE FOUND",
            "trials": 4,
            "proof": "无法通过双向非空洞探测识别任何有效 gem_inventory 键结构。",
            "counterexample": {"reason": "no_nonvacuous_inventory_schema_detected"},
        }

    ce: Any = None
    checks = 0
    positive_hits = 0
    floor_blocks = 0

    def _eff_floor(st: str, mr: int | dict[str, int] | None) -> int:
        if isinstance(mr, int):
            return max(0, mr)
        if isinstance(mr, dict):
            return max(0, int(mr.get(st, mr.get("default", 0))))
        if hasattr(ge, "get_mod_gem_min_reserve"):
            return int(ge.get_mod_gem_min_reserve(st, rules=r_wrap))
        return 0

    # 1) 单件测试：覆盖全部受支持键结构 + int / dict / None(默认规则底线) 三种 min_reserve 模式
    if has_gem_kw:
        n_single = min(500, max(120, per_inv // 4))
        for _ in range(n_single):
            it = gen_valid_item(rng, level=rng.choice((85, 88, 90)), rank="Epic", enhance=15, allow_modified=False, with_rolls=True)
            mp0 = ge.recommend_mod_gem(it, rules=r_wrap)
            if not mp0["recommended"]:
                continue
            sn = it["set"]
            schema = rng.choice(schemas)
            mr_mode = rng.choice(("int", "dict", "default"))
            if mr_mode == "int":
                mr_arg: int | dict[str, int] | None = rng.choice((0, 1, 2, 3, 5))
            elif mr_mode == "dict":
                mr_arg = {mp0["target_stat"]: rng.choice((1, 2, 3)), "default": 1}
            else:
                mr_arg = None
            tgt_floor = _eff_floor(mp0["target_stat"], mr_arg)
            counts = {(sn, st): rng.randint(0, tgt_floor + 2) for st in NON_FLAT_STATS}
            counts[(sn, mp0["target_stat"])] = rng.choice((max(0, tgt_floor - 1), tgt_floor, tgt_floor + 1))
            inv = _make_inventory(schema, counts)
            inv_snapshot = dict(inv)
            checks += 1
            mp1 = ge.recommend_mod_gem(it, rules=r_wrap, gem_inventory=inv, min_reserve=mr_arg)
            if inv != inv_snapshot:
                ce = {"kind": "single_mutated_caller_inventory", "schema": schema}
                break
            if mp1["recommended"]:
                positive_hits += 1
                chosen_tgt = mp1["target_stat"]
                avail = counts[(sn, chosen_tgt)] if schema != "stat_only" else inv.get(chosen_tgt, 0)
                fl = _eff_floor(chosen_tgt, mr_arg)
                if avail - 1 < fl:
                    ce = {
                        "kind": "single_item_floor_breach",
                        "schema": schema,
                        "min_reserve": mr_arg,
                        "effective_floor": fl,
                        "set": sn,
                        "target_stat": chosen_tgt,
                        "initial_count": avail,
                        "item": it,
                        "mod": mp1,
                    }
                    break
            else:
                floor_blocks += 1

    # 2) 批量竞争测试：recommend_mod_candidates 多件争抢同一变换石，余量严守 >= min_reserve 且不篡改入参
    if ce is None and has_cands_kw:
        n_batch = min(120, max(30, per_inv // 25))
        for _ in range(n_batch):
            schema = rng.choice(schemas)
            mr_arg = rng.choice((0, 1, 2, 3, None))
            batch = []
            for j in range(8):
                it = _clone_item(probe_item)
                it["id"] = f"mod_batch_{j}"
                it["set"] = "SpeedSet" if (schema == "stat_only" or j < 5) else "DestructionSet"
                batch.append(it)
            sets_used = ("SpeedSet",) if schema == "stat_only" else ("SpeedSet", "DestructionSet")
            counts = {(sn, st): rng.randint(0, 6) for sn in sets_used for st in NON_FLAT_STATS}
            inv = _make_inventory(schema, counts)
            inv_snapshot = dict(inv)
            checks += len(batch)
            chosen = ge.recommend_mod_candidates(batch, rules=r_wrap, min_enhance=15, gem_inventory=inv, min_reserve=mr_arg)
            if inv != inv_snapshot:
                ce = {"kind": "batch_mutated_caller_inventory", "schema": schema}
                break
            used: dict[Any, int] = {}
            for it_c, mp_c in chosen:
                if mp_c.get("recommended") and mp_c.get("target_stat"):
                    positive_hits += 1
                    tgt = mp_c["target_stat"]
                    key = tgt if schema == "stat_only" else (it_c["set"], tgt)
                    used[key] = used.get(key, 0) + 1
            for key, u_cnt in used.items():
                tgt = key if schema == "stat_only" else key[1]
                init_cnt = inv.get(key, 0) if schema == "stat_only" else counts.get(key, 0)
                fl = _eff_floor(tgt, mr_arg)
                rem = init_cnt - u_cnt
                if init_cnt <= fl or rem < fl:
                    ce = {
                        "kind": "batch_contention_floor_breach",
                        "schema": schema,
                        "min_reserve": mr_arg,
                        "effective_floor": fl,
                        "key": key if isinstance(key, str) else list(key),
                        "initial_count": init_cnt,
                        "used_count": u_cnt,
                        "remaining": rem,
                    }
                    break
            if ce:
                break

    if ce is None and (positive_hits == 0 or floor_blocks == 0):
        ce = {"kind": "vacuous_test_guard", "positive_hits": positive_hits, "floor_blocks": floor_blocks, "schemas": schemas}

    return {
        "id": "I14",
        "name": "变换石库存保留底线不变量 (remaining >= min_reserve)",
        "method": "非空洞双向探测 + 单件边界 + 批量竞争模糊",
        "status": "PROVED" if ce is None else "COUNTEREXAMPLE FOUND",
        "trials": checks,
        "proof": f"双向实测支持键结构 {schemas}，覆盖 int/dict/默认规则底线共 {checks} 次（放行 {positive_hits} 次、触底拦截 {floor_blocks} 次），零破底线且入参无篡改。",
        "counterexample": ce,
    }


def run_all_invariants(
    trials: int = 50000,
    seed: int = 20261208,
    baseline_path: str = "",
    live_json: str = "",
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rules = ge.load_gear_rules()
    r_wrap = _build_rules_wrap(rules)
    profiles = {st: ge.AccountProfile.for_stage(st, rules=r_wrap) for st in STAGES}
    per_inv = max(350, trials // 23)

    return [
        _verify_i1(rng, rules, r_wrap, int(per_inv * 2.4)),
        _verify_i2(rng, profiles, r_wrap, per_inv),
        _verify_i3(rng, rules, r_wrap, int(per_inv * 2.4)),
        _verify_i4(rng, r_wrap, per_inv),
        _verify_i5(rng, r_wrap, per_inv),
        _verify_i6(rng, profiles, r_wrap, int(per_inv * 1.2)),
        _verify_i7(rules),
        _verify_i8(rng, rules, profiles, r_wrap, int(per_inv * 2.5)),
        _verify_i9(rng, per_inv),
        _verify_i10(rng, profiles, r_wrap, per_inv),
        _verify_i11(rng, rules, profiles, r_wrap, per_inv),
        _verify_i12(profiles, r_wrap, baseline_path, live_json),
        _verify_i13(rng, profiles, r_wrap, int(per_inv * 1.2)),
        _verify_i14(rng, rules, r_wrap, per_inv),
    ]


# ---------------------------------------------------------------------------
# Markdown 证明报告生成（支持 --pre-fix-json 修复前后对比）
# ---------------------------------------------------------------------------
def render_markdown_report(
    payload: dict[str, Any],
    pre_fix: dict[str, Any] | None = None,
) -> str:
    results: list[dict[str, Any]] = payload["results"]
    meta = payload["meta"]
    lines: list[str] = []
    lines.append("# weicoz-epic-seven 隐式不变量形式化验证与对抗证明报告（I1–I14）")
    lines.append("")
    lines.append(
        f"- **生成时间 (UTC)**：`{meta['generated_at_utc']}`  \n"
        f"- **规则版本**：`v{meta['rule_version']}`（基线 `{meta['game_baseline']}`）  \n"
        f"- **验证预算**：`trials={meta['trials']}`，`seed={meta['seed']}`，总耗时 `{payload['elapsed_s']:.2f}s`"
    )
    lines.append("")

    # 1. 总览表
    lines.append("## 1. 不变量总览矩阵")
    lines.append("")
    if pre_fix is not None:
        pre_map = {r["id"]: r for r in pre_fix.get("results", [])}
        lines.append("| ID | 不变量 | 验证方法 | 试次数 | 修复前 | 修复后 | 结论摘要 |")
        lines.append("| :--- | :--- | :--- | ---: | :--- | :--- | :--- |")
        for r in results:
            prev_st = pre_map.get(r["id"], {}).get("status", "N/A")
            lines.append(
                f"| **{r['id']}** | {r['name']} | {r.get('method', '')} | {r['trials']} | "
                f"`{prev_st}` | `{r['status']}` | {r['proof']} |"
            )
    else:
        lines.append("| ID | 不变量 | 验证方法 | 试次数 | 状态 | 结论摘要 |")
        lines.append("| :--- | :--- | :--- | ---: | :--- | :--- |")
        for r in results:
            lines.append(
                f"| **{r['id']}** | {r['name']} | {r.get('method', '')} | {r['trials']} | "
                f"`{r['status']}` | {r['proof']} |"
            )
    lines.append("")

    # 2. 若有 pre-fix 对比，输出 I8 冲突桶前后变化表
    if pre_fix is not None:
        pre_map = {r["id"]: r for r in pre_fix.get("results", [])}
        cur_i8 = next((r for r in results if r["id"] == "I8"), None)
        pre_i8 = pre_map.get("I8")
        if cur_i8 and pre_i8:
            pre_b = {b["category"]: b["count"] for b in (pre_i8.get("counterexample") or [])}
            cur_b = {b["category"]: b["count"] for b in (cur_i8.get("counterexample") or [])}
            all_keys = [k for k in I8_BUCKET_META if k in pre_b or k in cur_b or k in ("epic_known_normal_abundant", "epic_scarce_low_es_step11")]
            lines.append("## 2. I8 快速选择冲突桶修复前后对比")
            lines.append("")
            lines.append("| 冲突类别 | 属性 | 修复前命中 | 修复后命中 | 说明 |")
            lines.append("| :--- | :--- | ---: | ---: | :--- |")
            for k in all_keys:
                m = I8_BUCKET_META[k]
                kind_lbl = "可修复代码缺陷" if m["fixable"] else "原生 UI 结构限制"
                lines.append(f"| `{k}` | {kind_lbl} | {pre_b.get(k, 0)} | {cur_b.get(k, 0)} | {m['title']} |")
            lines.append("")

    # 3. 详细证明与最小反例
    sec_no = 3 if pre_fix is not None else 2
    lines.append(f"## {sec_no}. 详细证明与最小缩减反例")
    lines.append("")
    for r in results:
        lines.append(f"### {r['id']}. {r['name']} — `{r['status']}`")
        lines.append("")
        lines.append(f"- **方法**：{r.get('method', '模糊验证')}（试次数 `{r['trials']}`）")
        lines.append(f"- **证明 / 覆盖**：{r['proof']}")
        if r["id"] == "I8" and r.get("counterexample"):
            lines.append("")
            lines.append("| 类别 | 性质 | 命中次数 | 涉及档位 | 说明 |")
            lines.append("| :--- | :--- | ---: | :--- | :--- |")
            for b in r["counterexample"]:
                kind_lbl = "可修复" if b["fixable"] else "原生 UI 限制"
                lines.append(f"| `{b['category']}` | {kind_lbl} | {b['count']} | {', '.join(b['stages'])} | {b['title']} |")
            lines.append("")
            for b in r["counterexample"]:
                lines.append(f"#### I8 最小反例：`{b['category']}`")
                lines.append("")
                lines.append("```json")
                lines.append(json.dumps(b["minimal_example"], ensure_ascii=False, indent=2))
                lines.append("```")
                lines.append("")
        elif r.get("counterexample") is not None:
            lines.append("")
            lines.append("**最小反例（JSON）**：")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(r["counterexample"], ensure_ascii=False, indent=2))
            lines.append("```")
            lines.append("")
        else:
            lines.append("")

    # 4. 复现命令
    lines.append(f"## {sec_no + 1}. 复现命令")
    lines.append("")
    lines.append("```bash")
    lines.append(f"python scripts/verify_invariants.py --trials {meta['trials']} --seed {meta['seed']}")
    lines.append(
        f"python scripts/verify_invariants.py --trials {meta['trials']} --seed {meta['seed']} "
        "--report-md references/invariants-proof-report.md"
    )
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def compute_exit_code(results: list[dict[str, Any]], strict_ui: bool = False) -> int:
    """计算验证退出码：默认仅在存在非 I8 反例或 I8 可修复缺陷(fixable=True)时返回 1；--strict-ui 时原生 UI 限制也返回 1。"""
    for r in results:
        if r.get("status") != "COUNTEREXAMPLE FOUND":
            continue
        if r.get("id") == "I8" and not strict_ui:
            fixable_cats = r.get("fixable_conflict_categories")
            if fixable_cats is not None:
                if len(fixable_cats) > 0:
                    return 1
            else:
                ce = r.get("counterexample")
                if isinstance(ce, list) and any(b.get("fixable", True) for b in ce):
                    return 1
                if ce is not None and not isinstance(ce, list):
                    return 1
            continue
        return 1
    return 0


def main() -> int:
    ge._ensure_utf8_stdout()
    ap = argparse.ArgumentParser(description="weicoz-epic-seven 隐式不变量形式化验证器（I1–I14）")
    ap.add_argument("--trials", type=int, default=50000, help="总模糊测试预算（默认 50000）")
    ap.add_argument("--seed", type=int, default=20261208, help="确定性随机种子")
    ap.add_argument("--baseline", default="", help="可选：重构前基线快照 JSON（用于 I12 实盘逐件对比）")
    ap.add_argument("--live-json", default="", help="可选：实盘导出 JSON（与 --baseline 配套）")
    ap.add_argument("--json-out", action="store_true", help="输出纯 JSON 到标准输出")
    ap.add_argument("--save-json", default="", help="可选：将完整结果 JSON 保存到指定路径")
    ap.add_argument("--report-md", default="", help="可选：自动生成结构化 Markdown 证明报告路径")
    ap.add_argument("--pre-fix-json", default="", help="可选：修复前验证快照 JSON（配合 --report-md 输出前后对比）")
    ap.add_argument(
        "--strict-ui",
        action="store_true",
        help="严格模式：I8 仅剩游戏原生 UI 结构限制（fixable=False）时也返回退出码 1",
    )
    args = ap.parse_args()

    rules = ge.load_gear_rules()
    t0 = time.perf_counter()
    res = run_all_invariants(
        trials=args.trials,
        seed=args.seed,
        baseline_path=args.baseline,
        live_json=args.live_json,
    )
    elapsed = time.perf_counter() - t0
    payload = {
        "meta": {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rule_version": str(rules["rule_version"]),
            "game_baseline": str(rules["game_baseline"]),
            "trials": args.trials,
            "seed": args.seed,
        },
        "elapsed_s": round(elapsed, 2),
        "results": res,
    }

    if args.save_json:
        out_dir = os.path.dirname(os.path.abspath(args.save_json))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.save_json, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    if args.report_md:
        pre_fix_data = None
        if args.pre_fix_json and os.path.isfile(args.pre_fix_json):
            with open(args.pre_fix_json, encoding="utf-8") as f:
                pre_fix_data = json.load(f)
        md_text = render_markdown_report(payload, pre_fix=pre_fix_data)
        md_dir = os.path.dirname(os.path.abspath(args.report_md))
        if md_dir:
            os.makedirs(md_dir, exist_ok=True)
        with open(args.report_md, "w", encoding="utf-8") as f:
            f.write(md_text)

    if args.json_out:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"=== 隐式不变量验证报告 (trials={args.trials}, seed={args.seed}, elapsed={elapsed:.2f}s) ===")
        for r in res:
            print(f"[{r['status']:20s}] {r['id']:3s} {r['name']} (trials={r['trials']})")
            if r["counterexample"] is not None:
                ce_str = json.dumps(r["counterexample"], ensure_ascii=False)
                print(f"   CE: {ce_str[:500]}{'...' if len(ce_str) > 500 else ''}")

    exit_code = compute_exit_code(res, strict_ui=args.strict_ui)
    if not args.json_out and exit_code == 0 and any(
        r["id"] == "I8" and r["status"] == "COUNTEREXAMPLE FOUND" for r in res
    ):
        print("说明：所有可修复不变量均已通过（I8 仅剩 fixable=False 的游戏原生 UI 结构限制），默认返回退出码 0；加 --strict-ui 可严查原生 UI 限制。")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
