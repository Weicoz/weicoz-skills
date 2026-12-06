"""Deterministic optimizer for AzurPromilia Homestead (Labor + Ranch).

Pure Python 3 standard library. Uses exact maximum-weight bipartite matching
(Hungarian algorithm) for Labor assignment and stage/crown-aware diversity
maximization for Ranch assignment, emitting a ready-to-execute plan.json.
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from coords import WORK_LABELS_ZH, WORK_TYPES

LOCKED_TEAM_STATUSES = {"战斗小队", "解谜小队", "骑乘小队", "combat", "puzzle", "mount"}
LABOR_STATUSES = {"已派驻", "labor", "working"}
RANCH_STATUSES = {"放牧中", "ranch", "grazing"}

CROWN_RANK = {"gold": 40, "金": 40, "silver": 30, "银": 30, "bronze": 15, "铜": 15, "none": 0, "无": 0, "": 0}
STAGE_RANK = {"adult": 100, "成年": 100, "成长": 80, "unknown": 40, "": 40, "baby": 0, "幼年": 0}


@dataclass(frozen=True)
class Qibo:
    qid: str
    cabin: int
    row: int
    col: int
    name: str
    species: str
    crown: str
    stage: str
    status: str
    stats: dict[str, int]
    pos_traits: tuple[str, ...]
    neg_traits: tuple[str, ...]

    @property
    def is_locked_team(self) -> bool:
        return self.status in LOCKED_TEAM_STATUSES

    @property
    def is_in_labor(self) -> bool:
        return self.status in LABOR_STATUSES

    @property
    def is_in_ranch(self) -> bool:
        return self.status in RANCH_STATUSES

    @property
    def num_work_types(self) -> int:
        return sum(1 for v in self.stats.values() if v > 0)

    def role_score(self, role: str, pos_bonus: float = 2.5, neg_penalty: float = 4.0) -> float:
        base = self.stats.get(role, 0)
        if base <= 0:
            return -1e9
        score = float(base)
        if role in self.pos_traits or "any" in self.pos_traits:
            score += pos_bonus
        if role in self.neg_traits or "any" in self.neg_traits:
            score -= neg_penalty
        if self.num_work_types == 1:
            score += 0.35
        if self.is_in_labor:
            score += 0.15
        score -= CROWN_RANK.get(self.crown, 0) * 0.005
        return score

    def ranch_score(self, priority_species: dict[str, float]) -> float:
        base = float(STAGE_RANK.get(self.stage, 40) + CROWN_RANK.get(self.crown, 0))
        sp_bonus = float(priority_species.get(self.species, 0.0))
        stay_bonus = 0.25 if self.is_in_ranch else 0.0
        return base + sp_bonus + stay_bonus

    def to_ref(self, assigned_role: str | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.qid,
            "cabin": self.cabin,
            "row": self.row,
            "col": self.col,
            "name": self.name,
            "species": self.species,
            "crown": self.crown,
            "stage": self.stage,
            "prev_status": self.status,
            "stats": self.stats,
            "pos_traits": list(self.pos_traits),
            "neg_traits": list(self.neg_traits),
        }
        if assigned_role is not None:
            out["assigned_role"] = assigned_role
            out["assigned_stat"] = self.stats.get(assigned_role, 0)
        return out


def hungarian_max_weight(weights: list[list[float]]) -> list[int]:
    """Exact maximum-weight bipartite matching for rows (slots) -> cols (candidates)."""
    n = len(weights)
    if n == 0:
        return []
    m = len(weights[0])
    if m < n:
        raise ValueError(f"Not enough candidates ({m}) for slots ({n})")

    max_w = max(max(row) for row in weights)
    cost = [[max_w - weights[i][j] for j in range(m)] for i in range(n)]

    u = [0.0] * (n + 1)
    v = [0.0] * (m + 1)
    p = [0] * (m + 1)
    way = [0] * (m + 1)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [math.inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = math.inf
            j1 = 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    assignment = [-1] * n
    for j in range(1, m + 1):
        if p[j] > 0:
            assignment[p[j] - 1] = j - 1
    return assignment


def build_labor_slots(config: dict[str, Any]) -> list[str]:
    """Expand building config into exact minimum required work-role slots."""
    slots: list[str] = []
    mining_n = int(config.get("mines_indoor", 0)) + int(config.get("mines_outdoor", 0))
    lumber_n = int(config.get("lumber_sites", 0))
    element_n = int(config.get("element_altars", 0))
    farm_huts = int(config.get("farm_huts", 0))
    care_n = (
        int(config.get("ranch_care", 1))
        + int(config.get("feeding_spots", 0))
        + int(config.get("incubators", 0))
    )
    fire_n = int(config.get("fire_slots", 1 if config.get("need_fire", True) else 0))
    handcraft_n = int(config.get("handcraft_slots", 1 if config.get("need_handcraft", True) else 0))
    forging_n = int(config.get("forging_slots", 1 if config.get("need_forging", False) else 0))

    slots.extend(["mining"] * mining_n)
    slots.extend(["lumber"] * lumber_n)
    slots.extend(["element"] * element_n)
    slots.extend(["farming"] * (farm_huts * 2))
    slots.extend(["watering"] * farm_huts)
    slots.extend(["care"] * care_n)
    slots.extend(["fire"] * fire_n)
    slots.extend(["handcraft"] * handcraft_n)
    slots.extend(["forging"] * forging_n)
    return slots


def load_roster(data: dict[str, Any]) -> tuple[list[Qibo], dict[int, int]]:
    """Parse roster JSON into Qibo objects and per-cabin row counts."""
    qibos: list[Qibo] = []
    cabin_max_row: dict[int, int] = {}
    for idx, item in enumerate(data.get("qibos", [])):
        cabin = int(item["cabin"])
        row = int(item["row"])
        col = int(item["col"])
        cabin_max_row[cabin] = max(cabin_max_row.get(cabin, 0), row)
        qid = str(item.get("id") or f"C{cabin}-R{row}C{col}")
        stats = {k: int(v) for k, v in (item.get("stats") or {}).items() if int(v) > 0}
        qibos.append(
            Qibo(
                qid=qid,
                cabin=cabin,
                row=row,
                col=col,
                name=str(item.get("name") or item.get("species") or qid),
                species=str(item.get("species") or item.get("name") or f"unknown_{idx}"),
                crown=str(item.get("crown") or "none").lower(),
                stage=str(item.get("stage") or "unknown").lower(),
                status=str(item.get("status") or "空闲"),
                stats=stats,
                pos_traits=tuple(item.get("pos_traits") or ()),
                neg_traits=tuple(item.get("neg_traits") or ()),
            )
        )
    for k, v in (data.get("cabin_rows") or {}).items():
        cabin_max_row[int(k)] = int(v)
    return qibos, cabin_max_row


def optimize(roster_data: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    qibos, cabin_rows = load_roster(roster_data)
    eligible = [q for q in qibos if not q.is_locked_team]

    # --- 1. Optimal Labor Assignment (exact bipartite matching) ---
    raw_slots = build_labor_slots(config)
    slots: list[str] = []
    unfilled_slots: list[str] = []
    role_counts_avail = {r: sum(1 for q in eligible if q.stats.get(r, 0) > 0) for r in WORK_TYPES}
    used_role_slots: dict[str, int] = {}
    for role in raw_slots:
        if used_role_slots.get(role, 0) < role_counts_avail.get(role, 0):
            slots.append(role)
            used_role_slots[role] = used_role_slots.get(role, 0) + 1
        else:
            unfilled_slots.append(role)

    pos_bonus = float(config.get("pos_trait_bonus", 2.5))
    neg_penalty = float(config.get("neg_trait_penalty", 4.0))

    impossible = -1e6
    weights = [
        [q.role_score(role, pos_bonus=pos_bonus, neg_penalty=neg_penalty) if q.stats.get(role, 0) > 0 else impossible for q in eligible]
        for role in slots
    ]
    chosen_indices = hungarian_max_weight(weights) if slots else []

    chosen_labor: list[tuple[str, Qibo]] = []
    chosen_labor_ids: set[str] = set()
    for slot_idx, cand_idx in enumerate(chosen_indices):
        role = slots[slot_idx]
        q = eligible[cand_idx]
        if q.stats.get(role, 0) <= 0:
            unfilled_slots.append(role)
            continue
        chosen_labor.append((role, q))
        chosen_labor_ids.add(q.qid)

    # --- 2. Optimal Ranch Assignment (fill 100%, upgrade babies->adults, keep drop diversity) ---
    ranch_slots = int(config.get("ranch_slots", 18))
    priority_species: dict[str, float] = {
        str(k): float(v) for k, v in (config.get("priority_ranch_species") or {}).items()
    }
    keep_diversity = bool(config.get("keep_existing_ranch_species", True))
    max_per_species_default = int(config.get("max_per_species", 5))

    ranch_pool = [q for q in eligible if q.qid not in chosen_labor_ids]
    chosen_ranch: list[Qibo] = []
    chosen_ranch_ids: set[str] = set()
    species_count: dict[str, int] = {}

    def can_add_ranch(q: Qibo) -> bool:
        if q.qid in chosen_ranch_ids or len(chosen_ranch) >= ranch_slots:
            return False
        cap = int((config.get("species_caps") or {}).get(q.species, max_per_species_default))
        return species_count.get(q.species, 0) < cap

    def add_ranch(q: Qibo) -> None:
        chosen_ranch.append(q)
        chosen_ranch_ids.add(q.qid)
        species_count[q.species] = species_count.get(q.species, 0) + 1

    # Step 2a: Preserve 1 best specimen per currently-grazing species
    if keep_diversity:
        existing_species: list[str] = []
        for q in qibos:
            if q.is_in_ranch and q.species not in existing_species:
                existing_species.append(q.species)
        for sp in existing_species:
            cands = [q for q in ranch_pool if q.species == sp and can_add_ranch(q)]
            if cands:
                cands.sort(key=lambda x: x.ranch_score(priority_species), reverse=True)
                add_ranch(cands[0])

    # Step 2b: Guarantee at least 1 top specimen for each priority_ranch_species
    for sp, _bonus in sorted(priority_species.items(), key=lambda kv: kv[1], reverse=True):
        if species_count.get(sp, 0) > 0:
            continue
        cands = [q for q in ranch_pool if q.species == sp and can_add_ranch(q)]
        if cands:
            cands.sort(key=lambda x: x.ranch_score(priority_species), reverse=True)
            add_ranch(cands[0])

    # Step 2c: Fill remaining ranch slots by highest ranch_score
    remaining = sorted(
        [q for q in ranch_pool if q.qid not in chosen_ranch_ids],
        key=lambda x: (x.ranch_score(priority_species), x.is_in_ranch, -x.cabin, -x.row, -x.col),
        reverse=True,
    )
    for q in remaining:
        if len(chosen_ranch) >= ranch_slots:
            break
        if can_add_ranch(q):
            add_ranch(q)

    # --- 3. Compute Exact Ordered Diff Phases ---
    prev_labor = [q for q in qibos if q.is_in_labor]
    prev_ranch = [q for q in qibos if q.is_in_ranch]
    prev_labor_ids = {q.qid for q in prev_labor}
    prev_ranch_ids = {q.qid for q in prev_ranch}

    phase1_ranch_remove = sorted(
        [q for q in prev_ranch if q.qid not in chosen_ranch_ids],
        key=lambda x: (x.cabin, x.row, x.col),
    )
    phase2_labor_remove = sorted(
        [q for q in prev_labor if q.qid not in chosen_labor_ids],
        key=lambda x: (x.cabin, x.row, x.col),
    )
    labor_role_by_id = {q.qid: role for role, q in chosen_labor}
    phase3_labor_add = sorted(
        [q for _, q in chosen_labor if q.qid not in prev_labor_ids],
        key=lambda x: (x.cabin, x.row, x.col),
    )
    phase4_ranch_add = sorted(
        [q for q in chosen_ranch if q.qid not in prev_ranch_ids],
        key=lambda x: (x.cabin, x.row, x.col),
    )

    expected_num = {
        wt: sum(1 for _, q in chosen_labor if q.stats.get(wt, 0) > 0)
        for wt in WORK_TYPES
    }

    return {
        "meta": {
            "total_qibos": len(qibos),
            "eligible_qibos": len(eligible),
            "cabin_rows": {str(k): v for k, v in sorted(cabin_rows.items())},
            "max_cabin": max(cabin_rows.keys(), default=1),
            "labor_before": len(prev_labor),
            "labor_after": len(chosen_labor),
            "ranch_before": len(prev_ranch),
            "ranch_after": len(chosen_ranch),
            "ranch_capacity": ranch_slots,
            "unfilled_slots": unfilled_slots,
        },
        "expected_num": expected_num,
        "final_labor": [
            q.to_ref(assigned_role=role)
            for role, q in sorted(chosen_labor, key=lambda x: (WORK_TYPES.index(x[0]), -x[1].stats.get(x[0], 0)))
        ],
        "final_ranch": [
            q.to_ref() for q in sorted(chosen_ranch, key=lambda x: (x.cabin, x.row, x.col))
        ],
        "actions": {
            "phase1_ranch_remove": [q.to_ref() for q in phase1_ranch_remove],
            "phase2_labor_remove": [q.to_ref() for q in phase2_labor_remove],
            "phase3_labor_add": [q.to_ref(assigned_role=labor_role_by_id[q.qid]) for q in phase3_labor_add],
            "phase4_ranch_add": [q.to_ref() for q in phase4_ranch_add],
        },
    }


def render_markdown(plan: dict[str, Any]) -> str:
    m = plan["meta"]
    lines = [
        "# 家园重配推算方案",
        "",
        f"- 劳作管理：`{m['labor_before']} → {m['labor_after']}` 只",
        f"- 奇波牧场：`{m['ranch_before']} → {m['ranch_after']}/{m['ranch_capacity']}` 只",
        f"- 预期 NUM 栏："
        + " / ".join(f"{WORK_LABELS_ZH[wt]}:{plan['expected_num'][wt]}" for wt in WORK_TYPES),
    ]
    if m["unfilled_slots"]:
        lines.append(f"- 未满足槽位：{', '.join(WORK_LABELS_ZH.get(r, r) for r in m['unfilled_slots'])}")

    lines.extend(["", "## 最终劳作队", "| 岗位 | 奇波 | 小屋位置 | 数值 | 词条 |", "| :--- | :--- | :--- | :---: | :--- |"])
    for q in plan["final_labor"]:
        role = q["assigned_role"]
        trait = "+词条" if role in q["pos_traits"] else ("-词条" if role in q["neg_traits"] else "-")
        lines.append(
            f"| {WORK_LABELS_ZH[role]} | {q['name']} ({q['crown']}) | {q['cabin']}号(R{q['row']},C{q['col']}) | {q['assigned_stat']} | {trait} |"
        )

    acts = plan["actions"]
    lines.extend(["", "## 执行动作清单（安全顺序）"])
    for key, label in [
        ("phase1_ranch_remove", "1. 牧场撤下"),
        ("phase2_labor_remove", "2. 劳作撤下"),
        ("phase3_labor_add", "3. 劳作派驻"),
        ("phase4_ranch_add", "4. 牧场补入"),
    ]:
        items = acts[key]
        desc = "无" if not items else ", ".join(f"{q['cabin']}号(R{q['row']},C{q['col']}){q['name']}" for q in items)
        lines.append(f"- **{label}（{len(items)}）**：{desc}")

    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="Deterministic AzurPromilia Homestead Optimizer")
    ap.add_argument("--roster", required=True, type=Path, help="Input roster JSON path")
    ap.add_argument("--config", required=True, type=Path, help="Input buildings/rules config JSON path")
    ap.add_argument("--out", required=True, type=Path, help="Output plan JSON path")
    ap.add_argument("--markdown", type=Path, help="Optional Markdown summary output path")
    args = ap.parse_args()

    roster_data = json.loads(args.roster.read_text(encoding="utf-8"))
    config = json.loads(args.config.read_text(encoding="utf-8"))
    plan = optimize(roster_data, config)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    md = render_markdown(plan)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(md, encoding="utf-8")

    print(md)


if __name__ == "__main__":
    main()
