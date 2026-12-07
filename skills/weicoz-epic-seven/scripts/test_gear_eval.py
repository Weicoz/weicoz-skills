#!/usr/bin/env python3
"""
skills/weicoz-epic-seven/scripts/gear_eval.py 与 e7_cli.py 自动化测试套件。
覆盖 1,354 件实盘回测红队修订版全部关键规则与全部 CLI 子命令自检。
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import e7_cli
import gear_eval as ge


def make_item(
    *,
    level: int = 85,
    rank: str = "Epic",
    enhance: int = 0,
    set_name: str = "SpeedSet",
    gear: str = "Weapon",
    main_type: str = "Attack",
    main_val: float = 0,
    subs: list[tuple] | None = None,
    code: str = "",
    storage: bool = False,
    equipped_id: str = "",
) -> dict:
    sub_list = []
    for entry in (subs or []):
        if len(entry) == 2:
            t, v = entry
            sub_list.append({"type": t, "value": v})
        else:
            t, v, r = entry
            sub_list.append({"type": t, "value": v, "rolls": r})
    it = {
        "level": level,
        "rank": rank,
        "enhance": enhance,
        "set": set_name,
        "gear": gear,
        "main": {"type": main_type, "value": main_val},
        "substats": sub_list,
        "storage": storage,
        "ingameEquippedId": equipped_id,
    }
    if code:
        it["code"] = code
    return it


class TestLevelAndQualityGates(unittest.TestCase):
    """需求 1：等级/品质严格拦截 + esh1_* Origin 赠装等级修正 + 品质优先于等级。"""

    def test_esh1_origin_gift_level_fix(self):
        cases = [
            ("Boots", "Speed", 40),
            ("Ring", "AttackPercent", 60),
            ("Weapon", "Attack", 475),
            ("Armor", "Defense", 285),
        ]
        for gear, mtype, mval in cases:
            with self.subTest(gear=gear, mtype=mtype, mval=mval):
                it = make_item(
                    code="esh1_gift_01",
                    level=56,
                    enhance=15,
                    gear=gear,
                    main_type=mtype,
                    main_val=mval,
                    subs=[("AttackPercent", 18), ("CriticalHitChancePercent", 10), ("CriticalHitDamagePercent", 12), ("Speed", 6)],
                )
                self.assertEqual(ge.effective_level(it), 78)
                plain_lv56 = dict(it, code="normal_56")
                plain_lv85 = dict(it, code="normal_85", level=85)
                self.assertEqual(ge.effective_level(plain_lv56), 56)
                self.assertGreater(ge.est_ingame_es(it), ge.est_ingame_es(plain_lv56))
                self.assertLess(ge.est_ingame_es(it), ge.est_ingame_es(plain_lv85))
                res = ge.evaluate_piece(it)
                self.assertEqual(res["effective_level"], 78)

    def test_esh1_without_lv78_main_keeps_56(self):
        it = make_item(code="esh1_low", level=56, enhance=15, gear="Boots", main_type="Speed", main_val=30)
        self.assertEqual(ge.effective_level(it), 56)

    def test_low_rank_always_stoploss(self):
        for rank in ("Rare", "Good", "Normal"):
            with self.subTest(rank=rank):
                it = make_item(
                    level=88,
                    rank=rank,
                    enhance=0,
                    subs=[("Speed", 4), ("AttackPercent", 8), ("CriticalHitChancePercent", 5)],
                )
                res = ge.evaluate_piece(it)
                self.assertTrue(res["verdict"].startswith("❌"), res["verdict"])

    def test_lv84_or_lower_plus0_gate(self):
        # <=Lv84 +0 无 4 速（即使高分或 3 速速度套）直接止损
        it_high_gs = make_item(
            level=78,
            rank="Epic",
            enhance=0,
            set_name="SpeedSet",
            subs=[("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7), ("Speed", 3)],
        )
        self.assertTrue(ge.evaluate_piece(it_high_gs)["verdict"].startswith("❌"))

        # <=Lv84 +0 有 4 速红/紫（非鞋）允许赌速
        for rank in ("Epic", "Heroic"):
            it_4spd = make_item(
                level=78,
                rank=rank,
                enhance=0,
                gear="Weapon",
                subs=[("Speed", 4), ("AttackPercent", 6), ("HealthPercent", 6)],
            )
            self.assertTrue(ge.evaluate_piece(it_4spd)["verdict"].startswith("🔥"))

        # <=Lv84 +0 鞋子即使 4 速也止损（鞋子不进赌速）
        it_boots = make_item(
            level=78,
            rank="Epic",
            enhance=0,
            gear="Boots",
            main_type="AttackPercent",
            subs=[("Speed", 4), ("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7)],
        )
        self.assertTrue(ge.evaluate_piece(it_boots)["verdict"].startswith("❌"))

    def test_quality_precedes_level_lv88_heroic(self):
        # Lv88 紫装 +0 ES≈26.3：若误走 Lv88 红线(29/27)会误止损，走紫装线(22)应绿灯继续强
        it = make_item(
            level=88,
            rank="Heroic",
            enhance=0,
            set_name="SpeedSet",
            subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6)],
        )
        res = ge.evaluate_piece(it)
        self.assertAlmostEqual(res["es"], 26.3, places=1)
        self.assertTrue(res["verdict"].startswith("✅"), res["verdict"])


class TestBootsNoTrackB(unittest.TestCase):
    """需求 2：修复非速度主属鞋进赌速 Bug——所有鞋子均不进轨道 B。"""

    def test_non_speed_boots_never_enter_track_b(self):
        it = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="SpeedSet",
            gear="Boots",
            main_type="AttackPercent",
            subs=[("Speed", 4), ("EffectivenessPercent", 4), ("EffectResistancePercent", 4), ("Defense", 24)],
        )
        res = ge.evaluate_piece(it)
        self.assertFalse(res["verdict"].startswith("🔥"), res["verdict"])
        self.assertTrue(res["verdict"].startswith("❌"), res["verdict"])

    def test_non_speed_boots_high_spd_plus9_never_track_b(self):
        it = make_item(
            level=85,
            rank="Epic",
            enhance=9,
            set_name="SpeedSet",
            gear="Boots",
            main_type="HealthPercent",
            subs=[("Speed", 12), ("EffectivenessPercent", 4), ("EffectResistancePercent", 4), ("Attack", 33)],
        )
        res = ge.evaluate_piece(it)
        self.assertFalse(res["verdict"].startswith("🔥"), res["verdict"])


class TestSynergyAndNewSets(unittest.TestCase):
    """需求 3：6 套新套装 + 套装×主属强冲突 + 单/双固定值 + 命抗分叉。"""

    def test_six_new_sets_in_whitelist_and_parser(self):
        expected = {
            "FervorSet": "全力套",
            "WeakeningSet": "弱化套",
            "ReversalSet": "逆转套",
            "RiposteSet": "反制套",
            "RevengeSet": "复仇套",
            "UnitySet": "夹攻套",
        }
        for key, zh in expected.items():
            self.assertEqual(ge.SET_ZH.get(key), zh)
            self.assertIn(key, ge.EXTENDED_SET_WHITELIST)
            parsed = ge.parse_single_spec(f"lv=85 rank=红 enh=0 set={zh} gear=武器 main=固定攻 subs=攻击%:8,暴击率%:5,暴击伤害%:7,速度:2")
            self.assertEqual(parsed["set"], key)

    def test_strong_set_main_conflicts(self):
        # 激流套 血%/防% 主属无 4 速止损
        for mtype in ("HealthPercent", "DefensePercent"):
            it = make_item(
                set_name="TorrentSet",
                gear="Ring",
                main_type=mtype,
                subs=[("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7), ("Speed", 3)],
            )
            res = ge.evaluate_piece(it)
            self.assertTrue(res["verdict"].startswith("❌"), res["verdict"])

        # 攻击/毁灭/穿透/全力套 抗性%/命中% 主属无 4 速止损
        for sname in ("AttackSet", "DestructionSet", "PenetrationSet", "FervorSet"):
            for mtype in ("EffectResistancePercent", "EffectivenessPercent"):
                it = make_item(
                    set_name=sname,
                    gear="Ring",
                    main_type=mtype,
                    subs=[("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7), ("Speed", 3)],
                )
                res = ge.evaluate_piece(it)
                self.assertTrue(res["verdict"].startswith("❌"), f"{sname}+{mtype}: {res['verdict']}")

        # 强冲突但有 4 速赌速（非鞋）允许进轨道 B
        it_4spd = make_item(
            set_name="TorrentSet",
            gear="Ring",
            main_type="HealthPercent",
            subs=[("Speed", 4), ("AttackPercent", 6), ("CriticalHitChancePercent", 4), ("CriticalHitDamagePercent", 5)],
        )
        self.assertTrue(ge.evaluate_piece(it_4spd)["verdict"].startswith("🔥"))

    def test_flat_substats_rules(self):
        # 双固定值无赌速直接止损（即使分数达标）
        it_dual = make_item(
            enhance=6,
            subs=[("AttackPercent", 22), ("CriticalHitChancePercent", 10), ("Attack", 44), ("Defense", 30)],
        )
        self.assertTrue(ge.evaluate_piece(it_dual)["verdict"].startswith("❌"))

        # 双固定值有 4 速赌速允许保留赌速
        it_dual_spd = make_item(
            enhance=0,
            subs=[("Speed", 4), ("AttackPercent", 6), ("Attack", 33), ("Defense", 24)],
        )
        self.assertTrue(ge.evaluate_piece(it_dual_spd)["verdict"].startswith("🔥"))

        # 单固定值 85 红：其余 3 条同向协同 + 达 ES 绿线 -> 绿灯
        it_single_ok = make_item(
            enhance=3,
            set_name="DestructionSet",
            subs=[("AttackPercent", 12), ("CriticalHitChancePercent", 6), ("CriticalHitDamagePercent", 7), ("Attack", 44)],
        )
        res_ok = ge.evaluate_piece(it_single_ok)
        self.assertGreaterEqual(res_ok["es"], 38.0)
        self.assertTrue(res_ok["verdict"].startswith("✅"), res_ok["verdict"])

        # 单固定值 85 红：其余 3 条同向协同，但仅在黄灯(36 < 38) -> 止损
        it_single_yellow = make_item(
            enhance=3,
            set_name="DestructionSet",
            subs=[("AttackPercent", 10), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6), ("Attack", 33)],
        )
        res_y = ge.evaluate_piece(it_single_yellow)
        self.assertTrue(35.0 <= res_y["es"] < 38.0, res_y["es"])
        self.assertTrue(res_y["verdict"].startswith("❌"), res_y["verdict"])

        # 单固定值 85 红：其余 3 条不同向协同，即使达绿线 -> 止损
        it_single_mixed = make_item(
            enhance=3,
            set_name="HealthSet",
            subs=[("CriticalHitChancePercent", 10), ("EffectivenessPercent", 8), ("EffectResistancePercent", 8), ("Attack", 44)],
        )
        res_m = ge.evaluate_piece(it_single_mixed)
        self.assertGreaterEqual(res_m["es"], 38.0)
        self.assertTrue(res_m["verdict"].startswith("❌"), res_m["verdict"])

    def test_eff_res_no_plus0_veto_and_plus6_fork_stoploss(self):
        # +0 速度主属鞋带命+抗（ES=25）必须保留
        it_spd_boots = make_item(
            enhance=0,
            set_name="CounterSet",
            gear="Boots",
            main_type="Speed",
            subs=[("HealthPercent", 5), ("DefensePercent", 5), ("EffectivenessPercent", 5), ("EffectResistancePercent", 6)],
        )
        res_b = ge.evaluate_piece(it_spd_boots)
        self.assertAlmostEqual(res_b["es"], 25.0, places=1)
        self.assertTrue(res_b["verdict"].startswith("✅"), res_b["verdict"])

        # +0 纯辅助 血%+防%+命%+抗%（ES=26）必须保留
        it_sup = make_item(
            enhance=0,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 6), ("DefensePercent", 6), ("EffectivenessPercent", 5), ("EffectResistancePercent", 5)],
        )
        res_s = ge.evaluate_piece(it_sup)
        self.assertAlmostEqual(res_s["es"], 26.0, places=1)
        self.assertTrue(res_s["verdict"].startswith("✅"), res_s["verdict"])

        # +6 仅命中跳点（rolls=2），抗性未跳点（rolls=1）-> 不触发分叉止损
        it_p6_one = make_item(
            enhance=6,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 10, 1), ("DefensePercent", 8, 1), ("EffectivenessPercent", 14, 2), ("EffectResistancePercent", 6, 1)],
        )
        res_one = ge.evaluate_piece(it_p6_one)
        self.assertTrue(res_one["verdict"].startswith("✅"), res_one["verdict"])

        # +6 命中与抗性双向均跳点（rolls>=2）-> 触发分叉止损
        it_p6_fork = make_item(
            enhance=6,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 8, 1), ("DefensePercent", 8, 1), ("EffectivenessPercent", 14, 2), ("EffectResistancePercent", 13, 2)],
        )
        res_fork = ge.evaluate_piece(it_p6_fork)
        self.assertTrue(res_fork["verdict"].startswith("❌"), res_fork["verdict"])
        self.assertIn("双向分叉", res_fork["verdict"])

        # 未提供 rolls 时，+6 命>=9 且 抗>=9 也可自动反推 rolls>=2 触发分叉止损
        it_p6_inferred = make_item(
            enhance=6,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 8), ("DefensePercent", 8), ("EffectivenessPercent", 12), ("EffectResistancePercent", 11)],
        )
        self.assertTrue(ge.evaluate_piece(it_p6_inferred)["verdict"].startswith("❌"))


class TestCalibratedESAndDualTrack(unittest.TestCase):
    """需求 4：按等级校准 est_ingame_es() + 轨道 A / 轨道 B 修订线。"""

    def test_est_ingame_es_calibrated_by_level_and_enhance(self):
        subs = [("AttackPercent", 10), ("HealthPercent", 10)]
        levels = [70, 78, 85, 88, 90]
        scores_p15 = [ge.est_ingame_es(make_item(level=lv, enhance=15, subs=subs)) for lv in levels]
        self.assertEqual(scores_p15, sorted(scores_p15))
        self.assertEqual(len(set(scores_p15)), len(levels))
        # Lv85 校准基准：+0=+4, +3=+8, +6=+12, +9=+16, +12=+20, +15=+25
        for enh, bonus in [(0, 4.0), (3, 8.0), (6, 12.0), (9, 16.0), (12, 20.0), (15, 25.0)]:
            es = ge.est_ingame_es(make_item(level=85, enhance=enh, subs=subs))
            self.assertAlmostEqual(es, 20.0 + bonus, places=1)

    def test_track_a_plus0_tiered_cuts(self):
        # 稀缺套（免疫/激流/穿透）+0 放宽至 25
        for sname in ("ImmunitySet", "TorrentSet", "PenetrationSet"):
            it_25 = make_item(set_name=sname, subs=[("AttackPercent", 6), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6), ("HealthPercent", 0.2)])
            # GS = 6 + 8 + 6.84 + 0.2 = 21.0 -> ES = 25.0
            self.assertAlmostEqual(ge.est_ingame_es(it_25), 25.0, places=1)
            self.assertTrue(ge.evaluate_piece(it_25)["verdict"].startswith("✅"))

        # 普通有协同套 +0 要求 >=26（25.5 止损，26.0 绿灯）
        it_syn_255 = make_item(set_name="SpeedSet", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 5.7), ("HealthPercent", 0)])
        self.assertAlmostEqual(ge.est_ingame_es(it_syn_255), 25.5, places=1)
        self.assertTrue(ge.evaluate_piece(it_syn_255)["verdict"].startswith("❌"))

        it_syn_26 = make_item(set_name="SpeedSet", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6.14), ("HealthPercent", 0)])
        self.assertGreaterEqual(ge.est_ingame_es(it_syn_26), 26.0)
        self.assertTrue(ge.evaluate_piece(it_syn_26)["verdict"].startswith("✅"))

        # 无协同普通套 +0 要求 >=28（27.0 止损，28.0 绿灯）
        it_nosyn_27 = make_item(set_name="HitSet", subs=[("CriticalHitChancePercent", 5), ("HealthPercent", 5), ("EffectivenessPercent", 5), ("EffectResistancePercent", 5)])
        self.assertAlmostEqual(ge.est_ingame_es(it_nosyn_27), 27.0, places=1)
        self.assertTrue(ge.evaluate_piece(it_nosyn_27)["verdict"].startswith("❌"))

        it_nosyn_28 = make_item(set_name="HitSet", subs=[("CriticalHitChancePercent", 5), ("HealthPercent", 6), ("EffectivenessPercent", 5), ("EffectResistancePercent", 5)])
        self.assertAlmostEqual(ge.est_ingame_es(it_nosyn_28), 28.0, places=1)
        self.assertTrue(ge.evaluate_piece(it_nosyn_28)["verdict"].startswith("✅"))

    def test_track_b_speed_set_epic_revised(self):
        # 85 速度套红：+0>=3 / +3>=6 / +6>=8 / +9>=10 / +12>=12
        for enh, cut in [(0, 3), (3, 6), (6, 8), (9, 10), (12, 12)]:
            ok = make_item(set_name="SpeedSet", rank="Epic", enhance=enh, gear="Armor", subs=[("Speed", cut)])
            bad = make_item(set_name="SpeedSet", rank="Epic", enhance=enh, gear="Armor", subs=[("Speed", cut - 1)])
            self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"+{enh} cut={cut}")
            self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"+{enh} cut={cut-1}")

    def test_track_b_non_speed_epic_revised(self):
        # 85 非速度红：武器/头盔 +0 放宽至 3，衣服/项链/戒指需 4；+3>=7/+6>=10/+9>=12/+12>=14
        for gear in ("Weapon", "Helmet"):
            it3 = make_item(set_name="CounterSet", rank="Epic", enhance=0, gear=gear, subs=[("Speed", 3)])
            self.assertTrue(ge.evaluate_piece(it3)["verdict"].startswith("🔥"), gear)
        for gear in ("Armor", "Necklace", "Ring"):
            mtype = "Defense" if gear == "Armor" else "HealthPercent"
            it3 = make_item(set_name="CounterSet", rank="Epic", enhance=0, gear=gear, main_type=mtype, subs=[("Speed", 3)])
            it4 = make_item(set_name="CounterSet", rank="Epic", enhance=0, gear=gear, main_type=mtype, subs=[("Speed", 4)])
            self.assertFalse(ge.evaluate_piece(it3)["verdict"].startswith("🔥"), gear)
            self.assertTrue(ge.evaluate_piece(it4)["verdict"].startswith("🔥"), gear)

        for enh, cut in [(3, 7), (6, 10), (9, 12), (12, 14)]:
            ok = make_item(set_name="CounterSet", rank="Epic", enhance=enh, gear="Weapon", subs=[("Speed", cut)])
            bad = make_item(set_name="CounterSet", rank="Epic", enhance=enh, gear="Weapon", subs=[("Speed", cut - 1)])
            self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"+{enh} cut={cut}")
            self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"+{enh} cut={cut-1}")

    def test_track_b_heroic_weapon_helmet_vs_other_slots(self):
        # 85 紫装武/头：+0>=3 / +3>=6 / +6>=9 / +9>=12
        for gear in ("Weapon", "Helmet"):
            for enh, cut in [(0, 3), (3, 6), (6, 9), (9, 12)]:
                ok = make_item(set_name="HitSet", rank="Heroic", enhance=enh, gear=gear, subs=[("Speed", cut)])
                bad = make_item(set_name="HitSet", rank="Heroic", enhance=enh, gear=gear, subs=[("Speed", cut - 1)])
                self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"{gear} +{enh}")
                self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"{gear} +{enh} low")

        # 85 紫装其余非鞋部位：+0>=4 / +3>=7 / +6>=11 / +9>=14
        for enh, cut in [(0, 4), (3, 7), (6, 11), (9, 14)]:
            ok = make_item(set_name="SpeedSet", rank="Heroic", enhance=enh, gear="Armor", subs=[("Speed", cut)])
            bad = make_item(set_name="SpeedSet", rank="Heroic", enhance=enh, gear="Armor", subs=[("Speed", cut - 1)])
            self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"Armor +{enh}")
            self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"Armor +{enh} low")

    def test_track_b_flat_right_rules(self):
        # 右三件固定主属：3 速即使速度套红也止损
        it0_3 = make_item(set_name="SpeedSet", rank="Epic", enhance=0, gear="Ring", main_type="Attack", subs=[("Speed", 3)])
        self.assertTrue(ge.evaluate_piece(it0_3)["verdict"].startswith("❌"))

        # +0 4 速允许起赌
        it0_4 = make_item(set_name="HitSet", rank="Epic", enhance=0, gear="Ring", main_type="Attack", subs=[("Speed", 4)])
        self.assertTrue(ge.evaluate_piece(it0_4)["verdict"].startswith("🔥"))

        # +3 不跳速（rolls=1）直接止损；跳速（rolls=2, 6速）继续
        it3_nojump = make_item(set_name="SpeedSet", rank="Epic", enhance=3, gear="Necklace", main_type="Health", subs=[("Speed", 4, 1), ("AttackPercent", 14, 2)])
        self.assertTrue(ge.evaluate_piece(it3_nojump)["verdict"].startswith("❌"))

        it3_jump = make_item(set_name="SpeedSet", rank="Epic", enhance=3, gear="Necklace", main_type="Health", subs=[("Speed", 6, 2), ("AttackPercent", 6, 1)])
        self.assertTrue(ge.evaluate_piece(it3_jump)["verdict"].startswith("🔥"))

        # 一旦 +9 >= 11 或 +12 >= 13 绝不止损
        it9_11 = make_item(set_name="HitSet", rank="Epic", enhance=9, gear="Ring", main_type="Defense", subs=[("Speed", 11, 4)])
        res9 = ge.evaluate_piece(it9_11)
        self.assertTrue(res9["verdict"].startswith("🔥"))
        self.assertIn("绝不止损", res9["verdict"])

        it12_13 = make_item(set_name="HitSet", rank="Epic", enhance=12, gear="Necklace", main_type="Attack", subs=[("Speed", 13, 4)])
        res12 = ge.evaluate_piece(it12_13)
        self.assertTrue(res12["verdict"].startswith("🔥"))
        self.assertIn("绝不止损", res12["verdict"])


class TestTightenedCrossArchetypes(unittest.TestCase):
    """需求 5：收紧 K1–K8 跨界保底双门槛。"""

    def test_k1_k7_require_yellow_es_and_raised_core_thresholds(self):
        # +9 达黄灯(57 >= 56)，但核心单条仅 15% < 16% -> 不触发 K7
        it_p9_low_core = make_item(
            enhance=9,
            set_name="DestructionSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 15), ("DefensePercent", 12), ("EffectResistancePercent", 8), ("EffectivenessPercent", 6)],
        )
        res = ge.evaluate_piece(it_p9_low_core)
        self.assertAlmostEqual(res["es"], 57.0, places=1)
        self.assertEqual(res["archetypes"], [])

        # +9 达黄灯(58 >= 56) 且核心单条 16% >= 16% -> 触发 K7 黄灯跨界保留
        it_p9_ok = make_item(
            enhance=9,
            set_name="DestructionSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 16), ("DefensePercent", 12), ("EffectResistancePercent", 8), ("EffectivenessPercent", 6)],
        )
        res_ok = ge.evaluate_piece(it_p9_ok)
        self.assertAlmostEqual(res_ok["es"], 58.0, places=1)
        self.assertTrue(any("K7" in a for a in res_ok["archetypes"]))
        self.assertTrue(res_ok["verdict"].startswith("💎"), res_ok["verdict"])

        # +9 未达黄灯(54 < 56) 即使单条 18% -> K7 不保底，红灯止损
        it_p9_below_yellow = make_item(
            enhance=9,
            set_name="DestructionSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 18), ("DefensePercent", 10), ("EffectResistancePercent", 5), ("EffectivenessPercent", 5)],
        )
        res_bad = ge.evaluate_piece(it_p9_below_yellow)
        self.assertLess(res_bad["es"], 56.0)
        self.assertEqual(res_bad["archetypes"], [])
        self.assertTrue(res_bad["verdict"].startswith("❌"), res_bad["verdict"])

        # +12 要求核心单条 >= 20%：19% 不触发 K1，20% 触发 K1
        it_p12_19 = make_item(
            enhance=12,
            set_name="DestructionSet",
            gear="Weapon",
            subs=[("AttackPercent", 19), ("CriticalHitDamagePercent", 16), ("HealthPercent", 6), ("DefensePercent", 4)],
        )
        res_19 = ge.evaluate_piece(it_p12_19)
        self.assertTrue(67.0 <= res_19["es"] < 71.0, res_19["es"])
        self.assertFalse(any("K1" in a for a in res_19["archetypes"]))

        it_p12_20 = make_item(
            enhance=12,
            set_name="DestructionSet",
            gear="Weapon",
            subs=[("AttackPercent", 20), ("CriticalHitDamagePercent", 16), ("HealthPercent", 5), ("DefensePercent", 4)],
        )
        res_20 = ge.evaluate_piece(it_p12_20)
        self.assertTrue(67.0 <= res_20["es"] < 71.0, res_20["es"])
        self.assertTrue(any("K1" in a for a in res_20["archetypes"]))
        self.assertTrue(res_20["verdict"].startswith("💎"), res_20["verdict"])

    def test_k1_k7_set_compatibility_enforced(self):
        # 暴击套不兼容 K1 必暴核（0 暴击浪费暴击套）
        it_crit_k1 = make_item(
            enhance=12,
            set_name="CriticalSet",
            gear="Weapon",
            subs=[("AttackPercent", 22), ("CriticalHitDamagePercent", 16), ("HealthPercent", 6), ("DefensePercent", 4)],
        )
        self.assertFalse(any("K1" in a for a in ge.detect_cross_archetypes(it_crit_k1)))

        # 抗性套不兼容 K5 命中输出
        it_res_k5 = make_item(
            enhance=9,
            set_name="ResistSet",
            gear="Weapon",
            subs=[("EffectivenessPercent", 18), ("AttackPercent", 14), ("Speed", 6), ("HealthPercent", 4)],
        )
        self.assertFalse(any("K5" in a for a in ge.detect_cross_archetypes(it_res_k5)))

    def test_only_k8_rescues_below_yellow(self):
        # +12 ES=63.8 < 67（红灯），但单条生命% 35% 命中 K8 极值 -> 允许保底
        it_k8 = make_item(
            enhance=12,
            set_name="AttackSet",
            gear="Weapon",
            subs=[("HealthPercent", 35), ("CriticalHitChancePercent", 3), ("Defense", 24)],
        )
        res = ge.evaluate_piece(it_k8)
        self.assertLess(res["es"], 67.0)
        self.assertTrue(any("K8" in a for a in res["archetypes"]))
        self.assertTrue(res["verdict"].startswith("💎"), res["verdict"])


class TestReforgeAndStorageAndCLI(unittest.TestCase):
    """需求 6：重铸推荐过滤 + storage 布尔判定 + 全部 CLI 子命令自检。"""

    def test_storage_helper_and_reforge_filter(self):
        self.assertTrue(ge.is_in_storage({"storage": True}))
        self.assertFalse(ge.is_in_storage({"storage": False}))
        self.assertFalse(ge.is_in_storage({"storage": "storage"}))
        self.assertFalse(ge.is_in_storage({}))

        items = [
            # 低分且低速 (GS=52 < 55, spd=10 < 13) -> 过滤
            make_item(level=85, enhance=15, subs=[("AttackPercent", 32), ("Speed", 10)]),
            # 达 GS>=55 (GS=56, spd=8) -> 保留
            make_item(level=85, enhance=15, subs=[("AttackPercent", 40), ("Speed", 8)]),
            # 低分但达速>=13 (GS=46, spd=14) -> 保留
            make_item(level=85, enhance=15, subs=[("AttackPercent", 18), ("Speed", 14)]),
            # 非 Lv85 (esh1_ 真实 Lv78) -> 过滤
            make_item(code="esh1_w", level=56, enhance=15, main_type="Attack", main_val=475, subs=[("AttackPercent", 45), ("Speed", 15)]),
            # 未满级 (+12) -> 过滤
            make_item(level=85, enhance=12, subs=[("AttackPercent", 45), ("Speed", 15)]),
        ]
        recs = ge.recommend_reforge(items)
        self.assertEqual(len(recs), 2)
        self.assertEqual(int(ge.spd_sub(recs[0])), 14)
        self.assertAlmostEqual(ge.calc_gs(recs[1]), 56.0, places=1)

    def test_clean_bag_cli_defaults_and_flag_compat(self):
        parser = e7_cli.build_parser()

        # 1) 红队 v2.0 默认参数校验（并与 adb_cleaner 常量保持一致）
        args_default = parser.parse_args(["clean-bag"])
        self.assertEqual(args_default.max_score, 24)
        self.assertEqual(args_default.max_score, ac.DEFAULT_CLEAN_MAX_SCORE)
        self.assertEqual(args_default.heroic_spd, 4)
        self.assertEqual(args_default.heroic_spd, ac.DEFAULT_CLEAN_HEROIC_SPD)
        self.assertEqual(args_default.epic_spd, 3)
        self.assertEqual(args_default.epic_spd, ac.DEFAULT_CLEAN_EPIC_SPD)
        self.assertIs(args_default.flat_right, False)
        self.assertIs(args_default.flat_right, ac.DEFAULT_CLEAN_FLAT_RIGHT)
        self.assertIs(args_default.skip_otherworld, True)
        self.assertIs(args_default.skip_otherworld, ac.DEFAULT_CLEAN_SKIP_OTHERWORLD)
        self.assertEqual(args_default.action, "extract")
        self.assertFalse(args_default.dry_run)
        self.assertFalse(args_default.execute)

        # 2) --flat-right 显式开启与 --no-flat-right 兼容开关
        args_flat_on = parser.parse_args(["clean-bag", "--flat-right"])
        self.assertIs(args_flat_on.flat_right, True)

        args_flat_off = parser.parse_args(["clean-bag", "--no-flat-right"])
        self.assertIs(args_flat_off.flat_right, False)

        # 双向覆盖顺序以最后一个标志为准
        self.assertIs(parser.parse_args(["clean-bag", "--flat-right", "--no-flat-right"]).flat_right, False)
        self.assertIs(parser.parse_args(["clean-bag", "--no-flat-right", "--flat-right"]).flat_right, True)

        # 3) 其他参数显式覆盖仍正常工作
        args_custom = parser.parse_args(
            [
                "clean-bag",
                "--max-score",
                "28",
                "--heroic-spd",
                "3",
                "--epic-spd",
                "4",
                "--no-skip-otherworld",
                "--action",
                "sell",
                "--dry-run",
            ]
        )
        self.assertEqual(args_custom.max_score, 28)
        self.assertEqual(args_custom.heroic_spd, 3)
        self.assertEqual(args_custom.epic_spd, 4)
        self.assertIs(args_custom.skip_otherworld, False)
        self.assertEqual(args_custom.action, "sell")
        self.assertTrue(args_custom.dry_run)

    def test_all_cli_subcommands_smoke(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        utf8_env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        # 1) 顶层及全部 6 个子命令 --help 自检
        for argv in (
            ["--help"],
            ["capture", "--help"],
            ["analyze", "--help"],
            ["eval", "--help"],
            ["audit", "--help"],
            ["clean-bag", "--help"],
            ["clean-vault", "--help"],
        ):
            proc = subprocess.run([sys.executable, cli, *argv], capture_output=True, text=True, encoding="utf-8", env=utf8_env)
            self.assertEqual(proc.returncode, 0, f"{argv} failed: {proc.stderr}")
            if argv == ["clean-bag", "--help"]:
                self.assertIn("--flat-right", proc.stdout)
                self.assertIn("--no-flat-right", proc.stdout)

        # 2) eval --single 自检（含新套装 + esh1_ 赠装 + 命抗 rolls）
        proc_single = subprocess.run(
            [
                sys.executable,
                cli,
                "eval",
                "--single",
                "code=esh1_01 lv=56 rank=红 enh=15 set=全力套 gear=武器 main=固定攻:475 subs=攻击%:20,暴击率%:12,暴击伤害%:14,速度:8",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=utf8_env,
        )
        self.assertEqual(proc_single.returncode, 0, proc_single.stderr)
        self.assertIn("Lv78(原Lv56)", proc_single.stdout)
        self.assertIn("全力套武器", proc_single.stdout)

        # 3) eval / audit / analyze 完整导出 JSON 自检（纯临时目录 mock 数据）
        mock_export = {
            "heroes": [{"id": "101", "name": "Sigret"}],
            "items": [
                make_item(level=85, enhance=15, set_name="SpeedSet", gear="Weapon", subs=[("AttackPercent", 30), ("Speed", 15)], equipped_id="101"),
                make_item(level=85, enhance=15, set_name="FervorSet", gear="Ring", main_type="AttackPercent", subs=[("AttackPercent", 20), ("Speed", 10)], storage=True),
                make_item(level=85, enhance=15, set_name="ReversalSet", gear="Armor", main_type="Defense", subs=[("HealthPercent", 40), ("Speed", 8)], storage=True),
                make_item(level=85, enhance=6, set_name="HealthSet", gear="Armor", main_type="Defense", subs=[("HealthPercent", 8, 1), ("DefensePercent", 8, 1), ("EffectivenessPercent", 14, 2), ("EffectResistancePercent", 13, 2)]),
                make_item(level=85, enhance=0, set_name="ImmunitySet", gear="Weapon", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6), ("Speed", 0)]),
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_path = os.path.join(tmpdir, "mock_export.json")
            with open(mock_path, "w", encoding="utf-8") as f:
                json.dump(mock_export, f, ensure_ascii=False)

            for subcmd in ("eval", "audit", "analyze"):
                proc = subprocess.run(
                    [sys.executable, cli, subcmd, "--json", mock_path],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env=utf8_env,
                )
                self.assertEqual(proc.returncode, 0, f"{subcmd} failed: {proc.stderr}")
                if subcmd == "analyze":
                    self.assertIn("装备保管箱", proc.stdout)
                    # GS=40, spd=10 的 FervorSet Ring 必须被重铸推荐过滤掉，仅保留 2 件 (SpeedSet 15速 + ReversalSet GS=56)
                    self.assertIn("共 2 件", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
