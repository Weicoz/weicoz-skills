#!/usr/bin/env python3
"""skills/weicoz-epic-seven/scripts/equip_runner.py v1.6.0 完整离线回归单测。"""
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
        "ingameId": item_id,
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
            {"id": "h-adin", "name": "Savior Adin", "stars": 6, "equipment": {"Weapon": old_w}},
            {"id": "h-zio", "name": "Zio", "stars": 6, "equipment": {}},
        ],
        "items": [old_w, new_w, new_h],
    }
    plan_data = {
        "hero_waves": {"Savior Adin": 1, "Zio": 2},
        "heroes": [
            {"id": "h-adin", "name": "Savior Adin", "stars": 6, "equipment": {"Weapon": new_w, "Helmet": new_h}},
            {"id": "h-zio", "name": "Zio", "stars": 6, "equipment": {"Weapon": new_w}},
        ],
        "items": [old_w, new_w, new_h],
    }
    herodata = {
        "Savior Adin": {"attribute": "light", "role": "assassin", "rarity": 3},
        "Zio": {"attribute": "dark", "role": "mage", "rarity": 5},
    }
    locale_zh = {"Savior Adin": "救援者艾庭", "Zio": "智武"}
    return base_data, plan_data, herodata, locale_zh


class FakeEquipDriver:
    """离线可编程换装驱动桩，精确记录每次点击、滑动、金币像素告警与 2x 重扫调用。"""

    def __init__(
        self,
        *,
        hero_entries_by_seq: list[list[dict[str, Any]]] | None = None,
        hero_titles: list[str] | None = None,
        gear_cards: list[str] | None = None,
        rescan_texts: list[str] | None = None,
        confirm_texts: list[str] | None = None,
        gold_texts: list[str] | None = None,
        coin_alerts: list[bool] | None = None,
        popup_check_texts: list[str] | None = None,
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
        self._coin_alerts = list(coin_alerts or [])
        self._popup_checks = list(popup_check_texts or [])

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> str:
        self.refresh_count += 1
        return f"fake_frame_{self.refresh_count}.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self.taps.append((xy, label))

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 300,
        wait_s: float = 0.25,
        label: str = "",
    ) -> None:
        self.swipes.append((start_xy, end_xy, label))

    def read_hero_list_entries(self) -> list[dict[str, Any]]:
        return self._hero_entries.pop(0) if self._hero_entries else []

    def read_hero_title_text(self) -> str:
        return self._hero_titles.pop(0) if self._hero_titles else ""

    def read_gear_card_text(self) -> str:
        return self._gear_cards.pop(0) if self._gear_cards else ""

    def rescan_substats_2x(self) -> str:
        self.rescan_calls += 1
        return self._rescan_texts.pop(0) if self._rescan_texts else ""

    def read_confirm_button_text(self) -> str:
        return self._confirm_texts.pop(0) if self._confirm_texts else ""

    def has_confirm_gold_coin(self) -> bool:
        return self._coin_alerts.pop(0) if self._coin_alerts else False

    def read_gold_text(self) -> str:
        return self._gold_texts.pop(0) if self._gold_texts else ""

    def read_stat_popup_check_text(self) -> str:
        return self._popup_checks.pop(0) if self._popup_checks else "15 15 15"


