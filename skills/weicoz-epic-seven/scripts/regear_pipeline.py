#!/usr/bin/env python3
"""《第七史诗》声明式策略 JSON 驱动的多波次配装编排器（零硬编码、默认 --dry-run、自动跑 15 项机械硬门禁）。"""
from __future__ import annotations

import copy
import itertools
import json
import os
import sys
import tempfile
from typing import Any, Callable

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gear_eval as ge
import regear_report as rr

PIPELINE_SCHEMA_VERSION: str = "1.10"
FORBIDDEN_SAVE_BASENAMES: frozenset[str] = frozenset({"autosave.json"})
DEFAULT_BLESSING_MAX_GS: float = 71.9
DEFAULT_BLESSING_MAX_SPD: float = 15.0
VALID_BLESSING_MULTIPLIERS: frozenset[int] = frozenset({1, 2})
_COMBAT_MODE_ALIASES: frozenset[str] = frozenset({"", "combat", "usable"})
_MULE_MODE_ALIASES: frozenset[str] = frozenset({"mule", "pure_mule", "scrap", "hanger"})


def _build_slot_pair_partitions() -> list[tuple[tuple[str, str], tuple[str, str], tuple[str, str]]]:
    slots = list(ge.ALL_SLOTS)
    out: list[tuple[tuple[str, str], tuple[str, str], tuple[str, str]]] = []
    first = slots[0]
    for i in range(1, len(slots)):
        pair1 = (first, slots[i])
        rem = [s for j, s in enumerate(slots) if j not in (0, i)]
        r0 = rem[0]
        for k in range(1, len(rem)):
            pair2 = (r0, rem[k])
            rem2 = [s for j, s in enumerate(rem) if j not in (0, k)]
            pair3 = (rem2[0], rem2[1])
            out.append((pair1, pair2, pair3))
    return out


_SLOT_PAIR_PARTITIONS = _build_slot_pair_partitions()


