#!/usr/bin/env python3
"""reforge_runner.py 单元测试：5 重安全门禁、精髓预留、弹窗取消、账实核对与审计落盘。"""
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
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import bag_finder as bf
import e7_cli
import reforge_runner as rr


class FakeReforgeDriver:
    """确定性钢铁工坊模拟驱动。"""

    def __init__(
        self,
        *,
        cards_by_hunt_slot: dict[tuple[str, str], list[str]],
        essence_by_hunt: dict[str, int],
        gold: int = 5000000,
        popup_override: str | None = None,
        done_text: str = "完成重铸",
        gold_delta: int = rr.REFORGE_GOLD_COST,
        essence_delta: int = rr.REFORGE_ESSENCE_COST,
        essence_text_override: dict[str, str] | None = None,
        require_selection_for_essence: bool = False,
        remove_on_confirm: bool = False,
        page_step: int = 8,
        initial_active_slot: str | None = None,
        header_text: str = "钢铁工坊 重铸装备",
        header_sequence: list[str] | None = None,
        done_sequence: list[str] | None = None,
    ) -> None:
        self.cards_by_hunt_slot = {k: list(v) for k, v in cards_by_hunt_slot.items()}
        self.essence_by_hunt = dict(essence_by_hunt)
        self.gold = gold
        self.popup_override = popup_override
        self.done_text = done_text
        self.done_sequence = list(done_sequence) if done_sequence is not None else None
        self._done_reads = 0
        self.gold_delta = gold_delta
        self.essence_delta = essence_delta
        self.essence_text_override = dict(essence_text_override or {})
        self.require_selection_for_essence = require_selection_for_essence
        self.remove_on_confirm = remove_on_confirm
        self.page_step = max(1, int(page_step))
        self.header_text = header_text
        self.header_sequence = list(header_sequence) if header_sequence is not None else None
        self._header_reads = 0
        self.current_hunt = "wyvern"
        self.current_slot = initial_active_slot or "Weapon"
        self.active_slot: str | None = initial_active_slot
        self.current_grid_idx = -1
        self.scroll_offset = 0
        self.has_selection = not require_selection_for_essence
        self.stage = "idle"
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self._hunt_by_xy = {xy: k for k, xy in rr.REFORGE_COORDS["hunt_tabs"].items()}
        self._slot_by_xy = {xy: k for k, xy in rr.REFORGE_COORDS["slot_tabs"].items()}
        self._grid_xys = [
            (gx, gy) for gy in rr.REFORGE_COORDS["grid_ys"] for gx in rr.REFORGE_COORDS["grid_xs"]
        ]

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_reforge.png"

    def _current_cards(self) -> list[str]:
        return self.cards_by_hunt_slot.get((self.current_hunt, self.current_slot), [])

    def _abs_idx(self) -> int:
        if self.current_grid_idx < 0:
            return -1
        return self.scroll_offset + self.current_grid_idx

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in self._hunt_by_xy:
            self.current_hunt = self._hunt_by_xy[xy]
            self.current_grid_idx = -1
            self.scroll_offset = 0
            self.has_selection = not self.require_selection_for_essence
            return
        if xy in self._slot_by_xy:
            clicked = self._slot_by_xy[xy]
            # 模拟实机部位 tab toggle 行为：重复点已激活部位会取消过滤
            if self.active_slot == clicked:
                self.active_slot = None
            else:
                self.active_slot = clicked
                self.current_slot = clicked
            self.current_grid_idx = -1
            self.scroll_offset = 0
            self.has_selection = not self.require_selection_for_essence
            return
        if xy in self._grid_xys:
            self.current_grid_idx = self._grid_xys.index(xy)
            cards = self._current_cards()
            idx = self._abs_idx()
            self.has_selection = 0 <= idx < len(cards) and bool(cards[idx].strip())
            return
        if xy == rr.REFORGE_COORDS["reforge_btn"]:
            self.stage = "confirm"
            return
        if xy == rr.REFORGE_COORDS["confirm_btn"]:
            self.stage = "done"
            self.gold -= self.gold_delta
            self.essence_by_hunt[self.current_hunt] = self.essence_by_hunt.get(self.current_hunt, 0) - self.essence_delta
            if self.remove_on_confirm:
                cards = self._current_cards()
                idx = self._abs_idx()
                if 0 <= idx < len(cards):
                    cards.pop(idx)
            return
        if xy in (rr.REFORGE_COORDS["cancel_btn"], rr.REFORGE_COORDS["done_dismiss"]):
            self.stage = "idle"
            if xy == rr.REFORGE_COORDS["done_dismiss"] and self.require_selection_for_essence:
                self.has_selection = False
                self.current_grid_idx = -1
                self.scroll_offset = 0
            return

    def swipe(
        self,
        start_xy: tuple[int, int],
        end_xy: tuple[int, int],
        duration_ms: int = 350,
        wait_s: float = 0.5,
        label: str = "",
    ) -> None:
        self.swipes.append((start_xy, end_xy, label))
        cards = self._current_cards()
        grid_cap = len(self._grid_xys)
        max_offset = max(0, len(cards) - grid_cap)
        self.scroll_offset = min(max_offset, self.scroll_offset + self.page_step)

    def read_header_text(self) -> str:
        if self.header_sequence is not None:
            idx = min(self._header_reads, len(self.header_sequence) - 1)
            self._header_reads += 1
            return self.header_sequence[idx]
        return self.header_text

    def read_preview_text(self) -> str:
        cards = self._current_cards()
        idx = self._abs_idx()
        if 0 <= idx < len(cards):
            return cards[idx]
        return ""

    def read_essence_text(self) -> str:
        if self.require_selection_for_essence and not self.has_selection:
            return "请选择要重铸的装备"
        if self.current_hunt in self.essence_text_override:
            return self.essence_text_override[self.current_hunt]
        return f"{self.essence_by_hunt.get(self.current_hunt, 0)} / 200"

    def read_gold_text(self) -> str:
        return f"{self.gold:,}"

    def read_popup_text(self) -> str:
        if self.stage == "confirm":
            if self.popup_override is not None:
                return self.popup_override
            ess_name = rr.HUNT_ESSENCE_ZH.get(self.current_hunt, "")
            return f"只能重铸1次 {ess_name} 200 {self.read_preview_text()}"
        if self.stage == "done":
            if self.done_sequence is not None:
                idx = min(self._done_reads, len(self.done_sequence) - 1)
                self._done_reads += 1
                return self.done_sequence[idx]
            return self.done_text
        return ""

    def get_active_slot_tab(self) -> str | None:
        return self.active_slot


_SAMPLE_WEAPON_CARD = (
    "Lv.85 -> Lv.90 速度套 攻击力 500 525 速度 14->17 暴击率 10% 12% "
    "暴击伤害 14% 17% 攻击力 8% 9% 装备分数 86->96"
)


