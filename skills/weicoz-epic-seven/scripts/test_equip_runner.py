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
