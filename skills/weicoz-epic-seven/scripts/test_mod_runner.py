#!/usr/bin/env python3
"""mod_runner.py 单元测试与确定性属性模糊测试（6 重前置门禁 + 状态机 + M1/M2/M3 不变量）。"""
from __future__ import annotations

import argparse
import ast
import io
import json
import os
import random
import re
import sys
import tempfile
import tokenize
import unittest
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import bag_finder as bf
import gear_eval as ge
import mod_runner as mr

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore


def _make_valid_task(
    item_id: str = "gear-001",
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    level: int = 90,
    enhance: int = 15,
    rank: str = "Epic",
    main_type: str = "Attack",
    main_value: float = 525.0,
    substats: list[dict[str, Any]] | None = None,
    from_stat: str = "Health",
    to_stat: str = "CriticalHitDamagePercent",
    gem_grade: str = "greater",
    expected_min: float | None = 5.0,
    expected_max: float | None = 8.0,
    expected_value: float | None = 6.5,
    effective_gs_gain: float | None = 7.4,
    net_total_gs_delta: float | None = 4.0,
    hero_role: str = "atk_dps",
    allow_speed_mod: Any = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    subs = substats if substats is not None else [
        {"type": "Speed", "value": 16, "rolls": 4, "modified": False},
        {"type": "AttackPercent", "value": 16, "rolls": 2, "modified": False},
        {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2, "modified": False},
        {"type": "Health", "value": 190, "rolls": 1, "modified": False},
    ]
    task: dict[str, Any] = {
        "item_id": item_id,
        "gear": gear,
        "set": set_name,
        "level": level,
        "enhance": enhance,
        "rank": rank,
        "main": {"type": main_type, "value": main_value},
        "substats": subs,
        "from_stat": from_stat,
        "to_stat": to_stat,
        "gem_grade": gem_grade,
        "hero_role": hero_role,
        "allow_speed_mod": allow_speed_mod,
    }
    if expected_min is not None:
        task["expected_min"] = expected_min
    if expected_max is not None:
        task["expected_max"] = expected_max
    if expected_value is not None:
        task["expected_value"] = expected_value
    if effective_gs_gain is not None:
        task["effective_gs_gain"] = effective_gs_gain
    if net_total_gs_delta is not None:
        task["net_total_gs_delta"] = net_total_gs_delta
    if extra:
        task.update(extra)
    return task


def _build_card_text(task: dict[str, Any]) -> str:
    norm = mr.normalize_mod_task(task)
    main_zh = mr.STAT_UI_ZH[norm["main"]]
    main_val = mr._format_ui_stat_value(norm["main"], norm["main_value"])
    sub_parts = [
        f"{mr.STAT_UI_ZH[s['type']]} {mr._format_ui_stat_value(s['type'], s['value'])}"
        for s in norm["substats"]
    ]
    gear_zh = mr.GEAR_UI_ALIASES[norm["gear"]][0]
    return (
        f"Lv.{norm['level']} +{norm['enhance']} {norm['set_zh']} {gear_zh} | "
        f"{main_zh} {main_val} | " + " | ".join(sub_parts)
    )


def _build_valid_popup_text(task: dict[str, Any], *, include_gold: bool = True) -> str:
    norm = mr.normalize_mod_task(task)
    u = "%" if norm["to_stat"] in mr._PCT_STATS else ""
    lo = int(round(norm["expected_min"]))
    hi = int(round(norm["expected_max"]))
    grade_zh = "上级变换石" if norm["gem_grade"] == "greater" else "下级变换石"
    gold_seg = " 消耗 100,000 金币" if include_gold else ""
    return (
        f"属性转换确认 {norm['from_ui_zh']} -> {norm['to_ui_zh']} "
        f"预期数值 {lo}{u}~{hi}{u} {grade_zh} 消耗 1个{gold_seg}"
    )


class FakeModDriver:
    """确定性离线属性变换石模拟驱动（严禁触碰真实模拟器）。"""

    def __init__(
        self,
        *,
        tasks: list[dict[str, Any]],
        gem_stock: dict[str, int],
        gold: int = 10000000,
        gold_cost: int = 100000,
        header_text: str = "属性转换",
        decoy_cards: list[str] | None = None,
        highlight_ok: bool = True,
        popup_override: str | None = None,
        popup_by_item: dict[str, str] | None = None,
        stock_text_override: str | None = None,
        result_sequence: list[str] | None = None,
        hide_target_gem: bool = False,
    ) -> None:
        self.norm_tasks = [mr.normalize_mod_task(t) for t in tasks]
        self.task_by_card_idx: dict[int, dict[str, Any]] = {}
        self.cards: list[str] = list(decoy_cards or [])
        for nt in self.norm_tasks:
            self.task_by_card_idx[len(self.cards)] = nt
            self.cards.append(_build_card_text(nt))

        self.gem_stock = dict(gem_stock)
        self.gold = int(gold)
        self.gold_cost = int(gold_cost)
        self.header_text = header_text
        self.highlight_ok = bool(highlight_ok)
        self.popup_override = popup_override
        self.popup_by_item = dict(popup_by_item or {})
        self.stock_text_override = stock_text_override
        self.result_sequence = list(result_sequence) if result_sequence is not None else None
        self.hide_target_gem = bool(hide_target_gem)

        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.confirm_taps: int = 0
        self.cancel_taps: int = 0

        self._bag_xy_to_idx: dict[tuple[int, int], int] = {}
        idx = 0
        for row in bf.DETAIL_GRID["row_y"]:
            for gx in bf.DETAIL_GRID["card_x"]:
                self._bag_xy_to_idx[(gx, row["main"])] = idx
                idx += 1

        self._sub_xy_to_idx = {xy: i for i, xy in enumerate(mr.MOD_COORDS["substat_row_centers"])}
        self._gem_xy_to_idx: dict[tuple[int, int], int] = {}
        g_idx = 0
        for gy in mr.MOD_COORDS["gem_grid_ys"]:
            for gx in mr.MOD_COORDS["gem_grid_xs"]:
                self._gem_xy_to_idx[(gx, gy)] = g_idx
                g_idx += 1

        self._gem_catalog: tuple[str, ...] = (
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
        self.current_card_idx: int = -1
        self.active_task: dict[str, Any] | None = None
        self.selected_sub_row: int = -1
        self.selected_gem_stat: str = ""
        self.selected_gem_grade: str = "greater"
        self.in_mod_page: bool = False
        self.in_popup: bool = False
        self.result_reads: int = 0
        self.last_new_value: int | None = None

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_mod_frame.png"

    def _active_bucket_key(self) -> str:
        if self.active_task is None:
            return ""
        bkey, _ = mr.resolve_inventory_bucket(
            self.gem_stock,
            self.active_task["set"],
            self.selected_gem_stat or self.active_task["to_stat"],
            self.selected_gem_grade,
        )
        return bkey

    def tap(self, xy: tuple[int, int], wait_s: float = 0.4, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in self._bag_xy_to_idx and not self.in_mod_page:
            self.current_card_idx = self._bag_xy_to_idx[xy]
            return
        if xy == mr.MOD_COORDS["enter_mod_btn"]:
            self.in_mod_page = True
            self.active_task = self.task_by_card_idx.get(self.current_card_idx)
            self.selected_sub_row = -1
            self.selected_gem_stat = ""
            self.in_popup = False
            self.result_reads = 0
            return
        if xy == mr.MOD_COORDS["back_btn"]:
            self.in_mod_page = False
            self.in_popup = False
            self.active_task = None
            return
        if self.in_mod_page and xy in self._sub_xy_to_idx:
            self.selected_sub_row = self._sub_xy_to_idx[xy]
            return
        if self.in_mod_page and xy in mr.MOD_COORDS["gem_grade_tabs"].values():
            for gr, gxy in mr.MOD_COORDS["gem_grade_tabs"].items():
                if xy == gxy:
                    self.selected_gem_grade = gr
            return
        if self.in_mod_page and xy in self._gem_xy_to_idx and self.active_task is not None:
            g_idx = self._gem_xy_to_idx[xy]
            if 0 <= g_idx < len(self._gem_catalog):
                self.selected_gem_stat = self._gem_catalog[g_idx]
            else:
                self.selected_gem_stat = self.active_task["to_stat"]
            return
        if xy == mr.MOD_COORDS["apply_mod_btn"]:
            self.in_popup = True
            return
        if xy == mr.MOD_COORDS["cancel_btn"]:
            self.cancel_taps += 1
            self.in_popup = False
            return
        if xy == mr.MOD_COORDS["confirm_btn"]:
            self.confirm_taps += 1
            self.in_popup = False
            if self.active_task is not None:
                bkey = self._active_bucket_key()
                if bkey in self.gem_stock:
                    self.gem_stock[bkey] = max(0, int(self.gem_stock[bkey]) - 1)
                self.gold = max(0, self.gold - self.gold_cost)
                lo = int(round(self.active_task["expected_min"]))
                hi = int(round(self.active_task["expected_max"]))
                self.last_new_value = (lo + hi) // 2
                # 同步刷新背包卡片（模拟实机词条已替换）
                if 0 <= self.current_card_idx < len(self.cards):
                    updated_subs = []
                    for s in self.active_task["substats"]:
                        if s["type"] == self.active_task["from_stat"]:
                            updated_subs.append({"type": self.active_task["to_stat"], "value": self.last_new_value, "modified": True})
                        else:
                            updated_subs.append(dict(s))
                    updated_task = {**self.active_task, "substats": updated_subs}
                    self.cards[self.current_card_idx] = _build_card_text(updated_task)
            return

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.4,
        label: str = "",
    ) -> None:
        self.swipes.append((start_xy, end_xy, label))

    def read_header_text(self) -> str:
        return self.header_text

    def read_bag_detail_text(self) -> str:
        if 0 <= self.current_card_idx < len(self.cards):
            return self.cards[self.current_card_idx]
        return ""

    def read_substat_row_text(self, row_idx: int) -> str:
        if self.active_task is None:
            return ""
        subs = self.active_task["substats"]
        if 0 <= row_idx < len(subs):
            s = subs[row_idx]
            return f"{mr.STAT_UI_ZH[s['type']]} {mr._format_ui_stat_value(s['type'], s['value'])}"
        return ""

    def is_substat_row_highlighted(self, row_idx: int) -> bool:
        return self.highlight_ok and (row_idx == self.selected_sub_row)

    def read_gem_card_text(self, cell_idx: int) -> str:
        if self.hide_target_gem or self.active_task is None:
            return ""
        if 0 <= cell_idx < len(self._gem_catalog):
            st = self._gem_catalog[cell_idx]
            grade_zh = "上级" if self.selected_gem_grade == "greater" else "下级"
            pct = "%" if st in mr._PCT_STATS else ""
            return f"{grade_zh}{mr.STAT_UI_ZH[st]}{pct}变换石"
        return ""

    def read_gem_stock_text(self) -> str:
        if self.stock_text_override is not None:
            return self.stock_text_override
        if self.active_task is None:
            return ""
        _, cnt = mr.resolve_inventory_bucket(
            self.gem_stock,
            self.active_task["set"],
            self.active_task["to_stat"],
            self.active_task["gem_grade"],
        )
        return f"持有 {cnt}"

    def read_popup_text(self) -> str:
        if self.active_task is not None and self.active_task["item_id"] in self.popup_by_item:
            return self.popup_by_item[self.active_task["item_id"]]
        if self.popup_override is not None:
            return self.popup_override
        if self.active_task is not None:
            return _build_valid_popup_text(self.active_task)
        return ""

    def read_result_text(self) -> str:
        idx = self.result_reads
        self.result_reads += 1
        if self.result_sequence is not None:
            return self.result_sequence[idx] if idx < len(self.result_sequence) else self.result_sequence[-1]
        if self.active_task is None:
            return ""
        u = "%" if self.active_task["to_stat"] in mr._PCT_STATS else ""
        val = self.last_new_value if self.last_new_value is not None else int(round(self.active_task["expected_min"]))
        return f"属性转换完成 {self.active_task['to_ui_zh']} {val}{u}"

    def read_gold_text(self) -> str:
        return f"{self.gold:,}"


class TestModRunner(unittest.TestCase):
    """属性变换石实机打石状态机全量离线单测与形式化属性测试。"""

    def setUp(self) -> None:
        self.rules = ge.load_gear_rules()

    # 1. 门禁 1：默认 100% 禁洗速度
    def test_01_gate1_speed_forbidden_default(self) -> None:
        t_from_spd = _make_valid_task(
            "spd-src",
            from_stat="Speed",
            to_stat="CriticalHitDamagePercent",
            substats=[
                {"type": "Speed", "value": 4, "rolls": 1, "modified": False},
                {"type": "AttackPercent", "value": 24, "rolls": 3, "modified": False},
                {"type": "CriticalHitChancePercent", "value": 15, "rolls": 3, "modified": False},
                {"type": "HealthPercent", "value": 14, "rolls": 2, "modified": False},
            ],
        )
        t_to_spd = _make_valid_task(
            "spd-tgt",
            from_stat="Health",
            to_stat="Speed",
            substats=[
                {"type": "AttackPercent", "value": 24, "rolls": 3, "modified": False},
                {"type": "CriticalHitChancePercent", "value": 15, "rolls": 3, "modified": False},
                {"type": "CriticalHitDamagePercent", "value": 18, "rolls": 3, "modified": False},
                {"type": "Health", "value": 180, "rolls": 1, "modified": False},
            ],
            expected_min=2.0,
            expected_max=4.0,
            expected_value=3.0,
            effective_gs_gain=6.0,
            net_total_gs_delta=2.8,
        )
        for task in (t_from_spd, t_to_spd):
            inv = {f"{task['set']}:{task['to_stat']}": 10}
            drv = FakeModDriver(tasks=[task], gem_stock=inv)
            sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False)
            with self.assertRaises(mr.ModSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "PREFLIGHT_REJECTED")
            self.assertEqual(len(drv.taps), 0)
            codes = [v["code"] for v in sm.preflight["rejected"][0]["violations"]]
            self.assertIn("GATE_SPEED_FORBIDDEN", codes)

    # 2. 门禁 1：严格豁免边界条件（仅 allow_speed_mod=True + 已改装速度槽 + 预期提升 >= 1.5）
    def test_02_gate1_speed_exemption_strict_conditions(self) -> None:
        base_subs = [
            {"type": "Speed", "value": 2, "rolls": 2, "modified": True},
            {"type": "AttackPercent", "value": 22, "rolls": 3, "modified": False},
            {"type": "CriticalHitChancePercent", "value": 14, "rolls": 3, "modified": False},
            {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2, "modified": False},
        ]
        # 合法豁免：2 -> [4, 6] 均值 5.0 (+3.0 >= 1.5)
        ok_task = _make_valid_task(
            "spd-remod-ok",
            from_stat="Speed",
            to_stat="Speed",
            substats=base_subs,
            expected_min=4.0,
            expected_max=6.0,
            expected_value=5.0,
            effective_gs_gain=6.0,
            net_total_gs_delta=6.0,
            allow_speed_mod=True,
        )
        res_ok = mr.validate_mod_plan(
            [mr.normalize_mod_task(ok_task, rules=self.rules)],
            gem_inventory={"SpeedSet:Speed": 5},
            rules=self.rules,
        )
        self.assertTrue(res_ok["all_passed"], res_ok["rejected"])

        # 非法豁免 1：增益不足 1.5（3 -> 均值 4.0，仅 +1.0）
        low_gain = _make_valid_task(
            "spd-remod-low",
            from_stat="Speed",
            to_stat="Speed",
            substats=[{**base_subs[0], "value": 3}, *base_subs[1:]],
            expected_min=3.0,
            expected_max=5.0,
            expected_value=4.0,
            effective_gs_gain=4.0,
            net_total_gs_delta=2.0,
            allow_speed_mod=True,
        )
        res_low = mr.validate_mod_plan(
            [mr.normalize_mod_task(low_gain, rules=self.rules)],
            gem_inventory={"SpeedSet:Speed": 5},
            rules=self.rules,
        )
        self.assertFalse(res_low["all_passed"])
        self.assertIn("GATE_SPEED_FORBIDDEN", [v["code"] for v in res_low["rejected"][0]["violations"]])

        # 非法豁免 2：allow_speed_mod 为字符串 "true" 而非布尔 True
        str_flag = _make_valid_task(
            "spd-remod-str",
            from_stat="Speed",
            to_stat="Speed",
            substats=base_subs,
            expected_min=4.0,
            expected_max=6.0,
            expected_value=5.0,
            effective_gs_gain=6.0,
            net_total_gs_delta=6.0,
            allow_speed_mod="true",
        )
        res_str = mr.validate_mod_plan(
            [mr.normalize_mod_task(str_flag, rules=self.rules)],
            gem_inventory={"SpeedSet:Speed": 5},
            rules=self.rules,
        )
        self.assertFalse(res_str["all_passed"])
        self.assertIn("GATE_SPEED_FORBIDDEN", [v["code"] for v in res_str["rejected"][0]["violations"]])

    # 3. 门禁 2：套装核心受保护属性严格读取 gear_rules.json
    def test_03_gate2_set_protected_stats_from_gear_rules(self) -> None:
        protected_map = self.rules["mod_gem"]["set_protected_stats"]
        for set_name, prot_stats in protected_map.items():
            for pstat in prot_stats:
                other_pool = [
                    st for st in (
                        "Speed",
                        "AttackPercent",
                        "HealthPercent",
                        "DefensePercent",
                        "CriticalHitChancePercent",
                        "CriticalHitDamagePercent",
                        "EffectivenessPercent",
                        "EffectResistancePercent",
                    )
                    if st != pstat
                ]
                subs = [
                    {"type": pstat, "value": 8, "rolls": 1, "modified": False},
                    {"type": other_pool[0], "value": 16, "rolls": 3, "modified": False},
                    {"type": other_pool[1], "value": 16, "rolls": 3, "modified": False},
                    {"type": other_pool[2], "value": 16, "rolls": 2, "modified": False},
                ]
                target_st = other_pool[3]
                t = _make_valid_task(
                    f"prot-{set_name}-{pstat}",
                    gear="Helmet",
                    set_name=set_name,
                    main_type="Health",
                    main_value=2835,
                    substats=subs,
                    from_stat=pstat,
                    to_stat=target_st,
                    expected_min=5.0,
                    expected_max=9.0,
                    expected_value=7.0,
                    effective_gs_gain=7.0,
                    net_total_gs_delta=1.0,
                    hero_role="",
                )
                res = mr.validate_mod_plan(
                    [mr.normalize_mod_task(t, rules=self.rules)],
                    gem_inventory={f"{set_name}:{target_st}": 10},
                    rules=self.rules,
                )
                self.assertFalse(res["all_passed"], f"{set_name} 未拦 {pstat}")
                codes = [v["code"] for v in res["rejected"][0]["violations"]]
                self.assertIn("GATE_SET_PROTECTED_STAT", codes)

    # 4. 门禁 2：部位禁出词条 + 角色定位保护（对齐 Check #8）
    def test_04_gate2_slot_forbidden_and_role_protection(self) -> None:
        # 武器禁止洗入防御%
        t_wpn_def = _make_valid_task("wpn-def", gear="Weapon", to_stat="DefensePercent")
        res1 = mr.validate_mod_plan([mr.normalize_mod_task(t_wpn_def, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_SLOT_FORBIDDEN_STAT", [v["code"] for v in res1["rejected"][0]["violations"]])

        # 衣服禁止洗入攻击%
        t_arm_atk = _make_valid_task(
            "arm-atk",
            gear="Armor",
            main_type="Defense",
            main_value=310,
            substats=[
                {"type": "Speed", "value": 16, "rolls": 4, "modified": False},
                {"type": "HealthPercent", "value": 18, "rolls": 2, "modified": False},
                {"type": "DefensePercent", "value": 16, "rolls": 2, "modified": False},
                {"type": "Health", "value": 190, "rolls": 1, "modified": False},
            ],
            from_stat="Health",
            to_stat="AttackPercent",
            hero_role="",
        )
        res2 = mr.validate_mod_plan([mr.normalize_mod_task(t_arm_atk, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_SLOT_FORBIDDEN_STAT", [v["code"] for v in res2["rejected"][0]["violations"]])

        # 肉盾/奶妈禁止洗入输出词条
        t_supp_cd = _make_valid_task("supp-cd", to_stat="CriticalHitDamagePercent", hero_role="healer")
        res3 = mr.validate_mod_plan([mr.normalize_mod_task(t_supp_cd, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_ROLE_OFFENSE_ON_SUPPORT", [v["code"] for v in res3["rejected"][0]["violations"]])

        # 必暴角色禁止洗入暴击率
        t_ac_cr = _make_valid_task(
            "ac-cr",
            substats=[
                {"type": "Speed", "value": 16, "rolls": 4, "modified": False},
                {"type": "AttackPercent", "value": 18, "rolls": 2, "modified": False},
                {"type": "CriticalHitDamagePercent", "value": 18, "rolls": 3, "modified": False},
                {"type": "Health", "value": 190, "rolls": 1, "modified": False},
            ],
            from_stat="Health",
            to_stat="CriticalHitChancePercent",
            expected_min=3.0,
            expected_max=5.0,
            expected_value=4.0,
            effective_gs_gain=6.4,
            net_total_gs_delta=3.0,
            hero_role="auto_crit",
        )
        res4 = mr.validate_mod_plan([mr.normalize_mod_task(t_ac_cr, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_ROLE_CR_ON_AUTOCRIT", [v["code"] for v in res4["rejected"][0]["violations"]])

    # 5. 门禁 3：有效 GS 增益 >= 4.0 与 净总 GS >= 0.0
    def test_05_gate3_gs_gain_and_zero_negative_total_gs(self) -> None:
        t_low_eff = _make_valid_task("low-eff", effective_gs_gain=3.9, net_total_gs_delta=1.0)
        res1 = mr.validate_mod_plan([mr.normalize_mod_task(t_low_eff, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_INSUFFICIENT_GS_GAIN", [v["code"] for v in res1["rejected"][0]["violations"]])

        t_neg_tot = _make_valid_task("neg-tot", effective_gs_gain=6.0, net_total_gs_delta=-0.1)
        res2 = mr.validate_mod_plan([mr.normalize_mod_task(t_neg_tot, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_NEGATIVE_TOTAL_GS", [v["code"] for v in res2["rejected"][0]["violations"]])

        t_exact = _make_valid_task("exact-pass", effective_gs_gain=4.0, net_total_gs_delta=0.0)
        res3 = mr.validate_mod_plan(
            [mr.normalize_mod_task(t_exact, rules=self.rules)],
            gem_inventory={"SpeedSet:CriticalHitDamagePercent": 3},
            rules=self.rules,
        )
        self.assertTrue(res3["all_passed"])

    # 6. 门禁 4：逐颗模拟扣减库存，触及 min_reserve 立即拦截（常规 >= 2，速度 >= 3）
    def test_06_gate4_min_reserve_preflight_simulation(self) -> None:
        tasks = [
            mr.normalize_mod_task(_make_valid_task("m-1"), rules=self.rules),
            mr.normalize_mod_task(_make_valid_task("m-2"), rules=self.rules),
        ]
        # 初始 3 颗，min_reserve=2：第 1 颗 3->2 通过，第 2 颗 2->1 拦截
        inv = {"SpeedSet:CriticalHitDamagePercent": 3}
        res = mr.validate_mod_plan(tasks, gem_inventory=inv, rules=self.rules)
        self.assertFalse(res["all_passed"])
        self.assertEqual(len(res["approved"]), 1)
        self.assertEqual(len(res["rejected"]), 1)
        self.assertEqual(res["rejected"][0]["item_id"], "m-2")
        self.assertIn("GATE_BELOW_MIN_RESERVE", [v["code"] for v in res["rejected"][0]["violations"]])
        self.assertEqual(res["simulated_inventory_after"]["SpeedSet:CriticalHitDamagePercent"], 2)

        # 速度 min_reserve=3：初始 3 颗时即便合规豁免也 3->2 < 3 被拦
        spd_task = mr.normalize_mod_task(
            _make_valid_task(
                "spd-res",
                from_stat="Speed",
                to_stat="Speed",
                substats=[
                    {"type": "Speed", "value": 2, "rolls": 2, "modified": True},
                    {"type": "AttackPercent", "value": 22, "rolls": 3, "modified": False},
                    {"type": "CriticalHitChancePercent", "value": 14, "rolls": 3, "modified": False},
                    {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2, "modified": False},
                ],
                expected_min=4.0,
                expected_max=6.0,
                expected_value=5.0,
                effective_gs_gain=6.0,
                net_total_gs_delta=6.0,
                allow_speed_mod=True,
            ),
            rules=self.rules,
        )
        res_spd = mr.validate_mod_plan([spd_task], gem_inventory={"SpeedSet:Speed": 3}, rules=self.rules)
        self.assertFalse(res_spd["all_passed"])
        self.assertIn("GATE_BELOW_MIN_RESERVE", [v["code"] for v in res_spd["rejected"][0]["violations"]])

    # 7. 门禁 5：源不存在、目标重复主/副属性、其他槽位已改装锁定
    def test_07_gate5_source_exists_duplicate_and_modified_lock(self) -> None:
        t_missing = _make_valid_task("src-miss", from_stat="Defense")
        r1 = mr.validate_mod_plan([mr.normalize_mod_task(t_missing, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_SOURCE_MISSING", [v["code"] for v in r1["rejected"][0]["violations"]])

        t_dup_sub = _make_valid_task("dup-sub", from_stat="Health", to_stat="AttackPercent")
        r2 = mr.validate_mod_plan([mr.normalize_mod_task(t_dup_sub, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_TARGET_DUPLICATE", [v["code"] for v in r2["rejected"][0]["violations"]])

        t_dup_main = _make_valid_task(
            "dup-main",
            gear="Necklace",
            main_type="CriticalHitDamagePercent",
            main_value=70.0,
            from_stat="Health",
            to_stat="CriticalHitDamagePercent",
        )
        r3 = mr.validate_mod_plan([mr.normalize_mod_task(t_dup_main, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_TARGET_DUPLICATE_MAIN", [v["code"] for v in r3["rejected"][0]["violations"]])

        t_other_mod = _make_valid_task(
            "other-mod",
            substats=[
                {"type": "Speed", "value": 16, "rolls": 4, "modified": False},
                {"type": "AttackPercent", "value": 16, "rolls": 2, "modified": True},
                {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2, "modified": False},
                {"type": "Health", "value": 190, "rolls": 1, "modified": False},
            ],
            from_stat="Health",
            to_stat="CriticalHitDamagePercent",
        )
        r4 = mr.validate_mod_plan([mr.normalize_mod_task(t_other_mod, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_OTHER_SLOT_MODIFIED", [v["code"] for v in r4["rejected"][0]["violations"]])

    # 8. 门禁 6：Lv<=84、蓝绿品质、未 +15（以及 --allow-non-max 放行）、止损装拦截
    def test_08_gate6_level_rank_enhance_and_stoploss(self) -> None:
        t_lv84 = _make_valid_task("lv84", level=84)
        r_lv = mr.validate_mod_plan([mr.normalize_mod_task(t_lv84, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_LOW_LEVEL", [v["code"] for v in r_lv["rejected"][0]["violations"]])

        t_rare = _make_valid_task("rare-item", rank="Rare")
        r_rk = mr.validate_mod_plan([mr.normalize_mod_task(t_rare, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_LOW_RANK", [v["code"] for v in r_rk["rejected"][0]["violations"]])

        t_p12 = _make_valid_task("p12-item", enhance=12)
        r_no = mr.validate_mod_plan([mr.normalize_mod_task(t_p12, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_NOT_MAX_ENHANCE", [v["code"] for v in r_no["rejected"][0]["violations"]])
        r_yes = mr.validate_mod_plan(
            [mr.normalize_mod_task(t_p12, rules=self.rules)],
            gem_inventory={"SpeedSet:CriticalHitDamagePercent": 5},
            rules=self.rules,
            allow_non_max=True,
        )
        self.assertTrue(r_yes["all_passed"], r_yes["rejected"])

        # 止损装（低分双固值红装 +15）由 gear_eval.evaluate_piece 自动识别拦截
        t_trash = _make_valid_task(
            "trash-item",
            level=85,
            substats=[
                {"type": "Attack", "value": 40, "rolls": 1, "modified": False},
                {"type": "Health", "value": 180, "rolls": 1, "modified": False},
                {"type": "EffectivenessPercent", "value": 10, "rolls": 2, "modified": False},
                {"type": "EffectResistancePercent", "value": 10, "rolls": 2, "modified": False},
            ],
            from_stat="Health",
            to_stat="CriticalHitDamagePercent",
        )
        r_sl = mr.validate_mod_plan([mr.normalize_mod_task(t_trash, rules=self.rules)], rules=self.rules)
        self.assertIn("GATE_STOPLOSS_GEAR", [v["code"] for v in r_sl["rejected"][0]["violations"]])

    # 9. 默认 --dry-run 严格 0 点击 + 输出清单与 remaining vs min_reserve 校验表
    def test_09_dry_run_zero_taps_and_summary_tables(self) -> None:
        task = _make_valid_task("dry-001")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(tasks=[task], gem_stock=inv)
        sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=True)
        rep = sm.run()
        self.assertEqual(rep["mode"], "dry-run")
        self.assertEqual(rep["status"], "dry_run_planned")
        self.assertEqual(len(drv.taps), 0)
        self.assertEqual(rep["preflight"]["inventory_table"][0]["remaining_stock"], 4)
        self.assertEqual(rep["preflight"]["inventory_table"][0]["min_reserve"], 2)
        summary = mr.format_mod_summary(rep)
        self.assertIn("逐件打石清单", summary)
        self.assertIn("min_reserve", summary)
        self.assertIn("dry-001", summary)

    # 10. 完整实机状态机端到端成功路径 + 延迟落定轮询 + 进度回调 + 原子落盘
    def test_10_execute_happy_path_full_state_machine(self) -> None:
        task = _make_valid_task("exec-001")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(
            tasks=[task],
            gem_stock=inv,
            gold=5000000,
            gold_cost=100000,
            result_sequence=["", "转换中...", "属性转换完成 暴击伤害 7%"],
        )
        events: list[dict[str, Any]] = []
        sleeps: list[float] = []
        with tempfile.TemporaryDirectory() as td:
            ckpt = os.path.join(td, "mod_ckpt.json")
            audit = os.path.join(td, "mod_audit.json")
            sm = mr.ModStateMachine(
                [task],
                drv,
                gem_inventory=inv,
                dry_run=False,
                checkpoint_path=ckpt,
                audit_log=audit,
                poll_interval_s=0.5,
                progress_callback=events.append,
                sleep_fn=sleeps.append,
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["executed_count"], 1)
            ex = rep["executed"][0]
            self.assertEqual(ex["new_value"], 7.0)
            self.assertTrue(ex["in_expected_range"])
            self.assertEqual(ex["ocr_stock_before"], 5)
            self.assertEqual(ex["ocr_stock_after"], 4)
            self.assertEqual(ex["gold_before"], 5000000)
            self.assertEqual(ex["gold_after"], 4900000)
            self.assertEqual(ex["gold_delta"], 100000)
            self.assertEqual(ex["settle_polls"], 3)
            self.assertEqual(sleeps, [0.5, 0.5])
            self.assertEqual(drv.confirm_taps, 1)
            self.assertEqual(drv.cancel_taps, 0)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["status"], "executed")
            self.assertTrue(os.path.isfile(ckpt))
            self.assertTrue(os.path.isfile(audit))
            self.assertTrue(os.path.isfile(os.path.join(td, "mod_audit.md")))
            loaded_ckpt = mr.load_checkpoint(ckpt)
            self.assertIn("exec-001", loaded_ckpt["completed"])

    # 11. 实机 OCR 库存低于底线时立即停止全批次（0 确认点击）
    def test_11_live_ocr_stock_below_min_reserve_stops_batch(self) -> None:
        t1 = _make_valid_task("ocr-low-1")
        t2 = _make_valid_task("ocr-low-2")
        # 计划内 JSON 库存写 5，但实机 OCR 实读只有 2（2 - 1 = 1 < min_reserve 2）
        drv = FakeModDriver(
            tasks=[t1, t2],
            gem_stock={"SpeedSet:CriticalHitDamagePercent": 2},
        )
        events: list[dict[str, Any]] = []
        sm = mr.ModStateMachine(
            [t1, t2],
            drv,
            gem_inventory={"SpeedSet:CriticalHitDamagePercent": 5},
            dry_run=False,
            poll_interval_s=0.0,
            progress_callback=events.append,
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "stopped_reserve_floor")
        self.assertEqual(rep["executed_count"], 0)
        self.assertEqual(rep["stopped_reserve_count"], 1)
        self.assertEqual(drv.confirm_taps, 0)
        self.assertNotIn(mr.MOD_COORDS["apply_mod_btn"], [xy for xy, _ in drv.taps])
        self.assertEqual(events[-1]["status"], "stopped_reserve_floor")

    # 12. 实机 OCR 库存无法解析时 Fail-Closed 熔断
    def test_12_live_ocr_stock_unreadable_fail_closed(self) -> None:
        task = _make_valid_task("ocr-garble")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(tasks=[task], gem_stock=inv, stock_text_override="模糊遮挡")
        sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False, poll_interval_s=0.0)
        with self.assertRaises(mr.ModSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "OCR_STOCK_UNREADABLE")
        self.assertEqual(drv.confirm_taps, 0)

    # 13. 在页守卫：顶部不含「属性转换」立抛 PAGE_GUARD_FAILED
    def test_13_page_guard_fails_closed(self) -> None:
        task = _make_valid_task("pg-fail")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(tasks=[task], gem_stock=inv, header_text="大厅 每日签到")
        sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False, poll_interval_s=0.0)
        with self.assertRaises(mr.ModSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(drv.confirm_taps, 0)

    # 14. 五元组核对：3/4 干扰卡与错误强化等级卡必须跳过，直达真目标卡
    def test_14_quintuple_verification_skips_decoy_cards(self) -> None:
        task = _make_valid_task("quint-real")
        real_card = _build_card_text(task)
        decoy_wrong_sub = real_card.replace("速度 16", "速度 14")
        decoy_wrong_enh = real_card.replace("+15", "+12")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(
            tasks=[task],
            gem_stock=inv,
            decoy_cards=[decoy_wrong_sub, decoy_wrong_enh],
        )
        sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False, poll_interval_s=0.0)
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["executed_count"], 1)
        self.assertEqual(drv.current_card_idx, 2)

    # 15. 源词条高亮像素 + OCR 双锁（含合成 BGR 帧真实像素测试）
    def test_15_source_row_highlight_pixel_and_ocr_double_lock(self) -> None:
        task = _make_valid_task("hl-fail")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(tasks=[task], gem_stock=inv, highlight_ok=False)
        sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False, poll_interval_s=0.0)
        with self.assertRaises(mr.ModSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "SOURCE_HIGHLIGHT_FAILED")
        self.assertEqual(drv.confirm_taps, 0)

        if np is not None:
            frame = np.full((720, 1280, 3), 25, dtype=np.uint8)
            self.assertFalse(mr.detect_substat_row_highlight_bgr(frame, 1))
            x1, y1, x2, y2 = mr.MOD_COORDS["substat_highlight_rois"][1]
            # 绘制青蓝高亮四边外框（BGR: B=235, G=190, R=40）
            frame[y1:y1 + 3, x1:x2] = (235, 190, 40)
            frame[y2 - 3:y2, x1:x2] = (235, 190, 40)
            frame[y1:y2, x1:x1 + 3] = (235, 190, 40)
            frame[y1:y2, x2 - 3:x2] = (235, 190, 40)
            self.assertTrue(mr.detect_substat_row_highlight_bgr(frame, 1))
            self.assertFalse(mr.detect_substat_row_highlight_bgr(frame, 0))

    # 16. 最终确认弹窗异常（缺字段/错消耗/错区间/命中任一禁词）立即点取消熔断且 0 确认点击
    def test_16_popup_anomalies_cancel_and_zero_confirm(self) -> None:
        task = _make_valid_task("popup-guard")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        bad_popups = [
            "属性转换确认 暴击伤害 5%~8% 消耗 1个",
            "属性转换确认 生命值 5%~8% 消耗 1个",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 100,000 金币",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 2个",
            "属性转换确认 生命值 -> 暴击伤害 4%~7% 消耗 1个",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 1个 出售装备",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 1个 萃取根源",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 1个 删除确认",
            "属性转换确认 生命值 -> 暴击伤害 5%~8% 消耗 1个 天空石不足",
        ]
        for bad in bad_popups:
            drv = FakeModDriver(tasks=[task], gem_stock=inv, popup_override=bad)
            sm = mr.ModStateMachine([task], drv, gem_inventory=inv, dry_run=False, poll_interval_s=0.0)
            with self.assertRaises(mr.ModSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "CONFIRM_POPUP_MISMATCH", bad)
            self.assertEqual(drv.confirm_taps, 0, bad)
            self.assertEqual(drv.cancel_taps, 1, bad)

    # 17. 弹窗同时含金币消耗与 1 颗变换石合法放行
    def test_17_popup_allows_gold_cost_alongside_one_gem(self) -> None:
        task = mr.normalize_mod_task(_make_valid_task("popup-gold"), rules=self.rules)
        txt = "属性转换确认 生命值 -> 暴击伤害 5%~8% 上级变换石 消耗 1个 消耗 100,000 金币"
        chk = mr.verify_mod_confirm_popup(txt, task)
        self.assertTrue(chk["ok"], chk)

    # 18. 落定轮询超时 Fail-Closed
    def test_18_settle_timeout_fail_closed(self) -> None:
        task = _make_valid_task("settle-to")
        inv = {"SpeedSet:CriticalHitDamagePercent": 5}
        drv = FakeModDriver(tasks=[task], gem_stock=inv, result_sequence=["", "", ""])
        sm = mr.ModStateMachine(
            [task],
            drv,
            gem_inventory=inv,
            dry_run=False,
            max_settle_polls=3,
            poll_interval_s=0.0,
        )
        with self.assertRaises(mr.ModSafetyError) as ctx:
            sm.run()
        self.assertEqual(ctx.exception.code, "SETTLE_TIMEOUT")

    # 19. 原子 Checkpoint 落盘与断点续跑
    def test_19_checkpoint_atomic_persistence_and_resume(self) -> None:
        t1 = _make_valid_task("ck-1")
        t2 = _make_valid_task(
            "ck-2",
            substats=[
                {"type": "Speed", "value": 18, "rolls": 4, "modified": False},
                {"type": "AttackPercent", "value": 17, "rolls": 2, "modified": False},
                {"type": "CriticalHitChancePercent", "value": 11, "rolls": 2, "modified": False},
                {"type": "Health", "value": 195, "rolls": 1, "modified": False},
            ],
        )
        inv = {"SpeedSet:CriticalHitDamagePercent": 6}
        with tempfile.TemporaryDirectory() as td:
            ckpt = os.path.join(td, "resume_ckpt.json")
            drv1 = FakeModDriver(
                tasks=[t1, t2],
                gem_stock=inv,
                popup_by_item={"ck-2": "异常弹窗 出售"},
            )
            sm1 = mr.ModStateMachine(
                [t1, t2],
                drv1,
                gem_inventory=inv,
                dry_run=False,
                checkpoint_path=ckpt,
                poll_interval_s=0.0,
            )
            with self.assertRaises(mr.ModSafetyError):
                sm1.run()
            self.assertEqual(drv1.confirm_taps, 1)
            self.assertEqual(drv1.cancel_taps, 1)

            # 续跑：ck-1 应自动跳过，仅执行 ck-2
            drv2 = FakeModDriver(
                tasks=[t1, t2],
                gem_stock={"SpeedSet:CriticalHitDamagePercent": 5},
            )
            sm2 = mr.ModStateMachine(
                [t1, t2],
                drv2,
                gem_inventory={"SpeedSet:CriticalHitDamagePercent": 5},
                dry_run=False,
                checkpoint_path=ckpt,
                poll_interval_s=0.0,
            )
            rep2 = sm2.run()
            self.assertEqual(rep2["status"], "completed")
            self.assertEqual(rep2["skipped_checkpoint_count"], 1)
            self.assertEqual(rep2["executed_count"], 1)
            self.assertEqual(rep2["executed"][0]["item_id"], "ck-2")
            self.assertEqual(drv2.confirm_taps, 1)

    # 20. 兼容 Check #8 审计 JSON + --export 补全装备完整字段
    def test_20_load_plan_check8_with_export_hydration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp_p = os.path.join(td, "export.json")
            plan_p = os.path.join(td, "check8_plan.json")
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "heroes": [],
                        "items": [
                            {
                                "id": "item-c8",
                                "gear": "Weapon",
                                "set": "SpeedSet",
                                "rank": "Epic",
                                "level": 90,
                                "enhance": 15,
                                "main": {"type": "Attack", "value": 525},
                                "substats": [
                                    {"type": "Speed", "value": 16, "rolls": 4},
                                    {"type": "AttackPercent", "value": 16, "rolls": 2},
                                    {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                                    {"type": "Health", "value": 190, "rolls": 1},
                                ],
                            }
                        ],
                    },
                    f,
                )
            with open(plan_p, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "gem_inventory": {"SpeedSet:CriticalHitDamagePercent": 5},
                        "mod_gems": {
                            "approved": [
                                {
                                    "item_id": "item-c8",
                                    "gear": "Weapon",
                                    "set": "SpeedSet",
                                    "level": 90,
                                    "source_stat": "Health",
                                    "target_stat": "CriticalHitDamagePercent",
                                    "effective_gs_gain": 7.4,
                                    "net_total_gs_delta": 4.0,
                                }
                            ]
                        },
                    },
                    f,
                )
            tasks, inv = mr.load_mod_plan(plan_p, export_path=exp_p, rules=self.rules)
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0]["enhance"], 15)
            self.assertEqual(len(tasks[0]["substats"]), 4)
            self.assertEqual(tasks[0]["expected_min"], 5.0)
            self.assertEqual(tasks[0]["expected_max"], 8.0)
            val = mr.validate_mod_plan(tasks, gem_inventory=inv, rules=self.rules)
            self.assertTrue(val["all_passed"], val["rejected"])

    # 21. 导出接口 register_mod_runner_subparser & run_apply_mod_cli
    def test_21_cli_subparser_registration_and_run(self) -> None:
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="cmd", required=True)
        mr.register_mod_runner_subparser(sub)

        with tempfile.TemporaryDirectory() as td:
            plan_p = os.path.join(td, "plan.json")
            audit_p = os.path.join(td, "cli_audit.json")
            task = _make_valid_task("cli-001")
            with open(plan_p, "w", encoding="utf-8") as f:
                json.dump(
                    {"gem_inventory": {"SpeedSet:CriticalHitDamagePercent": 5}, "tasks": [task]},
                    f,
                    ensure_ascii=False,
                )
            ns_dry = parser.parse_args(["apply-mod", "--plan", plan_p, "--audit-log", audit_p, "--json-out"])
            buf = io.StringIO()
            old_stdout = sys.stdout
            try:
                sys.stdout = buf
                rc = mr.run_apply_mod_cli(ns_dry)
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc, 0)
            out_json = json.loads(buf.getvalue())
            self.assertEqual(out_json["mode"], "dry-run")
            self.assertEqual(out_json["status"], "dry_run_planned")

            ns_exec = parser.parse_args(["apply-mod", "--plan", plan_p, "--execute", "--json-out"])
            drv = FakeModDriver(tasks=[task], gem_stock={"SpeedSet:CriticalHitDamagePercent": 5})
            buf2 = io.StringIO()
            try:
                sys.stdout = buf2
                rc2 = mr.run_apply_mod_cli(ns_exec, driver=drv)
            finally:
                sys.stdout = old_stdout
            self.assertEqual(rc2, 0)
            out2 = json.loads(buf2.getvalue())
            self.assertEqual(out2["executed_count"], 1)

    # 22. 属性测试 M1（600 次固定种子随机模糊）：库存底线永不击穿
    def test_22_property_m1_inventory_reserve_never_breached_600_trials(self) -> None:
        rng = random.Random(2026120901)
        sets = ["SpeedSet", "DestructionSet", "HealthSet", "ImmunitySet", "PenetrationSet", "CounterSet"]
        target_stats = [
            "AttackPercent",
            "HealthPercent",
            "DefensePercent",
            "CriticalHitChancePercent",
            "CriticalHitDamagePercent",
            "EffectivenessPercent",
            "EffectResistancePercent",
        ]
        total_executed_across_trials = 0
        total_stopped_across_trials = 0

        for trial in range(600):
            inv: dict[str, int] = {}
            ocr_inv: dict[str, int] = {}
            n_tasks = rng.randint(1, 6)
            tasks: list[dict[str, Any]] = []
            for j in range(n_tasks):
                sn = rng.choice(sets)
                to_st = rng.choice(target_stats)
                bkey = f"{sn}:{to_st}"
                if bkey not in inv:
                    init_cnt = rng.randint(0, 7)
                    inv[bkey] = init_cnt
                    # 30% 概率模拟实机 OCR 库存低于计划 JSON 库存（考验实时底线熔断）
                    drift = rng.randint(0, min(3, init_cnt)) if rng.random() < 0.30 else 0
                    ocr_inv[bkey] = init_cnt - drift

                # 构造合法 +15 Lv90 红头盔（每件独立副属性数值保证五元组唯一，避开主属重复）
                other_pool = [s for s in ("Speed", "AttackPercent", "HealthPercent", "CriticalHitChancePercent") if s != to_st]
                subs = [
                    {"type": other_pool[0], "value": 14 + j, "rolls": 4, "modified": False},
                    {"type": other_pool[1], "value": 15 + j, "rolls": 2, "modified": False},
                    {"type": other_pool[2], "value": 10 + j, "rolls": 2, "modified": False},
                    {"type": "Attack", "value": 36 + j, "rolls": 1, "modified": False},
                ]
                lo, hi = mr.lookup_expected_mod_range(to_st, 1, 90, "greater", rules=self.rules) or (5.0, 9.0)
                tasks.append(
                    _make_valid_task(
                        f"m1-{trial}-{j}",
                        gear="Helmet",
                        set_name=sn,
                        main_type="Health",
                        main_value=2835.0,
                        substats=subs,
                        from_stat="Attack",
                        to_stat=to_st,
                        expected_min=lo,
                        expected_max=hi,
                        expected_value=(lo + hi) / 2.0,
                        effective_gs_gain=7.0,
                        net_total_gs_delta=2.5,
                        hero_role="",
                    )
                )

            initial_ocr = dict(ocr_inv)
            drv = FakeModDriver(tasks=tasks, gem_stock=ocr_inv)
            allow_partial = (trial % 2 == 0)
            sm = mr.ModStateMachine(
                tasks,
                drv,
                gem_inventory=inv,
                rules=self.rules,
                dry_run=False,
                allow_partial=allow_partial,
                poll_interval_s=0.0,
            )
            try:
                rep = sm.run()
                total_executed_across_trials += rep["executed_count"]
                total_stopped_across_trials += rep["stopped_reserve_count"]
            except mr.ModSafetyError as exc:
                self.assertEqual(exc.code, "PREFLIGHT_REJECTED")
                self.assertEqual(drv.confirm_taps, 0)

            # 形式化不变量 M1 断言：任意批次结束后，所有桶若初始 >= min_reserve 则仍严格 >= min_reserve；
            # 若初始 < min_reserve 则 0 消耗（绝不继续扣减）
            for bkey, init_val in initial_ocr.items():
                _, st = bkey.split(":", 1)
                min_res = ge.get_mod_gem_min_reserve(st, rules=self.rules)
                final_val = drv.gem_stock[bkey]
                if init_val >= min_res:
                    self.assertGreaterEqual(
                        final_val,
                        min_res,
                        f"M1 违例 trial={trial} bucket={bkey}: {init_val}->{final_val} < {min_res}",
                    )
                else:
                    self.assertEqual(
                        final_val,
                        init_val,
                        f"M1 违例（低库存仍扣减）trial={trial} bucket={bkey}: {init_val}->{final_val}",
                    )

        self.assertGreater(total_executed_across_trials, 100)
        self.assertGreater(total_stopped_across_trials, 20)

    # 23. 属性测试 M2（550 次固定种子随机模糊）：未显式豁免时含 Speed 计划 100% 拦截
    def test_23_property_m2_speed_never_modded_without_exemption_550_trials(self) -> None:
        rng = random.Random(2026120902)
        non_spd_stats = [
            "AttackPercent",
            "HealthPercent",
            "DefensePercent",
            "CriticalHitChancePercent",
            "CriticalHitDamagePercent",
            "EffectivenessPercent",
            "EffectResistancePercent",
        ]
        non_exempt_count = 0
        exempt_count = 0

        for trial in range(550):
            mode = rng.choice(["from_spd", "to_spd", "both_spd"])
            allow_flag = rng.choice([False, False, False, True, "true", 1])
            is_modified = rng.choice([False, True])
            src_val = rng.choice([2.0, 3.0, 4.0, 5.0])
            exp_min = rng.choice([2.0, 4.0, 5.0])
            exp_max = exp_min + 2.0
            exp_val = (exp_min + exp_max) / 2.0

            if mode == "from_spd":
                from_st = "Speed"
                to_st = rng.choice(non_spd_stats)
                subs = [
                    {"type": "Speed", "value": src_val, "rolls": 1, "modified": is_modified},
                    {"type": "Attack", "value": 40, "rolls": 1, "modified": False},
                    {"type": "Health", "value": 180, "rolls": 1, "modified": False},
                    {"type": "Defense", "value": 30, "rolls": 1, "modified": False},
                ]
            elif mode == "to_spd":
                from_st = "Attack"
                to_st = "Speed"
                subs = [
                    {"type": "Attack", "value": 40, "rolls": 1, "modified": is_modified},
                    {"type": "AttackPercent", "value": 24, "rolls": 3, "modified": False},
                    {"type": "CriticalHitChancePercent", "value": 15, "rolls": 3, "modified": False},
                    {"type": "CriticalHitDamagePercent", "value": 18, "rolls": 3, "modified": False},
                ]
            else:
                from_st = "Speed"
                to_st = "Speed"
                subs = [
                    {"type": "Speed", "value": src_val, "rolls": 2, "modified": is_modified},
                    {"type": "AttackPercent", "value": 24, "rolls": 3, "modified": False},
                    {"type": "CriticalHitChancePercent", "value": 15, "rolls": 3, "modified": False},
                    {"type": "CriticalHitDamagePercent", "value": 18, "rolls": 3, "modified": False},
                ]

            task = _make_valid_task(
                f"m2-{trial}",
                gear="Helmet",
                set_name="SpeedSet",
                main_type="Health",
                main_value=2835.0,
                substats=subs,
                from_stat=from_st,
                to_stat=to_st,
                expected_min=exp_min,
                expected_max=exp_max,
                expected_value=exp_val,
                effective_gs_gain=6.0,
                net_total_gs_delta=2.0,
                hero_role="",
                allow_speed_mod=allow_flag,
            )
            inv = {f"SpeedSet:{to_st}": 10}
            norm = mr.normalize_mod_task(task, rules=self.rules)
            val = mr.validate_mod_plan([norm], gem_inventory=inv, rules=self.rules)

            legit_exempt = bool(
                (allow_flag is True)
                and mode == "both_spd"
                and is_modified
                and (exp_val - src_val >= 1.5)
            )
            if not legit_exempt:
                non_exempt_count += 1
                self.assertFalse(val["all_passed"], f"M2 违例：未豁免速度计划未被拦截 trial={trial}")
                codes = [v["code"] for v in val["rejected"][0]["violations"]]
                self.assertIn("GATE_SPEED_FORBIDDEN", codes, f"M2 缺 GATE_SPEED_FORBIDDEN trial={trial}")
                drv = FakeModDriver(tasks=[task], gem_stock=inv)
                sm = mr.ModStateMachine([task], drv, gem_inventory=inv, rules=self.rules, dry_run=False)
                with self.assertRaises(mr.ModSafetyError):
                    sm.run()
                self.assertEqual(len(drv.taps), 0)
            else:
                exempt_count += 1
                self.assertTrue(val["all_passed"], f"合法速度槽重洗应豁免: {val['rejected']}")

        self.assertGreater(non_exempt_count, 450)
        self.assertGreater(exempt_count, 5)

    # 24. 属性测试 M3（550 次固定种子随机模糊）：弹窗缺字段或命中禁词严格 0 确认点击且必点取消
    def test_24_property_m3_popup_fault_fail_closed_550_trials(self) -> None:
        rng = random.Random(2026120903)
        fault_kinds = [
            "drop_source",
            "drop_target",
            "drop_cost_one",
            "wrong_cost_multi",
            "drop_range",
            "wrong_range",
            "inject_forbidden",
            "empty_popup",
        ]
        target_pool = [
            ("CriticalHitDamagePercent", 5.0, 8.0),
            ("AttackPercent", 5.0, 9.0),
            ("EffectivenessPercent", 5.0, 9.0),
            ("EffectResistancePercent", 5.0, 9.0),
        ]

        for trial in range(550):
            to_st, lo, hi = rng.choice(target_pool)
            if to_st in ("EffectivenessPercent", "EffectResistancePercent"):
                other_pool = ["Speed", "DefensePercent", "HealthPercent"]
            else:
                other_pool = [s for s in ("Speed", "CriticalHitChancePercent", "HealthPercent") if s != to_st]
            subs = [
                {"type": other_pool[0], "value": 16, "rolls": 4, "modified": False},
                {"type": other_pool[1], "value": 14, "rolls": 3, "modified": False},
                {"type": other_pool[2], "value": 18, "rolls": 2, "modified": False},
                {"type": "Defense", "value": 34, "rolls": 1, "modified": False},
            ]
            task = _make_valid_task(
                f"m3-{trial}",
                gear="Helmet",
                set_name="SpeedSet",
                main_type="Health",
                main_value=2835.0,
                substats=subs,
                from_stat="Defense",
                to_stat=to_st,
                expected_min=lo,
                expected_max=hi,
                expected_value=(lo + hi) / 2.0,
                effective_gs_gain=7.0,
                net_total_gs_delta=2.0,
                hero_role="",
            )
            norm = mr.normalize_mod_task(task, rules=self.rules)
            src_zh = norm["from_ui_zh"]
            tgt_zh = norm["to_ui_zh"]
            rng_txt = f"{int(lo)}%~{int(hi)}%"
            cost_txt = "消耗 1个"

            fault = rng.choice(fault_kinds)
            if fault == "drop_source":
                popup = f"属性转换确认 -> {tgt_zh} {rng_txt} {cost_txt}"
            elif fault == "drop_target":
                popup = f"属性转换确认 {src_zh} -> {rng_txt} {cost_txt}"
            elif fault == "drop_cost_one":
                popup = f"属性转换确认 {src_zh} -> {tgt_zh} {rng_txt}"
            elif fault == "wrong_cost_multi":
                bad_n = rng.randint(2, 9)
                popup = f"属性转换确认 {src_zh} -> {tgt_zh} {rng_txt} 消耗 {bad_n}个"
            elif fault == "drop_range":
                popup = f"属性转换确认 {src_zh} -> {tgt_zh} {cost_txt}"
            elif fault == "wrong_range":
                popup = f"属性转换确认 {src_zh} -> {tgt_zh} {int(lo) + 1}%~{int(hi) + 2}% {cost_txt}"
            elif fault == "inject_forbidden":
                bad_kw = rng.choice(mr.CONFIRM_POPUP_FORBIDDEN_KEYWORDS)
                popup = f"属性转换确认 {src_zh} -> {tgt_zh} {rng_txt} {cost_txt} {bad_kw}"
            else:
                popup = ""

            inv = {f"SpeedSet:{to_st}": 6}
            drv = FakeModDriver(tasks=[task], gem_stock=inv, popup_override=popup)
            sm = mr.ModStateMachine(
                [task],
                drv,
                gem_inventory=inv,
                rules=self.rules,
                dry_run=False,
                poll_interval_s=0.0,
            )
            with self.assertRaises(mr.ModSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "CONFIRM_POPUP_MISMATCH", f"trial={trial} fault={fault}")
            self.assertEqual(drv.confirm_taps, 0, f"M3 违例：异常弹窗触发确认点击 trial={trial} fault={fault}")
            self.assertEqual(drv.cancel_taps, 1, f"M3 违例：异常弹窗未点击取消 trial={trial} fault={fault}")
            self.assertEqual(drv.gem_stock[f"SpeedSet:{to_st}"], 6)

    # 25. 代码质量与开源合规卫生自检（零硬编码路径/私有 IP/凭据/分号/超长行）
    def test_25_code_quality_and_open_source_hygiene(self) -> None:
        private_ip_re = re.compile(
            r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|"
            r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|43\.\d{1,3}\.\d{1,3}\.\d{1,3})\b"
        )
        user_path_re = re.compile(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/")
        cred_re = re.compile(
            "-----BEGIN "
            r".*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_|AKIA)[A-Za-z0-9_-]{16,}"
        )

        for fname in ("mod_runner.py", "test_mod_runner.py"):
            fpath = os.path.join(SCRIPT_DIR, fname)
            with open(fpath, encoding="utf-8") as fh:
                src = fh.read()
            semis = [
                tok.start[0]
                for tok in tokenize.generate_tokens(io.StringIO(src).readline)
                if tok.type == tokenize.OP and tok.string == ";"
            ]
            self.assertEqual(semis, [], f"{fname} 存在分号: {semis}")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
                    self.assertNotEqual(node.body[0].lineno, node.lineno, f"{fname}:{node.lineno} 单行 def")
            for lineno, line in enumerate(src.splitlines(), 1):
                self.assertLessEqual(len(line), 140, f"{fname}:{lineno} 超过 140 字符")
            if not fname.startswith("test_"):
                self.assertIsNone(user_path_re.search(src), f"{fname} 含硬编码用户路径")
                self.assertIsNone(private_ip_re.search(src), f"{fname} 含私有 IP")
                self.assertIsNone(cred_re.search(src), f"{fname} 含硬编码凭据")

    # 26. P1-2: 外部计划篡改/过期 net_total_gs_delta 与 effective_gs_gain 不得绕过 G3 负总 GS 守卫
    def test_26_p1_2_tampered_net_total_gs_cannot_bypass_g3(self) -> None:
        raw_tampered = _make_valid_task(
            item_id="p1_2_tampered",
            from_stat="AttackPercent",
            to_stat="HealthPercent",
            expected_min=6,
            expected_max=10,
            expected_value=8,
            effective_gs_gain=12.0,
            net_total_gs_delta=5.0,
            hero_role="",
            substats=[
                {"type": "Speed", "value": 15, "rolls": 4, "modified": False},
                {"type": "AttackPercent", "value": 20, "rolls": 3, "modified": False},
                {"type": "DefensePercent", "value": 12, "rolls": 2, "modified": False},
                {"type": "EffectivenessPercent", "value": 8, "rolls": 1, "modified": False},
            ],
        )
        norm = mr.normalize_mod_task(raw_tampered, rules=self.rules)
        self.assertLess(norm["calc_net_total_gs_delta"], 0.0)
        self.assertLess(norm["net_total_gs_delta"], 0.0)
        res = mr.validate_mod_plan(
            [norm],
            gem_inventory={"SpeedSet:HealthPercent": 10},
            rules=self.rules,
        )
        self.assertFalse(res["all_passed"])
        codes = {v["code"] for v in res["task_results"][0]["violations"]}
        self.assertIn("GATE_NEGATIVE_TOTAL_GS", codes)

    # 27. P2-4: _select_target_gem_and_verify_stock 严格区分百分比与固定值变换石卡片
    def test_27_p2_4_gem_card_distinguishes_percent_vs_flat(self) -> None:
        self.assertTrue(mr._gem_card_matches_stat("AttackPercent", "上级攻击力%变换石"))
        self.assertFalse(mr._gem_card_matches_stat("AttackPercent", "上级攻击力变换石"))
        self.assertTrue(mr._gem_card_matches_stat("Attack", "上级攻击力变换石"))
        self.assertFalse(mr._gem_card_matches_stat("Attack", "上级攻击力%变换石"))

        # 单元格 0 为固定攻击力，单元格 1 为百分比攻击力%，目标 AttackPercent 必须跳过 0 选中 1
        t_pct = _make_valid_task(
            item_id="p2_4_pct",
            from_stat="Defense",
            to_stat="AttackPercent",
            expected_min=5.0,
            expected_max=9.0,
            expected_value=7.0,
            substats=[
                {"type": "Speed", "value": 16, "rolls": 4, "modified": False},
                {"type": "CriticalHitChancePercent", "value": 12, "rolls": 2, "modified": False},
                {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2, "modified": False},
                {"type": "Defense", "value": 30, "rolls": 1, "modified": False},
            ],
        )
        drv = FakeModDriver(tasks=[t_pct], gem_stock={"SpeedSet:AttackPercent": 6})
        drv._gem_catalog = ["Attack", "AttackPercent"]
        sm = mr.ModStateMachine(
            [t_pct],
            driver=drv,
            gem_inventory={"SpeedSet:AttackPercent": 6},
            rules=self.rules,
            dry_run=False,
        )
        drv.active_task = mr.normalize_mod_task(t_pct, rules=self.rules)
        cell_idx, stock = sm._select_target_gem_and_verify_stock(drv.active_task)
        self.assertEqual(cell_idx, 1)
        self.assertEqual(stock, 6)

        # 若目录中仅有固定攻击力，搜索 AttackPercent 必须 Fail-Closed 抛 TARGET_GEM_NOT_FOUND
        drv_only_flat = FakeModDriver(tasks=[t_pct], gem_stock={"SpeedSet:AttackPercent": 6})
        drv_only_flat._gem_catalog = ["Attack", "Health", "Defense"]
        sm2 = mr.ModStateMachine(
            [t_pct],
            driver=drv_only_flat,
            gem_inventory={"SpeedSet:AttackPercent": 6},
            rules=self.rules,
            dry_run=False,
        )
        drv_only_flat.active_task = mr.normalize_mod_task(t_pct, rules=self.rules)
        with self.assertRaises(mr.ModSafetyError) as ctx:
            sm2._select_target_gem_and_verify_stock(drv_only_flat.active_task)
        self.assertEqual(ctx.exception.code, "TARGET_GEM_NOT_FOUND")

    # 28. P2-1: AdbModDriver 统一接入 discover_adb_and_nemu 零硬编码探测
    def test_28_p2_1_adb_mod_driver_uses_discover_adb_and_nemu(self) -> None:
        from unittest.mock import patch

        fake_disc = {
            "adb_path": "/mock/mumu/adb",
            "nemu_folder": "/mock/mumu",
            "nemu_dll": "",
            "serial": "127.0.0.1:16384",
            "aes_config_json": "",
            "sources": {"adb_path": "aes_config", "nemu_folder": "aes_config", "serial": "aes_config"},
        }
        with patch.object(mr.fd, "discover_adb_and_nemu", return_value=fake_disc) as mock_disc:
            drv = mr.AdbModDriver(capturer=object(), shell=object(), ocr_engine=object())
        mock_disc.assert_called_once_with(adb_path="", nemu_folder="", serial="")
        self.assertEqual(drv.adb, "/mock/mumu/adb")
        self.assertEqual(drv.serial, "127.0.0.1:16384")
        self.assertEqual(drv.nemu_folder, "/mock/mumu")


if __name__ == "__main__":
    unittest.main()
