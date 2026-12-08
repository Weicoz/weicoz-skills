#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/equip_runner.py 完整离线回归单测。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
import unittest
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import e7_cli
import equip_runner as er


def _make_item(
    item_id: str,
    gear: str,
    set_name: str,
    main_type: str,
    main_val: int,
    subs: list[tuple[str, int]],
    *,
    level: int = 90,
    enhance: int = 15,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "gear": gear,
        "set": set_name,
        "rank": "Epic",
        "level": level,
        "enhance": enhance,
        "main": {"type": main_type, "value": main_val},
        "substats": [{"type": st, "value": sv, "modified": False} for st, sv in subs],
    }


def _make_savior_adin_fixture() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, str]]:
    old_w = _make_item(
        "old-w",
        "Weapon",
        "SpeedSet",
        "Attack",
        500,
        [("Speed", 8), ("AttackPercent", 10), ("CriticalHitChancePercent", 6), ("CriticalHitDamagePercent", 10)],
    )
    new_w = _make_item(
        "new-w",
        "Weapon",
        "SpeedSet",
        "Attack",
        525,
        [("Speed", 4), ("AttackPercent", 18), ("CriticalHitChancePercent", 12), ("CriticalHitDamagePercent", 7)],
    )
    new_h = _make_item(
        "new-h",
        "Helmet",
        "CriticalSet",
        "Health",
        2835,
        [("Speed", 14), ("AttackPercent", 16), ("CriticalHitChancePercent", 10), ("CriticalHitDamagePercent", 15)],
    )
    base_data = {
        "heroes": [
            {
                "id": "h-adin",
                "name": "Savior Adin",
                "stars": 6,
                "equipment": {"Weapon": old_w},
            },
            {
                "id": "h-zio",
                "name": "Zio",
                "stars": 6,
                "equipment": {},
            },
        ],
        "items": [old_w, new_w, new_h],
    }
    plan_data = {
        "hero_waves": {"Savior Adin": 1, "Zio": 2},
        "heroes": [
            {
                "id": "h-adin",
                "name": "Savior Adin",
                "stars": 6,
                "equipment": {"Weapon": new_w, "Helmet": new_h},
            },
            {
                "id": "h-zio",
                "name": "Zio",
                "stars": 6,
                "equipment": {"Weapon": new_w},
            },
        ],
        "items": [old_w, new_w, new_h],
    }
    herodata = {
        "Savior Adin": {"attribute": "light", "role": "assassin", "rarity": 3},
        "Zio": {"attribute": "dark", "role": "mage", "rarity": 5},
    }
    locale_zh = {
        "Savior Adin": "救援者艾庭",
        "Zio": "智武",
    }
    return base_data, plan_data, herodata, locale_zh


class FakeEquipDriver:
    """离线可编程换装驱动桩，精确记录每次点击与 2x 重扫调用。"""

    def __init__(
        self,
        *,
        hero_entries_by_seq: list[list[dict[str, Any]]] | None = None,
        hero_titles: list[str] | None = None,
        gear_cards: list[str] | None = None,
        rescan_texts: list[str] | None = None,
        confirm_texts: list[str] | None = None,
        gold_texts: list[str] | None = None,
    ) -> None:
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.env_verified = False
        self.refresh_count = 0
        self.rescan_calls = 0
        self._hero_entries = list(hero_entries_by_seq or [])
        self._hero_titles = list(hero_titles or [])
        self._gear_cards = list(gear_cards or [])
        self._rescan_texts = list(rescan_texts or [])
        self._confirm_texts = list(confirm_texts or [])
        self._gold_texts = list(gold_texts or [])

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> str:
        self.refresh_count += 1
        return f"fake_frame_{self.refresh_count}.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None:
        self.swipes.append((start_xy, end_xy, label))

    def read_hero_list_entries(self) -> list[dict[str, Any]]:
        if self._hero_entries:
            return self._hero_entries.pop(0)
        return []

    def read_hero_title_text(self) -> str:
        return self._hero_titles.pop(0) if self._hero_titles else ""

    def read_gear_card_text(self) -> str:
        return self._gear_cards.pop(0) if self._gear_cards else ""

    def rescan_substats_2x(self) -> str:
        self.rescan_calls += 1
        return self._rescan_texts.pop(0) if self._rescan_texts else ""

    def read_confirm_button_text(self) -> str:
        return self._confirm_texts.pop(0) if self._confirm_texts else ""

    def read_gold_text(self) -> str:
        return self._gold_texts.pop(0) if self._gold_texts else ""


