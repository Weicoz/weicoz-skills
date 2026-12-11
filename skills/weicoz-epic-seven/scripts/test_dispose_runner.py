#!/usr/bin/env python3
"""dispose_runner.py 全量 Fail-Closed 门禁与精准出售/萃取管线离线单元测试（零触碰模拟器）。"""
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
from contextlib import redirect_stderr, redirect_stdout
from typing import Any

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dispose_runner as dr
import e7_cli
import gear_eval as ge
import lock_runner as lr


def _make_item(
    item_id: str,
    *,
    gear: str = "Weapon",
    set_name: str = "SpeedSet",
    rank: str = "Epic",
    level: int = 85,
    enhance: int = 0,
    locked: bool = False,
    storage: bool = False,
    equipped: bool = False,
    main_type: str = "Attack",
    main_val: int = 500,
    subs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    it: dict[str, Any] = {
        "id": item_id,
        "ingameId": item_id,
        "gear": gear,
        "set": set_name,
        "rank": rank,
        "level": level,
        "enhance": enhance,
        "locked": locked,
        "storage": storage,
        "main": {"type": main_type, "value": main_val},
        "substats": subs
        if subs is not None
        else [
            {"type": "Speed", "value": 2},
            {"type": "AttackPercent", "value": 4},
            {"type": "CriticalHitChancePercent", "value": 3},
            {"type": "EffectResistancePercent", "value": 4},
        ],
    }
    if equipped:
        it["equippedByName"] = "Vildred"
    return it


def _card_text_for(it: dict[str, Any]) -> str:
    gear_zh = ge.GEAR_ZH.get(it["gear"], it["gear"])
    set_zh = ge.SET_ZH.get(it["set"], it["set"])
    rank_zh = ge.RANK_ZH.get(it["rank"], it["rank"])
    enh = int(it.get("enhance", 0))
    enh_part = f"+{enh} | " if enh > 0 else ""
    ui_map = {
        "Attack": ("攻击力", ""),
        "AttackPercent": ("攻击力", "%"),
        "Health": ("生命值", ""),
        "HealthPercent": ("生命值", "%"),
        "Defense": ("防御力", ""),
        "DefensePercent": ("防御力", "%"),
        "Speed": ("速度", ""),
        "CriticalHitChancePercent": ("暴击率", "%"),
        "CriticalHitDamagePercent": ("暴击伤害", "%"),
        "EffectivenessPercent": ("效果命中", "%"),
        "EffectResistancePercent": ("效果抗性", "%"),
    }
    m_lbl, m_suf = ui_map[it["main"]["type"]]
    m_val = it["main"]["value"]
    if enh == 0 and m_val >= 100:
        m_val = int(round(m_val / 5.0))
    parts = [f"{enh_part}{it['level']}", f"{rank_zh}{gear_zh}", f"{m_lbl} | {m_val}{m_suf}"]
    for s in it["substats"]:
        sl, ss = ui_map[s["type"]]
        parts.append(f"{sl} | {s['value']}{ss}")
    parts.append(f"装备分数 | {int(round(ge.est_ingame_es(it)))}")
    parts.append(f"{set_zh}(0/4)")
    return " | ".join(parts)


def _make_lock_crop(*, locked: bool) -> list[list[tuple[int, int, int]]]:
    total = 45 * 35
    if locked:
        bright_n = int(round(total * 0.71))
        fg, bg = (235, 235, 238), (36, 36, 42)
    else:
        bright_n = int(round(total * 0.10))
        fg, bg = (160, 160, 165), (15, 15, 28)
    flat = [fg if i < bright_n else bg for i in range(total)]
    return [flat[r * 45 : (r + 1) * 45] for r in range(35)]


class FakeDisposeDriver:
    """可控离线整理模式驱动，支持 0 选中隐藏按钮、单帧预筛、两段式快检与二次确认弹窗。"""

    def __init__(
        self,
        *,
        cell_cards: dict[int, tuple[dict[str, str], str]],
        modal_text: str,
        prescan_cells: list[dict[str, Any]] | None = None,
        live_locked: bool = False,
        swallow_deselect: int = 0,
    ) -> None:
        self.cell_cards = dict(cell_cards)
        self.modal_text = modal_text
        self._prescan = prescan_cells
        self.live_locked = live_locked
        self.swallow_deselect = swallow_deselect
        self.selected_cells: set[int] = set()
        self.last_cell: int | None = None
        self.taps: list[tuple[tuple[int, int], str]] = []
        self.swipes: list[tuple[tuple[int, int], tuple[int, int], str]] = []
        self.env_verified = False
        self.full_ocr_calls = 0

    def verify_environment(self) -> None:
        self.env_verified = True

    def refresh_frame(self) -> Any:
        return None

    def tap(self, xy: tuple[int, int], wait_s: float = 0.08, label: str = "") -> None:
        self.taps.append((xy, label))
        if label.startswith("dispose_cell_"):
            idx = int(label.split("_i")[-1])
            self.last_cell = idx
            if idx in self.selected_cells:
                self.selected_cells.remove(idx)
            else:
                self.selected_cells.add(idx)
        elif label.startswith(("deselect_mismatch:", "deselect_live_locked:")):
            idx = int(label.split(":")[1].split("_")[0])
            if idx in self.selected_cells:
                if self.swallow_deselect > 0:
                    self.swallow_deselect -= 1
                else:
                    self.selected_cells.remove(idx)
        elif label.startswith("restore_already_picked:"):
            idx = int(label.split(":")[1])
            self.selected_cells.add(idx)

    def swipe(self, s_xy, e_xy, duration_ms=350, wait_s=0.25, label="") -> None:
        self.swipes.append((s_xy, e_xy, label))

    def prescan_detail_grid_cells(self) -> list[dict[str, Any]]:
        if self._prescan is not None:
            return list(self._prescan)
        out = [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
        for idx, (probe, _) in self.cell_cards.items():
            sc = float(probe["score"]) if probe.get("score", "").isdigit() else None
            out[idx] = {"cell_index": idx, "empty": False, "rank_color": "Epic", "score": sc}
        return out

    def read_selected_count_text(self) -> str:
        if not self.selected_cells:
            return ""
        return f"已选 ({len(self.selected_cells)})"

    def read_empty_selection_text(self) -> str:
        return "未选择道具。" if not self.selected_cells else self.read_card_text()

    def read_card_quick_probe(self) -> dict[str, str]:
        if self.last_cell is None or self.last_cell not in self.cell_cards:
            return {"header": "", "score": ""}
        return dict(self.cell_cards[self.last_cell][0])

    def read_card_text(self) -> str:
        self.full_ocr_calls += 1
        if self.last_cell is None or self.last_cell not in self.cell_cards:
            return ""
        return self.cell_cards[self.last_cell][1]

    def read_lock_icon_crop(self) -> Any:
        return _make_lock_crop(locked=self.live_locked)

    def read_confirm_modal_text(self) -> str:
        return self.modal_text


class TestDisposeRunner(unittest.TestCase):
    def test_01_all_fail_closed_hard_redlines(self) -> None:
        # 1) 已锁装备无论 sell/extract 甚至加 --allow-max15 一律拦截 LOCKED_ITEM_FORBIDDEN
        locked_it = _make_item("lk_1", locked=True, enhance=0, level=85)
        for act in ("sell", "extract"):
            with self.assertRaises(dr.DisposeSafetyError) as ctx:
                dr.validate_dispose_targets([locked_it], action=act, allow_max15=True)
            self.assertEqual(ctx.exception.code, "LOCKED_ITEM_FORBIDDEN")

        # 2) extract 严禁 enhance > 0（即使传 --allow-max15 也严禁放行）
        enh3 = _make_item("enh_3", enhance=3, level=85)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_e:
            dr.validate_dispose_targets([enh3], action="extract", allow_max15=True)
        self.assertEqual(ctx_e.exception.code, "EXTRACT_ENHANCED_FORBIDDEN")

        # 3) extract 严禁 level >= 88
        lv88 = _make_item("lv_88", enhance=0, level=88)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_88:
            dr.validate_dispose_targets([lv88], action="extract", allow_max15=True)
        self.assertEqual(ctx_88.exception.code, "EXTRACT_LV88_FORBIDDEN")

        # 4) sell 默认严禁 +15，显式 --allow-max15 后放行（前提仍须未锁/未穿戴/在背包）
        p15 = _make_item("sell_p15", enhance=15, level=85, locked=False)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_15:
            dr.validate_dispose_targets([p15], action="sell", allow_max15=False)
        self.assertEqual(ctx_15.exception.code, "SELL_MAX15_FORBIDDEN")
        ok_p15 = dr.validate_dispose_targets([p15], action="sell", allow_max15=True)
        self.assertEqual([t["id"] for t in ok_p15], ["sell_p15"])

        # 5) 已穿戴 & 保管箱装备一律拦截
        eq_it = _make_item("eq_1", equipped=True)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_eq:
            dr.validate_dispose_targets([eq_it], action="sell")
        self.assertEqual(ctx_eq.exception.code, "EQUIPPED_ITEM_FORBIDDEN")

        vault_it = _make_item("v_1", storage=True)
        with self.assertRaises(dr.DisposeSafetyError) as ctx_v:
            dr.validate_dispose_targets([vault_it], action="extract")
        self.assertEqual(ctx_v.exception.code, "VAULT_ITEM_FORBIDDEN")

    def test_02_dry_run_default_zero_clicks_and_cli_integration(self) -> None:
        it1 = _make_item("dry_sell_1", enhance=0, level=85)
        it2 = _make_item("dry_p15_2", enhance=15, level=85)
        with tempfile.TemporaryDirectory() as td:
            exp = os.path.join(td, "exp.json")
            with open(exp, "w", encoding="utf-8") as fh:
                json.dump({"items": [it1, it2], "heroes": []}, fh)

            parser = e7_cli.build_parser()
            args_dry = parser.parse_args([
                "dispose", "--action", "sell", "--ids", "dry_sell_1", "--export", exp, "--json-out",
            ])
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = dr.run_dispose_cli(args_dry)
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertEqual(rep["mode"], "dry-run")
            self.assertEqual(rep["status"], "dry_run_ok")
            self.assertEqual(rep["planned_count"], 1)

            # sell +15 未带 --allow-max15 -> 返回退出码 2 且提示 SELL_MAX15_FORBIDDEN
            args_bad = parser.parse_args([
                "dispose", "--action", "sell", "--ids", "dry_p15_2", "--export", exp,
            ])
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad = dr.run_dispose_cli(args_bad)
            self.assertEqual(rc_bad, 2)
            self.assertIn("SELL_MAX15_FORBIDDEN", err_buf.getvalue())

    def test_03_execute_sell_extract_stop_at_confirm_and_two_stage_pipeline(self) -> None:
        t1 = _make_item("disp_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        t2 = _make_item(
            "disp_2",
            gear="Weapon",
            set_name="SpeedSet",
            enhance=0,
            level=85,
            subs=[
                {"type": "Speed", "value": 2},
                {"type": "AttackPercent", "value": 5},
                {"type": "CriticalHitChancePercent", "value": 3},
                {"type": "EffectResistancePercent", "value": 4},
            ],
        )
        norm_targets = dr.validate_dispose_targets([t1, t2], action="extract")
        es1 = int(round(norm_targets[0]["es"]))
        es2 = int(round(norm_targets[1]["es"]))

        # 格 0 为高分干扰装（Stage-1 快拒 + 防抖反选重试），格 1 命中 t1，格 2 命中 t2
        cell_cards = {
            0: ({"header": "+15 85 传说武器", "score": "72"}, ""),
            1: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1)),
            2: ({"header": "85 传说武器", "score": str(es2)}, _card_text_for(t2)),
        }
        prescan = [{"cell_index": i, "empty": True, "rank_color": "empty", "score": None} for i in range(16)]
        prescan[0] = {"cell_index": 0, "empty": False, "rank_color": "Epic", "score": float(es1)}
        prescan[1] = {"cell_index": 1, "empty": False, "rank_color": "Epic", "score": float(es1)}
        prescan[2] = {"cell_index": 2, "empty": False, "rank_color": "Epic", "score": float(es2)}

        # 1) --stop-at-confirm：通过弹窗 OCR 核验后安全停在弹窗（0 次确认点击）
        drv_stop = FakeDisposeDriver(
            cell_cards=cell_cards,
            modal_text="确认要萃取所选的 2 件装备吗？可获得装备核心。",
            prescan_cells=prescan,
            swallow_deselect=1,
        )
        sm_stop = dr.DisposeStateMachine(
            norm_targets,
            action="extract",
            driver=drv_stop,
            dry_run=False,
            stop_at_confirm=True,
            already_in_arrange=True,
            max_grid_pages=1,
        )
        rep_stop = sm_stop.run()
        self.assertEqual(rep_stop["status"], "stopped_at_confirm")
        self.assertFalse(rep_stop["confirmed"])
        self.assertEqual(rep_stop["selected_count"], 2)
        self.assertEqual(rep_stop["filter_reused_count"], 1)
        self.assertEqual(rep_stop["quick_rejected_cells"], 1)
        self.assertEqual(rep_stop["modal_parsed_count"], 2)
        tap_xys = [xy for xy, _ in drv_stop.taps]
        self.assertIn(dr.DISPOSE_COORDS["extract_btn"], tap_xys)
        self.assertNotIn(dr.DISPOSE_COORDS["modal_confirm_btn"], tap_xys)
        self.assertIn("deselect_mismatch:0_retry", [lbl for _, lbl in drv_stop.taps])

        # 2) 正常确认出售：弹窗含「出售」且件数吻合 -> 点击确认按钮完成
        sell_targets = dr.validate_dispose_targets([t1, t2], action="sell")
        drv_exec = FakeDisposeDriver(
            cell_cards=cell_cards,
            modal_text="确认要出售选中的 2 个装备吗？获得 48,000 金币。",
            prescan_cells=prescan,
        )
        sm_exec = dr.DisposeStateMachine(
            sell_targets,
            action="sell",
            driver=drv_exec,
            dry_run=False,
            stop_at_confirm=False,
            already_in_arrange=False,
            max_grid_pages=1,
        )
        rep_exec = sm_exec.run()
        self.assertEqual(rep_exec["status"], "completed")
        self.assertTrue(rep_exec["confirmed"])
        exec_xys = [xy for xy, _ in drv_exec.taps]
        self.assertIn(dr.DISPOSE_COORDS["manage_btn"], exec_xys)
        self.assertIn(dr.DISPOSE_COORDS["arrange_entry"], exec_xys)
        self.assertIn(dr.DISPOSE_COORDS["sell_btn"], exec_xys)
        self.assertIn(dr.DISPOSE_COORDS["modal_confirm_btn"], exec_xys)

    def test_04_confirm_modal_fail_closed_and_live_locked_guard(self) -> None:
        t1 = _make_item("guard_1", gear="Weapon", set_name="SpeedSet", enhance=0, level=85)
        norm = dr.validate_dispose_targets([t1], action="sell")
        es1 = int(round(norm[0]["es"]))
        cards = {0: ({"header": "85 传说武器", "score": str(es1)}, _card_text_for(t1))}

        # 1) 弹窗件数不符 / 跨动作词「萃取」 / 禁词「天空石」 / 空弹窗 -> 一律自动点取消且 0 确认点击
        bad_modals = [
            "确认要出售 3 件装备吗？",
            "确认要萃取 1 件装备吗？",
            "确认要出售 1 件装备吗？消耗 天空石 100",
            "确认要出售 1 件含 +15 装备吗？",
            "",
        ]
        for bad_txt in bad_modals:
            drv_bad = FakeDisposeDriver(cell_cards=cards, modal_text=bad_txt)
            sm_bad = dr.DisposeStateMachine(
                norm,
                action="sell",
                driver=drv_bad,
                dry_run=False,
                stop_at_confirm=False,
                already_in_arrange=True,
                max_grid_pages=1,
            )
            with self.assertRaises(dr.DisposeSafetyError) as ctx:
                sm_bad.run()
            self.assertEqual(ctx.exception.code, "CONFIRM_MODAL_MISMATCH", bad_txt)
            xys = [xy for xy, _ in drv_bad.taps]
            self.assertIn(dr.DISPOSE_COORDS["modal_cancel_btn"], xys)
            self.assertNotIn(dr.DISPOSE_COORDS["modal_confirm_btn"], xys)

        # 2) export 称未锁但实屏锁图标为 locked -> 立刻反选并 Fail-Closed LIVE_LOCKED_ITEM_ABORT
        drv_live_lk = FakeDisposeDriver(
            cell_cards=cards,
            modal_text="确认要出售 1 件装备吗？",
            live_locked=True,
        )
        sm_lk = dr.DisposeStateMachine(
            norm,
            action="sell",
            driver=drv_live_lk,
            dry_run=False,
            already_in_arrange=True,
            max_grid_pages=1,
        )
        with self.assertRaises(dr.DisposeSafetyError) as ctx_lk:
            sm_lk.run()
        self.assertEqual(ctx_lk.exception.code, "LIVE_LOCKED_ITEM_ABORT")
        self.assertEqual(len(drv_live_lk.selected_cells), 0)
        self.assertNotIn(dr.DISPOSE_COORDS["sell_btn"], [xy for xy, _ in drv_live_lk.taps])

    def test_05_code_quality_and_hygiene(self) -> None:
        for fname in ("dispose_runner.py", "test_dispose_runner.py"):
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
