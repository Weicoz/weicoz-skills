#!/usr/bin/env python3
"""《第七史诗》声明式策略 JSON 驱动的多波次配装编排器（零硬编码、默认 --dry-run、自动跑 14 项机械硬门禁）。"""
from __future__ import annotations

import copy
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

PIPELINE_SCHEMA_VERSION: str = "1.5"
FORBIDDEN_SAVE_BASENAMES: frozenset[str] = frozenset({"autosave.json"})
DEFAULT_BLESSING_MAX_GS: float = 71.9
DEFAULT_BLESSING_MAX_SPD: float = 15.0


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
        warnings.append("exclude_storage=false 会允许从保管箱取装，可能触发 14 项预审 P0 拦截")

    blessing_cfg = policy.get("blessing")
    blessing_enabled = False
    blessing_heroes_count = 0
    if isinstance(blessing_cfg, dict) and blessing_cfg.get("enabled"):
        blessing_enabled = True
        b_heroes = blessing_cfg.get("heroes") or []
        if not isinstance(b_heroes, list):
            errors.append("blessing.heroes 必须为列表")
        else:
            blessing_heroes_count = len(b_heroes)
            exp_slots = rr._safe_int(blessing_cfg.get("expected_slots"), rr.DEFAULT_BLESSING_SLOTS)
            if blessing_heroes_count != exp_slots:
                warnings.append(
                    f"blessing.heroes 数量为 {blessing_heroes_count}，与 expected_slots={exp_slots} 不一致"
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
            "blessing_enabled": blessing_enabled,
            "blessing_heroes_count": blessing_heroes_count,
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


def fill_blessing_slots(
    plan_data: dict[str, Any],
    available_items: list[dict[str, Any]],
    blessing_cfg: dict[str, Any],
    locked_hero_tokens: set[str],
    *,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Phase B：严格后置 12 星座 60 槽祝福高分衣架自动填槽（0 冲突、不抢高分/高速极品、重算精确 ES）。"""
    heroes_list = [h for h in (plan_data.get("heroes") or ()) if isinstance(h, dict)]
    hero_by_tok: dict[str, dict[str, Any]] = {}
    for h in heroes_list:
        for k in (h.get("id"), h.get("name")):
            tok = rr._norm_token(k)
            if tok:
                hero_by_tok[tok] = h

    max_gs = rr._safe_float(blessing_cfg.get("max_item_gs"), DEFAULT_BLESSING_MAX_GS)
    max_spd = rr._safe_float(blessing_cfg.get("max_item_spd"), DEFAULT_BLESSING_MAX_SPD)
    expected_slots = rr._safe_int(blessing_cfg.get("expected_slots"), rr.DEFAULT_BLESSING_SLOTS)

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
    used_ids: set[str] = set()
    slots_out: list[dict[str, Any]] = []
    total_es = 0.0

    for entry in blessing_cfg.get("heroes") or ():
        if isinstance(entry, str):
            h_name, cname = entry.strip(), ""
        elif isinstance(entry, dict):
            h_name = str(entry.get("hero") or entry.get("name") or "").strip()
            cname = str(entry.get("constellation") or "")
        else:
            continue
        if not h_name:
            continue
        h_tok = rr._norm_token(h_name)
        if h_tok in locked_hero_tokens:
            raise RegearPipelineError(
                "BLESSING_LOCKED_HERO_CONFLICT",
                f"Phase B 祝福英雄 {h_name} 与已锁定战斗/PvE/星座作战英雄冲突",
                {"hero": h_name},
            )
        h_obj = hero_by_tok.get(h_tok)
        if h_obj is None:
            h_obj = {"id": f"blessing-{h_tok}", "name": h_name, "equipment": {}}
            plan_data.setdefault("heroes", []).append(h_obj)
            hero_by_tok[h_tok] = h_obj

        assigned: dict[str, dict[str, Any]] = {}
        for slot in ge.ALL_SLOTS:
            picked = None
            for cand in by_slot[slot]:
                cid = str(cand.get("id") or "")
                if cid and cid not in used_ids:
                    picked = cand
                    break
            if picked is not None:
                cid = str(picked["id"])
                used_ids.add(cid)
                assigned[slot] = picked
                if cid in plan_items_idx:
                    plan_items_idx[cid]["equippedById"] = str(h_obj.get("id") or "")
                    plan_items_idx[cid]["equippedByName"] = str(h_obj.get("name") or "")
        h_obj["equipment"] = assigned
        slot_es = round(sum(ge.est_ingame_es(it, rules=rules) for it in assigned.values()), 1)
        total_es = round(total_es + slot_es, 1)
        slots_out.append(
            {
                "constellation": cname,
                "hero": str(h_obj.get("name") or h_name),
                "equipped_count": len(assigned),
                "expected_es": slot_es,
            }
        )

    return {
        "expected_slots": expected_slots,
        "total_es": total_es,
        "slots": slots_out,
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
    """执行声明式策略多波次配装编排 + Phase B 祝福填槽 + Step 6 变换石筛出 + 14 项机械硬门禁自检。"""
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

    pve_tokens = rr._build_protected_tokens(pve_list, [])
    prot_hero_tokens = rr._build_protected_tokens(prot_heroes_list, [])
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
        if rr._is_hero_in_tokens(bh, str(bh.get("name") or ""), locked_hero_tokens):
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

    # Phase B：严格后置 12 星座 60 槽祝福高分衣架自动填槽
    blessing_data_for_audit: dict[str, Any] | None = None
    blessing_cfg = policy.get("blessing")
    if isinstance(blessing_cfg, dict) and blessing_cfg.get("enabled"):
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
            rules=rules,
        )

    # Step 6：严格 totGS>=0 定位契合变换石筛出 + 14 项机械硬门禁自检
    step6_cfg = policy.get("step6_mod_gems") if isinstance(policy.get("step6_mod_gems"), dict) else {}
    gem_inventory = step6_cfg.get("gem_inventory") if isinstance(step6_cfg.get("gem_inventory"), dict) else None
    exemptions = policy.get("exemptions")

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
                f"[regear-plan EXECUTE] 14项机械自检={res['verdict']} | "
                f"P0={res['p0_count']} P1={res['p1_count']} P2={res['p2_count']} | "
                f"决策数={len(res['wave_decisions'])}"
            )
            for label, fpath in res["written_files"].items():
                print(f"已输出 {label}：{fpath}")

    if not dry_run and getattr(args, "strict_exit", False) and not res["ok"]:
        return 1
    return 0
