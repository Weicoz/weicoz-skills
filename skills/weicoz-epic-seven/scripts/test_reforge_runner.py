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
    ) -> None:
        self.cards_by_hunt_slot = cards_by_hunt_slot
        self.essence_by_hunt = dict(essence_by_hunt)
        self.gold = gold
        self.popup_override = popup_override
        self.done_text = done_text
        self.gold_delta = gold_delta
        self.essence_delta = essence_delta
        self.essence_text_override = dict(essence_text_override or {})
        self.current_hunt = "wyvern"
        self.current_slot = "Weapon"
        self.current_grid_idx = 0
        self.stage = "idle"
        self.taps: list[tuple[tuple[int, int], str]] = []
        self._hunt_by_xy = {xy: k for k, xy in rr.REFORGE_COORDS["hunt_tabs"].items()}
        self._slot_by_xy = {xy: k for k, xy in rr.REFORGE_COORDS["slot_tabs"].items()}
        self._grid_xys = [
            (gx, gy) for gy in rr.REFORGE_COORDS["grid_ys"] for gx in rr.REFORGE_COORDS["grid_xs"]
        ]

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_reforge.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in self._hunt_by_xy:
            self.current_hunt = self._hunt_by_xy[xy]
            self.current_grid_idx = 0
            return
        if xy in self._slot_by_xy:
            self.current_slot = self._slot_by_xy[xy]
            self.current_grid_idx = 0
            return
        if xy in self._grid_xys:
            self.current_grid_idx = self._grid_xys.index(xy)
            return
        if xy == rr.REFORGE_COORDS["reforge_btn"]:
            self.stage = "confirm"
            return
        if xy == rr.REFORGE_COORDS["confirm_btn"]:
            self.stage = "done"
            self.gold -= self.gold_delta
            self.essence_by_hunt[self.current_hunt] = self.essence_by_hunt.get(self.current_hunt, 0) - self.essence_delta
            return
        if xy in (rr.REFORGE_COORDS["cancel_btn"], rr.REFORGE_COORDS["done_dismiss"]):
            self.stage = "idle"
            return

    def read_preview_text(self) -> str:
        cards = self.cards_by_hunt_slot.get((self.current_hunt, self.current_slot), [])
        if 0 <= self.current_grid_idx < len(cards):
            return cards[self.current_grid_idx]
        return ""

    def read_essence_text(self) -> str:
        if self.current_hunt in self.essence_text_override:
            return self.essence_text_override[self.current_hunt]
        return f"{self.essence_by_hunt.get(self.current_hunt, 0)} / 200"

    def read_gold_text(self) -> str:
        return f"{self.gold:,}"

    def read_popup_text(self) -> str:
        if self.stage == "confirm":
            if self.popup_override is not None:
                return self.popup_override
            return f"只能重铸1次 {self.read_preview_text()}"
        if self.stage == "done":
            return self.done_text
        return ""


class TestReforgeRunner(unittest.TestCase):
    def _sample_target(self, tid: str = "rf-1", hunt: str = "wyvern") -> dict[str, Any]:
        return {
            "id": tid,
            "hunt": hunt,
            "fallback_hunt": "manifest",
            "set": "SpeedSet",
            "gear": "Weapon",
            "main": "Attack",
            "es_before": 86.0,
            "reforged_es": 96.0,
            "spd_before": 14,
            "reforged_spd": 17,
            "must_tokens": ["速度套", "攻击力"],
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
        preview_t1 = "Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"
        drv = FakeReforgeDriver(
            cards_by_hunt_slot={
                ("wyvern", "Weapon"): ["Lv.85 -> Lv.90 暴击套 装备分数 72->80 速度 6->7"],
                ("manifest", "Weapon"): [preview_t1],
                ("caides", "Weapon"): ["Lv.85 -> Lv.90 穿透套 攻击力 装备分数 85->95 速度 12->15"],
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
            cards_by_hunt_slot={("wyvern", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"]},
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
            cards_by_hunt_slot={("wyvern", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"]},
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
            cards_by_hunt_slot={("wyvern", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"]},
            essence_by_hunt={"wyvern": 1000},
            popup_override="只能重铸1次 速度套 攻击力 装备分数 960 速度 170",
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
                ("manifest", "Weapon"): ["Lv.85 -> Lv.90 速度套 攻击力 装备分数 86->96 速度 14->17"],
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
            "重铸后的装备无法恢复 只能重铸1次 道具等级 85 90 生命值 2,700 2,835 "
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
