#!/usr/bin/env python3
"""regear_pipeline.py 与 capture_pktmon.py 完整性门禁单元测试。"""
from __future__ import annotations

import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import capture_pktmon as cp
import e7_cli
import regear_pipeline as rp


def _make_item(
    item_id: str,
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    level: int = 90,
    enhance: int = 15,
    main_type: str = "Attack",
    main_val: int = 525,
    substats: list[dict] | None = None,
    storage: bool = False,
    equipped_by_id: str | None = None,
) -> dict:
    subs = substats or [
        {"type": "Speed", "value": 10, "rolls": 2},
        {"type": "AttackPercent", "value": 14, "rolls": 2},
        {"type": "CriticalHitChancePercent", "value": 8, "rolls": 2},
        {"type": "CriticalHitDamagePercent", "value": 12, "rolls": 2},
    ]
    it = {
        "id": item_id,
        "gear": gear,
        "set": set_name,
        "rank": "Epic",
        "level": level,
        "enhance": enhance,
        "main": {"type": main_type, "value": main_val},
        "substats": subs,
        "storage": storage,
    }
    if equipped_by_id is not None:
        it["equippedById"] = equipped_by_id
    return it


def _full_6(prefix: str, *, set_name: str = "SpeedSet", spd: int = 10, storage: bool = False) -> dict[str, dict]:
    subs = [
        {"type": "Speed", "value": spd, "rolls": 2},
        {"type": "HealthPercent", "value": 12, "rolls": 2},
        {"type": "DefensePercent", "value": 10, "rolls": 2},
        {"type": "EffectResistancePercent", "value": 8, "rolls": 1},
    ]
    return {
        slot: _make_item(f"{prefix}-{slot}", gear=slot, set_name=set_name, substats=subs, storage=storage)
        for slot in ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
    }


def _full_42(
    prefix: str,
    *,
    set4: str = "SpeedSet",
    set2: str = "HealthSet",
    spd: int = 10,
    hp: int = 12,
    atk: int = 0,
    def_pct: int = 10,
    res: int = 8,
    main_by_slot: dict[str, tuple[str, int]] | None = None,
    storage: bool = False,
) -> dict[str, dict]:
    defaults = {
        "Weapon": ("Attack", 525),
        "Helmet": ("Health", 2835),
        "Armor": ("Defense", 310),
        "Necklace": ("HealthPercent", 65),
        "Ring": ("HealthPercent", 65),
        "Boots": ("Speed", 45),
    }
    mains = {**defaults, **(main_by_slot or {})}
    subs = [
        {"type": "Speed", "value": spd, "rolls": 2},
        {"type": "HealthPercent", "value": hp, "rolls": 2},
        {"type": "DefensePercent", "value": def_pct, "rolls": 2},
        {"type": "AttackPercent" if atk > 0 else "EffectResistancePercent", "value": atk if atk > 0 else res, "rolls": 1},
    ]
    out: dict[str, dict] = {}
    for slot in ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots"):
        sn = set4 if slot in ("Weapon", "Helmet", "Armor", "Boots") else set2
        mt, mv = mains[slot]
        out[slot] = _make_item(
            f"{prefix}-{slot}",
            gear=slot,
            set_name=sn,
            main_type=mt,
            main_val=mv,
            substats=subs,
            storage=storage,
        )
    return out


