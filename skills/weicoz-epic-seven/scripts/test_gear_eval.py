#!/usr/bin/env python3
"""
skills/weicoz-epic-seven/scripts/gear_eval.py、adb_cleaner.py、unified_driver.py 与 e7_cli.py 自动化测试套件。
覆盖红队 v2.2（双表变换石、禁洗速度、套装定位保护、净收益门槛、Lv88单固+0拦截、Lv85+15重铸口径统一、K8+15保底、Lv81-84审计、AES两段API+Token透传与ADB安全熔断）全部规则。
所有测试用例均使用虚拟构造装备数据，严禁引用任何个人路径或真实账号数据。
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import adb_cleaner as ac
import e7_cli
import gear_eval as ge
import unified_driver as ud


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
    locked: bool | None = None,
    raw_l: bool | int | None = None,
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
    if locked is not None:
        it["locked"] = locked
    if raw_l is not None:
        it["l"] = raw_l
    return it


class TestLevelAndQualityGates(unittest.TestCase):
    """等级/品质严格拦截 + esh1_* Origin 赠装等级修正 + 品质优先于等级 + <=Lv84 未满级全拦截。"""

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

    def test_lv84_or_lower_gate_covers_0_to_14(self):
        # <=Lv84 +0 无 4 速直接止损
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

        # <=Lv84 +0 鞋子即使 4 速也止损
        it_boots = make_item(
            level=78,
            rank="Epic",
            enhance=0,
            gear="Boots",
            main_type="AttackPercent",
            subs=[("Speed", 4), ("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7)],
        )
        self.assertTrue(ge.evaluate_piece(it_boots)["verdict"].startswith("❌"))

        # 修 4：<=Lv84 半成品 (+9 / +12) 非高跳赌速直接止损
        it_lv80_p12 = make_item(
            level=80,
            rank="Epic",
            enhance=12,
            set_name="HealthSet",
            gear="Weapon",
            subs=[("HealthPercent", 15), ("Speed", 6), ("CriticalHitChancePercent", 13), ("EffectResistancePercent", 13)],
        )
        self.assertTrue(ge.evaluate_piece(it_lv80_p12)["verdict"].startswith("❌"))

        it_lv78_p9 = make_item(
            level=78,
            rank="Epic",
            enhance=9,
            set_name="HitSet",
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            subs=[("AttackPercent", 14), ("EffectResistancePercent", 7), ("Speed", 4), ("EffectivenessPercent", 20)],
        )
        self.assertTrue(ge.evaluate_piece(it_lv78_p9)["verdict"].startswith("❌"))

        # <=Lv84 半成品若已进高跳赌速轨 B（如 Lv80 速度套 +9 达 12 速）允许继续赌速
        it_lv80_high_spd = make_item(
            level=80,
            rank="Epic",
            enhance=9,
            set_name="SpeedSet",
            gear="Weapon",
            subs=[("Speed", 12), ("AttackPercent", 8), ("HealthPercent", 6), ("DefensePercent", 6)],
        )
        self.assertTrue(ge.evaluate_piece(it_lv80_high_spd)["verdict"].startswith("🔥"))

    def test_quality_precedes_level_lv88_heroic(self):
        # Lv88 紫装 +0 0 固值且 3 条同向协同 ES≈26.3 -> 走紫装线(22) 绿灯继续强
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
    """所有鞋子均不进轨道 B。"""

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


class TestSynergyClustersAndSingleFlat(unittest.TestCase):
    """修 3 + 修 4：协同词条簇补全、单固定值 +0 vs +3~+12 解耦、四不像拦截、85 紫装协同拦截。"""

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
        for mtype in ("HealthPercent", "DefensePercent"):
            it = make_item(
                set_name="TorrentSet",
                gear="Ring",
                main_type=mtype,
                subs=[("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7), ("Speed", 3)],
            )
            res = ge.evaluate_piece(it)
            self.assertTrue(res["verdict"].startswith("❌"), res["verdict"])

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

        it_4spd = make_item(
            set_name="TorrentSet",
            gear="Ring",
            main_type="HealthPercent",
            subs=[("Speed", 4), ("AttackPercent", 6), ("CriticalHitChancePercent", 4), ("CriticalHitDamagePercent", 5)],
        )
        self.assertTrue(ge.evaluate_piece(it_4spd)["verdict"].startswith("🔥"))

    def test_rescue_penetration_cd_necklace_plus0(self):
        # 穿透爆伤链 +0（攻%8/血%8/速3/固防32，估ES=31.3）：新簇 1 + 轨道 B 3 速高分观察双重救回
        it = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="PenetrationSet",
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            subs=[("AttackPercent", 8), ("HealthPercent", 8), ("Speed", 3), ("Defense", 32)],
        )
        self.assertTrue(ge.has_three_cohesive_non_flat(it))
        res = ge.evaluate_piece(it)
        self.assertAlmostEqual(res["es"], 31.3, places=1)
        self.assertFalse(res["verdict"].startswith("❌"), res["verdict"])
        self.assertTrue(res["verdict"].startswith("🔥"), res["verdict"])

    def test_rescue_penetration_def_ring_plus9_zero_flat_roll(self):
        # 穿透防%戒 +9（暴10/血18/速4/固攻45 rolls=1）：0 跳固定值 + 过绿线 -> 正常通过
        it = make_item(
            level=85,
            rank="Epic",
            enhance=9,
            set_name="PenetrationSet",
            gear="Ring",
            main_type="DefensePercent",
            subs=[
                ("CriticalHitChancePercent", 10, 2),
                ("HealthPercent", 18, 3),
                ("Speed", 4, 1),
                ("Attack", 45, 1),
            ],
        )
        self.assertTrue(ge.has_three_cohesive_non_flat(it))
        res = ge.evaluate_piece(it)
        self.assertGreaterEqual(res["es"], 60.0)
        self.assertTrue(res["verdict"].startswith("✅"), res["verdict"])

    def test_rescue_speed_eff_atk_hp_boots_plus0(self):
        # 速度套命中攻血速鞋 +0（命%7/攻%7/血%7/固攻46，估ES=29.2）：新簇 3 救回
        it = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="SpeedSet",
            gear="Boots",
            main_type="Speed",
            subs=[("EffectivenessPercent", 7), ("AttackPercent", 7), ("HealthPercent", 7), ("Attack", 46)],
        )
        self.assertTrue(ge.has_three_cohesive_non_flat(it))
        res = ge.evaluate_piece(it)
        self.assertAlmostEqual(res["es"], 29.2, places=1)
        self.assertTrue(res["verdict"].startswith("✅"), res["verdict"])

    def test_no_crit_high_res_bruiser_cluster(self):
        # 无暴高抗攻肉新簇 4：攻%+血%+防%+抗%
        it = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="CounterSet",
            gear="Boots",
            main_type="Speed",
            subs=[("AttackPercent", 7), ("HealthPercent", 7), ("DefensePercent", 7), ("EffectResistancePercent", 6)],
        )
        self.assertTrue(ge.has_plus0_synergy(it))
        self.assertTrue(ge.evaluate_piece(it)["verdict"].startswith("✅"))

    def test_flat_substats_plus0_strict_28_and_wip_roll_rules(self):
        # 双固定值无赌速直接止损
        it_dual = make_item(
            enhance=6,
            subs=[("AttackPercent", 22), ("CriticalHitChancePercent", 10), ("Attack", 44), ("Defense", 30)],
        )
        self.assertTrue(ge.evaluate_piece(it_dual)["verdict"].startswith("❌"))

        # 双固定值 + 4 速允许赌速
        it_dual_spd = make_item(
            enhance=0,
            subs=[("Speed", 4), ("AttackPercent", 6), ("Attack", 33), ("Defense", 24)],
        )
        self.assertTrue(ge.evaluate_piece(it_dual_spd)["verdict"].startswith("🔥"))

        # 单固定值 85 红 +0：即使在稀缺套/速度鞋(绿线25)，估ES=26.5 < 28.0 也必须拦截
        it_single_p0_low = make_item(
            enhance=0,
            set_name="ImmunitySet",
            gear="Boots",
            main_type="Speed",
            subs=[("AttackPercent", 6), ("HealthPercent", 6), ("EffectivenessPercent", 6), ("Attack", 44)],
        )
        res_p0_low = ge.evaluate_piece(it_single_p0_low)
        self.assertLess(res_p0_low["es"], 28.0)
        self.assertTrue(res_p0_low["verdict"].startswith("❌"), res_p0_low["verdict"])

        # 单固定值 85 红 +0：同向协同且估ES>=28.0 -> 放行
        it_single_p0_ok = make_item(
            enhance=0,
            set_name="DestructionSet",
            subs=[("AttackPercent", 8), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 7), ("Attack", 44)],
        )
        res_p0_ok = ge.evaluate_piece(it_single_p0_ok)
        self.assertGreaterEqual(res_p0_ok["es"], 28.0)
        self.assertTrue(res_p0_ok["verdict"].startswith("✅"), res_p0_ok["verdict"])

        # 单固定值 85 红 +0：不同向协同即使 ES>=28.0 -> 止损
        it_single_p0_mixed = make_item(
            enhance=0,
            set_name="HealthSet",
            subs=[("CriticalHitChancePercent", 5), ("EffectivenessPercent", 7), ("EffectResistancePercent", 7), ("Attack", 44)],
        )
        self.assertTrue(ge.evaluate_piece(it_single_p0_mixed)["verdict"].startswith("❌"))

        # 单固定值半成品 +3 0 跳固攻过绿线 -> 绿灯
        it_single_p3_ok = make_item(
            enhance=3,
            set_name="DestructionSet",
            subs=[("AttackPercent", 12, 2), ("CriticalHitChancePercent", 6, 1), ("CriticalHitDamagePercent", 7, 1), ("Attack", 44, 1)],
        )
        self.assertTrue(ge.evaluate_piece(it_single_p3_ok)["verdict"].startswith("✅"))

        # 单固定值半成品 +9 固定值已吸收跳数 (rolls>=2) -> 止损
        it_single_p9_flat_rolled = make_item(
            enhance=9,
            set_name="SpeedSet",
            gear="Ring",
            main_type="AttackPercent",
            subs=[("CriticalHitChancePercent", 10, 2), ("CriticalHitDamagePercent", 14, 2), ("Speed", 4, 1), ("Attack", 80, 2)],
        )
        res_rolled = ge.evaluate_piece(it_single_p9_flat_rolled)
        self.assertTrue(res_rolled["verdict"].startswith("❌"), res_rolled["verdict"])
        self.assertIn("rolls=2", res_rolled["verdict"])

        # 单固定值半成品 +3 仅黄灯无跨界保底 -> 止损
        it_single_yellow = make_item(
            enhance=3,
            set_name="DestructionSet",
            subs=[("AttackPercent", 10, 2), ("CriticalHitChancePercent", 5, 1), ("CriticalHitDamagePercent", 6, 1), ("Attack", 33, 1)],
        )
        res_y = ge.evaluate_piece(it_single_yellow)
        self.assertTrue(35.0 <= res_y["es"] < 38.0, res_y["es"])
        self.assertTrue(res_y["verdict"].startswith("❌"), res_y["verdict"])

    def test_zero_flat_uncohesive_split_intercept(self):
        # 无固定值四不像（暴%+命%+抗%+攻%）在富余/常规套直接止损，在稀缺套降级为稀缺观察
        it_abundant = make_item(
            enhance=0,
            set_name="SpeedSet",
            gear="Boots",
            main_type="Speed",
            subs=[("EffectivenessPercent", 6), ("EffectResistancePercent", 6), ("AttackPercent", 7), ("CriticalHitChancePercent", 5)],
        )
        res_ab = ge.evaluate_piece(it_abundant, set_counts={"SpeedSet": 200})
        self.assertTrue(res_ab["verdict"].startswith("❌"), res_ab["verdict"])
        self.assertIn("四不像", res_ab["verdict"])

        it_scarce = dict(it_abundant, set="TorrentSet")
        res_sc = ge.evaluate_piece(it_scarce, set_counts={"TorrentSet": 15})
        self.assertTrue(res_sc["verdict"].startswith("⚠️"), res_sc["verdict"])
        self.assertIn("稀缺套观察", res_sc["verdict"])

    def test_post_track_b_miss_synergy_checks_epic_and_heroic(self):
        # 1) 红装 +3/+6 赌速失手且无固值四不像（暴%+命%+抗%+攻%，无跨界/K8）-> 普通套必止损，稀缺/未知套观察
        for enh, subs in (
            (3, [("EffectivenessPercent", 8), ("EffectResistancePercent", 8), ("AttackPercent", 14), ("CriticalHitChancePercent", 5)]),
            (6, [("EffectivenessPercent", 8), ("EffectResistancePercent", 8), ("AttackPercent", 14), ("CriticalHitChancePercent", 10)]),
        ):
            it_split = make_item(
                enhance=enh,
                set_name="SpeedSet",
                gear="Boots",
                main_type="Speed",
                subs=subs,
            )
            res_norm = ge.evaluate_piece(it_split, set_counts={"SpeedSet": 200})
            self.assertTrue(res_norm["verdict"].startswith("❌"), res_norm["verdict"])
            self.assertIn("四不像", res_norm["verdict"])

            it_scar = dict(it_split, set="TorrentSet")
            res_scar = ge.evaluate_piece(it_scar, set_counts={"TorrentSet": 15})
            self.assertTrue(res_scar["verdict"].startswith("⚠️"), res_scar["verdict"])
            self.assertIn("稀缺套观察", res_scar["verdict"])

            it_unk = dict(it_split, set="FutureUnknownSet")
            res_unk = ge.evaluate_piece(it_unk, set_counts={"FutureUnknownSet": 1})
            self.assertTrue(res_unk["verdict"].startswith("⚠️"), res_unk["verdict"])
            self.assertIn("未知新套装", res_unk["verdict"])

        # 2) 红装 +3/+6 具备 3 条同向协同（防%+爆伤%+速）+ 1 条未跳抗性 -> p0_syn=True，绝不误杀
        it_coh3_plus1 = make_item(
            enhance=6,
            set_name="PenetrationSet",
            gear="Helmet",
            main_type="Health",
            subs=[
                ("DefensePercent", 15),
                ("CriticalHitDamagePercent", 14),
                ("Speed", 4),
                ("EffectResistancePercent", 6),
            ],
        )
        res_coh = ge.evaluate_piece(it_coh3_plus1, set_counts={"PenetrationSet": 200})
        self.assertTrue(res_coh["verdict"].startswith("✅"), res_coh["verdict"])

        # 3) 紫装 +3/+6 赌速失手（含固值或 3 条未同向协同）-> 普通套止损，稀缺套观察
        it_h_uncoh = make_item(
            rank="Heroic",
            enhance=6,
            set_name="SpeedSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 14), ("CriticalHitChancePercent", 9), ("EffectResistancePercent", 8)],
        )
        res_h_norm = ge.evaluate_piece(it_h_uncoh, set_counts={"SpeedSet": 200})
        self.assertTrue(res_h_norm["verdict"].startswith("❌"), res_h_norm["verdict"])
        self.assertIn("紫装+6", res_h_norm["verdict"])

        it_h_scar = dict(it_h_uncoh, set="TorrentSet")
        res_h_scar = ge.evaluate_piece(it_h_scar, set_counts={"TorrentSet": 15})
        self.assertTrue(res_h_scar["verdict"].startswith("⚠️"), res_h_scar["verdict"])
        self.assertIn("稀缺套观察", res_h_scar["verdict"])

        # 4) 紫装 +9 10 速高基速半成品（词条偏散、未达 12 速轨道 B）-> 保护为 ⚠️黄灯观望，绝不误杀
        it_h_p9_10spd = make_item(
            rank="Heroic",
            enhance=9,
            set_name="SpeedSet",
            gear="Weapon",
            main_type="Attack",
            subs=[("Speed", 10), ("EffectivenessPercent", 8), ("EffectResistancePercent", 8)],
        )
        res_h_p9 = ge.evaluate_piece(it_h_p9_10spd, set_counts={"SpeedSet": 200})
        self.assertTrue(res_h_p9["verdict"].startswith("⚠️"), res_h_p9["verdict"])
        self.assertIn("高基速10速", res_h_p9["verdict"])

    def test_heroic_plus0_non_track_b_synergy_and_no_flat(self):
        # 85 紫装 +0 非赌速：含固定值拦截
        it_flat = make_item(
            rank="Heroic",
            enhance=0,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 8), ("DefensePercent", 8), ("Attack", 44)],
        )
        self.assertTrue(ge.evaluate_piece(it_flat)["verdict"].startswith("❌"))

        # 85 紫装 +0 非赌速：3 条不同向协同拦截（血%+暴%+抗%）
        it_uncohesive = make_item(
            rank="Heroic",
            enhance=0,
            set_name="TorrentSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 7), ("CriticalHitChancePercent", 5), ("EffectResistancePercent", 8)],
        )
        res_unc = ge.evaluate_piece(it_uncohesive)
        self.assertGreaterEqual(res_unc["es"], 22.0)
        self.assertTrue(res_unc["verdict"].startswith("❌"), res_unc["verdict"])

        # 85 紫装 +0 非赌速：0 固值 + 3 条同向协同 + ES>=22 -> 绿灯
        it_good = make_item(
            rank="Heroic",
            enhance=0,
            set_name="PenetrationSet",
            gear="Helmet",
            main_type="Health",
            subs=[("CriticalHitDamagePercent", 7), ("DefensePercent", 7), ("CriticalHitChancePercent", 5)],
        )
        self.assertTrue(ge.evaluate_piece(it_good)["verdict"].startswith("✅"))

    def test_eff_res_no_plus0_veto_and_plus6_fork_stoploss(self):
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

        it_p6_one = make_item(
            enhance=6,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 10, 1), ("DefensePercent", 8, 1), ("EffectivenessPercent", 14, 2), ("EffectResistancePercent", 6, 1)],
        )
        self.assertTrue(ge.evaluate_piece(it_p6_one)["verdict"].startswith("✅"))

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

        it_p6_inferred = make_item(
            enhance=6,
            set_name="HealthSet",
            gear="Armor",
            main_type="Defense",
            subs=[("HealthPercent", 8), ("DefensePercent", 8), ("EffectivenessPercent", 12), ("EffectResistancePercent", 11)],
        )
        self.assertTrue(ge.evaluate_piece(it_p6_inferred)["verdict"].startswith("❌"))


class TestCalibratedESAndTrackBDeInversion(unittest.TestCase):
    """校准 ES + 轨道 B 解倒挂（消除速度套 3 速低分倒挂）+ 稀缺保护。"""

    def test_est_ingame_es_calibrated_by_level_and_enhance(self):
        subs = [("AttackPercent", 10), ("HealthPercent", 10)]
        levels = [70, 78, 85, 88, 90]
        scores_p15 = [ge.est_ingame_es(make_item(level=lv, enhance=15, subs=subs)) for lv in levels]
        self.assertEqual(scores_p15, sorted(scores_p15))
        self.assertEqual(len(set(scores_p15)), len(levels))
        for enh, bonus in [(0, 4.0), (3, 8.0), (6, 12.0), (9, 16.0), (12, 20.0), (15, 25.0)]:
            es = ge.est_ingame_es(make_item(level=85, enhance=enh, subs=subs))
            self.assertAlmostEqual(es, 20.0 + bonus, places=1)

    def test_track_a_plus0_tiered_cuts(self):
        for sname in ("ImmunitySet", "TorrentSet", "PenetrationSet"):
            it_25 = make_item(set_name=sname, subs=[("AttackPercent", 6), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6), ("HealthPercent", 0.2)])
            self.assertAlmostEqual(ge.est_ingame_es(it_25), 25.0, places=1)
            self.assertTrue(ge.evaluate_piece(it_25)["verdict"].startswith("✅"))

        it_syn_255 = make_item(set_name="SpeedSet", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 5.7), ("HealthPercent", 0)])
        self.assertAlmostEqual(ge.est_ingame_es(it_syn_255), 25.5, places=1)
        self.assertTrue(ge.evaluate_piece(it_syn_255)["verdict"].startswith("❌"))

        it_syn_26 = make_item(set_name="SpeedSet", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6.14), ("HealthPercent", 0)])
        self.assertGreaterEqual(ge.est_ingame_es(it_syn_26), 26.0)
        self.assertTrue(ge.evaluate_piece(it_syn_26)["verdict"].startswith("✅"))

    def test_track_b_no_speed_set_3spd_inversion(self):
        # 27.5 ES 速度套 3 速链（低分单固）不再被轨道 B 误留
        spd_low = make_item(
            set_name="SpeedSet",
            rank="Epic",
            enhance=0,
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            subs=[("AttackPercent", 6), ("EffectResistancePercent", 8), ("Speed", 3), ("Health", 195)],
        )
        res_low = ge.evaluate_piece(spd_low)
        self.assertAlmostEqual(res_low["es"], 27.5, places=1)
        self.assertTrue(res_low["verdict"].startswith("❌"), res_low["verdict"])

        # 31.3 ES 穿透套 3 速链（<=1 固值且 ES>=28）正常进赌速观察
        pen_hi = make_item(
            set_name="PenetrationSet",
            rank="Epic",
            enhance=0,
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            subs=[("AttackPercent", 8), ("HealthPercent", 8), ("Speed", 3), ("Defense", 32)],
        )
        res_hi = ge.evaluate_piece(pen_hi)
        self.assertAlmostEqual(res_hi["es"], 31.3, places=1)
        self.assertTrue(res_hi["verdict"].startswith("🔥"), res_hi["verdict"])

        # 武器/头盔含双固定值时 3 速不进轨 B，必须 4 速
        wh_dual_3 = make_item(
            set_name="SpeedSet",
            rank="Epic",
            enhance=0,
            gear="Weapon",
            subs=[("Speed", 3), ("AttackPercent", 8), ("Attack", 40), ("Health", 180)],
        )
        self.assertFalse(ge.evaluate_piece(wh_dual_3)["verdict"].startswith("🔥"))
        wh_dual_4 = make_item(
            set_name="SpeedSet",
            rank="Epic",
            enhance=0,
            gear="Weapon",
            subs=[("Speed", 4), ("AttackPercent", 8), ("Attack", 40), ("Health", 180)],
        )
        self.assertTrue(ge.evaluate_piece(wh_dual_4)["verdict"].startswith("🔥"))

    def test_track_b_mid_stages_speed_and_non_speed(self):
        # 85 速度套红：+3>=6 / +6>=8 / +9>=10 / +12>=12
        for enh, cut in [(3, 6), (6, 8), (9, 10), (12, 12)]:
            ok = make_item(set_name="SpeedSet", rank="Epic", enhance=enh, gear="Armor", subs=[("Speed", cut)])
            bad = make_item(set_name="SpeedSet", rank="Epic", enhance=enh, gear="Armor", subs=[("Speed", cut - 1)])
            self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"+{enh} cut={cut}")
            self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"+{enh} cut={cut-1}")

        # 85 非速度红武/头 +0 3速允许；衣/链/戒低分3速拦截、4速放行；+3/+6/+9/+12 保持 7/10/12/14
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
        for gear in ("Weapon", "Helmet"):
            for enh, cut in [(0, 3), (3, 6), (6, 9), (9, 12)]:
                ok = make_item(set_name="HitSet", rank="Heroic", enhance=enh, gear=gear, subs=[("Speed", cut)])
                bad = make_item(set_name="HitSet", rank="Heroic", enhance=enh, gear=gear, subs=[("Speed", cut - 1)])
                self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"{gear} +{enh}")
                self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"{gear} +{enh} low")

        for enh, cut in [(0, 4), (3, 7), (6, 11), (9, 12), (12, 12)]:
            ok = make_item(set_name="SpeedSet", rank="Heroic", enhance=enh, gear="Armor", subs=[("Speed", cut)])
            bad = make_item(set_name="SpeedSet", rank="Heroic", enhance=enh, gear="Armor", subs=[("Speed", cut - 1)])
            self.assertTrue(ge.evaluate_piece(ok)["verdict"].startswith("🔥"), f"Armor +{enh}")
            self.assertFalse(ge.evaluate_piece(bad)["verdict"].startswith("🔥"), f"Armor +{enh} low")

        # v2.1 实盘边界修复：+9 紫暴击项链 12 速仅差 1 跳即 16-18 速，必须保护不再误杀
        purple_neck_12 = make_item(
            set_name="CriticalSet",
            rank="Heroic",
            enhance=9,
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            subs=[("Speed", 12, 4), ("AttackPercent", 7, 1), ("HealthPercent", 6, 1)],
        )
        res_neck = ge.evaluate_piece(purple_neck_12)
        self.assertTrue(res_neck["verdict"].startswith("🔥"), res_neck["verdict"])
        self.assertIn("12速", res_neck["verdict"])

    def test_track_b_flat_right_rules(self):
        it0_3 = make_item(set_name="SpeedSet", rank="Epic", enhance=0, gear="Ring", main_type="Attack", subs=[("Speed", 3)])
        self.assertTrue(ge.evaluate_piece(it0_3)["verdict"].startswith("❌"))

        it0_4 = make_item(set_name="HitSet", rank="Epic", enhance=0, gear="Ring", main_type="Attack", subs=[("Speed", 4)])
        self.assertTrue(ge.evaluate_piece(it0_4)["verdict"].startswith("🔥"))

        it3_nojump = make_item(set_name="SpeedSet", rank="Epic", enhance=3, gear="Necklace", main_type="Health", subs=[("Speed", 4, 1), ("AttackPercent", 14, 2)])
        self.assertTrue(ge.evaluate_piece(it3_nojump)["verdict"].startswith("❌"))

        it3_jump = make_item(set_name="SpeedSet", rank="Epic", enhance=3, gear="Necklace", main_type="Health", subs=[("Speed", 6, 2), ("AttackPercent", 6, 1)])
        self.assertTrue(ge.evaluate_piece(it3_jump)["verdict"].startswith("🔥"))

        it9_11 = make_item(set_name="HitSet", rank="Epic", enhance=9, gear="Ring", main_type="Defense", subs=[("Speed", 11, 4)])
        res9 = ge.evaluate_piece(it9_11)
        self.assertTrue(res9["verdict"].startswith("🔥"))
        self.assertIn("绝不止损", res9["verdict"])

        it12_13 = make_item(set_name="HitSet", rank="Epic", enhance=12, gear="Necklace", main_type="Attack", subs=[("Speed", 13, 4)])
        res12 = ge.evaluate_piece(it12_13)
        self.assertTrue(res12["verdict"].startswith("🔥"))
        self.assertIn("绝不止损", res12["verdict"])


class TestDynamicScarcityReforgeLockAndProfile(unittest.TestCase):
    """修 1/2/5/6 + AccountProfile 成长自适应 + 未知新套装兜底 + herodata 过期检测。"""

    def test_is_locked_supports_locked_and_raw_l(self):
        self.assertTrue(ge.is_locked({"locked": True}))
        self.assertTrue(ge.is_locked({"l": True}))
        self.assertTrue(ge.is_locked({"l": 1}))
        self.assertTrue(ge.is_locked({"l": "true"}))
        self.assertFalse(ge.is_locked({"l": False}))
        self.assertFalse(ge.is_locked({"l": None}))
        self.assertFalse(ge.is_locked({}))

    def test_estimate_reforged_lv90_pen_boots_and_12spd_weapons(self):
        # 穿透速鞋 Lv85+15（GS=49.6）重铸 Lv90 应达 88.4 ES，受保护不淘汰
        pen_boots = make_item(
            level=85,
            enhance=15,
            set_name="PenetrationSet",
            gear="Boots",
            main_type="Speed",
            subs=[
                ("CriticalHitDamagePercent", 11.0, 2),
                ("EffectResistancePercent", 17.0, 3),
                ("HealthPercent", 13.0, 2),
                ("Health", 394.0, 2),
            ],
        )
        rgs, res, rspd = ge.estimate_reforged_lv90(pen_boots)
        self.assertAlmostEqual(rgs, 60.9, places=1)
        self.assertAlmostEqual(res, 88.4, places=1)
        self.assertEqual(rspd, 0)

        # Lv85+15 12速武器（rolls=3 -> 14速，rolls=4 -> 15速）均受高速保护
        wep_r3 = make_item(
            level=85,
            enhance=15,
            set_name="SpeedSet",
            gear="Weapon",
            subs=[("Speed", 12.0, 3), ("AttackPercent", 10.0, 2), ("Health", 339.0, 2), ("CriticalHitChancePercent", 4.0, 1)],
        )
        wep_r4 = make_item(
            level=85,
            enhance=15,
            set_name="CriticalSet",
            gear="Weapon",
            subs=[("Speed", 12.0, 4), ("AttackPercent", 7.0, 1), ("CriticalHitChancePercent", 3.0, 1), ("CriticalHitDamagePercent", 11.0, 2)],
        )
        _, es3, spd3 = ge.estimate_reforged_lv90(wep_r3)
        _, es4, spd4 = ge.estimate_reforged_lv90(wep_r4)
        self.assertEqual(spd3, 14)
        self.assertEqual(spd4, 15)
        self.assertGreaterEqual(es3, 80.0)
        self.assertGreaterEqual(es4, 80.0)
        self.assertTrue(ge.is_p15_high_speed_protected(wep_r3))
        self.assertTrue(ge.is_p15_high_speed_protected(wep_r4))

        # Lv88+15 不可重铸，返回原值
        lv88_low = make_item(
            level=88,
            enhance=15,
            set_name="AttackSet",
            gear="Ring",
            main_type="AttackPercent",
            subs=[("CriticalHitChancePercent", 8.0, 2), ("CriticalHitDamagePercent", 12.0, 2), ("EffectResistancePercent", 15.0, 3), ("HealthPercent", 8.0, 2)],
        )
        rgs88, res88, rspd88 = ge.estimate_reforged_lv90(lv88_low)
        self.assertEqual(rgs88, ge.calc_gs(lv88_low))
        self.assertEqual(res88, ge.est_ingame_es(lv88_low))
        self.assertLess(res88, 80.0)
        self.assertEqual(rspd88, 0)

    def test_dynamic_scarcity_rescues_rage_weapon_plus9_and_tightens_when_abundant(self):
        # 愤怒套紫武器 +9（估ES=53.7，仅差黄线 54.0 0.3 分）
        rage_wep = make_item(
            level=85,
            rank="Heroic",
            enhance=9,
            set_name="RageSet",
            gear="Weapon",
            subs=[("Speed", 7.0, 2), ("CriticalHitDamagePercent", 11.0, 2), ("CriticalHitChancePercent", 7.0, 2)],
        )
        # 稀缺（全号仅 8 件 < 30）-> 黄线宽容 1.0 ES，降级为稀缺套人工确认
        res_scarce = ge.evaluate_piece(rage_wep, set_counts={"RageSet": 8})
        self.assertAlmostEqual(res_scarce["es"], 53.7, places=1)
        self.assertEqual(res_scarce["scarcity"], "scarce")
        self.assertTrue(res_scarce["verdict"].startswith("⚠️稀缺套人工确认"), res_scarce["verdict"])

        # 未来刷成富余套（>=100 件且部位 > 2）-> 严格执行红灯止损
        res_abundant = ge.evaluate_piece(
            rage_wep,
            set_counts={"RageSet": 120},
            slot_set_counts={("RageSet", "Weapon"): 20},
        )
        self.assertEqual(res_abundant["scarcity"], "abundant")
        self.assertTrue(res_abundant["verdict"].startswith("❌"), res_abundant["verdict"])

        # 套装总数 >= 30 但单部位 <= 2 -> 仍触发稀缺缺位保护
        res_slot_scarce = ge.evaluate_piece(
            rage_wep,
            set_counts={"RageSet": 45},
            slot_set_counts={("RageSet", "Weapon"): 2},
        )
        self.assertEqual(res_slot_scarce["scarcity"], "scarce")
        self.assertTrue(res_slot_scarce["verdict"].startswith("⚠️稀缺套人工确认"), res_slot_scarce["verdict"])

    def test_audit_protects_locked_high_spd_reforged_and_flags_ui_collisions(self):
        # 构造足够装备使账号进入 mid_late（Lv90>=100, 中位GS~62，且覆盖各部位避免 SpeedSet Ring 误判为缺位）
        base_items = [
            make_item(
                level=90,
                enhance=15,
                set_name="SpeedSet",
                gear=ge.ALL_SLOTS[i % len(ge.ALL_SLOTS)],
                subs=[("AttackPercent", 40), ("Speed", 12)],
                equipped_id="h1",
            )
            for i in range(120)
        ]
        # 1) 旧等级 <=80 已锁装 (l=True) -> 严禁入 old_trash，计入 old_locked_skipped
        old_locked = make_item(level=75, enhance=15, set_name="HealthSet", gear="Helmet", main_type="Health", subs=[("AttackPercent", 20)], raw_l=True)
        # 2) 旧等级 <=80 未锁低分装 + 同外观碰撞装 -> 进 old_trash 且触发 UI 碰撞提醒
        old_cull = make_item(level=75, enhance=15, set_name="HealthSet", gear="Helmet", main_type="Health", subs=[("AttackPercent", 18)])
        # 3) Lv85+15 12速武器 -> 高速保护，不入 lv85_low_cull
        wep_12spd = make_item(level=85, enhance=15, set_name="CriticalSet", gear="Weapon", subs=[("Speed", 12, 4), ("AttackPercent", 7, 1), ("CriticalHitDamagePercent", 11, 2), ("CriticalHitChancePercent", 3, 1)])
        # 4) Lv85+15 穿透速鞋 (GS=49.6 -> 重铸 88.4 ES) -> 不入 lv85_low_cull
        pen_boots = make_item(level=85, enhance=15, set_name="PenetrationSet", gear="Boots", main_type="Speed", subs=[("CriticalHitDamagePercent", 11, 2), ("EffectResistancePercent", 17, 3), ("HealthPercent", 13, 2), ("Health", 394, 2)])
        # 5) Lv88+15 不可重铸低分未锁非稀缺装 (ES=76.0 < 80) -> 进入 lv85_low_cull
        lv88_cull = make_item(level=88, enhance=15, set_name="SpeedSet", gear="Ring", main_type="AttackPercent", subs=[("AttackPercent", 20), ("HealthPercent", 15), ("DefensePercent", 14.5)])
        # 6) 未知新套装低分 +15 -> 自动保护，不入 lv85_low_cull
        future_set_item = make_item(level=88, enhance=15, set_name="CelestialFutureSet", gear="Ring", main_type="AttackPercent", subs=[("AttackPercent", 20), ("HealthPercent", 15), ("DefensePercent", 10)])

        report = ge.audit_inventory(
            base_items + [old_locked, old_cull, wep_12spd, pen_boots, lv88_cull, future_set_item],
            heroes=[{"id": "h1", "name": "Sigret"}],
        )
        self.assertEqual(report["profile"].stage, "mid_late")
        self.assertEqual(len(report["old_locked_skipped"]), 1)
        self.assertNotIn(old_locked, report["old_trash"])
        self.assertIn(old_cull, report["old_trash"])
        self.assertNotIn(wep_12spd, report["lv85_low_cull"])
        self.assertNotIn(pen_boots, report["lv85_low_cull"])
        self.assertIn(lv88_cull, report["lv85_low_cull"])
        self.assertNotIn(future_set_item, report["lv85_low_cull"])
        self.assertIn("CelestialFutureSet", report["unknown_sets"])
        self.assertTrue(any(sig[0] == "HealthSet" and sig[1] == "Helmet" for sig, _, _ in report["collisions"]))

    def test_account_profile_tightens_from_early_to_mid_late_to_endgame(self):
        # 1) early: 少 Lv90 (15 件)、低中位 GS (~52)、低部位速度
        early_items = [
            make_item(level=90 if i < 15 else 85, enhance=15, set_name="SpeedSet", gear=ge.NON_BOOTS_SLOTS[i % 5], subs=[("AttackPercent", 32), ("Speed", 10)], equipped_id="h1")
            for i in range(60)
        ]
        # 2) mid_late: 250 件 Lv90、中位 GS ~62、武器/头盔短板 Top-5 第 5 名=15、戒指=18
        mid_items = []
        for i in range(300):
            sl = ge.NON_BOOTS_SLOTS[i % 5]
            spd = 15 if sl in ("Weapon", "Helmet") else 17
            mid_items.append(
                make_item(level=90 if i < 250 else 85, enhance=15, set_name="SpeedSet", gear=sl, subs=[("AttackPercent", 28), ("Speed", spd)], equipped_id="h1")
            )
        # 3) endgame: 600 件 Lv90、中位 GS ~68、各部位 Top-5 均达 20–22 速
        end_items = []
        for i in range(620):
            sl = ge.NON_BOOTS_SLOTS[i % 5]
            spd = 20 if sl in ("Weapon", "Helmet") else 22
            end_items.append(
                make_item(level=90 if i < 600 else 85, enhance=15, set_name="SpeedSet", gear=sl, subs=[("AttackPercent", 24), ("Speed", spd)], equipped_id="h1")
            )

        p_early = ge.AccountProfile.from_items(early_items)
        p_mid = ge.AccountProfile.from_items(mid_items)
        p_end = ge.AccountProfile.from_items(end_items)

        self.assertEqual(p_early.stage, "early")
        self.assertEqual(p_mid.stage, "mid_late")
        self.assertEqual(p_end.stage, "endgame")

        # 重铸淘汰 ES 线单调收紧：74 < 80 < 84
        self.assertEqual(p_early.reforge_cull_es, 74.0)
        self.assertEqual(p_mid.reforge_cull_es, 80.0)
        self.assertEqual(p_end.reforge_cull_es, 84.0)

        # +0 严格度单调收紧：-1.0 < 0.0 < +1.0
        self.assertLess(p_early.plus0_strictness_delta, p_mid.plus0_strictness_delta)
        self.assertLess(p_mid.plus0_strictness_delta, p_end.plus0_strictness_delta)

        # 部位保护速线随高速池成长自动上浮（短板 12 -> 成熟 13 -> 大后期 14/15）
        self.assertEqual(p_early.slot_speed_protect("Weapon"), 12)
        self.assertEqual(p_mid.slot_speed_protect("Weapon"), 12)
        self.assertEqual(p_mid.slot_speed_protect("Ring"), 13)
        self.assertGreaterEqual(p_end.slot_speed_protect("Weapon"), 14)
        self.assertGreaterEqual(p_end.slot_speed_protect("Ring"), 15)

        # 同一件 +0 边缘协同装 (ES=26.0)：early/mid_late 绿灯，endgame 需 27.0 被止损
        borderline_p0 = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="SpeedSet",
            gear="Weapon",
            subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6.14), ("HealthPercent", 0)],
        )
        self.assertTrue(ge.evaluate_piece(borderline_p0, profile=p_early)["verdict"].startswith("✅"))
        self.assertTrue(ge.evaluate_piece(borderline_p0, profile=p_mid)["verdict"].startswith("✅"))
        self.assertTrue(ge.evaluate_piece(borderline_p0, profile=p_end)["verdict"].startswith("❌"))

    def test_unknown_future_set_never_miskilled_and_herodata_freshness(self):
        # 未知新套装 ID 即使分数偏低或双固值也不得自动淘汰
        unknown_it = make_item(
            level=85,
            rank="Epic",
            enhance=0,
            set_name="LunarEclipseNewSet",
            gear="Armor",
            main_type="Defense",
            subs=[("AttackPercent", 5), ("Attack", 35), ("Defense", 25), ("HealthPercent", 5)],
        )
        res = ge.evaluate_piece(unknown_it)
        self.assertEqual(res["scarcity"], "unknown")
        self.assertFalse(res["verdict"].startswith("❌"), res["verdict"])
        self.assertIn("未知新套装", res["verdict"])
        self.assertIn("请核对版本更新", res["verdict"])

        # herodata.json 过期天数提醒测试
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_dir = os.path.join(tmpdir, "data", "cache")
            os.makedirs(cache_dir, exist_ok=True)
            hd_file = os.path.join(cache_dir, "herodata.json")
            with open(hd_file, "w", encoding="utf-8") as f:
                json.dump({}, f)

            now = time.time()
            # 刚更新（2 天前）-> 未过期
            os.utime(hd_file, (now - 2 * 86400, now - 2 * 86400))
            fresh = ge.check_herodata_freshness(tmpdir, stale_days=30, now_ts=now)
            self.assertTrue(fresh["found"])
            self.assertFalse(fresh["is_stale"])

            # 45 天前 -> 过期提醒
            os.utime(hd_file, (now - 45 * 86400, now - 45 * 86400))
            stale = ge.check_herodata_freshness(tmpdir, stale_days=30, now_ts=now)
            self.assertTrue(stale["found"])
            self.assertTrue(stale["is_stale"])
            self.assertIn("已过期", stale["message"])

    def test_audit_k8_p15_protection_and_lv81_84_boundary(self):
        base_items = [
            make_item(
                level=90,
                enhance=15,
                set_name="SpeedSet",
                gear=ge.ALL_SLOTS[i % len(ge.ALL_SLOTS)],
                subs=[("AttackPercent", 40), ("Speed", 12)],
                equipped_id="h1",
            )
            for i in range(120)
        ]
        # K8 +15 保护：Lv90 反击套鞋子 5 跳 29% 爆伤（总 ES < 80）绝不进 lv85_low_cull
        k8_boots = {
            "id": "mock_k8_boots",
            "level": 90,
            "rank": "Epic",
            "enhance": 15,
            "set": "CounterSet",
            "gear": "Boots",
            "main": {"type": "Speed", "value": 45},
            "substats": [
                {"type": "CriticalHitDamagePercent", "value": 29.0, "rolls": 5, "modified": False},
                {"type": "AttackPercent", "value": 7.0, "rolls": 1, "modified": True},
                {"type": "CriticalHitChancePercent", "value": 5.0, "rolls": 1, "modified": False},
                {"type": "Health", "value": 218.0, "rolls": 1, "modified": False},
            ],
            "storage": False,
            "ingameEquippedId": "",
        }
        # Lv81-84 黑洞修复：Lv82+15 低分未锁装必须归入 old_trash
        lv82_old = make_item(
            level=82,
            enhance=15,
            set_name="SpeedSet",
            gear="Helmet",
            main_type="Health",
            subs=[("AttackPercent", 20), ("HealthPercent", 12)],
        )
        # CounterSet 补足至非稀缺，确保只有 K8 在起保护作用
        counter_fill = [
            make_item(level=90, enhance=15, set_name="CounterSet", gear="Boots", main_type="Speed", subs=[("AttackPercent", 40)], equipped_id="h1")
            for _ in range(35)
        ]
        report = ge.audit_inventory(
            base_items + counter_fill + [k8_boots, lv82_old],
            heroes=[{"id": "h1", "name": "Sigret"}],
        )
        self.assertNotIn(k8_boots, report["lv85_low_cull"])
        self.assertIn(k8_boots, report["lv85_k8_protected"])
        self.assertIn(lv82_old, report["old_trash"])

    def test_scarce_tol_applies_to_k1_k7(self):
        # 稀缺套 +9 装备 ES=55.5（距黄线 56.0 差 0.5 <= scarce_tol=1.0），命中 K3 血核双暴 -> K1-K7 同步享稀缺宽容
        it_k3_scarce = make_item(
            level=85,
            rank="Epic",
            enhance=9,
            set_name="InjurySet",
            gear="Armor",
            main_type="Defense",
            subs=[
                ("HealthPercent", 18.0),
                ("CriticalHitChancePercent", 8.0),
                ("CriticalHitDamagePercent", 7.6),
                ("DefensePercent", 0.0),
            ],
        )
        res_scarce = ge.evaluate_piece(it_k3_scarce, set_counts={"InjurySet": 10})
        self.assertAlmostEqual(res_scarce["es"], 55.5, places=1)
        self.assertEqual(res_scarce["scarcity"], "scarce")
        self.assertTrue(any("K3" in a for a in res_scarce["archetypes"]), res_scarce)
        self.assertTrue(res_scarce["verdict"].startswith("💎"), res_scarce["verdict"])

        # 同件装备在富余套 (>=100) 不享宽容，K3 不触发且判红灯止损
        res_abundant = ge.evaluate_piece(
            it_k3_scarce,
            set_counts={"InjurySet": 150},
            slot_set_counts={("InjurySet", "Armor"): 20},
        )
        self.assertEqual(res_abundant["archetypes"], [])
        self.assertTrue(res_abundant["verdict"].startswith("❌"), res_abundant["verdict"])


class TestTightenedCrossArchetypes(unittest.TestCase):
    """收紧 K1–K8 跨界保底双门槛。"""

    def test_k1_k7_require_yellow_es_and_raised_core_thresholds(self):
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
        it_crit_k1 = make_item(
            enhance=12,
            set_name="CriticalSet",
            gear="Weapon",
            subs=[("AttackPercent", 22), ("CriticalHitDamagePercent", 16), ("HealthPercent", 6), ("DefensePercent", 4)],
        )
        self.assertFalse(any("K1" in a for a in ge.detect_cross_archetypes(it_crit_k1)))

        it_res_k5 = make_item(
            enhance=9,
            set_name="ResistSet",
            gear="Weapon",
            subs=[("EffectivenessPercent", 18), ("AttackPercent", 14), ("Speed", 6), ("HealthPercent", 4)],
        )
        self.assertFalse(any("K5" in a for a in ge.detect_cross_archetypes(it_res_k5)))

    def test_only_k8_rescues_below_yellow(self):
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


class TestAdbCleanerSafetyHardening(unittest.TestCase):
    """安全清包加固：heroic_spd=3、Pillow 缺失 fail-closed、1280x720 分辨率核验。"""

    def test_default_clean_constants_v21(self):
        self.assertEqual(ac.DEFAULT_CLEAN_MAX_SCORE, 24)
        self.assertEqual(ac.DEFAULT_CLEAN_HEROIC_SPD, 3)
        self.assertEqual(ac.DEFAULT_CLEAN_EPIC_SPD, 3)
        self.assertIs(ac.DEFAULT_CLEAN_FLAT_RIGHT, False)
        self.assertIs(ac.DEFAULT_CLEAN_SKIP_OTHERWORLD, True)
        self.assertEqual(sorted(ac.COORDS["score_slider"].keys()), [22, 24, 26, 28, 30, 32])

    def test_pillow_missing_fail_closed_in_execute_and_default_mode(self):
        with mock.patch.object(ac, "_import_pil_image", side_effect=ImportError("No module named PIL")):
            # --execute 模式缺失 Pillow 必须 fail-closed 抛异常中止
            args_exec = argparse.Namespace(execute=True, dry_run=False)
            with self.assertRaises(RuntimeError):
                ac._check_pillow(args_exec, "复选框校验")

            # 未显式传 --dry-run 时也必须 fail-closed 报错中止
            args_implicit = argparse.Namespace(execute=False, dry_run=False)
            with self.assertRaises(RuntimeError):
                ac._check_pillow(args_implicit, "蓝光页签熔断")

            # 同时传 --execute 和 --dry-run 时仍按 execute 处理，必须 fail-closed
            args_both = argparse.Namespace(execute=True, dry_run=True)
            with self.assertRaises(RuntimeError):
                ac._check_pillow(args_both, "复选框校验")

            # 仅显式 --dry-run 且未 --execute 允许带警告返回 False
            args_dry = argparse.Namespace(execute=False, dry_run=True)
            self.assertFalse(ac._check_pillow(args_dry, "预演"))

    def test_run_clean_bag_and_vault_abort_on_missing_pillow_or_bad_resolution(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            args_exec = argparse.Namespace(
                adb="adb",
                serial="127.0.0.1:5555",
                out_dir=tmpdir,
                execute=True,
                dry_run=False,
                already_in_arrange=False,
                action="extract",
                confirm_xy="",
                max_score=24,
                heroic_spd=3,
                epic_spd=3,
                flat_right=False,
                skip_otherworld=True,
            )
            with mock.patch.object(ac, "_import_pil_image", side_effect=ImportError("no PIL")):
                self.assertEqual(ac.run_clean_bag(args_exec), 4)
                self.assertEqual(ac.run_clean_vault(args_exec), 4)

            # 分辨率解析与 1280x720 核验
            self.assertEqual(ac._parse_wm_size("Physical size: 1280x720"), (1280, 720))
            self.assertEqual(ac._parse_wm_size("Physical size: 1920x1080\nOverride size: 1280x720"), (1280, 720))
            self.assertEqual(ac._parse_wm_size("Physical size: 1920x1080"), (1920, 1080))

            # 非 1280x720 时 clean-bag / clean-vault 均安全熔断返回 5
            def fake_adb(adb, serial, *cmd_args):
                if "dumpsys" in cmd_args:
                    return "mCurrentFocus=Window{com.stove.epic7.google}"
                if "wm" in cmd_args:
                    return "Physical size: 1920x1080"
                return ""

            with mock.patch.object(ac, "_import_pil_image", return_value=object()), mock.patch.object(
                ac, "_run_adb", side_effect=fake_adb
            ):
                self.assertEqual(ac.run_clean_bag(args_exec), 5)
                self.assertEqual(ac.run_clean_vault(args_exec), 5)

    def test_exact_foreground_focus_matching(self):
        # 后台历史窗口含 com.stove.epic7 但当前焦点是桌面 -> 必须判 False
        bg_only = (
            "Window #4 Window{abc com.stove.epic7.google/kr.supercreative.epic7.AppActivity}\n"
            "  mCurrentFocus=Window{def u0 com.android.launcher3/com.android.launcher3.Launcher}\n"
            "  mFocusedApp=AppWindowToken{ghi token=Token{com.android.launcher3}}\n"
        )
        self.assertFalse(ac._is_game_in_foreground(bg_only))

        # 仅有前台 mCurrentFocus 命中 -> True
        fg_focus = (
            "  mCurrentFocus=Window{abc u0 com.stove.epic7.google/kr.supercreative.epic7.AppActivity}\n"
            "  mFocusedApp=AppWindowToken{ghi token=Token{com.stove.epic7.google}}\n"
        )
        self.assertTrue(ac._is_game_in_foreground(fg_focus))
        self.assertFalse(ac._is_game_in_foreground("com.stove.epic7.google without focus field"))

    def test_ensure_checkbox_post_tap_verification_aborts_on_failure(self):
        # 第一次回读 False，点击后二次回读仍为 False -> 必须抛 RuntimeError 中止
        with mock.patch.object(ac, "_screencap", return_value="tmp.png"), mock.patch.object(
            ac, "_tap"
        ) as mock_tap, mock.patch.object(ac, "_is_checkbox_checked", side_effect=[False, False]):
            with self.assertRaises(RuntimeError) as ctx:
                ac._ensure_checkbox("adb", "127.0.0.1:5555", "tmp.png", "chk_skip_otherworld", True)
            self.assertIn("二次回读校验失败", str(ctx.exception))
            mock_tap.assert_called_once()

        # 第一次回读 False，点击后二次回读变为 True -> 成功通过
        with mock.patch.object(ac, "_screencap", return_value="tmp.png"), mock.patch.object(
            ac, "_tap"
        ) as mock_tap, mock.patch.object(ac, "_is_checkbox_checked", side_effect=[False, True]):
            ac._ensure_checkbox("adb", "127.0.0.1:5555", "tmp.png", "chk_skip_otherworld", True)
            mock_tap.assert_called_once()

    def test_confirm_xy_validation_and_fast_fail(self):
        self.assertIsNone(ac._parse_confirm_xy(""))
        self.assertEqual(ac._parse_confirm_xy("640,480"), (640, 480))
        self.assertEqual(ac._parse_confirm_xy("0,0"), (0, 0))
        self.assertEqual(ac._parse_confirm_xy("1280,720"), (1280, 720))

        for bad in ("abc", "640", "640,480,10", "640,abc", "-1,480", "1281,480", "640,-5", "640,721"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    ac._parse_confirm_xy(bad)

        args_bad = argparse.Namespace(confirm_xy="1500,800", adb="adb", serial="127.0.0.1:5555")
        self.assertEqual(ac.run_clean_bag(args_bad), 2)
        self.assertEqual(ac.run_clean_vault(args_bad), 2)

    def test_clean_vault_visual_check_and_stage_defaults_from_rules(self):
        # --stage endgame 应从 gear_rules.json 读取 max_score=26, heroic_spd=4，且显式 CLI 参数优先覆盖
        parser = e7_cli.build_parser()
        args_end = parser.parse_args(["clean-bag", "--stage", "endgame"])
        self.assertEqual(ac._resolve_clean_params(args_end), (26, 4, 3, False, True))

        args_end_override = parser.parse_args(["clean-bag", "--stage", "endgame", "--max-score", "24", "--flat-right"])
        self.assertEqual(ac._resolve_clean_params(args_end_override), (24, 4, 3, True, True))

        # 保管箱视觉校验：黑屏 / 非 1280x720 / 仍停在普通背包蓝光页签均须拦截，正常保管箱页面通过
        class _FakeImage:
            def __init__(self, size, pixel_fn):
                self.size = size
                self._fn = pixel_fn

            def convert(self, mode):
                return self

            def getpixel(self, xy):
                return self._fn(xy)

        class _FakePIL:
            def __init__(self, img):
                self._img = img

            def open(self, path):
                return self._img

        # 1) 纯黑屏 -> False
        with mock.patch.object(ac, "_import_pil_image", return_value=_FakePIL(_FakeImage((1280, 720), lambda xy: (0, 0, 0)))):
            self.assertFalse(ac._is_vault_screen_open("fake.png"))
        # 2) 错误分辨率 -> False
        with mock.patch.object(ac, "_import_pil_image", return_value=_FakePIL(_FakeImage((1920, 1080), lambda xy: (100, 100, 100)))):
            self.assertFalse(ac._is_vault_screen_open("fake.png"))
        # 3) 仍命中背包普通装备蓝光页签 -> False
        with mock.patch.object(
            ac,
            "_import_pil_image",
            return_value=_FakePIL(_FakeImage((1280, 720), lambda xy: (10, 40, 220) if xy[0] < 100 else (80, 80, 80))),
        ):
            self.assertFalse(ac._is_vault_screen_open("fake.png"))
        # 4) 正常保管箱画面（无左侧装备蓝光，管理/关闭按钮区域有丰富 UI 像素）-> True
        with mock.patch.object(
            ac,
            "_import_pil_image",
            return_value=_FakePIL(
                _FakeImage((1280, 720), lambda xy: (180, 150, 90) if xy[0] > 620 else (45, 45, 55))
            ),
        ):
            self.assertTrue(ac._is_vault_screen_open("fake.png"))


class TestReforgeAndStorageAndCLI(unittest.TestCase):
    """重铸推荐过滤 + storage 布尔判定 + 全部 CLI 子命令自检。"""

    def test_storage_helper_and_reforge_filter(self):
        self.assertTrue(ge.is_in_storage({"storage": True}))
        self.assertFalse(ge.is_in_storage({"storage": False}))
        self.assertFalse(ge.is_in_storage({"storage": "storage"}))
        self.assertFalse(ge.is_in_storage({}))

        # v2.2 统一 recommend_reforge 口径：按 estimate_reforged_lv90 + AccountProfile 判定并排除不可重铸特装
        speed_armor_916 = make_item(
            level=85,
            enhance=15,
            set_name="SpeedSet",
            gear="Armor",
            main_type="Defense",
            subs=[("Speed", 11, 3), ("HealthPercent", 14, 2), ("DefensePercent", 10, 2), ("EffectResistancePercent", 6, 1)],
        )
        high_gs_item = make_item(level=85, enhance=15, subs=[("AttackPercent", 40, 5), ("Speed", 8, 2)])
        high_spd_item = make_item(level=85, enhance=15, subs=[("AttackPercent", 18, 3), ("Speed", 14, 4)])
        low_ref_es_item = make_item(
            level=85,
            enhance=15,
            set_name="SpeedSet",
            gear="Ring",
            main_type="AttackPercent",
            subs=[("AttackPercent", 12, 2), ("HealthPercent", 10, 2), ("DefensePercent", 10, 2), ("EffectResistancePercent", 6, 1)],
        )
        gaveleets_abyss = dict(
            make_item(level=85, enhance=15, set_name="LifestealSet", subs=[("AttackPercent", 40, 5), ("Speed", 10, 3)]),
            name="Gaveleet's Boots",
        )
        explicit_nonref = dict(
            make_item(level=85, enhance=15, subs=[("AttackPercent", 40, 5), ("Speed", 10, 3)]),
            reforgeable=False,
        )
        esh1_lv78 = make_item(code="esh1_w", level=56, enhance=15, main_type="Attack", main_val=475, subs=[("AttackPercent", 45), ("Speed", 15)])
        wip_p12 = make_item(level=85, enhance=12, subs=[("AttackPercent", 45), ("Speed", 15)])

        items = [speed_armor_916, high_gs_item, high_spd_item, low_ref_es_item, gaveleets_abyss, explicit_nonref, esh1_lv78, wip_p12]
        recs = ge.recommend_reforge(items)
        self.assertEqual(len(recs), 3)
        self.assertIn(speed_armor_916, recs)
        self.assertIn(high_gs_item, recs)
        self.assertIn(high_spd_item, recs)
        self.assertNotIn(low_ref_es_item, recs)
        self.assertNotIn(gaveleets_abyss, recs)
        self.assertNotIn(explicit_nonref, recs)
        self.assertNotIn(esh1_lv78, recs)
        self.assertNotIn(wip_p12, recs)

    def test_clean_bag_and_vault_cli_defaults_and_flag_compat(self):
        parser = e7_cli.build_parser()

        for subcmd in ("clean-bag", "clean-vault"):
            args_default = parser.parse_args([subcmd])
            self.assertEqual(args_default.max_score, 24)
            self.assertEqual(args_default.max_score, ac.DEFAULT_CLEAN_MAX_SCORE)
            self.assertEqual(args_default.heroic_spd, 3)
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

        self.assertIs(parser.parse_args(["clean-bag", "--flat-right"]).flat_right, True)
        self.assertIs(parser.parse_args(["clean-bag", "--no-flat-right"]).flat_right, False)
        self.assertIs(parser.parse_args(["clean-bag", "--flat-right", "--no-flat-right"]).flat_right, False)
        self.assertIs(parser.parse_args(["clean-bag", "--no-flat-right", "--flat-right"]).flat_right, True)

        args_custom = parser.parse_args(
            [
                "clean-bag",
                "--max-score",
                "28",
                "--heroic-spd",
                "4",
                "--epic-spd",
                "4",
                "--no-skip-otherworld",
                "--action",
                "sell",
                "--dry-run",
            ]
        )
        self.assertEqual(args_custom.max_score, 28)
        self.assertEqual(args_custom.heroic_spd, 4)
        self.assertEqual(args_custom.epic_spd, 4)
        self.assertIs(args_custom.skip_otherworld, False)
        self.assertEqual(args_custom.action, "sell")
        self.assertTrue(args_custom.dry_run)

    def test_all_cli_subcommands_smoke(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        utf8_env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        for argv in (
            ["--help"],
            ["capture", "--help"],
            ["analyze", "--help"],
            ["eval", "--help"],
            ["audit", "--help"],
            ["mod", "--help"],
            ["clean-bag", "--help"],
            ["clean-vault", "--help"],
            ["sync-aes", "--help"],
            ["driver-status", "--help"],
        ):
            proc = subprocess.run([sys.executable, cli, *argv], capture_output=True, text=True, encoding="utf-8", env=utf8_env)
            self.assertEqual(proc.returncode, 0, f"{argv} failed: {proc.stderr}")
            if argv == ["clean-bag", "--help"]:
                self.assertIn("--flat-right", proc.stdout)
                self.assertIn("--no-flat-right", proc.stdout)
            if argv == ["eval", "--help"]:
                self.assertIn("--stage", proc.stdout)

        # eval --single --stage 自检
        proc_single = subprocess.run(
            [
                sys.executable,
                cli,
                "eval",
                "--single",
                "code=esh1_01 lv=56 rank=红 enh=15 set=全力套 gear=武器 main=固定攻:475 subs=攻击%:20,暴击率%:12,暴击伤害%:14,速度:8",
                "--stage",
                "endgame",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=utf8_env,
        )
        self.assertEqual(proc_single.returncode, 0, proc_single.stderr)
        self.assertIn("Lv78(原Lv56)", proc_single.stdout)
        self.assertIn("全力套武器", proc_single.stdout)
        self.assertIn("大后期", proc_single.stdout)

        # eval / audit / analyze 完整导出 JSON 自检（纯临时目录 mock 数据）
        mock_export = {
            "heroes": [{"id": "101", "name": "Sigret"}],
            "items": [
                make_item(level=85, enhance=15, set_name="SpeedSet", gear="Weapon", subs=[("AttackPercent", 30), ("Speed", 15)], equipped_id="101"),
                make_item(level=85, enhance=15, set_name="FervorSet", gear="Ring", main_type="AttackPercent", subs=[("AttackPercent", 20), ("Speed", 10)], storage=True),
                make_item(level=85, enhance=15, set_name="ReversalSet", gear="Armor", main_type="Defense", subs=[("HealthPercent", 40), ("Speed", 8)], storage=True),
                make_item(level=85, enhance=6, set_name="HealthSet", gear="Armor", main_type="Defense", subs=[("HealthPercent", 8, 1), ("DefensePercent", 8, 1), ("EffectivenessPercent", 14, 2), ("EffectResistancePercent", 13, 2)]),
                make_item(level=85, enhance=0, set_name="ImmunitySet", gear="Weapon", subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6), ("Speed", 0)]),
                make_item(level=75, enhance=15, set_name="HealthSet", gear="Helmet", main_type="Health", subs=[("AttackPercent", 18)], raw_l=True),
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
                    self.assertIn("共 3 件", proc.stdout)
                if subcmd == "audit":
                    self.assertIn(f"v{ge.RULE_VERSION}", proc.stdout)
                    self.assertIn(ge.GAME_BASELINE, proc.stdout)
                    self.assertIn("已锁定跳过件数汇总", proc.stdout)
                    self.assertIn("UI 碰撞风险提醒", proc.stdout)


class TestSingleSourceOfTruthAndGoldenCases(unittest.TestCase):
    """单一规则真源 gear_rules.json、E7_GEAR_RULES_PATH 覆盖与 golden_cases.json 全量 0 漂移回归。"""

    def test_load_gear_rules_default_schema(self):
        rules = ge.load_gear_rules()
        self.assertEqual(rules["rule_version"], "2.2")
        self.assertEqual(rules["game_baseline"], "Origin-2026.12")
        self.assertEqual(rules["last_verified"], "2026-12-08")
        self.assertEqual(len(rules["cohesive_clusters"]), 11)
        self.assertEqual(rules["track_b_speed_rules"]["mid_stages"]["heroic_other"]["9"], 12)
        self.assertEqual(rules["track_b_speed_rules"]["mid_stages"]["heroic_other"]["12"], 12)
        self.assertEqual(rules["mod_gem"]["expected_roll_quality"], 0.50)
        self.assertIn("6", rules["mod_gem"]["reforged_greater_ranges"]["AttackPercent"])
        self.assertIn("6", rules["mod_gem"]["unreforged_greater_ranges"]["AttackPercent"])

        stages = rules["account_stages"]["stages"]
        self.assertEqual(stages["early"]["auto_arrange"]["max_score"], 24)
        self.assertEqual(stages["mid_late"]["auto_arrange"]["max_score"], 24)
        self.assertEqual(stages["endgame"]["auto_arrange"]["max_score"], 26)
        self.assertEqual(stages["early"]["auto_arrange"]["heroic_spd"], 3)
        self.assertEqual(stages["mid_late"]["auto_arrange"]["heroic_spd"], 3)
        self.assertEqual(stages["endgame"]["auto_arrange"]["heroic_spd"], 4)
        for st in ("early", "mid_late", "endgame"):
            aa = stages[st]["auto_arrange"]
            self.assertEqual(aa["action"], "extract")
            self.assertEqual(aa["epic_spd"], 3)
            self.assertIs(aa["flat_right"], False)
            self.assertIs(aa["skip_otherworld"], True)

    def test_env_gear_rules_path_override(self):
        base = ge.load_gear_rules()
        custom = json.loads(json.dumps(base))
        custom["rule_version"] = "2.1-custom-test"
        custom["stage_thresholds"]["epic_85"]["plus0_base"]["synergy"] = 35.0

        with tempfile.TemporaryDirectory() as tmpdir:
            custom_path = os.path.join(tmpdir, "custom_gear_rules.json")
            with open(custom_path, "w", encoding="utf-8") as f:
                json.dump(custom, f, ensure_ascii=False)

            it = make_item(
                level=85,
                rank="Epic",
                enhance=0,
                set_name="SpeedSet",
                gear="Weapon",
                subs=[("AttackPercent", 7), ("CriticalHitChancePercent", 5), ("CriticalHitDamagePercent", 6.5), ("HealthPercent", 0)],
            )
            # 默认规则下 ES≈26.4 >= 26.0 -> 绿灯
            self.assertTrue(ge.evaluate_piece(it)["verdict"].startswith("✅"))

            # 通过环境变量覆盖规则文件 -> 门槛升至 35.0 -> 红灯止损
            with mock.patch.dict(os.environ, {"E7_GEAR_RULES_PATH": custom_path}):
                loaded = ge.load_gear_rules()
                self.assertEqual(loaded["rule_version"], "2.1-custom-test")
                res = ge.evaluate_piece(it)
                self.assertTrue(res["verdict"].startswith("❌"), res["verdict"])

            # 缺失路径时优雅抛 FileNotFoundError
            missing_path = os.path.join(tmpdir, "does_not_exist.json")
            with mock.patch.dict(os.environ, {"E7_GEAR_RULES_PATH": missing_path}):
                with self.assertRaises(FileNotFoundError):
                    ge.load_gear_rules()

    def test_golden_cases_full_regression(self):
        golden_path = os.path.join(SCRIPT_DIR, "golden_cases.json")
        self.assertTrue(os.path.isfile(golden_path))
        with open(golden_path, encoding="utf-8") as f:
            payload = json.load(f)

        cases = payload["cases"]
        self.assertEqual(payload["rule_version"], "2.2")
        self.assertGreaterEqual(len(cases), 42)

        for case in cases:
            cid = case["id"]
            with self.subTest(case=cid):
                prof = ge.AccountProfile.for_stage(case.get("stage", "mid_late"))
                set_counts = case.get("set_counts")
                slot_set_counts = None
                if case.get("slot_set_counts"):
                    slot_set_counts = {tuple(k.split(":")): v for k, v in case["slot_set_counts"].items()}
                res = ge.evaluate_piece(
                    case["item"],
                    set_counts=set_counts,
                    slot_set_counts=slot_set_counts,
                    profile=prof,
                )
                exp = case["expected"]
                if "verdict_prefix" in exp:
                    self.assertTrue(
                        res["verdict"].startswith(exp["verdict_prefix"]),
                        f"{cid}: expected prefix {exp['verdict_prefix']}, got {res['verdict']}",
                    )
                for needle in exp.get("verdict_contains", []):
                    self.assertIn(needle, res["verdict"], f"{cid}: missing {needle} in {res['verdict']}")
                if "effective_level" in exp:
                    self.assertEqual(res["effective_level"], exp["effective_level"])
                if "es" in exp:
                    self.assertAlmostEqual(res["es"], exp["es"], places=1)
                if "gs" in exp:
                    self.assertAlmostEqual(res["gs"], exp["gs"], places=1)
                if "spd" in exp:
                    self.assertEqual(res["spd"], exp["spd"])
                if "scarcity" in exp:
                    self.assertEqual(res["scarcity"], exp["scarcity"])
                if "account_stage" in exp:
                    self.assertEqual(res["account_stage"], exp["account_stage"])
                for tag in exp.get("archetypes_include", []):
                    self.assertTrue(
                        any(tag in a for a in res["archetypes"]),
                        f"{cid}: expected archetype {tag} in {res['archetypes']}",
                    )
                if "reforged_gs" in exp:
                    self.assertAlmostEqual(res["reforged_gs"], exp["reforged_gs"], places=1)
                if "reforged_es" in exp:
                    self.assertAlmostEqual(res["reforged_es"], exp["reforged_es"], places=1)
                if "reforged_spd" in exp:
                    self.assertEqual(res["reforged_spd"], exp["reforged_spd"])
                if "mod_gem" in exp:
                    mp = ge.recommend_mod_gem(case["item"])
                    mexp = exp["mod_gem"]
                    for field_key in (
                        "recommended",
                        "high_mod_potential",
                        "range_tier",
                        "locked_to_modified_slot",
                        "modified_slot_index",
                        "source_index",
                        "source_stat",
                        "source_rolls",
                        "target_stat",
                        "expected_range",
                        "expected_value",
                        "tier",
                    ):
                        if field_key in mexp:
                            self.assertEqual(mp[field_key], mexp[field_key], f"{cid}.mod_gem.{field_key}")
                    if "warning_contains" in mexp:
                        self.assertIn(mexp["warning_contains"], mp["warning"])
                    if "target_stat_not_in" in mexp:
                        self.assertNotIn(mp["target_stat"], mexp["target_stat_not_in"])
                    if "source_stat_not_in" in mexp:
                        self.assertNotIn(mp["source_stat"], mexp["source_stat_not_in"])
                if "eval_mod_potential" in exp:
                    emp = res["mod_potential"]
                    for fk, fv in exp["eval_mod_potential"].items():
                        self.assertEqual(emp[fk], fv, f"{cid}.eval_mod_potential.{fk}")


class TestModGemAnalysis(unittest.TestCase):
    """属性变换石（上级变换石）分析：跳数折损、部位禁区、主副唯一性、已转换槽位锁定与 CLI。"""

    def test_mod_gem_rolls1_recommended_and_high_potential(self):
        it = make_item(
            level=90,
            rank="Epic",
            enhance=15,
            set_name="SpeedSet",
            gear="Helmet",
            main_type="Health",
            subs=[
                ("AttackPercent", 24, 3),
                ("CriticalHitChancePercent", 12, 2),
                ("Speed", 12, 3),
                ("Attack", 45, 1),
            ],
        )
        mp = ge.recommend_mod_gem(it)
        self.assertTrue(mp["recommended"])
        self.assertTrue(mp["high_mod_potential"])
        self.assertEqual(mp["tier"], "optimal")
        self.assertEqual(mp["source_stat"], "Attack")
        self.assertEqual(mp["source_rolls"], 1)
        self.assertEqual(mp["target_stat"], "CriticalHitDamagePercent")
        self.assertGreater(mp["post_mod_effective_gs"], mp["pre_mod_effective_gs"])
        self.assertIn("上级变换石", mp["suggestion"])
        self.assertIn("fribbels_optimize(use_substat_mods=True)", mp["fribbels_hint"])

    def test_mod_gem_rolls3_warns_not_recommended(self):
        it = make_item(
            level=90,
            rank="Epic",
            enhance=15,
            set_name="DestructionSet",
            gear="Helmet",
            main_type="Health",
            subs=[
                ("AttackPercent", 16, 2),
                ("CriticalHitChancePercent", 10, 2),
                ("Speed", 8, 2),
                ("Attack", 120, 3),
            ],
        )
        mp = ge.recommend_mod_gem(it)
        self.assertFalse(mp["recommended"])
        self.assertEqual(mp["tier"], "heavy_loss")
        self.assertEqual(mp["source_rolls"], 3)
        self.assertIn("不建议洗", mp["warning"])

    def test_mod_gem_slot_forbidden_weapon_and_armor(self):
        # 武器禁洗防御/防御%
        weapon = make_item(
            level=90,
            rank="Epic",
            enhance=15,
            set_name="HealthSet",
            gear="Weapon",
            main_type="Attack",
            subs=[
                ("HealthPercent", 24, 3),
                ("Speed", 12, 3),
                ("EffectivenessPercent", 16, 2),
                ("Attack", 45, 1),
            ],
        )
        mp_w = ge.recommend_mod_gem(weapon)
        self.assertNotIn(mp_w["target_stat"], ("Defense", "DefensePercent"))

        # 衣服禁洗攻击/攻击%
        armor = make_item(
            level=90,
            rank="Epic",
            enhance=15,
            set_name="DestructionSet",
            gear="Armor",
            main_type="Defense",
            subs=[
                ("CriticalHitChancePercent", 14, 3),
                ("CriticalHitDamagePercent", 20, 3),
                ("Speed", 10, 2),
                ("Health", 190, 1),
            ],
        )
        mp_a = ge.recommend_mod_gem(armor)
        self.assertTrue(mp_a["recommended"])
        self.assertNotIn(mp_a["target_stat"], ("Attack", "AttackPercent"))

    def test_mod_gem_locked_to_existing_modified_slot(self):
        it = {
            "level": 90,
            "rank": "Epic",
            "enhance": 15,
            "set": "SpeedSet",
            "gear": "Helmet",
            "main": {"type": "Health", "value": 2835},
            "substats": [
                {"type": "AttackPercent", "value": 20, "rolls": 3},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 5, "rolls": 1, "modified": True},
                {"type": "Defense", "value": 35, "rolls": 1},
            ],
        }
        mp = ge.recommend_mod_gem(it)
        self.assertTrue(mp["locked_to_modified_slot"])
        self.assertEqual(mp["modified_slot_index"], 2)
        self.assertEqual(mp["source_index"], 2)
        self.assertEqual(mp["source_stat"], "CriticalHitDamagePercent")

    def test_mod_cli_single_and_batch_smoke(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        utf8_env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        proc_s = subprocess.run(
            [
                sys.executable,
                cli,
                "mod",
                "--single",
                "lv=90 rank=红 enh=15 set=速度套 gear=头盔 main=固定血 subs=攻击%:24:3,暴击率%:12:2,速度:12:3,固定攻:45:1",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=utf8_env,
        )
        self.assertEqual(proc_s.returncode, 0, proc_s.stderr)
        self.assertIn("上级变换石", proc_s.stdout)
        self.assertIn("暴击伤害%", proc_s.stdout)
        self.assertIn("fribbels_optimize(use_substat_mods=True)", proc_s.stdout)

        mock_export = {
            "heroes": [{"id": "h1", "name": "Sigret"}],
            "items": [
                make_item(
                    level=90,
                    enhance=15,
                    set_name="SpeedSet",
                    gear="Helmet",
                    main_type="Health",
                    subs=[("AttackPercent", 24, 3), ("CriticalHitChancePercent", 12, 2), ("Speed", 12, 3), ("Attack", 45, 1)],
                    equipped_id="h1",
                ),
            ],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            p = os.path.join(tmpdir, "mod_export.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(mock_export, f, ensure_ascii=False)
            proc_b = subprocess.run(
                [sys.executable, cli, "mod", "--json", p],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=utf8_env,
            )
            self.assertEqual(proc_b.returncode, 0, proc_b.stderr)
            self.assertIn("Top 待转换装备清单", proc_b.stdout)
            self.assertIn("fribbels_optimize(use_substat_mods=True)", proc_b.stdout)

    def test_mod_gem_v22_unreforged_rolls6_speed_set_net_delta_and_stoploss_gates(self):
        # 1) Lv88 使用 unreforged_greater_ranges 且均值 0.50
        lv88_item = make_item(
            level=88,
            enhance=15,
            set_name="SpeedSet",
            gear="Helmet",
            main_type="Health",
            subs=[("AttackPercent", 24, 3), ("CriticalHitChancePercent", 12, 2), ("Speed", 12, 3), ("Attack", 45, 1)],
        )
        mp88 = ge.recommend_mod_gem(lv88_item)
        self.assertEqual(mp88["range_tier"], "unreforged")
        self.assertEqual(mp88["expected_range"], [4, 7])
        self.assertAlmostEqual(mp88["expected_value"], 5.5, places=1)
        self.assertTrue(mp88["recommended"])

        # 2) 默认禁止将 Speed 作为 target_stat，显式 allow_speed_target=True 才允许
        dps_no_spd = make_item(
            level=90,
            enhance=15,
            set_name="DestructionSet",
            gear="Helmet",
            main_type="Health",
            subs=[
                ("AttackPercent", 24, 3),
                ("CriticalHitChancePercent", 12, 2),
                ("CriticalHitDamagePercent", 20, 3),
                ("Health", 200, 1),
            ],
        )
        mp_default = ge.recommend_mod_gem(dps_no_spd)
        self.assertNotEqual(mp_default["target_stat"], "Speed")
        mp_allow = ge.recommend_mod_gem(dps_no_spd, allow_speed_target=True)
        self.assertEqual(mp_allow["target_stat"], "Speed")
        self.assertTrue(mp_allow["recommended"])

        # 3) 套装核心定位：ResistSet 不洗抗性、CriticalSet 不洗双暴
        resist_item = make_item(
            level=90,
            enhance=15,
            set_name="ResistSet",
            gear="Helmet",
            main_type="Health",
            subs=[
                ("AttackPercent", 22, 3),
                ("CriticalHitChancePercent", 12, 2),
                ("CriticalHitDamagePercent", 20, 3),
                ("EffectResistancePercent", 8, 1),
            ],
        )
        mp_res = ge.recommend_mod_gem(resist_item)
        self.assertFalse(mp_res["recommended"])
        self.assertNotEqual(mp_res["source_stat"], "EffectResistancePercent")

        # 4) 已改装槽位重洗净增 < 3.0 拦截，>= 3.0 放行
        remod_tiny = {
            "level": 90,
            "rank": "Epic",
            "enhance": 15,
            "set": "SpeedSet",
            "gear": "Helmet",
            "main": {"type": "Health", "value": 2835},
            "substats": [
                {"type": "AttackPercent", "value": 24, "rolls": 3},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2},
                {"type": "Speed", "value": 12, "rolls": 3},
                {"type": "CriticalHitDamagePercent", "value": 5.5, "rolls": 1, "modified": True},
            ],
        }
        mp_tiny = ge.recommend_mod_gem(remod_tiny)
        self.assertFalse(mp_tiny["recommended"])

        # 5) Lv<=84 旧装、Heroic +0、+9 rolls=2 一律不推荐
        lv78_it = make_item(
            level=78,
            enhance=15,
            set_name="SpeedSet",
            gear="Helmet",
            subs=[("AttackPercent", 24, 3), ("CriticalHitChancePercent", 12, 2), ("Speed", 12, 3), ("Attack", 45, 1)],
        )
        self.assertFalse(ge.recommend_mod_gem(lv78_it)["recommended"])

        heroic_p0 = make_item(
            level=85,
            rank="Heroic",
            enhance=0,
            set_name="SpeedSet",
            gear="Weapon",
            subs=[("AttackPercent", 7, 1), ("CriticalHitChancePercent", 5, 1), ("Attack", 40, 1)],
        )
        self.assertFalse(ge.recommend_mod_gem(heroic_p0)["recommended"])
        self.assertFalse(ge.recommend_mod_gem(heroic_p0)["high_mod_potential"])

        wip_p9_r2 = make_item(
            level=85,
            rank="Epic",
            enhance=9,
            set_name="SpeedSet",
            gear="Helmet",
            subs=[("AttackPercent", 16, 2), ("CriticalHitChancePercent", 12, 2), ("Speed", 10, 2), ("Attack", 90, 2)],
        )
        self.assertFalse(ge.recommend_mod_gem(wip_p9_r2)["recommended"])


class TestUnifiedDriverSyncAesAndStatus(unittest.TestCase):
    """统一驱动层：sync-aes (--dry-run / --apply) 与 driver-status 脱敏体检测试。"""

    def test_build_aes_config_per_stage(self):
        c_early = ud.build_aes_repeat_combat_config("early")
        c_mid = ud.build_aes_repeat_combat_config("mid_late")
        c_end = ud.build_aes_repeat_combat_config("endgame")

        self.assertEqual(c_early["Combat.Combat.RepeatCombatEquipmentScore"], 24)
        self.assertEqual(c_mid["Combat.Combat.RepeatCombatEquipmentScore"], 24)
        self.assertEqual(c_end["Combat.Combat.RepeatCombatEquipmentScore"], 26)
        self.assertEqual(c_early["Combat.Combat.RepeatCombatHeroSpeed"], 3)
        self.assertEqual(c_mid["Combat.Combat.RepeatCombatHeroSpeed"], 3)
        self.assertEqual(c_end["Combat.Combat.RepeatCombatHeroSpeed"], 4)
        for cfg in (c_early, c_mid, c_end):
            self.assertEqual(cfg["Combat.Combat.RepeatCombatGearMode"], "Extract")
            self.assertEqual(cfg["Combat.Combat.RepeatCombatLegendarySpeed"], 3)
            self.assertIs(cfg["Combat.Combat.RepeatCombatHeroSpeedFilter"], True)
            self.assertIs(cfg["Combat.Combat.RepeatCombatLegendarySpeedFilter"], True)
            self.assertIs(cfg["Combat.Combat.RepeatCombatFlatMainStatExceptSpeed"], False)
            self.assertIs(cfg["Combat.Combat.RepeatCombatExcludeOtherworldLegendary"], True)

    def test_sync_aes_dry_run_and_missing_env_apply_guard(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("E7_AES_CTL", "E7_AES_API_URL", "AES_LOCAL_API_URL", "E7_AES_API_TOKEN", "AES_LOCAL_API_TOKEN", "E7_EXPORT_JSON")
        }
        clean_env["PYTHONUTF8"] = "1"
        clean_env["PYTHONIOENCODING"] = "utf-8"

        # --dry-run 按显式 --stage endgame 输出目标 JSON
        proc_dry = subprocess.run(
            [sys.executable, cli, "sync-aes", "--stage", "endgame", "--dry-run", "--json-out"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=clean_env,
        )
        self.assertEqual(proc_dry.returncode, 0, proc_dry.stderr)
        data = json.loads(proc_dry.stdout)
        self.assertEqual(data["mode"], "dry-run")
        self.assertEqual(data["stage"], "endgame")
        self.assertEqual(data["target_config"]["Combat.Combat.RepeatCombatEquipmentScore"], 26)
        self.assertEqual(data["target_config"]["Combat.Combat.RepeatCombatHeroSpeed"], 4)
        self.assertFalse(data["applied"])

        # 未配置 E7_AES_CTL/E7_AES_API_URL 时 --apply 返回友好环境变量指引且退出码 2
        proc_fail = subprocess.run(
            [sys.executable, cli, "sync-aes", "--stage", "mid_late", "--apply"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=clean_env,
        )
        self.assertEqual(proc_fail.returncode, 2)
        self.assertIn("E7_AES_CTL", proc_fail.stdout)
        self.assertIn("E7_AES_API_URL", proc_fail.stdout)

    def test_sync_aes_apply_via_mock_ctl_and_diff(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            recorded_path = os.path.join(tmpdir, "applied_pairs.json")
            mock_ctl = os.path.join(tmpdir, "mock_aesctl.py")
            with open(mock_ctl, "w", encoding="utf-8") as f:
                f.write(
                    "import json, sys\n"
                    f"OUT = {recorded_path!r}\n"
                    "args = sys.argv[1:]\n"
                    "if 'get' in args:\n"
                    "    print(json.dumps({'Combat': {'Combat': {'RepeatCombatEquipmentScore': 28, 'RepeatCombatHeroSpeed': 4, 'RepeatCombatFlatMainStatExceptSpeed': True}}}))\n"
                    "elif 'set' in args:\n"
                    "    idx = args.index('set')\n"
                    "    pairs = args[idx+1:]\n"
                    "    with open(OUT, 'w', encoding='utf-8') as fp:\n"
                    "        json.dump(pairs, fp, ensure_ascii=False)\n"
                    "    print(json.dumps({'updated': len(pairs)}))\n"
                )

            env = {
                **os.environ,
                "E7_AES_CTL": mock_ctl,
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            }
            proc = subprocess.run(
                [sys.executable, cli, "sync-aes", "--stage", "mid_late", "--apply", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["applied"])
            self.assertEqual(data["current_source"], "aes_ctl")
            score_row = next(r for r in data["diff"] if r["key"] == "Combat.Combat.RepeatCombatEquipmentScore")
            self.assertEqual(score_row["current"], 28)
            self.assertEqual(score_row["target"], 24)
            self.assertTrue(score_row["changed"])

            with open(recorded_path, encoding="utf-8") as f:
                sent_pairs = json.load(f)
            self.assertIn("Combat.Combat.RepeatCombatEquipmentScore=24", sent_pairs)
            self.assertIn("Combat.Combat.RepeatCombatFlatMainStatExceptSpeed=false", sent_pairs)
            self.assertIn("Combat.Combat.RepeatCombatExcludeOtherworldLegendary=true", sent_pairs)

    def test_sync_aes_real_two_level_api_response_and_token_passthrough(self):
        # 1) 验证真实 AES 两段响应 {"config": ..., "task": "Combat", "data": {"Combat": {...}}} 全部 8 键无 <unknown>
        real_payload = {
            "config": "e7_global",
            "task": "Combat",
            "data": {
                "Combat": {
                    "RepeatCombatGearMode": "Sell",
                    "RepeatCombatEquipmentScore": 28,
                    "RepeatCombatHeroSpeedFilter": True,
                    "RepeatCombatHeroSpeed": 4,
                    "RepeatCombatLegendarySpeedFilter": True,
                    "RepeatCombatLegendarySpeed": 3,
                    "RepeatCombatFlatMainStatExceptSpeed": True,
                    "RepeatCombatExcludeOtherworldLegendary": False,
                }
            },
        }
        target_cfg = ud.build_aes_repeat_combat_config("mid_late")
        extracted = ud._extract_current_combat_values(real_payload, list(target_cfg.keys()))
        self.assertEqual(len(extracted), len(target_cfg))
        self.assertEqual(extracted["Combat.Combat.RepeatCombatGearMode"], "Sell")
        self.assertEqual(extracted["Combat.Combat.RepeatCombatEquipmentScore"], 28)
        self.assertIs(extracted["Combat.Combat.RepeatCombatFlatMainStatExceptSpeed"], True)
        self.assertIs(extracted["Combat.Combat.RepeatCombatExcludeOtherworldLegendary"], False)
        diff = ud.compute_aes_diff(target_cfg, extracted)
        self.assertFalse(any(row["current"] == "<unknown>" for row in diff))

        # 2) 验证走 E7_AES_CTL 调用子进程时，E7_AES_API_TOKEN 自动透传为 AES_LOCAL_API_TOKEN
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        fake_tok = "tok_passthrough_test_only_12345"
        with tempfile.TemporaryDirectory() as tmpdir:
            tok_record = os.path.join(tmpdir, "seen_token.txt")
            mock_ctl = os.path.join(tmpdir, "mock_aesctl_tok.py")
            with open(mock_ctl, "w", encoding="utf-8") as f:
                f.write(
                    "import json, os, sys\n"
                    f"TOK_FILE = {tok_record!r}\n"
                    "with open(TOK_FILE, 'w', encoding='utf-8') as fp:\n"
                    "    fp.write(os.environ.get('AES_LOCAL_API_TOKEN', ''))\n"
                    "print(json.dumps({'config': 'e7_global', 'task': 'Combat', 'data': {'Combat': {"
                    "'RepeatCombatGearMode': 'Sell', 'RepeatCombatEquipmentScore': 28, "
                    "'RepeatCombatHeroSpeedFilter': True, 'RepeatCombatHeroSpeed': 4, "
                    "'RepeatCombatLegendarySpeedFilter': True, 'RepeatCombatLegendarySpeed': 3, "
                    "'RepeatCombatFlatMainStatExceptSpeed': True, 'RepeatCombatExcludeOtherworldLegendary': True"
                    "}}}))\n"
                )
            env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("AES_LOCAL_API_TOKEN", "E7_AES_API_URL", "AES_LOCAL_API_URL", "E7_EXPORT_JSON")
            }
            env.update(
                {
                    "E7_AES_CTL": mock_ctl,
                    "E7_AES_API_TOKEN": fake_tok,
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                }
            )
            proc = subprocess.run(
                [sys.executable, cli, "sync-aes", "--stage", "mid_late", "--dry-run", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["current_source"], "aes_ctl")
            self.assertFalse(any(r["current"] == "<unknown>" for r in out["diff"]))
            with open(tok_record, encoding="utf-8") as fp:
                self.assertEqual(fp.read(), fake_tok)

    def test_driver_status_desensitized_report(self):
        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        fake_secret = "tok_secret_should_never_echo_998877"
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_ctl = os.path.join(tmpdir, "fake_ctl.py")
            with open(fake_ctl, "w", encoding="utf-8") as f:
                f.write("# stub\n")
            env = {
                **os.environ,
                "E7_AES_CTL": fake_ctl,
                "E7_AES_API_URL": "http://127.0.0.1:22670",
                "E7_AES_API_TOKEN": fake_secret,
                "E7_FRIBBELS_CTL": fake_ctl,
                "E7_ADB_SERIAL": "127.0.0.1:16384",
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
            }
            proc = subprocess.run(
                [sys.executable, cli, "driver-status", "--json-out"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(fake_secret, proc.stdout)
            data = json.loads(proc.stdout)
            self.assertTrue(data["overall_ready"])
            self.assertTrue(data["components"]["gear_rules"]["ready"])
            self.assertEqual(data["components"]["gear_rules"]["rule_version"], "2.2")
            self.assertTrue(data["components"]["autoepicseven"]["ready"])
            self.assertTrue(data["components"]["autoepicseven"]["api_token_configured"])
            self.assertTrue(data["components"]["fribbels"]["ready"])
            self.assertEqual(data["components"]["adb"]["serial"], "127.0.0.1:16384")

            # 纯文本模式同样不回显令牌
            proc_txt = subprocess.run(
                [sys.executable, cli, "driver-status"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(proc_txt.returncode, 0, proc_txt.stderr)
            self.assertNotIn(fake_secret, proc_txt.stdout)
            self.assertIn("脱敏", proc_txt.stdout)


class TestP15HangerCascadingAndOcrTransition(unittest.TestCase):
    """v1.2.1：旧 +15 梯次下放与零占格衣架文案、audit 输出区分与强化 OCR 词条守恒校验。"""

    def test_p15_verdict_distinguishes_equipped_hanger_vs_bag_cascade(self):
        base_subs = [("AttackPercent", 20), ("HealthPercent", 15), ("DefensePercent", 14.5)]
        bag_low = make_item(level=88, enhance=15, set_name="SpeedSet", gear="Ring", main_type="AttackPercent", subs=base_subs)
        eq_low = make_item(level=88, enhance=15, set_name="SpeedSet", gear="Ring", main_type="AttackPercent", subs=base_subs, equipped_id="h_old")

        res_bag = ge.evaluate_piece(bag_low)
        res_eq = ge.evaluate_piece(eq_low)
        self.assertTrue(res_bag["verdict"].startswith("❌"), res_bag["verdict"])
        self.assertIn("优先梯次下放", res_bag["verdict"])
        self.assertIn("溢出才可选出售", res_bag["verdict"])

        self.assertTrue(res_eq["verdict"].startswith("❌"), res_eq["verdict"])
        self.assertIn("已穿戴旧+15零占格", res_eq["verdict"])
        self.assertIn("默认原样保留在角色身上不拆卖", res_eq["verdict"])

    def test_audit_and_run_audit_separate_equipped_p15_hanger(self):
        base_items = [
            make_item(
                level=90,
                enhance=15,
                set_name="SpeedSet",
                gear=ge.ALL_SLOTS[i % len(ge.ALL_SLOTS)],
                subs=[("AttackPercent", 40), ("Speed", 12)],
                equipped_id="h1",
            )
            for i in range(120)
        ]
        bag_low = make_item(level=88, enhance=15, set_name="SpeedSet", gear="Ring", main_type="AttackPercent", subs=[("AttackPercent", 20), ("HealthPercent", 15), ("DefensePercent", 14.5)])
        heroes = [{"id": "h1", "name": "Sigret"}]
        rep = ge.audit_inventory(base_items + [bag_low], heroes=heroes)
        self.assertEqual(len(rep["equipped_p15"]), 120)
        self.assertIn(bag_low, rep["lv85_low_cull"])

        cli = os.path.join(SCRIPT_DIR, "e7_cli.py")
        with tempfile.TemporaryDirectory() as tmpdir:
            export_p = os.path.join(tmpdir, "export.json")
            with open(export_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": heroes, "items": base_items + [bag_low]}, f)
            proc = subprocess.run(
                [sys.executable, cli, "audit", "--json", export_p],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("已穿戴 +15 成品: 120 件（零占格衣架，默认原样保留在角色身上不拆卖", proc.stdout)
            self.assertIn("优先下放零占格衣架，实在溢出才可选出售", proc.stdout)

    def test_validate_enhance_ocr_transition_guardrails(self):
        before = [
            {"type": "Speed", "value": 4},
            {"type": "AttackPercent", "value": 8},
            {"type": "CriticalHitChancePercent", "value": 5},
            {"type": "CriticalHitDamagePercent", "value": 7},
        ]
        ok_after = [
            {"type": "Speed", "value": 8},
            {"type": "AttackPercent", "value": 8},
            {"type": "CriticalHitChancePercent", "value": 5},
            {"type": "CriticalHitDamagePercent", "value": 7},
        ]
        ok, errs = ge.validate_enhance_ocr_transition(before, ok_after, rank="Epic", before_enhance=0, after_enhance=3)
        self.assertTrue(ok, errs)
        self.assertEqual(errs, [])

        # 漏读 1 条（如单位数速度 5 漏读导致红装仅剩 3 条）
        missing_after = ok_after[1:]
        ok_m, errs_m = ge.validate_enhance_ocr_transition(before, missing_after, rank="Epic", before_enhance=0, after_enhance=3)
        self.assertFalse(ok_m)
        self.assertTrue(any("违背守恒" in e for e in errs_m), errs_m)

        # 数值倒退
        drop_after = [{"type": "Speed", "value": 3}, *ok_after[1:]]
        ok_d, errs_d = ge.validate_enhance_ocr_transition(before, drop_after, rank="Epic", before_enhance=0, after_enhance=3)
        self.assertFalse(ok_d)
        self.assertTrue(any("数值倒退" in e for e in errs_d), errs_d)


if __name__ == "__main__":
    unittest.main(verbosity=2)
