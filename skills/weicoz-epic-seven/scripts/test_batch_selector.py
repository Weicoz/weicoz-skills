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
        # P0-2: 排序仅在整批开始前切换一次（先点另一项再点目标项保降序，每次点排序后守卫弹窗）
        for sort_mode, prime_xy, target_xy in (
            ("obtained", (767, 444), (747, 220)),
            ("score", (747, 220), (767, 444)),
        ):
            init_steps = bs.build_batch_sort_init_plan(sort_mode)
            init_labels = [s["label"] for s in init_steps]
            init_xys = [tuple(s["xy"]) for s in init_steps]
            self.assertIn(prime_xy, init_xys)
            self.assertIn(target_xy, init_xys)
            self.assertLess(init_xys.index(prime_xy), init_xys.index(target_xy))
            self.assertIn((609, 218), init_xys)
            self.assertEqual(init_steps[0]["action"], "ensure_filter_open")
            self.assertEqual(init_steps[3]["action"], "ensure_filter_open")
            self.assertEqual(init_steps[-1]["action"], "ensure_filter_closed")
            self.assertEqual(forbidden_xys.intersection(init_xys), set())
            self.assertIn(f"sort:{sort_mode}", init_labels)

            # 单件筛选计划严禁包含任何 sort: 点击，且等待时间优化到 0.18..0.25s
            steps = bs.build_select_filter_plan(target, sort_by=sort_mode)
            labels = [s["label"] for s in steps]
            xys = [tuple(s["xy"]) for s in steps]
            self.assertEqual(xys[0], (421, 116))
            self.assertFalse(any(lbl.startswith("sort") for lbl in labels), labels)
            self.assertTrue(all(0.18 <= s["wait_s"] <= 0.25 for s in steps))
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
        sort_xys = set(bs.BATCH_SELECT_COORDS["sort_by"].values())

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
                elif xy in sort_xys:
                    # 实机规律：点击排序按钮会自动收起筛选弹窗
                    self.popup_open = False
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
        already_picked_detail = "Lv.85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 3 | 攻击力 | 6% | 暴击率 | 4% | 暴击伤害 | 5%"
        # 实屏 fast_ocr 管道串 + +0 攻击力 100 对比 Fribbels 500 + 底部套装说明 +12% 必须精准通过
        target_detail = (
            "85 | 传说武器 | 破晓剑 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | "
            "暴击伤害 | 7% | 装备分数 | 30 | 速度套装(0/4) | 暴击率 +12%"
        )
        drv = CountGuardedDriver({c0: already_picked_detail, c1: target_detail, c2: already_picked_detail}, {c0, c2})
        # 模拟初始筛选弹窗意外处于展开态，验证第一个 sort_init_open_1 幂等不重复点击关掉它
        drv.popup_open = True
        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target_new]}
        sm = bs.BatchSelectorStateMachine(
            plan,
            drv,
            dry_run=False,
            use_filter=True,
            sort_by="score",
            auto_pre_clear=False,
            grid_cells=[c0, c1],
        )
        rep = sm.run()
        self.assertEqual(rep["status"], "completed")
        self.assertEqual(rep["selected_count"], 1)
        # c0 原本已选，探测误反选(2->1)后被立刻补点恢复(1->2)，c1 命中新选(2->3)，最终三格全在选中态
        self.assertEqual(drv.selected, {c0, c1, c2})
        labels = [lbl for _, lbl in drv.taps]
        self.assertIn("reselect_already_picked:0", labels)
        # 初始已打开弹窗 -> sort_init_open_1 跳过点击；点完 sort_prime 后弹窗被游戏收起 -> sort_init_open_2 自动重开
        self.assertNotIn("sort_init_open_1", labels)
        self.assertIn("sort_init_open_2", labels)
        self.assertEqual(labels.count("sort:score"), 1)
        self.assertFalse(drv.popup_open)
        self.assertIn("reset_slot_all", labels)

    def test_redteam_p0_1_p2_2_pipe_ocr_commas_rank_and_first_row_main(self) -> None:
        # P0-1: fast_ocr 管道符 " | " 与千分位逗号 (2,700) 精准匹配
        target_helm = {
            "set": "ImmunitySet",
            "gear": "Helmet",
            "rank": "Epic",
            "level": 85,
            "enhance": 15,
            "main": {"type": "Health", "value": 2700},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "DefensePercent", "value": 16, "rolls": 2},
                {"type": "HealthPercent", "value": 15, "rolls": 2},
                {"type": "EffectResistancePercent", "value": 14, "rolls": 2},
            ],
        }
        # P2-2: Azimanak 传说头盔品名含「不屈的蜘蛛英雄」绝不可误判为 Heroic
        pipe_ocr = (
            "+15 | 85 | 传说头盔 | 不屈的蜘蛛英雄 | 生命值 | 2,700 | 速度 | 4 | "
            "防御力 | 16% | 生命值 | 15% | 效果抗性 | 14% | 装备分数 | 88 | 免疫套装(0/2)"
        )
        ok, reasons = bs.verify_quintuple_match(target_helm, pipe_ocr)
        self.assertTrue(ok, reasons)

        # P2-2: 红装目标遇紫装实屏详情卡必须拒绝
        heroic_ocr = pipe_ocr.replace("传说头盔", "英雄头盔")
        ok_rk, reasons_rk = bs.verify_quintuple_match(target_helm, heroic_ocr)
        self.assertFalse(ok_rk)
        self.assertTrue(any("品质不匹配" in r for r in reasons_rk), reasons_rk)

        # P2-2: 首行主属性隔离——主属性与副属性互换（速度主属鞋 vs 攻击力主属鞋）必须拒绝
        target_swap = {
            "set": "SpeedSet",
            "gear": "Boots",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "AttackPercent", "value": 12},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                {"type": "HealthPercent", "value": 8, "rolls": 1},
            ],
        }
        swapped_ocr = (
            "85 | 传说鞋子 | 速度套装 | 速度 | 8 | 攻击力 | 12% | "
            "暴击率 | 5% | 暴击伤害 | 7% | 生命值 | 8% | 装备分数 | 30"
        )
        ok_sw, reasons_sw = bs.verify_quintuple_match(target_swap, swapped_ocr)
        self.assertFalse(ok_sw)
        self.assertTrue(any("主属性类型不匹配" in r for r in reasons_sw), reasons_sw)

    def test_redteam_p0_3_p1_1_count_parse_fail_closed_and_no_finally_reset(self) -> None:
        # P0-3: parse_batch_selected_count 严格防误判 0
        self.assertEqual(bs.parse_batch_selected_count("批量强化 (3)"), 3)
        self.assertEqual(bs.parse_batch_selected_count("批量强化（0）"), 0)
        self.assertEqual(bs.parse_batch_selected_count("批量强化"), 0)
        self.assertIsNone(bs.parse_batch_selected_count("批量强化 (O)"))
        self.assertIsNone(bs.parse_batch_selected_count("批量强化(l)"))
        self.assertIsNone(bs.parse_batch_selected_count("批量强化 (?)"))
        self.assertIsNone(bs.parse_batch_selected_count(""))

        c0 = (189, 196)
        target = {
            "slot": 0,
            "id": "t-1",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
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

        class FaultyCountDriver:
            def __init__(self, seq: list[str]) -> None:
                self._seq = list(seq)
                self.taps: list[tuple[tuple[int, int], str]] = []
                self.popup_open = False

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "faulty.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy == bs.BATCH_SELECT_COORDS["filter_btn"]:
                    self.popup_open = not self.popup_open
                elif xy in bs.BATCH_SELECT_COORDS["sort_by"].values():
                    self.popup_open = False

            def read_filter_popup_text(self) -> str:
                return "显示内容" if self.popup_open else "背包"

            def read_enter_batch_btn_text(self) -> str:
                return self._seq.pop(0) if self._seq else "批量强化 (O)"

            def read_detail_card_text(self) -> str:
                return ""

        # 1) 计数读出 (O) -> 重刷重读 1 次仍不可读 -> Fail-Closed SELECTION_COUNT_UNREADABLE，且不盲发 reset 点击(P1-1)
        drv_nan = FaultyCountDriver(["批量强化 (2)", "批量强化 (O)", "批量强化 (O)"])
        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target]}
        sm_nan = bs.BatchSelectorStateMachine(
            plan,
            drv_nan,
            dry_run=False,
            use_filter=True,
            auto_pre_clear=False,
            grid_cells=[c0],
        )
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_nan:
            sm_nan.run()
        self.assertEqual(ctx_nan.exception.code, "SELECTION_COUNT_UNREADABLE")
        labels_nan = [lbl for _, lbl in drv_nan.taps]
        self.assertNotIn("reselect_already_picked:0", labels_nan)
        self.assertNotIn("reset_slot_all", labels_nan)

        # 2) 物理不可能跳变 3 -> 1 (|delta|=2) -> 重刷重读 1 次仍异常 -> Fail-Closed SELECTION_COUNT_ANOMALY，绝不补点/复位
        drv_jump = FaultyCountDriver(["批量强化 (3)", "批量强化 (1)", "批量强化 (1)"])
        sm_jump = bs.BatchSelectorStateMachine(
            plan,
            drv_jump,
            dry_run=False,
            use_filter=True,
            auto_pre_clear=False,
            grid_cells=[c0],
        )
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_jump:
            sm_jump.run()
        self.assertEqual(ctx_jump.exception.code, "SELECTION_COUNT_ANOMALY")
        labels_jump = [lbl for _, lbl in drv_jump.taps]
        self.assertNotIn("reselect_already_picked:0", labels_jump)
        self.assertNotIn("reset_slot_all", labels_jump)

    def test_redteam_p2_1_and_speedup_ocr_line_and_badge_rescan(self) -> None:
        from unittest import mock as _mock

        # 提速 3: read_enter_batch_btn_text 优先轻量 ocr_line(13ms)，失败才回退 ocr_full(scale=2)
        class FakeFastOcr:
            def __init__(self, line_out: str, full_out: str) -> None:
                self.line_out = line_out
                self.full_out = full_out
                self.line_calls = 0
                self.full_calls = 0

            def ocr_line(self, _bgr: Any, _roi: Any) -> str:
                self.line_calls += 1
                return self.line_out

            def ocr_full(self, _bgr: Any, _roi: Any, scale: int = 1) -> str:
                self.full_calls += 1
                return self.full_out

        drv = bs.AdbBatchSelectorDriver(serial="test-dev")
        drv._frame_path = "fake.png"
        drv._bgr_cache = object()
        drv._gray_cache = [[0] * 1280 for _ in range(720)]

        fast_ok = FakeFastOcr("批量强化 (5)", "批量强化 (99)")
        with _mock.patch.object(bs.fd, "get_shared_fast_ocr", return_value=fast_ok):
            txt = drv.read_enter_batch_btn_text()
        self.assertEqual(txt, "批量强化 (5)")
        self.assertEqual(fast_ok.line_calls, 1)
        self.assertEqual(fast_ok.full_calls, 0)

        fast_fb = FakeFastOcr("批量强化 (O)", "批量强化 (6)")
        with _mock.patch.object(bs.fd, "get_shared_fast_ocr", return_value=fast_fb):
            txt_fb = drv.read_enter_batch_btn_text()
        self.assertEqual(txt_fb, "批量强化 (6)")
        self.assertEqual(fast_fb.line_calls, 1)
        self.assertEqual(fast_fb.full_calls, 1)

        # P2-1: ocr_line 只读出无括号纯「批量强化」（可能偶发漏读 (1)）严禁短路，必须交 ocr_full(scale=2) 复核
        fast_bare = FakeFastOcr("批量强化", "批量强化 (1)")
        with _mock.patch.object(bs.fd, "get_shared_fast_ocr", return_value=fast_bare):
            txt_bare = drv.read_enter_batch_btn_text()
        self.assertEqual(txt_bare, "批量强化 (1)")
        self.assertEqual(fast_bare.line_calls, 1)
        self.assertEqual(fast_bare.full_calls, 1)

        # P2-1: read_batch_screen_cards 空 enh_raw 复用 rescan_enhance_badge_2x(彩色 3x) 不静默落 0
        drv._rgb_cache = [[(0, 0, 0)] * 1280 for _ in range(720)]

        class FakeEnhDrv:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self.rescan_calls = 0

            def read_card(self, slot: int) -> dict[str, Any]:
                return {
                    "slot": slot,
                    "enhance_text": "",
                    "score_text": "38",
                    "sub_rows": [{"row_index": 0, "icon_roi": [[0]], "text": "4"}],
                }

            def rescan_enhance_badge_2x(self, slot: int) -> str:
                self.rescan_calls += 1
                return "+4"

        with _mock.patch.object(bs.be, "AdbBatchEnhanceDriver", FakeEnhDrv), \
             _mock.patch.object(bs.bf, "load_stat_icons", return_value={}), \
             _mock.patch.object(bs.bf, "match_stat_icon", return_value=("Speed", 0.99, 0.5)), \
             _mock.patch.object(bs.bf, "resolve_stat_type", return_value="Speed"):
            obs = drv.read_batch_screen_cards(1)
        self.assertEqual(obs[0]["enhance"], 4)
        self.assertEqual(obs[0]["substats"], [{"type": "Speed", "value": 4.0}])

    def test_speedup_grouping_and_single_frame_grid_prescan(self) -> None:
        # 1) (gear, set) 分组保序 + 同部位/同套装跳过重复切页签与重开套装子面板
        def mk_t(cid: str, gear: str, set_name: str, sub_type: str, spd: int, es: float) -> dict[str, Any]:
            return {
                "slot": 0,
                "id": cid,
                "set": set_name,
                "gear": gear,
                "rank": "Epic",
                "level": 85,
                "enhance": 0,
                "main": {"type": "Attack" if gear == "Weapon" else "Defense", "value": 100},
                "substats": [
                    {"type": sub_type, "value": spd, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                    {"type": "HealthPercent", "value": 8, "rolls": 1},
                ],
                "es": es,
            }

        t1 = mk_t("w1", "Weapon", "SpeedSet", "Speed", 4, 30.0)
        t2 = mk_t("a1", "Armor", "ImmunitySet", "Speed", 4, 29.0)
        t3 = mk_t("w2", "Weapon", "SpeedSet", "AttackPercent", 8, 34.0)
        grouped = bs.group_targets_by_gear_set([t1, t2, t3])
        self.assertEqual([c["id"] for c in grouped], ["w1", "w2", "a1"])

        # t3 紧跟 t1（同 Weapon/SpeedSet，仅副词条不同）：应跳过 slot_tab 与 open_set_panel
        inc_steps = bs.build_select_filter_plan(
            t3,
            prev_gear="Weapon",
            prev_set="SpeedSet",
            prev_sub="Speed",
        )
        inc_labels = [s["label"] for s in inc_steps]
        self.assertNotIn("slot_tab:Weapon", inc_labels)
        self.assertNotIn("open_set_panel", inc_labels)
        self.assertIn("open_sub_panel", inc_labels)

        # 2) 单帧 4x4 预筛：红/紫/极暗空槽(<16)颜色分类 + 官分 ±3 过滤 + 错格 0 点击
        self.assertEqual(bs.classify_grid_card_rank_color([(195, 55, 50)] * 8), "Epic")
        self.assertEqual(bs.classify_grid_card_rank_color([(155, 65, 195)] * 8), "Heroic")
        self.assertEqual(bs.classify_grid_card_rank_color([(10, 12, 14)] * 8), "empty")
        self.assertEqual(bs.classify_grid_card_rank_color([(26, 28, 32)] * 8), "unknown")

        cells = [(189 + (i % 4) * 171, 196 + (i // 4) * 129) for i in range(16)]
        target_hit = mk_t("hit-11", "Weapon", "SpeedSet", "Speed", 4, 34.0)
        hit_detail = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 暴击率 | 5% | 暴击伤害 | 7% | 生命值 | 8%"

        class PrescanDriver(FakeBatchSelectorDriver):
            def __init__(self) -> None:
                super().__init__({cells[11]: hit_detail})
                self.detail_reads = 0

            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                out = []
                for idx in range(16):
                    if idx == 11:
                        out.append({"cell_index": idx, "empty": False, "rank_color": "Epic", "score": 34.0})
                    elif idx >= 12:
                        out.append({"cell_index": idx, "empty": True, "rank_color": "empty", "score": None})
                    else:
                        out.append({"cell_index": idx, "empty": False, "rank_color": "Heroic", "score": 21.0})
                return out

            def read_detail_card_text(self) -> str:
                self.detail_reads += 1
                return super().read_detail_card_text()

        drv_ps = PrescanDriver()
        plan_ps = {
            "account_stage": "mid_late",
            "location": "bag",
            "mode": "ids",
            "cards": [target_hit],
            "plan_rows": [{"id": "hit-11", "es": 34.0}],
        }
        sm_ps = bs.BatchSelectorStateMachine(
            plan_ps,
            drv_ps,
            dry_run=False,
            use_filter=True,
            grid_cells=cells,
        )
        rep_ps = sm_ps.run()
        self.assertEqual(rep_ps["selected_count"], 1)
        # 16 格中仅第 11 格被点选与读详情卡，前 11 个紫装/低分错格全部 0 点击、0 详情卡 OCR
        probe_taps = [lbl for _, lbl in drv_ps.taps if lbl.startswith("probe_cell:")]
        self.assertEqual(probe_taps, ["probe_cell:11"])
        self.assertEqual(drv_ps.detail_reads, 1)
        self.assertEqual(rep_ps["prescan_skipped_cells"], 11)

        # 3) 预筛候选格未命中时自动回退扫描其余非空格（确保 0 漏检）
        prio, fb = bs.prefilter_detail_grid_candidates(
            target_hit,
            [
                {"cell_index": 0, "empty": False, "rank_color": "Heroic", "score": 20.0},
                {"cell_index": 1, "empty": True, "rank_color": "empty", "score": None},
                {"cell_index": 2, "empty": False, "rank_color": "Epic", "score": 33.0},
            ],
            target_es=34.0,
        )
        self.assertEqual(prio, [2])
        self.assertEqual(fb, [0])

    def test_redteam_p1_1_p1_2_scroll_top_reset_and_all_empty_fallback(self) -> None:
        # P1-1: 同 (gear, set, sub) 两件目标，第 1 件翻到第 2 页命中后，第 2 件必须重点击部位页签回顶再扫第 1 页
        c0 = (189, 196)
        t_page2 = {
            "slot": 0,
            "id": "wpn-p2",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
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
        t_page1 = {
            "slot": 1,
            "id": "wpn-p1",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 100},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 6, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        }
        det_p1 = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 6% | 暴击率 | 5% | 暴击伤害 | 7%"
        det_p2 = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | 暴击伤害 | 7%"

        class PagedDriver:
            def __init__(self) -> None:
                self.page = 0
                self.taps: list[tuple[tuple[int, int], str]] = []
                self.swipes = 0

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return f"p{self.page}.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
                self.taps.append((xy, label))
                if label == "slot_tab:Weapon":
                    self.page = 0

            def swipe(self, *args: Any, **kwargs: Any) -> None:
                self.swipes += 1
                self.page = 1

            def read_detail_card_text(self) -> str:
                return det_p1 if self.page == 0 else det_p2

        drv_pg = PagedDriver()
        plan_pg = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [t_page2, t_page1]}
        sm_pg = bs.BatchSelectorStateMachine(
            plan_pg,
            drv_pg,
            dry_run=False,
            use_filter=True,
            max_grid_pages=2,
            grid_cells=[c0],
        )
        rep_pg = sm_pg.run()
        self.assertEqual(rep_pg["selected_count"], 2)
        self.assertEqual([c["id"] for c in rep_pg["cards"]], ["wpn-p2", "wpn-p1"])
        # 第 1 件点 slot_tab:Weapon 后翻页命中；第 2 件虽同 (gear,set,sub) 但因翻过页必须再次点 slot_tab:Weapon 回顶
        wpn_tab_taps = [lbl for _, lbl in drv_pg.taps if lbl == "slot_tab:Weapon"]
        self.assertEqual(len(wpn_tab_taps), 2)

        # P1-2: 预筛全误判 empty 时，_resolve_page_cell_order 必须回退全页扫描，绝不 0 探测漏选
        class AllEmptyPrescanDriver(FakeBatchSelectorDriver):
            def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
                return [{"cell_index": 0, "empty": True, "rank_color": "empty", "score": None}]

        drv_ae = AllEmptyPrescanDriver({c0: det_p1})
        sm_ae = bs.BatchSelectorStateMachine(
            {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [t_page1]},
            drv_ae,
            dry_run=False,
            use_filter=True,
            grid_cells=[c0],
        )
        rep_ae = sm_ae.run()
        self.assertEqual(rep_ae["selected_count"], 1)
        self.assertEqual(rep_ae["cards"][0]["id"], "wpn-p1")

        # P1-2: 暗色装备边框 (<42 但图标区 >=16 或有官分) 绝不被 prescan_detail_grid_cells 误判为空槽
        drv_dark = bs.AdbBatchSelectorDriver(serial="test-dev", ocr_fn=lambda _p, _r: "30")
        drv_dark._frame_path = "dark.png"
        drv_dark._rgb_cache = [[(25, 25, 28)] * 1280 for _ in range(720)]
        drv_dark._gray_cache = [[26] * 1280 for _ in range(720)]
        dark_summaries = drv_dark.prescan_detail_grid_cells()
        self.assertEqual(len(dark_summaries), 16)
        self.assertFalse(dark_summaries[0]["empty"])
        self.assertEqual(dark_summaries[0]["score"], 30.0)

    def test_pre_clear_residual_selection_and_fail_closed(self) -> None:
        c0 = (189, 196)
        target = {
            "slot": 0,
            "id": "clean-hit",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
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
        hit_detail = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | 暴击伤害 | 7%"

        class ResidualDriver:
            def __init__(self, initial_count: int, *, clear_works: bool = True) -> None:
                self.count = initial_count
                self.clear_works = clear_works
                self.taps: list[tuple[tuple[int, int], str]] = []
                self._last_xy: tuple[int, int] | None = None

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "residual.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.5, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy == bs.BATCH_SELECT_COORDS["clear_btn"]:
                    if self.clear_works:
                        self.count = 0
                elif xy == c0:
                    self._last_xy = xy
                    self.count += 1

            def read_enter_batch_btn_text(self) -> str:
                return f"批量强化 ({self.count})"

            def read_detail_card_text(self) -> str:
                return hit_detail if self._last_xy == c0 else ""

        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target]}
        # 1) 启动前残留 2 件 -> 自动点击 clear_btn 归 0 后顺利选装
        drv_ok = ResidualDriver(2, clear_works=True)
        sm_ok = bs.BatchSelectorStateMachine(plan, drv_ok, dry_run=False, grid_cells=[c0])
        rep_ok = sm_ok.run()
        self.assertEqual(rep_ok["status"], "completed")
        self.assertEqual(rep_ok["pre_cleared_count"], 2)
        self.assertEqual(rep_ok["selected_count"], 1)
        self.assertEqual(drv_ok.count, 1)
        self.assertEqual(drv_ok.taps[0], (bs.BATCH_SELECT_COORDS["clear_btn"], "pre_clear_selection:0"))

        # 2) 清空重试仍非 0 -> Fail-Closed 抛出 PRE_CLEAR_FAILED 且 0 选装点击
        drv_fail = ResidualDriver(2, clear_works=False)
        sm_fail = bs.BatchSelectorStateMachine(plan, drv_fail, dry_run=False, grid_cells=[c0])
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_fail:
            sm_fail.run()
        self.assertEqual(ctx_fail.exception.code, "PRE_CLEAR_FAILED")
        self.assertEqual([lbl for _, lbl in drv_fail.taps], ["pre_clear_selection:0", "pre_clear_selection:1"])

    def test_divergent_zero_spd_heroic_filter_and_explicit_ids_warning(self) -> None:
        items = [
            # 1) 22 分命中紫武（es=22.0 擦线绿灯）：攻6% + 抗6% + 血6%，0 速普通套 -> 必须拦截
            {
                "id": "bad-hit-heroic",
                "set": "HitSet",
                "gear": "Weapon",
                "rank": "Heroic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 500},
                "substats": [
                    {"type": "AttackPercent", "value": 6, "rolls": 1},
                    {"type": "EffectResistancePercent", "value": 6, "rolls": 1},
                    {"type": "HealthPercent", "value": 6, "rolls": 1},
                ],
            },
            # 2) 命中/抗性双冲 0 速普通套紫头（es=22.0 擦线绿灯）-> 必须拦截
            {
                "id": "bad-eff-res-heroic",
                "set": "HitSet",
                "gear": "Helmet",
                "rank": "Heroic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Health", "value": 2700},
                "substats": [
                    {"type": "EffectivenessPercent", "value": 6, "rolls": 1},
                    {"type": "EffectResistancePercent", "value": 6, "rolls": 1},
                    {"type": "HealthPercent", "value": 6, "rolls": 1},
                ],
            },
            # 3) 4 速赌速紫胚 -> 必须放行
            {
                "id": "good-4spd-heroic",
                "set": "HitSet",
                "gear": "Weapon",
                "rank": "Heroic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 500},
                "substats": [
                    {"type": "Speed", "value": 4, "rolls": 1},
                    {"type": "EffectResistancePercent", "value": 7, "rolls": 1},
                    {"type": "AttackPercent", "value": 7, "rolls": 1},
                ],
            },
            # 4) 纯输出协同紫胚（攻% + 暴击 + 爆伤，0 速 22 分）-> 必须放行
            {
                "id": "good-dps-heroic",
                "set": "HitSet",
                "gear": "Weapon",
                "rank": "Heroic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 500},
                "substats": [
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                    {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
                ],
            },
            # 5) 纯肉协同紫胚（血% + 防% + 抗%，0 速 23 分）-> 必须放行
            {
                "id": "good-tank-heroic",
                "set": "HealthSet",
                "gear": "Armor",
                "rank": "Heroic",
                "level": 85,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Defense", "value": 300},
                "substats": [
                    {"type": "HealthPercent", "value": 8, "rolls": 1},
                    {"type": "DefensePercent", "value": 8, "rolls": 1},
                    {"type": "EffectResistancePercent", "value": 7, "rolls": 1},
                ],
            },
            # 6) Lv88 紫胚 -> 必须放行
            {
                "id": "good-lv88-heroic",
                "set": "HitSet",
                "gear": "Weapon",
                "rank": "Heroic",
                "level": 88,
                "enhance": 0,
                "storage": False,
                "main": {"type": "Attack", "value": 515},
                "substats": [
                    {"type": "AttackPercent", "value": 8, "rolls": 1},
                    {"type": "EffectResistancePercent", "value": 7, "rolls": 1},
                    {"type": "HealthPercent", "value": 8, "rolls": 1},
                ],
            },
        ]
        # 纯函数直测（覆盖三向分散 + 命中/抗性双冲拦截，及 4 速/纯输出/纯肉/Lv88 放行）
        bad_hit, bad_reason = bs._is_divergent_zero_spd_heroic(
            items[0],
            {"effective_level": 85, "spd": 0, "es": 22.0, "scarcity": "normal"},
        )
        self.assertTrue(bad_hit, bad_reason)
        bad_er, bad_er_reason = bs._is_divergent_zero_spd_heroic(
            items[1],
            {"effective_level": 85, "spd": 0, "es": 22.0, "scarcity": "normal"},
        )
        self.assertTrue(bad_er, bad_er_reason)
        self.assertFalse(bs._is_divergent_zero_spd_heroic(
            items[2], {"effective_level": 85, "spd": 4, "es": 22.0, "scarcity": "normal"},
        )[0])
        self.assertFalse(bs._is_divergent_zero_spd_heroic(
            items[3], {"effective_level": 85, "spd": 0, "es": 22.0, "scarcity": "normal"},
        )[0])
        self.assertFalse(bs._is_divergent_zero_spd_heroic(
            items[4], {"effective_level": 85, "spd": 0, "es": 23.0, "scarcity": "normal"},
        )[0])
        self.assertFalse(bs._is_divergent_zero_spd_heroic(
            items[5], {"effective_level": 88, "spd": 0, "es": 23.0, "scarcity": "normal"},
        )[0])

        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "div_exp.json")
            with open(exp, "w", encoding="utf-8") as f:
                json.dump({"heroes": [], "items": items}, f, ensure_ascii=False)

            auto_plan = bs.select_batch_candidates(exp, location="bag", stage="mid_late", include_yellow=True)
            auto_ids = {c["id"] for c in auto_plan["cards"]}
            self.assertNotIn("bad-hit-heroic", auto_ids)
            self.assertNotIn("bad-eff-res-heroic", auto_ids)
            self.assertIn("good-4spd-heroic", auto_ids)
            self.assertIn("good-dps-heroic", auto_ids)
            self.assertIn("good-tank-heroic", auto_ids)
            self.assertIn("good-lv88-heroic", auto_ids)
            self.assertEqual(auto_plan["excluded_low_value"], 1)

            # 显式 --ids 指定不静默吞掉，保留入池并记录 warning
            ids_plan = bs.select_batch_candidates(exp, ids="bad-hit-heroic,good-4spd-heroic", stage="mid_late")
            self.assertEqual([c["id"] for c in ids_plan["cards"]], ["bad-hit-heroic", "good-4spd-heroic"])
            self.assertEqual(len(ids_plan["warnings"]), 1)
            self.assertEqual(ids_plan["warnings"][0]["id"], "bad-hit-heroic")
            self.assertIn("warning", ids_plan["plan_rows"][0])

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

    def test_zero_selected_hidden_button_empty_hint_and_double_empty_fail_closed(self) -> None:
        c0, c1 = (189, 196), (360, 196)
        target = {
            "slot": 0,
            "id": "zero-sel-hit",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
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
        wrong_det = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 2 | 攻击力 | 4% | 暴击率 | 3% | 暴击伤害 | 4%"
        hit_det = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | 暴击伤害 | 7%"

        class Origin88HiddenZeroDriver:
            def __init__(self, *, empty_right_text: str, garble_btn: str = "") -> None:
                self.count = 0
                self.empty_right_text = empty_right_text
                self.garble_btn = garble_btn
                self.selected: set[tuple[int, int]] = set()
                self.last_xy: tuple[int, int] | None = None
                self.taps: list[tuple[tuple[int, int], str]] = []

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "o88_zero.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.2, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy in (c0, c1):
                    self.last_xy = xy
                    if xy in self.selected:
                        self.selected.remove(xy)
                    else:
                        self.selected.add(xy)
                    self.count = len(self.selected)

            def read_enter_batch_btn_text(self) -> str:
                if self.garble_btn:
                    return self.garble_btn
                # Origin 8.8 实机铁证：0 选中态时右下角按钮完全隐藏（OCR 返回空串）
                return "" if self.count == 0 else f"批量强化 ({self.count})"

            def read_empty_selection_text(self) -> str:
                return self.empty_right_text if self.count == 0 else self.read_detail_card_text()

            def read_detail_card_text(self) -> str:
                if self.count == 0:
                    return self.empty_right_text
                return wrong_det if self.last_xy == c0 else hit_det

        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target]}

        # 1) 真 0 选中态：按钮空串 + 右侧「未选择道具。」-> pre_clear_check/probe/反选归 0 全部放行且 0 次点击清空按钮
        drv_ok = Origin88HiddenZeroDriver(empty_right_text="未选择道具。")
        sm_ok = bs.BatchSelectorStateMachine(plan, drv_ok, dry_run=False, grid_cells=[c0, c1])
        rep_ok = sm_ok.run()
        self.assertEqual(rep_ok["status"], "completed")
        self.assertEqual(rep_ok["selected_count"], 1)
        self.assertEqual(rep_ok["pre_cleared_count"], 0)
        self.assertNotIn(bs.BATCH_SELECT_COORDS["clear_btn"], [xy for xy, _ in drv_ok.taps])

        # 2) 双空真异常（按钮空串 + 右侧也是空串）-> 必须继续 Fail-Closed 熔断 SELECTION_COUNT_UNREADABLE
        drv_double_empty = Origin88HiddenZeroDriver(empty_right_text="")
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_de:
            bs.BatchSelectorStateMachine(plan, drv_double_empty, dry_run=False, grid_cells=[c0]).run()
        self.assertEqual(ctx_de.exception.code, "SELECTION_COUNT_UNREADABLE")

        # 3) 按钮空串但右侧非空选提示（如误切到铁匠铺）-> 仍须 Fail-Closed 熔断
        drv_wrong_page = Origin88HiddenZeroDriver(empty_right_text="钢铁工坊 重铸装备")
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_wp:
            bs.BatchSelectorStateMachine(plan, drv_wrong_page, dry_run=False, grid_cells=[c0]).run()
        self.assertEqual(ctx_wp.exception.code, "SELECTION_COUNT_UNREADABLE")

        # 4) 按钮非空但错码（批量强化 (O)）即使右侧有提示也必须 Fail-Closed 熔断
        drv_garble = Origin88HiddenZeroDriver(empty_right_text="未选择道具。", garble_btn="批量强化 (O)")
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_gb:
            bs.BatchSelectorStateMachine(plan, drv_garble, dry_run=False, grid_cells=[c0]).run()
        self.assertEqual(ctx_gb.exception.code, "SELECTION_COUNT_UNREADABLE")

    def test_two_stage_quick_reject_deselect_retry_and_std_empty_prescan(self) -> None:
        c0, c1 = (189, 196), (360, 196)
        target = {
            "slot": 0,
            "id": "qs-hit",
            "set": "SpeedSet",
            "gear": "Helmet",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Health", "value": 540},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        }
        hit_det = "85 | 传说头盔 | 速度套装 | 生命值 | 540 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | 暴击伤害 | 7%"

        class QuickAndRetryDriver:
            def __init__(self, *, swallow_deselect_times: int) -> None:
                self.swallow_left = swallow_deselect_times
                self.selected: set[tuple[int, int]] = set()
                self.last_xy: tuple[int, int] | None = None
                self.full_calls = 0
                self.taps: list[tuple[tuple[int, int], str]] = []

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "qr.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.2, label: str = "") -> None:
                self.taps.append((xy, label))
                if xy in (c0, c1):
                    self.last_xy = xy
                    if xy in self.selected:
                        if self.swallow_left > 0:
                            self.swallow_left -= 1
                            return
                        self.selected.remove(xy)
                    else:
                        self.selected.add(xy)

            def read_enter_batch_btn_text(self) -> str:
                return "" if not self.selected else f"批量强化 ({len(self.selected)})"

            def read_empty_selection_text(self) -> str:
                return "未选择道具。" if not self.selected else hit_det

            def read_detail_card_quick_probe(self) -> dict[str, str]:
                if self.last_xy == c0:
                    return {"header": "+15 85 传说头盔", "score": "68"}
                # ±4 容差内（目标 es=27.8，实读 26）必须放行至 Stage-2
                return {"header": "85 传说头盔", "score": "26"}

            def read_detail_card_text(self) -> str:
                self.full_calls += 1
                return hit_det if self.last_xy == c1 else ""

        plan = {
            "account_stage": "mid_late",
            "location": "bag",
            "mode": "ids",
            "cards": [target],
            "plan_rows": [{"id": "qs-hit", "es": 27.8}],
        }

        # 1) c0 被 Stage-1 14ms 快拒（0 次重 OCR），首次反选被 UI 防抖吞掉 -> 自动重试 1 次成功归 0，随后命中 c1
        drv_retry = QuickAndRetryDriver(swallow_deselect_times=1)
        rep = bs.BatchSelectorStateMachine(plan, drv_retry, dry_run=False, grid_cells=[c0, c1]).run()
        self.assertEqual(rep["selected_count"], 1)
        self.assertEqual(rep["quick_rejected_cells"], 1)
        self.assertEqual(drv_retry.full_calls, 1)
        self.assertIn("deselect_mismatch:0_retry", [lbl for _, lbl in drv_retry.taps])

        # 2) 反选连吞 2 次仍未归 0 -> Fail-Closed DESELECT_VERIFY_FAILED
        drv_stuck = QuickAndRetryDriver(swallow_deselect_times=3)
        with self.assertRaises(bs.BatchSelectorSafetyError) as ctx_st:
            bs.BatchSelectorStateMachine(plan, drv_stuck, dry_run=False, grid_cells=[c0, c1]).run()
        self.assertEqual(ctx_st.exception.code, "DESELECT_VERIFY_FAILED")

        # 3) std < 22 空格判定 + 单次 ocr_lines 批量官分预筛（亮背景 mean=38, std<22 判空跳过 OCR）
        if bs.fd.np is not None:
            np_m = bs.fd.np
            frame = np_m.full((720, 1280, 3), 38, dtype=np_m.uint8)
            # 在格 0 绘制高对比度卡片纹理（std > 40）+ 红色左上边框 (BGR: 20, 20, 210)
            frame[141:261, 109:274:2, :] = 180
            frame[156:164, 135:179, :] = (20, 20, 210)

            class _BatchScoreOcr:
                def __init__(self) -> None:
                    self.batch_calls = 0
                    self.batch_sizes: list[int] = []

                def ocr_lines(self, crops: list[Any]) -> list[str]:
                    self.batch_calls += 1
                    self.batch_sizes.append(len(crops))
                    return ["26" for _ in crops]

            ocr_stub = _BatchScoreOcr()
            sums = bs.prescan_detail_grid_from_frame(frame, include_score_ocr=True, ocr_engine=ocr_stub)
            self.assertEqual(len(sums), 16)
            self.assertFalse(sums[0]["empty"])
            self.assertEqual(sums[0]["rank_color"], "Epic")
            self.assertEqual(sums[0]["score"], 26.0)
            self.assertTrue(all(sums[i]["empty"] for i in range(1, 16)))
            self.assertEqual(ocr_stub.batch_calls, 1)
            self.assertEqual(ocr_stub.batch_sizes, [1])

    def test_redteam_p1_2_tight_fallback_p1_5_ocr_fn_disk_and_p2_discover(self) -> None:
        from unittest import mock as _mock

        # 1) P1-2: Stage-2 tight ROI 裁切副词条（套装仍在）时必须回退全卡 read_detail_card_text 复核
        c0 = (189, 196)
        target = {
            "slot": 0,
            "id": "p12-tight",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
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
        full_det = "85 | 传说武器 | 速度套装 | 攻击力 | 100 | 速度 | 4 | 攻击力 | 8% | 暴击率 | 5% | 暴击伤害 | 7%"
        cropped_tight = full_det.replace("暴击伤害 | 7%", "")

        class TightFallbackDriver:
            def __init__(self) -> None:
                self.full_calls = 0

            def verify_environment(self) -> None:
                return None

            def refresh_frame(self) -> str:
                return "tf.png"

            def tap(self, xy: tuple[int, int], wait_s: float = 0.2, label: str = "") -> None:
                return None

            def read_detail_card_tight_text(self) -> str:
                return cropped_tight

            def read_detail_card_text(self) -> str:
                self.full_calls += 1
                return full_det

        drv_tf = TightFallbackDriver()
        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target]}
        rep = bs.BatchSelectorStateMachine(plan, drv_tf, dry_run=False, grid_cells=[c0]).run()
        self.assertEqual(rep["selected_count"], 1)
        self.assertEqual(drv_tf.full_calls, 1)

        # 2) P1-5: 注入 _ocr_fn 时 wait_for_ui_change 走落盘 refresh_frame，绝不把 _frame_path 改为 nemu_ram_*
        seen_paths: list[str] = []
        with _mock.patch.object(bs.fd, "discover_adb_and_nemu", return_value={
            "adb_path": "/mock/adb", "nemu_folder": "/mock/mumu", "nemu_dll": "", "serial": "127.0.0.1:16384",
            "aes_config_json": "", "sources": {},
        }) as mock_disc:
            drv_disk = bs.AdbBatchSelectorDriver(ocr_fn=lambda p, _r: (seen_paths.append(p) or "ok"))
        mock_disc.assert_called_once()
        self.assertEqual(drv_disk.adb, "/mock/adb")

        def _fake_refresh() -> str:
            drv_disk._frame_path = "/tmp/real_disk_frame.png"
            drv_disk._bgr_cache = [[(50, 50, 50)] * 4 for _ in range(4)]
            return drv_disk._frame_path

        drv_disk._frame_path = "/tmp/prev_disk_frame.png"
        drv_disk._bgr_cache = [[(10, 10, 10)] * 4 for _ in range(4)]
        with _mock.patch.object(drv_disk, "refresh_frame", side_effect=_fake_refresh):
            drv_disk.wait_for_ui_change((0, 0, 4, 4), drv_disk._bgr_cache, timeout_s=0.2, min_wait_s=0.0)
        self.assertFalse(drv_disk._frame_path.startswith("nemu_ram_"))
        self.assertEqual(drv_disk._frame_path, "/tmp/real_disk_frame.png")

        # 3) P2-4: prescan_detail_grid_from_frame 捕获 ValueError/OSError 优雅降级不崩
        if bs.fd.np is not None:
            frame = bs.fd.np.full((720, 1280, 3), 38, dtype=bs.fd.np.uint8)
            frame[141:261, 109:274:2, :] = 180

            class _BrokenOcr:
                def ocr_lines(self, _crops: list[Any]) -> list[str]:
                    raise OSError("onnx io error")

            sums = bs.prescan_detail_grid_from_frame(frame, include_score_ocr=True, ocr_engine=_BrokenOcr())
            self.assertEqual(len(sums), 16)
            self.assertIsNone(sums[0]["score"])

    def test_stage2_header_only_level_check_prevents_stat_collision(self) -> None:
        # P1-3: Lv88 装备固定属性/装备分数为 85 时，绝不可绕过 Lv85 五元组校验
        target = {
            "id": "bs-p13-lv85",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 425},
            "substats": [
                {"type": "Speed", "value": 4},
                {"type": "AttackPercent", "value": 7},
                {"type": "CriticalHitChancePercent", "value": 5},
                {"type": "CriticalHitDamagePercent", "value": 6},
            ],
        }
        lv88_with_85_stat = (
            "88 | 传说武器 | 攻击力 | 85 | 速度 | 4 | 攻击力 | 7% | 暴击率 | 5% | 暴击伤害 | 6% | "
            "装备分数 | 85 | 速度套装(0/4)"
        )
        ok_bad, reasons_bad = bs.verify_quintuple_match(target, lv88_with_85_stat)
        self.assertFalse(ok_bad)
        self.assertTrue(any("等级不匹配" in r for r in reasons_bad), reasons_bad)

        conflict_hdr = (
            "Lv.88 85 | 传说武器 | 攻击力 | 85 | 速度 | 4 | 攻击力 | 7% | 暴击率 | 5% | 暴击伤害 | 6% | "
            "速度套装(0/4)"
        )
        ok_conf, reasons_conf = bs.verify_quintuple_match(target, conflict_hdr)
        self.assertFalse(ok_conf)
        self.assertTrue(any("等级冲突" in r for r in reasons_conf), reasons_conf)

        target_p15 = dict(target, enhance=15, main={"type": "Attack", "value": 500})
        good_p15 = (
            "Lv.85 +15 | 传说武器 | 攻击力 | 500 | 速度 | 4 | 攻击力 | 7% | 暴击率 | 5% | 暴击伤害 | 6% | "
            "速度套装(0/4)"
        )
        ok_good, reasons_good = bs.verify_quintuple_match(target_p15, good_p15)
        self.assertTrue(ok_good, reasons_good)

    def test_end_of_list_swipe_stop_in_batch_selector(self) -> None:
        # 触底翻页停滑：翻页前后网格区 (105,135,785,660) diff < 2.0 立即停止翻页
        c0 = (189, 196)
        target = be.normalize_registry_entry({
            "slot": 0,
            "id": "bs-eol-1",
            "set": "SpeedSet",
            "gear": "Weapon",
            "rank": "Epic",
            "level": 85,
            "enhance": 0,
            "main": {"type": "Attack", "value": 100},
            "substats": [
                {"type": "Speed", "value": 4, "rolls": 1},
                {"type": "AttackPercent", "value": 8, "rolls": 1},
                {"type": "CriticalHitChancePercent", "value": 5, "rolls": 1},
                {"type": "CriticalHitDamagePercent", "value": 7, "rolls": 1},
            ],
        })

        class _StaticBatchDriver(FakeBatchSelectorDriver):
            def __init__(self) -> None:
                super().__init__({c0: "Lv.85 速度套装 武器 攻击力 100 速度 1 攻击力 4% 暴击率 3% 暴击伤害 4%"})
                self._bgr_cache = (
                    bs.fd.np.full((720, 1280, 3), 35, dtype=bs.fd.np.uint8)
                    if bs.fd.np is not None
                    else [[(35, 35, 35)] * 1280 for _ in range(720)]
                )
                self.swipes: list[str] = []

            def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 350, wait_s: float = 0.3, label: str = "") -> None:
                self.swipes.append(label)

        drv = _StaticBatchDriver()
        plan = {"account_stage": "mid_late", "location": "bag", "mode": "ids", "cards": [target]}
        rep = bs.BatchSelectorStateMachine(
            plan, drv, dry_run=False, use_filter=True, grid_cells=[c0], max_grid_pages=3
        ).run()
        self.assertEqual(rep["selected_count"], 0)
        self.assertEqual(len(drv.swipes), 1)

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