class TestEquipRunner(unittest.TestCase):
    def test_dry_run_zero_taps_and_cli_smoke_with_summary_and_only(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        summary_data = {
            "optimized_heroes": [
                {"hero": "Zio", "wave": "Wave2-T1"},
                {"hero": "Savior Adin", "wave": "Wave1-T0"},
            ],
            "blessing_filled_mules": [],
        }
        tasks = er.build_equip_plan(
            base_data,
            plan_data,
            summary_data=summary_data,
            herodata=herodata,
            locale_zh=locale_zh,
            waves="Wave1-T0,Wave2-T1",
            only="Savior Adin",
        )
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["hero_name"], "Savior Adin")
        self.assertEqual(tasks[0]["name_zh"], "救援者艾庭")
        self.assertEqual(tasks[0]["wave"], "Wave1-T0")
        self.assertTrue(tasks[0]["changes"][0]["minimal_subs"])

        driver = FakeEquipDriver()
        sm = er.EquipStateMachine(driver, tasks, dry_run=True)
        res = sm.run()
        self.assertEqual(res["mode"], "dry_run")
        self.assertEqual(res["total_taps"], 0)
        self.assertFalse(driver.env_verified)
        self.assertEqual(len(driver.taps), 0)

        with self.assertRaises(er.EquipSafetyError) as ctx:
            sm._safe_tap((100, 100), "forbidden_dry_run_tap")
        self.assertEqual(ctx.exception.code, "DRY_RUN_VIOLATION")

        ns = e7_cli.build_parser().parse_args(
            ["equip", "--base", "a.json", "--plan", "b.json", "--raw-export", "r.json", "--only", "Zio"]
        )
        self.assertFalse(ns.allow_paid_gold)
        self.assertFalse(ns.execute)
        self.assertEqual(ns.raw_export, "r.json")
        self.assertEqual(ns.only, "Zio")

        with tempfile.TemporaryDirectory() as td:
            bp = os.path.join(td, "base.json")
            pp = os.path.join(td, "plan.json")
            sp = os.path.join(td, "summary.json")
            hp = os.path.join(td, "herodata.json")
            lp = os.path.join(td, "zh.json")
            for p, obj in (
                (bp, base_data),
                (pp, plan_data),
                (sp, summary_data),
                (hp, herodata),
                (lp, locale_zh),
            ):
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
                    "--summary",
                    sp,
                    "--herodata",
                    hp,
                    "--locale-zh",
                    lp,
                    "--waves",
                    "Wave1-T0",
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

    def test_best_minimal_subs_chooses_single_or_multi_and_excludes_storage(self) -> None:
        target = _make_item(
            "tgt-kw",
            "Weapon",
            "SpeedSet",
            "Attack",
            515,
            [
                ("HealthPercent", 30),
                ("AttackPercent", 14),
                ("Speed", 9),
                ("CriticalHitChancePercent", 6),
            ],
        )
        # 仅 2 件非保管箱 Speed 武器 HP%>=30，而其余 3 个词条各有 5+ 件更高 -> 仅需 1 项 HealthPercent 即落第 1 行
        p1 = _make_item(
            "p1",
            "Weapon",
            "SpeedSet",
            "Attack",
            515,
            [("HealthPercent", 33), ("AttackPercent", 22), ("Speed", 15), ("CriticalHitChancePercent", 14)],
        )
        p2 = _make_item(
            "p2",
            "Weapon",
            "SpeedSet",
            "Attack",
            475,
            [("HealthPercent", 32), ("AttackPercent", 21), ("Speed", 14), ("CriticalHitChancePercent", 13)],
        )
        other_high = [
            _make_item(
                f"oh-{i}",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("AttackPercent", 25), ("Speed", 16), ("CriticalHitChancePercent", 15), ("DefensePercent", 10)],
            )
            for i in range(6)
        ]
        # 保管箱里堆 10 件 HP%=40 武器，不得影响非保管箱统计
        vault_peers = []
        for idx in range(10):
            vp = _make_item(f"vp-{idx}", "Weapon", "SpeedSet", "Attack", 525, [("HealthPercent", 40), ("Speed", 20)])
            vp["storage"] = True
            vault_peers.append(vp)

        subs_1 = er.best_minimal_subs(target, [target, p1, p2] + other_high + vault_peers)
        self.assertEqual(subs_1, ["HealthPercent"])

        # 若每个单属性各自有 6+ 件竞品更高，而 (HealthPercent, AttackPercent) 组合仅 0 件竞品 -> 自动扩至 2 项
        crowded_hp = [
            _make_item(f"ch-{i}", "Weapon", "SpeedSet", "Attack", 515, [("HealthPercent", 31 + i), ("Speed", 15)])
            for i in range(6)
        ]
        crowded_atk = [
            _make_item(f"ca-{i}", "Weapon", "SpeedSet", "Attack", 515, [("AttackPercent", 20 + i), ("CriticalHitChancePercent", 15)])
            for i in range(6)
        ]
        subs_2 = er.best_minimal_subs(target, [target] + crowded_hp + crowded_atk)
        self.assertEqual(len(subs_2), 2)
        self.assertEqual(set(subs_2), {"HealthPercent", "AttackPercent"})

    def test_stateful_filter_skips_same_set_and_reverse_clears_without_left_shift(self) -> None:
        # 槽 1：SpeedSet 武器，需要 sub1=Speed, sub2=AttackPercent, sub3=CriticalHitChancePercent
        w_it = er._normalize_target_item(
            "Weapon",
            _make_item(
                "w1",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 16), ("AttackPercent", 18), ("CriticalHitChancePercent", 12), ("HealthPercent", 8)],
            ),
        )
        w_it["minimal_subs"] = ["Speed", "AttackPercent", "CriticalHitChancePercent"]

        # 槽 2：同为 SpeedSet 的头盔，需要 sub1=Speed, sub2=HealthPercent
        # 期望：完全跳过 Set 弹窗；保留公共前缀 k=1 (Speed)；严格按 sub3 -> sub2 逆序清 All；再设 sub2=HealthPercent
        h_it = er._normalize_target_item(
            "Helmet",
            _make_item(
                "h1",
                "Helmet",
                "SpeedSet",
                "Health",
                2835,
                [("Speed", 16), ("HealthPercent", 22), ("DefensePercent", 10), ("EffectivenessPercent", 8)],
            ),
        )
        h_it["minimal_subs"] = ["Speed", "HealthPercent"]

        driver = FakeEquipDriver()
        sm = er.EquipStateMachine(driver, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        state: dict[str, Any] = {"set": None, "main": None, "subs": [None, None, None, None]}

        sm._apply_slot_filters(w_it, state, force_tab_reset=True)
        taps_after_slot1 = len(driver.taps)
        labels_s1 = [lb for _, lb in driver.taps]
        self.assertIn("filter_set_open", labels_s1)
        self.assertIn("filter_set_close", labels_s1)
        # 单选主/副属性弹窗自动关闭，正常情况不发多余 (450, 100) 关闭点击
        self.assertFalse(any(lb.endswith("_fallback_close") for lb in labels_s1))

        sm._apply_slot_filters(h_it, state, force_tab_reset=False)
        labels_s2 = [lb for _, lb in driver.taps[taps_after_slot1:]]
        # 连续槽位套装不变，必须完全跳过套装弹窗
        self.assertNotIn("filter_set_open", labels_s2)
        # 公共前缀 sub1=Speed 不得被清或重设
        self.assertNotIn("filter_sub1_clear_open", labels_s2)
        self.assertNotIn("filter_sub1_open", labels_s2)
        # 严格 3->k 逆序清空：sub3 必须在 sub2 之前清空，再正序设置 sub2=HealthPercent
        i_c3 = labels_s2.index("filter_sub3_clear_all")
        i_c2 = labels_s2.index("filter_sub2_clear_all")
        i_s2 = labels_s2.index("filter_sub2:HealthPercent")
        self.assertLess(i_c3, i_c2)
        self.assertLess(i_c2, i_s2)
        self.assertEqual(state["subs"], ["Speed", "HealthPercent", None, None])

    def test_bright_band_splitter_and_fast_card_verifier_with_2x_and_no_item_card(self) -> None:
        # 构造 1280x720 纯 Python RGB 假图（在 y=242..545 放置 7 条亮文字带）
        img = [[(10, 10, 10) for _ in range(400)] for _ in range(600)]
        band_ys = (275, 325, 355, 385, 415, 445, 485)
        for by in band_ys:
            for dy in range(12):
                for x in range(55, 160):
                    img[by + dy][x] = (230, 230, 230)
        bands = er.find_card_rows(img)
        self.assertEqual(len(bands), 7)

        item = _make_item(
            "kw-w",
            "Weapon",
            "SpeedSet",
            "Attack",
            515,
            [("HealthPercent", 30), ("AttackPercent", 14), ("Speed", 9), ("CriticalHitChancePercent", 6)],
        )

        # 1) 英雄面板关键字（战斗力/夹攻率）立判 no_item_card
        ok_h, miss_h, _ = er.verify_left_card_fast(
            img,
            item,
            ocr_lines_fn=lambda crops: [
                "战斗力", "79141", "攻击力", "1598", "防御力", "967",
                "生命值", "17977", "速度", "140", "夹攻率", "3.0%", "没有套装效果",
            ],
        )
        self.assertFalse(ok_h)
        self.assertEqual(miss_h, ["no_item_card"])

        # 2) 首扫漏读 1 个单位数（暴击率 6% 漏读），触发 2x 放大批量重扫恢复命中
        calls = {"n": 0}

        def ocr_lines_with_retry(crops: list[Any]) -> list[str]:
            calls["n"] += 1
            if calls["n"] == 1:
                return [
                    "攻击力", "515", "生命值", "30%", "攻击力", "14%",
                    "速度", "9", "暴击率", "", "装备分数", "97", "速度套装(1/4)",
                ]
            return ["515", "30%", "14%", "9", "6%", "97"]

        ok_f, miss_f, rescans = er.verify_left_card_fast(img, item, ocr_lines_fn=ocr_lines_with_retry)
        self.assertTrue(ok_f)
        self.assertEqual(miss_f, [])
        self.assertEqual(rescans, 1)
        self.assertEqual(calls["n"], 2)

    def test_gold_coin_pixel_guard_and_dual_zero_gold_lock(self) -> None:
        # 50 像素黄橙色金币图标（BGR: B=30, G=180, R=240）必须触发告警
        coin_crop = [[(30, 180, 240) for _ in range(10)] for _ in range(6)]
        self.assertTrue(er.has_gold_coin_pixels(coin_crop))
        clean_crop = [[(90, 160, 80) for _ in range(10)] for _ in range(6)]
        self.assertFalse(er.has_gold_coin_pixels(clean_crop))

        # 即使 OCR 读出干净「更换装备」，只要金币像素告警为 True 也必须拦截
        chk = er.verify_confirm_equip_button("更换装备", allow_paid_gold=False, coin_alert=True)
        self.assertFalse(chk["ok"])
        self.assertEqual(chk["code"], "PAID_GOLD_BLOCKED")

        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="1")
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        helmet_ok = "暴击套装\n生命值 2,835\n速度 14\n攻击力 16%\n暴击率 10%\n暴击伤害 15%"
        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "救援者艾庭", "y": 145, "xy": (1100, 155)}]],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_ok, helmet_ok],
            confirm_texts=["更换装备"],
            coin_alerts=[True],
            gold_texts=["619,695,945"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, allow_paid_gold=False, tap_wait_s=0.0, poll_interval_s=0.0)
        with self.assertRaises(er.EquipSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAID_GOLD_BLOCKED")
        tap_xys = [xy for xy, _ in driver.taps]
        self.assertIn((532, 528), tap_xys)  # Cancel
        self.assertIn((415, 670), tap_xys)  # Reset
        self.assertIn((28, 35), tap_xys)  # Exit
        self.assertNotIn((769, 529), tap_xys)  # 0 Confirm taps

    def test_tap_to_advance_hero_wheel_zero_swipe_and_short_name_probe(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        # 1) 测试 Tap-to-Advance 翻页（不滑动！点击最底部已填充卡 (1100, 567) 翻至第 2 页命中）
        tasks_adin = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="1")
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        helmet_ok = "暴击套装\n生命值 2,835\n速度 14\n攻击力 16%\n暴击率 10%\n暴击伤害 15%"
        page0_rows = [
            {"text": "其他角色A", "y": 263, "xy": (1100, 273), "mean": 80.0},
            {"text": "其他角色B", "y": 567, "xy": (1100, 577), "mean": 82.0},
        ]
        page1_rows = [
            {"text": "救援者艾庭", "y": 325, "xy": (1100, 335), "mean": 85.0},
        ]
        driver = FakeEquipDriver(
            hero_entries_by_seq=[page0_rows, page1_rows],
            hero_titles=["救援者艾庭"],
            gear_cards=[weapon_ok, helmet_ok],
            confirm_texts=["更换装备"],
            gold_texts=["619,695,945", "619,695,945"],
        )
        sm = er.EquipStateMachine(driver, tasks_adin, dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        res = sm.run()
        self.assertEqual(res["completed_count"], 1)
        self.assertEqual(len(driver.swipes), 0)  # 英雄轮盘严禁滑动
        adv_taps = [(xy, lb) for xy, lb in driver.taps if lb.startswith("hero_wheel_advance:")]
        self.assertEqual(adv_taps, [((1100, 567), "hero_wheel_advance:p0:y567")])

        # 2) <=3 字短名未识别槽位探针回退（跳过 ±22px 已识别行 263/387，命中 325 -> (1100, 335)）
        tasks_zio = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2")
        driver_zio = FakeEquipDriver(
            hero_entries_by_seq=[
                [
                    {"text": "暗影萝季", "y": 263, "xy": (1100, 273), "mean": 80.0},
                    {"text": "", "y": 325, "xy": (1100, 335), "mean": 75.0},
                    {"text": "深渊优芬妮", "y": 387, "xy": (1100, 397), "mean": 80.0},
                ]
            ],
            hero_titles=["智武"],
            gear_cards=[weapon_ok],
            confirm_texts=["更换装备"],
            gold_texts=["619,695,945", "619,695,945"],
        )
        sm_zio = er.EquipStateMachine(driver_zio, tasks_zio, dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        res_zio = sm_zio.run()
        self.assertEqual(res_zio["completed_count"], 1)
        self.assertTrue(res_zio["completed"][0]["hero_match"]["probe_fallback"])
        self.assertEqual(res_zio["completed"][0]["hero_match"]["probe_y"], 325)

    def test_g0_transient_no_item_card_retries_and_finds_g2_target(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2")
        # g0 首击遇到弹窗刚关闭瞬态返回英雄面板（no_item_card），重击 g0 后显示 g0 竞品，g2 命中目标
        hero_panel = "战斗力 79141\n夹攻率 3.0%"
        g0_other = "速度套装\n攻击力 515\n生命值 33%\n效果抗性 16%\n速度 5\n效果命中 16%"
        g1_other = "速度套装\n攻击力 475\n生命值 32%\n速度 4\n效果抗性 14%\n效果命中 7%"
        g2_target = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        driver = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "智武", "y": 145, "xy": (1100, 155)}]],
            hero_titles=["智武"],
            gear_cards=[hero_panel, g0_other, g1_other, g2_target],
            confirm_texts=["更换装备"],
            gold_texts=["619,695,945", "619,695,945"],
        )
        sm = er.EquipStateMachine(driver, tasks, dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        res = sm.run()
        self.assertEqual(res["completed_count"], 1)
        self.assertEqual(res["completed"][0]["matched"]["Weapon"], "p0#2")
        self.assertTrue(any(lb.startswith("grid_cell_retry:") for _, lb in driver.taps))

    def test_v31_checkpoint_compatibility_timing_and_atomic_rollback(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh)
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"

        with tempfile.TemporaryDirectory() as td:
            ck_path = os.path.join(td, "v31_ckpt.json")
            # 写入已有 v31 格式 checkpoint（仅含 completed dict）
            with open(ck_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "plan": "plan.json",
                        "completed": {"Savior Adin": {"hero": "Savior Adin", "status": "applied"}},
                        "failed": {"Zio": {"hero": "Zio", "status": "slot_not_found"}},
                    },
                    f,
                    ensure_ascii=False,
                )
            driver = FakeEquipDriver(
                hero_entries_by_seq=[[{"text": "智武", "y": 145, "xy": (1100, 155)}]],
                hero_titles=["智武"],
                gear_cards=[weapon_ok],
                confirm_texts=["更换装备"],
                gold_texts=["619,695,945", "619,695,945"],
            )
            sm = er.EquipStateMachine(
                driver, tasks, dry_run=False, checkpoint_path=ck_path, tap_wait_s=0.0, poll_interval_s=0.0
            )
            res = sm.run()
            self.assertEqual(res["skipped_from_checkpoint"], 1)
            self.assertEqual(res["completed_count"], 1)
            rec = res["completed"][0]
            self.assertEqual(rec["hero"], "Zio")
            for k in ("select_s", "enter_s", "filter_s", "scan_s", "apply_s", "tiles_checked"):
                self.assertIn(k, rec["timing"])
            self.assertIn("elapsed_s", rec)

            saved = er.load_checkpoint(ck_path)
            self.assertIn("Savior Adin", saved["completed"])
            self.assertIn("Zio", saved["completed"])
            self.assertNotIn("Zio", saved["failed"])

        # 验证单槽失败整人重置回滚
        wrong_cards = [
            f"速度套装\n攻击力 525\n速度 {10 + i}\n攻击力 9%\n暴击率 5%\n暴击伤害 6%"
            for i in range(35)
        ]
        driver_fail = FakeEquipDriver(
            hero_entries_by_seq=[[{"text": "智武", "y": 145, "xy": (1100, 155)}]],
            hero_titles=["智武"],
            gear_cards=wrong_cards,
            rescan_texts=["9%\n5%\n6%"] * 35,
        )
        sm_fail = er.EquipStateMachine(
            driver_fail, tasks[1:], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0
        )
        res_fail = sm_fail.run()
        self.assertEqual(res_fail["completed_count"], 0)
        self.assertEqual(res_fail["skipped_incomplete_count"], 1)
        self.assertEqual(res_fail["skipped_incomplete"][0]["slot_results"][0]["scanned"], 30)
        self.assertIn((415, 670), [xy for xy, _ in driver_fail.taps])
        self.assertNotIn((769, 529), [xy for xy, _ in driver_fail.taps])

    def test_small_bucket_title_walk_recalls_garbled_list_ocr_and_aliases(self) -> None:
        # 1) 验证标题校验别名与同音/单字误读容错
        self.assertTrue(er.verify_hero_title("伯里安‧②", "伯里安")[0])
        self.assertTrue(er.verify_hero_title("贝莉安", "伯里安")[0])
        self.assertTrue(er.verify_hero_title("末日梦菲②", "末日萝菲")[0])
        self.assertTrue(er.verify_hero_title("伯里女", "伯里安")[0])
        self.assertFalse(er.verify_hero_title("赛娜②", "律荷")[0])

        # 2) 右侧列表 OCR 全被暗色立绘干扰成 len>=2 乱码，触发小桶逐行单步点击 (1100,335) 读标题栏 100% 召回
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        item_w = _make_item(
            "aravi-w",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [("Speed", 4), ("AttackPercent", 18), ("CriticalHitChancePercent", 12), ("CriticalHitDamagePercent", 7)],
        )
        task = {
            "hero_id": "h-aravi",
            "hero_name": "Apocalypse Ravi",
            "name_zh": "末日萝菲",
            "wave": "Wave2-T1",
            "attribute": "dark",
            "role": "warrior",
            "grade": "6",
            "changes": [er._normalize_target_item("Weapon", item_w)],
        }
        garbled_page = [
            {"text": "暗影立绘乱码", "y": 263, "xy": (1100, 273), "mean": 75.0},
            {"text": "暗影背景杂字", "y": 325, "xy": (1100, 335), "mean": 75.0},
        ]
        driver = FakeEquipDriver(
            hero_entries_by_seq=[garbled_page, garbled_page],
            hero_titles=["史瑞杰思?", "协调者卡威利（", "末日萝菲②"],
            gear_cards=[weapon_ok],
            confirm_texts=["更换装备"],
            gold_texts=["619,695,945", "619,695,945"],
        )
        sm = er.EquipStateMachine(driver, [task], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        res = sm.run()
        self.assertEqual(res["completed_count"], 1)
        hm = res["completed"][0]["hero_match"]
        self.assertTrue(hm.get("bucket_walk"))
        self.assertEqual(hm.get("step"), 2)
        walk_taps = [xy for xy, lb in driver.taps if lb.startswith("hero_bucket_walk:")]
        self.assertEqual(walk_taps, [(1100, 335), (1100, 335)])

    def test_enter_equip_manager_sort_settle_skips_false_dropdown(self) -> None:
        self.assertEqual(er.HERO_FILTER_COORDS["manage_equip_btn"], (575, 665))

        class LiveLikeDriver(FakeEquipDriver):
            def __init__(self, page_titles: list[str], sort_texts: list[str]) -> None:
                super().__init__()
                self._pt = list(page_titles)
                self._st = list(sort_texts)

            def read_manage_btn_text(self) -> str:
                return "推荐装备"

            def read_page_title_text(self) -> str:
                return self._pt.pop(0) if len(self._pt) > 1 else self._pt[0]

            def read_sort_text(self) -> str:
                return self._st.pop(0) if len(self._st) > 1 else self._st[0]

        # 刚入管理装备时 sort_text 先为空串 '' 再淡入成 '装备分数' -> 等待稳定后跳过多余排序点击
        d1 = LiveLikeDriver(["克劳乌②", "管理装备"], ["", "α", "装备分数"])
        sm1 = er.EquipStateMachine(d1, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        self.assertTrue(sm1._enter_equip_manager())
        labels1 = [lb for _, lb in d1.taps]
        self.assertEqual(labels1, ["hero_manage_equip"])
        self.assertNotIn("sort_dropdown_open", labels1)

        # 若稳定后确实非装备分数（如 '强化等级'），则必须切回装备分数
        d2 = LiveLikeDriver(["管理装备"], ["", "强化等级"])
        sm2 = er.EquipStateMachine(d2, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        self.assertTrue(sm2._enter_equip_manager())
        labels2 = [lb for _, lb in d2.taps]
        self.assertIn("sort_dropdown_open", labels2)
        self.assertIn("sort_by_score", labels2)

    def test_best_minimal_subs_calibrated_cost_model_and_lcp_stability(self) -> None:
        self.assertAlmostEqual(er.SUBSTAT_FILTER_STEP_COST_S, 1.4)
        self.assertAlmostEqual(er.TILE_SCAN_COST_S, 2.0)
        self.assertEqual(er.GRID_PAGE_TILES, 12)
        self.assertAlmostEqual(er.EXTRA_PAGE_PENALTY_S, 2.5)

        target = _make_item(
            "tgt-cal",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            [
                ("Speed", 10),
                ("AttackPercent", 15),
                ("CriticalHitChancePercent", 10),
                ("CriticalHitDamagePercent", 15),
            ],
        )

        # 1) k=1 已唯一（better_or_tie == 0）时绝不多点 sub2/sub3/sub4
        only_lower = [
            _make_item("low-1", "Weapon", "SpeedSet", "Attack", 500, [("Speed", 6), ("AttackPercent", 10)]),
        ]
        subs_unique = er.best_minimal_subs(target, [target] + only_lower)
        self.assertEqual(len(subs_unique), 1)

        # 2) 大桶干扰场景：k=1 剩 3 干扰，k=2 剩 1 干扰，k=3 降到 0 干扰 -> 自动升至 k=3 直达第 1 格
        # 同时验证 k=4 也为 0 干扰时绝不选冗余第 4 词条（严格选更小 k=3）
        # 构造：仅 Speed+Atk%+CC% 三项同时存在可清零；任选 1 项 >=3 干扰，任选 2 项 >=1 干扰
        big_bucket = [
            _make_item("d1", "Weapon", "SpeedSet", "Attack", 525, [("Speed", 14), ("AttackPercent", 20), ("HealthPercent", 10)]),
            _make_item(
                "d2",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 13), ("CriticalHitChancePercent", 14), ("HealthPercent", 10)],
            ),
            _make_item(
                "d3",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 12), ("CriticalHitDamagePercent", 20), ("HealthPercent", 10)],
            ),
            _make_item(
                "d4",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("AttackPercent", 22), ("CriticalHitChancePercent", 14), ("DefensePercent", 10)],
            ),
            _make_item(
                "d5",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("AttackPercent", 21), ("CriticalHitDamagePercent", 21), ("DefensePercent", 10)],
            ),
            _make_item(
                "d6",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("CriticalHitChancePercent", 15), ("CriticalHitDamagePercent", 22), ("DefensePercent", 10)],
            ),
        ]
        subs_k3 = er.best_minimal_subs(target, [target] + big_bucket)
        self.assertEqual(len(subs_k3), 3)
        # 验证 ordered = [s1] + sorted_rest 确定稳定且与输入 substats 顺序无关（便于 LCP 复用）
        self.assertEqual(subs_k3[1:], sorted(subs_k3[1:]))
        target_reordered = _make_item(
            "tgt-cal",
            "Weapon",
            "SpeedSet",
            "Attack",
            525,
            list(reversed(
                [
                    ("Speed", 10),
                    ("AttackPercent", 15),
                    ("CriticalHitChancePercent", 10),
                    ("CriticalHitDamagePercent", 15),
                ]
            )),
        )
        self.assertEqual(er.best_minimal_subs(target_reordered, [target_reordered] + big_bucket), subs_k3)

        # 3) 若连任选 3 项都仍有 1 件干扰，而 4 项清零（7.6s < 8.2s）-> 自动升至 k=4
        all_triples = big_bucket + [
            _make_item(
                "t1",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 15), ("AttackPercent", 22), ("CriticalHitChancePercent", 16)],
            ),
            _make_item(
                "t2",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 15), ("AttackPercent", 22), ("CriticalHitDamagePercent", 24)],
            ),
            _make_item(
                "t3",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 15), ("CriticalHitChancePercent", 16), ("CriticalHitDamagePercent", 24)],
            ),
            _make_item(
                "t4",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("AttackPercent", 22), ("CriticalHitChancePercent", 16), ("CriticalHitDamagePercent", 24)],
            ),
        ]
        subs_k4 = er.best_minimal_subs(target, [target] + all_triples)
        self.assertEqual(len(subs_k4), 4)
        self.assertEqual(subs_k4[1:], sorted(subs_k4[1:]))

        # 4) 超出首屏（better_or_tie >= 12 触发翻页惩罚）强制扩展多副属性压缩至首格
        page_overflow = [
            _make_item(f"po-{i}", "Weapon", "SpeedSet", "Attack", 525, [("Speed", 11 + (i % 5)), ("HealthPercent", 12)])
            for i in range(14)
        ] + [
            _make_item(
                f"po2-{i}",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("AttackPercent", 20), ("CriticalHitChancePercent", 14), ("CriticalHitDamagePercent", 22)],
            )
            for i in range(14)
        ]
        subs_overflow = er.best_minimal_subs(target, [target] + page_overflow)
        self.assertEqual(len(subs_overflow), 2)
        self.assertIn("Speed", subs_overflow)

    def test_stateful_filter_full_4_slots_and_reverse_clear_from_sub4(self) -> None:
        w_it = er._normalize_target_item(
            "Weapon",
            _make_item(
                "w4",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 16), ("AttackPercent", 18), ("CriticalHitChancePercent", 12), ("CriticalHitDamagePercent", 15)],
            ),
        )
        w_it["minimal_subs"] = ["Speed", "AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent"]
        h_it = er._normalize_target_item(
            "Helmet",
            _make_item(
                "h2",
                "Helmet",
                "SpeedSet",
                "Health",
                2835,
                [("Speed", 16), ("AttackPercent", 18), ("HealthPercent", 10), ("DefensePercent", 8)],
            ),
        )
        h_it["minimal_subs"] = ["Speed", "AttackPercent"]

        driver = FakeEquipDriver()
        sm = er.EquipStateMachine(driver, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        state: dict[str, Any] = {"set": None, "main": None, "subs": [None, None, None, None]}

        sm._apply_slot_filters(w_it, state, force_tab_reset=True)
        self.assertEqual(
            state["subs"],
            ["Speed", "AttackPercent", "CriticalHitChancePercent", "CriticalHitDamagePercent"],
        )
        labels_s1 = [lb for _, lb in driver.taps]
        self.assertIn("filter_sub4:CriticalHitDamagePercent", labels_s1)

        taps_before_s2 = len(driver.taps)
        sm._apply_slot_filters(h_it, state, force_tab_reset=False)
        labels_s2 = [lb for _, lb in driver.taps[taps_before_s2:]]
        i_c4 = labels_s2.index("filter_sub4_clear_all")
        i_c3 = labels_s2.index("filter_sub3_clear_all")
        self.assertLess(i_c4, i_c3)
        self.assertNotIn("filter_sub1_clear_open", labels_s2)
        self.assertNotIn("filter_sub2_clear_open", labels_s2)
        self.assertEqual(state["subs"], ["Speed", "AttackPercent", None, None])

    def test_visual_helpers_and_page_lag_retry_hotspot_c(self) -> None:
        dark_grid = [[(12, 12, 12) for _ in range(40)] for _ in range(40)]
        self.assertFalse(er.is_equip_grid_populated(dark_grid))
        rich_grid = [
            [(20, 20, 20) if ((r // 4) + (c // 4)) % 2 == 0 else (180, 140, 90) for c in range(40)]
            for r in range(40)
        ]
        self.assertTrue(er.is_equip_grid_populated(rich_grid))

        active_btn = [[(40, 190, 60) for _ in range(25)] for _ in range(20)]
        gray_btn = [[(75, 75, 78) for _ in range(25)] for _ in range(20)]
        self.assertTrue(er.has_active_button_pixels(active_btn, min_pixels=100))
        self.assertFalse(er.has_active_button_pixels(gray_btn, min_pixels=100))

        # 热点 C：首击「管理装备」被卡顿吞掉（前 3 轮仍停在英雄标题），重试到达后网格先暗屏再就绪
        class LagEnterDriver(FakeEquipDriver):
            def __init__(self) -> None:
                super().__init__()
                self._titles = ["莎伦", "莎伦", "莎伦", "莎伦", "管理装备"]
                self._grid_states = [False, False, True]

            def read_manage_btn_text(self) -> str:
                return "管理装备"

            def read_page_title_text(self) -> str:
                return self._titles.pop(0) if len(self._titles) > 1 else self._titles[0]

            def is_equip_grid_ready(self) -> bool:
                return self._grid_states.pop(0) if len(self._grid_states) > 1 else self._grid_states[0]

            def read_sort_text(self) -> str:
                return "装备分数"

        drv = LagEnterDriver()
        sm = er.EquipStateMachine(drv, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        lag_counter = {"lag_retries": 0}
        self.assertTrue(sm._enter_equip_manager(lag_counter=lag_counter))
        labels = [lb for _, lb in drv.taps]
        self.assertIn("hero_manage_equip", labels)
        self.assertIn("hero_manage_equip_retry1", labels)
        self.assertGreaterEqual(lag_counter["lag_retries"], 1)

    def test_tile_tap_swallowed_pixel_unchanged_and_sharun_no_item_card_retries(self) -> None:
        item_w = er._normalize_target_item(
            "Weapon",
            _make_item(
                "sharun-w",
                "Weapon",
                "SpeedSet",
                "Attack",
                525,
                [("Speed", 4), ("AttackPercent", 18), ("CriticalHitChancePercent", 12), ("CriticalHitDamagePercent", 7)],
            ),
        )
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"
        g0_other = "速度套装\n攻击力 515\n生命值 33%\n效果抗性 16%\n速度 5\n效果命中 16%"
        hero_panel = "战斗力 79141\n夹攻率 3.0%"

        # 1) 莎伦现场复现：g0 前 2 次因页面加载卡顿返回 no_item_card，第 2 次重试后弹出目标卡并命中
        drv_sharun = FakeEquipDriver(gear_cards=[hero_panel, hero_panel, weapon_ok])
        sm_sharun = er.EquipStateMachine(drv_sharun, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        lag_c1 = {"lag_retries": 0}
        res_s = sm_sharun._find_and_select_slot_item(
            item_w,
            {"set": "SpeedSet", "main": None, "subs": list(item_w["minimal_subs"]) + [None] * (4 - len(item_w["minimal_subs"]))},
            force_tab_reset=True,
            lag_counter=lag_c1,
        )
        self.assertTrue(res_s["matched"])
        self.assertEqual(res_s["tile_tag"], "p0#0")
        self.assertEqual(res_s["lag_retries"], 2)
        self.assertEqual(lag_c1["lag_retries"], 2)

        # 2) 点选 g1 时点击被卡顿吞掉，左卡 ROI 像素无变化（仍残留 g0）-> 自动重按 g1 刷新后命中
        sig_idle = [[(10, 10, 10) for _ in range(10)] for _ in range(10)]
        sig_g0 = [[(90, 90, 90) for _ in range(10)] for _ in range(10)]
        sig_g1 = [[(210, 180, 120) for _ in range(10)] for _ in range(10)]

        class PixelLagDriver(FakeEquipDriver):
            def __init__(self) -> None:
                super().__init__(gear_cards=[g0_other, weapon_ok])
                # 序列：g0前(idle) -> g0后(g0) -> g1前(g0) -> g1首击吞点(g0未变) -> g1重试(g1刷新)
                self._sigs = [sig_idle, sig_g0, sig_g0, sig_g0, sig_g1]

            def capture_roi_signature(self, roi: tuple[int, int, int, int]) -> Any:
                if roi == er.EQUIP_COORDS["gear_card_roi"]:
                    return self._sigs.pop(0) if len(self._sigs) > 1 else self._sigs[0]
                return None

        drv_px = PixelLagDriver()
        sm_px = er.EquipStateMachine(drv_px, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        lag_c2 = {"lag_retries": 0}
        res_px = sm_px._find_and_select_slot_item(
            item_w,
            {"set": "SpeedSet", "main": None, "subs": list(item_w["minimal_subs"]) + [None] * (4 - len(item_w["minimal_subs"]))},
            force_tab_reset=True,
            lag_counter=lag_c2,
        )
        self.assertTrue(res_px["matched"])
        self.assertEqual(res_px["tile_tag"], "p0#1")
        self.assertEqual(res_px["lag_retries"], 1)
        self.assertIn("grid_cell_retry:Weapon:p0#1", [lb for _, lb in drv_px.taps])

    def test_apply_strong_verify_hotspots_a_b_and_no_false_checkpoint(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2")
        weapon_ok = "速度套装\n攻击力 525\n速度 4\n攻击力 18%\n暴击率 12%\n暴击伤害 7%"

        class FullLiveSimDriver(FakeEquipDriver):
            def __init__(
                self,
                *,
                confirm_seq: list[str],
                active_seq: list[bool],
                exit_titles: list[str],
                exit_btns: list[str],
            ) -> None:
                super().__init__(
                    hero_entries_by_seq=[[{"text": "智武", "y": 145, "xy": (1100, 155)}]],
                    hero_titles=["智武"],
                    gear_cards=[weapon_ok],
                    gold_texts=["619,695,945", "619,695,945"],
                )
                self._phase = "hero"
                self._confirm_seq = list(confirm_seq)
                self._active_seq = list(active_seq)
                self._exit_titles = list(exit_titles)
                self._exit_btns = list(exit_btns)
                self._stat_open = False

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                if label.startswith("hero_manage_equip"):
                    self._phase = "manage"
                elif label.startswith("exit_manage"):
                    self._phase = "exiting"
                elif label.endswith("_open") and ("sub" in label or "main" in label):
                    self._stat_open = True
                elif "filter_sub" in label or "filter_main" in label or "fallback_close" in label:
                    self._stat_open = False

            def read_manage_btn_text(self) -> str:
                if self._phase == "hero":
                    return "管理装备"
                if self._phase == "exiting":
                    return self._exit_btns.pop(0) if len(self._exit_btns) > 1 else self._exit_btns[0]
                return "推荐装备"

            def read_page_title_text(self) -> str:
                if self._phase == "hero":
                    return "智武"
                if self._phase == "manage":
                    return "管理装备"
                return self._exit_titles.pop(0) if len(self._exit_titles) > 1 else self._exit_titles[0]

            def is_equip_grid_ready(self) -> bool:
                return True

            def is_stat_popup_open(self) -> bool:
                return self._stat_open

            def read_sort_text(self) -> str:
                return "装备分数"

            def read_confirm_button_text(self) -> str:
                return self._confirm_seq.pop(0) if len(self._confirm_seq) > 1 else self._confirm_seq[0]

            def is_change_gear_btn_active(self) -> bool:
                return self._active_seq.pop(0) if len(self._active_seq) > 1 else self._active_seq[0]

        # 1) 热点 A + B 滞留重试后成功：确认弹窗先滞留 3 次触发重试后关闭，按钮先亮后灰，退出先黑屏再回英雄页
        with tempfile.TemporaryDirectory() as td:
            ck_ok = os.path.join(td, "ok_ckpt.json")
            drv_ok = FullLiveSimDriver(
                confirm_seq=["更换装备", "更换装备", "更换装备", "更换装备", "更换装备", "", ""],
                active_seq=[True, False],
                exit_titles=["", "管理装备", "管理装备", "智武"],
                exit_btns=["", "推荐装备", "推荐装备", "管理装备"],
            )
            sm_ok = er.EquipStateMachine(
                drv_ok, tasks, dry_run=False, checkpoint_path=ck_ok, tap_wait_s=0.0, poll_interval_s=0.0
            )
            res_ok = sm_ok.run()
            self.assertEqual(res_ok["completed_count"], 1)
            rec_ok = res_ok["completed"][0]
            self.assertTrue(rec_ok["apply_verified"])
            self.assertGreaterEqual(rec_ok["lag_retries"], 2)
            self.assertIn("lag_retries", rec_ok["timing"])
            self.assertIn("confirm_equip:智武_retry1", [lb for _, lb in drv_ok.taps])
            self.assertIn("exit_manage:智武_retry1", [lb for _, lb in drv_ok.taps])
            saved_ok = er.load_checkpoint(ck_ok)
            self.assertIn("Zio", saved_ok["completed"])

        # 2) 热点 A 失败（确认弹窗滞留不关）：Fail-Closed，绝不误写 completed checkpoint
        with tempfile.TemporaryDirectory() as td:
            ck_stuck = os.path.join(td, "stuck_ckpt.json")
            drv_stuck = FullLiveSimDriver(
                confirm_seq=["更换装备"],
                active_seq=[True],
                exit_titles=["智武"],
                exit_btns=["管理装备"],
            )
            sm_stuck = er.EquipStateMachine(
                drv_stuck, tasks, dry_run=False, checkpoint_path=ck_stuck, tap_wait_s=0.0, poll_interval_s=0.0
            )
            with self.assertRaises(er.EquipSafetyError) as ctx_stuck:
                sm_stuck.run()
            self.assertEqual(ctx_stuck.exception.code, "APPLY_CONFIRM_STUCK")
            saved_stuck = er.load_checkpoint(ck_stuck)
            self.assertNotIn("Zio", saved_stuck["completed"])
            self.assertFalse(saved_stuck["failed"]["Zio"]["apply_verified"])

        # 3) 热点 A 失败（按钮持续保持激活亮态未生效）：Fail-Closed，绝不误写 completed checkpoint
        with tempfile.TemporaryDirectory() as td:
            ck_btn = os.path.join(td, "btn_ckpt.json")
            drv_btn = FullLiveSimDriver(
                confirm_seq=["更换装备", ""],
                active_seq=[True],
                exit_titles=["智武"],
                exit_btns=["管理装备"],
            )
            sm_btn = er.EquipStateMachine(
                drv_btn, tasks, dry_run=False, checkpoint_path=ck_btn, tap_wait_s=0.0, poll_interval_s=0.0
            )
            with self.assertRaises(er.EquipSafetyError) as ctx_btn:
                sm_btn.run()
            self.assertEqual(ctx_btn.exception.code, "APPLY_VERIFY_FAILED")
            saved_btn = er.load_checkpoint(ck_btn)
            self.assertNotIn("Zio", saved_btn["completed"])
            self.assertFalse(saved_btn["failed"]["Zio"]["apply_verified"])

        # 4) 热点 B 失败（退出管理装备卡死/被未保存变更弹窗拦截）：Fail-Closed，绝不误写 completed checkpoint
        with tempfile.TemporaryDirectory() as td:
            ck_exit = os.path.join(td, "exit_ckpt.json")
            drv_exit = FullLiveSimDriver(
                confirm_seq=["更换装备", ""],
                active_seq=[False],
                exit_titles=["管理装备"],
                exit_btns=["推荐装备"],
            )
            sm_exit = er.EquipStateMachine(
                drv_exit, tasks, dry_run=False, checkpoint_path=ck_exit, tap_wait_s=0.0, poll_interval_s=0.0
            )
            with self.assertRaises(er.EquipSafetyError) as ctx_exit:
                sm_exit.run()
            self.assertEqual(ctx_exit.exception.code, "EXIT_MANAGE_TIMEOUT")
            saved_exit = er.load_checkpoint(ck_exit)
            self.assertNotIn("Zio", saved_exit["completed"])
            self.assertFalse(saved_exit["failed"]["Zio"]["apply_verified"])

    def test_page_frozen_timeout_fail_closed_no_blind_taps(self) -> None:
        base_data, plan_data, herodata, locale_zh = _make_savior_adin_fixture()
        tasks = er.build_equip_plan(base_data, plan_data, herodata=herodata, locale_zh=locale_zh, waves="2")

        class FrozenPageDriver(FakeEquipDriver):
            def read_manage_btn_text(self) -> str:
                return "管理装备"

            def read_page_title_text(self) -> str:
                return "智武"

        with tempfile.TemporaryDirectory() as td:
            ck_path = os.path.join(td, "frozen_ckpt.json")
            drv = FrozenPageDriver(hero_titles=["智武"])
            sm = er.EquipStateMachine(
                drv, tasks, dry_run=False, checkpoint_path=ck_path, tap_wait_s=0.0, poll_interval_s=0.0
            )
            with self.assertRaises(er.EquipSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "ENTER_MANAGE_EQUIP_TIMEOUT")
            labels = [lb for _, lb in drv.taps]
            self.assertIn("hero_manage_equip", labels)
            self.assertIn("hero_manage_equip_retry2", labels)
            # 严禁在页面未到达时继续盲点筛选/格子/确认按钮
            for forbidden in ("filter_set_open", "filter_sub1_open", "grid_cell:Weapon:p0#0", "change_gear:智武"):
                self.assertNotIn(forbidden, labels)
            saved = er.load_checkpoint(ck_path)
            self.assertNotIn("Zio", saved["completed"])
            self.assertFalse(saved["failed"]["Zio"]["apply_verified"])

        # 筛选弹窗彻底打不开时也必须 Fail-Closed，绝不把属性选项坐标盲点到背后装备网格
        class FrozenPopupDriver(FakeEquipDriver):
            def is_stat_popup_open(self) -> bool:
                return False

        w_it = er._normalize_target_item(
            "Weapon",
            _make_item("fp-w", "Weapon", "SpeedSet", "Attack", 525, [("Speed", 12)]),
        )
        drv_pop = FrozenPopupDriver()
        sm_pop = er.EquipStateMachine(drv_pop, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        with self.assertRaises(er.EquipSafetyError) as ctx_pop:
            sm_pop._apply_slot_filters(w_it, {"set": "SpeedSet", "main": None, "subs": [None, None, None, None]}, force_tab_reset=True)
        self.assertEqual(ctx_pop.exception.code, "STAT_POPUP_OPEN_TIMEOUT")
        pop_labels = [lb for _, lb in drv_pop.taps]
        self.assertNotIn("filter_sub1:Speed", pop_labels)

    def test_set_popup_absolute_anchor_pixel_prefilter_and_fade_in_retry(self) -> None:
        self.assertEqual(er.EQUIP_COORDS["set_popup_black_patch"], (360, 200, 460, 400))
        self.assertEqual(er.EQUIP_COORDS["set_popup_atk_roi"], (175, 196, 330, 238))
        self.assertEqual(er.EQUIP_COORDS["set_popup_spd_roi"], (470, 250, 625, 294))

        # 1) 纯像素预筛单元测试：闭态深海蓝 (B=74, G=47, R=26) -> False；开态纯黑底 (B=9, G=13, R=11) -> True
        blue_bg = [[(74, 47, 26) for _ in range(32)] for _ in range(32)]
        black_bg = [[(9, 13, 11) for _ in range(32)] for _ in range(32)]
        self.assertFalse(er.is_set_popup_dark_backdrop(blue_bg))
        self.assertTrue(er.is_set_popup_dark_backdrop(black_bg))

        # 2) AdbEquipDriver.is_set_popup_open 闭态 0 OCR 短路 + 开态黑底 OCR 绝对确认 + 暗屏淡入不误判
        ocr_calls: list[tuple[int, int, int, int]] = []
        ocr_map: dict[tuple[int, int, int, int], str] = {}

        def fake_ocr(_frame: str, roi: tuple[int, int, int, int]) -> str:
            ocr_calls.append(roi)
            return ocr_map.get(roi, "")

        drv = er.AdbEquipDriver(
            adb="adb",
            serial="offline-mock",
            ocr_fn=fake_ocr,
            ocr_adapter=object(),  # type: ignore[arg-type]
            capturer=object(),  # type: ignore[arg-type]
        )
        drv._frame_path = "mock.png"

        def _make_frame(bgr: tuple[int, int, int]) -> Any:
            if er.np is not None:
                arr = er.np.zeros((420, 640, 3), dtype=er.np.uint8)
                arr[:, :] = bgr
                return arr
            return [[bgr for _ in range(640)] for _ in range(420)]

        # 2a) 闭态深海蓝底：0ms 像素预筛直接 False，0 次 OCR 调用
        drv._bgr_cache = _make_frame((74, 47, 26))
        ocr_calls.clear()
        self.assertFalse(drv.is_set_popup_open())
        self.assertEqual(len(ocr_calls), 0)

        # 2b) 开态纯黑底 + 攻击套装 ROI 命中 -> True（仅 1 次 OCR）
        drv._bgr_cache = _make_frame((9, 13, 11))
        ocr_map = {er.EQUIP_COORDS["set_popup_atk_roi"]: "）攻击套装"}
        ocr_calls.clear()
        self.assertTrue(drv.is_set_popup_open())
        self.assertEqual(ocr_calls, [er.EQUIP_COORDS["set_popup_atk_roi"]])

        # 2c) 开态纯黑底 + 攻击区偶发漏读，速度套装 ROI 兜底命中 -> True
        ocr_map = {
            er.EQUIP_COORDS["set_popup_atk_roi"]: "",
            er.EQUIP_COORDS["set_popup_spd_roi"]: "速度套装",
        }
        ocr_calls.clear()
        self.assertTrue(drv.is_set_popup_open())
        self.assertEqual(
            ocr_calls,
            [er.EQUIP_COORDS["set_popup_atk_roi"], er.EQUIP_COORDS["set_popup_spd_roi"]],
        )

        # 2d) 暗屏淡入态（黑底但双 ROI 无文字）-> False，绝不误判为弹窗已打开
        ocr_map = {}
        ocr_calls.clear()
        self.assertFalse(drv.is_set_popup_open())
        self.assertEqual(len(ocr_calls), 2)

        # 3) _apply_slot_filters：淡入期首击被吞不误放行 -> 自动重试打开；且若选项后已关闭则直接通过不报 SET_POPUP_CLOSE_TIMEOUT
        w_it = er._normalize_target_item(
            "Weapon",
            _make_item("sp-w", "Weapon", "SpeedSet", "Attack", 525, [("Speed", 14)]),
        )
        w_it["minimal_subs"] = ["Speed"]

        class FadeInSetPopupDriver(FakeEquipDriver):
            def __init__(self, *, already_closed_before_close: bool = False) -> None:
                super().__init__()
                self.tap_waits: list[tuple[str, float]] = []
                self._open_taps = 0
                self._is_open = False
                self._already_closed_before_close = already_closed_before_close
                self._fade_counter = 0

            def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
                super().tap(xy, wait_s=wait_s, label=label)
                self.tap_waits.append((label, wait_s))
                if label.startswith("filter_set_open"):
                    self._open_taps += 1
                    # 第 1 次点击在淡入期被吞（is_set_popup_open 保持 False），第 2 次重试真正打开
                    if self._open_taps >= 2:
                        self._is_open = True
                elif label.startswith("filter_set:") and self._already_closed_before_close:
                    self._is_open = False
                elif label.startswith("filter_set_close"):
                    self._is_open = False

            def is_set_popup_open(self) -> bool:
                return self._is_open

            def capture_roi_signature(self, roi: tuple[int, int, int, int]) -> Any:
                # 模拟淡入期每帧像素持续变化：旧相对差分会误判已打开，新绝对判定必须忽略它
                self._fade_counter += 1
                v = (self._fade_counter * 30) % 255
                return [[(v, v, v) for _ in range(4)] for _ in range(4)]

        drv_fade = FadeInSetPopupDriver(already_closed_before_close=False)
        sm_fade = er.EquipStateMachine(drv_fade, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        lag_c = {"lag_retries": 0}
        state_fade: dict[str, Any] = {"set": None, "main": None, "subs": [None, None, None, None]}
        sm_fade._apply_slot_filters(w_it, state_fade, force_tab_reset=True, lag_counter=lag_c)
        fade_labels = [lb for _, lb in drv_fade.taps]
        self.assertIn("filter_set_open", fade_labels)
        self.assertIn("filter_set_open_retry1", fade_labels)
        self.assertIn("filter_set_close", fade_labels)
        self.assertLess(fade_labels.index("filter_set_open_retry1"), fade_labels.index("filter_set_all"))
        self.assertEqual(lag_c["lag_retries"], 1)
        self.assertEqual(state_fade["set"], "SpeedSet")

        # 若到达关闭步前弹窗已处于关闭态，直接放行不报错也不多点 (450, 100)
        drv_closed = FadeInSetPopupDriver(already_closed_before_close=True)
        sm_closed = er.EquipStateMachine(drv_closed, [], dry_run=False, tap_wait_s=0.0, poll_interval_s=0.0)
        sm_closed._apply_slot_filters(
            w_it,
            {"set": None, "main": None, "subs": [None, None, None, None]},
            force_tab_reset=True,
        )
        closed_labels = [lb for _, lb in drv_closed.taps]
        self.assertNotIn("filter_set_close", closed_labels)

        # 验证实机模式 (tap_wait_s > 0) 下 All / 目标套装间隔放宽至 0.16s 防吞点击
        drv_live_w = FadeInSetPopupDriver(already_closed_before_close=False)
        drv_live_w._open_taps = 1  # 首击直接打开
        sm_live_w = er.EquipStateMachine(drv_live_w, [], dry_run=False, tap_wait_s=0.08, poll_interval_s=0.0)
        orig_sleep = er.time.sleep
        er.time.sleep = lambda _s: None  # type: ignore[assignment]
        try:
            sm_live_w._apply_slot_filters(
                w_it,
                {"set": None, "main": None, "subs": [None, None, None, None]},
                force_tab_reset=True,
            )
        finally:
            er.time.sleep = orig_sleep  # type: ignore[assignment]
        wait_by_label = dict(drv_live_w.tap_waits)
        self.assertAlmostEqual(wait_by_label["filter_set_all"], 0.16)
        self.assertAlmostEqual(wait_by_label["filter_set:SpeedSet"], 0.16)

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