class TestReforgeRunner(unittest.TestCase):
    def _sample_target(self, tid: str = "rf-1", hunt: str = "wyvern") -> dict[str, Any]:
        return {
            "id": tid,
            "hunt": hunt,
            "fallback_hunt": "manifest",
            "set": "SpeedSet",
            "gear": "Weapon",
            "main": "Attack",
            "main_value": 500,
            "es_before": 86.0,
            "reforged_es": 96.0,
            "spd_before": 14,
            "reforged_spd": 17,
            "must_tokens": ["速度套", "攻击力"],
            "substats": [
                {"type": "Speed", "value": 14, "rolls": 4},
                {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
            ],
        }

    def test_thresholds_and_parsers(self) -> None:
        for bad_es, bad_spd in ((84.9, 15), (93.0, 11), (True, 15), (93.0, False)):
            with self.assertRaises(rr.ReforgeSafetyError) as ctx:
                rr.validate_reforge_thresholds(bad_es, bad_spd)
            self.assertEqual(ctx.exception.code, "THRESHOLD_VIOLATION")
        self.assertEqual(rr.parse_essence_stock("1,240 / 200"), (1240, 200))
        self.assertEqual(rr.parse_gold_amount("金币 12,345,678"), 12345678)
        prev = rr.parse_reforge_preview("Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17")
        self.assertEqual(prev["level_before"], 85)
        self.assertEqual(prev["level_after"], 90)
        self.assertEqual(prev["es_after"], 96.0)
        self.assertEqual(prev["spd_after"], 17)
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_lv:
            rr.parse_reforge_preview("Lv.88 -> Lv.90 装备分数 90->96")
        self.assertEqual(ctx_lv.exception.code, "VALUE_GATE_REJECTED")

    def test_manifest_fallback_reserve_skip_and_audit_persistence(self) -> None:
        t1 = self._sample_target("rf-manifest", "wyvern")
        t2 = self._sample_target("rf-reserve", "caides")
        t2["set"] = "PenetrationSet"
        t2["must_tokens"] = ["穿透套", "攻击力"]
        preview_t1 = _SAMPLE_WEAPON_CARD
        drv = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): ["Lv.85 -> Lv.90 暴击套 装备分数 72->80 速度 6->7"],
                ("manifest", "Weapon"): [preview_t1],
                ("caides", "Weapon"): ["Lv.85 -> Lv.90 穿透套 攻击力 500 525 装备分数 85->95 速度 12->15"],
            },
            essence_by_hunt={"wyvern": 1000, "manifest": 900, "caides": 500},
            gold=2000000,
        )
        with tempfile.TemporaryDirectory() as td:
            audit_json = os.path.join(td, "reforge_ok.json")
            sm = rr.ReforgeStateMachine(
                [t1, t2],
                drv,
                min_essence_reserve=400,
                dry_run=False,
                wave_label="rf-wave1",
                audit_log=audit_json,
                poll_interval_s=0.0,
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["executed_count"], 1)
            self.assertEqual(rep["executed"][0]["hunt"], "manifest")
            self.assertEqual(rep["executed"][0]["essence_after"], 700)
            self.assertEqual(rep["executed"][0]["gold_after"], 1650000)
            self.assertEqual(rep["skipped_reserve_count"], 1)
            self.assertEqual(rep["skipped_reserve"][0]["hunt"], "caides")
            self.assertTrue(os.path.isfile(audit_json))
            self.assertTrue(os.path.isfile(os.path.join(td, "reforge_ok.md")))

    def test_popup_mismatch_cancels_and_persists_aborted_audit(self) -> None:
        t1 = self._sample_target("rf-bad-popup", "wyvern")
        drv = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1000},
            popup_override="未知提示文本 80->85",
        )
        with tempfile.TemporaryDirectory() as td:
            abort_json = os.path.join(td, "reforge_abort.json")
            sm = rr.ReforgeStateMachine(
                [t1], drv, dry_run=False, audit_log=abort_json, poll_interval_s=0.0,
            )
            with self.assertRaises(rr.ReforgeSafetyError) as ctx:
                sm.run()
            self.assertEqual(ctx.exception.code, "CONFIRM_POPUP_MISMATCH")
            tap_xys = [xy for xy, _ in drv.taps]
            self.assertIn(rr.REFORGE_COORDS["cancel_btn"], tap_xys)
            self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], tap_xys)
            with open(abort_json, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["status"], "aborted")
            self.assertEqual(saved["error"]["code"], "CONFIRM_POPUP_MISMATCH")

    def test_accounting_mismatch_and_dry_run_zero_taps_and_cli(self) -> None:
        t1 = self._sample_target("rf-acct", "wyvern")
        drv_dry = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"]},
            essence_by_hunt={"wyvern": 1000},
        )
        rep_dry = rr.ReforgeStateMachine([t1], drv_dry, dry_run=True).run()
        self.assertEqual(rep_dry["status"], "dry_run_planned")
        self.assertEqual(drv_dry.taps, [])

        drv_bad_acct = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1000},
            gold_delta=100000,
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx:
            rr.ReforgeStateMachine([t1], drv_bad_acct, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx.exception.code, "ACCOUNTING_MISMATCH")

        # export 生成计划 + CLI dry-run 烟测
        with tempfile.TemporaryDirectory() as td:
            export_path = os.path.join(td, "export.json")
            item = {
                "id": "i-1",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": 15,
                "main": {"type": "Attack", "value": 500},
                "substats": [
                    {"type": "Speed", "value": 16, "rolls": 4},
                    {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                    {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            }
            with open(export_path, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [item]}, f, ensure_ascii=False)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "reforge", "--export", export_path, "--dry-run", "--json-out"],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["planned_count"], 1)

        ns = e7_cli.build_parser().parse_args(["reforge", "--export", "x.json", "--min-es", "94", "--dry-run"])
        self.assertEqual(ns.cmd, "reforge")
        self.assertEqual(ns.min_es, 94.0)

    def test_audit_regressions_p0_p1_p2(self) -> None:
        # P0-1: 精髓消耗误读 550/20 必抛 PARSE_ERROR 且绝不点击确认
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_cost:
            rr.parse_essence_stock("550/20")
        self.assertEqual(ctx_cost.exception.code, "PARSE_ERROR")
        t1 = self._sample_target("rf-p01", "wyvern")
        drv_p01 = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"]},
            essence_by_hunt={"wyvern": 550},
            essence_text_override={"wyvern": "550/20"},
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_p01:
            rr.ReforgeStateMachine([t1], drv_p01, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_p01.exception.code, "PARSE_ERROR")
        self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_p01.taps])

        # P1-1: NaN/Inf/bool 阈值与预留线拒收 + 构造后属性篡改拦截
        for bad_es, bad_spd in ((float("nan"), 15), (float("inf"), 15), (93.0, float("nan"))):
            with self.assertRaises(rr.ReforgeSafetyError) as ctx_nan:
                rr.validate_reforge_thresholds(bad_es, bad_spd)  # type: ignore[arg-type]
            self.assertEqual(ctx_nan.exception.code, "THRESHOLD_VIOLATION")
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_res_bool:
            rr.ReforgeStateMachine([t1], dry_run=True, min_essence_reserve=False)  # type: ignore[arg-type]
        self.assertEqual(ctx_res_bool.exception.code, "THRESHOLD_VIOLATION")
        sm_tamper = rr.ReforgeStateMachine([t1], dry_run=True)
        sm_tamper.min_reforged_es = 60.0
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_tamp:
            sm_tamper._passes_value_gate(96.0, 17)
        self.assertEqual(ctx_tamp.exception.code, "THRESHOLD_VIOLATION")

        # P1-2: 空 must_tokens 拒收、850/900 误命中拒收、960/170 弹窗数字碰撞拒收
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_tok:
            rr._normalize_plan_target({"hunt": "wyvern", "gear": "Weapon"}, 0)
        self.assertEqual(ctx_tok.exception.code, "PLAN_CONFLICT")
        for bad_preview in ("装备分数 850 攻击 900 速度 14->17", "装备分数 85->90 速度 14->17", "Lv.85 速度套 装备分数 90"):
            with self.assertRaises(rr.ReforgeSafetyError) as ctx_850:
                rr.parse_reforge_preview(bad_preview)
            self.assertEqual(ctx_850.exception.code, "PARSE_ERROR")
        drv_col = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1000},
            popup_override="只能重铸1次 古龙心脏 200 速度套 攻击力 500 525 速度 14 170 暴击率 10% 12% 暴击伤害 14% 17% 攻击力 8% 9% 装备分数 960",
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_col:
            rr.ReforgeStateMachine([t1], drv_col, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_col.exception.code, "CONFIRM_POPUP_MISMATCH")
        self.assertIn(rr.REFORGE_COORDS["cancel_btn"], [xy for xy, _ in drv_col.taps])
        self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_col.taps])

        # P2-2: 主讨伐精髓不足时仅跳过主讨伐，继续检查 manifest 页签并成功重铸转换装
        drv_p22 = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): [],
                ("manifest", "Weapon"): [_SAMPLE_WEAPON_CARD],
            },
            essence_by_hunt={"wyvern": 500, "manifest": 900},
        )
        rep_p22 = rr.ReforgeStateMachine(
            [t1], drv_p22, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_p22["executed_count"], 1)
        self.assertEqual(rep_p22["executed"][0]["hunt"], "manifest")
        self.assertEqual(rep_p22["skipped_reserve_count"], 1)
        self.assertEqual(rep_p22["skipped_reserve"][0]["hunt"], "wyvern")

        # P1-4: CLI 前置熔断保底落盘 aborted 审计报告
        with tempfile.TemporaryDirectory() as td:
            exp_p = os.path.join(td, "exp.json")
            ab_log = os.path.join(td, "pre_abort.json")
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": []}, f)
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "reforge", "--export", exp_p, "--min-es", "50", "--audit-log", ab_log, "--dry-run"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(os.path.isfile(ab_log))
            self.assertTrue(os.path.isfile(os.path.join(td, "pre_abort.md")))
            with open(ab_log, encoding="utf-8") as f:
                ab_data = json.load(f)
            self.assertEqual(ab_data["status"], "aborted")
            self.assertEqual(ab_data["error"]["code"], "THRESHOLD_VIOLATION")

    def test_real_ui_export_plan_end_to_end_and_rejects_wrong_same_slot(self) -> None:
        # 终审 P1 回归：export 推导的 must_tokens 严禁出现缩写/套装名，且 100% 命中实机预览与确认弹窗
        real_helmet_preview = (
            "道具等级 | 85 | v | 90 | 生命值 | 2,700 | 2,835 | 防御力 | 5% | 6% | "
            "暴击伤害 | 7% | 8% | 速度(3) | 16 | 19 | 效果命中 (2) | 21% | 25% | 装备分数 | 91 | 104"
        )
        real_helmet_popup = (
            "重铸后的装备无法恢复 只能重铸1次 黄昏精髓 200 生命值 2,700 2,835 "
            "防御力 5% 6% 暴击伤害 7% 8% 速度 16 19 效果命中 21% 25% 装备分数 91 104"
        )
        real_weapon_preview = (
            "道具等级 | 85 | v | 90 | 攻击力 | 500 | 525 | 速度(3) | 16 | 19 | "
            "暴击率(1) | 10% | 12% | 暴击伤害(1) | 14% | 17% | 攻击力 | 8% | 9% | 装备分数 | 88 | 101"
        )
        decoy_helmets = [
            (
                "道具等级 | 85 | v | 90 | 生命值 | 2,700 | 2,835 | 防御力 | 8% | 9% | "
                "暴击伤害 | 14% | 17% | 速度(2) | 12 | 15 | 效果命中(1) | 13% | 16% | 装备分数 | 86 | 97"
            ),
            (
                "道具等级 | 85 | v | 90 | 生命值 | 2,700 | 2,835 | 防御力 | 5% | 6% | "
                "暴击伤害 | 7% | 8% | 速度(3) | 16 | 19 | 效果命中 (1) | 14% | 17% | 装备分数 | 84 | 96"
            ),
            (
                "道具等级 | 85 | v | 90 | 生命值 | 2,700 | 2,835 | 攻击力 | 16% | 19% | "
                "效果命中 (2) | 21% | 25% | 暴击伤害 (2) | 18% | 22% | 暴击率 | 6% | 7% | 装备分数 | 90 | 102"
            ),
        ]
        prev_parsed = rr.parse_reforge_preview(real_helmet_preview)
        self.assertEqual(prev_parsed["level_before"], 85)
        self.assertEqual(prev_parsed["level_after"], 90)
        self.assertEqual(prev_parsed["es_before"], 91.0)
        self.assertEqual(prev_parsed["es_after"], 104.0)
        self.assertEqual(prev_parsed["spd_before"], 16)
        self.assertEqual(prev_parsed["spd_after"], 19)

        helmet_item = {
            "id": "real-counter-helm",
            "set": "CounterSet",
            "gear": "Helmet",
            "rank": "Epic",
            "level": 85,
            "enhance": 15,
            "main": {"type": "Health", "value": 2700},
            "substats": [
                {"type": "DefensePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                {"type": "Speed", "value": 16, "rolls": 4},
                {"type": "EffectivenessPercent", "value": 21, "rolls": 3},
            ],
        }
        weapon_item = {
            "id": "real-speed-weapon",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 85,
            "enhance": 15,
            "main": {"type": "Attack", "value": 500},
            "substats": [
                {"type": "Speed", "value": 16, "rolls": 4},
                {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
            ],
        }
        forbidden_tokens = {
            "固定攻", "固定血", "固定防", "攻击%", "生命%", "防御%",
            "暴击率%", "暴击伤害%", "效果命中%", "效果抗性%", "反击套", "速度套",
        }
        with tempfile.TemporaryDirectory() as td:
            exp_helm = os.path.join(td, "exp_helm.json")
            with open(exp_helm, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [helmet_item]}, f, ensure_ascii=False)
            plan_helm = rr.build_reforge_plan_from_export(exp_helm)
            self.assertEqual(len(plan_helm), 1)
            toks_h = plan_helm[0]["must_tokens"]
            self.assertEqual(toks_h, ["生命值", "16", "19", "21%"])
            self.assertTrue(forbidden_tokens.isdisjoint(toks_h))

            # _normalize_plan_target 不带 must_tokens 时同样用 STAT_UI_ZH 推导，禁止套装名凑数
            norm_h = rr._normalize_plan_target(
                {k: v for k, v in plan_helm[0].items() if k != "must_tokens"},
                0,
            )
            self.assertEqual(norm_h["must_tokens"], ["生命值", "16", "19", "21%"])
            with self.assertRaises(rr.ReforgeSafetyError) as ctx_only_set_main:
                rr._normalize_plan_target(
                    {"hunt": "wyvern", "set": "SpeedSet", "gear": "Weapon", "main": "Attack"},
                    0,
                )
            self.assertEqual(ctx_only_set_main.exception.code, "PLAN_CONFLICT")

            # 1) 同部位仅含 3 件干扰装备时严禁命中且 0 确认点击
            drv_decoy_only = FakeReforgeDriver(
                cards_by_hunt_slot={("banshee", "Helmet"): decoy_helmets, ("manifest", "Helmet"): []},
                essence_by_hunt={"banshee": 1200, "manifest": 1200},
                gold=3000000,
            )
            rep_decoy = rr.ReforgeStateMachine(
                plan_helm, drv_decoy_only, dry_run=False, poll_interval_s=0.0,
            ).run()
            self.assertEqual(rep_decoy["executed_count"], 0)
            self.assertEqual(len(rep_decoy["skipped_not_found"]), 1)
            self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_decoy_only.taps])

            # 2) 干扰装备 + 真实反击套头盔 OCR + 真实确认弹窗 -> 精准跳过 3 干扰件并完成重铸
            drv_helm_ok = FakeReforgeDriver(
                cards_by_hunt_slot={("banshee", "Helmet"): decoy_helmets + [real_helmet_preview]},
                essence_by_hunt={"banshee": 1200},
                gold=3000000,
                popup_override=real_helmet_popup,
            )
            rep_helm = rr.ReforgeStateMachine(
                plan_helm, drv_helm_ok, dry_run=False, poll_interval_s=0.0,
            ).run()
            self.assertEqual(rep_helm["status"], "completed")
            self.assertEqual(rep_helm["executed_count"], 1)
            self.assertEqual(rep_helm["executed"][0]["id"], "real-counter-helm")
            self.assertEqual(rep_helm["executed"][0]["es_after"], 104.0)
            self.assertEqual(rep_helm["executed"][0]["spd_after"], 19)
            self.assertEqual(rep_helm["executed"][0]["essence_after"], 1000)
            self.assertEqual(rep_helm["executed"][0]["gold_after"], 2650000)

            # 3) 多装备（反击套头盔 + 速度套武器）联调验证
            exp_both = os.path.join(td, "exp_both.json")
            with open(exp_both, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [helmet_item, weapon_item]}, f, ensure_ascii=False)
            plan_both = rr.build_reforge_plan_from_export(exp_both)
            self.assertEqual(len(plan_both), 2)
            for tgt in plan_both:
                self.assertTrue(forbidden_tokens.isdisjoint(tgt["must_tokens"]))
                self.assertGreaterEqual(len(tgt["must_tokens"]), 2)
            drv_both = FakeReforgeDriver(
                cards_by_hunt_slot={
                    ("banshee", "Helmet"): decoy_helmets + [real_helmet_preview],
                    ("wyvern", "Weapon"): [real_weapon_preview],
                },
                essence_by_hunt={"banshee": 1200, "wyvern": 1200},
                gold=5000000,
            )
            rep_both = rr.ReforgeStateMachine(
                plan_both, drv_both, dry_run=False, poll_interval_s=0.0,
            ).run()
            self.assertEqual(rep_both["status"], "completed")
            self.assertEqual(rep_both["executed_count"], 2)
            self.assertEqual({e["id"] for e in rep_both["executed"]}, {"real-counter-helm", "real-speed-weapon"})

    def test_real_ui_essence_requires_selection_and_post_done_reselect(self) -> None:
        t1 = self._sample_target("rf-sel-timing", "wyvern")
        target_card = _SAMPLE_WEAPON_CARD
        other_card = "Lv.85 -> Lv.90 暴击套 生命值 装备分数 76->85 速度 8->10"

        # 1) 未点选网格前 read_essence_text 返回“请选择要重铸的装备”，点选后才显示 avail/200，不得误报 PARSE_ERROR
        drv_ok = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [other_card, target_card]},
            essence_by_hunt={"wyvern": 1000},
            gold=2000000,
            require_selection_for_essence=True,
            remove_on_confirm=True,
        )
        rep_ok = rr.ReforgeStateMachine([t1], drv_ok, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep_ok["status"], "completed")
        self.assertEqual(rep_ok["executed_count"], 1)
        self.assertEqual(rep_ok["executed"][0]["essence_before"], 1000)
        self.assertEqual(rep_ok["executed"][0]["essence_after"], 800)
        self.assertEqual(rep_ok["executed"][0]["gold_after"], 1650000)

        # 2) 重铸最后 1 件后页签清空无余项：不因精髓余额消失崩溃，仍以金币 -350k 核对通过并记 warning
        drv_last = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [target_card]},
            essence_by_hunt={"wyvern": 1000},
            gold=2000000,
            require_selection_for_essence=True,
            remove_on_confirm=True,
        )
        rep_last = rr.ReforgeStateMachine(
            [t1], drv_last, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_last["status"], "completed")
        self.assertEqual(rep_last["executed_count"], 1)
        self.assertIsNone(rep_last["executed"][0]["essence_after"])
        self.assertEqual(rep_last["executed"][0]["gold_after"], 1650000)
        self.assertTrue(any("未显示精髓余额" in w for w in rep_last["warnings"]))

        # 3) 空页签未点中任何装备时优雅返回 not_found 并回退 manifest，不得抛 PARSE_ERROR
        drv_empty = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): [],
                ("manifest", "Weapon"): [target_card],
            },
            essence_by_hunt={"wyvern": 1000, "manifest": 900},
            gold=2000000,
            require_selection_for_essence=True,
        )
        rep_empty = rr.ReforgeStateMachine(
            [t1], drv_empty, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_empty["executed_count"], 1)
        self.assertEqual(rep_empty["executed"][0]["hunt"], "manifest")

        # 4) 点选后依然严格执行 cost==200 与 avail-200>=min_reserve 校验
        drv_bad_cost = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [target_card]},
            essence_by_hunt={"wyvern": 1000},
            essence_text_override={"wyvern": "1000 / 20"},
            require_selection_for_essence=True,
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_c:
            rr.ReforgeStateMachine([t1], drv_bad_cost, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_c.exception.code, "PARSE_ERROR")
        self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_bad_cost.taps])

        drv_low = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [target_card], ("manifest", "Weapon"): []},
            essence_by_hunt={"wyvern": 550, "manifest": 1000},
            require_selection_for_essence=True,
        )
        rep_low = rr.ReforgeStateMachine(
            [t1], drv_low, min_essence_reserve=400, dry_run=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_low["executed_count"], 0)
        self.assertEqual(rep_low["skipped_reserve_count"], 1)
        self.assertEqual(rep_low["skipped_reserve"][0]["available"], 550)

    def test_grid_paging_up_to_4_pages_dedup_and_eal_manifest_routing(self) -> None:
        t1 = self._sample_target("rf-page3", "wyvern")
        decoy_cards = [
            f"Lv.85 -> Lv.90 暴击套 攻击力 装备分数 75->{82 + (i % 6)} 速度 {5 + (i % 4)}->{6 + (i % 4)} 编号{i}"
            for i in range(13)
        ]
        target_card = _SAMPLE_WEAPON_CARD

        # 1) 降级回退模式（use_builtin_filter=False）：每次下滑步进 4 格，第 3 页命中目标且去重不重复解析
        drv_p3 = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): decoy_cards + [target_card]},
            essence_by_hunt={"wyvern": 1200},
            gold=3000000,
            require_selection_for_essence=True,
            page_step=4,
        )
        rep_p3 = rr.ReforgeStateMachine(
            [t1], drv_p3, dry_run=False, use_builtin_filter=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_p3["executed_count"], 1)
        self.assertEqual(len(drv_p3.swipes), 2)

        # 2) 降级回退模式目标在第 5 页之外（>4 页上限）：最多翻页 3 次（共扫 4 页）后停止
        many_decoys = [
            f"Lv.85 -> Lv.90 暴击套 攻击力 装备分数 75->83 速度 6->7 项{i}"
            for i in range(40)
        ]
        drv_cap = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): many_decoys + [target_card], ("manifest", "Weapon"): []},
            essence_by_hunt={"wyvern": 1200, "manifest": 1200},
            require_selection_for_essence=True,
            page_step=8,
        )
        rep_cap = rr.ReforgeStateMachine(
            [t1], drv_cap, dry_run=False, use_builtin_filter=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(rep_cap["executed_count"], 0)
        self.assertEqual(len(drv_cap.swipes), rr.MAX_GRID_PAGES - 1)

        # 3) 降级回退模式刚好 1 满页（8 件）无后续新装：翻第 2 页发现全为重复预览立即停止，仅滑 1 次
        exact_one_page = [
            f"Lv.85 -> Lv.90 暴击套 攻击力 装备分数 75->83 速度 6->7 满页{i}"
            for i in range(8)
        ]
        drv_dup_stop = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): exact_one_page, ("manifest", "Weapon"): []},
            essence_by_hunt={"wyvern": 1200, "manifest": 1200},
            require_selection_for_essence=True,
            page_step=8,
        )
        rr.ReforgeStateMachine(
            [t1], drv_dup_stop, dry_run=False, use_builtin_filter=False, poll_interval_s=0.0,
        ).run()
        self.assertEqual(len(drv_dup_stop.swipes), 1)

        # 4) 默认精准筛选模式（use_builtin_filter=True）严禁盲翻多页：即使有 16 件也仅校验前 8 格（0 次滑动）
        drv_no_blind = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): many_decoys[:16], ("manifest", "Weapon"): []},
            essence_by_hunt={"wyvern": 1200, "manifest": 1200},
            require_selection_for_essence=True,
            page_step=8,
        )
        rep_nb = rr.ReforgeStateMachine([t1], drv_no_blind, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep_nb["executed_count"], 0)
        self.assertEqual(drv_no_blind.swipes, [])

        # 4) code 以 eal 开头的炼制/转换装直接归入 manifest，普通讨伐装仍归原讨伐
        self.assertTrue(rr.is_manifest_gear_code("eal1_weapon_01"))
        self.assertTrue(rr.is_manifest_gear_code("EAL_ring_99"))
        self.assertFalse(rr.is_manifest_gear_code("esh1_ring_01"))
        self.assertFalse(rr.is_manifest_gear_code(""))

        norm_eal = rr._normalize_plan_target(
            {
                "id": "eal-norm",
                "code": "eal3_helm_02",
                "hunt": "banshee",
                "set": "CounterSet",
                "gear": "Helmet",
                "must_tokens": ["生命值", "16"],
            },
            0,
        )
        self.assertEqual(norm_eal["hunt"], "manifest")

        with tempfile.TemporaryDirectory() as td:
            exp_eal = os.path.join(td, "exp_eal.json")
            eal_item = {
                "id": "eal-speed-ring",
                "code": "eal2_ring_05",
                "set": "SpeedSet",
                "gear": "Ring",
                "rank": "Epic",
                "level": 85,
                "enhance": 15,
                "main": {"type": "HealthPercent", "value": 60},
                "substats": [
                    {"type": "Speed", "value": 16, "rolls": 4},
                    {"type": "DefensePercent", "value": 12, "rolls": 2},
                    {"type": "EffectResistancePercent", "value": 15, "rolls": 2},
                    {"type": "EffectivenessPercent", "value": 8, "rolls": 1},
                ],
            }
            hunt_item = dict(eal_item, id="hunt-speed-ring", code="e7w_ring_01")
            with open(exp_eal, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [eal_item, hunt_item]}, f, ensure_ascii=False)
            plan_eal = rr.build_reforge_plan_from_export(exp_eal)
            by_id = {p["id"]: p for p in plan_eal}
            self.assertEqual(by_id["eal-speed-ring"]["hunt"], "manifest")
            self.assertEqual(by_id["hunt-speed-ring"]["hunt"], "wyvern")

    def test_slot_tab_blue_glow_detection_and_idempotent_switching(self) -> None:
        # 1) 纯像素验证：全未激活（Blue≈26）返回 None；单部位底部蓝光条 Blue≈225 返回对应部位
        rgb = [[(15, 20, 26) for _ in range(1280)] for _ in range(200)]
        self.assertIsNone(rr.detect_active_slot_tab(rgb))
        self.assertAlmostEqual(rr.slot_tab_blue_mean(rgb, 950), 26.0, places=1)

        # 点亮 Helmet (x=1005) 底部蓝光条 y=172..180, x-20..x+20 -> Blue=225
        for y in range(172, 181):
            for x in range(1005 - 20, 1005 + 21):
                rgb[y][x] = (30, 160, 225)
        self.assertAlmostEqual(rr.slot_tab_blue_mean(rgb, 1005), 225.0, places=1)
        self.assertEqual(rr.detect_active_slot_tab(rgb), "Helmet")

        # 边界阈值校验：85.0 判定未激活，86.0 判定激活
        rgb_edge = [[(10, 10, 25) for _ in range(1280)] for _ in range(200)]
        for y in range(172, 181):
            for x in range(1178 - 20, 1178 + 21):
                rgb_edge[y][x] = (10, 10, 85)
        self.assertIsNone(rr.detect_active_slot_tab(rgb_edge))
        for y in range(172, 181):
            for x in range(1178 - 20, 1178 + 21):
                rgb_edge[y][x] = (10, 10, 86)
        self.assertEqual(rr.detect_active_slot_tab(rgb_edge), "Ring")

        # 2) 状态机幂等切换：Weapon 已激活时不重复点 (950, 158)，避免 toggle 关闭部位过滤；换到 Helmet 才点 (1005, 158)
        t_wp1 = self._sample_target("rf-w1", "wyvern")
        t_wp2 = self._sample_target("rf-w2", "wyvern")
        t_wp2["must_tokens"] = ["速度套", "18"]
        t_wp2["substats"][0]["value"] = 15
        t_helm = self._sample_target("rf-h1", "wyvern")
        t_helm["gear"] = "Helmet"
        t_helm["main"] = "Health"
        t_helm["main_value"] = 2700
        t_helm["must_tokens"] = ["速度套", "生命值"]
        t_helm["substats"][0]["value"] = 13

        drv = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): [
                    _SAMPLE_WEAPON_CARD,
                    (
                        "Lv.85 -> Lv.90 速度套 攻击力 500 525 速度 15->18 暴击率 10% 12% "
                        "暴击伤害 14% 17% 攻击力 8% 9% 装备分数 88->98"
                    ),
                ],
                ("wyvern", "Helmet"): [
                    (
                        "Lv.85 -> Lv.90 速度套 生命值 2,700 2,835 速度 13->16 暴击率 10% 12% "
                        "暴击伤害 14% 17% 攻击力 8% 9% 装备分数 87->97"
                    ),
                ],
            },
            essence_by_hunt={"wyvern": 2000},
            gold=5000000,
            initial_active_slot="Weapon",
        )
        rep = rr.ReforgeStateMachine([t_wp1, t_wp2, t_helm], drv, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep["executed_count"], 3)
        slot_taps = [(xy, lbl) for xy, lbl in drv.taps if lbl.startswith("slot_tab:")]
        # Weapon 原本已激活 -> 前 2 件 Weapon 均 0 次点 slot_tab，仅切到 Helmet 时点击 1 次
        self.assertEqual(slot_taps, [(rr.REFORGE_COORDS["slot_tabs"]["Helmet"], "slot_tab:Helmet")])
        self.assertEqual(drv.active_slot, "Helmet")

    def test_precision_filter_sequence_substat_picker_and_batch_reset(self) -> None:
        # 1) 最具区分度副属性选择：速度>=5 选 Speed，否则按强化跳数/数值最高
        self.assertEqual(
            rr.select_discriminative_substat(
                {"substats": [{"type": "Speed", "value": 5, "rolls": 1}, {"type": "AttackPercent", "value": 28, "rolls": 4}]}
            ),
            "Speed",
        )
        self.assertEqual(
            rr.select_discriminative_substat(
                {
                    "substats": [
                        {"type": "Speed", "value": 4, "rolls": 1},
                        {"type": "EffectResistancePercent", "value": 25, "rolls": 4},
                        {"type": "HealthPercent", "value": 14, "rolls": 2},
                    ]
                }
            ),
            "EffectResistancePercent",
        )

        # 2) 验证完整内置精准筛选器点击序列与全批次结束重置（All + 按装备分数排序 (1055, 445)）
        target = {
            "id": "rf-filter-seq",
            "hunt": "banshee",
            "fallback_hunt": "manifest",
            "set": "CounterSet",
            "gear": "Ring",
            "main": "HealthPercent",
            "main_value": 60,
            "es_before": 87.0,
            "reforged_es": 98.0,
            "spd_before": 0,
            "reforged_spd": 0,
            "must_tokens": ["生命值", "25%"],
            "substats": [
                {"type": "EffectResistancePercent", "value": 25, "rolls": 4},
                {"type": "DefensePercent", "value": 12, "rolls": 2},
                {"type": "Health", "value": 180, "rolls": 1},
                {"type": "EffectivenessPercent", "value": 8, "rolls": 1},
            ],
        }
        card = (
            "Lv.85 -> Lv.90 生命值 60% 65% 效果抗性 25% 30% 防御力 12% 15% "
            "生命值 180 230 效果命中 8% 9% 装备分数 87->98"
        )
        drv = FakeReforgeDriver(
            cards_by_hunt_slot={("banshee", "Ring"): [card]},
            essence_by_hunt={"banshee": 1200},
            gold=3000000,
            require_selection_for_essence=True,
        )
        rep = rr.ReforgeStateMachine([target], drv, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep["executed_count"], 1)
        self.assertEqual(drv.swipes, [])

        # 校验精准筛选点击序列完全符合实机标定坐标
        filter_taps = [
            xy for xy, lbl in drv.taps if lbl.startswith(("filter_", "sort_by_"))
        ]
        expected_filter_seq = [
            (200, 300),
            (200, 300),
            (1197, 107),
            (630, 229),
            (719, 166),
            bf.SET_FILTER_COORDS["CounterSet"],
            (580, 183),
            (630, 322),
            (720, 384),
            bf.STAT_FILTER_COORDS["HealthPercent"],
            (580, 276),
            (630, 462),
            (720, 384),
            bf.STAT_FILTER_COORDS["EffectResistancePercent"],
            (580, 368),
            (1054, 310),
            (1197, 107),
        ]
        self.assertEqual(filter_taps, expected_filter_seq)

        # 校验全批次结束后重置筛选器回 All + 恢复按装备分数排序 (1055, 445)
        reset_taps = [xy for xy, lbl in drv.taps if lbl.startswith("reset_")]
        expected_reset_seq = [
            (200, 300),
            (200, 300),
            (1197, 107),
            (630, 229),
            (719, 166),
            (580, 183),
            (630, 322),
            (720, 384),
            (580, 276),
            (630, 462),
            (720, 384),
            (580, 368),
            (1055, 445),
            (1197, 107),
        ]
        self.assertEqual(reset_taps, expected_reset_seq)

    def test_page_guard_blocks_lobby_and_1800_daily_reset_checkin(self) -> None:
        # 1) 纯顶栏在页校验：必须同时含「钢铁工坊」与「重铸装备」
        self.assertEqual(rr.verify_reforge_page_header("钢铁工坊 重铸装备"), (True, []))
        ok_only_ws, miss_ws = rr.verify_reforge_page_header("钢铁工坊 制作装备")
        self.assertFalse(ok_only_ws)
        self.assertEqual(miss_ws, ["重铸装备"])
        ok_lobby, miss_lobby = rr.verify_reforge_page_header("大厅 每日签到 18:00 重置")
        self.assertFalse(ok_lobby)
        self.assertEqual(miss_lobby, ["钢铁工坊", "重铸装备"])

        # 2) 启动时已在签到弹窗/大厅 -> 立刻 Fail-Closed 熔断，严格 0 点击
        t1 = self._sample_target("rf-pg-1", "wyvern")
        drv_lobby = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1200},
            header_text="每日签到 领取奖励",
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_l:
            rr.ReforgeStateMachine([t1], drv_lobby, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_l.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(drv_lobby.taps, [])

        # 3) 批次中途遭遇 18:00 跨日重置弹签到切回大厅：第 1 件完成，第 2 件找装前立即熔断不盲点
        t2 = self._sample_target("rf-pg-2", "wyvern")
        t2["must_tokens"] = ["速度套", "18"]
        t2["substats"][0]["value"] = 15
        drv_reset = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): [
                    _SAMPLE_WEAPON_CARD,
                    (
                        "Lv.85 -> Lv.90 速度套 攻击力 500 525 速度 15->18 暴击率 10% 12% "
                        "暴击伤害 14% 17% 攻击力 8% 9% 装备分数 88->98"
                    ),
                ],
            },
            essence_by_hunt={"wyvern": 2000},
            gold=5000000,
            header_sequence=["钢铁工坊 重铸装备", "大厅 每日签到奖励"],
        )
        sm_reset = rr.ReforgeStateMachine([t1, t2], drv_reset, dry_run=False, poll_interval_s=0.0)
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_r:
            sm_reset.run()
        self.assertEqual(ctx_r.exception.code, "PAGE_GUARD_FAILED")
        self.assertEqual(len(sm_reset.executed), 1)
        self.assertEqual(sm_reset.executed[0]["id"], "rf-pg-1")
        self.assertFalse(any(lbl == "confirm:rf-pg-2" for _, lbl in drv_reset.taps))

    def test_confirm_popup_full_verification_strict_4of4_and_forbidden_words(self) -> None:
        target = self._sample_target("rf-full-chk", "wyvern")
        prev = rr.parse_reforge_preview(_SAMPLE_WEAPON_CARD)
        # 实机确认弹窗不含 85/90 图标角标 OCR，仅含 只能重铸1次 + 200 + 对应精髓全称 + 主属 + 4/4 副属 -> 必须放行
        valid_popup = (
            "重铸后的装备无法恢复 只能重铸1次 古龙心脏 200 速度套 "
            "攻击力 500 525 速度 14 17 暴击率 10% 12% 暴击伤害 14% 17% 攻击力 8% 9% 装备分数 86 96"
        )
        ok_res = rr.verify_confirm_popup(valid_popup, target, prev, hunt_used="wyvern")
        self.assertTrue(ok_res["ok"])
        self.assertTrue(ok_res["ok_cost"])
        self.assertTrue(ok_res["ok_essence_name"])
        self.assertEqual(ok_res["expected_essence"], "古龙心脏")
        self.assertEqual(len(ok_res["matched_substats"]), 4)
        self.assertEqual(ok_res["missing_substats"], [])

        # 0) 缺少 200 或精髓全称错配（如用显现之石代替古龙心脏）必拦截并点取消
        no_cost_popup = valid_popup.replace(" 200 ", " ")
        chk_nc = rr.verify_confirm_popup(no_cost_popup, target, prev, hunt_used="wyvern")
        self.assertFalse(chk_nc["ok"])
        self.assertFalse(chk_nc["ok_cost"])

        wrong_ess_popup = valid_popup.replace("古龙心脏", "显现之石")
        chk_we = rr.verify_confirm_popup(wrong_ess_popup, target, prev, hunt_used="wyvern")
        self.assertFalse(chk_we["ok"])
        self.assertFalse(chk_we["ok_essence_name"])
        drv_we = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1200},
            popup_override=wrong_ess_popup,
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_we:
            rr.ReforgeStateMachine([target], drv_we, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_we.exception.code, "CONFIRM_POPUP_MISMATCH")
        self.assertIn(rr.REFORGE_COORDS["cancel_btn"], [xy for xy, _ in drv_we.taps])
        self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_we.taps])

        # 1) 四大禁词（出售/萃取/删除/天空石）任一出现必拦截并点取消
        for bad_kw in ("出售", "萃取", "删除", "天空石"):
            bad_popup = f"{valid_popup} {bad_kw}"
            chk_bad = rr.verify_confirm_popup(bad_popup, target, prev, hunt_used="wyvern")
            self.assertFalse(chk_bad["ok"])
            self.assertIn(bad_kw, chk_bad["forbidden_hits"])
            drv_kw = FakeReforgeDriver(
                cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
                essence_by_hunt={"wyvern": 1200},
                popup_override=bad_popup,
            )
            with self.assertRaises(rr.ReforgeSafetyError) as ctx_kw:
                rr.ReforgeStateMachine([target], drv_kw, dry_run=False, poll_interval_s=0.0).run()
            self.assertEqual(ctx_kw.exception.code, "CONFIRM_POPUP_MISMATCH")
            self.assertIn(rr.REFORGE_COORDS["cancel_btn"], [xy for xy, _ in drv_kw.taps])
            self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_kw.taps])

        # 2) 主属性数值不符（500 -> 450）必拦截
        bad_main_popup = valid_popup.replace("攻击力 500 525", "攻击力 450 475")
        chk_main = rr.verify_confirm_popup(bad_main_popup, target, prev, hunt_used="wyvern")
        self.assertFalse(chk_main["ok"])
        self.assertFalse(chk_main["ok_main"])

        # 3) 仅命中 3/4 副属性（第 4 条攻击力 8% 改为 7%）严禁放宽，必拦截并点取消
        partial_3of4_popup = valid_popup.replace("攻击力 8% 9%", "攻击力 7% 8%")
        chk_3of4 = rr.verify_confirm_popup(partial_3of4_popup, target, prev, hunt_used="wyvern")
        self.assertFalse(chk_3of4["ok"])
        self.assertFalse(chk_3of4["ok_substats"])
        self.assertEqual(len(chk_3of4["matched_substats"]), 3)
        self.assertEqual(chk_3of4["missing_substats"], ["攻击力:8%"])
        drv_3of4 = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1200},
            popup_override=partial_3of4_popup,
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_34:
            rr.ReforgeStateMachine([target], drv_3of4, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_34.exception.code, "CONFIRM_POPUP_MISMATCH")
        self.assertIn(rr.REFORGE_COORDS["cancel_btn"], [xy for xy, _ in drv_3of4.taps])
        self.assertNotIn(rr.REFORGE_COORDS["confirm_btn"], [xy for xy, _ in drv_3of4.taps])

        # 4) 目标计划缺少 4 条副属性（仅 2 条）严禁放宽，必拒收
        incomplete_target = dict(target, substats=target["substats"][:2])
        chk_inc = rr.verify_confirm_popup(valid_popup, incomplete_target, prev, hunt_used="wyvern")
        self.assertFalse(chk_inc["ok"])
        self.assertFalse(chk_inc["ok_substats"])

        # 5) 弹窗检出非法等级跃迁（Lv.88->90）仍必拒收
        bad_lv_popup = f"道具等级 88 90 {valid_popup}"
        chk_lv = rr.verify_confirm_popup(bad_lv_popup, target, prev, hunt_used="wyvern")
        self.assertFalse(chk_lv["ok"])
        self.assertFalse(chk_lv["ok_level"])

    def test_hunt_tab_coords_code_routing_eus_exclusion_and_done_polling(self) -> None:
        # 1) 顶栏 y=110 实机标定顺位：otherworld=615(邪念碎片)，manifest=700(显现之石)
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["wyvern"], (190, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["golem"], (275, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["banshee"], (360, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["azimanak"], (445, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["caides"], (530, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["otherworld"], (615, 110))
        self.assertEqual(rr.REFORGE_COORDS["hunt_tabs"]["manifest"], (700, 110))
        self.assertEqual(rr.HUNT_ESSENCE_ZH["otherworld"], "邪念碎片")
        self.assertEqual(rr.HUNT_ESSENCE_ZH["manifest"], "显现之石")
        self.assertEqual(rr.HUNT_ESSENCE_ZH["caides"], "恶魔的证据")
        self.assertEqual(rr.HUNT_ESSENCE_ZH["wyvern"], "古龙心脏")

        # 2) route_hunt_by_code 全前缀确定性路由与 eus* 不可重铸过滤
        cases = (
            ("eus6w", "LifestealSet", None),
            ("eus6h", "LifestealSet", None),
            ("EUS85_ring", "SpeedSet", None),
            ("eal85w_01", "SpeedSet", "manifest"),
            ("ecp6a_02", "SpeedSet", "otherworld"),
            ("e7_item_chaos_01", "HealthSet", "otherworld"),
            ("ecw6w_01", "HealthSet", "wyvern"),
            ("edw6h_02", "HealthSet", "wyvern"),
            ("ecg6a_01", "SpeedSet", "golem"),
            ("edg6n_01", "SpeedSet", "golem"),
            ("ecb6r_01", "SpeedSet", "banshee"),
            ("edb6b_01", "SpeedSet", "banshee"),
            ("ecq6w_01", "SpeedSet", "azimanak"),
            ("edq6h_01", "SpeedSet", "azimanak"),
            ("ecd6a_01", "SpeedSet", "caides"),
            ("edd6r_01", "SpeedSet", "caides"),
            ("unknown_code", "PenetrationSet", "caides"),
        )
        for code, sn, expected in cases:
            self.assertEqual(rr.route_hunt_by_code(code, sn), expected, f"code={code}")

        # eus* 特殊装进入 _normalize_plan_target 必抛 NON_REFORGEABLE_ITEM，从 export 自动排除
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_eus:
            rr._normalize_plan_target(
                {"id": "abyss-85", "code": "eus6w", "set": "LifestealSet", "gear": "Weapon", "must_tokens": ["攻击力", "16"]},
                0,
            )
        self.assertEqual(ctx_eus.exception.code, "NON_REFORGEABLE_ITEM")

        with tempfile.TemporaryDirectory() as td:
            exp_p = os.path.join(td, "exp_codes.json")
            base_subs = [
                {"type": "Speed", "value": 16, "rolls": 4},
                {"type": "CriticalHitChancePercent", "value": 10, "rolls": 2},
                {"type": "CriticalHitDamagePercent", "value": 14, "rolls": 2},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
            ]
            items = [
                {
                    "id": "abyss-eus", "code": "eus6w", "set": "LifestealSet", "gear": "Weapon",
                    "rank": "Epic", "level": 85, "enhance": 15, "main": {"type": "Attack", "value": 500},
                    "substats": base_subs,
                },
                {
                    "id": "conv-eal85", "code": "eal85w_09", "set": "SpeedSet", "gear": "Weapon",
                    "rank": "Epic", "level": 85, "enhance": 15, "main": {"type": "Attack", "value": 500},
                    "substats": base_subs,
                },
                {
                    "id": "ow-ecp6", "code": "ecp6h_03", "set": "ReversalSet", "gear": "Helmet",
                    "rank": "Epic", "level": 85, "enhance": 15, "main": {"type": "Health", "value": 2700},
                    "substats": base_subs,
                },
                {
                    "id": "caides-edd6", "code": "edd6r_04", "set": "PenetrationSet", "gear": "Ring",
                    "rank": "Epic", "level": 85, "enhance": 15, "main": {"type": "AttackPercent", "value": 60},
                    "substats": base_subs,
                },
            ]
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": items}, f, ensure_ascii=False)
            plan = rr.build_reforge_plan_from_export(exp_p)
            by_id = {p["id"]: p for p in plan}
            self.assertNotIn("abyss-eus", by_id)
            self.assertEqual(by_id["conv-eal85"]["hunt"], "manifest")
            self.assertEqual(by_id["ow-ecp6"]["hunt"], "otherworld")
            self.assertEqual(by_id["caides-edd6"]["hunt"], "caides")

        # 3) 预览页强校验：仅 3/4 副属性命中的干扰卡在预览阶段即被拒，0 次点击重铸按钮
        target = self._sample_target("rf-prev-4of4", "wyvern")
        decoy_3of4 = _SAMPLE_WEAPON_CARD.replace("攻击力 8% 9%", "攻击力 7% 8%")
        drv_prev = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [decoy_3of4], ("manifest", "Weapon"): []},
            essence_by_hunt={"wyvern": 1200, "manifest": 1200},
        )
        rep_prev = rr.ReforgeStateMachine([target], drv_prev, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(rep_prev["executed_count"], 0)
        self.assertNotIn(rr.REFORGE_COORDS["reforge_btn"], [xy for xy, _ in drv_prev.taps])

        # 4) 完成页动态轮询（默认 6 次、间隔 0.65s）：第 5 次才出现「完成重铸」仍平滑成功，6 次全空抛 DONE_TIMEOUT
        self.assertEqual(rr.DEFAULT_DONE_MAX_POLLS, 6)
        self.assertAlmostEqual(rr.DEFAULT_DONE_POLL_INTERVAL_S, 0.65, places=2)
        sleeps: list[float] = []
        drv_slow = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1200},
            gold=3000000,
            done_sequence=["", "", "", "", "完成重铸 装备已强化"],
        )
        rep_slow = rr.ReforgeStateMachine(
            [target], drv_slow, dry_run=False, sleep_fn=sleeps.append,
        ).run()
        self.assertEqual(rep_slow["executed_count"], 1)
        self.assertEqual(rep_slow["executed"][0]["done_polls"], 5)
        self.assertEqual(sleeps, [0.65, 0.65, 0.65, 0.65])

        drv_timeout = FakeReforgeDriver(
            cards_by_hunt_slot={("wyvern", "Weapon"): [_SAMPLE_WEAPON_CARD]},
            essence_by_hunt={"wyvern": 1200},
            done_sequence=["", "", "", "", "", ""],
        )
        with self.assertRaises(rr.ReforgeSafetyError) as ctx_to:
            rr.ReforgeStateMachine([target], drv_timeout, dry_run=False, poll_interval_s=0.0).run()
        self.assertEqual(ctx_to.exception.code, "DONE_TIMEOUT")

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("reforge_runner.py", "test_reforge_runner.py"):
            path = os.path.join(SCRIPT_DIR, fname)
            with open(path, encoding="utf-8") as f:
                src = f.read()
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
                self.assertIsNone(re.search(r"[A-Za-z]:\\Users\\|/Users/[A-Za-z0-9_.-]+/", src))


if __name__ == "__main__":
    unittest.main()