class TestEquipRunner(unittest.TestCase):
    def test_dry_run_zero_taps_and_cli_smoke(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(
            base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="1"
        )
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["hero_name"], "Savior Adin")
        self.assertEqual(tasks[0]["name_zh"], "救援者艾庭")
        self.assertEqual(tasks[0]["attribute"], "light")
        self.assertEqual(tasks[0]["role"], "assassin")
        self.assertEqual(tasks[0]["grade"], "6")
        self.assertEqual([c["slot"] for c in tasks[0]["changes"]], ["Weapon", "Helmet"])

        driver = FakeEquipDriver()
        sm = er.EquipStateMachine(driver, tasks, dry_run=True)
        res = sm.run()
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["total_taps"], 0)
        self.assertFalse(driver.env_verified)
        self.assertEqual(len(driver.taps), 0)

        # --dry-run 下显式尝试 _safe_tap 也必须触发 DRY_RUN_VIOLATION
        with self.assertRaises(er.EquipSafetyError) as ctx:
            sm._safe_tap((100, 100), "forbidden_dry_run_tap")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")

        # 解析器默认 allow_paid_gold=False + 子进程 CLI 烟测
        ns = e7_cli.build_parser().parse_args(["equip", "--base", "a.json", "--plan", "b.json"])
        self.assertFalse(ns.allow_paid_gold)
        self.assertFalse(ns.execute)

        with tempfile.TemporaryDirectory() as td:
            bp = os.path.join(td, "base.json")
            pp = os.path.join(td, "plan.json")
            hp = os.path.join(td, "herodata.json")
            lp = os.path.join(td, "zh.json")
            for p, obj in ((bp, base_data), (pp, plan_data), (hp, herodata), (lp, locale_zh)):
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable,
                    cli_path,
                    "equip",
                    "--base",
                    bp,
                    "--plan",
                    pp,
                    "--herodata",
                    hp,
                    "--locale-zh",
                    lp,
                    "--waves",
                    "1",
                    "--json-out",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["mode"], "dry_run")
            self.assertEqual(out["total_taps"], 0)
            self.assertEqual(out["total_heroes"], 1)
            self.assertEqual(out["heroes"][0]["name_zh"], "救援者艾庭")

    def test_hero_filter_set_all_reset_and_2x_rescan_end_to_end(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(
            base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="1"
        )
        # Weapon 首扫漏读单位数「速度 4」与「暴击伤害 7%」，触发 (220,295,360,445) 2x 放大重扫补齐
        weapon_card_initial = "速度套装\n攻击力 525\n速度\n攻击力 18%\n暴击率 12%\n暴击伤害"
        weapon_rescan_2x = "4\n18%\n12%\n7%"
        helmet_card_full = "暴击套装\n生命值 2,835\n速度 14\n攻击力 16%\n暴击率 10%\n暴击伤害 15%"

        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "Lv60 救援者艾庭", "xy": (1110, 195)}]],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_card_initial, helmet_card_full],
            rescan_texts=[weapon_rescan_2x],
            confirm_texts=["更换装备"],
            gold_texts=["12,345,678", "12,345,678"],
        )
        with tempfile.TemporaryDirectory() as td:
            ck_path = os.path.join(td, "ckpt.json")
            sm = er.EquipStateMachine(
                driver,
                tasks,
                dry_run=False,
                allow_paid_gold=False,
                checkpoint_path=ck_path,
                tap_wait_s=0.0,
            )
            res = sm.run()
            self.assertEqual(res["status"], "COMPLETED")
            self.assertEqual(res["completed_count"], 1)
            self.assertEqual(driver.rescan_calls, 1)
            self.assertEqual(res["completed"][0]["gold_spent"], 0)
            self.assertEqual(res["completed"][0]["slot_results"][0]["rescans"], 1)

            # 1) 验证英雄页内置筛选精确坐标序列
            tap_xys = [xy for xy, _ in driver.taps]
            tap_labels = [lb for _, lb in driver.taps]
            expected_hero_seq = [
                (1148, 92),  # 筛选抽屉开
                (472, 201),  # 属性 All
                (743, 201),  # 属性 light
                (471, 296),  # 职业 All
                (676, 296),  # 职业 assassin
                (472, 390),  # 级别 All
                (542, 390),  # 级别 6
                (1148, 92),  # 筛选抽屉关
                (1110, 195),  # 列表选中救援者艾庭
                (42, 172),  # 装备页签
                (575, 638),  # 管理装备
            ]
            self.assertEqual(tap_xys[: len(expected_hero_seq)], expected_hero_seq)

            # 2) 验证每个部位切换套装时都强制先点 All (179,166)，再点目标套装，再点安全空白区 (450,100) 关闭
            set_open_indices = [i for i, lb in enumerate(tap_labels) if lb == "filter_set_open"]
            self.assertEqual(len(set_open_indices), 2)
            # Slot 1: SpeedSet (528, 272)
            i0 = set_open_indices[0]
            self.assertEqual(
                tap_xys[i0 : i0 + 4],
                [(795, 166), (179, 166), (528, 272), (450, 100)],
            )
            # Slot 2: CriticalSet (228, 325)
            i1 = set_open_indices[1]
            self.assertEqual(
                tap_xys[i1 : i1 + 4],
                [(795, 166), (179, 166), (228, 325), (450, 100)],
            )

            # 验证每个主/副属性筛选后均固定追加关闭点击 (450,100)
            for close_label in (
                "filter_set_close",
                "filter_main_close",
                "filter_sub1_close",
                "filter_sub2_close",
                "filter_sub3_close",
                "filter_sub4_close",
            ):
                hits = [xy for xy, lb in driver.taps if lb == close_label]
                self.assertEqual(len(hits), 2, msg=f"缺少关闭点击 {close_label}")
                self.assertTrue(all(xy == (450, 100) for xy in hits))

            # 3) 验证排序、更换装备、确认、退出管理装备坐标
            self.assertIn((1160, 104), tap_xys)
            self.assertIn((1017, 392), tap_xys)
            self.assertIn((1136, 670), tap_xys)
            self.assertIn((769, 529), tap_xys)
            self.assertEqual(tap_xys[-1], (28, 35))

            # 4) 验证 checkpoint 已落盘
            ck_saved = er.load_checkpoint(ck_path)
            self.assertIn("h-adin", ck_saved["completed_heroes"])
            self.assertIn("Savior Adin", ck_saved["completed_names"])

    def test_verify_gear_card_rescan_multiset_prevents_double_borrow(self) -> None:
        item = _make_item(
            "dup-sub",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [("Speed", 8), ("AttackPercent", 8), ("HealthPercent", 8), ("DefensePercent", 12)],
        )
        # 首扫只读出 AttackPercent 8% 与 DefensePercent 12%，缺 Speed 8 与 HealthPercent 8%
        card = "速度套装\n攻击力 525\n速度\n攻击力 8%\n生命值\n防御力 12%"
        # 重扫结果仅含一个 8% 和一个 8，合法对应
        ok_v = er.verify_gear_card(card, item, rescan_text="8\n8%\n8%\n12%")
        self.assertTrue(ok_v["matched"])
        # 重扫结果若只有单个 8%（已被首扫 AttackPercent 8% 占用），不得重复借给 HealthPercent 8%
        bad_v = er.verify_gear_card(card, item, rescan_text="8\n8%\n12%")
        self.assertFalse(bad_v["matched"])
        self.assertIn("生命值:8%", bad_v["missing_substats"])

    def test_single_slot_failure_triggers_atomic_reset_rollback(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(
            base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="1"
        )
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        wrong_helmet = "暴击套装\n生命值 2,835\n速度 5\n攻击力 6%\n防御力 8%\n效果命中 7%"
        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "救援者艾庭", "xy": (1110, 195)}]],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_ok, wrong_helmet, wrong_helmet, wrong_helmet],
            rescan_texts=["5\n6%\n8%\n7%"] * 3,
        )
        with tempfile.TemporaryDirectory() as td:
            ck_path = os.path.join(td, "ckpt.json")
            sm = er.EquipStateMachine(
                driver, tasks, dry_run=False, checkpoint_path=ck_path, tap_wait_s=0.0
            )
            res = sm.run()
            self.assertEqual(res["completed_count"], 0)
            self.assertEqual(res["skipped_incomplete_count"], 1)
            self.assertTrue(res["skipped_incomplete"][0]["rolled_back"])
            self.assertEqual(res["skipped_incomplete"][0]["failed_slot"], "Helmet")

            tap_xys = [xy for xy, _ in driver.taps]
            self.assertIn((415, 670), tap_xys)  # 必须点击重置 (415,670)
            self.assertIn((28, 35), tap_xys)  # 必须退出管理装备
            self.assertNotIn((1136, 670), tap_xys)  # 绝不点更换装备
            self.assertNotIn((769, 529), tap_xys)  # 绝不点确认
            ck_saved = er.load_checkpoint(ck_path)
            self.assertEqual(ck_saved["completed_heroes"], [])

    def test_nonzero_gold_confirm_triggers_cancel_and_fail_closed_abort(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh)
        self.assertEqual(len(tasks), 2)
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        helmet_ok = "暴击套装\n生命值 2,835\n速度 14\n攻击力 16%\n暴击率 10%\n暴击伤害 15%"

        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "救援者艾庭", "xy": (1110, 195)}]],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_ok, helmet_ok],
            confirm_texts=["更换装备 50,000"],
            gold_texts=["10,000,000"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, allow_paid_gold=False, tap_wait_s=0.0)
        with self.assertRaises(er.EquipSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAID_GOLD_BLOCKED")
        tap_xys = [xy for xy, _ in driver.taps]
        self.assertIn((1136, 670), tap_xys)  # 点了更换装备唤起确认框
        self.assertIn((532, 528), tap_xys)  # 检测到非零金币立即点取消 (532,528)
        self.assertNotIn((769, 529), tap_xys)  # 严格 0 次确认点击
        # 立即熔断全批次：第 2 名英雄 Zio 从未被搜索
        self.assertFalse(any("dark" in lb for _, lb in driver.taps))

        # 若显式 allow_paid_gold=True，应允许带金币文案通过验证；但出现禁词依然拦截
        self.assertTrue(er.verify_confirm_equip_button("更换装备 50,000", allow_paid_gold=True)["ok"])
        self.assertTrue(er.verify_confirm_equip_button("更换装备 0", allow_paid_gold=False)["ok"])
        self.assertFalse(er.verify_confirm_equip_button("出售 更换装备", allow_paid_gold=True)["ok"])

    def test_post_confirm_gold_drop_triggers_fail_closed_abort(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh)
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        helmet_ok = "暴击套装\n生命值 2,835\n速度 14\n攻击力 16%\n暴击率 10%\n暴击伤害 15%"
        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "救援者艾庭", "xy": (1110, 195)}]],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_ok, helmet_ok],
            confirm_texts=["更换装备"],
            gold_texts=["10,000,000", "9,950,000"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, allow_paid_gold=False, tap_wait_s=0.0)
        with self.assertRaises(er.EquipSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "GOLD_SPENT_DETECTED")
        self.assertFalse(any("dark" in lb for _, lb in driver.taps))

    def test_checkpoint_resume_skips_completed_hero(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh)
        self.assertEqual(len(tasks), 2)
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"

        with tempfile.TemporaryDirectory() as td:
            ck_path = os.path.join(td, "resume_ckpt.json")
            er.save_checkpoint(
                ck_path,
                {
                    "completed_heroes": ["h-adin"],
                    "completed_names": ["Savior Adin"],
                    "skipped_heroes": [],
                    "records": [],
                },
            )
            driver = FakeEquipDriver(
                hero_entries_by_seq=[[{"text": "Lv60 智武", "xy": (1110, 295)}]],
                hero_titles=["智武"],
                gear_cards=[weapon_ok],
                confirm_texts=["更换装备"],
                gold_texts=["8,000,000", "8,000,000"],
            )
            sm = er.EquipStateMachine(
                driver, tasks, dry_run=False, checkpoint_path=ck_path, tap_wait_s=0.0
            )
            res = sm.run()
            self.assertEqual(res["skipped_from_checkpoint"], 1)
            self.assertEqual(res["completed_count"], 1)
            self.assertEqual(res["completed"][0]["hero_name"], "Zio")
            # 确认没有给已完成英雄 Savior Adin 点过光系/刺客筛选
            self.assertFalse(any("hero_attr:light" in lb for _, lb in driver.taps))
            self.assertTrue(any("hero_attr:dark" in lb for _, lb in driver.taps))
            self.assertTrue(any("hero_class:mage" in lb for _, lb in driver.taps))
            ck_after = er.load_checkpoint(ck_path)
            self.assertIn("h-zio", ck_after["completed_heroes"])

    def test_adb_driver_rescan_substats_2x_uses_calibrated_roi_and_2x_padding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            captured_dims: list[tuple[int, int]] = []

            def fake_ocr(_path: str, roi: tuple[int, int, int, int]) -> str:
                captured_dims.append((roi[2] - roi[0], roi[3] - roi[1]))
                return "4\n18%\n12%\n7%"

            drv = er.AdbEquipDriver(serial="fake:1", out_dir=td, ocr_fn=fake_ocr)
            drv._frame_path = os.path.join(td, "dummy.png")
            drv._gray_cache = [[128] * 1280 for _ in range(720)]
            txt = drv.rescan_substats_2x()
            self.assertEqual(txt, "4\n18%\n12%\n7%")
            # ROI (220,295,360,445) -> 140x150 -> 2x + 2*12 pad = 304x324
            self.assertEqual(captured_dims, [(140 * 2 + 24, 150 * 2 + 24)])

    def test_order_substats_for_sub1_picks_min_ahead_and_excludes_storage(self) -> None:
        target = _make_item(
            "tgt",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [
                ("Speed", 12),
                ("AttackPercent", 15),
                ("CriticalHitChancePercent", 11),
                ("CriticalHitDamagePercent", 22),
            ],
        )
        # 同桶非保管箱竞品：2 件 Speed 更高、1 件 AttackPercent 更高、0 件 CriticalHitDamagePercent 更高
        peer1 = _make_item(
            "p1",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [
                ("Speed", 18),
                ("AttackPercent", 20),
                ("CriticalHitChancePercent", 15),
                ("CriticalHitDamagePercent", 14),
            ],
        )
        peer2 = _make_item(
            "p2",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [
                ("Speed", 15),
                ("AttackPercent", 10),
                ("CriticalHitChancePercent", 14),
                ("CriticalHitDamagePercent", 19),
            ],
        )
        # 保管箱装备（storage=True）即使 CD 更高也不得计入同桶
        vault_peer = _make_item(
            "vp",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [
                ("Speed", 20),
                ("AttackPercent", 30),
                ("CriticalHitChancePercent", 20),
                ("CriticalHitDamagePercent", 35),
            ],
        )
        vault_peer["storage"] = True
        # 不同套装（不入同桶）
        other_set = _make_item(
            "os",
            "Weapon",
            "CriticalSet",
            "Attack",
            525,
            [
                ("Speed", 25),
                ("AttackPercent", 35),
                ("CriticalHitChancePercent", 25),
                ("CriticalHitDamagePercent", 40),
            ],
        )

        ordered = er.order_substats_for_sub1(target, [target, peer1, peer2, vault_peer, other_set])
        # CriticalHitDamagePercent 落后数=0 最优，必须排第 1 位（sub1）
        self.assertEqual(ordered[0]["type"], "CriticalHitDamagePercent")

        # 并列落后数=0 时，优先 Speed；若无 Speed 并列则按数值降序
        tie_item = _make_item(
            "tie",
            "Helmet",
            "SpeedSet",
            "Health",
            2835,
            [
                ("AttackPercent", 24),
                ("CriticalHitDamagePercent", 28),
                ("Speed", 15),
                ("CriticalHitChancePercent", 12),
            ],
        )
        tie_ordered = er.order_substats_for_sub1(tie_item, [tie_item])
        self.assertEqual(tie_ordered[0]["type"], "Speed")
        self.assertEqual(
            [s["type"] for s in tie_ordered[1:]],
            ["CriticalHitDamagePercent", "AttackPercent", "CriticalHitChancePercent"],
        )

    def test_every_main_and_sub_filter_closes_popup_at_450_100(self) -> None:
        item = er._normalize_target_item(
            "Necklace",
            _make_item(
                "nk-1",
                "Necklace",
                "SpeedSet",
                "CriticalHitDamagePercent",
                70,
                [
                    ("Speed", 16),
                    ("AttackPercent", 18),
                    ("CriticalHitChancePercent", 12),
                    ("HealthPercent", 8),
                ],
            ),
        )
        driver = FakeEquipDriver()
        sm = er.EquipStateMachine(driver, [], dry_run=False, tap_wait_s=0.0)
        sm._apply_slot_filters(item, set_sort=False)

        labels = [lb for _, lb in driver.taps]
        xys = [xy for xy, _ in driver.taps]
        for key in ("set", "main", "sub1", "sub2", "sub3", "sub4"):
            open_idx = labels.index(f"filter_{key}_open")
            close_idx = labels.index(f"filter_{key}_close")
            self.assertGreater(close_idx, open_idx)
            self.assertEqual(xys[close_idx], (450, 100))
            if key != "set":
                # main / sub1..sub4 为 open -> 选属性 -> close(450,100) 三连击
                self.assertEqual(close_idx - open_idx, 2)

    def test_short_name_hero_unrecognized_row_probe_fallback(self) -> None:
        self.assertEqual(er.HERO_FILTER_COORDS["hero_list_roi"], (970, 120, 1265, 635))
        self.assertEqual(er.HERO_FILTER_COORDS["hero_list_probe_ys"], (263, 325, 387, 447, 507, 567, 145, 204))

        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(
            base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2"
        )
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["name_zh"], "智武")
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"

        # 右侧列表 OCR 漏检 2 字短名「智武」，仅识别出 y=263 与 y=387 两行其他英雄；
        # 回退探针必须跳过 ±22px 内的 263 与 387，首个探针点击 (1100, 325+10)=(1100, 335) 并由标题栏确认「智武」
        driver = FakeEquipDriver(
            hero_entries_by_seq=[
                [
                    {"text": "暗影萝季", "xy": (1100, 273)},
                    {"text": "深渊优芬妮", "xy": (1100, 397)},
                ]
            ],
            hero_titles=["智武"],
            gear_cards=[weapon_ok],
            confirm_texts=["更换装备"],
            gold_texts=["9,000,000", "9,000,000"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, tap_wait_s=0.0)
        res = sm.run()
        self.assertEqual(res["status"], "COMPLETED")
        self.assertEqual(res["completed_count"], 1)
        self.assertTrue(res["completed"][0]["hero_match"]["probe_fallback"])
        self.assertEqual(res["completed"][0]["hero_match"]["probe_y"], 325)

        probe_taps = [(xy, lb) for xy, lb in driver.taps if lb.startswith("hero_list_probe:")]
        self.assertEqual(probe_taps, [((1100, 335), "hero_list_probe:智武:y325")])

    def test_narrow_gear_card_roi_and_3_page_30_cell_pagination(self) -> None:
        self.assertEqual(er.EQUIP_COORDS["gear_card_roi"], (20, 215, 365, 560))
        self.assertEqual(er.MAX_GRID_PAGES, 3)
        self.assertEqual(er.MAX_GRID_CELLS, 30)

        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(
            base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2"
        )
        # 27 张不同不匹配卡 + 第 28 张（第 3 页 page=2）精确命中
        wrong_cards = [
            f"速度套装\n攻击力 525\n速度 {10 + i}\n攻击力 9%\n暴击率 5%\n暴击伤害 6%"
            for i in range(27)
        ]
        target_card = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "智武", "xy": (1100, 155)}]],
            hero_titles=["智武"],
            gear_cards=wrong_cards + [target_card],
            rescan_texts=["9%\n5%\n6%"] * 27,
            confirm_texts=["更换装备"],
            gold_texts=["7,000,000", "7,000,000"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, tap_wait_s=0.0)
        res = sm.run()
        self.assertEqual(res["completed_count"], 1)
        slot_res = res["completed"][0]["slot_results"][0]
        self.assertEqual(slot_res["page"], 2)
        self.assertEqual(slot_res["scanned"], 28)
        self.assertEqual(len(driver.swipes), 2)

        # 全 35 张不匹配时，上限严格封顶 3 页 30 格并触发 Reset (415,670) 回滚
        too_many_wrong = [
            f"速度套装\n攻击力 525\n速度 {20 + i}\n攻击力 9%\n暴击率 5%\n暴击伤害 6%"
            for i in range(35)
        ]
        driver2 = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "智武", "xy": (1100, 155)}]],
            hero_titles=["智武"],
            gear_cards=too_many_wrong,
            rescan_texts=["9%\n5%\n6%"] * 35,
        )
        sm2 = er.EquipStateMachine(driver2, tasks, dry_run=False, tap_wait_s=0.0)
        res2 = sm2.run()
        self.assertEqual(res2["completed_count"], 0)
        self.assertEqual(res2["skipped_incomplete_count"], 1)
        self.assertEqual(res2["skipped_incomplete"][0]["slot_results"][0]["scanned"], 30)
        self.assertIn((415, 670), [xy for xy, _ in driver2.taps])

    def test_code_quality_and_hygiene(self) -> None:
        forbidden_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        for fname in ("equip_runner.py", "e7_cli.py", "test_equip_runner.py"):
            fpath = os.path.join(SCRIPT_DIR, fname)
            with open(fpath, "r", encoding="utf-8") as f:
                src = f.read()
            lines = src.splitlines()
            for idx, line in enumerate(lines, start=1):
                self.assertLessEqual(len(line), 140, msg=f"{fname}:{idx} 超 140 字符")
                if re.match(r"^\s*def\s+\w+\([^)]*\)\s*(?:->[^:]+)?:\s*\S+", line):
                    if not line.rstrip().endswith("..."):
                        self.fail(f"{fname}:{idx} 禁止单行 def: {line}")
            with open(fpath, "rb") as fb:
                for tok in tokenize.tokenize(fb.readline):
                    if tok.type == tokenize.OP and tok.string == ";":
                        self.fail(f"{fname}:{tok.start[0]} 禁止 Python 分号拼行")
            if not fname.startswith("test_"):
                self.assertIsNone(forbidden_path_re.search(src), msg=f"{fname} 含硬编码个人路径")


if __name__ == "__main__":
    unittest.main()