class TestRegearPipelineAndCaptureIntegrity(unittest.TestCase):
    def test_policy_template_valid_and_forbids_autosave_overwrite(self) -> None:
        tpl_path = os.path.join(os.path.dirname(SCRIPT_DIR), "references", "regear-policy-template.json")
        self.assertTrue(os.path.isfile(tpl_path))
        with open(tpl_path, encoding="utf-8") as fh:
            tpl = json.load(fh)
        val = rp.validate_policy(tpl)
        self.assertTrue(val["ok"], val["errors"])
        self.assertEqual(tpl["blessing"]["expected_slots"], 30)
        self.assertEqual(tpl["blessing"]["nightmare_min_es"], 1600)
        self.assertEqual(tpl["blessing"]["reset_cooldown_days"], 7)

        with tempfile.TemporaryDirectory() as td:
            bad_out = os.path.join(td, "autosave.json")
            with self.assertRaises(rp.RegearPipelineError) as ctx:
                rp.run_regear_pipeline({"heroes": [], "items": []}, tpl, dry_run=True, out_plan=bad_out)
            self.assertEqual(ctx.exception.code, "FORBIDDEN_AUTOSAVE_OVERWRITE")

    def test_wave_orchestration_phase_b_blessing_and_14_gate_self_check(self) -> None:
        eq_pve = _full_42("sigret", set4="SpeedSet", set2="CriticalSet", spd=10)
        eq_w1_old = _full_42("landy-old", set4="SpeedSet", set2="CriticalSet", spd=8)
        eq_w1_bag = _full_42("bag-fast", set4="SpeedSet", set2="CriticalSet", spd=14)
        eq_vault_god = _full_42("vault-god", set4="SpeedSet", set2="CriticalSet", spd=22, storage=True)
        eq_pen_bad = _full_6("pen-bad", set_name="PenetrationSet", spd=11)
        eq_pure_bag = _full_42("pure-bag", set4="SpeedSet", set2="HitSet", spd=12)
        eq_bless = _full_42("bless-hanger", set4="CounterSet", set2="HealthSet", spd=9)

        all_items = (
            list(eq_pve.values())
            + list(eq_w1_old.values())
            + list(eq_w1_bag.values())
            + list(eq_vault_god.values())
            + list(eq_pen_bad.values())
            + list(eq_pure_bag.values())
            + list(eq_bless.values())
        )
        base_data = {
            "heroes": [
                {"id": "h-sig", "name": "Sigret", "atk": 3800, "hp": 11000, "def": 900, "spd": 180, "cr": 100, "cd": 300, "equipment": eq_pve},
                {"id": "h-str", "name": "Straze", "atk": 4100, "hp": 11000, "def": 950, "spd": 220, "cr": 100, "cd": 280, "equipment": eq_w1_old},
                {"id": "h-cer", "name": "Cerise", "atk": 2200, "hp": 12000, "def": 1000, "spd": 240, "cr": 50, "cd": 160, "eff": 130, "equipment": {}},
                {"id": "h-bl1", "name": "BlessHanger1", "atk": 1500, "hp": 9000, "def": 800, "spd": 120, "cr": 15, "cd": 150, "equipment": {}},
            ],
            "items": all_items,
        }
        policy = {
            "title": "多波次端到端测试",
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "pure_bag_heroes": ["Cerise"],
            "pure_bag_max_gs": 68.0,
            "waves": [
                {
                    "wave": 1,
                    "heroes": [
                        {
                            "name": "Straze",
                            "tier": "T0",
                            "role": "atk_dps",
                            "exclude_sets": ["PenetrationSet"],
                            "keep_if_worse": True,
                            "weights": {"spd": 3.0, "atk": 1.2},
                        }
                    ],
                },
                {
                    "wave": 2,
                    "heroes": [
                        {
                            "name": "Cerise",
                            "tier": "T2",
                            "role": "debuff_dps",
                            "pure_bag_only": True,
                            "max_item_gs": 68.0,
                            "weights": {"spd": 2.0, "eff": 1.5},
                        }
                    ],
                },
            ],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "max_item_gs": 71.9,
                "max_item_spd": 15,
                "heroes": [{"constellation": "Aries", "hero": "BlessHanger1"}],
            },
        }

        # 1) 默认 dry-run 仅校验不改写
        dry = rp.run_regear_pipeline(base_data, policy, raw_data=base_data, dry_run=True)
        self.assertEqual(dry["mode"], "dry-run")
        self.assertTrue(dry["ok"])
        self.assertEqual(dry["storage_excluded_count"], 6)

        # 2) execute 模式完整求解 + Phase B 填槽 + 14 项机械自检全 PASS
        with tempfile.TemporaryDirectory() as td:
            out_plan = os.path.join(td, "plan_out.json")
            out_audit = os.path.join(td, "audit_out.json")
            out_html = os.path.join(td, "review_out.html")
            res = rp.run_regear_pipeline(
                base_data,
                policy,
                raw_data=base_data,
                dry_run=False,
                out_plan=out_plan,
                out_audit_json=out_audit,
                out_html=out_html,
            )
            self.assertTrue(res["ok"], (res["audit"]["p0"], res["audit"]["p1"]))
            self.assertEqual(res["verdict"], "PASS")
            self.assertTrue(os.path.isfile(out_plan))
            self.assertTrue(os.path.isfile(out_audit))
            self.assertTrue(os.path.isfile(out_html))

            # Straze 绝不穿保管箱件也不穿 PenetrationSet，拿到了 bag-fast
            heroes_by_name = {h["name"]: h for h in res["plan_data"]["heroes"]}
            str_sets = {it["set"] for it in heroes_by_name["Straze"]["equipment"].values()}
            self.assertNotIn("PenetrationSet", str_sets)
            self.assertTrue(all(not it.get("storage") for it in heroes_by_name["Straze"]["equipment"].values()))
            # Sigret PvE 零改动
            self.assertEqual(
                {s: it["id"] for s, it in heroes_by_name["Sigret"]["equipment"].items()},
                {s: it["id"] for s, it in eq_pve.items()},
            )
            # Phase B 祝福槽 6/6 实穿且 ES 精确回填
            self.assertEqual(len(heroes_by_name["BlessHanger1"]["equipment"]), 6)
            self.assertGreater(res["blessing"]["total_es"], 0.0)

            # 3) CLI regear-plan --dry-run 与 --execute 烟测
            pol_p = os.path.join(td, "policy.json")
            base_p = os.path.join(td, "base.json")
            with open(pol_p, "w", encoding="utf-8") as fh:
                json.dump(policy, fh, ensure_ascii=False)
            with open(base_p, "w", encoding="utf-8") as fh:
                json.dump(base_data, fh, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "regear-plan", "--policy", pol_p, "--base", base_p, "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["mode"], "dry-run")

    def test_phase_b_blessing_30_slot_auto_selection_constraints_and_multiplier(self) -> None:
        # 1) 策略校验：非法倍率阻断、缺属性/职业给实屏核验 WARN、skip_universal 默认 25 槽
        bad_pol = {
            "waves": [{"wave": 1, "heroes": [{"name": "Straze"}]}],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "slots": [
                    {
                        "constellation": "Aries",
                        "required_attribute": "fire",
                        "required_role": "warrior",
                        "multiplier": 3,
                    }
                ],
            },
        }
        bad_chk = rp.validate_policy(bad_pol)
        self.assertFalse(bad_chk["ok"])
        self.assertTrue(any("multiplier" in e for e in bad_chk["errors"]))

        warn_pol = {
            "waves": [{"wave": 1, "heroes": [{"name": "Straze"}]}],
            "blessing": {
                "enabled": True,
                "skip_universal": True,
                "constellations": [
                    {"constellation": "Aries", "slots": [{"hero": "Abigail"}]},
                    {"constellation": "Leo", "universal": True, "slots": [{"hero": "Alexa"}]},
                ],
            },
        }
        warn_chk = rp.validate_policy(warn_pol)
        self.assertTrue(warn_chk["ok"], warn_chk["errors"])
        self.assertEqual(warn_chk["summary"]["blessing_expected_slots"], 25)
        self.assertEqual(warn_chk["summary"]["blessing_slot_count"], 1)
        self.assertTrue(any("实屏核验" in w for w in warn_chk["warnings"]))

        # 2) Phase B 槽位级 constellation/required_attribute/required_role/multiplier(1或2) 自动选人填槽
        eq_wave1 = _full_42("w1-straze", set4="SpeedSet", set2="CriticalSet", spd=12)
        eq_high_es = _full_42("bag-high", set4="SpeedSet", set2="HealthSet", spd=14)
        eq_mid_es = _full_42("bag-mid", set4="CounterSet", set2="ResistSet", spd=10)
        eq_low_es = _full_42("bag-low", set4="DestructionSet", set2="HitSet", spd=6)
        all_items = (
            list(eq_wave1.values())
            + list(eq_high_es.values())
            + list(eq_mid_es.values())
            + list(eq_low_es.values())
        )
        base_data = {
            "heroes": [
                {"id": "h-str", "name": "Straze", "atk": 4000, "hp": 11000, "def": 900, "spd": 220, "cr": 100, "cd": 280, "equipment": eq_wave1},
                {"id": "h-abi", "name": "Abigail", "equipment": {}},
                {"id": "h-ara", "name": "Aramintha", "equipment": {}},
                {"id": "h-amid", "name": "Amid", "equipment": {}},
                {"id": "h-alex", "name": "Alexa", "equipment": {}},
            ],
            "items": all_items,
        }
        herodata = {
            "Straze": {"attribute": "dark", "role": "warrior", "zodiac": "ram", "rarity": 5},
            "Abigail": {"attribute": "fire", "role": "warrior", "zodiac": "ram", "rarity": 5},
            "Aramintha": {"attribute": "fire", "role": "mage", "zodiac": "twins", "rarity": 5},
            "Amid": {"attribute": "ice", "role": "manauser", "zodiac": "bull", "rarity": 5},
            "Alexa": {"attribute": "ice", "role": "assassin", "zodiac": "lion", "rarity": 3},
        }
        policy = {
            "title": "6 座 30 槽 Phase B 自动选人测试",
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "waves": [
                {
                    "wave": 1,
                    "heroes": [
                        {
                            "name": "Straze",
                            "tier": "T0",
                            "role": "atk_dps",
                            "prefer_original_if_untouched": True,
                        }
                    ],
                }
            ],
            "blessing": {
                "enabled": True,
                "expected_slots": 3,
                "max_item_gs": 71.9,
                "max_item_spd": 15,
                "slots": [
                    {
                        "constellation": "Gemini",
                        "required_attribute": "fire",
                        "required_role": "mage",
                        "multiplier": 1,
                    },
                    {
                        "constellation": "Aries",
                        "required_attribute": "fire",
                        "required_role": "warrior",
                        "multiplier": 2,
                    },
                    {
                        "constellation": "Taurus",
                        "required_attribute": "ice",
                        "required_role": "soulweaver",
                        "multiplier": 2,
                    },
                ],
            },
        }
        res = rp.run_regear_pipeline(base_data, policy, raw_data=base_data, herodata=herodata, dry_run=False)
        self.assertTrue(res["ok"], (res["audit"]["p0"], res["audit"]["p1"]))
        self.assertEqual(res["verdict"], "PASS")
        self.assertNotIn("BLESSING_SLOT_CONSTRAINT_UNDECLARED", {f["code"] for f in res["audit"]["p2"]})

        b_slots = res["blessing"]["slots"]
        self.assertEqual(len(b_slots), 3)
        self.assertEqual(b_slots[0]["hero"], "Aramintha")
        self.assertEqual(b_slots[1]["hero"], "Abigail")
        self.assertEqual(b_slots[2]["hero"], "Amid")
        self.assertTrue(all(s["auto_selected"] for s in b_slots))
        # 2× 槽优先分配高 ES 剩余件，且 expected_es = 2 * raw_es
        self.assertGreaterEqual(b_slots[1]["raw_es"], b_slots[0]["raw_es"])
        self.assertGreaterEqual(b_slots[2]["raw_es"], b_slots[0]["raw_es"])
        self.assertEqual(b_slots[1]["expected_es"], round(b_slots[1]["raw_es"] * 2.0, 1))
        self.assertEqual(b_slots[0]["expected_es"], b_slots[0]["raw_es"])
        self.assertEqual(res["blessing"]["unfilled_slots"], [])
        self.assertIn("Aries", res["blessing"]["per_constellation_es"])

        # 3) 显式指定不符槽位约束的英雄时 Fail-Closed 抛出 BLESSING_SLOT_CONSTRAINT_MISMATCH
        bad_pin_cfg = {
            "expected_slots": 1,
            "slots": [
                {
                    "constellation": "Aries",
                    "required_attribute": "fire",
                    "required_role": "warrior",
                    "multiplier": 2,
                    "hero": "Alexa",
                }
            ],
        }
        with self.assertRaises(rp.RegearPipelineError) as ctx:
            rp.fill_blessing_slots(
                {"heroes": list(base_data["heroes"]), "items": list(all_items)},
                list(eq_high_es.values()),
                bad_pin_cfg,
                set(),
                herodata=herodata,
            )
        self.assertEqual(ctx.exception.code, "BLESSING_SLOT_CONSTRAINT_MISMATCH")

        # 4) 无候选英雄匹配约束时记入 unfilled_slots
        unfilled_cfg = {
            "expected_slots": 1,
            "slots": [
                {
                    "constellation": "Pisces",
                    "required_attribute": "light",
                    "required_role": "knight",
                    "multiplier": 1,
                }
            ],
        }
        unfilled_res = rp.fill_blessing_slots(
            {"heroes": list(base_data["heroes"]), "items": list(all_items)},
            list(eq_high_es.values()),
            unfilled_cfg,
            set(),
            herodata=herodata,
        )
        self.assertEqual(len(unfilled_res["slots"]), 0)
        self.assertEqual(len(unfilled_res["unfilled_slots"]), 1)
        self.assertEqual(unfilled_res["unfilled_slots"][0]["reason"], "NO_ELIGIBLE_HERO")

    def test_phase_b_usable_combat_4_plus_2_highest_es_and_role_constraints(self) -> None:
        # 1) 策略校验拦截 usable_blessing_heroes 与 pure_mule_heroes 冲突及非法 mode
        conflict_pol = {
            "waves": [{"wave": 1, "heroes": [{"name": "Straze"}]}],
            "usable_blessing_heroes": ["Krau"],
            "pure_mule_heroes": ["Krau"],
        }
        chk_c = rp.validate_policy(conflict_pol)
        self.assertFalse(chk_c["ok"])
        self.assertTrue(any("分层冲突" in e for e in chk_c["errors"]))

        bad_mode_pol = {
            "waves": [{"wave": 1, "heroes": [{"name": "Straze"}]}],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "slots": [{"constellation": "Aries", "hero": "Krau", "mode": "invalid_mode"}],
            },
        }
        chk_m = rp.validate_policy(bad_mode_pol)
        self.assertFalse(chk_m["ok"])
        self.assertTrue(any("mode" in e for e in chk_m["errors"]))

        # 2) 实用祝福角色（HP 坦克 Krau + 启动手 Ran）：
        #    - 池中有超高 ES 纯散件（6 种不同套装），以及两套合法 4+2（低分 Counter+Resist 与高分 Speed+Health）
        #    - 池中还有高 ES 但主属为 AttackPercent 的右三陷阱件（Krau 必须拒穿）
        scrap_sets = ("InjurySet", "RageSet", "RevengeSet", "UnitySet", "TorrentSet", "ImmunitySet")
        scrap_high = {
            slot: _make_item(
                f"scrap-hi-{slot}",
                gear=slot,
                set_name=scrap_sets[idx],
                main_type="HealthPercent" if slot in ("Necklace", "Ring") else ("Speed" if slot == "Boots" else "Attack"),
                main_val=65 if slot in ("Necklace", "Ring") else (45 if slot == "Boots" else 525),
                substats=[
                    {"type": "Speed", "value": 14, "rolls": 3},
                    {"type": "HealthPercent", "value": 18, "rolls": 2},
                    {"type": "DefensePercent", "value": 14, "rolls": 2},
                    {"type": "EffectResistancePercent", "value": 10, "rolls": 1},
                ],
            )
            for idx, slot in enumerate(("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots"))
        }
        eq_krau_atk_trap = _full_42(
            "krau-atk-trap",
            set4="SpeedSet",
            set2="HealthSet",
            spd=14,
            hp=6,
            atk=20,
            main_by_slot={
                "Necklace": ("AttackPercent", 65),
                "Ring": ("AttackPercent", 65),
                "Boots": ("AttackPercent", 65),
            },
        )
        eq_42_high = _full_42("krau-42-hi", set4="SpeedSet", set2="HealthSet", spd=12, hp=16, def_pct=12)
        eq_42_low = _full_42("krau-42-lo", set4="CounterSet", set2="ResistSet", spd=7, hp=10, def_pct=8)

        # 启动手 Ran：非速度鞋 ES 略高，但速度鞋 4+2 应优先获选
        eq_ran_non_spd = _full_42(
            "ran-atk-boots",
            set4="DestructionSet",
            set2="HitSet",
            spd=12,
            hp=10,
            atk=14,
            main_by_slot={"Boots": ("AttackPercent", 65)},
        )
        eq_ran_spd_boot = _make_item(
            "ran-spd-boots",
            gear="Boots",
            set_name="DestructionSet",
            main_type="Speed",
            main_val=45,
            substats=[
                {"type": "EffectivenessPercent", "value": 14, "rolls": 2},
                {"type": "HealthPercent", "value": 10, "rolls": 2},
                {"type": "DefensePercent", "value": 8, "rolls": 1},
                {"type": "AttackPercent", "value": 10, "rolls": 1},
            ],
        )
        eq_w1 = _full_42("w1-straze", set4="SpeedSet", set2="CriticalSet", spd=12)
        all_items = (
            list(eq_w1.values())
            + list(scrap_high.values())
            + list(eq_krau_atk_trap.values())
            + list(eq_42_high.values())
            + list(eq_42_low.values())
            + list(eq_ran_non_spd.values())
            + [eq_ran_spd_boot]
        )
        base_data = {
            "heroes": [
                {"id": "h-str", "name": "Straze", "atk": 4000, "hp": 11000, "def": 900, "spd": 220, "cr": 100, "cd": 280, "equipment": eq_w1},
                {"id": "h-krau", "name": "Krau", "equipment": {}},
                {"id": "h-ran", "name": "Ran", "equipment": {}},
            ],
            "items": all_items,
        }
        herodata = {
            "Straze": {"attribute": "dark", "role": "warrior", "zodiac": "ram"},
            "Krau": {"attribute": "ice", "role": "knight", "zodiac": "fish"},
            "Ran": {"attribute": "ice", "role": "assassin", "zodiac": "ram"},
        }
        policy = {
            "title": "实用祝福角色 4+2 与定位约束测试",
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "usable_blessing_heroes": [
                {"name": "Krau", "combat_role": "hp_tank"},
                {"name": "Ran", "combat_role": "opener"},
            ],
            "waves": [
                {
                    "wave": 1,
                    "heroes": [{"name": "Straze", "tier": "T0", "role": "atk_dps", "prefer_original_if_untouched": True}],
                }
            ],
            "blessing": {
                "enabled": True,
                "expected_slots": 2,
                "max_item_gs": 71.9,
                "max_item_spd": 15,
                "slots": [
                    {"constellation": "Pisces", "required_attribute": "ice", "required_role": "knight", "multiplier": 2, "hero": "Krau"},
                    {"constellation": "Aries", "required_attribute": "ice", "required_role": "assassin", "multiplier": 1, "hero": "Ran"},
                ],
            },
        }
        res = rp.run_regear_pipeline(base_data, policy, raw_data=base_data, herodata=herodata, dry_run=False)
        self.assertTrue(res["ok"], (res["audit"]["p0"], res["audit"]["p1"]))
        self.assertEqual(res["verdict"], "PASS")
        self.assertEqual(res["audit"]["checks_executed"], 15)

        heroes_by_name = {h["name"]: h for h in res["plan_data"]["heroes"]}
        krau_eq = heroes_by_name["Krau"]["equipment"]
        krau_sets = rp.rr.analyze_equipment_sets(krau_eq)
        self.assertTrue(krau_sets["is_4_plus_2"], krau_sets)
        # Krau 选到了高分 Speed+Health 4+2 而非散件、非低分 Counter+Resist、非 ATK% 陷阱件
        self.assertIn("SpeedSet", krau_sets["four_piece_sets"])
        self.assertIn("HealthSet", krau_sets["two_piece_sets"])
        for rslot in ("Necklace", "Ring", "Boots"):
            self.assertNotEqual(krau_eq[rslot]["main"]["type"], "AttackPercent")

        ran_eq = heroes_by_name["Ran"]["equipment"]
        ran_sets = rp.rr.analyze_equipment_sets(ran_eq)
        self.assertTrue(ran_sets["is_4_plus_2"], ran_sets)
        self.assertEqual(ran_eq["Boots"]["main"]["type"], "Speed")

    def test_phase_b_no_silent_degradation_and_explicit_pure_mule_and_allow_222(self) -> None:
        # 构造无任何 4 件套的纯散件二档池
        scrap_sets = ("HealthSet", "DefenseSet", "HitSet", "ResistSet", "UnitySet", "ImmunitySet")
        scrap_items = [
            _make_item(
                f"scrap-{slot}",
                gear=slot,
                set_name=scrap_sets[idx],
                main_type="HealthPercent" if slot in ("Necklace", "Ring") else ("Speed" if slot == "Boots" else "Attack"),
                main_val=65 if slot in ("Necklace", "Ring") else (45 if slot == "Boots" else 525),
                substats=[
                    {"type": "Speed", "value": 10, "rolls": 2},
                    {"type": "HealthPercent", "value": 14, "rolls": 2},
                    {"type": "DefensePercent", "value": 12, "rolls": 2},
                    {"type": "EffectResistancePercent", "value": 8, "rolls": 1},
                ],
            )
            for idx, slot in enumerate(("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots"))
        ]
        eq_w1 = _full_42("w1-str", set4="SpeedSet", set2="CriticalSet", spd=12)
        base_data = {
            "heroes": [
                {"id": "h-str", "name": "Straze", "atk": 4000, "hp": 11000, "def": 900, "spd": 220, "cr": 100, "cd": 280, "equipment": eq_w1},
                {"id": "h-choux", "name": "Choux", "equipment": {}},
                {"id": "h-mule", "name": "ToolMule3Star", "equipment": {}},
            ],
            "items": list(eq_w1.values()) + scrap_items,
        }
        herodata = {
            "Straze": {"attribute": "dark", "role": "warrior", "zodiac": "ram"},
            "Choux": {"attribute": "ice", "role": "warrior", "zodiac": "bull"},
            "ToolMule3Star": {"attribute": "fire", "role": "warrior", "zodiac": "ram"},
        }

        # 1) 实用角色 Choux 缺 4 件套：严禁静默塞散件，必须进 usable_blessing_unfilled 与告警
        pol_unfilled = {
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "waves": [{"wave": 1, "heroes": [{"name": "Straze", "prefer_original_if_untouched": True}]}],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "slots": [
                    {"constellation": "Taurus", "required_attribute": "ice", "required_role": "warrior", "hero": "Choux"}
                ],
            },
        }
        res_uf = rp.run_regear_pipeline(base_data, pol_unfilled, raw_data=base_data, herodata=herodata, dry_run=False)
        self.assertFalse(res_uf["ok"])
        choux_plan = {h["name"]: h for h in res_uf["plan_data"]["heroes"]}["Choux"]
        self.assertEqual(len(choux_plan["equipment"]), 0)
        self.assertEqual(len(res_uf["blessing"]["usable_blessing_unfilled"]), 1)
        self.assertEqual(res_uf["blessing"]["usable_blessing_unfilled"][0]["hero"], "Choux")
        self.assertEqual(res_uf["blessing"]["usable_blessing_unfilled"][0]["reason"], "NO_VALID_COMBAT_SET")
        self.assertTrue(len(res_uf["blessing"]["warnings"]) >= 1)
        self.assertIn("USABLE_BLESSING_UNFILLED", {f["code"] for f in res_uf["audit"]["p1"]})

        # 2) 显式 pure_mule_heroes 白名单（ToolMule3Star）：允许使用纯高 ES 散件且 15 项门禁全 PASS
        pol_mule = {
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "pure_mule_heroes": ["ToolMule3Star"],
            "waves": [{"wave": 1, "heroes": [{"name": "Straze", "prefer_original_if_untouched": True}]}],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "slots": [
                    {"constellation": "Aries", "required_attribute": "fire", "required_role": "warrior", "hero": "ToolMule3Star"}
                ],
            },
        }
        res_mule = rp.run_regear_pipeline(base_data, pol_mule, raw_data=base_data, herodata=herodata, dry_run=False)
        self.assertTrue(res_mule["ok"], (res_mule["audit"]["p0"], res_mule["audit"]["p1"]))
        self.assertEqual(res_mule["verdict"], "PASS")
        mule_plan = {h["name"]: h for h in res_mule["plan_data"]["heroes"]}["ToolMule3Star"]
        self.assertEqual(len(mule_plan["equipment"]), 6)
        self.assertEqual(res_mule["blessing"]["slots"][0]["mode"], "mule")

        # 3) 显式 allow_222=True 时接受合法三套 2 件套（2+2+2）
        items_222 = [
            _make_item(
                f"s222-{slot}",
                gear=slot,
                set_name=("HealthSet" if idx < 2 else ("DefenseSet" if idx < 4 else "ResistSet")),
                main_type="HealthPercent" if slot in ("Necklace", "Ring") else ("Speed" if slot == "Boots" else "Attack"),
                main_val=65 if slot in ("Necklace", "Ring") else (45 if slot == "Boots" else 525),
                substats=[
                    {"type": "Speed", "value": 9, "rolls": 2},
                    {"type": "HealthPercent", "value": 14, "rolls": 2},
                    {"type": "DefensePercent", "value": 10, "rolls": 2},
                    {"type": "EffectResistancePercent", "value": 8, "rolls": 1},
                ],
            )
            for idx, slot in enumerate(("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots"))
        ]
        base_222 = {
            "heroes": [
                {"id": "h-str", "name": "Straze", "atk": 4000, "hp": 11000, "def": 900, "spd": 220, "cr": 100, "cd": 280, "equipment": eq_w1},
                {"id": "h-choux", "name": "Choux", "equipment": {}},
            ],
            "items": list(eq_w1.values()) + items_222,
        }
        pol_222 = {
            "exclude_storage": True,
            "pve_protected": ["Sigret"],
            "allow_222": True,
            "waves": [{"wave": 1, "heroes": [{"name": "Straze", "prefer_original_if_untouched": True}]}],
            "blessing": {
                "enabled": True,
                "expected_slots": 1,
                "allow_222": True,
                "slots": [
                    {"constellation": "Taurus", "required_attribute": "ice", "required_role": "warrior", "hero": "Choux"}
                ],
            },
        }
        res_222 = rp.run_regear_pipeline(base_222, pol_222, raw_data=base_222, herodata=herodata, dry_run=False)
        self.assertTrue(res_222["ok"], (res_222["audit"]["p0"], res_222["audit"]["p1"]))
        self.assertEqual(res_222["blessing"]["slots"][0]["set_pattern"], "2+2+2")

    def test_capture_pktmon_integrity_gates_and_cli_args(self) -> None:
        # 1) 0 英雄残包被 --min-heroes 拦截
        bad_empty = {"heroes": [], "items": [_make_item("i-90", level=90)]}
        chk_empty = cp.validate_capture_integrity(bad_empty, min_heroes=1)
        self.assertFalse(chk_empty["ok"])
        self.assertIn("TCP 丢包", chk_empty["errors"][0])

        # 2) --expect-lv90-ids 拦截缺失 ID 与仍为 Lv85 的装备
        partial_export = {
            "heroes": [{"id": f"h-{i}", "name": f"Hero{i}"} for i in range(105)],
            "items": [
                {"id": "eq-1", "ingameId": "1001", "level": 90},
                {"id": "eq-2", "ingameId": "1002", "level": 85},
            ],
        }
        chk_fail = cp.validate_capture_integrity(
            partial_export,
            min_heroes=100,
            expect_lv90_ids=["eq-1", "eq-2", "eq-missing"],
        )
        self.assertFalse(chk_fail["ok"])
        self.assertEqual(chk_fail["missing_lv90_ids"], ["eq-missing"])
        self.assertEqual(chk_fail["not_lv90_items"], [{"id": "eq-2", "level": 85}])

        # 3) 全部达标（含按 JSON 重铸审计文件解析 ID）通过
        with tempfile.TemporaryDirectory() as td:
            audit_p = os.path.join(td, "reforge_audit.json")
            with open(audit_p, "w", encoding="utf-8") as fh:
                json.dump({"executed": [{"id": "eq-1"}]}, fh)
            parsed_ids = cp.parse_expect_lv90_ids(audit_p)
            self.assertEqual(parsed_ids, ["eq-1"])
            chk_ok = cp.validate_capture_integrity(partial_export, min_heroes=100, expect_lv90_ids=parsed_ids)
            self.assertTrue(chk_ok["ok"])

        # 4) CLI capture 参数解析校验
        ns = e7_cli.build_parser().parse_args(
            ["capture", "--pcap", "a.pcap", "--out", "o.json", "--min-heroes", "100", "--expect-lv90-ids", "eq-1,eq-2"]
        )
        self.assertEqual(ns.cmd, "capture")
        self.assertEqual(ns.min_heroes, 100)
        self.assertEqual(ns.expect_lv90_ids, "eq-1,eq-2")

    def test_p2_12_zh_map_alignment_and_unconfirmed_none_slot_constraints(self) -> None:
        # 1. zh_map 传入后，pure_mule_heroes 填中文名也能匹配英文英雄（与 regear_report 对齐）
        eq_slots = ("Weapon", "Helmet", "Armor", "Necklace", "Ring", "Boots")
        avail_items = [
            {
                "id": f"m_it_{i}",
                "gear": part,
                "set": ("SpeedSet", "HealthSet", "DefenseSet", "CritSet", "HitSet", "ResistSet")[i],
                "rank": "Epic",
                "level": 85,
                "enhance": 15,
                "main": {"type": "Speed" if part == "Boots" else "HealthPercent", "value": 40},
                "substats": [
                    {"type": "HealthPercent", "value": 15},
                    {"type": "DefensePercent", "value": 12},
                    {"type": "Speed", "value": 6},
                ],
                "storage": False,
            }
            for i, part in enumerate(eq_slots)
        ]
        plan_data = {
            "heroes": [{"id": "h_custom", "name": "CustomOnlyHero", "equipment": {}}],
            "items": list(avail_items),
        }
        # 槽位 1 故意将 required_attribute/required_role 置 None（模拟实屏未识别）
        blessing_cfg = {
            "expected_slots": 1,
            "slots": [
                {
                    "constellation": "Aries",
                    "required_zodiac": "aries",
                    "required_attribute": None,
                    "required_role": None,
                    "multiplier": 1,
                    "hero": "CustomOnlyHero",
                }
            ],
        }
        res = rp.fill_blessing_slots(
            plan_data,
            avail_items,
            blessing_cfg,
            set(),
            pure_mule_heroes=["自定义专属中文名"],
            zh_map={"CustomOnlyHero": "自定义专属中文名"},
        )
        # 确认经 zh_map 识别为纯仓管 mule，放行散件
        self.assertEqual(res["slots"][0]["mode"], "mule")
        # 确认未识别的 None 约束输出显式未确认提醒，绝不静默当无约束
        self.assertEqual(len(res["unconfirmed_constraint_slots"]), 1)
        missing = res["unconfirmed_constraint_slots"][0]["missing_constraints"]
        self.assertIn("required_attribute", missing)
        self.assertIn("required_role", missing)
        self.assertTrue(any("未确认槽位约束" in w for w in res["warnings"]))

        # 显式声明 "any" 的通用槽不误报未确认
        blessing_any = {
            "expected_slots": 1,
            "slots": [
                {
                    "constellation": "Universal",
                    "required_zodiac": "any",
                    "required_attribute": "any",
                    "required_role": "any",
                    "multiplier": 1,
                    "hero": "CustomOnlyHero",
                }
            ],
        }
        plan_data2 = {
            "heroes": [{"id": "h_custom", "name": "CustomOnlyHero", "equipment": {}}],
            "items": [dict(x) for x in avail_items],
        }
        res_any = rp.fill_blessing_slots(
            plan_data2,
            list(plan_data2["items"]),
            blessing_any,
            set(),
            pure_mule_heroes=["自定义专属中文名"],
            zh_map={"CustomOnlyHero": "自定义专属中文名"},
        )
        self.assertEqual(res_any["unconfirmed_constraint_slots"], [])

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("regear_pipeline.py", "test_regear_pipeline.py", "capture_pktmon.py"):
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在 Python 分号语句: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    self.assertNotEqual(node.body[0].lineno, node.lineno, f"{fname}:{node.lineno} 单行 def")
            if not fname.startswith("test_"):
                self.assertIsNone(re.search(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/", src))


if __name__ == "__main__":
    unittest.main()
