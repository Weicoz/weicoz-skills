#!/usr/bin/env python3
"""batch_selector.py 单元测试：离线选装规划、五元组核验、误触自动反选与 CLI 绑定。"""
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

import batch_enhancer as be
import batch_selector as bs
import e7_cli


class FakeBatchSelectorDriver:
    """确定性实机选装模拟驱动：记录每格点击次数以校验不匹配自动反选。"""

    def __init__(self, cell_details: dict[tuple[int, int], str]) -> None:
        self.cell_details = dict(cell_details)
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.selected_cells: set[tuple[int, int]] = set()
        self._last_xy: tuple[int, int] | None = None

    def verify_environment(self) -> None:
        return None

    def refresh_frame(self) -> str:
        return "fake_select.png"

    def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
        self.taps.append((xy, label))
        if xy in self.cell_details:
            self._last_xy = xy
            if xy in self.selected_cells:
                self.selected_cells.remove(xy)
            else:
                self.selected_cells.add(xy)

    def read_detail_card_text(self) -> str:
        if self._last_xy is None:
            return ""
        return self.cell_details.get(self._last_xy, "")


class TestBatchSelector(unittest.TestCase):
    def _build_export(self, path: str) -> None:
        items = [
            # 1) Lv88 +0 5速神胚（最高优）
            {
                "id": "lv88-5spd",
                "set": "DestructionSet",
                "gear": "Boots",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Speed", "value": 9},
                "substats": [
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "HealthPercent", "value": 8, "rolls": 1},
                ],
            },
            # 2) Lv85 +0 4速赌速胚（背包）
            {
                "id": "lv85-4spd",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 4, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 3) Rare 蓝装（必须排除）
            {
                "id": "rare-skip",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Rare",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 4, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 4) 已穿戴装备（必须排除）
            {
                "id": "equipped-skip",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": 6,
                "storage": False,
                "ingameEquippedId": "hero-1",
                "main": {"type": "Attack", "value": 200},
                "substats": [
                    {"type": "Speed", "value": 12, "rolls": 3},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
            # 5) 保管箱内高优件（location=bag 排除，location=vault/all 包含）
            {
                "id": "vault-gem",
                "set": "PenetrationSet",
                "gear": "Helmet",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": True,
                "main": {"type": "Health", "value": 540},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                ],
            },
        ]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"heroes": [{"id": "hero-1", "name": "TestHero"}], "items": items}, f, ensure_ascii=False)

    def test_offline_selection_priority_and_registry_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            bag_plan = bs.select_batch_candidates(exp, location="bag", limit=16)
            ids = [c["id"] for c in bag_plan["cards"]]
            self.assertEqual(ids, ["lv88-5spd", "lv85-4spd"])
            for card in bag_plan["cards"]:
                be.normalize_registry_entry(card)

            all_plan = bs.select_batch_candidates(exp, location="all", limit=16)
            all_ids = [c["id"] for c in all_plan["cards"]]
            self.assertEqual(all_ids[0], "vault-gem")
            self.assertNotIn("rare-skip", all_ids)
            self.assertNotIn("equipped-skip", all_ids)

            spd_only = bs.select_batch_candidates(exp, location="bag", sets="速度套")
            self.assertEqual([c["id"] for c in spd_only["cards"]], ["lv85-4spd"])

    def test_quintuple_match_and_execute_deselect_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            plan = bs.select_batch_candidates(exp, location="bag", sets="速度套")
            target = plan["cards"][0]

            good_detail = "Lv.85 速度套装 武器 攻击力 100 速度 4 暴击率 5% 暴击伤害 7% 攻击力 8%"
            bad_detail = "Lv.85 生命套装 铠甲 防御力 180 效果抗性 8% 生命值 6% 防御力 7% 效果命中 5%"
            ok, reasons = bs.verify_quintuple_match(target, good_detail)
            self.assertTrue(ok, reasons)
            bad_ok, bad_reasons = bs.verify_quintuple_match(target, bad_detail)
            self.assertFalse(bad_ok)
            self.assertGreaterEqual(len(bad_reasons), 3)

            c0, c1 = (189, 196), (360, 196)
            drv = FakeBatchSelectorDriver({c0: bad_detail, c1: good_detail})
            out_reg = os.path.join(td, "selected_reg.json")
            audit_json = os.path.join(td, "sel_audit.json")
            sm = bs.BatchSelectorStateMachine(
                plan,
                drv,
                dry_run=False,
                enter_batch=True,
                out_registry=out_reg,
                wave_label="sel-w1",
                audit_log=audit_json,
                grid_cells=[c0, c1],
            )
            rep = sm.run()
            self.assertEqual(rep["status"], "completed")
            self.assertEqual(rep["selected_count"], 1)
            self.assertEqual(rep["rejected_count"], 1)
            # 错装 c0 被立刻点第二次取消勾选，最终只有 c1 处于选中态
            self.assertEqual(drv.selected_cells, {c1})
            self.assertIn(bs.BATCH_SELECT_COORDS["enter_batch_btn"], [xy for xy, _ in drv.taps])
            loaded = be.load_registry(out_reg)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["slot"], 0)
            self.assertTrue(os.path.isfile(audit_json))

    def test_dry_run_zero_taps_and_cli_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)
            out_reg = os.path.join(td, "dry_reg.json")
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [
                    sys.executable, cli_path, "select-batch",
                    "--export", exp, "--location", "bag",
                    "--out-registry", out_reg, "--dry-run", "--json-out",
                ],
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["selected_count"], 2)
            self.assertTrue(os.path.isfile(out_reg))
            self.assertEqual(len(be.load_registry(out_reg)), 2)

        ns = e7_cli.build_parser().parse_args([
            "select-batch", "--export", "x.json", "--mode", "godroll", "--limit", "8", "--dry-run",
        ])
        self.assertEqual(ns.cmd, "select-batch")
        self.assertEqual(ns.mode, "godroll")
        self.assertEqual(ns.limit, 8)
        self.assertFalse(ns.use_filter)
        self.assertEqual(ns.sort_by, "obtained")

        ns_ext = e7_cli.build_parser().parse_args([
            "select-batch", "--export", "x.json",
            "--ids", "a,b", "--ids-file", "ids.txt",
            "--use-filter", "--sort-by", "score", "--enter-batch", "--dry-run",
        ])
        self.assertEqual(ns_ext.ids, "a,b")
        self.assertEqual(ns_ext.ids_file, "ids.txt")
        self.assertTrue(ns_ext.use_filter)
        self.assertEqual(ns_ext.sort_by, "score")
        self.assertTrue(ns_ext.enter_batch)

    def test_explicit_ids_and_ids_file_selection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            self._build_export(exp)

            # 1) --ids 精确按输入顺序入池
            plan_ids = bs.select_batch_candidates(exp, ids="lv85-4spd,lv88-5spd")
            self.assertEqual([c["id"] for c in plan_ids["cards"]], ["lv85-4spd", "lv88-5spd"])
            self.assertEqual(plan_ids["mode"], "ids")

            # 2) --ids-file 支持文本注释行与 JSON 格式
            txt_file = os.path.join(td, "ids.txt")
            with open(txt_file, "w", encoding="utf-8") as f:
                f.write("# 注释行\nlv88-5spd\nlv85-4spd # 尾注\n")
            plan_txt = bs.select_batch_candidates(exp, ids_file=txt_file)
            self.assertEqual([c["id"] for c in plan_txt["cards"]], ["lv88-5spd", "lv85-4spd"])

            json_file = os.path.join(td, "ids.json")
            with open(json_file, "w", encoding="utf-8") as f:
                json.dump({"cards": [{"id": "lv85-4spd"}]}, f)
            plan_json = bs.select_batch_candidates(exp, ids_file=json_file)
            self.assertEqual([c["id"] for c in plan_json["cards"]], ["lv85-4spd"])

            # 3) 缺失 ID、已穿戴、Rare 蓝装一律 Fail-Closed
            with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_miss:
                bs.select_batch_candidates(exp, ids="not-exist-id")
            self.assertEqual(ctx_miss.exception.code, "IDS_NOT_FOUND")

            with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_eq:
                bs.select_batch_candidates(exp, ids="equipped-skip")
            self.assertEqual(ctx_eq.exception.code, "CONFIG_ERROR")

            with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_rare:
                bs.select_batch_candidates(exp, ids="rare-skip")
            self.assertEqual(ctx_rare.exception.code, "CONFIG_ERROR")

    def test_cross_filter_plan_zero_checkboxes_paired_panels_and_coords(self) -> None:
        # 校验 Origin 8.8 顶部 7 部位页签与排序/按钮精确坐标
        self.assertEqual(bs.BATCH_SELECT_COORDS["slot_tabs"], {
            "All": (181, 118),
            "Weapon": (260, 116),
            "Helmet": (339, 118),
            "Armor": (421, 116),
            "Necklace": (499, 116),
            "Ring": (577, 120),
            "Boots": (655, 117),
        })
        self.assertEqual(bs.BATCH_SELECT_COORDS["sort_by"], {
            "obtained": (747, 220),
            "score": (767, 444),
        })
        self.assertEqual(bs.BATCH_SELECT_COORDS["clear_btn"], (941, 673))
        self.assertEqual(bs.BATCH_SELECT_COORDS["enter_batch_btn"], (1114, 672))
        self.assertEqual(bs.BATCH_SELECT_COORDS["enter_batch_btn_roi"], (1035, 650, 1210, 695))
        self.assertNotIn("hide_equipped", bs.BATCH_SELECT_COORDS)
        self.assertNotIn("hide_max", bs.BATCH_SELECT_COORDS)

        target = {
            "id": "imm-armor",
            "set": "ImmunitySet",
            "gear": "Armor",
            "main": {"type": "Defense", "value": 300},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "DefensePercent", "value": 7, "rolls": 1},
            ],
        }
        forbidden_xys = {(308, 624), (308, 670), (384, 624), (392, 670), (371, 421)}
        for sort_mode, expected_sort_xy in (("obtained", (747, 220)), ("score", (767, 444))):
            steps = bs.build_select_filter_plan(target, sort_by=sort_mode)
            labels = [s["label"] for s in steps]
            xys = [tuple(s["xy"]) for s in steps]
            self.assertEqual(xys[0], (421, 116))
            self.assertIn(f"sort:{sort_mode}", labels)
            self.assertIn(expected_sort_xy, xys)
            self.assertIn((609, 218), xys)
            # 严禁点击不存在的复选框或主能力值面板
            self.assertEqual(forbidden_xys.intersection(xys), set())
            # 套装与副能力值子面板必须严格配对收起
            self.assertEqual(labels.count("open_set_panel"), 1)
            self.assertEqual(labels.count("close_set_panel"), 1)
            self.assertLess(labels.index("close_set_panel"), labels.index("open_sub_panel"))
            self.assertEqual(labels.count("open_sub_panel"), 1)
            self.assertEqual(labels.count("close_sub_panel"), 1)
            self.assertEqual(steps[0]["action"], "tap")
            self.assertEqual(steps[1]["action"], "ensure_filter_open")
            self.assertEqual(steps[-1]["action"], "ensure_filter_closed")

        reset_steps = bs.build_select_filter_reset_plan()
        reset_labels = [s["label"] for s in reset_steps]
        self.assertEqual(reset_steps[0]["xy"], (181, 118))
        self.assertEqual(reset_labels.count("reset_open_set_panel"), 1)
        self.assertEqual(reset_labels.count("reset_close_set_panel"), 1)
        self.assertEqual(reset_labels.count("reset_open_sub_panel"), 1)
        self.assertEqual(reset_labels.count("reset_close_sub_panel"), 1)
        self.assertEqual(forbidden_xys.intersection(tuple(s["xy"]) for s in reset_steps), set())

    def test_monotonic_count_guard_and_filter_popup_idempotency(self) -> None:
        class CountGuardedDriver:
            def __init__(self, cell_map: dict[tuple[int, int], str], preselected: set[tuple[int, int]]) -> None:
                self.cell_map = dict(cell_map)
                self.selected = set(preselected)
                self.popup_open = False
                self.taps: list[tuple[tuple[int, int], str]] = []
                self._last_xy: tuple[int, int] | None = None

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "guarded.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy == bs.BATCH_SELECT_COORDS["filter_btn"]:
                    self.popup_open = not self.popup_open
                elif xy in self.cell_map:
                    self._last_xy = xy
                    if xy in self.selected:
                        self.selected.remove(xy)
                    else:
                        self.selected.add(xy)

            def read_filter_popup_text(self) -> str:
                return "显示内容 排序 套装" if self.popup_open else "背包 装备"

            def read_enter_batch_btn_text(self) -> str:
                return f"批量强化 ({len(self.selected)})"

            def read_detail_card_text(self) -> str:
                return self.cell_map.get(self._last_xy, "") if self._last_xy else ""

        c0, c1, c2 = (189, 196), (360, 196), (531, 196)
        target_new = {
            "slot": 0,
            "id": "new-spd-wpn",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 500},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        }
        already_picked_detail = "Lv.85 速度套装 武器 攻击力 100 速度 3 攻击力 6% 暴击率 4% 暴击伤害 5%"
        # 实屏 +0 攻击力显示 100，对比 Fribbels 投影值 500 也必须精准通过
        target_detail = "Lv.85 速度套装 武器 攻击力 100 速度 4 攻击力 8% 暴击率 5% 暴击伤害 7% 装备分数 30 暴击率 +12%"
        drv = CountGuardedDriver({c0: already_picked_detail, c1: target_detail, c2: already_picked_detail}, {c0, c2})
        # 模拟初始筛选弹窗意外处于展开态，验证 open_filter 幂等不重复点击关掉它
        drv.popup_open = True
        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target_new]}
        sm = bs.BatchSelectorStateMachine(
            plan,
            drv,
            dry_run=False,
            use_filter=True,
            sort_by="score",
            grid_cells=[c0, c1],
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["selected_count"], 1)
        # c0 原本已选，探测误反选(2->1)后被立刻补点恢复(1->2)，c1 命中新选(2->3)，最终三格全在选中态
        self.assertEqual(drv.selected, {c0, c1, c2})
        labels = [lbl for _, lbl in drv.taps]
        self.assertIn("reselect_already_picked:0", labels)
        # 初始已打开弹窗 -> 第一个 open_filter 应跳过点击；结束复位后弹窗保持关闭
        self.assertNotIn("open_filter", labels)
        self.assertFalse(drv.popup_open)
        self.assertIn("reset_slot_all", labels)

    def test_align_registry_to_batch_screen_reorder_and_fail_closed(self) -> None:
        # 模拟 Wave 1 选装顺序 [A, B, C, D] 进入批量强化 4x4 后被游戏重排为槽位 [2, 0, 3, 1]
        def mk_card(cid: str, slot: int, spd: int, atk: int, enh: int = 0) -> dict[str, Any]:
            return be.normalize_registry_entry({
                "slot": slot,
                "id": cid,
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 85,
                "enhance": enh,
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": spd, "rolls": 1},
                    {"type": "AttackPercent", "value": atk, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                ],
            })

        c_a = mk_card("card-6", 0, 4, 8, enh=0)
        c_b = mk_card("card-7", 1, 5, 7, enh=0)
        c_c = mk_card("card-8", 2, 3, 8, enh=3)
        c_d = mk_card("card-9", 3, 4, 6, enh=0)
        selected = [c_a, c_b, c_c, c_d]

        observed = [
            {
                "slot": 0,
                "enhance": 3,
                "substats": [
                    {"type": "Speed", "value": 3},
                    {"type": "AttackPercent", "value": 8},
                    {"type": "CriticalHitChancePercent", "value": 5},
                    {"type": "CriticalHitDamagePercent", "value": 7},
                ],
            },
            {
                "slot": 1,
                "enhance": 0,
                "substats": [
                    {"type": "Speed", "value": 5},
                    {"type": "AttackPercent", "value": 7},
                    {"type": "CriticalHitChancePercent", "value": 5},
                    {"type": "CriticalHitDamagePercent", "value": 7},
                ],
            },
            {
                "slot": 2,
                "enhance": 0,
                "substats": [
                    {"type": "Speed", "value": 4},
                    {"type": "AttackPercent", "value": 6},
                    {"type": "CriticalHitChancePercent", "value": 5},
                    {"type": "CriticalHitDamagePercent", "value": 7},
                ],
            },
            {
                "slot": 3,
                "enhance": 0,
                "substats": [
                    {"type": "Speed", "value": 4},
                    {"type": "AttackPercent", "value": 8},
                    {"type": "CriticalHitChancePercent", "value": 5},
                    {"type": "CriticalHitDamagePercent", "value": 7},
                ],
            },
        ]
        aligned = bs.align_registry_to_batch_screen(selected, observed)
        self.assertEqual([(c["slot"], c["id"]) for c in aligned], [
            (0, "card-8"),
            (1, "card-7"),
            (2, "card-9"),
            (3, "card-6"),
        ])

        # 重复副词条与同强化歧义 -> Fail-Closed SLOT_ALIGN_CONFLICT
        dup_a = mk_card("dup-1", 0, 4, 8, enh=0)
        dup_b = mk_card("dup-2", 1, 4, 8, enh=0)
        obs_dup = [
            {"slot": 0, "enhance": 0, "substats": dup_a["substats"]},
            {"slot": 1, "enhance": 0, "substats": dup_b["substats"]},
        ]
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_dup:
            bs.align_registry_to_batch_screen([dup_a, dup_b], obs_dup)
        self.assertEqual(ctx_dup.exception.code, "SLOT_ALIGN_CONFLICT")

        # 缺失/数量不一致 -> Fail-Closed SLOT_ALIGN_CONFLICT
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_len:
            bs.align_registry_to_batch_screen([c_a, c_b], [observed[0]])
        self.assertEqual(ctx_len.exception.code, "SLOT_ALIGN_CONFLICT")

        # 端到端验证：--enter-batch 时自动对齐槽位再写出 out_registry
        with tempfile.TemporaryDirectory() as td:
            out_reg = os.path.join(td, "aligned_reg.json")
            c0, c1 = (189, 196), (360, 196)
            d_a = "Lv.85 速度套装 武器 攻击力 100 速度 4 攻击力 8% 暴击率 5% 暴击伤害 7%"
            d_b = "Lv.85 速度套装 武器 攻击力 100 速度 5 攻击力 7% 暴击率 5% 暴击伤害 7%"

            class AlignFakeDriver(FakeBatchSelectorDriver):
                def read_batch_screen_cards(self, expected_count: int) -> list[dict[str, Any]]:
                    self.assert_count = expected_count
                    # 实屏把 c_b 排到 slot 0、c_a 排到 slot 1
                    return [
                        {"slot": 0, "enhance": 0, "substats": c_b["substats"]},
                        {"slot": 1, "enhance": 0, "substats": c_a["substats"]},
                    ]

            drv = AlignFakeDriver({c0: d_a, c1: d_b})
            sm = bs.BatchSelectorStateMachine(
                {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [c_a, c_b]},
                drv,
                dry_run=False,
                enter_batch=True,
                out_registry=out_reg,
                grid_cells=[c0, c1],
            )
            rep = sm.run()
            self.assertTrue(rep["slot_aligned"])
            loaded = be.load_registry(out_reg)
            self.assertEqual([(c["slot"], c["id"]) for c in loaded], [(0, "card-7"), (1, "card-6")])

    def test_audit_regressions_p0_2_p1_3_p1_4_p2_1(self) -> None:
        # P0-2: 审查复现假阳性用例（+0 目标遇 +12/14/15%/17%/跨行攻击力+8% 错装）必须拒绝
        target_p0 = {
            "set": "SpeedSet",
            "gear": "Weapon",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 100},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        }
        wrong_ocr = "Lv.85 +12 速度套装 武器 攻击力 500 速度 14 生命值 8% 暴击率 15% 暴击伤害 17%"
        ok_bad, reasons_bad = bs.verify_quintuple_match(target_p0, wrong_ocr)
        self.assertFalse(ok_bad)
        self.assertTrue(any("强化等级冲突" in r for r in reasons_bad), reasons_bad)
        self.assertTrue(any("副词条不完全匹配" in r for r in reasons_bad), reasons_bad)

        # 多行真实 OCR 正反用例
        good_multiline = "Lv.85\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        ok_good, reasons_good = bs.verify_quintuple_match(target_p0, good_multiline)
        self.assertTrue(ok_good, reasons_good)
        lv850_ocr = "Lv.850\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        self.assertFalse(bs.verify_quintuple_match(target_p0, lv850_ocr)[0])
        max_ocr = "Lv.85 最大强化\n速度套装 武器\n攻击力 100\n速度 4\n攻击力 8%\n暴击率 5%\n暴击伤害 7%"
        self.assertFalse(bs.verify_quintuple_match(target_p0, max_ocr)[0])

        # P1-3: heroes 为空时仍须独立校验 ingameEquippedId 与 equippedByName 排除已穿戴装
        with tempfile.TemporaryDirectory() as td:
            exp_p = os.path.join(td, "no_heroes.json")
            item_eq = {
                "id": "eq-1",
                "set": "SpeedSet",
                "gear": "Weapon",
                "rank": "Epic",
                "level": 88,
                "enhance": 0,
                "storage": False,
                "ingameEquippedId": "hero-999",
                "main": {"type": "Attack", "value": 100},
                "substats": [
                    {"type": "Speed", "value": 5, "rolls": 1},
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                ],
            }
            with open(exp_p, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": [item_eq]}, f)
            plan_empty = bs.select_batch_candidates(exp_p, location="bag")
            self.assertEqual(plan_empty["selected_count"], 0)

            # P2-1: 连续两格返回完全相同残留详情卡（空槽位）-> 第二格直接跳过不误选不双击
            c0, c1 = (189, 196), (360, 196)
            drv_stale = FakeBatchSelectorDriver({c0: good_multiline, c1: good_multiline})
            plan_two = {"account_stage": "mid_late", "location": "bag", "mode": "all", "cards": [
                {**target_p0, "slot": 0, "id": "a", "rank": "Epic"},
                {**target_p0, "slot": 1, "id": "b", "rank": "Epic"},
            ]}
            rep_stale = bs.BatchSelectorStateMachine(
                plan_two, drv_stale, dry_run=False, grid_cells=[c0, c1],
            ).run()
            self.assertEqual(rep_stale["selected_count"], 1)
            self.assertEqual(rep_stale["rejected_count"], 1)
            self.assertEqual(drv_stale.selected_cells, {c0, c1})
            c1_taps = [lbl for xy, lbl in drv_stale.taps if xy == c1]
            self.assertEqual(len(c1_taps), 1)

            # P1-4: CLI 前置熔断保底落盘 aborted 审计报告
            ab_log = os.path.join(td, "sel_pre_abort.json")
            cli_path = os.path.join(SCRIPT_DIR, "e7_cli.py")
            proc = subprocess.run(
                [sys.executable, cli_path, "select-batch", "--export", exp_p, "--limit", "99", "--audit-log", ab_log, "--dry-run"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 2)
            self.assertTrue(os.path.isfile(ab_log))
            with open(ab_log, encoding="utf-8") as f:
                ab_data = json.load(f)
            self.assertEqual(ab_data["status"], "aborted")
            self.assertEqual(ab_data["error"]["code"], "CONFIG_ERROR")

    def test_code_quality_and_hygiene(self) -> None:
        for fname in ("batch_selector.py", "test_batch_selector.py"):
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