class RegearPipelineError(RuntimeError):
    """配装编排流水线安全拦截异常（Fail-Closed）。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.details = dict(details or {})


def assert_safe_output_path(path: str) -> str:
    """硬红线：严禁输出路径指向或覆盖 Fribbels autosave.json。"""
    cleaned = str(path or "").strip()
    if not cleaned:
        return ""
    resolved = os.path.abspath(os.path.expanduser(cleaned))
    if os.path.basename(resolved).lower() in FORBIDDEN_SAVE_BASENAMES:
        raise RegearPipelineError(
            "FORBIDDEN_AUTOSAVE_OVERWRITE",
            f"严禁覆盖只读存档 {os.path.basename(resolved)}：{resolved}",
            {"path": resolved},
        )
    return resolved


def validate_policy(policy: Any) -> dict[str, Any]:
    """校验声明式配装策略 JSON 合法性，返回 {ok, errors, warnings, summary}。"""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(policy, dict):
        return {
            "ok": False,
            "errors": ["策略 JSON 根节点必须为对象"],
            "warnings": [],
            "summary": {},
        }

    waves = policy.get("waves")
    if not isinstance(waves, list) or not waves:
        errors.append("策略缺少非空 waves 列表")
        waves = []

    seen_heroes: set[str] = set()
    hero_count = 0
    pure_bag_count = 0
    for idx, w_cfg in enumerate(waves):
        if not isinstance(w_cfg, dict):
            errors.append(f"waves[{idx}] 必须为对象")
            continue
        w_num = w_cfg.get("wave")
        if not isinstance(w_num, int) or isinstance(w_num, bool) or w_num < 1:
            errors.append(f"waves[{idx}].wave 必须为正整数")
        h_list = w_cfg.get("heroes")
        if not isinstance(h_list, list):
            errors.append(f"waves[{idx}].heroes 必须为列表")
            continue
        for h_idx, h_spec in enumerate(h_list):
            if not isinstance(h_spec, dict) or not str(h_spec.get("name") or "").strip():
                errors.append(f"waves[{idx}].heroes[{h_idx}] 缺少有效 name")
                continue
            h_tok = rr._norm_token(h_spec["name"])
            if h_tok in seen_heroes:
                errors.append(f"英雄 {h_spec['name']} 在多个波次中重复出现")
            seen_heroes.add(h_tok)
            hero_count += 1
            if h_spec.get("pure_bag_only"):
                pure_bag_count += 1
            max_gs = h_spec.get("max_item_gs")
            if max_gs is not None and (isinstance(max_gs, bool) or rr._safe_float(max_gs, -1.0) <= 0.0):
                errors.append(f"英雄 {h_spec['name']} 的 max_item_gs 非法: {max_gs}")

    if policy.get("exclude_storage") is False:
        warnings.append("exclude_storage=false 会允许从保管箱取装，可能触发 15 项预审 P0 拦截")

    raw_top_mules = policy.get("pure_mule_heroes")
    if raw_top_mules is not None and not isinstance(raw_top_mules, list):
        errors.append("pure_mule_heroes 必须为列表")
    raw_top_usable = policy.get("usable_blessing_heroes")
    if raw_top_usable is not None and not isinstance(raw_top_usable, (list, dict)):
        errors.append("usable_blessing_heroes 必须为列表或对象")

    blessing_cfg = policy.get("blessing")
    blessing_enabled = False
    blessing_heroes_count = 0
    blessing_expected_slots = rr.DEFAULT_BLESSING_SLOTS
    pure_mule_tokens: set[str] = {
        rr._norm_token(x) for x in (raw_top_mules or ()) if isinstance(x, str) and x.strip()
    }
    usable_map = _extract_usable_blessing_map(raw_top_usable)
    if isinstance(blessing_cfg, dict):
        raw_b_mules = blessing_cfg.get("pure_mule_heroes")
        if raw_b_mules is not None and not isinstance(raw_b_mules, list):
            errors.append("blessing.pure_mule_heroes 必须为列表")
        elif isinstance(raw_b_mules, list):
            pure_mule_tokens.update(
                rr._norm_token(x) for x in raw_b_mules if isinstance(x, str) and x.strip()
            )
        raw_b_usable = blessing_cfg.get("usable_blessing_heroes")
        if raw_b_usable is not None and not isinstance(raw_b_usable, (list, dict)):
            errors.append("blessing.usable_blessing_heroes 必须为列表或对象")
        else:
            usable_map.update(_extract_usable_blessing_map(raw_b_usable))

    overlap_mule_usable = sorted(tok for tok in usable_map if tok in pure_mule_tokens)
    if overlap_mule_usable:
        errors.append(
            "英雄同时出现在 usable_blessing_heroes 与 pure_mule_heroes 中，分层冲突："
            + "、".join(overlap_mule_usable)
        )

    if isinstance(blessing_cfg, dict) and blessing_cfg.get("enabled"):
        blessing_enabled = True
        b_specs, blessing_expected_slots, b_errors = _collect_blessing_slot_specs(blessing_cfg)
        errors.extend(b_errors)
        blessing_heroes_count = len(b_specs)
        if not b_errors and blessing_heroes_count != blessing_expected_slots:
            warnings.append(
                f"blessing 槽位数为 {blessing_heroes_count}，与 expected_slots={blessing_expected_slots} 不一致"
            )
        undeclared_cnt = sum(
            1 for sp in b_specs if not sp.get("required_attribute") or not sp.get("required_role")
        )
        if undeclared_cnt > 0:
            warnings.append(
                f"blessing 有 {undeclared_cnt} 个槽位未声明属性(required_attribute)或职业(required_role)限制，"
                "须先实屏核验当季 6 座 30 槽属性与职业图标再填槽"
            )

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "wave_count": len(waves),
            "planned_hero_count": hero_count,
            "pure_bag_hero_count": pure_bag_count,
            "pve_protected_count": len(policy.get("pve_protected") or ()),
            "pure_mule_hero_count": len(pure_mule_tokens),
            "usable_blessing_hero_count": len(usable_map),
            "blessing_enabled": blessing_enabled,
            "blessing_heroes_count": blessing_heroes_count,
            "blessing_slot_count": blessing_heroes_count,
            "blessing_expected_slots": blessing_expected_slots if blessing_enabled else 0,
        },
    }


def score_item_for_hero(
    item: dict[str, Any],
    hero_spec: dict[str, Any],
    *,
    rules: dict[str, Any] | None = None,
) -> float:
    """按声明式权重与套装偏好为单件装备打分（离线确定性求解器使用）。"""
    weights = hero_spec.get("weights") if isinstance(hero_spec.get("weights"), dict) else {}
    stat_key_map = {
        "AttackPercent": "atk",
        "Attack": "atk",
        "HealthPercent": "hp",
        "Health": "hp",
        "DefensePercent": "def",
        "Defense": "def",
        "Speed": "spd",
        "CriticalHitChancePercent": "cr",
        "CriticalHitDamagePercent": "cd",
        "EffectivenessPercent": "eff",
        "EffectResistancePercent": "res",
    }
    score = ge.est_ingame_es(item, rules=rules) * 0.35 + ge.calc_gs(item, rules=rules) * 0.45
    main = item.get("main") or {}
    mt = str(main.get("type") or "")
    mv = rr._safe_float(main.get("value"), 0.0)
    if mt in stat_key_map:
        w = rr._safe_float(weights.get(stat_key_map[mt]), 0.5)
        norm_mv = mv * 2.0 if mt == "Speed" else (mv if mt.endswith("Percent") else mv / 25.0)
        score += norm_mv * w * 0.4
    for sub in item.get("substats") or ():
        if not isinstance(sub, dict):
            continue
        st = str(sub.get("type") or "")
        sv = rr._safe_float(sub.get("value"), 0.0)
        if st in stat_key_map:
            w = rr._safe_float(weights.get(stat_key_map[st]), 0.5)
            norm_sv = sv * 2.0 if st == "Speed" else (sv if st.endswith("Percent") else sv / 15.0)
            score += norm_sv * w
    target_sets = {str(s) for s in (hero_spec.get("target_sets") or ()) if str(s).strip()}
    if str(item.get("set") or "") in target_sets:
        score += 18.0
    return round(score, 3)


def _score_build(
    eq_map: dict[str, dict[str, Any]],
    hero_spec: dict[str, Any],
    *,
    rules: dict[str, Any] | None = None,
) -> float:
    return round(sum(score_item_for_hero(it, hero_spec, rules=rules) for it in eq_map.values()), 3)


def _item_allowed_for_hero(
    item: dict[str, Any],
    hero_spec: dict[str, Any],
    *,
    base_owner_map: dict[str, str],
    hero_token: str,
    raw_equipped_ids: set[str],
    rules: dict[str, Any] | None = None,
) -> bool:
    exclude_sets = {str(s) for s in (hero_spec.get("exclude_sets") or ()) if str(s).strip()}
    if str(item.get("set") or "") in exclude_sets:
        return False
    max_gs = hero_spec.get("max_item_gs")
    if max_gs is not None and not isinstance(max_gs, bool):
        if ge.calc_gs(item, rules=rules) > float(max_gs):
            return False
    if hero_spec.get("pure_bag_only"):
        iid = str(item.get("id") or "")
        prev_owner = base_owner_map.get(iid, "")
        if prev_owner and prev_owner != hero_token:
            return False
        if iid in raw_equipped_ids and prev_owner != hero_token:
            return False
    return True


def _recompute_hero_stats_simple(
    hero: dict[str, Any],
    old_eq: dict[str, dict[str, Any]],
    new_eq: dict[str, dict[str, Any]],
    *,
    rules: dict[str, Any] | None = None,
) -> None:
    """离线求解时按换装前后副词条差值保守估算面板更新（保留未改动角色原值）。"""
    old_ids = {s: str((old_eq.get(s) or {}).get("id") or "") for s in ge.ALL_SLOTS}
    new_ids = {s: str((new_eq.get(s) or {}).get("id") or "") for s in ge.ALL_SLOTS}
    if old_ids == new_ids:
        return

    def _sum_stat(eq: dict[str, dict[str, Any]], stat_type: str) -> float:
        tot = 0.0
        for it in eq.values():
            m = it.get("main") or {}
            if m.get("type") == stat_type:
                tot += rr._safe_float(m.get("value"), 0.0)
            for sub in it.get("substats") or ():
                if isinstance(sub, dict) and sub.get("type") == stat_type:
                    tot += rr._safe_float(sub.get("value"), 0.0)
        return tot

    for st_type, hero_key in (
        ("Speed", "spd"),
        ("CriticalHitChancePercent", "cr"),
        ("CriticalHitDamagePercent", "cd"),
        ("EffectivenessPercent", "eff"),
        ("EffectResistancePercent", "res"),
    ):
        if hero_key in hero and hero[hero_key] is not None:
            delta = _sum_stat(new_eq, st_type) - _sum_stat(old_eq, st_type)
            hero[hero_key] = max(0, int(round(rr._safe_float(hero[hero_key], 0.0) + delta)))
    hero["score"] = round(sum(ge.calc_gs(it, rules=rules) for it in new_eq.values()), 1)


def solve_hero_build(
    hero: dict[str, Any],
    candidate_items: list[dict[str, Any]],
    hero_spec: dict[str, Any],
    *,
    original_eq: dict[str, dict[str, Any]],
    available_ids: set[str],
    base_owner_map: dict[str, str],
    raw_equipped_ids: set[str],
    rules: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], str]:
    """为单个英雄在可用池内求解 6 部位配装，支持 prefer_original_if_untouched 与 keep_if_worse。"""
    hero_token = rr._norm_token(hero.get("name") or hero.get("id"))
    orig_ids = [str(it.get("id") or "") for it in original_eq.values() if it.get("id")]
    orig_untouched = len(original_eq) == 6 and all(iid in available_ids for iid in orig_ids)
    orig_valid = orig_untouched and all(
        _item_allowed_for_hero(
            it,
            hero_spec,
            base_owner_map=base_owner_map,
            hero_token=hero_token,
            raw_equipped_ids=raw_equipped_ids,
            rules=rules,
        )
        for it in original_eq.values()
    )

    if hero_spec.get("prefer_original_if_untouched") and orig_valid:
        return dict(original_eq), "kept_original_untouched"

    by_slot: dict[str, list[dict[str, Any]]] = {s: [] for s in ge.ALL_SLOTS}
    for it in candidate_items:
        slot = str(it.get("gear") or "")
        if slot not in by_slot:
            continue
        if not _item_allowed_for_hero(
            it,
            hero_spec,
            base_owner_map=base_owner_map,
            hero_token=hero_token,
            raw_equipped_ids=raw_equipped_ids,
            rules=rules,
        ):
            continue
        by_slot[slot].append(it)

    solved: dict[str, dict[str, Any]] = {}
    for slot in ge.ALL_SLOTS:
        cands = by_slot[slot]
        if not cands:
            continue
        cands.sort(
            key=lambda x: (
                score_item_for_hero(x, hero_spec, rules=rules),
                ge.est_ingame_es(x, rules=rules),
                str(x.get("id") or ""),
            ),
            reverse=True,
        )
        solved[slot] = cands[0]

    if hero_spec.get("keep_if_worse") and orig_valid:
        orig_score = _score_build(original_eq, hero_spec, rules=rules)
        new_score = _score_build(solved, hero_spec, rules=rules)
        if len(solved) < len(original_eq) or new_score <= orig_score:
            return dict(original_eq), "kept_original_if_worse"

    return solved, "solved"


def _parse_blessing_mode(
    raw_mode: Any,
    allow_offset_scrap: bool,
    label: str,
    errors: list[str],
) -> str:
    if allow_offset_scrap:
        return "mule"
    norm = str(raw_mode or "").strip().lower()
    if norm in _COMBAT_MODE_ALIASES:
        return "combat"
    if norm in _MULE_MODE_ALIASES:
        return "mule"
    errors.append(f"{label} 的 mode 非法：{raw_mode!r}（仅支持 combat 或 mule）")
    return "combat"


def _extract_usable_blessing_map(raw_usable: Any) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if isinstance(raw_usable, list):
        for entry in raw_usable:
            if isinstance(entry, str) and entry.strip():
                tok = rr._norm_token(entry)
                out[tok] = {"name": entry.strip()}
            elif isinstance(entry, dict):
                h_name = str(entry.get("name") or entry.get("hero") or "").strip()
                if not h_name:
                    continue
                tok = rr._norm_token(h_name)
                out[tok] = {
                    "name": h_name,
                    "combat_role": str(
                        entry.get("combat_role") or entry.get("role") or entry.get("build_role") or ""
                    ).strip(),
                    "preferred_sets": [str(s).strip() for s in (entry.get("preferred_sets") or ()) if str(s).strip()],
                    "exclude_sets": [str(s).strip() for s in (entry.get("exclude_sets") or ()) if str(s).strip()],
                    "allow_222": entry.get("allow_222"),
                    "weights": entry.get("weights") if isinstance(entry.get("weights"), dict) else None,
                }
    elif isinstance(raw_usable, dict):
        for h_name, val in raw_usable.items():
            name_s = str(h_name or "").strip()
            if not name_s:
                continue
            tok = rr._norm_token(name_s)
            if isinstance(val, str):
                out[tok] = {"name": name_s, "combat_role": val.strip()}
            elif isinstance(val, dict):
                out[tok] = {
                    "name": name_s,
                    "combat_role": str(
                        val.get("combat_role") or val.get("role") or val.get("build_role") or ""
                    ).strip(),
                    "preferred_sets": [str(s).strip() for s in (val.get("preferred_sets") or ()) if str(s).strip()],
                    "exclude_sets": [str(s).strip() for s in (val.get("exclude_sets") or ()) if str(s).strip()],
                    "allow_222": val.get("allow_222"),
                    "weights": val.get("weights") if isinstance(val.get("weights"), dict) else None,
                }
    return out


def _parse_blessing_multiplier(raw: Any, label: str, errors: list[str]) -> int:
    if raw is None or raw == "":
        return 1
    if isinstance(raw, bool):
        errors.append(f"{label} 的 multiplier 必须为 1 或 2，收到 {raw!r}")
        return 1
    try:
        fval = float(raw)
    except (TypeError, ValueError):
        errors.append(f"{label} 的 multiplier 必须为 1 或 2，收到 {raw!r}")
        return 1
    ival = int(round(fval))
    if abs(fval - ival) > 1e-6 or ival not in VALID_BLESSING_MULTIPLIERS:
        errors.append(f"{label} 的 multiplier 必须为 1 或 2，收到 {raw!r}")
        return 1
    return ival


def _collect_blessing_slot_specs(
    blessing_cfg: dict[str, Any],
) -> tuple[list[dict[str, Any]], int, list[str]]:
    """解析 6 座 30 槽星座祝福配置（支持 slots / constellations / heroes 三种格式与 1×/2× 倍率）。"""
    errors: list[str] = []
    skip_universal = bool(blessing_cfg.get("skip_universal", False))
    default_slots = rr.SKIP_UNIVERSAL_BLESSING_SLOTS if skip_universal else rr.DEFAULT_BLESSING_SLOTS
    raw_expected = blessing_cfg.get("expected_slots")
    expected_slots = rr._safe_int(raw_expected, default_slots) if raw_expected is not None else default_slots

    specs: list[dict[str, Any]] = []

    def _append_slot(
        entry: Any,
        *,
        group_constellation: str = "",
        group_zodiac: str = "",
        group_attribute: str = "",
        group_role: str = "",
        label: str = "",
    ) -> None:
        idx = len(specs)
        loc = label or f"blessing.slots[{idx}]"
        if isinstance(entry, str):
            h_name = entry.strip()
            cname = group_constellation
            zodiac_explicit = bool(group_zodiac)
            req_zodiac = rr._normalize_zodiac(group_zodiac) if group_zodiac else ""
            if not req_zodiac and cname:
                nc = rr._normalize_zodiac(cname)
                if nc in rr._CANONICAL_ZODIACS:
                    req_zodiac = nc
            specs.append(
                {
                    "slot_index": idx,
                    "constellation": cname,
                    "required_zodiac": req_zodiac,
                    "zodiac_explicit": zodiac_explicit,
                    "required_attribute": rr._normalize_element_constraint(group_attribute),
                    "required_role": rr._normalize_hero_class(group_role),
                    "multiplier": 1,
                    "hero": h_name,
                    "mode": "combat",
                    "allow_offset_scrap": False,
                    "allow_222": None,
                    "combat_role": "",
                    "preferred_sets": [],
                    "exclude_sets": [],
                }
            )
            return
        if not isinstance(entry, dict):
            errors.append(f"{loc} 必须为对象或英雄名字符串")
            return
        h_name = str(entry.get("hero") or entry.get("name") or "").strip()
        cname = str(entry.get("constellation") or group_constellation or "").strip()
        raw_zodiac = entry.get("required_zodiac")
        if raw_zodiac is None or str(raw_zodiac).strip() == "":
            raw_zodiac = entry.get("zodiac")
        if (raw_zodiac is None or str(raw_zodiac).strip() == "") and group_zodiac:
            raw_zodiac = group_zodiac
        zodiac_explicit = bool(raw_zodiac is not None and str(raw_zodiac).strip() != "")
        if zodiac_explicit:
            req_zodiac = rr._normalize_zodiac(raw_zodiac)
        else:
            nc = rr._normalize_zodiac(cname) if cname else ""
            req_zodiac = nc if nc in rr._CANONICAL_ZODIACS else ""
        raw_attr = entry.get("required_attribute")
        for k in ("attribute", "element", "required_element"):
            if raw_attr is None or str(raw_attr).strip() == "":
                raw_attr = entry.get(k)
        if (raw_attr is None or str(raw_attr).strip() == "") and group_attribute:
            raw_attr = group_attribute
        raw_role = entry.get("required_role")
        for k in ("role", "class", "required_class", "hero_class"):
            if raw_role is None or str(raw_role).strip() == "":
                raw_role = entry.get(k)
        if (raw_role is None or str(raw_role).strip() == "") and group_role:
            raw_role = group_role
        raw_mult = entry.get("multiplier")
        if raw_mult is None:
            raw_mult = entry.get("score_multiplier")
        mult = _parse_blessing_multiplier(raw_mult, loc, errors)
        allow_scrap = bool(entry.get("allow_offset_scrap", False))
        slot_mode = _parse_blessing_mode(entry.get("mode"), allow_scrap, loc, errors)
        combat_role = str(
            entry.get("combat_role") or entry.get("build_role") or entry.get("archetype") or ""
        ).strip()
        pref_sets = [str(s).strip() for s in (entry.get("preferred_sets") or ()) if str(s).strip()]
        excl_sets = [str(s).strip() for s in (entry.get("exclude_sets") or ()) if str(s).strip()]
        norm_attr = rr._normalize_element_constraint(raw_attr)
        norm_role = rr._normalize_hero_class(raw_role)
        unconfirmed_constraints: list[str] = []
        if not req_zodiac:
            unconfirmed_constraints.append("required_zodiac")
        if not norm_attr:
            unconfirmed_constraints.append("required_attribute")
        if not norm_role:
            unconfirmed_constraints.append("required_role")
        specs.append(
            {
                "slot_index": idx,
                "constellation": cname,
                "required_zodiac": req_zodiac,
                "zodiac_explicit": zodiac_explicit,
                "required_attribute": norm_attr,
                "required_role": norm_role,
                "unconfirmed_constraints": unconfirmed_constraints,
                "multiplier": mult,
                "hero": h_name,
                "mode": slot_mode,
                "allow_offset_scrap": allow_scrap,
                "allow_222": entry.get("allow_222"),
                "combat_role": combat_role,
                "preferred_sets": pref_sets,
                "exclude_sets": excl_sets,
            }
        )

    if "slots" in blessing_cfg and blessing_cfg.get("slots") is not None:
        raw_slots = blessing_cfg.get("slots")
        if not isinstance(raw_slots, list):
            errors.append("blessing.slots 必须为列表")
        else:
            for i, entry in enumerate(raw_slots):
                _append_slot(entry, label=f"blessing.slots[{i}]")
    elif "constellations" in blessing_cfg and blessing_cfg.get("constellations") is not None:
        raw_consts = blessing_cfg.get("constellations")
        if not isinstance(raw_consts, list):
            errors.append("blessing.constellations 必须为列表")
        else:
            for ci, c_entry in enumerate(raw_consts):
                if not isinstance(c_entry, dict):
                    errors.append(f"blessing.constellations[{ci}] 必须为对象")
                    continue
                if c_entry.get("skip") or (skip_universal and c_entry.get("universal")):
                    continue
                cname = str(c_entry.get("constellation") or c_entry.get("name") or "").strip()
                g_zodiac = str(c_entry.get("required_zodiac") or c_entry.get("zodiac") or "").strip()
                g_attr = str(
                    c_entry.get("required_attribute")
                    or c_entry.get("attribute")
                    or c_entry.get("element")
                    or c_entry.get("required_element")
                    or ""
                ).strip()
                g_role = str(
                    c_entry.get("required_role")
                    or c_entry.get("role")
                    or c_entry.get("class")
                    or c_entry.get("required_class")
                    or ""
                ).strip()
                group_items = c_entry.get("slots") if "slots" in c_entry else c_entry.get("heroes")
                if not isinstance(group_items, list):
                    errors.append(f"blessing.constellations[{ci}] 缺少 slots/heroes 列表")
                    continue
                for si, s_entry in enumerate(group_items):
                    _append_slot(
                        s_entry,
                        group_constellation=cname,
                        group_zodiac=g_zodiac,
                        group_attribute=g_attr,
                        group_role=g_role,
                        label=f"blessing.constellations[{ci}].slots[{si}]",
                    )
    elif "heroes" in blessing_cfg and blessing_cfg.get("heroes") is not None:
        raw_heroes = blessing_cfg.get("heroes")
        if not isinstance(raw_heroes, list):
            errors.append("blessing.heroes 必须为列表")
        else:
            for i, entry in enumerate(raw_heroes):
                _append_slot(entry, label=f"blessing.heroes[{i}]")

    return specs, expected_slots, errors


def _extract_herodata_rarities(herodata: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    if isinstance(herodata, dict):
        for name, meta in herodata.items():
            if not isinstance(meta, dict):
                continue
            r = rr._safe_int(meta.get("rarity"), 0)
            if r > 0:
                for k in (name, meta.get("name"), meta.get("code"), meta.get("id")):
                    kt = rr._norm_token(k)
                    if kt:
                        out[kt] = r
    elif isinstance(herodata, list):
        for meta in herodata:
            if not isinstance(meta, dict):
                continue
            r = rr._safe_int(meta.get("rarity"), 0)
            if r > 0:
                for k in (meta.get("name"), meta.get("code"), meta.get("id")):
                    kt = rr._norm_token(k)
                    if kt:
                        out[kt] = r
    return out


def _resolve_hero_blessing_profile(
    h_obj: dict[str, Any] | None,
    h_name: str,
    hd_profiles: dict[str, dict[str, str]],
) -> dict[str, str]:
    keys = [rr._norm_token(h_name)]
    if h_obj is not None:
        keys.extend(
            [
                rr._norm_token(h_obj.get("name")),
                rr._norm_token(h_obj.get("code")),
                rr._norm_token(h_obj.get("id")),
            ]
        )
    prof: dict[str, str] = {"zodiac": "", "attribute": "", "role": ""}
    for k in keys:
        if k and k in hd_profiles:
            prof.update({pk: pv for pk, pv in hd_profiles[k].items() if pv})
            break
    if h_obj is not None:
        if not prof["zodiac"]:
            prof["zodiac"] = rr._normalize_zodiac(h_obj.get("zodiac") or h_obj.get("constellation") or "")
        if not prof["attribute"]:
            prof["attribute"] = rr._normalize_element(h_obj.get("attribute") or h_obj.get("element") or "")
        if not prof["role"]:
            prof["role"] = rr._normalize_hero_class(h_obj.get("role") or h_obj.get("class") or h_obj.get("hero_class") or "")
    return prof


def _check_profile_against_slot(
    prof: dict[str, str],
    spec: dict[str, Any],
    *,
    strict_missing: bool,
) -> list[str]:
    mismatches: list[str] = []
    req_z = spec.get("required_zodiac") or ""
    if req_z and req_z != "any":
        actual_z = prof.get("zodiac", "")
        if actual_z:
            if actual_z != req_z:
                mismatches.append(f"星座要求 {req_z}，实际 {actual_z}")
        elif strict_missing:
            mismatches.append(f"缺少星座(zodiac)元数据，要求 {req_z}")
    req_a = spec.get("required_attribute") or ""
    if req_a and req_a != "any":
        actual_a = prof.get("attribute", "")
        if actual_a:
            if actual_a != req_a:
                mismatches.append(f"属性要求 {req_a}，实际 {actual_a}")
        elif strict_missing:
            mismatches.append(f"缺少属性(attribute)元数据，要求 {req_a}")
    req_r = spec.get("required_role") or ""
    if req_r and req_r != "any":
        actual_r = prof.get("role", "")
        if actual_r:
            if actual_r != req_r:
                mismatches.append(f"职业要求 {req_r}，实际 {actual_r}")
        elif strict_missing:
            mismatches.append(f"缺少职业(role)元数据，要求 {req_r}")
    return mismatches


def _item_stat_sum(item: dict[str, Any], stat_type: str) -> float:
    tot = 0.0
    m = item.get("main") or {}
    if m.get("type") == stat_type:
        tot += rr._safe_float(m.get("value"), 0.0)
    for sub in item.get("substats") or ():
        if isinstance(sub, dict) and sub.get("type") == stat_type:
            tot += rr._safe_float(sub.get("value"), 0.0)
    return tot


def _role_stat_alignment_score(
    eq_map: dict[str, dict[str, Any]],
    combat_role: str,
    weights: dict[str, Any] | None = None,
    *,
    rules: dict[str, Any] | None = None,
) -> float:
    if isinstance(weights, dict) and weights:
        return round(
            sum(score_item_for_hero(it, {"weights": weights}, rules=rules) for it in eq_map.values()),
            2,
        )
    totals = rr.compute_gear_stat_totals(eq_map)
    role_l = str(combat_role or "").strip().lower()
    if role_l in rr._HP_TANK_ROLES:
        val = (
            totals["hp_pct"] * 1.4
            + totals["def_pct"] * 1.1
            + totals["res_pct"] * 0.8
            + totals["spd_total"] * 1.5
            - totals["atk_pct"] * 0.8
        )
        return round(val, 2)
    if role_l in rr._HP_BRUISER_ROLES:
        val = (
            totals["hp_pct"] * 1.3
            + totals["cr_pct"] * 1.2
            + totals["cd_pct"] * 1.0
            + totals["spd_total"] * 1.4
            - totals["atk_pct"] * 0.6
        )
        return round(val, 2)
    if role_l in rr._SOUL_WEAVER_ROLES:
        val = (
            totals["hp_pct"] * 1.3
            + totals["def_pct"] * 1.0
            + totals["res_pct"] * 1.3
            + totals["spd_total"] * 1.6
            - totals["atk_pct"] * 0.8
        )
        return round(val, 2)
    if role_l in rr._OPENER_ROLES or role_l in ("control", "debuffer", "high_eff"):
        val = totals["spd_total"] * 2.5 + totals["eff_pct"] * 1.2 + totals["hp_pct"] * 0.4
        return round(val, 2)
    if role_l in rr._EXPLICIT_OFFENSE_ROLES or role_l == "bruiser":
        eff_w = 0.8 if role_l == "debuff_dps" else 0.0
        val = (
            totals["cr_pct"] * 1.4
            + totals["cd_pct"] * 1.2
            + totals["atk_pct"] * 1.2
            + totals["spd_total"] * 1.2
            + totals["eff_pct"] * eff_w
        )
        return round(val, 2)
    return round(totals["spd_total"] * 1.0 + totals["hp_pct"] * 0.3 + totals["atk_pct"] * 0.3, 2)


def _solve_blessing_combat_build(
    by_slot: dict[str, list[dict[str, Any]]],
    used_ids: set[str],
    *,
    combat_role: str = "",
    preferred_sets: set[str] | None = None,
    exclude_sets: set[str] | None = None,
    allow_222: bool = False,
    weights: dict[str, Any] | None = None,
    rules: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]] | None:
    """为实用祝福角色从剩余二档池精确求解合法实战 4+2（或显式允许时 2+2+2）最高 ES 配装。"""
    role_l = str(combat_role or "").strip().lower()
    pref_sets = {s for s in (preferred_sets or set()) if s}
    excl_sets = {s for s in (exclude_sets or set()) if s}
    is_hp_role = role_l in rr._HP_SCALING_ROLES
    is_opener = role_l in rr._OPENER_ROLES
    forbidden_right: frozenset[str] = frozenset()
    if role_l in rr._HP_BRUISER_ROLES:
        forbidden_right = rr._HP_BRUISER_FORBIDDEN_RIGHT_MAINS
    elif is_hp_role:
        forbidden_right = rr._HP_TANK_FORBIDDEN_RIGHT_MAINS

    # 按 (slot, set_name) 归桶并提取各桶最优代表件（最高 ES、HP 友好件、速度鞋）
    slot_set_best_es: dict[str, dict[str, dict[str, Any]]] = {s: {} for s in ge.ALL_SLOTS}
    slot_set_best_hp: dict[str, dict[str, dict[str, Any]]] = {s: {} for s in ge.ALL_SLOTS}
    slot_set_spd_boot: dict[str, dict[str, Any]] = {}
    es_cache: dict[str, float] = {}
    gs_cache: dict[str, float] = {}

    for slot in ge.ALL_SLOTS:
        for it in by_slot[slot]:
            iid = str(it.get("id") or "")
            if not iid or iid in used_ids:
                continue
            sn = str(it.get("set") or "").strip()
            if not sn or sn in excl_sets:
                continue
            mt = str((it.get("main") or {}).get("type") or "")
            if slot in rr._RIGHT_SLOTS and forbidden_right and mt in forbidden_right:
                continue
            if iid not in es_cache:
                es_cache[iid] = ge.est_ingame_es(it, rules=rules)
                gs_cache[iid] = ge.calc_gs(it, rules=rules)
            if sn not in slot_set_best_es[slot]:
                slot_set_best_es[slot][sn] = it
            if is_opener and slot == "Boots" and mt == "Speed" and sn not in slot_set_spd_boot:
                slot_set_spd_boot[sn] = it
            if is_hp_role:
                cur_hp = slot_set_best_hp[slot].get(sn)
                cand_hp_key = (
                    _item_stat_sum(it, "HealthPercent") - _item_stat_sum(it, "AttackPercent"),
                    es_cache[iid],
                    gs_cache[iid],
                    iid,
                )
                if cur_hp is None:
                    slot_set_best_hp[slot][sn] = it
                else:
                    cur_id = str(cur_hp.get("id") or "")
                    cur_hp_key = (
                        _item_stat_sum(cur_hp, "HealthPercent") - _item_stat_sum(cur_hp, "AttackPercent"),
                        es_cache.get(cur_id, 0.0),
                        gs_cache.get(cur_id, 0.0),
                        cur_id,
                    )
                    if cand_hp_key > cur_hp_key:
                        slot_set_best_hp[slot][sn] = it

    set4_slots: dict[str, int] = {}
    set2_slots: dict[str, int] = {}
    for slot in ge.ALL_SLOTS:
        for sn in slot_set_best_es[slot]:
            if sn in rr.FOUR_PIECE_SETS:
                set4_slots[sn] = set4_slots.get(sn, 0) + 1
            elif sn in rr.TWO_PIECE_SETS:
                set2_slots[sn] = set2_slots.get(sn, 0) + 1

    eligible_set4 = sorted(sn for sn, cnt in set4_slots.items() if cnt >= 4)
    eligible_set2 = sorted(sn for sn, cnt in set2_slots.items() if cnt >= 2)

    best_key: tuple[Any, ...] | None = None
    best_eq: dict[str, dict[str, Any]] | None = None

    def _evaluate_candidate(eq_cand: dict[str, dict[str, Any]], active_set_names: set[str], is_42: int) -> None:
        nonlocal best_key, best_eq
        if len(eq_cand) != 6:
            return
        if role_l and not rr.check_role_stat_coherence(eq_cand, role_l)["ok"]:
            return
        boots_mt = str((eq_cand["Boots"].get("main") or {}).get("type") or "")
        opener_tier = 1 if (not is_opener or boots_mt == "Speed") else 0
        pref_tier = 1 if (pref_sets and bool(pref_sets & active_set_names)) else 0
        tot_es = round(sum(es_cache[str(it["id"])] for it in eq_cand.values()), 2)
        tot_gs = round(sum(gs_cache[str(it["id"])] for it in eq_cand.values()), 2)
        align = _role_stat_alignment_score(eq_cand, role_l, weights, rules=rules)
        id_tuple = tuple(str(eq_cand[s].get("id") or "") for s in ge.ALL_SLOTS)
        key = (opener_tier, pref_tier, tot_es, tot_gs, align, is_42, id_tuple)
        if best_key is None or key > best_key:
            best_key = key
            best_eq = dict(eq_cand)

    def _try_slot_assignment(slot_set_map: dict[str, str], active_set_names: set[str], is_42: int) -> None:
        base_eq: dict[str, dict[str, Any]] = {}
        for slot in ge.ALL_SLOTS:
            sn = slot_set_map[slot]
            if is_opener and slot == "Boots" and sn in slot_set_spd_boot:
                base_eq[slot] = slot_set_spd_boot[sn]
            else:
                base_eq[slot] = slot_set_best_es[slot][sn]
        if not role_l or rr.check_role_stat_coherence(base_eq, role_l)["ok"]:
            _evaluate_candidate(base_eq, active_set_names, is_42)
            return
        if is_hp_role:
            alt_options = [
                (
                    [slot_set_best_es[slot][slot_set_map[slot]]]
                    if str(slot_set_best_es[slot][slot_set_map[slot]].get("id"))
                    == str(slot_set_best_hp[slot][slot_set_map[slot]].get("id"))
                    else [
                        slot_set_best_es[slot][slot_set_map[slot]],
                        slot_set_best_hp[slot][slot_set_map[slot]],
                    ]
                )
                for slot in ge.ALL_SLOTS
            ]
            for combo in itertools.product(*alt_options):
                cand = {slot: combo[idx] for idx, slot in enumerate(ge.ALL_SLOTS)}
                _evaluate_candidate(cand, active_set_names, is_42)

    # 1) 精确枚举全部合法 4+2 套装组合（13×9×15 上界，通常 <200 次）
    if eligible_set4 and eligible_set2:
        for set4 in eligible_set4:
            for four_slots in itertools.combinations(ge.ALL_SLOTS, 4):
                if any(set4 not in slot_set_best_es[s] for s in four_slots):
                    continue
                two_slots = tuple(s for s in ge.ALL_SLOTS if s not in four_slots)
                for set2 in eligible_set2:
                    if set2 not in slot_set_best_es[two_slots[0]] or set2 not in slot_set_best_es[two_slots[1]]:
                        continue
                    slot_set_map = {s: set4 for s in four_slots}
                    slot_set_map[two_slots[0]] = set2
                    slot_set_map[two_slots[1]] = set2
                    _try_slot_assignment(slot_set_map, {set4, set2}, 1)

    # 2) 仅在显式 allow_222=True 时接受合法 2+2+2 三套两件套组合
    if allow_222 and eligible_set2:
        for pair1, pair2, pair3 in _SLOT_PAIR_PARTITIONS:
            pair_choices: list[list[tuple[str, float]]] = []
            feasible = True
            for sa, sb in (pair1, pair2, pair3):
                common_s2: list[tuple[str, float]] = []
                for sn in eligible_set2:
                    if sn in slot_set_best_es[sa] and sn in slot_set_best_es[sb]:
                        item_a = slot_set_spd_boot[sn] if (is_opener and sa == "Boots" and sn in slot_set_spd_boot) else slot_set_best_es[sa][sn]
                        item_b = slot_set_spd_boot[sn] if (is_opener and sb == "Boots" and sn in slot_set_spd_boot) else slot_set_best_es[sb][sn]
                        pair_es = es_cache[str(item_a["id"])] + es_cache[str(item_b["id"])]
                        if pref_sets and sn in pref_sets:
                            pair_es += 0.01
                        common_s2.append((sn, pair_es))
                if not common_s2:
                    feasible = False
                    break
                common_s2.sort(key=lambda kv: (kv[1], kv[0]), reverse=True)
                pair_choices.append(common_s2[:3])
            if not feasible:
                continue
            for (s1, _), (s2, _), (s3, _) in itertools.product(pair_choices[0], pair_choices[1], pair_choices[2]):
                slot_set_map = {
                    pair1[0]: s1,
                    pair1[1]: s1,
                    pair2[0]: s2,
                    pair2[1]: s2,
                    pair3[0]: s3,
                    pair3[1]: s3,
                }
                _try_slot_assignment(slot_set_map, {s1, s2, s3}, 0)

    return best_eq


def fill_blessing_slots(
    plan_data: dict[str, Any],
    available_items: list[dict[str, Any]],
    blessing_cfg: dict[str, Any],
    locked_hero_tokens: set[str],
    *,
    herodata: dict[str, Any] | list[dict[str, Any]] | None = None,
    rules: dict[str, Any] | None = None,
    pure_mule_heroes: list[str] | tuple[str, ...] | None = None,
    usable_blessing_heroes: Any = None,
    allow_222: bool = False,
    zh_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Phase B：严格后置 6 座 30 槽星座祝福填槽（实用角色强制 4+2 实战套装与定位自洽，仅显式 pure_mule_heroes 放行纯散件，严禁静默降级）。"""
    slot_specs, expected_slots, cfg_errors = _collect_blessing_slot_specs(blessing_cfg)
    if cfg_errors:
        raise RegearPipelineError(
            "INVALID_BLESSING_CONFIG",
            "Phase B 星座祝福配置非法：" + "；".join(cfg_errors),
            {"errors": cfg_errors},
        )

    heroes_list = [h for h in (plan_data.get("heroes") or ()) if isinstance(h, dict)]
    hero_by_tok: dict[str, dict[str, Any]] = {}
    for h in heroes_list:
        for k in (h.get("id"), h.get("name")):
            tok = rr._norm_token(k)
            if tok:
                hero_by_tok[tok] = h

    hd_profiles = rr._extract_herodata_profiles(herodata)
    hd_rarities = _extract_herodata_rarities(herodata)

    merged_mule_list: list[str] = [str(x).strip() for x in (pure_mule_heroes or ()) if str(x).strip()]
    for x in blessing_cfg.get("pure_mule_heroes") or ():
        if str(x).strip():
            merged_mule_list.append(str(x).strip())
    pure_mule_tokens = rr._build_protected_tokens(merged_mule_list, [], zh_map=zh_map)

    usable_cfg_map = _extract_usable_blessing_map(usable_blessing_heroes)
    usable_cfg_map.update(_extract_usable_blessing_map(blessing_cfg.get("usable_blessing_heroes")))
    global_allow_222 = bool(allow_222 or blessing_cfg.get("allow_222", False))

    max_gs = rr._safe_float(blessing_cfg.get("max_item_gs"), DEFAULT_BLESSING_MAX_GS)
    max_spd = rr._safe_float(blessing_cfg.get("max_item_spd"), DEFAULT_BLESSING_MAX_SPD)

    by_slot: dict[str, list[dict[str, Any]]] = {s: [] for s in ge.ALL_SLOTS}
    for it in available_items:
        if ge.is_in_storage(it):
            continue
        slot = str(it.get("gear") or "")
        if slot not in by_slot:
            continue
        if ge.calc_gs(it, rules=rules) > max_gs or ge.spd_sub(it) > max_spd:
            continue
        by_slot[slot].append(it)
    for slot in ge.ALL_SLOTS:
        by_slot[slot].sort(
            key=lambda x: (ge.est_ingame_es(x, rules=rules), ge.calc_gs(x, rules=rules), str(x.get("id") or "")),
            reverse=True,
        )

    plan_items_idx = rr._index_items(plan_data)
    used_hero_tokens: set[str] = set()
    resolved_slots: list[dict[str, Any]] = []
    pending_auto_slots: list[dict[str, Any]] = []
    unfilled_slots: list[dict[str, Any]] = []
    usable_blessing_unfilled: list[dict[str, Any]] = []
    unconfirmed_constraint_slots: list[dict[str, Any]] = []
    warnings: list[str] = []

    # 0) 对未识别/未声明 (None) 的槽位约束输出显式未确认提醒，严禁静默当作无约束
    for spec in slot_specs:
        missing_c = list(spec.get("unconfirmed_constraints") or ())
        if missing_c:
            unconfirmed_constraint_slots.append(
                {
                    "slot_index": spec["slot_index"],
                    "constellation": spec["constellation"],
                    "hero": spec.get("hero") or "",
                    "missing_constraints": missing_c,
                }
            )
            warnings.append(
                f"未确认槽位约束: 槽位#{spec['slot_index']}({spec['constellation'] or '未命名'}) "
                f"缺少 {','.join(missing_c)}，请实屏核实属性/职业/星座图标，严禁静默当作无约束"
            )

    # 1) 先校验并锁定显式指定英雄的槽位
    for spec in slot_specs:
        h_name = str(spec.get("hero") or "").strip()
        if not h_name:
            pending_auto_slots.append(spec)
            continue
        h_tok = rr._norm_token(h_name)
        h_obj = hero_by_tok.get(h_tok)
        canon_tok = rr._norm_token(h_obj.get("id") or h_obj.get("name")) if h_obj else h_tok
        if h_tok in locked_hero_tokens or canon_tok in locked_hero_tokens:
            raise RegearPipelineError(
                "BLESSING_LOCKED_HERO_CONFLICT",
                f"Phase B 祝福英雄 {h_name} 与已锁定战斗/PvE/星座作战英雄冲突",
                {"hero": h_name, "constellation": spec["constellation"]},
            )
        if h_tok in used_hero_tokens or canon_tok in used_hero_tokens:
            raise RegearPipelineError(
                "BLESSING_DUPLICATE_HERO",
                f"Phase B 祝福英雄 {h_name} 在多个祝福槽位中重复出现",
                {"hero": h_name, "constellation": spec["constellation"]},
            )
        prof = _resolve_hero_blessing_profile(h_obj, h_name, hd_profiles)
        mismatches = _check_profile_against_slot(prof, spec, strict_missing=False)
        if mismatches:
            raise RegearPipelineError(
                "BLESSING_SLOT_CONSTRAINT_MISMATCH",
                f"Phase B 祝福槽 {spec['constellation'] or spec['slot_index']} 英雄 {h_name} 不满足槽位限制："
                + "；".join(mismatches),
                {
                    "hero": h_name,
                    "constellation": spec["constellation"],
                    "required_zodiac": spec["required_zodiac"],
                    "required_attribute": spec["required_attribute"],
                    "required_role": spec["required_role"],
                    "actual_profile": prof,
                },
            )
        if h_obj is None:
            h_obj = {"id": f"blessing-{h_tok}", "name": h_name, "equipment": {}}
            plan_data.setdefault("heroes", []).append(h_obj)
            hero_by_tok[h_tok] = h_obj
            canon_tok = rr._norm_token(h_obj["id"])
        used_hero_tokens.add(h_tok)
        used_hero_tokens.add(canon_tok)
        resolved_slots.append({**spec, "hero_obj": h_obj, "hero_name": str(h_obj.get("name") or h_name), "auto_selected": False})

    # 2) 按 MRV（最少候选槽优先）+ 2× 倍率优先为未指定英雄的槽位自动过滤选人
    if pending_auto_slots:
        remaining_specs = list(pending_auto_slots)

        def _eligible_heroes_for(sp: dict[str, Any]) -> list[dict[str, Any]]:
            cands: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for h_obj in heroes_list:
                h_name = str(h_obj.get("name") or h_obj.get("id") or "").strip()
                if not h_name:
                    continue
                ht = rr._norm_token(h_name)
                ct = rr._norm_token(h_obj.get("id") or h_name)
                if ct in seen_ids or ht in locked_hero_tokens or ct in locked_hero_tokens:
                    continue
                if ht in used_hero_tokens or ct in used_hero_tokens:
                    continue
                prof = _resolve_hero_blessing_profile(h_obj, h_name, hd_profiles)
                if _check_profile_against_slot(prof, sp, strict_missing=True):
                    continue
                seen_ids.add(ct)
                cands.append(h_obj)
            cands.sort(
                key=lambda ho: (
                    0 if len(rr._extract_hero_equipment(ho, plan_items_idx)) == 0 else 1,
                    -(
                        hd_rarities.get(rr._norm_token(ho.get("name")), 0)
                        or hd_rarities.get(rr._norm_token(ho.get("code")), 0)
                        or rr._safe_int(ho.get("rarity"), 0)
                    ),
                    rr._norm_token(ho.get("name") or ho.get("id")),
                )
            )
            return cands

        while remaining_specs:
            scored = [(_eligible_heroes_for(sp), sp) for sp in remaining_specs]
            scored.sort(key=lambda pair: (len(pair[0]), -pair[1]["multiplier"], pair[1]["slot_index"]))
            best_cands, chosen_spec = scored[0]
            remaining_specs.remove(chosen_spec)
            if not best_cands:
                unfilled_slots.append(
                    {
                        "slot_index": chosen_spec["slot_index"],
                        "constellation": chosen_spec["constellation"],
                        "required_zodiac": chosen_spec["required_zodiac"],
                        "required_attribute": chosen_spec["required_attribute"],
                        "required_role": chosen_spec["required_role"],
                        "multiplier": chosen_spec["multiplier"],
                        "reason": "NO_ELIGIBLE_HERO",
                    }
                )
                continue
            picked_hero = best_cands[0]
            p_name = str(picked_hero.get("name") or picked_hero.get("id") or "").strip()
            used_hero_tokens.add(rr._norm_token(p_name))
            used_hero_tokens.add(rr._norm_token(picked_hero.get("id") or p_name))
            resolved_slots.append({**chosen_spec, "hero_obj": picked_hero, "hero_name": p_name, "auto_selected": True})

    # 3) 区分「实用角色（mode=combat，默认强制 4+2）」与「纯仓管挂件（显式白名单才允许散件）」
    effective_mule_names: list[str] = list(merged_mule_list)
    for rslot in resolved_slots:
        h_obj = rslot["hero_obj"]
        h_name = rslot["hero_name"]
        h_tok = rr._norm_token(h_name)
        h_zh = rr._resolve_hero_zh(h_obj, zh_map=zh_map)
        is_mule = (
            rslot.get("mode") == "mule"
            or bool(rslot.get("allow_offset_scrap"))
            or rr._is_hero_in_tokens(h_obj, h_zh, pure_mule_tokens)
        )
        rslot["effective_mode"] = "mule" if is_mule else "combat"
        if is_mule and h_name not in effective_mule_names:
            effective_mule_names.append(h_name)
        u_cfg = usable_cfg_map.get(h_tok) or {}
        eff_combat_role = (
            str(rslot.get("combat_role") or "").strip()
            or str(u_cfg.get("combat_role") or "").strip()
            or rr._resolve_combat_role(h_obj, h_name, None, hd_profiles)
        )
        rslot["effective_combat_role"] = eff_combat_role
        rslot["effective_allow_222"] = (
            bool(rslot["allow_222"])
            if rslot.get("allow_222") is not None
            else (
                bool(u_cfg["allow_222"])
                if u_cfg.get("allow_222") is not None
                else global_allow_222
            )
        )
        rslot["effective_preferred_sets"] = set(rslot.get("preferred_sets") or ()) | set(
            u_cfg.get("preferred_sets") or ()
        )
        rslot["effective_exclude_sets"] = set(rslot.get("exclude_sets") or ()) | set(
            u_cfg.get("exclude_sets") or ()
        )
        rslot["effective_weights"] = u_cfg.get("weights")

    # 实用角色优先分配（保护完整 4+2 套装不被纯仓管散件拆散），同类内按 2× 倍率降序
    resolved_slots.sort(
        key=lambda item: (0 if item["effective_mode"] == "combat" else 1, -item["multiplier"], item["slot_index"])
    )
    used_ids: set[str] = set()
    slots_out_by_idx: list[tuple[int, dict[str, Any]]] = []
    total_es = 0.0
    raw_total_es = 0.0
    per_const_es: dict[str, float] = {}

    for rslot in resolved_slots:
        h_obj = rslot["hero_obj"]
        h_name = rslot["hero_name"]
        cname = rslot["constellation"]
        mult = rslot["multiplier"]
        eff_mode = rslot["effective_mode"]
        eff_role = rslot["effective_combat_role"]
        eff_allow_222 = bool(rslot["effective_allow_222"])

        assigned: dict[str, dict[str, Any]] = {}
        if eff_mode == "combat":
            solved = _solve_blessing_combat_build(
                by_slot,
                used_ids,
                combat_role=eff_role,
                preferred_sets=rslot["effective_preferred_sets"],
                exclude_sets=rslot["effective_exclude_sets"],
                allow_222=eff_allow_222,
                weights=rslot["effective_weights"],
                rules=rules,
            )
            if solved is None:
                req_desc = "4+2 或 2+2+2" if eff_allow_222 else "4+2"
                warn_msg = (
                    f"Phase B 实用祝福角色 {h_name}（槽位 {cname or rslot['slot_index']}，"
                    f"定位={eff_role or 'combat'}）在剩余二档装备池中无法凑出合法 {req_desc} 实战套装，"
                    "已按铁律拒绝静默塞散件并记入 usable_blessing_unfilled"
                )
                warnings.append(warn_msg)
                unfilled_entry = {
                    "slot_index": rslot["slot_index"],
                    "constellation": cname,
                    "required_zodiac": rslot["required_zodiac"],
                    "required_attribute": rslot["required_attribute"],
                    "required_role": rslot["required_role"],
                    "multiplier": mult,
                    "hero": h_name,
                    "mode": "combat",
                    "combat_role": eff_role,
                    "allow_222": eff_allow_222,
                    "reason": "NO_VALID_COMBAT_SET",
                    "message": warn_msg,
                }
                usable_blessing_unfilled.append(unfilled_entry)
                unfilled_slots.append(unfilled_entry)
                continue
            assigned = solved
        else:
            for slot in ge.ALL_SLOTS:
                picked = None
                for cand in by_slot[slot]:
                    cid = str(cand.get("id") or "")
                    if cid and cid not in used_ids:
                        picked = cand
                        break
                if picked is not None:
                    assigned[slot] = picked

        # 确认拿到有效配装后，再清理该英雄此前穿戴的旧件归属，避免 Check #1 归属不一致
        prev_eq = rr._extract_hero_equipment(h_obj, plan_items_idx)
        for old_it in prev_eq.values():
            oid = str(old_it.get("id") or "")
            if oid and oid in plan_items_idx:
                plan_items_idx[oid]["equippedById"] = None
                plan_items_idx[oid]["equippedByName"] = None

        for slot, picked in assigned.items():
            cid = str(picked.get("id") or "")
            if cid:
                used_ids.add(cid)
                if cid in plan_items_idx:
                    plan_items_idx[cid]["equippedById"] = str(h_obj.get("id") or "")
                    plan_items_idx[cid]["equippedByName"] = str(h_obj.get("name") or "")
        h_obj["equipment"] = assigned
        set_info = rr.analyze_equipment_sets(assigned)
        raw_es = round(sum(ge.est_ingame_es(it, rules=rules) for it in assigned.values()), 1)
        weighted_es = round(raw_es * mult, 1)
        raw_total_es = round(raw_total_es + raw_es, 1)
        total_es = round(total_es + weighted_es, 1)
        ckey = cname or rslot["required_zodiac"] or "unknown"
        per_const_es[ckey] = round(per_const_es.get(ckey, 0.0) + weighted_es, 1)
        slot_record: dict[str, Any] = {
            "constellation": cname,
            "required_zodiac": rslot["required_zodiac"],
            "required_attribute": rslot["required_attribute"],
            "required_role": rslot["required_role"],
            "multiplier": mult,
            "hero": h_name,
            "auto_selected": rslot["auto_selected"],
            "mode": eff_mode,
            "allow_offset_scrap": eff_mode == "mule",
            "allow_222": eff_allow_222,
            "combat_role": eff_role,
            "set_pattern": set_info["set_pattern"],
            "active_sets": rr._compute_active_sets(assigned, rules=rules),
            "equipped_count": len(assigned),
            "raw_es": raw_es,
            "expected_es": weighted_es,
        }
        slots_out_by_idx.append((rslot["slot_index"], slot_record))

    slots_out_by_idx.sort(key=lambda pair: pair[0])
    slots_out = [pair[1] for pair in slots_out_by_idx]

    return {
        "expected_slots": expected_slots,
        "skip_universal": bool(blessing_cfg.get("skip_universal", False)),
        "nightmare_min_es": rr.BLESSING_NIGHTMARE_MIN_ES,
        "total_es": total_es,
        "raw_total_es": raw_total_es,
        "per_constellation_es": per_const_es,
        "slots": slots_out,
        "unfilled_slots": unfilled_slots,
        "usable_blessing_unfilled": usable_blessing_unfilled,
        "unconfirmed_constraint_slots": unconfirmed_constraint_slots,
        "warnings": warnings,
        "pure_mule_heroes": effective_mule_names,
        "allow_222": global_allow_222,
        "require_4_plus_2": True,
        "used_item_ids": sorted(used_ids),
    }


