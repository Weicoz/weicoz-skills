#!/usr/bin/env python3
"""
weicoz-epic-seven 纯标准库属性基测试套件（Property-Based Testing, 18 条历史缺陷不变量）。

特性：
- 零第三方依赖（仅 Python 标准库 unittest / random / json / copy / tempfile）；
- 内置确定性随机生成器（random.Random(seed)）与最小反例缩减器（shrink_item / shrink_case / forall）；
- 默认每条属性 350 组随机用例（可通过环境变量 E7_PBT_TRIALS 与 E7_PBT_SEED 覆盖），整套耗时 < 3 秒；
- 符合 unittest discover 规范，自动被 `python -m unittest discover -s skills/weicoz-epic-seven/scripts -p "test_*.py"` 发现执行。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import types
import unittest
from typing import Any, Callable
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import capture_pktmon as cp
import gear_eval as ge
import unified_driver as ud


DEFAULT_TRIALS = max(1, int(os.environ.get("E7_PBT_TRIALS", "350")))
DEFAULT_SEED = int(os.environ.get("E7_PBT_SEED", "20261208"))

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
PERCENT_STATS = (
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "CriticalHitChancePercent",
    "CriticalHitDamagePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
)
PCT_MAIN_ONLY = (
    "AttackPercent",
    "HealthPercent",
    "DefensePercent",
    "EffectivenessPercent",
    "EffectResistancePercent",
)
FLAT_STATS = ("Attack", "Health", "Defense")
SLOT_MAINS: dict[str, tuple[str, ...]] = {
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
SLOT_FORBIDDEN: dict[str, set[str]] = {
    "Weapon": {"Defense", "DefensePercent"},
    "Armor": {"Attack", "AttackPercent"},
}
NON_BOOTS_SLOTS = ("Weapon", "Helmet", "Armor", "Necklace", "Ring")
STAGES = ("early", "mid_late", "endgame")
ENHANCES = (0, 3, 6, 9, 12, 15)
KNOWN_SETS = tuple(ge.SET_ZH.keys())
_DEFAULT_SCARCE_SETS = set(ge.load_gear_rules()["sets"]["default_scarce"])
NON_SCARCE_SETS = tuple(s for s in KNOWN_SETS if s not in _DEFAULT_SCARCE_SETS)
GAVELEETS_NAMES = (
    "Gaveleet's Greatsword",
    "Gaveleet's Helm",
    "Gaveleet's Armor",
    "Gaveleet's Necklace",
    "Gaveleet's Ring",
    "Gaveleet's Boots",
)
_PNG_HEADER = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def _rand_stat_val(rng: random.Random, stype: str, rolls: int, lv: int) -> int:
    hi_88 = lv >= 88
    bounds = {
        "AttackPercent": (4, 9 if hi_88 else 8),
        "HealthPercent": (4, 9 if hi_88 else 8),
        "DefensePercent": (4, 9 if hi_88 else 8),
        "EffectivenessPercent": (4, 9 if hi_88 else 8),
        "EffectResistancePercent": (4, 9 if hi_88 else 8),
        "CriticalHitChancePercent": (3, 6 if hi_88 else 5),
        "CriticalHitDamagePercent": (4, 8 if hi_88 else 7),
        "Speed": (2, 5 if hi_88 else 4),
        "Attack": (30, 50 if hi_88 else 47),
        "Health": (150, 230 if hi_88 else 210),
        "Defense": (25, 38 if hi_88 else 35),
    }
    lo, hi = bounds[stype]
    return sum(rng.randint(lo, hi) for _ in range(max(1, rolls)))


def _default_main_val(mtype: str, lv: int = 85, enh: int = 15) -> int:
    if mtype == "Speed":
        return 45 if lv >= 90 else (40 if enh >= 15 else 8 + enh * 2)
    if "Percent" in mtype:
        return 65 if enh >= 15 else 12 + enh * 3
    return 525 if enh >= 15 else 100 + enh * 25


def gen_valid_item(
    rng: random.Random,
    *,
    level: int | None = None,
    rank: str | None = None,
    enhance: int | None = None,
    gear: str | None = None,
    set_name: str | None = None,
    main_type: str | None = None,
    require_stats: tuple[str, ...] = (),
    exclude_stats: set[str] | None = None,
    allow_modified: bool = True,
    with_rolls: bool | None = None,
    lock_mode: str = "random",
    item_id: str | None = None,
) -> dict[str, Any]:
    lv = level if level is not None else rng.choice((70, 78, 84, 85, 85, 85, 88, 90))
    rk = rank if rank is not None else rng.choice(("Epic", "Epic", "Heroic", "Heroic", "Rare"))
    enh = enhance if enhance is not None else rng.choice(ENHANCES)
    gr = gear if gear is not None else rng.choice(ge.ALL_SLOTS)
    sn = set_name if set_name is not None else rng.choice(KNOWN_SETS)
    mtype = main_type if main_type is not None else rng.choice(SLOT_MAINS[gr])
    mval = _default_main_val(mtype, lv, enh)

    forb = SLOT_FORBIDDEN.get(gr, set()) | (exclude_stats or set())
    pool = [st for st in ALL_STATS if st != mtype and st not in forb]
    sub_cnt = 4 if (rk == "Epic" or enh >= 12) else (3 if rk == "Heroic" else rng.randint(1, 3))
    sub_cnt = min(sub_cnt, len(pool))

    chosen: list[str] = []
    for req in require_stats:
        if req in pool and req not in chosen and len(chosen) < sub_cnt:
            chosen.append(req)
    rem = [st for st in pool if st not in chosen]
    if len(chosen) < sub_cnt:
        chosen.extend(rng.sample(rem, sub_cnt - len(chosen)))
    rng.shuffle(chosen)

    extra_rolls = enh // 3 if rk == "Epic" else max(0, (enh // 3) - (1 if enh >= 12 else 0))
    roll_counts = [1] * len(chosen)
    for _ in range(extra_rolls):
        if roll_counts:
            roll_counts[rng.randrange(len(roll_counts))] += 1

    use_rolls = (rng.random() < 0.7) if with_rolls is None else with_rolls
    subs: list[dict[str, Any]] = []
    mod_idx = rng.randrange(len(chosen)) if (allow_modified and chosen and enh >= 15 and rng.random() < 0.25) else -1
    for i, (st, rc) in enumerate(zip(chosen, roll_counts)):
        sub: dict[str, Any] = {"type": st, "value": _rand_stat_val(rng, st, rc, lv)}
        if use_rolls:
            sub["rolls"] = rc
        if i == mod_idx:
            sub["modified"] = True
        subs.append(sub)

    it: dict[str, Any] = {
        "id": item_id or f"pbt_{rng.randrange(10**9)}",
        "level": lv,
        "rank": rk,
        "enhance": enh,
        "set": sn,
        "gear": gr,
        "main": {"type": mtype, "value": mval},
        "substats": subs,
    }
    if lock_mode == "random":
        r = rng.random()
        if r < 0.1:
            it["locked"] = True
        elif r < 0.2:
            it["l"] = True
    elif lock_mode == "locked":
        it["locked"] = True
    elif lock_mode == "l":
        it["l"] = True
    return it


# ---------------------------------------------------------------------------
# 确定性最小反例缩减器与 forall 属性测试驱动器
# ---------------------------------------------------------------------------

def _is_item_dict(obj: Any) -> bool:
    return isinstance(obj, dict) and "substats" in obj and "main" in obj and "gear" in obj


def shrink_item(item: dict[str, Any], fails: Callable[[dict[str, Any]], bool], max_steps: int = 80) -> dict[str, Any]:
    """确定性单件装备反例缩减器：优先删除冗余标记，再将词条数值与跳数向最小正整数收敛。"""
    cur = copy.deepcopy(item)
    steps = 0
    changed = True
    while changed and steps < max_steps:
        changed = False
        for opt_key in ("locked", "l", "name", "reforgeable"):
            if opt_key in cur and steps < max_steps:
                cand = copy.deepcopy(cur)
                del cand[opt_key]
                steps += 1
                if fails(cand):
                    cur = cand
                    changed = True
        for i, s in enumerate(cur.get("substats", [])):
            if steps >= max_steps:
                break
            val = s.get("value", 0)
            if isinstance(val, (int, float)) and val > 1:
                iv = int(val)
                for target in (1, max(1, iv // 2), iv - 1):
                    if target < iv and steps < max_steps:
                        cand = copy.deepcopy(cur)
                        cand["substats"][i]["value"] = target
                        steps += 1
                        if fails(cand):
                            cur = cand
                            changed = True
                            break
            rolls = s.get("rolls")
            if isinstance(rolls, int) and rolls > 1 and steps < max_steps:
                for target_r in (1, rolls - 1):
                    if target_r < rolls and steps < max_steps:
                        cand = copy.deepcopy(cur)
                        cand["substats"][i]["rolls"] = target_r
                        steps += 1
                        if fails(cand):
                            cur = cand
                            changed = True
                            break
            if s.get("modified") and steps < max_steps:
                cand = copy.deepcopy(cur)
                del cand["substats"][i]["modified"]
                steps += 1
                if fails(cand):
                    cur = cand
                    changed = True
    return cur


def shrink_case(case: Any, fails: Callable[[Any], bool], max_steps: int = 80) -> Any:
    """通用反例缩减器：自动识别装备字典、含 item/items 的上下文字典、列表与整数。"""
    if _is_item_dict(case):
        return shrink_item(case, fails, max_steps=max_steps)

    if isinstance(case, dict):
        cur = copy.deepcopy(case)
        if "item" in cur and _is_item_dict(cur["item"]):
            def _sub_fails(sub_it: dict[str, Any]) -> bool:
                cand = copy.deepcopy(cur)
                cand["item"] = sub_it
                return fails(cand)
            cur["item"] = shrink_item(cur["item"], _sub_fails, max_steps=max_steps)
        if "items" in cur and isinstance(cur["items"], list) and len(cur["items"]) > 1:
            changed = True
            steps = 0
            while changed and len(cur["items"]) > 1 and steps < max_steps:
                changed = False
                for idx in range(len(cur["items"]) - 1, -1, -1):
                    cand = copy.deepcopy(cur)
                    cand["items"].pop(idx)
                    steps += 1
                    if fails(cand):
                        cur = cand
                        changed = True
                        break
            for idx in range(len(cur["items"])):
                if _is_item_dict(cur["items"][idx]):
                    def _elem_fails(sub_it: dict[str, Any], _i: int = idx) -> bool:
                        cand = copy.deepcopy(cur)
                        cand["items"][_i] = sub_it
                        return fails(cand)
                    cur["items"][idx] = shrink_item(cur["items"][idx], _elem_fails, max_steps=max_steps // 2)
        return cur

    if isinstance(case, list) and len(case) > 1:
        cur_list = copy.deepcopy(case)
        steps = 0
        changed = True
        while changed and len(cur_list) > 1 and steps < max_steps:
            changed = False
            for idx in range(len(cur_list) - 1, -1, -1):
                cand = cur_list[:idx] + cur_list[idx + 1:]
                steps += 1
                if fails(cand):
                    cur_list = cand
                    changed = True
                    break
        return cur_list

    return case


def _eval_prop(prop_fn: Callable[[Any], Any], case: Any) -> tuple[bool, str]:
    try:
        res = prop_fn(case)
    except AssertionError as exc:
        return False, str(exc) or "AssertionError"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], bool):
        return res[0], str(res[1])
    if res is False:
        return False, "property returned False"
    return True, ""


def forall(
    prop_name: str,
    gen_fn: Callable[[random.Random, int], Any],
    prop_fn: Callable[[Any], Any],
    *,
    trials: int = DEFAULT_TRIALS,
    seed: int = DEFAULT_SEED,
    shrink_fn: Callable[[Any, Callable[[Any], bool]], Any] | None = None,
) -> None:
    """运行确定性随机属性测试；命中反例时自动缩减并输出最小反例 JSON。"""
    rng = random.Random(seed)
    for idx in range(trials):
        case = gen_fn(rng, idx)
        ok, reason = _eval_prop(prop_fn, case)
        if not ok:
            def _fails(cand: Any) -> bool:
                c_ok, _ = _eval_prop(prop_fn, cand)
                return not c_ok

            shrinker = shrink_fn if shrink_fn is not None else shrink_case
            shrunk = shrinker(case, _fails)
            _, shrunk_reason = _eval_prop(prop_fn, shrunk)
            ce_json = json.dumps(shrunk, ensure_ascii=False, indent=2, default=str)
            raise AssertionError(
                f"[PBT FAILED] {prop_name} (trial={idx + 1}/{trials}, seed={seed})\n"
                f"Reason: {shrunk_reason or reason}\n"
                f"Minimal counterexample (JSON):\n{ce_json}"
            )


# ---------------------------------------------------------------------------
# 缩减器框架自检
# ---------------------------------------------------------------------------

class TestPropertyFramework(unittest.TestCase):
    def test_shrink_item_and_forall_minimal_counterexample(self) -> None:
        raw = {
            "id": "demo",
            "level": 85,
            "rank": "Epic",
            "enhance": 15,
            "set": "SpeedSet",
            "gear": "Weapon",
            "locked": True,
            "name": "ExtraName",
            "main": {"type": "Attack", "value": 525},
            "substats": [
                {"type": "Speed", "value": 18, "rolls": 4, "modified": True},
                {"type": "AttackPercent", "value": 24, "rolls": 3},
            ],
        }
        shrunk = shrink_item(raw, lambda it: ge.spd_sub(it) >= 5)
        self.assertNotIn("locked", shrunk)
        self.assertNotIn("name", shrunk)
        self.assertEqual(shrunk["substats"][0]["value"], 5)
        self.assertEqual(shrunk["substats"][0]["rolls"], 1)
        self.assertNotIn("modified", shrunk["substats"][0])
        self.assertEqual(shrunk["substats"][1]["value"], 1)

        with self.assertRaises(AssertionError) as ctx:
            forall(
                "synthetic_shrink_demo",
                lambda r, _: copy.deepcopy(raw),
                lambda it: (ge.spd_sub(it) < 5, "speed reached 5"),
                trials=5,
                seed=42,
            )
        msg = str(ctx.exception)
        self.assertIn("Minimal counterexample (JSON):", msg)
        self.assertIn('"value": 5', msg)


# ---------------------------------------------------------------------------
# 18 条历史缺陷属性基测试（test_prop_01 .. test_prop_18）
# ---------------------------------------------------------------------------

class TestEpicSevenProperties(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_rules = ge.load_gear_rules()
        cls.bundle = ge._get_rules_bundle(cls.raw_rules)
        cls.cr = {"_compiled_bundle": cls.bundle}
        cls.profiles = {
            st: ge.AccountProfile.for_stage(st, rules=cls.cr)
            for st in STAGES
        }

    # 1. Lock dual-key equivalence
    def test_prop_01_lock_dual_key_equivalence(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            # 重点覆盖会被清退的低等级/低分 +15 装备与随机胚子
            lv = rng.choice((70, 78, 84, 85, 88, 90))
            enh = rng.choice((0, 6, 15, 15))
            it = gen_valid_item(
                rng,
                level=lv,
                rank=rng.choice(("Epic", "Heroic", "Rare")),
                enhance=enh,
                set_name=rng.choice(NON_SCARCE_SETS),
                exclude_stats={"Speed"},
                lock_mode="none",
                item_id=f"lock_{idx}",
            )
            # 压低副词条以高频命中 old_trash / lv85_low_cull
            if enh == 15 and rng.random() < 0.7:
                for s in it["substats"]:
                    s["value"] = 4 if "Percent" in s["type"] else 30
                    s["rolls"] = 1
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            prof = self.profiles[case["stage"]]
            base = case["item"]

            it_l = copy.deepcopy(base)
            it_l.pop("locked", None)
            it_l["l"] = True

            it_locked = copy.deepcopy(base)
            it_locked.pop("l", None)
            it_locked["locked"] = True

            it_l_false = copy.deepcopy(base)
            it_l_false.pop("locked", None)
            it_l_false["l"] = False

            it_locked_false = copy.deepcopy(base)
            it_locked_false.pop("l", None)
            it_locked_false["locked"] = False

            self.assertTrue(ge.is_locked(it_l))
            self.assertTrue(ge.is_locked(it_locked))
            self.assertFalse(ge.is_locked(it_l_false))
            self.assertFalse(ge.is_locked(it_locked_false))

            ev_l = ge.evaluate_piece(it_l, profile=prof, rules=self.cr)
            ev_locked = ge.evaluate_piece(it_locked, profile=prof, rules=self.cr)
            self.assertEqual(ev_l, ev_locked)
            self.assertTrue(ev_l["locked"])

            rep_l = ge.audit_inventory([it_l], heroes=[])
            rep_locked = ge.audit_inventory([it_locked], heroes=[])
            self.assertEqual(rep_l["old_trash"], [])
            self.assertEqual(rep_l["lv85_low_cull"], [])
            self.assertEqual(rep_locked["old_trash"], [])
            self.assertEqual(rep_locked["lv85_low_cull"], [])
            for key in (
                "old_locked_skipped",
                "lv85_locked_skipped",
                "lv85_mid_locked_skipped",
                "locked_free",
            ):
                self.assertEqual(len(rep_l[key]), len(rep_locked[key]), f"mismatch on {key}")

        forall("prop_01_lock_dual_key_equivalence", gen, prop, seed=DEFAULT_SEED + 1)

    # 2. Lv85+15 reforge consistency
    def test_prop_02_lv85_p15_reforge_consistency(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            mode = idx % 3
            it = gen_valid_item(
                rng,
                level=85,
                rank=rng.choice(("Epic", "Heroic")),
                enhance=15,
                set_name=rng.choice(NON_SCARCE_SETS),
                allow_modified=False,
                with_rolls=True,
                lock_mode="none",
                item_id=f"ref_{idx}",
            )
            if mode == 0:
                # 精确构造未重铸 ES 低于淘汰线、重铸后 ES 越过淘汰线的过渡区（60..67 ES -> 70+ 重铸 ES）
                it["gear"] = rng.choice(NON_BOOTS_SLOTS)
                it["main"] = {"type": SLOT_MAINS[it["gear"]][0], "value": 525}
                it["substats"] = [
                    {"type": "AttackPercent", "value": rng.randint(12, 16), "rolls": 2},
                    {"type": "HealthPercent", "value": rng.randint(12, 16), "rolls": 2},
                    {"type": "CriticalHitChancePercent", "value": rng.randint(6, 9), "rolls": 2},
                    {"type": "CriticalHitDamagePercent", "value": rng.randint(8, 12), "rolls": 2},
                ]
                if it["gear"] == "Armor":
                    it["substats"][0]["type"] = "DefensePercent"
            elif mode == 1:
                # 构造重铸前速度 < 12、重铸后速度 >= 12（例如 10速 3跳 -> 12速 或 11速 3跳 -> 13速）
                it["gear"] = rng.choice(NON_BOOTS_SLOTS)
                it["main"] = {"type": SLOT_MAINS[it["gear"]][0], "value": 525}
                it["substats"] = [
                    {"type": "Speed", "value": rng.choice((10, 11)), "rolls": rng.choice((3, 4))},
                    {"type": "Attack", "value": 35, "rolls": 1},
                    {"type": "Health", "value": 160, "rolls": 1},
                    {"type": "EffectivenessPercent", "value": 5, "rolls": 1},
                ]
                if it["gear"] == "Armor":
                    it["substats"][1] = {"type": "Defense", "value": 28, "rolls": 1}
            return {
                "stage": rng.choice(STAGES),
                "non_ref_kind": rng.choice(("gaveleets", "flag_false")),
                "gaveleets_name": rng.choice(GAVELEETS_NAMES),
                "item": it,
            }

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]

            # (A) 可重铸 Lv85+15 必须走重铸口径
            self.assertTrue(ge.is_reforgeable_now(it))
            gs = ge.calc_gs(it, rules=self.cr)
            es = ge.est_ingame_es(it, rules=self.cr)
            spd = int(round(ge.spd_sub(it)))
            rgs, res, rspd = ge.estimate_reforged_lv90(it, rules=self.cr)
            self.assertGreaterEqual(rgs, gs)
            self.assertGreater(res, es)
            self.assertGreaterEqual(rspd, spd)

            ev = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            self.assertEqual(ev["reforged_gs"], rgs)
            self.assertEqual(ev["reforged_es"], res)
            self.assertEqual(ev["reforged_spd"], rspd)
            if es < prof.reforge_cull_es <= res:
                self.assertFalse(ev["verdict"].startswith("❌"), f"reforged_es={res} >= cull={prof.reforge_cull_es} got {ev['verdict']}")
            if spd < prof.slot_speed_protect(it["gear"]) <= rspd:
                self.assertTrue(ev["verdict"].startswith("🔥"), f"reforged_spd={rspd} should trigger high-speed protect")

            # audit_inventory 与 evaluate_piece 口径一致
            rep = ge.audit_inventory([it], heroes=[])
            audit_prof = rep["profile"]
            ev_audit = ge.evaluate_piece(it, profile=audit_prof, rules=self.cr)
            if res >= audit_prof.reforge_cull_es or rspd >= audit_prof.slot_speed_protect(it["gear"]):
                self.assertEqual(rep["lv85_low_cull"], [])
                self.assertFalse(ev_audit["verdict"].startswith("❌"))

            # (B) Gaveleet's 或 reforgeable=False 必须保持未重铸原值
            it_nr = copy.deepcopy(it)
            if case["non_ref_kind"] == "gaveleets":
                it_nr["name"] = case["gaveleets_name"]
            else:
                it_nr["reforgeable"] = False
            self.assertFalse(ge.is_reforgeable(it_nr))
            self.assertFalse(ge.is_reforgeable_now(it_nr))
            nr_gs, nr_es, nr_spd = ge.estimate_reforged_lv90(it_nr, rules=self.cr)
            self.assertEqual((nr_gs, nr_es, nr_spd), (gs, es, spd))
            ev_nr = ge.evaluate_piece(it_nr, profile=prof, rules=self.cr)
            self.assertEqual(ev_nr["reforged_es"], ev_nr["es"])
            self.assertEqual(ev_nr["reforged_spd"], spd)
            self.assertNotIn("重铸后ES", ev_nr["verdict"])

        forall("prop_02_lv85_p15_reforge_consistency", gen, prop, seed=DEFAULT_SEED + 2)

    # 3. Mod gem dual-table & rolls 1..6 full coverage
    def test_prop_03_mod_gem_dual_table_and_rolls_1_to_6(self) -> None:
        reforged_tbl = self.raw_rules["mod_gem"]["reforged_greater_ranges"]
        unreforged_tbl = self.raw_rules["mod_gem"]["unreforged_greater_ranges"]
        roll_q = float(self.raw_rules["mod_gem"].get("expected_roll_quality", 0.50))

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            lv = (85, 88, 90)[idx % 3]
            forced_rolls = (idx % 7) + 1  # 完整覆盖 1..6 以及越界 7（应安全夹紧至 6）
            gr = rng.choice(ge.ALL_SLOTS)
            mtype = rng.choice(SLOT_MAINS[gr])
            forb = SLOT_FORBIDDEN.get(gr, set())
            flat_pool = [st for st in FLAT_STATS if st != mtype and st not in forb]
            pct_pool = [st for st in PERCENT_STATS if st != mtype and st not in forb]
            waste_stat = rng.choice(flat_pool) if flat_pool else rng.choice(pct_pool)
            other_stats = rng.sample([st for st in pct_pool if st != waste_stat], 3)
            subs = [
                {"type": waste_stat, "value": _rand_stat_val(rng, waste_stat, min(6, forced_rolls), lv), "rolls": forced_rolls},
            ]
            for st in other_stats:
                subs.append({"type": st, "value": _rand_stat_val(rng, st, 2, lv), "rolls": 2})
            if rng.random() < 0.25:
                subs[0]["modified"] = True
            return {
                "id": f"mg_tbl_{idx}",
                "level": lv,
                "rank": rng.choice(("Epic", "Heroic")),
                "enhance": rng.choice((9, 12, 15)),
                "set": rng.choice(KNOWN_SETS),
                "gear": gr,
                "main": {"type": mtype, "value": _default_main_val(mtype, lv, 15)},
                "substats": subs,
            }

        def prop(it: dict[str, Any]) -> None:
            mp = ge.recommend_mod_gem(it, rules=self.cr)
            lv = ge.effective_level(it)
            want_tier = "reforged" if lv >= 90 else "unreforged"
            want_tbl = reforged_tbl if lv >= 90 else unreforged_tbl
            self.assertEqual(mp["range_tier"], want_tier)
            if mp["target_stat"] and mp["expected_range"] is not None:
                clamped = str(max(1, min(6, int(mp["source_rolls"]))))
                lo, hi = want_tbl[mp["target_stat"]][clamped]
                self.assertEqual(mp["expected_range"], [lo, hi])
                self.assertGreaterEqual(mp["expected_value"], lo)
                self.assertLessEqual(mp["expected_value"], hi)
                self.assertEqual(mp["expected_value"], round(lo + (hi - lo) * roll_q, 1))

        forall("prop_03_mod_gem_dual_table_and_rolls_1_to_6", gen, prop, seed=DEFAULT_SEED + 3)

    # 4. Mod gem no-Speed law
    def test_prop_04_mod_gem_no_speed_law(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            gr = rng.choice(ge.ALL_SLOTS)
            mtype = rng.choice([m for m in SLOT_MAINS[gr] if m != "Speed"]) if idx % 2 == 0 else rng.choice(SLOT_MAINS[gr])
            it = gen_valid_item(
                rng,
                level=rng.choice((85, 88, 90)),
                rank=rng.choice(("Epic", "Heroic")),
                enhance=rng.choice((9, 12, 15)),
                gear=gr,
                main_type=mtype,
                require_stats=("Speed",) if mtype != "Speed" else (),
                allow_modified=False,
                with_rolls=True,
                item_id=f"nospd_{idx}",
            )
            # 1/3 场景把已存在的 Speed 设为 modified=True，验证不会诱导把速度洗成别的属性
            if idx % 3 == 0:
                for s in it["substats"]:
                    if s["type"] == "Speed":
                        s["modified"] = True
                        s["value"] = 2
                        s["rolls"] = 1
                        break
            elif idx % 3 == 1 and it["substats"]:
                it["substats"][0]["modified"] = True
            return it

        def prop(it: dict[str, Any]) -> None:
            mp = ge.recommend_mod_gem(it, rules=self.cr)
            self.assertNotEqual(mp["target_stat"], "Speed")
            if mp["recommended"]:
                self.assertNotEqual(mp["source_stat"], "Speed")
                self.assertNotEqual(mp["target_stat"], "Speed")
            if not mp["locked_to_modified_slot"]:
                self.assertNotEqual(mp["source_stat"], "Speed")
                self.assertNotEqual(mp["target_stat"], "Speed")
            elif mp["source_stat"] == "Speed":
                self.assertFalse(mp["recommended"])
                self.assertEqual(mp["target_stat"], "")

        forall("prop_04_mod_gem_no_speed_law", gen, prop, seed=DEFAULT_SEED + 4)

    # 5. Mod gem respects set core stats
    def test_prop_05_mod_gem_respects_set_core_stats(self) -> None:
        protected_map: dict[str, list[str]] = self.raw_rules["mod_gem"]["set_protected_stats"]
        required_sets = (
            "HitSet",
            "WeakeningSet",
            "ResistSet",
            "CriticalSet",
            "DestructionSet",
            "PenetrationSet",
            "TorrentSet",
            "FervorSet",
            "AttackSet",
            "HealthSet",
            "DefenseSet",
        )
        for sn in required_sets:
            self.assertIn(sn, protected_map)

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            sn = required_sets[idx % len(required_sets)]
            core_stats = tuple(protected_map[sn])
            # 避开部位禁区（例如 AttackSet 避开 Armor，DefenseSet 避开 Weapon）
            valid_slots = [
                sl for sl in ge.ALL_SLOTS
                if not any(st in SLOT_FORBIDDEN.get(sl, set()) for st in core_stats)
            ]
            gr = rng.choice(valid_slots)
            valid_mains = [m for m in SLOT_MAINS[gr] if m not in core_stats]
            mtype = rng.choice(valid_mains)
            it = gen_valid_item(
                rng,
                level=rng.choice((85, 88, 90)),
                rank="Epic",
                enhance=rng.choice((9, 12, 15)),
                gear=gr,
                set_name=sn,
                main_type=mtype,
                require_stats=(rng.choice(core_stats),),
                allow_modified=False,
                with_rolls=True,
                item_id=f"setcore_{idx}",
            )
            # 刻意把受保护核心词条设为 1 跳最低值以诱惑算法洗掉它
            for s in it["substats"]:
                if s["type"] in core_stats:
                    s["rolls"] = 1
                    s["value"] = 3 if s["type"] == "CriticalHitChancePercent" else 4
                    if idx % 4 == 0:
                        s["modified"] = True
                    break
            return it

        def prop(it: dict[str, Any]) -> None:
            core_set = set(protected_map[it["set"]])
            mp = ge.recommend_mod_gem(it, rules=self.cr)
            if not mp["locked_to_modified_slot"]:
                self.assertNotIn(
                    mp["source_stat"],
                    core_set,
                    f"set={it['set']} modded away core stat {mp['source_stat']}",
                )
            elif mp["source_stat"] in core_set:
                self.assertIn(
                    mp["target_stat"],
                    ("", mp["source_stat"]),
                    f"locked core stat {mp['source_stat']} on {it['set']} changed to {mp['target_stat']}",
                )

        forall("prop_05_mod_gem_respects_set_core_stats", gen, prop, seed=DEFAULT_SEED + 5)

    # 6. Mod gem net gain & remod threshold
    def test_prop_06_mod_gem_net_gain_and_remod_threshold(self) -> None:
        hit_stats = {"rec_unlocked": 0, "rec_locked": 0}

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            lv = rng.choice((85, 88, 90))
            gr = rng.choice(("Weapon", "Helmet", "Armor", "Necklace", "Ring"))
            if idx % 2 == 0:
                # 容易命中 recommended=True 的未锁定单废条件
                mtype = SLOT_MAINS[gr][0]
                forb = SLOT_FORBIDDEN.get(gr, set())
                flats = [f for f in FLAT_STATS if f != mtype and f not in forb]
                flat_st = rng.choice(flats)
                subs = [
                    {"type": "CriticalHitChancePercent", "value": rng.randint(10, 18), "rolls": 3},
                    {"type": "CriticalHitDamagePercent", "value": rng.randint(14, 24), "rolls": 3},
                    {"type": "Speed", "value": rng.randint(6, 14), "rolls": 2},
                    {"type": flat_st, "value": rng.randint(25, 190), "rolls": rng.choice((1, 2))},
                ]
                return {
                    "id": f"mg_net_{idx}",
                    "level": lv,
                    "rank": "Epic",
                    "enhance": rng.choice((9, 12, 15, 15)),
                    "set": "SpeedSet",
                    "gear": gr,
                    "main": {"type": mtype, "value": _default_main_val(mtype, lv, 15)},
                    "substats": subs,
                }
            # 已锁定 modified=True 槽位（覆盖同词条低值重洗 & 跨词条重洗）
            it = gen_valid_item(
                rng,
                level=lv,
                rank="Epic",
                enhance=15,
                gear=gr,
                set_name=rng.choice(NON_SCARCE_SETS),
                allow_modified=False,
                with_rolls=True,
                item_id=f"mg_remod_{idx}",
            )
            mod_i = rng.randrange(len(it["substats"]))
            it["substats"][mod_i]["modified"] = True
            it["substats"][mod_i]["rolls"] = rng.choice((1, 1, 2))
            if rng.random() < 0.6:
                it["substats"][mod_i]["value"] = rng.randint(2, 5)
            return it

        def prop(it: dict[str, Any]) -> None:
            mp = ge.recommend_mod_gem(it, rules=self.cr)
            self.assertEqual(
                round(mp["post_mod_effective_gs"] - mp["pre_mod_effective_gs"], 1),
                mp["effective_gs_gain"],
            )
            self.assertEqual(
                round(mp["pre_mod_total_gs"] + mp["net_total_gs_delta"], 1),
                mp["post_mod_total_gs"],
            )
            if mp["recommended"]:
                self.assertGreaterEqual(mp["net_total_gs_delta"], -2.0)
                self.assertGreaterEqual(mp["effective_gs_gain"], 4.0)
                if mp["locked_to_modified_slot"]:
                    hit_stats["rec_locked"] += 1
                    self.assertGreaterEqual(mp["net_total_gs_delta"], 3.0)
                    if mp["target_stat"] == mp["source_stat"]:
                        self.assertGreater(mp["expected_value"], mp["source_value"])
                else:
                    hit_stats["rec_unlocked"] += 1

        forall("prop_06_mod_gem_net_gain_and_remod_threshold", gen, prop, seed=DEFAULT_SEED + 6)
        self.assertGreater(hit_stats["rec_unlocked"], 0, "unlocked recommended path was never exercised")
        self.assertGreater(hit_stats["rec_locked"], 0, "locked remod path was never exercised")

    # 7. Stoploss / mod gem mutual exclusion
    def test_prop_07_stoploss_mod_gem_mutual_exclusion(self) -> None:
        raw_rec_but_stoploss = [0]

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            if idx % 3 == 0:
                # 刻意构造 raw recommend_mod_gem 可能推荐、但总分过低被判 ❌ 止损的 +9/+12/+15 装备
                lv = rng.choice((85, 88, 90))
                enh = rng.choice((9, 12, 15))
                it = {
                    "id": f"mutex_{idx}",
                    "level": lv,
                    "rank": "Epic",
                    "enhance": enh,
                    "set": rng.choice(NON_SCARCE_SETS),
                    "gear": "Weapon",
                    "main": {"type": "Attack", "value": 525},
                    "substats": [
                        {"type": "CriticalHitChancePercent", "value": rng.randint(4, 9), "rolls": 2},
                        {"type": "CriticalHitDamagePercent", "value": rng.randint(5, 11), "rolls": 2},
                        {"type": "AttackPercent", "value": rng.randint(5, 10), "rolls": 2},
                        {"type": "Health", "value": rng.randint(150, 190), "rolls": 1},
                    ],
                }
            else:
                it = gen_valid_item(rng, item_id=f"mutex_{idx}")
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            mp = res["mod_potential"]
            if res["verdict"].startswith("❌"):
                self.assertFalse(mp["recommended"])
                self.assertFalse(mp["high_mod_potential"])
                raw_mp = ge.recommend_mod_gem(it, rules=self.cr)
                if raw_mp["recommended"]:
                    raw_rec_but_stoploss[0] += 1

        forall("prop_07_stoploss_mod_gem_mutual_exclusion", gen, prop, seed=DEFAULT_SEED + 7)
        self.assertGreater(raw_rec_but_stoploss[0], 0, "mutual exclusion gate was never stressed by raw-recommended items")

    # 8. Lv88+0 single-flat non-cohesive interception
    def test_prop_08_lv88_p0_single_flat_non_cohesive_interception(self) -> None:
        non_cohesive_triples = (
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitDamagePercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitChancePercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "AttackPercent"),
            ("CriticalHitChancePercent", "EffectivenessPercent", "HealthPercent"),
            ("CriticalHitDamagePercent", "EffectResistancePercent", "EffectivenessPercent"),
            ("CriticalHitChancePercent", "EffectResistancePercent", "AttackPercent"),
            ("CriticalHitChancePercent", "EffectResistancePercent", "DefensePercent"),
        )

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            gr = rng.choice(ge.ALL_SLOTS)
            mtype = rng.choice(SLOT_MAINS[gr])
            forb = SLOT_FORBIDDEN.get(gr, set())
            flats = [f for f in FLAT_STATS if f != mtype and f not in forb]
            flat_st = rng.choice(flats)

            # 选一组确保 non-cohesive 的 3 条非固值词条（尽量满值拉高 ES，测试硬拦截）
            candidates = [
                t for t in non_cohesive_triples
                if mtype not in t and not any(st in forb for st in t)
            ]
            triple = rng.choice(candidates)
            subs = [
                {"type": flat_st, "value": _rand_stat_val(rng, flat_st, 1, 88), "rolls": 1},
            ]
            for st in triple:
                # 偏高 Lv88 初始值（例如 8-9% / 7-8%CD / 5-6%CR）使 ES 极易超过 31-35
                hi = 6 if st == "CriticalHitChancePercent" else (8 if st == "CriticalHitDamagePercent" else 9)
                lo = max(4, hi - 2)
                subs.append({"type": st, "value": rng.randint(lo, hi), "rolls": 1})
            rng.shuffle(subs)
            it = {
                "id": f"lv88_sf_{idx}",
                "level": 88,
                "rank": "Epic",
                "enhance": 0,
                "set": rng.choice(KNOWN_SETS),
                "gear": gr,
                "main": {"type": mtype, "value": _default_main_val(mtype, 88, 0)},
                "substats": subs,
            }
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            self.assertFalse(ge.has_three_cohesive_non_flat(it, rules=self.cr))
            res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            self.assertTrue(
                res["verdict"].startswith("❌"),
                f"Lv88+0 single-flat non-cohesive slipped through: {res['verdict']} (es={res['es']})",
            )

        forall("prop_08_lv88_p0_single_flat_non_cohesive_interception", gen, prop, seed=DEFAULT_SEED + 8)

    # 9. K8 single-stat extreme +15 protection
    def test_prop_09_k8_extreme_p15_protection(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            k8_kind = idx % 4
            gr = rng.choice(ge.ALL_SLOTS)
            mtype = rng.choice(SLOT_MAINS[gr])
            forb = SLOT_FORBIDDEN.get(gr, set())

            if k8_kind == 0:
                pct_choices = [s for s in PCT_MAIN_ONLY if s != mtype and s not in forb]
                k_stat = rng.choice(pct_choices)
                k_val = rng.randint(32, 46)
            elif k8_kind == 1:
                if mtype == "CriticalHitDamagePercent":
                    mtype = "HealthPercent"
                k_stat = "CriticalHitDamagePercent"
                k_val = rng.randint(28, 42)
            elif k8_kind == 2:
                if mtype == "CriticalHitChancePercent":
                    mtype = "HealthPercent"
                k_stat = "CriticalHitChancePercent"
                k_val = rng.randint(22, 33)
            else:
                if mtype == "Speed":
                    mtype = "AttackPercent"
                k_stat = "Speed"
                k_val = rng.randint(17, 25)

            rem_pool = [s for s in ALL_STATS if s != mtype and s != k_stat and s not in forb and s != "Speed"]
            others = rng.sample(rem_pool, 3)
            subs = [{"type": k_stat, "value": k_val, "rolls": 5}]
            # 刻意压低其余 3 条副词条，让总 ES 远低于淘汰线以验证 K8 独立护盾
            for st in others:
                subs.append({"type": st, "value": 3 if "Percent" in st else 25, "rolls": 1})
            rng.shuffle(subs)
            it = {
                "id": f"k8_{idx}",
                "level": rng.choice((85, 88, 90)),
                "rank": rng.choice(("Epic", "Heroic")),
                "enhance": 15,
                "set": rng.choice(NON_SCARCE_SETS),
                "gear": gr,
                "main": {"type": mtype, "value": _default_main_val(mtype, 85, 15)},
                "substats": subs,
            }
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            self.assertFalse(
                res["verdict"].startswith("❌"),
                f"K8 extreme +15 item got stoploss: {res['verdict']}",
            )
            self.assertTrue(any("K8" in a for a in res["archetypes"]), f"missing K8 tag: {res['archetypes']}")

            rep = ge.audit_inventory([it], heroes=[])
            self.assertEqual(rep["lv85_low_cull"], [], "K8 extreme +15 item entered lv85_low_cull")
            self.assertTrue(
                bool(rep["lv85_k8_protected"]) or bool(rep["lv85_spd_protected"]),
                "K8 extreme +15 item not placed in protected bucket",
            )

        forall("prop_09_k8_extreme_p15_protection", gen, prop, seed=DEFAULT_SEED + 9)

    # 10. <=Lv84 old-level full stage coverage
    def test_prop_10_lv84_or_lower_full_stage_coverage(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            lv = rng.choice((56, 70, 75, 78, 80, 81, 84))
            enh = ENHANCES[idx % len(ENHANCES)]
            rk = rng.choice(("Epic", "Heroic"))
            # 避开 Speed（避免进 Track B）且确保不触发 K8 且 +15 时 GS < 60
            it = gen_valid_item(
                rng,
                level=lv,
                rank=rk,
                enhance=enh,
                set_name=rng.choice(KNOWN_SETS),
                exclude_stats={"Speed"},
                allow_modified=False,
                with_rolls=True,
                lock_mode="none",
                item_id=f"old_{idx}",
            )
            # 避免意外命中 K8 并保证 +15 时 GS 严格 < 60
            for s in it["substats"]:
                st = s["type"]
                if st in PCT_MAIN_ONLY:
                    s["value"] = min(int(s["value"]), 20)
                elif st == "CriticalHitDamagePercent":
                    s["value"] = min(int(s["value"]), 18)
                elif st == "CriticalHitChancePercent":
                    s["value"] = min(int(s["value"]), 14)
            if enh == 15:
                # 缩放到 GS < 60 且在部分用例逼近 50..59.5 区间，严查静默绿灯漏放
                while ge.calc_gs(it, rules=self.cr) >= 59.5:
                    for s in it["substats"]:
                        s["value"] = max(3, int(s["value"] * 0.85))
            # 避免触发 origin 78 礼物修正越过 84（56->78 仍在 <=84 范围内）
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            eff_lv = ge.effective_level(it)
            self.assertLessEqual(eff_lv, 84)
            res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            enh = int(it["enhance"])

            self.assertFalse(
                res["verdict"].startswith("✅"),
                f"<=Lv84 (+{enh}, lv={eff_lv}, rank={it['rank']}, gs={res['gs']}, es={res['es']}) silently passed with {res['verdict']}",
            )
            if enh < 15:
                self.assertTrue(
                    res["verdict"].startswith("❌"),
                    f"<=Lv84 (+{enh}, non-Track-B) must return ❌, got {res['verdict']}",
                )
            else:
                rep = ge.audit_inventory([it], heroes=[])
                self.assertEqual(len(rep["old_trash"]), 1, f"<=Lv84 +15 GS<60 must enter old_trash, got {rep['old_keep']}")

        forall("prop_10_lv84_or_lower_full_stage_coverage", gen, prop, seed=DEFAULT_SEED + 10)

    # 11. Unknown future set protection shield
    def test_prop_11_unknown_future_set_protection(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            set_name = f"FutureSet_{idx}_{rng.randint(100, 9999)}"
            it = gen_valid_item(
                rng,
                level=rng.choice((56, 70, 78, 84, 85, 88, 90)),
                rank=rng.choice(("Epic", "Heroic")),
                enhance=rng.choice(ENHANCES),
                set_name=set_name,
                lock_mode="none",
                item_id=f"unk_{idx}",
            )
            # 一半用例刻意压低词条制造极端垃圾分，验证未知新套护盾绝不误杀
            if idx % 2 == 0:
                for s in it["substats"]:
                    s["value"] = 3 if "Percent" in s["type"] else 25
                    s["rolls"] = 1
            return {"stage": rng.choice(STAGES), "item": it}

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            sn = it["set"]
            self.assertTrue(ge.is_unknown_set(sn, rules=self.cr))
            res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
            self.assertEqual(res["scarcity"], "unknown")
            self.assertFalse(
                res["verdict"].startswith("❌"),
                f"unknown future set {sn} got stoploss: {res['verdict']}",
            )
            rep = ge.audit_inventory([it], heroes=[])
            self.assertEqual(rep["old_trash"], [])
            self.assertEqual(rep["lv85_low_cull"], [])
            self.assertIn(sn, rep["unknown_sets"])

        forall("prop_11_unknown_future_set_protection", gen, prop, seed=DEFAULT_SEED + 11)

    # 12. Track B weapon/helmet decoupling, +9 non-boots >=12 spd (Epic & Heroic), Boots ban
    def test_prop_12_track_b_wh_decoupling_p9_12spd_and_boots_ban(self) -> None:
        # 构造极端高配 Top-5 速度账号配置（武/头 Top-5 均 22 速，endgame +1.0 严格度）
        extreme_prof = ge.AccountProfile(
            stage="endgame",
            lv85_plus_p15_count=500,
            lv90_count=350,
            median_gs_85plus_p15=65.0,
            reforge_cull_es=76.0,
            plus0_strictness_delta=1.0,
            slot_spd_protect={sl: 22 for sl in ge.ALL_SLOTS},
            slot_top5_spd={sl: [24, 23, 22, 22, 22] for sl in ge.ALL_SLOTS},
            has_inventory_stats=True,
        )

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            subcase = idx % 3
            if subcase == 0:
                # (A) 武/头 +0 3 速起赌与账号 Top-5 速度解耦
                gr = rng.choice(("Weapon", "Helmet"))
                rk = rng.choice(("Epic", "Heroic"))
                mtype = SLOT_MAINS[gr][0]
                forb = SLOT_FORBIDDEN.get(gr, set())
                pct_pool = [s for s in PERCENT_STATS if s not in forb]
                other_cnt = 3 if rk == "Epic" else 2
                subs = [{"type": "Speed", "value": rng.choice((3, 4, 5)), "rolls": 1}]
                for st in rng.sample(pct_pool, other_cnt):
                    subs.append({"type": st, "value": 4, "rolls": 1})
                return {
                    "subcase": "wh_decouple",
                    "stage": "endgame",
                    "item": {
                        "id": f"tb_wh_{idx}",
                        "level": rng.choice((85, 88)),
                        "rank": rk,
                        "enhance": 0,
                        "set": rng.choice(KNOWN_SETS),
                        "gear": gr,
                        "main": {"type": mtype, "value": _default_main_val(mtype, 85, 0)},
                        "substats": subs,
                    },
                }
            if subcase == 1:
                # (B) +9 非鞋 >=12 速保护（红装与紫装全覆盖，含双固值/右三件固值主属）
                gr = rng.choice(NON_BOOTS_SLOTS)
                rk = rng.choice(("Epic", "Heroic"))
                mtype = rng.choice(SLOT_MAINS[gr])
                forb = SLOT_FORBIDDEN.get(gr, set())
                pool = [s for s in ALL_STATS if s != mtype and s != "Speed" and s not in forb]
                other_cnt = 3 if rk == "Epic" else 2
                subs = [{"type": "Speed", "value": rng.randint(12, 19), "rolls": 4}]
                for st in rng.sample(pool, other_cnt):
                    subs.append({"type": st, "value": 4 if "Percent" in st else 30, "rolls": 1})
                return {
                    "subcase": "p9_12spd",
                    "stage": rng.choice(STAGES),
                    "item": {
                        "id": f"tb_p9_{idx}",
                        "level": rng.choice((85, 88)),
                        "rank": rk,
                        "enhance": 9,
                        "set": rng.choice(KNOWN_SETS),
                        "gear": gr,
                        "main": {"type": mtype, "value": _default_main_val(mtype, 85, 9)},
                        "substats": subs,
                    },
                }
            # (C) 所有鞋子（含非速度主属高速副词条鞋）绝不进轨道 B
            enh = rng.choice((0, 3, 6, 9, 12))
            mtype = rng.choice(SLOT_MAINS["Boots"])
            non_spd_main = mtype != "Speed"
            pool = [s for s in ALL_STATS if s != mtype and s != "Speed"]
            subs = []
            if non_spd_main:
                subs.append({"type": "Speed", "value": rng.randint(4 + enh, 6 + enh), "rolls": 1 + enh // 3})
            while len(subs) < 4:
                st = rng.choice([p for p in pool if p not in {x["type"] for x in subs}])
                subs.append({"type": st, "value": 4 if "Percent" in st else 30, "rolls": 1})
            return {
                "subcase": "boots_ban",
                "stage": rng.choice(STAGES),
                "item": {
                    "id": f"tb_boots_{idx}",
                    "level": rng.choice((85, 88, 90)),
                    "rank": rng.choice(("Epic", "Heroic")),
                    "enhance": enh,
                    "set": rng.choice(KNOWN_SETS),
                    "gear": "Boots",
                    "main": {"type": mtype, "value": _default_main_val(mtype, 85, enh)},
                    "substats": subs,
                },
            }

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            subcase = case["subcase"]
            eff_lv = ge.effective_level(it)
            stage = 15 if it["enhance"] >= 15 else (it["enhance"] // 3) * 3
            spd = ge.spd_sub(it)

            if subcase == "wh_decouple":
                res = ge.evaluate_piece(it, profile=extreme_prof, rules=self.cr)
                self.assertTrue(res["verdict"].startswith("🔥"), f"W/H +0 decoupled failed: {res['verdict']}")
            elif subcase == "p9_12spd":
                prof = self.profiles[case["stage"]]
                res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
                self.assertTrue(
                    res["verdict"].startswith("🔥"),
                    f"+9 non-boots {it['rank']} {it['gear']} {spd}spd missed Track B: {res['verdict']}",
                )
            else:
                prof = self.profiles[case["stage"]]
                res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
                self.assertFalse(
                    res["verdict"].startswith("🔥"),
                    f"Boots entered Track B: {res['verdict']}",
                )

        forall("prop_12_track_b_wh_decoupling_p9_12spd_and_boots_ban", gen, prop, seed=DEFAULT_SEED + 12)

    # 13. Cohesive cluster strictness & +6/+9/+12 eff/res dual-roll fork stoploss
    def test_prop_13_cohesive_cluster_strictness_and_eff_res_fork(self) -> None:
        # 严格校验为非协同的 4 路分裂组合（均不含 pure_support_quartet 且与全部 11 簇交集 < 3）
        split_4way_combos = (
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitChancePercent", "CriticalHitDamagePercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitChancePercent", "AttackPercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitChancePercent", "HealthPercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitChancePercent", "DefensePercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitDamagePercent", "HealthPercent"),
            ("EffectivenessPercent", "EffectResistancePercent", "CriticalHitDamagePercent", "DefensePercent"),
        )

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            if idx % 2 == 0:
                combo = rng.choice(split_4way_combos)
                valid_slots = [
                    sl for sl in ge.ALL_SLOTS
                    if not any(st in SLOT_FORBIDDEN.get(sl, set()) for st in combo)
                ]
                gr = rng.choice(valid_slots)
                valid_mains = [m for m in SLOT_MAINS[gr] if m not in combo and m not in FLAT_STATS or gr in ("Weapon", "Helmet", "Armor")]
                mtype = rng.choice(valid_mains)
                subs = [{"type": st, "value": rng.randint(5, 8), "rolls": 1} for st in combo]
                return {
                    "mode": "split4",
                    "stage": rng.choice(STAGES),
                    "item": {
                        "id": f"split4_{idx}",
                        "level": rng.choice((85, 88)),
                        "rank": "Epic",
                        "enhance": 0,
                        "set": rng.choice(NON_SCARCE_SETS),
                        "gear": gr,
                        "main": {"type": mtype, "value": _default_main_val(mtype, 85, 0)},
                        "substats": subs,
                    },
                }

            # +6 / +9 / +12 命中与抗性双向 rolls>=2 分叉止损（非 Track B、非 K8、已知套装）
            enh = rng.choice((6, 9, 12))
            rk = rng.choice(("Epic", "Heroic"))
            gr = rng.choice(ge.ALL_SLOTS)
            valid_mains = [
                m for m in SLOT_MAINS[gr]
                if m not in ("EffectivenessPercent", "EffectResistancePercent")
            ]
            mtype = rng.choice(valid_mains)
            forb = SLOT_FORBIDDEN.get(gr, set())
            rem_pool = [
                s for s in ALL_STATS
                if s not in (mtype, "EffectivenessPercent", "EffectResistancePercent", "Speed") and s not in forb
            ]
            extra_cnt = 2 if (rk == "Epic" or enh >= 12) else 1
            eff_r = rng.randint(2, 3)
            res_r = rng.randint(2, 3)
            # 数值控制在 K8 阈值（pct<28）以下，同时保持 rolls>=2 明确分叉
            subs = [
                {"type": "EffectivenessPercent", "value": rng.randint(12, 24), "rolls": eff_r},
                {"type": "EffectResistancePercent", "value": rng.randint(12, 24), "rolls": res_r},
            ]
            for st in rng.sample(rem_pool, extra_cnt):
                val = rng.randint(4, 12) if "Percent" in st else rng.randint(30, 120)
                subs.append({"type": st, "value": val, "rolls": 1})
            return {
                "mode": "eff_res_fork",
                "stage": rng.choice(STAGES),
                "item": {
                    "id": f"fork_{idx}",
                    "level": rng.choice((85, 88)),
                    "rank": rk,
                    "enhance": enh,
                    "set": rng.choice(KNOWN_SETS),
                    "gear": gr,
                    "main": {"type": mtype, "value": _default_main_val(mtype, 85, enh)},
                    "substats": subs,
                },
            }

        def prop(case: dict[str, Any]) -> None:
            it = case["item"]
            prof = self.profiles[case["stage"]]
            if case["mode"] == "split4":
                self.assertFalse(ge.has_plus0_synergy(it, rules=self.cr))
                self.assertFalse(ge.has_three_cohesive_non_flat(it, rules=self.cr))
                self.assertFalse(ge.has_eff_res_fork(it, ge.effective_level(it)))
                res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
                self.assertTrue(
                    res["verdict"].startswith("❌"),
                    f"4-way split on non-scarce set not intercepted: {res['verdict']}",
                )
            else:
                self.assertTrue(ge.has_eff_res_fork(it, ge.effective_level(it)))
                res = ge.evaluate_piece(it, profile=prof, rules=self.cr)
                self.assertTrue(
                    res["verdict"].startswith("❌"),
                    f"+{it['enhance']} eff+res dual-roll fork slipped through: {res['verdict']}",
                )

        forall("prop_13_cohesive_cluster_strictness_and_eff_res_fork", gen, prop, seed=DEFAULT_SEED + 13)

    # 14. Mod gem reserve floor (min_reserve) protection
    def test_prop_14_mod_gem_reserve_floor_protection(self) -> None:
        def _make_mod_ready_item(rng: random.Random, idx: int) -> dict[str, Any]:
            gr = rng.choice(("Weapon", "Helmet", "Armor"))
            mtype = SLOT_MAINS[gr][0]
            forb = SLOT_FORBIDDEN.get(gr, set())
            flats = [f for f in FLAT_STATS if f != mtype and f not in forb]
            archetype = idx % 3
            if archetype == 0:
                subs = [
                    {"type": "CriticalHitChancePercent", "value": rng.randint(12, 18), "rolls": 3},
                    {"type": "CriticalHitDamagePercent", "value": rng.randint(16, 24), "rolls": 3},
                    {"type": "Speed", "value": rng.randint(8, 14), "rolls": 2},
                    {"type": rng.choice(flats), "value": 35, "rolls": 1},
                ]
            elif archetype == 1:
                subs = [
                    {"type": "HealthPercent", "value": rng.randint(18, 28), "rolls": 3},
                    {"type": "Speed", "value": rng.randint(10, 15), "rolls": 3},
                    {"type": "EffectResistancePercent", "value": rng.randint(14, 22), "rolls": 2},
                    {"type": rng.choice(flats), "value": 35, "rolls": 1},
                ]
            else:
                subs = [
                    {"type": "HealthPercent", "value": rng.randint(18, 28), "rolls": 3},
                    {"type": "Speed", "value": rng.randint(10, 15), "rolls": 3},
                    {"type": "EffectivenessPercent", "value": rng.randint(14, 22), "rolls": 2},
                    {"type": rng.choice(flats), "value": 35, "rolls": 1},
                ]
            return {
                "id": f"resv_{idx}",
                "level": 90,
                "rank": "Epic",
                "enhance": 15,
                "set": "SpeedSet",
                "gear": gr,
                "main": {"type": mtype, "value": 525},
                "substats": subs,
            }

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            reserve = rng.randint(1, 5)
            # 1/4 场景全库存 <= reserve（应全员不消耗）；其余随机分布于 [0, reserve + 3]
            if idx % 4 == 0:
                inv = {st: rng.randint(0, reserve) for st in PERCENT_STATS}
            else:
                inv = {st: rng.randint(0, reserve + 3) for st in PERCENT_STATS}
            batch = [_make_mod_ready_item(rng, idx * 10 + k) for k in range(rng.randint(3, 5))]
            return {
                "reserve": reserve,
                "inv": inv,
                "item": batch[0],
                "items": batch,
            }

        def prop(case: dict[str, Any]) -> None:
            reserve = case["reserve"]
            inv_orig = dict(case["inv"])

            # (A) 单件 recommend_mod_gem 绝不消耗 inventory[stat] <= reserve 的变换石
            mp = ge.recommend_mod_gem(
                case["item"],
                rules=self.cr,
                gem_inventory=dict(inv_orig),
                min_reserve=reserve,
            )
            if mp["recommended"]:
                tgt = mp["target_stat"]
                self.assertGreater(
                    inv_orig.get(tgt, 0),
                    reserve,
                    f"recommend_mod_gem consumed {tgt} with count={inv_orig.get(tgt, 0)} <= reserve={reserve}",
                )
            if all(v <= reserve for v in inv_orig.values()):
                self.assertFalse(mp["recommended"], "recommended=True even though all gems <= reserve")

            # (B) 批量 recommend_mod_candidates 累计消耗绝不击穿任意词条的 reserve 底线
            cands = ge.recommend_mod_candidates(
                case["items"],
                rules=self.cr,
                min_enhance=15,
                profile=self.profiles["mid_late"],
                gem_inventory=dict(inv_orig),
                min_reserve=reserve,
            )
            used: dict[str, int] = {}
            for _, mod_info in cands:
                self.assertTrue(mod_info["recommended"])
                tgt = mod_info["target_stat"]
                used[tgt] = used.get(tgt, 0) + 1
            for stat, cnt in used.items():
                avail = inv_orig.get(stat, 0)
                self.assertGreaterEqual(
                    avail - cnt,
                    reserve,
                    f"batch depleted {stat}: start={avail}, used={cnt}, reserve={reserve}",
                )

        forall("prop_14_mod_gem_reserve_floor_protection", gen, prop, seed=DEFAULT_SEED + 14)

    # 15. Real-time enhance OCR substat conservation & monotonicity helper
    def test_prop_15_enhance_ocr_transition_conservation_and_monotonicity(self) -> None:
        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            rk = "Epic" if idx % 3 != 0 else "Heroic"
            b_enh = rng.choice((0, 3, 6, 9, 12))
            a_enh = b_enh + 3
            b_cnt = 4 if (rk == "Epic" or b_enh >= 12) else 3
            chosen = rng.sample(ALL_STATS, b_cnt)
            before_subs = [{"type": st, "value": _rand_stat_val(rng, st, 1, 85)} for st in chosen]

            after_subs = copy.deepcopy(before_subs)
            if rk == "Heroic" and b_enh == 9 and a_enh >= 12:
                # 紫装 +9 -> +12 开第 4 条新词条
                new_st = rng.choice([s for s in ALL_STATS if s not in chosen])
                after_subs.append({"type": new_st, "value": _rand_stat_val(rng, new_st, 1, 85)})
            else:
                bump_i = rng.randrange(len(after_subs))
                st = after_subs[bump_i]["type"]
                after_subs[bump_i]["value"] += _rand_stat_val(rng, st, 1, 85)

            mutation = ("dropped_stat", "decreased_value", "wrong_count", "duplicate_stat")[idx % 4]
            return {
                "rank": rk,
                "before_enhance": b_enh,
                "after_enhance": a_enh,
                "before_subs": before_subs,
                "after_subs": after_subs,
                "mutation": mutation,
                "mut_idx": rng.randrange(len(after_subs)),
                "extra_stat": rng.choice([s for s in ALL_STATS if s not in {x["type"] for x in after_subs}]),
            }

        def prop(case: dict[str, Any]) -> None:
            rk = case["rank"]
            b_enh = case["before_enhance"]
            a_enh = case["after_enhance"]
            before = case["before_subs"]
            after = case["after_subs"]

            # 合法强化跃迁必须通过 (True, [])
            ok, errs = ge.validate_enhance_ocr_transition(
                before, after, rank=rk, before_enhance=b_enh, after_enhance=a_enh
            )
            self.assertTrue(ok, f"valid transition rejected: {errs}")
            self.assertEqual(errs, [])

            # 注入 4 类 OCR 幻觉突变必须全部拦截 (False, non-empty)
            bad = copy.deepcopy(after)
            mut = case["mutation"]
            mi = case["mut_idx"] % len(bad)
            if mut == "dropped_stat":
                # 替换一条原有词条类型为新类型（词条消失）
                orig_idx = mi % len(before)
                bad[orig_idx]["type"] = case["extra_stat"]
            elif mut == "decreased_value":
                # 原有词条数值倒退
                orig_idx = mi % len(before)
                bad[orig_idx]["value"] = max(0, int(before[orig_idx]["value"]) - 1)
            elif mut == "wrong_count":
                # 词条数量异常（Epic 少于/多于 4 条，或 Heroic 少于预期条数）
                if len(bad) >= 4:
                    bad.pop(mi)
                else:
                    bad.pop(0)
            elif mut == "duplicate_stat":
                # 出现重复词条类型
                other_i = (mi + 1) % len(bad)
                bad[other_i]["type"] = bad[mi]["type"]

            ok_bad, errs_bad = ge.validate_enhance_ocr_transition(
                before, bad, rank=rk, before_enhance=b_enh, after_enhance=a_enh
            )
            self.assertFalse(ok_bad, f"mutation {mut} was NOT caught!")
            self.assertIsInstance(errs_bad, list)
            self.assertGreater(len(errs_bad), 0, f"mutation {mut} returned empty error list")

        forall("prop_15_enhance_ocr_transition_conservation_and_monotonicity", gen, prop, seed=DEFAULT_SEED + 15)

    # 16. unified_driver._extract_current_combat_values
    def test_prop_16_unified_driver_extract_combat_values(self) -> None:
        stage_targets = {
            st: ud.build_aes_repeat_combat_config(stage=st, rules=self.raw_rules)
            for st in STAGES
        }

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            st = STAGES[idx % len(STAGES)]
            target = stage_targets[st]
            values: dict[str, Any] = {}
            for k, v in target.items():
                if isinstance(v, bool):
                    values[k] = rng.choice((True, False))
                elif isinstance(v, int):
                    values[k] = rng.randint(0, 60)
                else:
                    values[k] = rng.choice(("extract", "sell", "keep"))
            return {"stage": st, "values": values, "cfg_name": f"aes_cfg_{idx}"}

        def prop(case: dict[str, Any]) -> None:
            target = stage_targets[case["stage"]]
            keys = list(target.keys())
            vals = case["values"]
            leaf_map = {k.split(".")[-1]: v for k, v in vals.items()}

            payloads = (
                # 1. 平铺字典
                dict(vals),
                # 2. 两段嵌套 AES API 返回结构
                {"config": case["cfg_name"], "task": "Combat", "data": {"Combat": dict(leaf_map)}},
                # 3. 直接双层嵌套 {"Combat": {"Combat": {...}}}
                {"Combat": {"Combat": dict(leaf_map)}},
                # 4. data 包装双层嵌套
                {"data": {"Combat": {"Combat": dict(leaf_map)}}},
            )
            for payload in payloads:
                extracted = ud._extract_current_combat_values(payload, keys)
                self.assertEqual(extracted, vals)
                diff = ud.compute_aes_diff(target, extracted)
                self.assertEqual(len(diff), len(keys))
                for row in diff:
                    self.assertNotEqual(row["current"], "<unknown>")
                    self.assertEqual(row["changed"], row["current"] != row["target"])

        forall("prop_16_unified_driver_extract_combat_values", gen, prop, seed=DEFAULT_SEED + 16)

    # 17. capture_pktmon.SET_MAP coverage & _convert_item mapping into ge.SET_ZH
    def test_prop_17_capture_pktmon_set_map_coverage(self) -> None:
        self.assertEqual(cp.SET_MAP.get("set_might"), "FervorSet")
        self.assertEqual(cp.SET_MAP.get("set_weak"), "WeakeningSet")
        for raw_key, canonical in cp.SET_MAP.items():
            self.assertIn(canonical, ge.SET_ZH, f"SET_MAP[{raw_key!r}]={canonical!r} missing from ge.SET_ZH")

        raw_set_keys = tuple(cp.SET_MAP.keys())
        raw_gear_types = tuple(cp.GEAR_TYPE_MAP.keys())
        raw_stat_keys = tuple(cp.STAT_MAP.keys())

        def gen(rng: random.Random, idx: int) -> dict[str, Any]:
            # 覆盖全部 SET_MAP 键（并强化抽样 set_might / set_weak）
            fkey = raw_set_keys[idx % len(raw_set_keys)]
            gtype = rng.choice(raw_gear_types)
            grade = rng.randint(1, 5)
            main_k = rng.choice(raw_stat_keys)
            main_raw = rng.randint(50, 500) if main_k in cp.FLAT_STATS else round(rng.uniform(0.08, 0.65), 2)
            op: list[list[Any]] = [[main_k, main_raw]]
            sub_keys = rng.sample([k for k in raw_stat_keys if k != main_k], 4)
            for sk in sub_keys:
                sv = rng.randint(2, 40) if sk in cp.FLAT_STATS else round(rng.uniform(0.04, 0.08), 2)
                op.append([sk, sv])
            # 追加若干强化/重铸/变换注释条目
            for _ in range(rng.randint(0, 3)):
                sk = rng.choice(sub_keys)
                sv = rng.randint(2, 30) if sk in cp.FLAT_STATS else round(rng.uniform(0.04, 0.08), 2)
                ann = rng.choice((None, "u", "c"))
                op.append([sk, sv] if ann is None else [sk, sv, ann])

            raw: dict[str, Any] = {
                "id": 100000 + idx,
                "f": fkey,
                "g": grade,
                "level": rng.choice((70, 78, 85, 88, 90)),
                "name": f"MockItem_{idx}",
                "op": op,
            }
            if idx % 2 == 0:
                raw["type"] = gtype
            else:
                letter = rng.choice(tuple(cp.GEAR_LETTER_MAP.keys()))
                raw["code"] = f"eq85{letter}_mock"
            return raw

        def prop(raw: dict[str, Any]) -> None:
            conv = cp._convert_item(raw)
            want_set = cp.SET_MAP[raw["f"]]
            self.assertEqual(conv["set"], want_set)
            self.assertIn(conv["set"], ge.SET_ZH)
            self.assertFalse(ge.is_unknown_set(conv["set"], rules=self.cr))
            self.assertIn(conv["gear"], ge.ALL_SLOTS)
            self.assertIn(conv["rank"], ("Normal", "Good", "Rare", "Heroic", "Epic"))
            self.assertGreaterEqual(conv["enhance"], 0)
            self.assertLessEqual(conv["enhance"], 15)
            self.assertEqual(conv["enhance"] % 3, 0)

        forall("prop_17_capture_pktmon_set_map_coverage", gen, prop, seed=DEFAULT_SEED + 17)

    # 18. adb_cleaner defaults, fail-closed Pillow, out-of-bounds confirm-xy, nemu/capture fallback
    def test_prop_18_adb_cleaner_defaults_pillow_bounds_and_capture_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 构造虚拟 MuMu DLL 布局用于 resolve_nemu_dll 探测（零本机私有路径）
            dll_dir_shell = os.path.join(tmpdir, "mumu_shell")
            dll_path_shell = os.path.join(dll_dir_shell, "shell", "sdk", "external_renderer_ipc.dll")
            os.makedirs(os.path.dirname(dll_path_shell), exist_ok=True)
            with open(dll_path_shell, "wb") as f:
                f.write(b"MZ_MOCK")

            dll_dir_nx = os.path.join(tmpdir, "mumu_nx")
            dll_path_nx = os.path.join(dll_dir_nx, "nx_main", "sdk", "external_renderer_ipc.dll")
            os.makedirs(os.path.dirname(dll_path_nx), exist_ok=True)
            with open(dll_path_nx, "wb") as f:
                f.write(b"MZ_MOCK")

            empty_dir = os.path.join(tmpdir, "mumu_empty")
            os.makedirs(empty_dir, exist_ok=True)

            out_png = os.path.join(tmpdir, "cap.png")
            mut_rules = copy.deepcopy(self.raw_rules)

            def gen(rng: random.Random, idx: int) -> dict[str, Any]:
                stage = STAGES[idx % len(STAGES)]
                # 随机出界坐标（覆盖 x<0, x>1280, y<0, y>720 与非法格式）
                oob_kind = idx % 5
                if oob_kind == 0:
                    bad_xy = f"{rng.randint(-500, -1)},{rng.randint(0, 720)}"
                elif oob_kind == 1:
                    bad_xy = f"{rng.randint(1281, 3000)},{rng.randint(0, 720)}"
                elif oob_kind == 2:
                    bad_xy = f"{rng.randint(0, 1280)},{rng.randint(-500, -1)}"
                elif oob_kind == 3:
                    bad_xy = f"{rng.randint(0, 1280)},{rng.randint(721, 2000)}"
                else:
                    bad_xy = rng.choice(("bad", "100", "10,20,30", "x,y"))

                return {
                    "stage": stage,
                    "syn_score": rng.choice((22, 24, 26, 28, 30, 32)),
                    "syn_hspd": rng.choice((2, 3, 4)),
                    "syn_espd": rng.choice((2, 3, 4, 5)),
                    "syn_flat_right": rng.choice((True, False)),
                    "syn_skip_ow": rng.choice((True, False)),
                    "ok_x": rng.randint(0, 1280),
                    "ok_y": rng.randint(0, 720),
                    "bad_xy": bad_xy,
                    "exec_mode": idx % 3,
                    "cap_scenario": idx % 5,
                }

            def prop(case: dict[str, Any]) -> None:
                stage = case["stage"]

                # (A) 三档默认值动态加载自 gear_rules.json（非硬编码）
                real_aa = self.raw_rules["account_stages"]["stages"][stage]["auto_arrange"]
                got_def = ac.get_clean_defaults(stage, rules=self.raw_rules)
                self.assertEqual(got_def["max_score"], int(real_aa["max_score"]))
                self.assertEqual(got_def["heroic_spd"], int(real_aa["heroic_spd"]))
                self.assertEqual(got_def["epic_spd"], int(real_aa["epic_spd"]))
                self.assertEqual(got_def["flat_right"], bool(real_aa["flat_right"]))
                self.assertEqual(got_def["skip_otherworld"], bool(real_aa["skip_otherworld"]))

                ns = types.SimpleNamespace(
                    stage=stage,
                    rules="",
                    max_score=None,
                    heroic_spd=None,
                    epic_spd=None,
                    flat_right=None,
                    skip_otherworld=None,
                )
                self.assertEqual(
                    ac._resolve_clean_params(ns),
                    (
                        int(real_aa["max_score"]),
                        int(real_aa["heroic_spd"]),
                        int(real_aa["epic_spd"]),
                        bool(real_aa["flat_right"]),
                        bool(real_aa["skip_otherworld"]),
                    ),
                )

                # 合成修改 rules 副本验证真正动态读取而非写死常量
                mut_aa = mut_rules["account_stages"]["stages"][stage]["auto_arrange"]
                mut_aa["max_score"] = case["syn_score"]
                mut_aa["heroic_spd"] = case["syn_hspd"]
                mut_aa["epic_spd"] = case["syn_espd"]
                mut_aa["flat_right"] = case["syn_flat_right"]
                mut_aa["skip_otherworld"] = case["syn_skip_ow"]
                got_mut = ac.get_clean_defaults(stage, rules=mut_rules)
                self.assertEqual(got_mut["max_score"], case["syn_score"])
                self.assertEqual(got_mut["heroic_spd"], case["syn_hspd"])
                self.assertEqual(got_mut["epic_spd"], case["syn_espd"])
                self.assertEqual(got_mut["flat_right"], case["syn_flat_right"])
                self.assertEqual(got_mut["skip_otherworld"], case["syn_skip_ow"])

                sink = io.StringIO()
                with contextlib.redirect_stdout(sink):
                    # (B) Pillow 缺失在 --execute 或默认模式下必须 fail-closed 抛 RuntimeError
                    if case["exec_mode"] == 0:
                        args_pil = types.SimpleNamespace(execute=True, dry_run=False)
                        with self.assertRaises(RuntimeError):
                            ac._check_pillow(args_pil, "pbt_check")
                    elif case["exec_mode"] == 1:
                        args_pil = types.SimpleNamespace(execute=False, dry_run=False)
                        with self.assertRaises(RuntimeError):
                            ac._check_pillow(args_pil, "pbt_check")
                    else:
                        args_pil = types.SimpleNamespace(execute=False, dry_run=True)
                        self.assertFalse(ac._check_pillow(args_pil, "pbt_check"))

                    # (C) --confirm-xy 合法与越界校验 + run_clean_bag / run_clean_vault 返回 2
                    self.assertEqual(ac._parse_confirm_xy(f"{case['ok_x']},{case['ok_y']}"), (case["ok_x"], case["ok_y"]))
                    with self.assertRaises(ValueError):
                        ac._parse_confirm_xy(case["bad_xy"])

                    bad_args = types.SimpleNamespace(
                        confirm_xy=case["bad_xy"],
                        adb="mock_adb",
                        serial="127.0.0.1:5555",
                        out_dir=tmpdir,
                        execute=False,
                        dry_run=True,
                    )
                    adb_before = adb_pull_calls[0]
                    self.assertEqual(ac.run_clean_bag(bad_args), 2)
                    self.assertEqual(ac.run_clean_vault(bad_args), 2)
                    self.assertEqual(adb_pull_calls[0], adb_before, "ADB must not be invoked on bad confirm_xy")

                # (D) resolve_nemu_dll 与 capture_screen 降级通道（nemu_ipc -> adb_stream -> adb_pull）
                sc = case["cap_scenario"]
                if sc == 0:
                    self.assertEqual(ac.resolve_nemu_dll(dll_dir_shell), dll_path_shell)
                    self.assertEqual(ac.resolve_nemu_dll(dll_dir_nx), dll_path_nx)
                    self.assertEqual(ac.resolve_nemu_dll(dll_path_shell), dll_path_shell)
                    self.assertEqual(ac.resolve_nemu_dll(empty_dir), "")
                elif sc == 1:
                    # auto 命中 nemu_ipc
                    nemu_calls[0] = 0
                    nemu_mode[0] = "ok"
                    p, backend = ac.capture_screen("adb", "127.0.0.1:5555", out_png, backend="auto", nemu_folder=dll_dir_shell)
                    self.assertEqual((p, backend), (out_png, "nemu_ipc"))
                    self.assertEqual(nemu_calls[0], 1)
                elif sc == 2:
                    # nemu_ipc 失败 -> auto 降级至 adb_stream
                    nemu_mode[0] = "fail"
                    stream_mode[0] = "ok"
                    p, backend = ac.capture_screen("adb", "127.0.0.1:5555", out_png, backend="auto", nemu_folder=dll_dir_shell)
                    self.assertEqual((p, backend), (out_png, "adb_stream"))
                elif sc == 3:
                    # nemu_ipc 缺失 + adb_stream 失败 -> auto 降级至 adb_pull
                    stream_mode[0] = "fail"
                    adb_pull_calls[0] = 0
                    p, backend = ac.capture_screen("adb", "127.0.0.1:5555", out_png, backend="auto", nemu_folder="")
                    self.assertEqual((p, backend), (out_png, "adb_pull"))
                    self.assertEqual(adb_pull_calls[0], 3)
                else:
                    # 显式指定 nemu_ipc 且无 DLL -> fail-closed 抛 RuntimeError
                    with self.assertRaises(RuntimeError):
                        ac.capture_screen("adb", "127.0.0.1:5555", out_png, backend="nemu_ipc", nemu_folder="")

            # 先做一次真实磁盘加载校验，再在 350 轮内统一注入桩避免重复磁盘解析与高频 patch 开销
            for st in STAGES:
                real_aa0 = self.raw_rules["account_stages"]["stages"][st]["auto_arrange"]
                self.assertEqual(ac.get_clean_defaults(st)["max_score"], int(real_aa0["max_score"]))

            nemu_mode = ["ok"]
            nemu_calls = [0]
            stream_mode = ["ok"]
            adb_pull_calls = [0]
            ok_proc = subprocess.CompletedProcess(args=["adb"], returncode=0, stdout=_PNG_HEADER, stderr=b"")
            bad_proc = subprocess.CompletedProcess(args=["adb"], returncode=1, stdout=b"", stderr=b"err")

            class _FakeNemu:
                def save_png(self, path: str) -> str:
                    nemu_calls[0] += 1
                    return path

            def _fake_get_nemu(**_kw):
                if nemu_mode[0] == "fail":
                    raise RuntimeError("ipc down")
                return _FakeNemu()

            def _fake_subproc_run(*_a, **_kw):
                return ok_proc if stream_mode[0] == "ok" else bad_proc

            def _fake_run_adb(_adb, _serial, *cmd_args):
                if cmd_args and cmd_args[0] in ("shell", "pull"):
                    adb_pull_calls[0] += 1
                    return ""
                raise AssertionError(f"unexpected ADB call: {cmd_args}")

            with mock.patch.object(ge, "load_gear_rules", return_value=self.raw_rules), \
                 mock.patch.object(ac, "_import_pil_image", side_effect=ImportError("no PIL")), \
                 mock.patch.object(ac, "_get_nemu_capture", side_effect=_fake_get_nemu), \
                 mock.patch.object(ac.subprocess, "run", side_effect=_fake_subproc_run), \
                 mock.patch.object(ac, "_run_adb", side_effect=_fake_run_adb), \
                 mock.patch.dict(os.environ, {"E7_NEMU_FOLDER": ""}, clear=False):
                forall("prop_18_adb_cleaner_defaults_pillow_bounds_and_capture_fallback", gen, prop, seed=DEFAULT_SEED + 18)


if __name__ == "__main__":
    unittest.main()