def _atomic_write_json(path: str, payload: Any) -> str:
    resolved = assert_safe_output_path(path)
    parent = os.path.dirname(resolved)
    if parent:
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".e7_regear_", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, resolved)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    return resolved


def run_regear_pipeline(
    base_data: dict[str, Any],
    policy: dict[str, Any],
    *,
    raw_data: dict[str, Any] | None = None,
    herodata: dict[str, Any] | list[dict[str, Any]] | None = None,
    rules: dict[str, Any] | None = None,
    solver_fn: Callable[..., dict[str, dict[str, Any]]] | None = None,
    dry_run: bool = True,
    out_plan: str = "",
    out_audit_json: str = "",
    out_html: str = "",
    fribbels_dir: str | None = None,
) -> dict[str, Any]:
    """执行声明式策略多波次配装编排 + Phase B 实用角色 4+2 优先祝福填槽 + Step 6 变换石筛出 + 15 项机械硬门禁自检。"""
    if out_plan:
        assert_safe_output_path(out_plan)

    pol_check = validate_policy(policy)
    if not pol_check["ok"]:
        raise RegearPipelineError(
            "POLICY_VALIDATION_FAILED",
            "策略 JSON 校验失败：" + "；".join(pol_check["errors"]),
            pol_check,
        )

    if not isinstance(base_data, dict) or not isinstance(base_data.get("items"), list):
        raise RegearPipelineError("INVALID_BASE_DATA", "基准导出 JSON 缺少合法 items 列表")

    exclude_storage = bool(policy.get("exclude_storage", True))
    raw_items_idx = rr._index_items(raw_data) if isinstance(raw_data, dict) else {}
    raw_storage_ids = {iid for iid, it in raw_items_idx.items() if ge.is_in_storage(it)}
    base_items_idx = rr._index_items(base_data)
    all_storage_ids = raw_storage_ids | {iid for iid, it in base_items_idx.items() if ge.is_in_storage(it)}

    if dry_run:
        non_storage_count = sum(1 for iid in base_items_idx if iid not in all_storage_ids)
        return {
            "mode": "dry-run",
            "ok": True,
            "policy_validation": pol_check,
            "base_hero_count": len(base_data.get("heroes") or ()),
            "base_item_count": len(base_items_idx),
            "storage_excluded_count": len(all_storage_ids),
            "available_pool_estimate": non_storage_count,
            "written_files": {},
        }

    # 深拷贝只读隔离，绝不修改输入对象
    plan_data = copy.deepcopy(base_data)
    plan_items_idx = rr._index_items(plan_data)
    _, plan_hero_by_key = rr._collect_hero_map(plan_data)
    base_heroes, _ = rr._collect_hero_map(base_data)

    pve_list = list(policy.get("pve_protected") or ge.DEFAULT_PVE_PROTECTED)
    prot_heroes_list = list(policy.get("protected_heroes") or ())
    prot_item_ids = {str(i).strip() for i in (policy.get("protected_item_ids") or ()) if str(i).strip()}
    pure_bag_list = list(policy.get("pure_bag_heroes") or ())
    pure_bag_max_gs = rr._safe_float(policy.get("pure_bag_max_gs"), rr.DEFAULT_PURE_BAG_MAX_GS)

    meta_hd, zh_map = ge.load_fribbels_meta(fribbels_dir)
    pve_tokens = rr._build_protected_tokens(pve_list, [], zh_map=zh_map)
    prot_hero_tokens = rr._build_protected_tokens(prot_heroes_list, [], zh_map=zh_map)
    locked_hero_tokens = pve_tokens | prot_hero_tokens

    # 记录基准装备归属与 PvE 零改动快照
    base_owner_map: dict[str, str] = {}
    pve_baseline_eq: dict[str, dict[str, str]] = {}
    locked_item_ids: set[str] = set(prot_item_ids)
    if exclude_storage:
        locked_item_ids.update(all_storage_ids)

    raw_equipped_ids: set[str] = set()
    if isinstance(raw_data, dict):
        for rh in raw_data.get("heroes") or ():
            if isinstance(rh, dict):
                for it in rr._extract_hero_equipment(rh, raw_items_idx).values():
                    if it.get("id"):
                        raw_equipped_ids.add(str(it["id"]))
        for iid, it in raw_items_idx.items():
            if it.get("equippedById") or it.get("ingameEquippedId"):
                raw_equipped_ids.add(iid)

    for bh in base_heroes:
        b_tok = rr._norm_token(bh.get("name") or bh.get("id"))
        beq = rr._extract_hero_equipment(bh, base_items_idx)
        for slot, it in beq.items():
            iid = str(it.get("id") or "")
            if iid:
                base_owner_map[iid] = b_tok
        if rr._is_hero_in_tokens(bh, rr._resolve_hero_zh(bh, zh_map=zh_map), locked_hero_tokens):
            pve_baseline_eq[b_tok] = {s: str((beq.get(s) or {}).get("id") or "") for s in ge.ALL_SLOTS}
            for it in beq.values():
                if it.get("id"):
                    locked_item_ids.add(str(it["id"]))

    # 同步登记策略中纯背包角色与理据表
    rationales_map: dict[str, Any] = {
        "title": str(policy.get("title") or rr.DEFAULT_REPORT_TITLE),
        "heroes": {},
        "mechanic_rules": dict(policy.get("mechanic_rules") or {}),
    }
    hero_waves_map: dict[str, int] = {}
    wave_decisions: list[dict[str, Any]] = []

    sorted_waves = sorted(policy.get("waves") or (), key=lambda w: int(w.get("wave", 999)))
    for w_cfg in sorted_waves:
        w_num = int(w_cfg["wave"])
        for h_spec in w_cfg.get("heroes") or ():
            h_name = str(h_spec["name"]).strip()
            h_tok = rr._norm_token(h_name)
            hero_waves_map[h_name] = w_num
            if h_spec.get("pure_bag_only") and h_name not in pure_bag_list:
                pure_bag_list.append(h_name)
            rationales_map["heroes"][h_name] = {
                "wave": w_num,
                "tier": h_spec.get("tier", ""),
                "role": h_spec.get("role", ""),
                "rationale": h_spec.get("rationale", ""),
                "tradeoffs": h_spec.get("tradeoffs", ""),
                "verify_notes": h_spec.get("verify_notes", ""),
                "zero_crit": bool(h_spec.get("zero_crit", False)),
                "max_cr": h_spec.get("max_cr"),
                "required_min_def": h_spec.get("required_min_def"),
            }
            if h_tok in locked_hero_tokens:
                raise RegearPipelineError(
                    "PVE_LOCK_VIOLATION",
                    f"波次 {w_num} 尝试重配受保护/PvE 锁定英雄 {h_name}",
                    {"wave": w_num, "hero": h_name},
                )
            h_obj = plan_hero_by_key.get(h_tok)
            if h_obj is None:
                wave_decisions.append({"wave": w_num, "hero": h_name, "action": "skipped_missing"})
                continue

            old_eq = rr._extract_hero_equipment(h_obj, plan_items_idx)
            avail_pool = [
                it for iid, it in plan_items_idx.items()
                if iid not in locked_item_ids and (not exclude_storage or not ge.is_in_storage(it))
            ]
            avail_ids = {str(it["id"]) for it in avail_pool if it.get("id")}
            effective_spec = dict(h_spec)
            if effective_spec.get("pure_bag_only") and effective_spec.get("max_item_gs") is None:
                effective_spec["max_item_gs"] = pure_bag_max_gs

            if solver_fn is not None:
                new_eq = solver_fn(h_obj, avail_pool, effective_spec, original_eq=old_eq)
                decision = "custom_solver"
            else:
                new_eq, decision = solve_hero_build(
                    h_obj,
                    avail_pool,
                    effective_spec,
                    original_eq=old_eq,
                    available_ids=avail_ids,
                    base_owner_map=base_owner_map,
                    raw_equipped_ids=raw_equipped_ids,
                    rules=rules,
                )

            # 清理被替换旧装的归属并锁定新穿戴装
            new_ids = {str(it.get("id") or "") for it in new_eq.values() if it.get("id")}
            for old_it in old_eq.values():
                oid = str(old_it.get("id") or "")
                if oid and oid not in new_ids and oid in plan_items_idx:
                    plan_items_idx[oid]["equippedById"] = None
                    plan_items_idx[oid]["equippedByName"] = None
            for slot, nit in new_eq.items():
                nid = str(nit.get("id") or "")
                if nid:
                    locked_item_ids.add(nid)
                    if nid in plan_items_idx:
                        plan_items_idx[nid]["equippedById"] = str(h_obj.get("id") or "")
                        plan_items_idx[nid]["equippedByName"] = str(h_obj.get("name") or "")
            h_obj["equipment"] = new_eq
            _recompute_hero_stats_simple(h_obj, old_eq, new_eq, rules=rules)
            locked_hero_tokens.add(h_tok)
            wave_decisions.append(
                {"wave": w_num, "hero": h_name, "action": decision, "equipped_count": len(new_eq)}
            )

    # 锁定所有未被当前策略触及的其他角色身上仍在穿的装，防止同件装双穿冲突
    for h_obj in plan_data.get("heroes") or ():
        if not isinstance(h_obj, dict):
            continue
        ht = rr._norm_token(h_obj.get("name") or h_obj.get("id"))
        if ht in locked_hero_tokens:
            continue
        cur_eq = rr._extract_hero_equipment(h_obj, plan_items_idx)
        cleaned_eq: dict[str, dict[str, Any]] = {}
        for slot, it in cur_eq.items():
            iid = str(it.get("id") or "")
            if iid and iid not in locked_item_ids:
                cleaned_eq[slot] = it
        h_obj["equipment"] = cleaned_eq

    # 硬断言：PvE 与受保护角色 0 改动
    for b_tok, expected_slots in pve_baseline_eq.items():
        ph_obj = plan_hero_by_key.get(b_tok)
        peq = rr._extract_hero_equipment(ph_obj, plan_items_idx) if ph_obj else {}
        actual_slots = {s: str((peq.get(s) or {}).get("id") or "") for s in ge.ALL_SLOTS}
        if actual_slots != expected_slots:
            raise RegearPipelineError(
                "PVE_LOCK_ASSERTION_FAILED",
                f"锁定角色 {b_tok} 装备发生意外变更，已中止流水线",
                {"hero": b_tok, "expected": expected_slots, "actual": actual_slots},
            )

    # 星座作战队也加入锁定，禁止 Phase B 祝福覆盖
    constellations_data = policy.get("constellations") if isinstance(policy.get("constellations"), dict) else None
    if constellations_data:
        for members in rr._extract_constellation_teams(constellations_data).values():
            for mem in members:
                locked_hero_tokens.add(rr._norm_token(mem["hero"]))

    # Phase B：严格后置 6 座 30 槽星座祝福填槽（实用角色默认强制 4+2 实战套装与定位自洽，仅显式 pure_mule_heroes 允许散件）
    top_pure_mules = [str(x).strip() for x in (policy.get("pure_mule_heroes") or ()) if str(x).strip()]
    top_usable_blessing = policy.get("usable_blessing_heroes")
    policy_allow_222 = bool(policy.get("allow_222", False))
    policy_require_42 = bool(policy.get("require_4_plus_2", False))
    blessing_data_for_audit: dict[str, Any] | None = None
    blessing_cfg = policy.get("blessing")
    if isinstance(blessing_cfg, dict) and blessing_cfg.get("enabled"):
        effective_herodata = herodata if herodata is not None else (meta_hd if meta_hd else None)
        # 收集当前所有未穿戴且非保管箱的剩余件
        currently_equipped: set[str] = set()
        for h_obj in plan_data.get("heroes") or ():
            if isinstance(h_obj, dict):
                for it in rr._extract_hero_equipment(h_obj, plan_items_idx).values():
                    if it.get("id"):
                        currently_equipped.add(str(it["id"]))
        remaining_items = [
            it for iid, it in plan_items_idx.items()
            if iid not in currently_equipped and iid not in locked_item_ids and not ge.is_in_storage(it)
        ]
        blessing_data_for_audit = fill_blessing_slots(
            plan_data,
            remaining_items,
            blessing_cfg,
            locked_hero_tokens,
            herodata=effective_herodata,
            rules=rules,
            pure_mule_heroes=top_pure_mules,
            usable_blessing_heroes=top_usable_blessing,
            allow_222=policy_allow_222,
            zh_map=zh_map,
        )
        for bslot in blessing_data_for_audit.get("slots") or ():
            bh_name = str(bslot.get("hero") or "").strip()
            if bh_name and bh_name not in rationales_map["heroes"]:
                rationales_map["heroes"][bh_name] = {
                    "tier": "BENCH" if bslot.get("mode") == "mule" else "T2",
                    "role": str(bslot.get("combat_role") or ""),
                    "mode": str(bslot.get("mode") or "combat"),
                    "allow_offset_scrap": bool(bslot.get("allow_offset_scrap", False)),
                    "allow_222": bool(bslot.get("allow_222", False)),
                    "rationale": (
                        "显式纯仓管祝福挂件（白名单放行高 ES 散件）"
                        if bslot.get("mode") == "mule"
                        else f"实用祝福角色（Phase B 实战套装 {bslot.get('set_pattern', '4+2')} 优先）"
                    ),
                }

    # Step 6：严格 totGS>=0 定位契合变换石筛出 + 15 项机械硬门禁自检
    step6_cfg = policy.get("step6_mod_gems") if isinstance(policy.get("step6_mod_gems"), dict) else {}
    gem_inventory = step6_cfg.get("gem_inventory") if isinstance(step6_cfg.get("gem_inventory"), dict) else None
    exemptions = policy.get("exemptions")
    all_pure_mules = list(top_pure_mules)
    if isinstance(blessing_data_for_audit, dict):
        for mh in blessing_data_for_audit.get("pure_mule_heroes") or ():
            if mh not in all_pure_mules:
                all_pure_mules.append(mh)
    eff_allow_222 = policy_allow_222 or bool((blessing_data_for_audit or {}).get("allow_222", False))

    report_data = rr.build_regear_report_data(
        base_data,
        plan_data,
        raw_data=raw_data,
        rationales=rationales_map,
        pve_protected=pve_list,
        hero_waves=hero_waves_map,
        rules=rules,
        gem_inventory=gem_inventory,
        fribbels_dir=fribbels_dir,
        title=str(policy.get("title") or rr.DEFAULT_REPORT_TITLE),
        protected_heroes=prot_heroes_list,
        protected_item_ids=prot_item_ids,
        pure_bag_heroes=pure_bag_list,
        pure_bag_max_gs=pure_bag_max_gs,
        constellations_data=constellations_data,
        herodata=herodata,
        blessing_data=blessing_data_for_audit,
        exempt_heroes=exemptions,
        mechanic_rules=policy.get("mechanic_rules"),
        pure_mule_heroes=all_pure_mules,
        allow_222=eff_allow_222,
        require_4_plus_2=policy_require_42,
    )

    written_files: dict[str, str] = {}
    if out_plan:
        written_files["plan"] = _atomic_write_json(out_plan, plan_data)
    if out_audit_json:
        written_files["audit_json"] = rr._write_text_file(
            out_audit_json,
            json.dumps(
                report_data["audit"]
                | {
                    "summary": report_data["summary"],
                    "wave_decisions": wave_decisions,
                    "blessing": blessing_data_for_audit,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    if out_html:
        html_doc = rr.render_regear_html(report_data, title=report_data["title"])
        written_files["html"] = rr._write_text_file(out_html, html_doc)

    return {
        "mode": "execute",
        "ok": report_data["audit"]["ok"],
        "verdict": report_data["audit"]["verdict"],
        "p0_count": report_data["audit"]["p0_count"],
        "p1_count": report_data["audit"]["p1_count"],
        "p2_count": report_data["audit"]["p2_count"],
        "wave_decisions": wave_decisions,
        "blessing": blessing_data_for_audit,
        "mod_gems": report_data["mod_gems"],
        "audit": report_data["audit"],
        "summary": report_data["summary"],
        "written_files": written_files,
        "plan_data": plan_data,
    }


def run_regear_plan_cli(args: Any) -> int:
    """e7_cli.py regear-plan CLI 入口（默认 --dry-run，显式 --execute 才运行编排并写盘）。"""
    ge._ensure_utf8_stdout()
    dry_run = bool(getattr(args, "dry_run", False)) or not bool(getattr(args, "execute", False))
    policy_path = str(getattr(args, "policy", "") or "").strip()
    base_path = str(getattr(args, "base", "") or os.environ.get("E7_EXPORT_JSON", "")).strip()
    if not policy_path or not base_path:
        print("错误：必须提供 --policy <policy.json> 与 --base <base.json>（或设置 E7_EXPORT_JSON）。", file=sys.stderr)
        return 2

    try:
        policy = rr._load_json_file(policy_path, "policy")
        base_data = rr._load_json_file(base_path, "base")
        raw_path = str(getattr(args, "raw", "") or "").strip()
        raw_data = rr._load_json_file(raw_path, "raw") if raw_path else None
        hd_path = str(getattr(args, "herodata", "") or "").strip()
        herodata = rr._load_json_file(hd_path, "herodata") if hd_path else None
        res = run_regear_pipeline(
            base_data,
            policy,
            raw_data=raw_data,
            herodata=herodata,
            dry_run=dry_run,
            out_plan=str(getattr(args, "out_plan", "") or "").strip(),
            out_audit_json=str(getattr(args, "out_audit_json", "") or "").strip(),
            out_html=str(getattr(args, "out_html", "") or "").strip(),
            fribbels_dir=str(getattr(args, "fribbels_dir", "") or "").strip() or None,
        )
    except (RegearPipelineError, OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    out_summary = {k: v for k, v in res.items() if k != "plan_data"}
    if getattr(args, "json_out", False):
        print(json.dumps(out_summary, ensure_ascii=False, indent=2))
    else:
        if dry_run:
            pv = res["policy_validation"]["summary"]
            print(
                f"[regear-plan DRY-RUN] 策略合法 | 波次={pv['wave_count']} | "
                f"计划英雄={pv['planned_hero_count']} | 可用非保管箱池≈{res['available_pool_estimate']}"
            )
        else:
            print(
                f"[regear-plan EXECUTE] 15项机械自检={res['verdict']} | "
                f"P0={res['p0_count']} P1={res['p1_count']} P2={res['p2_count']} | "
                f"决策数={len(res['wave_decisions'])}"
            )
            blessing_res = res.get("blessing") or {}
            for warn_msg in blessing_res.get("warnings") or ():
                print(f"  [Phase B WARN] {warn_msg}")
            for label, fpath in res["written_files"].items():
                print(f"已输出 {label}：{fpath}")

    if not dry_run and getattr(args, "strict_exit", False) and not res["ok"]:
        return 1
    return 0
